"""Pure-Python session orchestration; ReviewService owns all domain transitions.

Qt imports are confined to plugin lifecycle methods. Audit exports are snapshots,
not resumable sessions or publication artifacts. No source fact is ever written.
"""
from dataclasses import dataclass
import json
from pathlib import Path
from uuid import uuid4

from cad2gis.design.qgis_adapter import DesignQgisAdapter, QgisReviewRequest
from cad2gis.design.review import ReviewError, ReviewService
from cad2gis.design.writers import load_candidate_package


@dataclass(frozen=True)
class PreparedReview:
    request: QgisReviewRequest
    impact: dict
    revision: int
    session_id: str


def _changes(text):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"重复 JSON 字段: {key}")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError(f"JSON 禁止非有限值: {value}")

    value = json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
    if not isinstance(value, dict) or not value:
        raise ValueError("修改必须是非空 JSON 对象；仅允许 attributes、建议 WKB 或关系端点")
    return value


class ReviewSession:
    def __init__(self):
        self._package = None
        self._service = None
        self._session_id = str(uuid4())
        self._saved_revisions = {}
        self.scenario_id = None
        self.candidate_id = None

    @property
    def loaded(self):
        return self._package is not None

    @property
    def dirty(self):
        return self.loaded and self._revisions() != self._saved_revisions

    def _revisions(self):
        return {s.scenario_id: self._service.revision(s.scenario_id)
                for s in self._package.scenarios}

    def _adapter(self):
        if not self.loaded:
            raise ValueError("请先加载版本化候选包")
        return DesignQgisAdapter(
            [self._service.scenario(s.scenario_id) for s in self._package.scenarios],
            evidence=self._package.evidence, scores=self._package.scores,
            alternatives=self._package.alternatives)

    def load(self, directory, *, confirm_discard=None):
        # Fully validate the replacement before touching the old session or UI.
        package = load_candidate_package(directory)
        service = ReviewService(package.scenarios, alternatives=package.alternatives)
        if self.dirty and (confirm_discard is None or not confirm_discard()):
            return False
        self._package, self._service = package, service
        self._session_id = str(uuid4())
        self._saved_revisions = self._revisions()
        self.scenario_id = package.scenarios[0].scenario_id if package.scenarios else None
        issues = self.issues(self.scenario_id) if self.scenario_id else []
        self.candidate_id = issues[0]["candidate_id"] if issues else None
        return True

    def close(self, *, confirm_discard=None):
        if self.dirty and (confirm_discard is None or not confirm_discard()):
            return False
        self.__init__()
        return True

    def scenarios(self):
        return self._adapter().list_scenarios() if self.loaded else []

    def issues(self, scenario_id):
        return self._adapter().list_issues(scenario_id)

    def select(self, scenario_id, candidate_id=None):
        issues = self.issues(scenario_id)
        if candidate_id is not None and candidate_id not in {i["candidate_id"] for i in issues}:
            raise ValueError("未知候选")
        self.scenario_id = scenario_id
        self.candidate_id = candidate_id if candidate_id is not None else (
            issues[0]["candidate_id"] if issues else None)
        return self.payload()

    def navigate(self, direction):
        if self.candidate_id is None:
            return None
        adapter = self._adapter()
        item = (adapter.next_issue if direction > 0 else adapter.previous_issue)(
            self.scenario_id, self.candidate_id)
        return self.select(self.scenario_id, item["candidate_id"]) if item else None

    def payload(self):
        if self.candidate_id is None:
            return None
        result = self._adapter().issue_payload(self.scenario_id, self.candidate_id)
        result.update(sample_kind=self._package.sample_kind,
                      publication_status="NOT_PUBLISHED", output_crs=self._package.output_crs,
                      revision=self._service.revision(self.scenario_id),
                      score_note="包内原始评分（未重算）；修改/拒绝后的约束以当前失效标记为准",
                      map_allowed=(result["scenario"]["spatial_status"] != "RELATIVE_SPACE"
                                   and self._package.output_crs is not None))
        return result

    def _undo_id(self):
        history = self._service.history(self.scenario_id)
        undone = {event["undo_of"] for event in history if event["undo_of"]}
        active = [event for event in history
                  if not event["undo_of"] and event["decision_id"] not in undone]
        if not active or active[-1]["candidate_id"] != self.candidate_id:
            raise ReviewError("UNDO must select the candidate of the last active transaction")
        return active[-1]["decision_id"]

    def prepare(self, action, *, actor, reason, changes_json="{}",
                missing_information=None, responsible_role=None):
        if self.candidate_id is None:
            raise ValueError("请先选择候选")
        request = self._adapter().build_review_request(
            self.scenario_id, self.candidate_id, action=action, actor=actor, reason=reason,
            proposed_changes=_changes(changes_json) if action == "MODIFY" else None,
            missing_information=missing_information, responsible_role=responsible_role,
            decision_id=self._undo_id() if action == "UNDO" else None)
        impact = self._service.preview(request)
        return PreparedReview(request, impact, impact["revision"], self._session_id)

    def apply(self, proposal):
        if not self.loaded or proposal.session_id != self._session_id:
            raise ReviewError("Stale session; reload and preview again")
        return self._service.apply(proposal.request, expected_revision=proposal.revision)

    def snapshot(self):
        if not self.loaded:
            raise ValueError("没有可保存的会话")
        package = self._package
        snapshot = dict(
            schema_version="1.0", publication_status="NOT_PUBLISHED",
            sample_kind=package.sample_kind, output_crs=package.output_crs,
            scenarios=[self._service.scenario(s.scenario_id).to_record() for s in package.scenarios],
            history={s.scenario_id: self._service.history(s.scenario_id) for s in package.scenarios},
            revisions=self._revisions(), versions=package.manifest["scenarios"],
            source_package_manifest=package.manifest, evidence=package.evidence,
            scores={key: score.to_record() for key, score in package.scores.items()},
            score_note="原始包评分，未重新校验/重算；不得作为修改后的验收证据",
            alternatives=package.alternatives)
        return json.loads(json.dumps(snapshot, ensure_ascii=False, allow_nan=False))

    def save_audit(self, path):
        target = Path(path)
        if target.suffix.lower() != ".json":
            raise ValueError("审计文件必须使用 .json 扩展名")
        # Serialize first; exclusive creation protects existing files and links.
        snapshot = self.snapshot()
        text = json.dumps(snapshot, ensure_ascii=False, allow_nan=False, indent=2)
        with target.open("x", encoding="utf-8") as output:
            output.write(text)
        self._saved_revisions = dict(snapshot["revisions"])


class DesignReviewPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.command_client = None
        self.dock = None
        self.action = None
        self.fibre_dock = None
        self.fibre_action = None
        self.engineering_dock = None
        self.engineering_action = None

    def register_command_host(self, registration, *, actor_id, contract_version="1.12"):
        """Owner injection point; the workbench consumes this bound QGIS client."""
        client = registration.open(actor_id=actor_id, channel="QGIS",
                                   contract_version=contract_version)
        self.command_client = client
        return client

    def initGui(self):
        from qgis.PyQt.QtWidgets import QAction
        if self.engineering_action is None:
            self.engineering_action = QAction("FiberWeave 智能设计工作台（预览）", self.iface.mainWindow())
            self.engineering_action.triggered.connect(self.run_engineering)
            self.iface.addPluginToMenu("CAD2GIS", self.engineering_action)
        if self.action is None:
            self.action = QAction("FiberWeave 候选审核（兼容入口）", self.iface.mainWindow())
            self.action.triggered.connect(self.run)
            self.iface.addPluginToMenu("CAD2GIS", self.action)
        if self.fibre_action is None:
            self.fibre_action = QAction("FiberWeave 光纤拓扑（兼容入口，只读）", self.iface.mainWindow())
            self.fibre_action.triggered.connect(self.run_fibre)
            self.iface.addPluginToMenu("CAD2GIS", self.fibre_action)

    def run_engineering(self):
        from qgis.PyQt.QtCore import Qt
        from .engineering_dock import EngineeringWorkspaceDock
        if self.engineering_dock is None:
            self.engineering_dock = EngineeringWorkspaceDock(self.iface)
            self.iface.addDockWidget(Qt.RightDockWidgetArea, self.engineering_dock)
        self.engineering_dock.show()
        self.engineering_dock.raise_()

    def run(self):
        from qgis.PyQt.QtCore import Qt
        from .dock import DesignReviewDock
        if self.dock is None:
            self.dock = DesignReviewDock(self.iface)
            self.iface.addDockWidget(Qt.RightDockWidgetArea, self.dock)
        self.dock.show()
        self.dock.raise_()

    def run_fibre(self):
        from qgis.PyQt.QtCore import Qt
        from .fibre_dock import FibreTopologyDock
        if self.fibre_dock is None:
            self.fibre_dock = FibreTopologyDock(self.iface)
            self.iface.addDockWidget(Qt.RightDockWidgetArea, self.fibre_dock)
        self.fibre_dock.show()
        self.fibre_dock.raise_()

    def unload(self):
        # QGIS unloadPlugin ignores return values: only an exception preserves
        # its registry entry. Never report success after a cancelled close.
        engineering_confirmed = False
        if self.engineering_dock is not None and not self.engineering_dock.confirm_close():
            raise RuntimeError("已取消卸载：存在尚未确认的智能设计预览。")
        if self.engineering_dock is not None:
            engineering_confirmed = True
        if self.dock is not None and not self.dock.close():
            raise RuntimeError("已取消卸载：审核历史未保存，请先另存审计或明确放弃。")
        if self.engineering_dock is not None:
            self.engineering_dock.request_close(
                already_confirmed=engineering_confirmed
            )
        if self.dock is not None:
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        if self.fibre_dock is not None:
            self.fibre_dock.close()
            self.iface.removeDockWidget(self.fibre_dock)
            self.fibre_dock.deleteLater()
            self.fibre_dock = None
        if self.engineering_dock is not None:
            self.iface.removeDockWidget(self.engineering_dock)
            if hasattr(self.engineering_dock, "deleteLater"):
                self.engineering_dock.deleteLater()
            self.engineering_dock = None
        if self.action is not None:
            self.iface.removePluginMenu("CAD2GIS", self.action)
            self.action.deleteLater()
            self.action = None
        if self.fibre_action is not None:
            self.iface.removePluginMenu("CAD2GIS", self.fibre_action)
            self.fibre_action.deleteLater()
            self.fibre_action = None
        if self.engineering_action is not None:
            self.iface.removePluginMenu("CAD2GIS", self.engineering_action)
            self.engineering_action.deleteLater()
            self.engineering_action = None
        self.command_client = None
