from __future__ import annotations

import json
import hashlib
import zipfile
from dataclasses import replace
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest

from cad2gis.survey_scenarios import ScenarioError
from scripts.freeze_design_input import BUSINESS_LAYERS


def _write(root: Path, projected, policy):
    from cad2gis.survey_scenarios import write_survey_scenario_package

    return write_survey_scenario_package(projected, policy, root)


def _portable_sources(root: Path) -> tuple[Path, Path]:
    style_dir = root / "styles"
    style_dir.mkdir()
    for layer in BUSINESS_LAYERS:
        (style_dir / f"{layer}.qml").write_text(f"<qml layer='{layer}'/>", encoding="utf-8")
        (style_dir / f"{layer}.qmd").write_text(f"<qmd layer='{layer}'/>", encoding="utf-8")
    template = root / "template.qgz"
    qgs = "<qgis projectname='Old'><title>Old</title><projectlayers>" + "".join(
        f"<maplayer><id>{layer}</id><datasource>./{layer}.shp</datasource></maplayer>"
        for layer in BUSINESS_LAYERS
    ) + "</projectlayers></qgis>"
    with zipfile.ZipFile(template, "w") as archive:
        archive.writestr("old.qgs", qgs)
    return style_dir, template


def _assert_code(code: str, action) -> None:
    with pytest.raises(ScenarioError) as exc_info:
        action()
    assert exc_info.value.code == code


