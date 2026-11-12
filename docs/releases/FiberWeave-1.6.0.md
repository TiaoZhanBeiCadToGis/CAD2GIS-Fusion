# FiberWeave 1.6.0

This QGIS technical preview consolidates the installed 1.5.15 capabilities and FTTH drawing extension into a source-built release. QGIS 3.44 is the validated target. The separate [website 1.6.0 release](../../project/docs/RELEASE.md) packages the local browser workflow.

## FTTH engineering drawing

- Open **FiberWeave → FiberWeave 功能栏 → FTTH工程绘制**, the named toolbar action, or the existing plugin menu. All routes share one persistent editor.
- The workbench entry offers new workspace, open workspace and import-current-project-copy actions. Conversion, survey and algorithm-candidate layers can be imported into a separate engineering workspace; source layers are not overwritten.
- The editor supports SITE/PTECH/BOITE/IMB placement, infrastructure drawing, cable routes, native snapping, relationship configuration, property editing, linked adjustments, undo/redo, validation and checked workspace saving.
- The editor remains a detachable window for a larger map work area. Save or explicitly close its workspace before closing QGIS or switching projects. External provider/Python writes and crash recovery are outside this editor's supported transaction guarantee.
- Detailed per-fibre splicing and automatic consumption of every new relationship side table by the route solver are not claimed.

## Existing capabilities preserved

The cold runtime preserves the installed multi-source ground preparation, Google/Esri comparison, manual surface/corridor revisions, generic project import, multi-strategy COST/LENGTH candidate evaluation and source-context policies. No route model, capacity constraints or price assumptions are deliberately changed by this release integration.

Local visual-model weights and their Python environment are external dependencies. Use reviewed GIS surfaces when inference is not configured. Source ambiguity remains pending; research results are not construction permission or engineering acceptance.

See the [Chinese local visual-model setup guide](../../project/docs/LOCAL_VISION_SETUP.md) for pinned model downloads, SHA-256 checks, Windows CPU environment installation, project configuration, and troubleshooting. This documentation update does not change the 1.6.0 plugin archive.

## Installation and optional project data

Install `releases/FiberWeave-QGIS.zip` through QGIS's Install from ZIP function, then restart QGIS to replace loaded Python modules. It installs the single `fiberweave` plugin.

The code ZIP contains the engine, cold runtime, FTTH schema/UI and vendored portable dependencies. It excludes model weights, environments, machine secrets and approximately 533 MiB of Plan/EJA02 imagery caches. Those caches are optional project data, not a prerequisite for blank FTTH drawing or importing one's own generic project. Existing registered projects can be selected using **多源通行设计 → 打开项目**.

Before upgrading through QGIS, preserve any project data stored inside the old plugin directory: ZIP installation may replace that directory. Move or back up `surveys/multisource` to a separate user-owned project directory, then use **打开项目** to select its Plan/EJA02 `project.json`. Source images/model paths may need reconfiguration on a different machine. The release preparation itself does not modify the installed plugin or user projects.

Build from the checked-out repository, without a prior plugin installation:

```powershell
python project/scripts/build_qgis_release.py --output releases/FiberWeave-QGIS.zip
```

The existing `build_qgis_plugin.ps1` delegates complete 1.6 builds to this builder. The archive includes a per-file SHA-256 manifest, one root `metadata.txt` and no nested installable plugins.

## Validation

Release evidence is recorded under `project/docs/evidence/release-1.6.0/`. Synthetic native tests are distinguished from real-project routing experiments. This release does not claim to have recomputed all historic Plan/EJA02 candidates.
