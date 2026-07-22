# CAD2GIS-Fusion

Rule-first FTTH CAD-to-GIS semantic conversion and validation baseline.

> **Research status — v0.1 prototype.** The repository has a reproducible synthetic DXF smoke test that produces a valid GeoPackage plus JSON/HTML reports. It has **not** yet been evaluated on a frozen, paired real-world FTTH CAD/GIS benchmark. No real-data accuracy number, including the contest target of 90%, is claimed here.

## Abstract

CAD2GIS-Fusion converts selected entities in an engineering DXF drawing into an FTTH-oriented GIS representation. The baseline separates deterministic geometry processing from domain semantics: `ezdxf` parses CAD entities and inventories unsupported types, conservative preprocessing preserves provenance, an FTTH profile maps entities into eight candidate business layers, topology logic links cables to sites/boxes, and validators produce auditable findings. An optional OpenAI-compatible LLM can propose mappings for grouped unknown signatures, but the baseline runs with LLM disabled and never lets a model create coordinates or final topology.

The current target schema contains `IMB`, `SITE`, `BOITE`, `CABLE`, `PTECH`, `INFRASTRUCTURE`, `ZNRO`, and `ZPM`. The first six are primarily direct CAD mappings; `ZNRO` and `ZPM` require an explicit boundary or auditable topology/ownership derivation and are not fabricated from a hub/FDT point. Only non-empty layers are written to the GeoPackage.

## What is implemented

| Component          | Current implementation                                                                                                                  | Verification                     |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------- |
| DWG→DXF conversion | AutoCAD accoreconsole (primary), ODA File Converter / LibreDWG (fallback); automatic detection, ConversionRecord provenance             | Unit + integration test          |
| DXF ingestion      | POINT, LINE, LWPOLYLINE, POLYLINE, INSERT, TEXT, MTEXT, CIRCLE, ARC, ELLIPSE, SPLINE, 3DFACE, SOLID, TRACE                              | Unit + integration test          |
| CAD inventory      | Counts every model-space entity and reports unsupported types instead of silently dropping them                                         | Unit + JSON assertion            |
| Provenance         | Source path, SHA-256, CAD Handle, source layer, block metadata                                                                          | JSON report/GPKG fields          |
| Preflight          | Empty/short geometry checks, tolerance-based duplicate detection, validity findings                                                     | Unit test                        |
| Text association   | Nearest labels; line labels ranked from line midpoint                                                                                   | Integration test                 |
| FTTH mapping       | Exact target layers, reviewed aliases, committee-sample term heuristics, subtype/code/capacity/REF_PM extraction, layout-name filtering | Unit + integration test          |
| Topology           | CABLE endpoint matching to SITE/BOITE within configured tolerance                                                                       | GPKG value assertions            |
| Validation         | Geometry/required fields, CODE uniqueness, REF_PM, cable references/positions, ZPM containment                                          | JSON/HTML findings               |
| Output             | Multi-layer GPKG, complete JSON evidence report, compact HTML report                                                                    | Integration test                 |
| Optional LLM       | Unknown-signature grouping, JSON-schema request, persistent cache, mandatory review flag                                                | Fake-resolver boundary test only |
| API                | Local FastAPI health and conversion endpoints                                                                                           | Health test                      |
| QGIS               | Minimal source-checkout adapter                                                                                                         | Not yet tested inside QGIS       |
| Progress           | Optional ingest/normalize/map/resolve/validate/write stage callback; CLI `--verbose` display                                            | Integration test                 |

## Method

```text
DWG/DXF
 ├─ [DWG only] preprocess: accoreconsole/ODA/LibreDWG → DXF + ConversionRecord
 └─ DXF
     └─ ingest: entity inventory + supported geometry + source Handle/SHA-256
         └─ normalize: conservative checks + label association
             └─ map: FTTH profile and deterministic evidence rules
                 ├─ optional LLM: grouped unknown signatures only
                 └─ topology: cable endpoint/reference enrichment
                     └─ validate: schema + reference + spatial findings
                         └─ write: GPKG + JSON + HTML
```

The LLM branch is not on the critical path. With `llm.enabled: false`, the entire implemented pipeline remains runnable offline.

## How the previous team baseline is retained