def test_writer_separates_public_input_and_hidden_truth(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_evaluation_truth, load_public_survey_input

    root = tmp_path / "scenario"
    manifest = _write(root, projected, policy)
    public = load_public_survey_input(root / "input" / "manifest.json")
    truth = load_evaluation_truth(root)

    assert set(public.layers) == set(BUSINESS_LAYERS)
    assert public.layers["IMB"]["BPE_CODE"].isna().all()
    assert truth.layers["BOITE"].empty is False
    assert manifest["semantic_digest"] == projected.semantic_digest
    assert set(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()) == {
        "README.md",
        "expected_checks.json",
        "hidden_truth/full_design.gpkg",
        "hidden_truth/object_correspondence.json",
        "input/evidence.jsonl",
        "input/imb_survey_register.csv",
        "input/demand_register.csv",
        "input/survey_context.json",
        "input/manifest.json",
        "input/survey_input.gpkg",
        "manifest.json",
    }


def test_writer_exports_hash_verified_multisource_survey_tables(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    input_dir = root / "input"
    imb_path = input_dir / "imb_survey_register.csv"
    demand_path = input_dir / "demand_register.csv"
    context_path = input_dir / "survey_context.json"
    public = load_public_survey_input(input_dir / "manifest.json")
    manifest = json.loads((input_dir / "manifest.json").read_text(encoding="utf-8"))

    assert imb_path.read_bytes().startswith(b"\xef\xbb\xbf")
    imb = pd.read_csv(imb_path, encoding="utf-8-sig")
    demand = pd.read_csv(demand_path, encoding="utf-8-sig")
    context = json.loads(context_path.read_text(encoding="utf-8"))
    assert len(imb) == len(projected.public_layers["IMB"]) == len(demand)
    assert demand["NB_LOC_TOT"].tolist() == (
        demand["NB_LOC_RES"] + demand["NB_LOC_PRO"]
    ).tolist()
    assert imb["BPE_CODE"].isna().all()
    assert context["masked_fields"] == ["IMB.BPE_CODE"]
    assert {item["role"] for item in manifest["files"]} >= {
        "PUBLIC_IMB_REGISTER",
        "PUBLIC_DEMAND_REGISTER",
        "PUBLIC_SURVEY_CONTEXT",
    }
    assert public.imb_register is not None and len(public.imb_register) == len(imb)
    assert public.demand_register is not None and len(public.demand_register) == len(demand)
    assert public.survey_context is not None


def test_public_loader_rejects_tampered_survey_register(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    with (root / "input" / "imb_survey_register.csv").open("a", encoding="utf-8") as handle:
        handle.write("tampered\n")

    _assert_code(
        "PACKAGE_HASH_MISMATCH",
        lambda: load_public_survey_input(root / "input" / "manifest.json"),
    )


def _rehash_public_record(manifest_path: Path, role: str, payload_path: Path) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    record = next(item for item in manifest["files"] if item["role"] == role)
    record["size"] = payload_path.stat().st_size
    record["sha256"] = hashlib.sha256(payload_path.read_bytes()).hexdigest().upper()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


def test_public_loader_rejects_rehashed_unbalanced_demand_register(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    input_dir = root / "input"
    demand_path = input_dir / "demand_register.csv"
    demand = pd.read_csv(demand_path, encoding="utf-8-sig")
    demand.loc[0, "NB_LOC_TOT"] = 999
    demand.to_csv(demand_path, index=False, encoding="utf-8-sig", lineterminator="\n")
    manifest_path = input_dir / "manifest.json"
    _rehash_public_record(manifest_path, "PUBLIC_DEMAND_REGISTER", demand_path)

    _assert_code("PACKAGE_HASH_MISMATCH", lambda: load_public_survey_input(manifest_path))


def test_public_loader_rejects_rehashed_invalid_survey_context(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    input_dir = root / "input"
    context_path = input_dir / "survey_context.json"
    context_path.write_text("[]\n", encoding="utf-8")
    manifest_path = input_dir / "manifest.json"
    _rehash_public_record(manifest_path, "PUBLIC_SURVEY_CONTEXT", context_path)

    _assert_code("PACKAGE_HASH_MISMATCH", lambda: load_public_survey_input(manifest_path))


def test_empty_layers_keep_schema_and_crs_round_trip(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    public = load_public_survey_input(root / "input" / "manifest.json")

    for layer in set(BUSINESS_LAYERS) - {"SITE", "IMB"}:
        assert public.layers[layer].empty
        assert tuple(public.layers[layer].columns) == tuple(projected.public_layers[layer].columns)
        assert public.layers[layer].crs.to_string().upper() == "EPSG:4326"


def test_existing_destination_is_rejected(tmp_path, projected, policy) -> None:
    root = tmp_path / "scenario"
    root.mkdir()
    _assert_code("PACKAGE_EXISTS", lambda: _write(root, projected, policy))


def test_scenario_mutation_during_write_is_rejected(tmp_path, projected, policy, monkeypatch) -> None:
    import cad2gis.survey_scenarios.writers as writers

    original = writers._write_geopackage
    calls = 0

    def mutate_after_write(path, layers):
        nonlocal calls
        original(path, layers)
        calls += 1
        if calls == 1:
            projected.public_layers["IMB"].loc[0, "CODE"] = "MUTATED-DURING-WRITE"

    monkeypatch.setattr(writers, "_write_geopackage", mutate_after_write)
    _assert_code(
        "SOURCE_CHANGED_DURING_WRITE",
        lambda: writers.write_survey_scenario_package(projected, policy, tmp_path / "scenario"),
    )


def test_payload_hash_mismatch_is_rejected(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    with (root / "input" / "evidence.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("{}\n")
    _assert_code(
        "PACKAGE_HASH_MISMATCH",
        lambda: load_public_survey_input(root / "input" / "manifest.json"),
    )


@pytest.mark.parametrize("reference", ["C:/outside/survey_input.gpkg", "../hidden_truth/full_design.gpkg"])
def test_unsafe_public_reference_is_rejected(tmp_path, projected, policy, reference) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    manifest_path = root / "input" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0]["path"] = reference
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _assert_code("PUBLIC_REFERENCE_UNSAFE", lambda: load_public_survey_input(manifest_path))


def test_symlinked_public_payload_is_rejected(tmp_path, projected, policy, monkeypatch) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    target = root / "input" / "survey_input.gpkg"
    original = Path.is_symlink

    def reports_payload_as_symlink(path: Path) -> bool:
        return path == target or original(path)

    monkeypatch.setattr(Path, "is_symlink", reports_payload_as_symlink)
    _assert_code(
        "PUBLIC_REFERENCE_UNSAFE",
        lambda: load_public_survey_input(root / "input" / "manifest.json"),
    )


def test_public_manifest_hidden_truth_role_is_rejected(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    manifest_path = root / "input" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0]["role"] = "HIDDEN_TRUTH"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _assert_code("PUBLIC_TRUTH_LEAKAGE", lambda: load_public_survey_input(manifest_path))


def test_public_manifest_requires_exactly_two_unique_roles(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input

    root = tmp_path / "scenario"
    _write(root, projected, policy)
    manifest_path = root / "input" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"].append(dict(manifest["files"][0]))
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    _assert_code("PACKAGE_HASH_MISMATCH", lambda: load_public_survey_input(manifest_path))


def test_portable_package_hashes_every_public_artifact(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input, write_survey_scenario_package

    style_dir, template = _portable_sources(tmp_path)
    root = tmp_path / "scenario"
    root_manifest = write_survey_scenario_package(
        projected,
        policy,
        root,
        style_dir=style_dir,
        qgz_template=template,
    )
    public = load_public_survey_input(root / "input" / "manifest.json")
    public_manifest = json.loads((root / "input" / "manifest.json").read_text(encoding="utf-8"))
    public_paths = {item["path"] for item in public_manifest["files"]}
    root_paths = {item["path"] for item in root_manifest["files"]}
    expected_portable = {
        f"Shape/{layer}{suffix}"
        for layer in BUSINESS_LAYERS
        for suffix in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qml", ".qmd")
    } | {"Shape/fixture.qgz"}

    assert public.scenario_id == "fixture"
    assert expected_portable.issubset(public_paths)
    assert {f"input/{path}" for path in expected_portable}.issubset(root_paths)


def test_portable_public_manifest_rejects_tampered_sidecar(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input, write_survey_scenario_package

    style_dir, template = _portable_sources(tmp_path)
    root = tmp_path / "scenario"
    write_survey_scenario_package(
        projected,
        policy,
        root,
        style_dir=style_dir,
        qgz_template=template,
    )
    with (root / "input" / "Shape" / "SITE.qml").open("a", encoding="utf-8") as handle:
        handle.write("tamper")
    _assert_code(
        "PACKAGE_HASH_MISMATCH",
        lambda: load_public_survey_input(root / "input" / "manifest.json"),
    )


def test_portable_public_manifest_rejects_hidden_optional_role(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input, write_survey_scenario_package

    style_dir, template = _portable_sources(tmp_path)
    root = tmp_path / "scenario"
    write_survey_scenario_package(
        projected,
        policy,
        root,
        style_dir=style_dir,
        qgz_template=template,
    )
    manifest_path = root / "input" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][2]["role"] = "HIDDEN_PRESENTATION"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _assert_code("PUBLIC_TRUTH_LEAKAGE", lambda: load_public_survey_input(manifest_path))


def test_public_loader_rejects_rehashed_unsafe_qgz(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import load_public_survey_input, write_survey_scenario_package

    style_dir, template = _portable_sources(tmp_path)
    root = tmp_path / "scenario"
    write_survey_scenario_package(
        projected,
        policy,
        root,
        style_dir=style_dir,
        qgz_template=template,
    )
    qgz = root / "input" / "Shape" / "fixture.qgz"
    with zipfile.ZipFile(qgz) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    qgs_name = next(name for name in members if name.endswith(".qgs"))
    members[qgs_name] = members[qgs_name].replace(b"./SITE.shp", b"C:/private/SITE.shp")
    with zipfile.ZipFile(qgz, "w") as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)

    manifest_path = root / "input" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    record = next(item for item in manifest["files"] if item["role"] == "PUBLIC_QGIS_PROJECT")
    record["size"] = qgz.stat().st_size
    record["sha256"] = hashlib.sha256(qgz.read_bytes()).hexdigest().upper()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    _assert_code("QGIS_TEMPLATE_UNSAFE", lambda: load_public_survey_input(manifest_path))


def test_transformations_are_serialized_and_hashed(tmp_path, projected, policy) -> None:
    from cad2gis.survey_scenarios import TransformationRecord, write_survey_scenario_package

    transformed = replace(
        projected,
        transformations=(
            TransformationRecord(
                "IMB",
                "IMB-1",
                "MASK_OPTIONAL_FIELD",
                "TEST_RULE",
                (("field", "TYPE"),),
            ),
        ),
    )
    root = tmp_path / "scenario"
    root_manifest = write_survey_scenario_package(transformed, policy, root)
    public_manifest = json.loads((root / "input" / "manifest.json").read_text(encoding="utf-8"))

    assert any(item["role"] == "PUBLIC_TRANSFORMATIONS" for item in public_manifest["files"])
    assert any(item["path"] == "input/transformations.json" for item in root_manifest["files"])


def test_geopackage_preserves_source_field_named_fid(tmp_path, projected) -> None:
    from cad2gis.survey_scenarios.writers import _write_geopackage

    layers = {}
    for layer, source in projected.public_layers.items():
        frame = source.copy()
        frame.insert(0, "fid", pd.Series(range(1, len(frame) + 1), index=frame.index, dtype="int64"))
        layers[layer] = frame

    path = tmp_path / "fid-field.gpkg"
    _write_geopackage(path, layers)

    for layer in BUSINESS_LAYERS:
        loaded = gpd.read_file(path, layer=layer)
        assert "fid" in loaded.columns
