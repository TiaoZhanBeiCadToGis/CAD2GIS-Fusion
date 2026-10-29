"""A title alone cannot quarantine devices; an enclosing symbol table can."""
from pathlib import Path

import pytest
from shapely.geometry import LineString, Point

from cad2gis.input_parser import parse_dxf
from cad2gis.legend_recognizer import detect_legend_regions, legend_contains
from cad2gis.models import CADPrimitive


def table_fixture():
    def line(handle, coords):
        return CADPrimitive(handle, "LINE", "0", LineString(coords))

    items = [line("frame", [(0, 0), (120, 0), (120, 100), (0, 100), (0, 0)])]
    items += [line(f"row-{y}", [(0, y), (120, y)]) for y in (20, 40, 60, 80)]
    items += [line(f"column-{x}", [(x, 0), (x, 100)]) for x in (20, 60, 90)]
    items += [CADPrimitive(f"symbol-{i}", "INSERT", f"SYMBOL-{i}", Point(10, 10 + 10*i))
              for i in range(6)]
    items.append(CADPrimitive("real-fdt", "INSERT", "FDT", Point(200, 50)))
    return items


def test_embedded_heading_needs_bounded_grid_to_quarantine_adjacent_symbol_column():
    items = table_fixture()
    regions = detect_legend_regions(items, [], title_texts=["LEGEND"], allow_long_line_samples=True)
    assert all(legend_contains(p, regions) for p in items if p.handle.startswith("symbol-"))
    assert not legend_contains(items[-1], regions)
    assert detect_legend_regions(items, [], allow_long_line_samples=True) == []
    assert detect_legend_regions(items, [], title_texts=["LEGEND"]) == []
    without_grid = [p for p in items if p.handle.startswith("symbol-")]
    assert detect_legend_regions(without_grid, [], title_texts=["LEGEND"], allow_long_line_samples=True) == []


def test_network_crossing_vetoes_embedded_heading_grid_partition():
    items = table_fixture()
    items.append(CADPrimitive("real-route", "LINE", "FO 24 CORE", LineString([(-10, 50), (130, 50)])))
    regions = detect_legend_regions(items, [], title_texts=["LEGEND"], allow_long_line_samples=True)
    assert regions == []


def test_hutabohu_legend_fdt_and_fat_are_excluded_while_real_roots_remain():
    source = Path(__file__).parents[1]/"data/output/final/Indonesia/audit/source_evidence/source.dxf"
    if not source.is_file():
        pytest.skip("Optional original Hutabohu source evidence is not installed")
    stats = {}
    primitives, annotations = parse_dxf(str(source), stats=stats)
    title_texts = [row["text"] for row in stats["embedded_text_evidence"]]
    regions = detect_legend_regions(primitives, annotations, title_texts=title_texts, allow_long_line_samples=True)
    by_handle = {p.handle: p for p in primitives}
    assert legend_contains(by_handle["35D6"], regions)
    assert legend_contains(by_handle["35FB"], regions)
    assert legend_contains(by_handle["6668"], regions)
    assert not legend_contains(by_handle["129CA"], regions)
    assert not legend_contains(by_handle["129BD"], regions)


def test_hutabohu_physical_homepass_capability_survives_complete_legend_partition():
    """Anonymous physical FATs must authorize all houses without a legend FAT."""
    from cad2gis.capability_model import CapabilityName, CapabilityStatus
    from cad2gis.config import AppConfig
    from cad2gis.context import PipelineContext
    from cad2gis.pipeline import Pipeline
    from cad2gis.profile_layers import resolve_parsed_config

    root = Path(__file__).parents[1]
    source = root/"data/output/final/Indonesia/audit/source_evidence/source.dxf"
    original = root/"data/cad_input/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg"
    if not source.is_file() or not original.is_file():
        pytest.skip("Optional original Hutabohu source evidence is not installed")
    stats = {}
    primitives, annotations = parse_dxf(str(source), stats=stats)
    config = resolve_parsed_config(AppConfig().load(), original, primitives, annotations)
    pipeline = Pipeline(config)
    context = PipelineContext(input_path=str(original), source_epsg=3857, target_epsg=4326,
                              primitives=primitives, annotations=annotations, stats=stats)
    pipeline._stage2_preprocess(context)
    finding = context._source_capability_report.require(CapabilityName.HOMEPASS_AREA_SERVICE)
    assert finding.status is CapabilityStatus.AVAILABLE
    device_refs = {value for value in finding.evidence_refs if value.startswith("BOITE:")}
    assert len(device_refs) == 43
    assert "BOITE:35FB" not in device_refs
    assert not {"35D6", "35FB", "6668"} & {p.handle for p in context.cleaned_primitives}
    houses = [p for p in annotations if p.layer == "Home Number"]
    assert len(houses) == 682
    assert all((p.block_attrs or {}).get("layout_role") != "LEGEND" for p in houses)


@pytest.mark.parametrize("defer,expected", [(False, "CONFLICTING"), (True, "AVAILABLE")])
def test_anonymous_fat_family_defers_only_explicitly_authorized_relation_uniqueness(defer, expected):
    import yaml
    from shapely.geometry import Polygon
    from cad2gis.capability_detection import detect_source_capabilities
    from cad2gis.capability_model import CapabilityName

    family = yaml.safe_load((Path(__file__).parents[1]/"config/profile_families/homepass_fat.yaml").read_text(encoding="utf-8"))
    settings = family["settings"]
    settings["capabilities"]["homepass_area_service"]["defer_relation_uniqueness_to_resolver"] = defer
    primitives = [CADPrimitive("area", "LWPOLYLINE", "FAT AREA FDT 1", Polygon([(0,0),(10,0),(10,10),(0,10)]))]
    primitives += [CADPrimitive(str(i), "INSERT", "FAT DWG", Point(i, i), block_name="*U123") for i in (2, 4)]
    annotations = [CADPrimitive("house", "TEXT", "Home Number", Point(1,1), text_content="1")]
    report = detect_source_capabilities(primitives, annotations, settings)
    finding = report.require(CapabilityName.HOMEPASS_AREA_SERVICE)
    assert finding.status.value == expected
    assert "SERVICE_AREA_CANDIDATES:area:2,4" in finding.evidence_refs
    if defer:
        assert "SERVICE_RELATION_UNIQUENESS_DEFERRED" in finding.reason_codes
        assert "COMPLETE_UNIQUE_SERVICE_EVIDENCE" not in finding.reason_codes