The former `CAD2GIS-Fusion_previous` tree has been consolidated rather than kept as a second runnable project:

- its QGIS conversion plugin and GPL-3.0-or-later license are retained under `vendor/cad_to_gis_convert/` as a read-only comparison baseline, with one existing portability patch for discovering ODA under Windows environment-defined install roots;
- its useful architecture ideas are represented in the current rule-first mapping, constrained LLM boundary, review queue, validation report, entity inventory, broader curve/face ingestion, and progress callback;
- planned-only modules and unverified performance claims were not copied into the implementation status;
- project-owned logic remains under `src/cad2gis/`, so the third-party boundary stays visible pending a release-license decision.

## Installation

### Requirements

- Windows PowerShell commands are shown below; the package itself supports Python 3.10+.
- Python 3.13 is the environment currently tested in this workspace.
- AutoCAD (accoreconsole.exe) is auto-detected for DWG→DXF conversion; ODA File Converter or LibreDWG can serve as fallbacks.

### Reproducible environment

Recommended Windows setup from the repository root:

```powershell
cd project
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

The script discovers the project directory from its own location; it contains no repository-specific absolute path. The equivalent manual commands are:

```powershell
# 先在终端进入仓库根目录，然后：
cd project
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -r requirements-llm.txt -r requirements-api.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
```

The existing workspace already contains this isolated `.venv`. It is ignored by Git and must be recreated on another machine.

## Reproduce the synthetic smoke test

Recommended one-command run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_demo.ps1
```

The equivalent two manual steps are shown below.

Generate a tiny, non-benchmark DXF:

```powershell
.\.venv\Scripts\python.exe scripts\make_demo_dxf.py
```

Run the installed CLI:

```powershell
.\.venv\Scripts\cad2gis.exe data\sample\synthetic_ftth.dxf `
  --crs EPSG:3857 `
  --output-dir data\output\synthetic_smoke `
  --verbose
```

Expected artifacts:

```text
data/output/synthetic_smoke/
├── synthetic_ftth_ftth.gpkg
├── synthetic_ftth_report.json
└── synthetic_ftth_report.html
```

The audited run on 2026-07-17 produced:

| Item                        | Observed value                            |
| --------------------------- | ----------------------------------------- |
| Parsed supported primitives | 6                                         |
| Mapped GIS features         | 3                                         |
| GPKG layers                 | SITE, BOITE, CABLE                        |
| CABLE fields                | CODE=CABLE-001, CAPACITE=16, REF_PM=PM-01 |
| CABLE topology              | ORIGINE=PM-01, EXTREMITE=PBO-001          |
| Validation errors           | 0                                         |
| Validation warnings         | 6                                         |

The six warnings are expected: the synthetic file omits several mandatory delivery fields and has no ZPM. Passing this smoke test proves file parsing, mapping, topology, writing, and report plumbing—not real-world semantic accuracy.

## Run on a candidate engineering drawing

### DXF

```powershell
.\.venv\Scripts\cad2gis.exe data\sample\project_a.dxf `
  --crs EPSG:XXXX `
  --output-dir data\output\project_a
```

Use the actual source CRS. Ordinary DXF files do not provide a trustworthy EPSG code, so the program does not guess one.

### DWG input (automatic conversion)

The CLI accepts `.dwg` files directly. When a DWG is detected, the preprocessor automatically converts it to DXF before entering the standard pipeline:

1. **Detection** — `DWGConverter.detect()` searches for an available converter in priority order: AutoCAD `accoreconsole.exe` (found via registry, COM CLSID, or drive scan) → COM registration → ODA File Converter → LibreDWG `dwg2dxf`.
2. **Conversion** — `accoreconsole.exe` runs headlessly with a `DXFOUT` script, avoiding COM Automation's `RPC_E_CALL_REJECTED` fatal crash. The converted DXF enters the normal pipeline unchanged.
3. **Provenance** — A `ConversionRecord` captures converter name/version, source/converted SHA-256, actual DXF version, duration, and warnings. This record appears in both JSON (`dwg_conversion` field) and HTML reports.
4. **No reader changes** — `CADReader` still only accepts DXF; the DWG→DXF step is a transparent preprocessing layer.

```powershell
.\.venv\Scripts\cad2gis.exe drawing.dwg `
  --crs EPSG:3857 `
  --output-dir data\output\dwg_result `
  --verbose
```

