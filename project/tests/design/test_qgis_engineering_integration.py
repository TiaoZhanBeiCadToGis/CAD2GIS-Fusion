from __future__ import annotations

import importlib
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import write_engineering_workspace
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.models import ConstraintResult, ConstraintStatus, Scenario
from cad2gis.design.unified_pipeline import (
    UnifiedDesignRequest,
    run_unified_assisted_design,
)
from tests.design.test_candidate_evidence import CONFIG, NOW, eja02_reuse_scenario
from tests.design.workspace_source_fixture import create_bound_public_source

PROJECT_ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = PROJECT_ROOT / "config" / "design" / "eja02_candidate_scoring_v1.yaml"


@pytest.fixture(scope="module")
def workspace_factory(tmp_path_factory):
    result = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW)
    )
    options = build_engineering_options(result, load_candidate_scoring_policy(POLICY_PATH))
    shared = set.intersection(
        *(
            {candidate.candidate_id for candidate in item.scenario.candidate_objects}
            for item in options
        )
    )
    selected = set(sorted(shared)[:3])
    prepared = []
    for artifacts in options:
        scenario = Scenario.from_record(artifacts.scenario.to_record())
        scenario.candidate_objects = [
            item for item in scenario.candidate_objects if item.candidate_id in selected
        ]
        scenario.candidate_relations = [
            item
            for item in scenario.candidate_relations
            if item.source_object_id in selected
        ]
        for index, candidate in enumerate(scenario.candidate_objects):
            candidate.source_objects = [f"DOCK-FIXTURE:{index}"]
            candidate.constraint_results = [
                ConstraintResult(
                    rule_id="DOCK-FIXTURE-GATE",
                    status=ConstraintStatus.PASS,
                    hard_constraint=True,
                )
            ]
        prepared.append(replace(artifacts, scenario=scenario))

    def build(name: str) -> Path:
        root = tmp_path_factory.mktemp(name)
        bound_result, source = create_bound_public_source(
            result, root / "source.gpkg"
        )
        return write_engineering_workspace(
            bound_result,
            tuple(prepared),
            source,
            root / "workspace",
            output_crs="EPSG:4326",
            generated_at=datetime(2026, 10, 12, 12, 0, tzinfo=timezone.utc),
        ).path

    return build


class Signal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        if callback not in self.callbacks:
            self.callbacks.append(callback)

    def disconnect(self, callback=None):
        if callback is None:
            self.callbacks.clear()
        elif callback in self.callbacks:
            self.callbacks.remove(callback)

    def emit(self, *args):
        for callback in list(self.callbacks):
            callback(*args)


class Widget:
    def __init__(self, *args, **kwargs):
        self.visible = False

    def show(self):
        self.visible = True

    def raise_(self):
        pass

    def setMinimumWidth(self, value):
        pass


class DockWidget(Widget):
    def setObjectName(self, value):
        self.object_name = value

    def setWidget(self, value):
        self.body = value


class Label(Widget):
    def __init__(self, text="", *args):
        super().__init__()
        self._text = text

    def setText(self, value):
        self._text = value

    def text(self):
        return self._text

    def setWordWrap(self, value):
        pass


class Layout:
    def __init__(self, *args):
        pass

    def addWidget(self, *args):
        pass

    def addLayout(self, *args):
        pass


class TabWidget(Widget):
    def __init__(self):
        super().__init__()
        self.labels = []

    def addTab(self, widget, label):
        self.labels.append(label)

    def count(self):
        return len(self.labels)

    def tabText(self, index):
        return self.labels[index]


class ComboBox(Widget):
    def __init__(self):
        super().__init__()
        self.items = []
        self.index = -1
        self.blocked = False
        self.currentIndexChanged = Signal()

    def addItem(self, text, data=None):
        self.items.append((text, data))

    def clear(self):
        self.items.clear()
        self.index = -1

    def blockSignals(self, value):
        self.blocked = value

    def setCurrentIndex(self, index):
        self.index = index
        if not self.blocked:
            self.currentIndexChanged.emit(index)

    def itemData(self, index):
        return self.items[index][1]

    def currentData(self):
        return self.items[self.index][1] if self.index >= 0 else None


class ListItem:
    def __init__(self, text):
        self.text = text
        self.data_by_role = {}

    def setData(self, role, value):
        self.data_by_role[role] = value

    def data(self, role):
        return self.data_by_role.get(role)


class ListWidget(Widget):
    def __init__(self):
        super().__init__()
        self.items = []
        self.row = -1
        self.blocked = False
        self.currentRowChanged = Signal()

    def addItem(self, text):
        self.items.append(ListItem(text))

    def item(self, index):
        return self.items[index]

    def count(self):
        return len(self.items)

    def clear(self):
        self.items.clear()
        self.row = -1

    def blockSignals(self, value):
        self.blocked = value

    def setCurrentRow(self, row):
        self.row = row
        if not self.blocked:
            self.currentRowChanged.emit(row)

    def currentItem(self):
        return self.items[self.row] if self.row >= 0 else None


