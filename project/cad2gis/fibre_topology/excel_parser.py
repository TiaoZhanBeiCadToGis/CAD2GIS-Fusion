"""Parsers for the delivered optical workbooks and their cell-level evidence."""

from __future__ import annotations

import re
from hashlib import sha256
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .models import EvidenceRef
from .sources import (
    RawFibreStateRecord,
    RawRoute,
    RawRouteSegment,
    RawSpliceRecord,
    RawTerminationRecord,
    make_evidence,
)


_NUMBER = re.compile(r"(\d+)")


def _text(value: object) -> str | None:
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def _number(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    match = _NUMBER.search(str(value))
    return int(match.group(1)) if match else None


def _workbook_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def workbook_evidence(path: Path, source_kind: str) -> tuple[EvidenceRef, ...]:
    """Register a workbook as supporting evidence without deriving topology from it."""

    file_hash = _workbook_hash(path)
    return (
        make_evidence(
            source_kind=source_kind,
            path=path,
            locator="WORKBOOK",
            raw_value=path.name,
            normalized_value=path.name,
            file_sha256=file_hash,
        ),
    )


def parse_plan_de_baie(
    path: Path,
) -> tuple[tuple[RawTerminationRecord, ...], tuple[EvidenceRef, ...]]:
    # Merged reference-cable cells are meaningful: every tray row in the merge
    # belongs to the anchor cable. Normal mode retains those merge ranges.
    workbook = load_workbook(path, read_only=False, data_only=True)
    file_hash = _workbook_hash(path)
    records: list[RawTerminationRecord] = []
    evidence: list[EvidenceRef] = []
    try:
        for sheet in workbook.worksheets:
            merged_cables: dict[int, object] = {}
            for merged_range in sheet.merged_cells.ranges:
                if merged_range.min_col <= 30 <= merged_range.max_col:
                    anchor = sheet.cell(merged_range.min_row, 30).value
                    for merged_row in range(merged_range.min_row, merged_range.max_row + 1):
                        merged_cables[merged_row] = anchor
            for row_no, values in enumerate(sheet.iter_rows(values_only=True), start=1):
                tray = _text(values[2]) if len(values) >= 3 else None
                raw_cable = values[29] if len(values) >= 30 else None
                cable = _text(raw_cable if raw_cable is not None else merged_cables.get(row_no))
                if not tray or not tray.upper().startswith("TDI") or not cable:
                    continue
                tube_label = values[28] if len(values) >= 29 else None
                first_tube = _number(tube_label)
                if first_tube is None:
                    continue
                for zero_based, cell_value in enumerate(values[3:27]):
                    position = _number(cell_value)
                    if position is None:
                        continue
                    # A 24-position tray contains two consecutive 12-fibre tubes.
                    tube_no = first_tube + (position - 1) // 12
                    fibre_no = (position - 1) % 12 + 1
                    column = get_column_letter(4 + zero_based)
                    ref = make_evidence(
                        source_kind="PLAN_DE_BAIE_CELL",
                        path=path,
                        locator=f"{sheet.title}!{column}{row_no}",
                        sheet_name=sheet.title,
                        cell_range=f"{column}{row_no}",
                        raw_value=cell_value,
                        normalized_value={
                            "tray": tray,
                            "position": position,
                            "cable": cable,
                            "tube": tube_no,
                            "fibre": fibre_no,
                        },
                        file_sha256=file_hash,
                    )
                    evidence.append(ref)
                    records.append(
                        RawTerminationRecord(
                            cable_code=cable,
                            tray_code=tray,
                            tray_position=position,
                            tube_no=tube_no,
                            fibre_no=fibre_no,
                            node_code=None,
                            evidence=ref,
                        )
                    )
    finally:
        workbook.close()
    return tuple(records), tuple(evidence)


def _is_splice_header(values: tuple[object, ...]) -> bool:
    normalized = [(_text(value) or "").casefold().replace(" ", "") for value in values[:7]]
    return normalized == [
        "nomcable",
        "tube",
        "fibre",
        "type",
        "fibre",
        "tube",
        "nomcable",
    ]


def parse_plans_de_boite(
    path: Path,
) -> tuple[
    tuple[RawSpliceRecord, ...],
    tuple[RawFibreStateRecord, ...],
    tuple[EvidenceRef, ...],
]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    file_hash = _workbook_hash(path)
    records: list[RawSpliceRecord] = []
    fibre_states: list[RawFibreStateRecord] = []
    evidence: list[EvidenceRef] = []
    try:
        for sheet in workbook.worksheets:
            header_seen = False
            node_code = sheet.title.strip()
            for row_no, values in enumerate(sheet.iter_rows(values_only=True), start=1):
                if not header_seen:
                    header_seen = _is_splice_header(values)
                    continue
                left_cable = _text(values[0]) if len(values) > 0 else None
                left_tube = _number(values[1]) if len(values) > 1 else None
                left_fibre = _number(values[2]) if len(values) > 2 else None
                relation = _text(values[3]) if len(values) > 3 else None
                right_fibre = _number(values[4]) if len(values) > 4 else None
                right_tube = _number(values[5]) if len(values) > 5 else None
                right_cable = _text(values[6]) if len(values) > 6 else None
                if (
                    left_cable
                    and left_tube
                    and left_fibre
                    and relation
                    and relation.upper() in {"ABONNE", "STOCKEE", "STOCKÉE"}
                ):
                    cell_range = f"A{row_no}:G{row_no}"
                    ref = make_evidence(
                        source_kind="PLAN_DE_BOITE_FIBRE_STATE",
                        path=path,
                        locator=f"{sheet.title}!{cell_range}",
                        sheet_name=sheet.title,
                        cell_range=cell_range,
                        raw_value=list(values[:7]),
                        normalized_value=relation.upper(),
                        file_sha256=file_hash,
                    )
                    evidence.append(ref)
                    fibre_states.append(
                        RawFibreStateRecord(
                            node_code=node_code,
                            cable_code=left_cable,
                            tube_no=left_tube,
                            fibre_no=left_fibre,
                            state=relation.upper(),
                            evidence=ref,
                        )
                    )
                    continue
                if not all(
                    (
                        left_cable,
                        left_tube,
                        left_fibre,
                        right_cable,
                        right_tube,
                        right_fibre,
                    )
                ):
                    continue
                cell_range = f"A{row_no}:G{row_no}"
                ref = make_evidence(
                    source_kind="PLAN_DE_BOITE_ROW",
                    path=path,
                    locator=f"{sheet.title}!{cell_range}",
                    sheet_name=sheet.title,
                    cell_range=cell_range,
                    raw_value=list(values[:7]),
                    normalized_value=relation or "UNKNOWN",
                    file_sha256=file_hash,
                )
                evidence.append(ref)
                records.append(
                    RawSpliceRecord(
                        node_code=node_code,
                        cable_a=left_cable,
                        tube_a=left_tube,
                        fibre_a=left_fibre,
                        cable_b=right_cable,
                        tube_b=right_tube,
                        fibre_b=right_fibre,
                        relation_type=(relation or "UNKNOWN").upper(),
                        evidence=ref,
                    )
                )
    finally:
        workbook.close()
    return tuple(records), tuple(fibre_states), tuple(evidence)


def _node_from_label(value: object) -> str | None:
    text = _text(value)
    if text is None:
        return None
    return text.split("|")[0].strip() or None


def parse_routes_optiques(
    path: Path,
) -> tuple[tuple[RawRoute, ...], tuple[EvidenceRef, ...]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    file_hash = _workbook_hash(path)
    records: list[RawRoute] = []
    evidence: list[EvidenceRef] = []
    try:
        for sheet in workbook.worksheets:
            for row_no, values in enumerate(sheet.iter_rows(values_only=True), start=1):
                pm_code = _text(values[0]) if len(values) > 0 else None
                destination = _text(values[1]) if len(values) > 1 else None
                if not pm_code or pm_code.casefold() == "pm":
                    continue
                segments: list[RawRouteSegment] = []
                terminal = None
                sequence = 0
                for cable_col in range(6, len(values), 5):
                    state_col = cable_col + 2
                    fibre_col = cable_col - 2
                    tube_col = cable_col - 1
                    node_col = cable_col + 1
                    cable = _text(values[cable_col]) if len(values) > cable_col else None
                    if not cable:
                        continue
                    state = _text(values[state_col]) if len(values) > state_col else None
                    if state is None:
                        terminal = cable.upper()
                        continue
                    sequence += 1
                    cell_range = (
                        f"{get_column_letter(cable_col + 1)}{row_no}:"
                        f"{get_column_letter(state_col + 1)}{row_no}"
                    )
                    ref = make_evidence(
                        source_kind="ROUTE_OPTIQUE_SEGMENT",
                        path=path,
                        locator=f"{sheet.title}!{cell_range}",
                        sheet_name=sheet.title,
                        cell_range=cell_range,
                        raw_value=[values[cable_col], values[state_col]],
                        normalized_value={"sequence": sequence, "cable": cable, "state": state},
                        file_sha256=file_hash,
                    )
                    evidence.append(ref)
                    segments.append(
                        RawRouteSegment(
                            cable_code=cable,
                            tube_no=(
                                _number(values[tube_col])
                                if sequence == 1 and len(values) > tube_col
                                else None
                            ),
                            fibre_no=(
                                _number(values[fibre_col])
                                if sequence == 1 and len(values) > fibre_col
                                else None
                            ),
                            state=(state or "UNKNOWN").upper(),
                            node_code=_node_from_label(values[node_col]) if len(values) > node_col else None,
                            evidence=ref,
                        )
                    )
                if not segments:
                    continue
                row_range = f"A{row_no}:{get_column_letter(len(values))}{row_no}"
                route_ref = make_evidence(
                    source_kind="ROUTE_OPTIQUE_ROW",
                    path=path,
                    locator=f"{sheet.title}!{row_range}",
                    sheet_name=sheet.title,
                    cell_range=row_range,
                    raw_value=list(values),
                    normalized_value={"pm": pm_code, "destination": destination},
                    file_sha256=file_hash,
                )
                evidence.append(route_ref)
                route_id = sha256(
                    f"{pm_code}|{destination}|{sheet.title}|{row_no}".encode("utf-8")
                ).hexdigest()
                records.append(
                    RawRoute(
                        route_id=route_id,
                        pm_code=pm_code,
                        destination=destination,
                        segments=tuple(segments),
                        terminal_state=terminal.upper() if terminal else None,
                        evidence=route_ref,
                    )
                )
    finally:
        workbook.close()
    return tuple(records), tuple(evidence)