The `dwg` section in `config/default_config.yaml` controls `converter_preference` (auto/autocad/oda/libredwg), `dxf_version`, `autocad_progid`, `oda_path`, and `delete_temp_dxf`.

The third-party plugin under `vendor/` contains an older ODA-based DWG conversion baseline; it is not wired into the standalone pipeline and is not covered by current tests.

## Inputs and outputs

### Input boundary

- Model-space DXF, or DWG (auto-converted to DXF via accoreconsole/ODA/LibreDWG).
- Every model-space entity is counted. Unsupported types are skipped from mapping but listed by type and count in both reports.
- INSERT is represented by its insertion point and preserves block attributes, rotation, and scale. Nested block geometry is not expanded by the core reader.
- LWPOLYLINE bulges, CIRCLE, ARC, ELLIPSE, and SPLINE are flattened using the configurable `ingest.curve_flattening_distance`; this remains an approximation.
- 3DFACE, SOLID, and TRACE are read as 2D polygons. Z values are currently discarded.
- HATCH, DIMENSION, LEADER/MLEADER, XREF, XData, paper space, nested block expansion, and general 3D entities are not yet implemented in the core reader.

### GeoPackage

Each non-empty FTTH target layer is written separately. Besides extracted business attributes, output features contain:

- `feature_id`
- `confidence`
- `review_required`
- `source_handles`
- `evidence`
- `_source_layer`
- `_source_handle`

### Reports

- JSON is the complete machine-readable result, including features, evidence, review queue, counters, and findings.
- JSON and HTML both include the CAD entity inventory and unsupported-type counts.
- HTML is a compact human-readable summary and currently shows at most 100 findings.
- Warnings do not make the command fail. Users must inspect both error and warning counts.

## Configuration and FTTH profile

| File                                          | Purpose                                                   |
| --------------------------------------------- | --------------------------------------------------------- |
| `config/default_config.yaml`                  | Paths, CRS, geometric tolerances, LLM switch              |
| `config/profiles/ftth/schema.yaml`            | Eight target layers and required fields                   |
| `config/profiles/ftth/aliases.yaml`           | Reviewed layer/block aliases and text patterns            |
| `config/profiles/ftth/rules.yaml`             | Rule catalogue derived from available validation material |
| `config/profiles/ftth/llm_output.schema.json` | Allowed LLM response structure                            |

Important: v0.1 code implements a tested subset of `rules.yaml`; the YAML file is not yet a fully generic executable DSL. Only aliases confirmed by drawing evidence or human review should enter the committed profile.

`ingest.curve_flattening_distance` is expressed in source drawing units. Reduce it for denser curve approximation and increase it for smaller/faster output; select it only after confirming the drawing unit and required positional tolerance.

The committee FTTH plan image is used only to seed generic term patterns, not as proof of actual DWG layer/block names. Current subtype extraction covers FDT/FAT/OTB/closure/splitter/ONT, central office/HUB/OLT, pole/handhole/pedestal, and feeder/distribution/drop cable terms. ONT is temporarily emitted as a `BOITE` subtype rather than merged with `IMB`; a future terminal table would require a versioned schema change. Construction methods become route attributes when associated with CABLE/INFRASTRUCTURE. Border, frame, title, legend, revision, signature, and north-arrow layer/block names are filtered. The LLM boundary also rejects a target whose required geometry type differs from the source candidate, so a device point cannot become a ZPM polygon.

## Optional LLM resolver

Copy the default configuration to an ignored local file and edit only the local copy:

```powershell
Copy-Item config\default_config.yaml config\local_llm.yaml
```

Set `llm.enabled`, `base_url`, and `model`, then place the API key in the environment variable named by `api_key_env`. Run with:

```powershell
.\.venv\Scripts\cad2gis.exe input.dxf --config config\local_llm.yaml --crs EPSG:XXXX --enable-llm
```

The current automated test uses a fake resolver. No local Qwen/DeepSeek model and no paid endpoint has yet been benchmarked end to end. LLM responses remain `review_required=true` and cannot alter coordinates.

