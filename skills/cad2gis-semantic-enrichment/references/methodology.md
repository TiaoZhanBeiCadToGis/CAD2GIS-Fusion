# Evidence-preserving telecom CAD-to-GIS methodology

## Truth model

| Layer | Geometry | Meaning |
|---|---|---|
| SITE | Point | NRO, PM, OLT or other site |
| BOITE | Point/footprint | FDT/Rack, FAT, PBO, BPE, closure, ODF |
| PTECH | Point | Chamber, pole, facade anchor, support point |
| IMB | Point | Building/business premise |
| CABLE | LineString | Optical cable; capacity/role only when evidenced |
| INFRASTRUCTURE | LineString | Underground, aerial, facade or in-building carrier |
| ZPM | Polygon | PM/SRO service zone |
| ZNRO | Polygon | NRO service zone |

The delivery tree contains exactly these eight business layers. CAD_TEXT,
CAD_LAYOUT, SCHEMATIC_LINK, topology candidates, legends, tables and frames are
audit evidence, not additional business truth.

## Region policy

Classify physical plan, orthogonal rack/fibre schematic, legend, material
table/title block and frame before mapping. Use titles and table vocabulary
first; orthogonality, grids, whitespace and relative position are supporting
signals, not universal fixed coordinates. Mine non-physical regions for shared
identifiers, ports, capacity, cable roles and symbol crosswalks, then exclude
their geometry from GIS.

## Evidence hierarchy

Use, in order: structured block attributes or tables; object-owned source text;
unique nearby text; explicit CAD layer; drawing-local legend; schematic and
topological relation; geometry-only inference. Preserve the chosen source,
confidence and unparsed original. A rule learned from one drawing's colour or
linetype is scoped to that drawing/profile unless independently validated.

Recognize source families such as `IAM-CHA-031`, `IAM-FAC-439`,
`PBO-JAD-MAR-0040`, `BPE-JAD-MAR-1033`, `JAD-MAR-BAT-0009`, `PB242`,
`BJ01` and `Rack 01`. Country/profile formatting may normalize a confirmed
source token, but may not invent a missing token.

## Topology policy

Topology is a graph invariant, not a visual styling trick.

- Prefer exact source contact and source symbol footprint intersections.
- When a block centre is offset but its symbol boundary contacts a route, use
  the boundary contact and preserve original centre/geometry as provenance.
- Preserve source branch identity when parallel routes are close. Nearest
  centre distance is only a fallback and must not merge distinct branch
  families.
- PBO/BOITE points must land on their intended network branch. PTECH aligns to
  compatible INFRASTRUCTURE, not arbitrarily to CABLE.
- Deterministic, unique, small gaps may be repaired automatically with a repair
  code, distance and original geometry. Similar candidates, conflicting
  schematic evidence or long gaps remain unresolved.
- FDT/Rack is multi-port. Keep every unique source port and source footprint.
  Never collapse all route endpoints to the centroid.

Strict BOITE Point Shapefile cannot encode a rectangular device footprint as
geometry. The compatibility pattern is: record point = footprint centroid;
provenance = exact footprint WKT; QGIS renderer = Geometry Generator from WKT.
This keeps schema compatibility and map-coordinate invariance. A future DDL may
replace it with a formal footprint field or related polygon layer.

## Labels and QGIS

Labels read `DISPLAY_LABEL`/`CODE`, not a raw CAD TEXT layer. Store label source,
confidence and semantic status. Use point-size text, restrained buffers,
outside placement for BOITE and collision rules appropriate to priority.
Avoid expensive expression chains or Python-generated labels on every redraw.
CABLE can be categorized by fibre count without repeating FO labels on the map.

Global OpenStreetMap and satellite XYZ layers belong beside the eight business
layers when the CRS is reliable. Their network delay is independent from local
label placement. If CRS is absent, keep it unknown or explicitly provisional;
never present an estimated position as verified.

## DWG-to-DXF fidelity

Standard geometry, layers, blocks, attributes, TEXT/MTEXT and ordinary table
linework normally survive a capable converter. Risks include missing fonts,
proxy/custom entities, OLE, data links, dynamic-block behaviour, fields and
unbound XREF content. Inventory before/after conversion; a missing GIS label is
not proof that conversion lost the text.

## Quality gates

- Eight Shapefile families each have `.shp/.shx/.dbf/.prj/.cpg/.qml/.qmd`.
- QGZ reopens with zero invalid business layers.
- Physical objects have populated attribute rows; schema existence alone is not
  field extraction success.
- FDT source ports and footprint contacts are preserved.
- PTECH and PBO network invariants pass exact-distance validation.
- Region boundaries/confidences and semantic evidence are present in audit
  output, while non-physical regions are absent from business geometry.
- Tests and fixed Morocco/Indonesia regression samples pass.
- Human GT remains separate from algorithm candidates.