class PlainText(Widget):
    def __init__(self):
        super().__init__()
        self.value = ""

    def setReadOnly(self, value):
        pass

    def setPlainText(self, value):
        self.value = value

    def toPlainText(self):
        return self.value


class Button(Widget):
    def __init__(self, text=""):
        super().__init__()
        self.text = text
        self.clicked = Signal()
        self.enabled = True

    def setEnabled(self, value):
        self.enabled = value


class Action(Button):
    def __init__(self, *args):
        super().__init__(str(args[-2] if len(args) > 1 else args[0]))
        self.triggered = Signal()
        self.deleted = False

    def deleteLater(self):
        self.deleted = True


class Feature:
    def __init__(self, stable_id):
        self.stable_id = stable_id

    def __getitem__(self, key):
        return self.stable_id if key == "stable_id" else None


class VectorLayer:
    serial = 0

    def __init__(self, uri, name, provider):
        VectorLayer.serial += 1
        self.uri, self.name, self.provider = uri, name, provider
        self._id = f"layer-{VectorLayer.serial}"
        self.read_only = False
        self.subset = ""
        self.selectionChanged = Signal()
        self._selected = []
        self.selected_ids = []
        self.custom_properties = {}

    def id(self):
        return self._id

    def isValid(self):
        return True

    def setReadOnly(self, value):
        self.read_only = value

    def setSubsetString(self, value):
        self.subset = value

    def selectedFeatures(self):
        return self._selected

    def selectByIds(self, feature_ids):
        self.selected_ids = list(feature_ids)

    def setCustomProperty(self, key, value):
        self.custom_properties[key] = value

    def simulate_selection(self, stable_id):
        self._selected = [Feature(stable_id)]
        self.selectionChanged.emit([], [], False)


class Project:
    instance_value = None

    def __init__(self):
        self.layers = {}

    @classmethod
    def instance(cls):
        if cls.instance_value is None:
            cls.instance_value = cls()
        return cls.instance_value

    def addMapLayer(self, layer):
        self.layers[layer.id()] = layer

    def removeMapLayer(self, layer_id):
        self.layers.pop(layer_id, None)

    def mapLayer(self, layer_id):
        return self.layers.get(layer_id)

    def mapLayers(self):
        return dict(self.layers)


@pytest.fixture
def qgis_stubs(monkeypatch):
    Project.instance_value = Project()
    qgis = ModuleType("qgis")
    pyqt = ModuleType("qgis.PyQt")
    qtcore = ModuleType("qgis.PyQt.QtCore")
    qtwidgets = ModuleType("qgis.PyQt.QtWidgets")
    core = ModuleType("qgis.core")
    qtcore.Qt = SimpleNamespace(RightDockWidgetArea=2, UserRole=32)
    for name, value in {
        "QAction": Action,
        "QComboBox": ComboBox,
        "QDockWidget": DockWidget,
        "QFileDialog": SimpleNamespace(getExistingDirectory=lambda *a: ""),
        "QHBoxLayout": Layout,
        "QLabel": Label,
        "QListWidget": ListWidget,
        "QMessageBox": object,
        "QPlainTextEdit": PlainText,
        "QPushButton": Button,
        "QTabWidget": TabWidget,
        "QVBoxLayout": Layout,
        "QWidget": Widget,
    }.items():
        setattr(qtwidgets, name, value)
    core.QgsProject = Project
    core.QgsVectorLayer = VectorLayer
    monkeypatch.setitem(sys.modules, "qgis", qgis)
    monkeypatch.setitem(sys.modules, "qgis.PyQt", pyqt)
    monkeypatch.setitem(sys.modules, "qgis.PyQt.QtCore", qtcore)
    monkeypatch.setitem(sys.modules, "qgis.PyQt.QtWidgets", qtwidgets)
    monkeypatch.setitem(sys.modules, "qgis.core", core)
    # This suite exercises workspace transactions with lightweight Qt doubles.
    # Actual theme/layout behavior is covered in the native QGIS workbench suite.
    theme = ModuleType("qgis_plugin.cad2gis_design.workbench.theme")
    theme.apply_theme = lambda widget: None
    theme.set_role = lambda widget, role: None
    monkeypatch.setitem(sys.modules, theme.__name__, theme)
    for module in (
        "qgis_plugin.cad2gis_design.engineering_dock",
        "qgis_plugin.cad2gis_design.plugin",
    ):
        sys.modules.pop(module, None)
    return Project.instance()


