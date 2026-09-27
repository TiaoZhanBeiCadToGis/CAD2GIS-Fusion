"""Read-only QGIS-facing adapter over the shared fibre topology query API."""

from __future__ import annotations

from pathlib import Path

from cad2gis.fibre_topology.package import load_topology_package
from cad2gis.fibre_topology.query import FibreTopologyQuery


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

    def corridor_preview(self, cable_code):
        self._require_loaded()
        return self._adapter.corridor_preview(cable_code)
