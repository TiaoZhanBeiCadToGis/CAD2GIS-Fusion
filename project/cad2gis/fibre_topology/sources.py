"""Read-only source records for evidence-backed fibre topology assembly."""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Mapping

import geopandas as gpd

from .models import EvidenceRef


@dataclass(frozen=True)
class SourcePaths:
    gis_path: Path
    routes_optiques: Path
    plans_de_boite: Path
    plan_de_baie: Path
    synoptique: Path

    def __post_init__(self) -> None:
        for name in (
            "gis_path",
            "routes_optiques",
            "plans_de_boite",
            "plan_de_baie",
            "synoptique",
        ):
            object.__setattr__(self, name, Path(getattr(self, name)))


@dataclass(frozen=True)
class RawCableRecord:
    cable_code: str
    origin: str | None
    extremity: str | None
    capacity: int | None
    used: int | None
    available: int | None
    ref_pm: str | None
    cable_type: str | None
    infrastructure_code: str | None
    geometry_wkb_hex: str | None
    source_feature_id: str
    geometry_crs: str | None = None
    evidence: Mapping[str, EvidenceRef] = field(default_factory=dict)


@dataclass(frozen=True)
class RawNodeRecord:
    node_code: str
    node_type: str | None
    ref_pm: str | None
    nb_splices: int | None
    source_feature_id: str
    evidence: Mapping[str, EvidenceRef] = field(default_factory=dict)


@dataclass(frozen=True)
class RawSpliceRecord:
    node_code: str
    cable_a: str
    tube_a: int
    fibre_a: int
    cable_b: str
    tube_b: int
    fibre_b: int
    relation_type: str
    evidence: EvidenceRef


@dataclass(frozen=True)
class RawTerminationRecord:
    cable_code: str
    tray_code: str
    tray_position: int
    tube_no: int
    fibre_no: int
    node_code: str | None
    evidence: EvidenceRef


@dataclass(frozen=True)
class RawFibreStateRecord:
    node_code: str
    cable_code: str
    tube_no: int
    fibre_no: int
    state: str
    evidence: EvidenceRef


@dataclass(frozen=True)
class RawRouteSegment:
    cable_code: str
    tube_no: int | None
    fibre_no: int | None
    state: str
    node_code: str | None
    evidence: EvidenceRef


@dataclass(frozen=True)
class RawRoute:
    route_id: str
    pm_code: str
    destination: str | None
    segments: tuple[RawRouteSegment, ...]
    terminal_state: str | None
    evidence: EvidenceRef


@dataclass(frozen=True)
class SourceBundle:
    cables: tuple[RawCableRecord, ...]
    nodes: tuple[RawNodeRecord, ...]
    splices: tuple[RawSpliceRecord, ...]
    terminations: tuple[RawTerminationRecord, ...]
    fibre_states: tuple[RawFibreStateRecord, ...]
    routes: tuple[RawRoute, ...]
    evidence: tuple[EvidenceRef, ...]
    source_digest: str

    @property
    def cables_by_code(self) -> dict[str, RawCableRecord]:
        return {item.cable_code: item for item in self.cables}

    @property
    def nodes_by_code(self) -> dict[str, RawNodeRecord]:
        return {item.node_code: item for item in self.nodes}


def _clean_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        if value != value:  # NaN without importing a second numeric library.
            return None
    except TypeError:
        pass
    return int(value)


def _file_sha256(path: Path, family: str | None = None) -> str:
    digest = sha256()
    files = (
        sorted(
            item
            for item in path.iterdir()
            if family is None or item.stem.casefold() == family.casefold()
        )
        if path.is_dir()
        else [path]
    )
    for item in files:
        digest.update(item.name.encode("utf-8"))
        with item.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


def make_evidence(
    *,
    source_kind: str,
    path: Path,
    locator: str,
    sheet_name: str | None = None,
    cell_range: str | None = None,
    field_name: str | None = None,
    raw_value: object = None,
    normalized_value: object = None,
    file_sha256: str | None = None,
) -> EvidenceRef:
    file_hash = file_sha256 or _file_sha256(path)
    identity = "|".join(
        [source_kind, str(path.resolve()), locator, field_name or "", file_hash]
    )
    return EvidenceRef(
        evidence_id=sha256(identity.encode("utf-8")).hexdigest(),
        source_kind=source_kind,
        source_file=str(path.resolve()),
        sheet_name=sheet_name,
        cell_range=cell_range,
        field_name=field_name,
        raw_value=raw_value,
        normalized_value=normalized_value,
        file_sha256=file_hash,
    )


def _read_named_layer(path: Path, layer_name: str, *, required: bool):
    if path.is_dir():
        candidates = sorted(
            item
            for item in path.iterdir()
            if item.is_file()
            and item.suffix.casefold() == ".shp"
            and item.stem.casefold() == layer_name.casefold()
        )
        if not candidates:
            if required:
                raise FileNotFoundError(f"No {layer_name} layer found in {path}")
            return None
        return gpd.read_file(candidates[0])
    layers = [str(item).casefold() for item in gpd.list_layers(path)["name"]]
    if layer_name.casefold() in layers:
        actual_name = gpd.list_layers(path).iloc[layers.index(layer_name.casefold())]["name"]
        return gpd.read_file(path, layer=actual_name)
    if required:
        return gpd.read_file(path)
    return None