class Canvas:
    def __init__(self):
        self.zoomed = []
        self.flashed = []

    def zoomToSelected(self, layer):
        self.zoomed.append(layer.id())

    def flashFeatureIds(self, layer, ids):
        self.flashed.append((layer.id(), list(ids)))


class Iface:
    def __init__(self):
        self.menus = []
        self.docks = []
        self.canvas = Canvas()

    def mainWindow(self):
        return object()

    def mapCanvas(self):
        return self.canvas

    def addPluginToMenu(self, menu, action):
        self.menus.append((menu, action))

    def removePluginMenu(self, menu, action):
        if (menu, action) in self.menus:
            self.menus.remove((menu, action))

    def addDockWidget(self, area, dock):
        if dock not in self.docks:
            self.docks.append(dock)

    def removeDockWidget(self, dock):
        if dock in self.docks:
            self.docks.remove(dock)


def test_plugin_registers_workbench_once_and_preserves_compatibility_actions(qgis_stubs):
    module = importlib.import_module("qgis_plugin.cad2gis_design.plugin")
    iface = Iface()
    plugin = module.DesignReviewPlugin(iface)

    plugin.initGui()
    plugin.initGui()

    labels = [action.text for _, action in iface.menus]
    assert labels.count("FiberWeave 智能设计工作台（预览）") == 1
    assert any("兼容入口" in label and "候选审核" in label for label in labels)
    assert any("兼容入口" in label and "光纤拓扑" in label for label in labels)


def test_dock_has_five_tabs_readonly_banner_map_linkage_and_owned_cleanup(
    qgis_stubs, workspace_factory
) -> None:
    dock_module = importlib.import_module("qgis_plugin.cad2gis_design.engineering_dock")
    iface = Iface()
    user_layer = VectorLayer("memory", "user layer", "memory")
    qgis_stubs.addMapLayer(user_layer)
    dock = dock_module.EngineeringWorkspaceDock(iface, confirm_callback=lambda *_: True)

    assert [dock.tabs.tabText(index) for index in range(dock.tabs.count())] == [
        "项目概览",
        "方案比较",
        "地图与对象",
        "证据与审查",
        "版本与导出",
    ]
    assert "NOT_PUBLISHED" in dock.banner.text()
    assert "非施工级" in dock.banner.text()
    assert "源场勘只读" in dock.banner.text()
    assert dock.load_workspace(workspace_factory("dock"))
    assert len(dock.owned_layer_ids) == 5
    source_ids = set(dock.source_layer_ids)
    candidate_layers = [
        qgis_stubs.mapLayer(layer_id) for layer_id in dock.candidate_layer_ids
    ]
    assert all(layer.read_only for layer in candidate_layers)
    logical = next(
        layer for layer in candidate_layers if "candidate_assignments" in layer.uri
    )
    assert "逻辑关系" in logical.name
    assert logical.custom_properties["fiberweave/construction_route"] is False
    before_filters = [layer.subset for layer in candidate_layers]

    dock.option_combo.setCurrentIndex(1)
    assert set(dock.source_layer_ids) == source_ids
    assert len(dock.owned_layer_ids) == 5
    assert [layer.subset for layer in candidate_layers] != before_filters

    dock.candidate_list.setCurrentRow(0)
    assert iface.canvas.zoomed and iface.canvas.flashed
    assert any(layer.selected_ids for layer in candidate_layers)
    candidates = dock.session.candidates()
    candidate_layers[0].simulate_selection(candidates[1]["candidate_id"])
    assert dock.candidate_list.currentItem().data(32) == candidates[1]["candidate_id"]

    assignment = dock.session.premise_assignments()[0]
    source_layer = qgis_stubs.mapLayer(dock.source_layer_ids[0])
    source_layer.simulate_selection(assignment["premise_id"])
    assert dock.session.payload()["candidate_key"]["candidate_id"] == assignment[
        "box_candidate_id"
    ]

    owned = set(dock.owned_layer_ids)
    assert dock.request_close()
    assert not (owned & set(qgis_stubs.mapLayers()))
    assert user_layer.id() in qgis_stubs.mapLayers()


def test_review_buttons_preview_then_confirm_and_create_openable_draft(
    qgis_stubs, workspace_factory
) -> None:
    dock_module = importlib.import_module("qgis_plugin.cad2gis_design.engineering_dock")
    confirmations = []

    def confirm(kind, message):
        confirmations.append((kind, message))
        return True

    def review_input(action):
        return {
            "actor": "designer-a",
            "reason": f"Review from dock: {action}",
            "missing_information": ["现场入口"],
            "responsible_role": "SURVEYOR",
        }

    dock = dock_module.EngineeringWorkspaceDock(
        Iface(),
        confirm_callback=confirm,
        review_input_callback=review_input,
    )
    assert dock.load_workspace(workspace_factory("review-actions"))
    assert dock.action_buttons["ACCEPT"].enabled
    assert dock_module._candidate_hard_blocked(
        {
            "candidate": {
                "constraint_results": [
                    {"hard_constraint": True, "status": "UNVERIFIABLE"}
                ]
            }
        }
    )

    dock.action_buttons["ACCEPT"].clicked.emit()
    assert confirmations and confirmations[-1][0] == "apply"
    assert dock.session.payload()["candidate"]["design_status"] == "APPROVED"
    assert dock.draft_button.enabled

    dock.draft_button.clicked.emit()
    assert dock.last_draft_path is not None
    assert Path(dock.last_draft_path).is_dir()
    assert dock.open_draft_button.enabled


