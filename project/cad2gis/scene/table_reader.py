"""Read bounded CSV/XLSX source records without evaluating workbook formulas."""

import csv
import math
import zipfile
from datetime import date, datetime

from .service import SceneError


def read_table(path, resource):
    if resource.kind == "CSV":
        with path.open(encoding=resource.encoding, newline="") as stream:
            reader = csv.DictReader(stream, delimiter=resource.delimiter)
            headers = reader.fieldnames or []
            rows = []
            for index, row in enumerate(reader):
                if (
                    index >= 20000
                    or None in row
                    or any(x is None for x in row.values())
                ):
                    raise SceneError("IMPORT_FAILED", reason="TABLE_ROWS_INVALID")
                rows.append((row, {}))
        return headers, rows
    if not resource.sheet_name:
        raise SceneError("IMPORT_FAILED", reason="TABLE_SHEET_REQUIRED")
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if (
            len(entries) > 2000
            or sum(x.file_size for x in entries) > 64 * 1024 * 1024
            or any(x.flag_bits & 1 for x in entries)
        ):
            raise SceneError("IMPORT_FAILED", reason="TABLE_WORKBOOK_LIMIT")
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        if resource.sheet_name not in workbook.sheetnames:
            raise SceneError("IMPORT_FAILED", reason="TABLE_SHEET_NOT_FOUND")
        sheet = workbook[resource.sheet_name]
        sheet.reset_dimensions()
        iterator = sheet.iter_rows()
        header_cells = next(iterator, ())
        headers = [cell.value for cell in header_cells]
        if (
            not headers
            or len(headers) > 256
            or any(not isinstance(x, str) or not x for x in headers)
        ):
            raise SceneError("IMPORT_FAILED", reason="TABLE_COLUMNS_INVALID")
        rows = []
        for scanned, cells in enumerate(iterator):
            if scanned >= 50000 or len(cells) > len(headers):
                raise SceneError("IMPORT_FAILED", reason="TABLE_ROWS_INVALID")
            if all(cell.value is None for cell in cells):
                continue
            if len(rows) >= 20000:
                raise SceneError("IMPORT_FAILED", reason="TABLE_ROWS_INVALID")
            values, metadata = {}, {}
            for index, header in enumerate(headers):
                cell = cells[index] if index < len(cells) else None
                value = cell.value if cell is not None else None
                if isinstance(value, (date, datetime)):
                    value = value.isoformat()
                if isinstance(value, float) and not math.isfinite(value):
                    raise SceneError("IMPORT_FAILED", reason="TABLE_VALUE_INVALID")
                if not isinstance(value, (str, int, float, bool, type(None))):
                    raise SceneError("IMPORT_FAILED", reason="TABLE_VALUE_UNSUPPORTED")
                values[header] = value
                metadata[header] = {
                    "cell": cell.coordinate
                    if cell is not None and hasattr(cell, "coordinate")
                    else None,
                    "data_type": cell.data_type if cell is not None else None,
                    "number_format": cell.number_format if cell is not None else None,
                }
            rows.append((values, metadata))
        return headers, rows
    finally:
        workbook.close()
