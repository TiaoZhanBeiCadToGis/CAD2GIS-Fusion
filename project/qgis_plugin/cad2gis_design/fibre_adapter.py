"""Read-only QGIS-facing adapter over the shared fibre topology query API."""

from __future__ import annotations

from pathlib import Path

from cad2gis.fibre_topology.package import load_topology_package
from cad2gis.fibre_topology.query import FibreTopologyQuery


class PreviewLayerLifecycle:
    """Track one plugin-owned preview layer without touching user layers."""

    def __init__(self):
        self.layer_id = None

    def replace(self, layer_id, remove):
        if self.layer_id is not None:
            remove(self.layer_id)
        self.layer_id = layer_id

    def clear(self, remove):
        if self.layer_id is not None:
            remove(self.layer_id)
            self.layer_id = None


class FibreQgisAdapter:
    """Create plain view records; PyQGIS rendering stays outside domain logic."""

    def __init__(self, query: FibreTopologyQuery):
        self.query = query

    def overview(self, pm_code=None):
        return self.query.overview(pm_code=pm_code).to_record()

    def object_payload(self, object_code):
        details = self.query.object_details(object_code).to_record()
        if details["object_kind"] == "CABLE":
            capacity_summary = details["capacity"]
            details["capacity_summary"] = capacity_summary
            details["capacity"] = capacity_summary["capacity"]
            details["fibre_matrix"] = self.query.fibre_matrix(object_code).to_record()
            details["corridor"] = self.query.corridor(object_code).to_record()
            details["corridor_segments"] = [
                item.to_record() for item in self.query.corridor_segments(object_code)
            ]
        return details

    def corridor_preview(self, cable_code):
        view = self.query.corridor(cable_code).to_record()
        count = len(view["members"])
        cables = {item.cable_code: item for item in self.query.dataset.cables}
        members = []
        for index, member in enumerate(view["members"]):
            cable = cables.get(member["cable_code"])
            members.append(
                {
                    **member,
                    "display_offset_index": 2 * index - (count - 1),
                    "source_feature_id": cable.source_feature_id if cable else None,
                    "geometry_wkb_hex": cable.geometry_wkb_hex if cable else None,
                    "display_only": True,
                }
            )
        return {**view, "members": members, "display_only": True}

    def segment_previews(self, cable_code):
        previews = []
        for segment in self.query.corridor_segments(cable_code):
            record = segment.to_record()
            count = len(record["members"])
            record["members"] = [
                {
                    **member,
                    "display_offset_index": 2 * index - (count - 1),
                    "display_only": True,
                }
                for index, member in enumerate(record["members"])
            ]
            previews.append({**record, "display_only": True})
        return previews

    def feature_id_for_object(self, object_code):
        cable = next(
            (item for item in self.query.dataset.cables if item.cable_code == object_code),
            None,
        )
        if cable is None or cable.source_feature_id is None:
            return None
        try:
            return int(cable.source_feature_id)
        except (TypeError, ValueError):
            return cable.source_feature_id

    def object_for_feature_id(self, feature_id):
        normalized = str(feature_id)
        cable = next(
            (
                item
                for item in self.query.dataset.cables
                if item.source_feature_id is not None
                and str(item.source_feature_id) == normalized
            ),
            None,
        )
        return cable.cable_code if cable else None


class FibreTopologySession:
    def __init__(self):
        self._package = None
        self._query = None
        self._adapter = None
        self.pm_code = None

    @property
    def loaded(self):
        return self._package is not None

    @property
    def dirty(self):
        return False

    @property
    def package_fingerprint(self):
        return self._package.fingerprint if self._package else None

    def _require_loaded(self):
        if not self.loaded:
            raise ValueError("请先加载光纤拓扑包")

    def load(self, directory: str | Path):
        package = load_topology_package(Path(directory))
        query = FibreTopologyQuery(package)
        adapter = FibreQgisAdapter(query)
        self._package = package
        self._query = query
        self._adapter = adapter
        self.pm_code = None
        return adapter.overview()

    def select_pm(self, pm_code):
        self._require_loaded()
        self.pm_code = pm_code or None
        return self._adapter.overview(self.pm_code)

    def search(self, text):
        self._require_loaded()
        return [item.to_record() for item in self._query.search(text)]

    def select_object(self, object_code):
        self._require_loaded()
        return self._adapter.object_payload(object_code)

    def select_fibre(self, fibre_id, *, direction="BOTH"):
        self._require_loaded()
        return self._query.trace(fibre_id, direction=direction).to_record()

    def route_rows(self, fibre_id, *, direction="BOTH"):
        trace = self.select_fibre(fibre_id, direction=direction)
        return [
            {
                "sequence": index,
                "kind": item["member_kind"],
                "code": item["object_code"],
            }
            for index, item in enumerate(trace["members"], start=1)
        ]

    def feature_id_for_object(self, object_code):
        self._require_loaded()
        return self._adapter.feature_id_for_object(object_code)

    def object_for_feature_id(self, feature_id):
        self._require_loaded()
        return self._adapter.object_for_feature_id(feature_id)

    def segment_previews(self, cable_code):
        self._require_loaded()
        return self._adapter.segment_previews(cable_code)

    def corridor_preview(self, cable_code):
        self._require_loaded()
        return self._adapter.corridor_preview(cable_code)