## Batch, API, and QGIS adapters

Batch conversion:

```powershell
.\.venv\Scripts\python.exe scripts\batch_convert.py data\sample --crs EPSG:3857
```

Local trusted-machine API:

```powershell
.\.venv\Scripts\python.exe scripts\run_api.py
```

This exposes `GET /health` and `POST /convert` on `127.0.0.1:8000`. It is a development adapter, not a hardened multi-user service; do not expose it directly to the public internet.

The QGIS adapter is under `qgis_plugin/cad2gis_fusion/`. It currently assumes access to this source checkout and has not been packaged or tested as an installable QGIS release.

## Tests and code quality

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check src tests scripts
```

Current result: 24 tests pass (excluding 4 `@pytest.mark.slow` integration tests that require real AutoCAD, and 1 pre-existing pydantic/Python 3.9 compatibility issue). The DWG converter has 14 unit tests (mock-based, no AutoCAD needed) covering detection logic, config loading, error handling, and reader regression. The 4 slow integration tests convert the committee DWG via accoreconsole and verify the full CLI end-to-end pipeline produces GPKG + reports with conversion provenance.

Run slow integration tests (requires AutoCAD installed):

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_dwg_integration.py -m slow -v
```

## Repository layout

```text
project/
├── src/cad2gis/
│   ├── contracts.py             shared IR and result contracts
│   ├── settings.py              configuration loader
│   ├── pipeline.py              end-to-end orchestration
│   ├── ingest/                  DWG→DXF converter + DXF reader
│   ├── normalize/               conservative checks and labels
│   ├── domain/ftth/             profile, mapping, topology, validation
│   ├── llm/                     optional constrained resolver
│   ├── output/                  GPKG and reports
│   └── services/                optional FastAPI adapter
├── config/                      default settings and FTTH profile
├── scripts/                     demo, batch, and API entry points
├── qgis_plugin/                 minimal source-checkout adapter
├── tests/                       unit and integration tests
├── vendor/                      third-party GPL QGIS baseline; read-only
├── data/                        ignored local input/output/ground truth
└── pyproject.toml               package and CLI definition
```

## Known limitations and research gap

- No paired real FTTH CAD/GIS benchmark has been frozen or evaluated.
- No 90% automatic conversion result has been demonstrated.
- The synthetic sample uses clean target-layer names and is much easier than real drawings.
- Only a subset of CAD entities, FTTH attributes, and business checks is implemented; the report now makes unsupported model-space types explicit.
- Text association is geometric and heuristic; leaders and explicit annotation ownership are not parsed.
- CRS is declared by the operator, not inferred.
- Empty target layers are not materialized in the GPKG.
- `ZNRO`/`ZPM` service-area generation from topology is not implemented yet; the mapper only accepts explicit compatible polygon geometry.
- Auxiliary construction symbols are not emitted as a separate `WORK_ITEM` layer in v0.1.
- DWG→DXF conversion is verified via accoreconsole on AutoCAD 2026; ODA and LibreDWG fallbacks are implemented but not yet tested on this machine.
- QGIS packaging and a real LLM endpoint remain unverified paths.

## Recommended next experiments

1. Freeze at least one paired CAD/GIS project and a project-level train/development/test split.
2. Run the CAD inventory report on each real drawing and prioritize unsupported entities by frequency and business impact.
3. Populate reviewed aliases from real drawings and add one positive/negative test per rule.
4. Evaluate geometry, class, key attributes, and topology separately.
5. Only then compare rule-only against rule-plus-local-LLM on the same frozen unknown signatures.

## Citation

There is no paper release yet. If this repository supports a submission, replace this placeholder with the final title, authors, venue, year, and archival identifier.

```bibtex
@misc{cad2gis_fusion_2026,
  title  = {CAD2GIS-Fusion: Rule-first FTTH CAD-to-GIS Semantic Conversion},
  author = {CAD2GIS-Fusion Team},
  year   = {2026},
  note   = {Prototype software}
}
```

## License and third-party code

The project-owned source does not yet have a finalized top-level license. `vendor/cad_to_gis_convert/` retains its original GPL-3.0-or-later license. Confirm the release and linkage strategy before distributing a combined binary or QGIS plugin.