def _parse_gis_cables(path: Path) -> tuple[tuple[RawCableRecord, ...], tuple[EvidenceRef, ...]]:
    frame = _read_named_layer(path, "CABLE", required=True)
    file_hash = _file_sha256(path, "CABLE")
    records: list[RawCableRecord] = []
    evidence: list[EvidenceRef] = []
    field_map = {
        "cable_code": "CODE",
        "origin": "ORIGINE",
        "extremity": "EXTREMITE",
        "capacity": "CAPACITE",
        "used": "NB_FIBRE_U",
        "available": "NB_FIBRE_D",
        "ref_pm": "REF_PM",
        "cable_type": "TYPE_CABLE",
        "infrastructure_code": "CODE_INFRA",
    }
    for index, row in frame.iterrows():
        code = _clean_text(row.get("CODE"))
        if code is None:
            continue
        normalized = {
            "cable_code": code,
            "origin": _clean_text(row.get("ORIGINE")),
            "extremity": _clean_text(row.get("EXTREMITE")),
            "capacity": _optional_int(row.get("CAPACITE")),
            "used": _optional_int(row.get("NB_FIBRE_U")),
            "available": _optional_int(row.get("NB_FIBRE_D")),
            "ref_pm": _clean_text(row.get("REF_PM")),
            "cable_type": _clean_text(row.get("TYPE_CABLE")),
            "infrastructure_code": _clean_text(row.get("CODE_INFRA")),
        }
        field_evidence: dict[str, EvidenceRef] = {}
        for attribute, field_name in field_map.items():
            ref = make_evidence(
                source_kind="GIS_FIELD",
                path=path,
                locator=f"CABLE:{index}:{field_name}",
                field_name=field_name,
                raw_value=row.get(field_name),
                normalized_value=normalized[attribute],
                file_sha256=file_hash,
            )
            field_evidence[attribute] = ref
            evidence.append(ref)
        geometry = row.get("geometry")
        records.append(
            RawCableRecord(
                **normalized,
                geometry_wkb_hex=None if geometry is None else geometry.wkb_hex,
                source_feature_id=str(index),
                geometry_crs=None if frame.crs is None else str(frame.crs),
                evidence=field_evidence,
            )
        )
    return tuple(records), tuple(evidence)


def _parse_gis_nodes(path: Path) -> tuple[tuple[RawNodeRecord, ...], tuple[EvidenceRef, ...]]:
    frame = _read_named_layer(path, "BOITE", required=False)
    if frame is None:
        return (), ()
    file_hash = _file_sha256(path, "BOITE")
    records: list[RawNodeRecord] = []
    evidence: list[EvidenceRef] = []
    field_map = {
        "node_code": "CODE",
        "node_type": "TYPE",
        "ref_pm": "REF_PM",
        "nb_splices": "NB_SPLICES",
    }
    for index, row in frame.iterrows():
        code = _clean_text(row.get("CODE"))
        if code is None:
            continue
        normalized = {
            "node_code": code,
            "node_type": _clean_text(row.get("TYPE")),
            "ref_pm": _clean_text(row.get("REF_PM")),
            "nb_splices": _optional_int(row.get("NB_SPLICES")),
        }
        field_evidence: dict[str, EvidenceRef] = {}
        for attribute, field_name in field_map.items():
            ref = make_evidence(
                source_kind="GIS_FIELD",
                path=path,
                locator=f"BOITE:{index}:{field_name}",
                field_name=field_name,
                raw_value=row.get(field_name),
                normalized_value=normalized[attribute],
                file_sha256=file_hash,
            )
            field_evidence[attribute] = ref
            evidence.append(ref)
        records.append(
            RawNodeRecord(
                **normalized,
                source_feature_id=str(index),
                evidence=field_evidence,
            )
        )
    return tuple(records), tuple(evidence)


def parse_source_bundle(paths: SourcePaths) -> SourceBundle:
    """Parse all five source families without inferring unrecorded relationships."""

    from .excel_parser import (
        parse_plan_de_baie,
        parse_plans_de_boite,
        parse_routes_optiques,
        workbook_evidence,
    )

    cables, gis_evidence = _parse_gis_cables(paths.gis_path)
    nodes, node_evidence = _parse_gis_nodes(paths.gis_path)
    terminations, bay_evidence = parse_plan_de_baie(paths.plan_de_baie)
    splices, fibre_states, splice_evidence = parse_plans_de_boite(paths.plans_de_boite)
    routes, route_evidence = parse_routes_optiques(paths.routes_optiques)
    synoptique_evidence = workbook_evidence(paths.synoptique, "SYNOPTIQUE")
    all_evidence = (
        gis_evidence
        + node_evidence
        + bay_evidence
        + splice_evidence
        + route_evidence
        + synoptique_evidence
    )
    digest = sha256("".join(sorted(item.file_sha256 or "" for item in all_evidence)).encode()).hexdigest()
    return SourceBundle(
        cables=cables,
        nodes=nodes,
        splices=splices,
        terminations=terminations,
        fibre_states=fibre_states,
        routes=routes,
        evidence=all_evidence,
        source_digest=digest,
    )