def test_cancelled_navigation_preserves_pending_preview_option_and_candidate(
    qgis_stubs, workspace_factory
) -> None:
    dock_module = importlib.import_module("qgis_plugin.cad2gis_design.engineering_dock")
    dock = dock_module.EngineeringWorkspaceDock(
        Iface(), confirm_callback=lambda *_: False
    )
    assert dock.load_workspace(workspace_factory("navigation-guard"))
    before = dock.session.payload()["candidate_key"]
    dock.session.preview_action(
        "REJECT", actor="designer-a", reason="Keep preview while navigating."
    )

    dock.option_combo.setCurrentIndex(1)

    assert dock.session.has_pending_preview
    assert dock.session.payload()["candidate_key"] == before
    assert dock.option_combo.currentData() == before["option_key"]


def test_reopen_restores_persisted_selected_option_in_session_and_combo(
    qgis_stubs, workspace_factory
) -> None:
    dock_module = importlib.import_module("qgis_plugin.cad2gis_design.engineering_dock")
    workspace = workspace_factory("restore-selected-option")
    first = dock_module.EngineeringWorkspaceDock(
        Iface(),
        confirm_callback=lambda *_: True,
        review_input_callback=lambda action: {
            "actor": "designer-a",
            "reason": f"Persist selected option through {action}.",
        },
    )
    assert first.load_workspace(workspace)
    target_index = len(first.session.options()) - 1
    first.option_combo.setCurrentIndex(target_index)
    target_option = first.option_combo.currentData()
    first.action_buttons["REJECT"].clicked.emit()
    assert first.session.overview()["selected_option_key"] == target_option
    assert first.request_close()

    reopened = dock_module.EngineeringWorkspaceDock(
        Iface(), confirm_callback=lambda *_: True
    )
    assert reopened.load_workspace(workspace)

    assert reopened.session.overview()["selected_option_key"] == target_option
    assert reopened.option_combo.currentData() == target_option


def test_cancelled_close_preserves_dock_action_selection_and_host_resources(
    qgis_stubs, workspace_factory
) -> None:
    module = importlib.import_module("qgis_plugin.cad2gis_design.plugin")
    iface = Iface()
    allow = [False]
    plugin = module.DesignReviewPlugin(iface)
    plugin.initGui()
    plugin.run_engineering()
    dock = plugin.engineering_dock
    dock._confirm_callback = lambda *_: allow[0]
    assert dock.load_workspace(workspace_factory("cancel"))
    dock.candidate_list.setCurrentRow(0)
    dock.session.preview_action(
        "REJECT", actor="designer-a", reason="Keep pending for close test."
    )
    owned = set(dock.owned_layer_ids)
    selection = dock.session.payload()["candidate_key"]

    with pytest.raises(RuntimeError, match="取消卸载"):
        plugin.unload()
    assert plugin.engineering_dock is dock
    assert plugin.engineering_action is not None
    assert owned <= set(qgis_stubs.mapLayers())
    assert dock.session.payload()["candidate_key"] == selection

    allow[0] = True
    plugin.unload()
    assert plugin.engineering_dock is None
    assert plugin.engineering_action is None
    assert not (owned & set(qgis_stubs.mapLayers()))


def test_legacy_close_cancellation_does_not_partially_close_engineering_dock(
    qgis_stubs, workspace_factory
) -> None:
    module = importlib.import_module("qgis_plugin.cad2gis_design.plugin")
    iface = Iface()
    plugin = module.DesignReviewPlugin(iface)
    plugin.initGui()
    plugin.run_engineering()
    dock = plugin.engineering_dock
    dock._confirm_callback = lambda *_: True
    assert dock.load_workspace(workspace_factory("two-phase-close"))
    dock.session.preview_action(
        "REJECT", actor="designer-a", reason="Pending before two-phase close."
    )
    owned = set(dock.owned_layer_ids)

    plugin.dock = SimpleNamespace(close=lambda: False)
    with pytest.raises(RuntimeError, match="审核历史未保存"):
        plugin.unload()
    assert dock.session.loaded
    assert dock.session.has_pending_preview
    assert owned <= set(qgis_stubs.mapLayers())

    plugin.dock = None
    plugin.unload()

