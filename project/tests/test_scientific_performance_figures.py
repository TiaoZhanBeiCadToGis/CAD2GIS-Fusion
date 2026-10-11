import json

from PIL import Image

from cad2gis.scientific_performance_figures import (
    build_complexity_rows,
    build_default_countries,
    load_audited_counts,
    render_scientific_figure_bundle,
)


def test_load_audited_counts_reads_all_complexity_metrics(tmp_path):
    report_path = tmp_path / "report.json"
    report_path.write_text(
        json.dumps(
            {
                "counters": {
                    "cad_entities_total": 6940,
                    "input_primitives": 5354,
                    "cleaned_primitives": 10136,
                    "annotations": 1364,
                    "output_features": 971,
                },
                "object_assembly": {"objects_total": 6468},
            }
        ),
        encoding="utf-8",
    )

    assert load_audited_counts(report_path) == {
        "cad_entities": 6940,
        "input_primitives": 5354,
        "cleaned_primitives": 10136,
        "annotations": 1364,
        "processing_objects": 6468,
        "output_features": 971,
    }


def test_build_complexity_rows_preserves_counts_and_computes_ratios():
    rows = build_complexity_rows(
        morocco={
            "cad_entities": 1046,
            "input_primitives": 539,
            "cleaned_primitives": 666,
            "annotations": 506,
            "processing_objects": 666,
            "output_features": 125,
        },
        indonesia={
            "cad_entities": 6940,
            "input_primitives": 5354,
            "cleaned_primitives": 10136,
            "annotations": 1364,
            "processing_objects": 6468,
            "output_features": 971,
        },
    )

    assert rows[0] == {
        "key": "cad_entities",
        "label": "源CAD实体",
        "morocco": 1046,
        "indonesia": 6940,
        "ratio": 6.63,
    }
    assert rows[-1]["key"] == "output_features"
    assert rows[-1]["ratio"] == 7.77
    assert {row["key"] for row in rows} == {
        "cad_entities",
        "input_primitives",
        "cleaned_primitives",
        "annotations",
        "processing_objects",
        "output_features",
    }


def test_render_scientific_bundle_exports_three_standalone_figures(tmp_path):
    countries = {
        "morocco": {
            "label": "摩洛哥",
            "cad_entities": 1046,
            "input_primitives": 539,
            "cleaned_primitives": 666,
            "annotations": 506,
            "processing_objects": 666,
            "output_features": 125,
            "median_seconds": 28.76,
            "p95_seconds": 31.09,
            "median_memory_mib": 418.04,
            "p95_memory_mib": 418.53,
            "stages": [("解析源CAD", 9.4), ("写出成果包", 2.0), ("项目字段收敛", 1.9)],
        },
        "indonesia": {
            "label": "印尼",
            "cad_entities": 6940,
            "input_primitives": 5354,
            "cleaned_primitives": 10136,
            "annotations": 1364,
            "processing_objects": 6468,
            "output_features": 971,
            "median_seconds": 125.92,
            "p95_seconds": 129.35,
            "median_memory_mib": 551.72,
            "p95_memory_mib": 552.50,
            "stages": [("项目字段收敛", 55.0), ("几何预处理", 25.0), ("解析源CAD", 11.5)],
        },
    }

    outputs = render_scientific_figure_bundle(
        countries=countries,
        output_dir=tmp_path / "out",
        dpi=72,
    )

    expected_stems = {"fig1_complexity", "fig2_stage_bottlenecks", "fig3_resources"}
    assert {path.stem for path in outputs} == expected_stems
    assert {path.suffix for path in outputs} == {".svg", ".pdf", ".png"}
    assert len(outputs) == 9

    for stem in expected_stems:
        svg = (tmp_path / "out" / f"{stem}.svg").read_text(encoding="utf-8")
        assert "<text" in svg
        assert Image.open(tmp_path / "out" / f"{stem}.png").width >= 450


def test_default_countries_loads_versioned_benchmark_summary(tmp_path):
    reports = {
        "Morocco": "AGA-Al Baraka TR2-含坐标系_report.json",
        "Indonesia": "APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO_report.json",
    }
    for index, (country, filename) in enumerate(reports.items(), start=1):
        path = tmp_path / "project" / "data" / "output" / "final" / country / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "counters": {
                        "cad_entities_total": 100 * index,
                        "input_primitives": 90 * index,
                        "cleaned_primitives": 80 * index,
                        "annotations": 70 * index,
                        "output_features": 60 * index,
                    },
                    "object_assembly": {"objects_total": 50 * index},
                }
            ),
            encoding="utf-8",
        )
    benchmark = tmp_path / "benchmark.json"
    benchmark.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "countries": {
                    "morocco": {
                        "label": "摩洛哥",
                        "median_seconds": 12.3,
                        "p95_seconds": 13.4,
                        "median_memory_mib": 210.0,
                        "p95_memory_mib": 220.0,
                        "stages": [["解析源CAD", 4.0]],
                    },
                    "indonesia": {
                        "label": "印尼",
                        "median_seconds": 45.6,
                        "p95_seconds": 48.0,
                        "median_memory_mib": 330.0,
                        "p95_memory_mib": 350.0,
                        "stages": [["字段收敛", 15.0]],
                    },
                },
                "metadata": {"benchmark_runs": 10},
            }
        ),
        encoding="utf-8",
    )

    countries = build_default_countries(tmp_path, benchmark_path=benchmark)

    assert countries["morocco"]["cad_entities"] == 100
    assert countries["morocco"]["median_seconds"] == 12.3
    assert countries["indonesia"]["cad_entities"] == 200
    assert countries["indonesia"]["p95_memory_mib"] == 350.0
