import csv
from uuid import UUID

import pytest
from cad2gis.scene.service import SceneError


def table_service(tmp_path, rows):
    from cad2gis.scene.conversion_bridge import ConversionService, TableResource

    root = tmp_path / "sources"
    root.mkdir()
    source = root / "survey.csv"
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=["id", "code", "x", "y", "units", "vendor"]
        )
        writer.writeheader()
        writer.writerows(rows)
    service = ConversionService(
        project_uuid=UUID(int=701),
        scene_uuid=UUID(int=702),
        resource_root=root,
        scratch_root=tmp_path / "scratch",
        actor_id="designer",
        sample_kind="SYNTHETIC_TEST",
        resources=[
            TableResource(
                source_ref="table",
                source_id=UUID(int=703),
                dataset_id="persisted-table",
                path="survey.csv",
                source_epsg=3857,
                crs_confirmed=True,
                object_type="IMB",
                identity_field="id",
                x_field="x",
                y_field="y",
                mapping={"code": "code", "households": "units"},
            )
        ],
    )
    return service, source


def row(**changes):
    value = {
        "id": "source-row-1",
        "code": "BUILDING-01",
        "x": "10",
        "y": "20",
        "units": "NR",
        "vendor": "FUTURE_VALUE",
    }
    value.update(changes)
    return value


def test_csv_actual_preview_preserves_unknowns_and_row_evidence(tmp_path):
    service, source = table_service(tmp_path, [row(), row(id="row-2", units="12")])
    before = source.read_bytes()
    result = service.prepare(
        "table", source_epsg=3857, target_epsg=4326, crs_confirmed=True
    )
    package = service.open(result.preview_id).snapshot.package
    assert len(package.objects) == 2
    assert result.layer_counts["IMB"] == 2
    assert all(x.state == "DERIVED" for x in package.objects)
    unknown = next(
        x for x in package.objects if x.properties["source_row_key"] == "source-row-1"
    )
    assert unknown.properties["raw_fields"]["vendor"] == "FUTURE_VALUE"
    assert unknown.properties["raw_fields"]["units"] == "NR"
    assert unknown.properties["normalized_fields"]["households"] is None
    assert any(
        x.source_entity_id == "source-row-1"
        and x.raw_value == "NR"
        and x.normalized_value is None
        for x in package.evidence
    )
    assert source.read_bytes() == before
    assert "TABLE_NUMERIC_VALUE_UNKNOWN" in {x.rule_id for x in package.issues}
    assert package.manifest.project_crs == "EPSG:4326"


def test_csv_code_rename_keeps_row_identity(tmp_path):
    service, source = table_service(tmp_path, [row(units="12")])
    first = service.prepare(
        "table", source_epsg=3857, target_epsg=3857, crs_confirmed=True
    )
    source.write_text(
        source.read_text().replace("BUILDING-01", "RENAMED"), encoding="utf-8"
    )
    second = service.prepare(
        "table", source_epsg=3857, target_epsg=3857, crs_confirmed=True
    )
    assert (
        first.snapshot.package.objects[0].fw_uuid
        == second.snapshot.package.objects[0].fw_uuid
    )
    assert first.business_digest != second.business_digest


@pytest.mark.parametrize("rows", [[row(), row()], [row(x="NR")]])
def test_duplicate_row_identity_or_unknown_coordinates_refused(tmp_path, rows):
    service, _ = table_service(tmp_path, rows)
    with pytest.raises(SceneError):
        service.prepare("table", source_epsg=3857, target_epsg=3857, crs_confirmed=True)
    assert not list((service.scratch_root / "previews").iterdir())


