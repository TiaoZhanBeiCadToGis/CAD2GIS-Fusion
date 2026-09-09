---
name: cad2gis-semantic-enrichment
description: Audit DWG-to-DXF fidelity and turn weakly annotated telecom CAD drawings into clean Morocco-style eight-layer GIS deliverables. Use for physical/schematic/legend/table/title partitioning, SITE/BOITE/PTECH/IMB/CABLE/INFRASTRUCTURE/ZPM/ZNRO mapping, evidence-based identifiers and attributes, deterministic topology repair, FDT multi-port preservation, and QGIS template delivery.
---

# CAD2GIS Semantic Enrichment

Build an evidence-preserving telecom GIS package, not a geometry dump. Read
`references/methodology.md` completely before changing rules, topology, output
schemas, or QGIS styling.

## Repository workflow

1. Inventory the source CAD and reference corpus. For DXF, run
   `scripts/audit_dxf.py INPUT.dxf --output audit.json` when `ezdxf` is
   available. For DWG, verify the converter retained layers, blocks,
   attributes, TEXT/MTEXT, tables, legends, proxy entities and XREF status.
2. Partition physical plan, fibre/rack schematic, legend, material table/title
   block, and frame before semantic promotion. Non-physical regions may supply
   evidence but never generate delivery business geometry.
3. Assemble physical objects and map only to SITE, BOITE, PTECH, IMB, CABLE,
   INFRASTRUCTURE, ZPM, or ZNRO. Never invent an object merely to make a layer
   non-empty.
4. Select premise/service resolution from complete structural evidence, not a
   country name. `Imm + building boundary + terminal PBO` selects the building
   route; `Home Number + service area + FAT` selects the Homepass route; both
   complete contracts may run as hybrid. Incomplete evidence stays
   conservative. Resolve service areas only after BOITE cable/support
   colocation, and require a unique relation rather than nearest-distance
   guessing.
5. Apply the evidence hierarchy: block/table data, object-owned text, unique
   nearby text, explicit layer, drawing-local legend, schematic/topology, then
   geometry-only inference. Store provenance and confidence.
6. Normalize identifiers only from source evidence. Preserve `ORIGINAL_ID`,
   CAD handle, layer, XDATA, block attributes and nearby text. If cable
   capacity/role, CRS, ZPM/ZNRO boundary, or asset code is incomplete, leave it
   empty rather than fabricate it.
7. Repair deterministic CAD representation offsets with drawing-calibrated
   tolerances. Prefer source symbol boundary contact and source branch identity
   over centre-to-line distance. Multi-candidate or long-distance cases remain
   unresolved.
8. Map every source-identified FDT/Rack to SITE, regardless of drawing or
   country. Preserve the source footprint and every source cable port as
   provenance, but emit one logical SITE point and converge every owned
   optical cable endpoint on it. Do not apply this to Sling Wire, Drop Duct or
   Feeder Cable Route.
9. Treat a CAD legend/table family as source vocabulary, not as the final
   eight-layer class. A drawing profile may move a confirmed physical support
   such as Gorontalo `SLING WIRE` to `INFRASTRUCTURE/AERIEN`; clear optical
   capacity and optical-device relations, but allow exact PTECH references as
   physical INFRASTRUCTURE endpoints and a profile-authorized stable identity
   with field evidence. Preserve rejected source fields as audit evidence.
   Never apply that drawing-scoped decision globally.
10. Render FDT/SITE as a restrained fixed-size point marker. Never reconstruct
   the source rack footprint as a giant filled QGIS business symbol; the
   footprint remains contact/audit evidence in the rich delivery.
11. Generate the template package: eight English-named Shapefile families with
   QML/QMD, GeoPackage, reports, preview and one portable QGZ. Keep
   INFRASTRUCTURE above CABLE. Raw CAD text/layout, schematic links, legends,
   tables and gap layers stay outside the delivery tree.
12. Run focused tests, `python -m pytest project/tests -q`,
    `python project/scripts/validate_current_deliveries.py`, PyQGIS reload and
    visual checks of both fixed projects before claiming completion.

## Project commands

From the repository root:

```powershell
python project/scripts/build_template_delivery.py INPUT_DWG OUTPUT_DIR --profile morocco --project-name AGA_Morocco
python project/scripts/build_template_delivery.py INPUT_DWG OUTPUT_DIR --profile indonesia --project-name Gorontalo_Indonesia
python project/scripts/validate_current_deliveries.py
python -m pytest project/tests -q
```

Canonical output directories are
`project/data/output/final/Morocco` and
`project/data/output/final/Indonesia`. Do not create version-suffixed final
directories.

## Safeguards

- Automatic acceptance is not human-verified accuracy.
- Drawing-local legend/color/linetype evidence must not become a universal
  country-independent rule.
- A PBO belongs on its cable/infrastructure branch; PTECH belongs on eligible
  INFRASTRUCTURE. A label or enlarged symbol must not hide geometric gaps.
- When an evidenced BOITE support mount moves source CABLE geometry, move a
  derived carrier at the same exact old route node only if its recorded source
  CABLE handle matches. Preserve pre-mount WKT and repair evidence. Never move
  source-drawn support, another HANDLE, or a merely nearby/crossing carrier.
- Online basemap latency is network I/O; it must not trigger deletion of labels
  or local replacement of a georeferenced global basemap.
- Preserve original evidence even when a repaired delivery geometry is emitted.
- Distinguish a continuous optical out-and-back walk from its collapsed physical
  corridor tree. Confirm model vertex order before assembling consecutive device
  links; a road/pole fork must not manufacture a fresh FDT connection. Preserve
  source WKT and vertex/device order; conflicting evidence stays in review.
  Emit the exact source vertex slice, preserving distinct parallel return
  traces; do not rebuild optical geometry from the collapsed corridor. Restore
  only already-evidenced derived carriers from that trace. Recheck prior pole
  contact claims; ambiguous offset poles retain their source position for review.