def write_xlsx(path, rows):
    import zipfile
    from xml.sax.saxutils import escape

    worksheet = []
    for r_index, values in enumerate(rows, start=1):
        cells = []
        for c_index, value in enumerate(values):
            coordinate = chr(65 + c_index) + str(r_index)
            if isinstance(value, dict):
                cell = f'<c r="{coordinate}"><f>{escape(value["formula"])}</f><v>{value["cached"]}</v></c>'
            elif type(value) is bool:
                cell = f'<c r="{coordinate}" t="b"><v>{int(value)}</v></c>'
            elif value == "#REF!":
                cell = f'<c r="{coordinate}" t="e"><v>#REF!</v></c>'
            elif isinstance(value, (int, float)):
                cell = f'<c r="{coordinate}"><v>{value}</v></c>'
            else:
                cell = f'<c r="{coordinate}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'
            cells.append(cell)
        worksheet.append(f'<row r="{r_index}">' + "".join(cells) + "</row>")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        )
        archive.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Survey" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            + "".join(worksheet)
            + "</sheetData></worksheet>",
        )


def test_xlsx_formula_is_retained_without_using_cached_value(tmp_path):
    from cad2gis.scene.conversion_bridge import TableResource

    service, source = table_service(tmp_path, [])
    source = source.with_suffix(".xlsx")
    write_xlsx(
        source,
        [
            ["id", "code", "x", "y", "units", "vendor"],
            ["row-1", "001", 10, 20, {"formula": "1+2", "cached": 3}, "未确认"],
        ],
    )
    before = source.read_bytes()
    resource = service.resources["table"].to_record()
    resource.update(kind="XLSX", path="survey.xlsx", sheet_name="Survey")
    service.resources["table"] = TableResource.model_validate(resource)
    result = service.prepare(
        "table", source_epsg=3857, target_epsg=3857, crs_confirmed=True
    )
    obj = service.open(result.preview_id).snapshot.package.objects[0]
    assert obj.code == "001"
    assert obj.properties["raw_fields"]["units"] == "=1+2"
    assert obj.properties["normalized_fields"]["households"] is None
    assert obj.properties["source_cells"]["units"]["cell"] == "E2"
    assert obj.properties["source_cells"]["units"]["data_type"] == "f"
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    "column,value,reason",
    [
        (0, {"formula": '"row-1"', "cached": 1}, "TABLE_IDENTITY_AMBIGUOUS"),
        (0, "#REF!", "TABLE_IDENTITY_AMBIGUOUS"),
        (2, True, "TABLE_COORDINATES_UNKNOWN"),
        (3, False, "TABLE_COORDINATES_UNKNOWN"),
        (2, {"formula": "1+2", "cached": 3}, "TABLE_COORDINATES_UNKNOWN"),
        (3, "#REF!", "TABLE_COORDINATES_UNKNOWN"),
    ],
)
def test_xlsx_identity_and_coordinates_require_scalar_cells(
    tmp_path, column, value, reason
):
    from cad2gis.scene.conversion_bridge import ConversionJob, TableResource
    from cad2gis.scene.table_conversion import project_table

    root = tmp_path
    (root / "input").mkdir()
    values = ["row-1", "001", 10, 20, 3, "source"]
    values[column] = value
    write_xlsx(
        root / "input" / "survey.xlsx",
        [["id", "code", "x", "y", "units", "vendor"], values],
    )
    resource = TableResource(
        source_ref="table",
        source_id=UUID(int=703),
        dataset_id="test",
        path="survey.xlsx",
        kind="XLSX",
        sheet_name="Survey",
        object_type="IMB",
        identity_field="id",
        x_field="x",
        y_field="y",
        mapping={"code": "code", "households": "units"},
    )
    job = ConversionJob(
        project_uuid=UUID(int=701),
        scene_uuid=UUID(int=702),
        actor_id="test",
        sample_kind="SYNTHETIC_TEST",
        resource=resource,
        source_sha256="a" * 64,
        config_digest="b" * 64,
        engine_digest="c" * 64,
        source_epsg=3857,
        target_epsg=3857,
    )
    with pytest.raises(SceneError) as exc:
        project_table(root, job, write=False)
    assert exc.value.details["reason"] == reason
