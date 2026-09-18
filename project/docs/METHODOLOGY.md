# Evidence-preserving telecom CAD-to-GIS methodology

## Truth model

| Layer | Geometry | Meaning |
|---|---|---|
| SITE | Point | FDT/Rack, NRO, PM, OLT or other site |
| BOITE | Point | FAT, PBO, BPE, closure, ODF |
| PTECH | Point | Chamber, pole, facade anchor, support point |
| IMB | Point | Building/business premise |
| CABLE | LineString | Optical cable, plus a non-optical cable product only when the target model explicitly requires it; fibre capacity only when evidenced |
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

A dense cluster with many drawing layers is only supporting evidence for a
legend. Require independent legend-title evidence before letting that cluster
exclude physical geometry or teach layer semantics. A plain `NEW PIPELINE`
caption is not a legend heading. Geometry-pattern business guesses remain
review candidates, with their source HANDLE and geometry preserved; they must
not seed formal topology or become evidence for derived carriers. External
standard details test false promotion, not full-network recognition accuracy.

## Evidence hierarchy

Configuration is separated into universal core, evidence-selected drawing family,
and exact-source project facts. Family detection uses CAD structure rather than
filenames, countries or file hashes. SHA256 authorizes reviewed project facts
only. A changed source may reuse its family grammar without inheriting codes,
root bindings, capacity decisions or geometry exceptions. Composition never
raises configuration above strong CAD evidence. See [PROFILE_RULES.md](PROFILE_RULES.md).

Use, in order: structured block attributes or tables; object-owned source text;
unique nearby text; explicit CAD layer; drawing-local legend; schematic and
topological relation; geometry-only inference. Preserve the chosen source,
confidence and unparsed original. A rule learned from one drawing's colour or
linetype is scoped to that drawing/profile unless independently validated.

A drawing-local legend/table is a soft codebook, not a global colour standard.
For example, Morocco may state `48FO`, while an Indonesia cable table states
`FIBER 48C/4T`: parse both as explicit capacity evidence and preserve the tube
count when present. Apply a legend row to physical geometry only when its CAD
layer, colour, line type and geometry signature match uniquely inside the same
drawing. A source `CABLE TYPE` table may group optical cable, physical support
and duct examples together for drafting convenience. That grouping is
vocabulary evidence, not an eight-layer classification rule.

In the locked Gorontalo profile, a human-reviewed drawing-local decision defines
`MODULO=12` fibres per tube, so a 48-core cable resolves to four tubes. Where
the source layer says `48C_2T` but the drawing legend says `48C/4T`, retain both
raw values in audit provenance, mark the conflict, and expose the reviewed 4T
value in the formal result. Never generalize that decision to another drawing
without independent evidence or explicit profile approval.

In the same profile, project review confirms `SLING WIRE` as an aerial physical
support, so it is delivered as `INFRASTRUCTURE/AERIEN` with
`TOPOLOGY_ROLE=PHYSICAL_SUPPORT`; fibre capacity, tube count and optical-device
relations remain empty. Standard INFRASTRUCTURE `ORIGINE/EXTREMITE` may still
reference exact PTECH physical endpoints; that does not turn the support into
an optical cable. As a formal INFRASTRUCTURE asset it receives a stable project-derived
CODE/NOM whose accepted evidence record retains the immutable source handle.
Other drawings and other non-optical rows require their own engineering
evidence and profile authorization.

The explicit legend crosswalk used by the implementation is:

| Legend family | Eight-layer target | Important constraint |
|---|---|---|
| OLT/FTTS/HUB, confirmed Telkom cable house | SITE | A site is not inferred from a generic rectangle. |
| FDT/Rack | SITE | Preserve source footprint/ports as evidence and connect every owned optical cable to the logical SITE point. |
| FAT/PBO/BPE/OTB/closure/splitter/blackbox | BOITE | Preserve the source subtype. |
| Pole, handhole/manhole/chamber, pedestal | PTECH | This is a support/technical point, not an optical splice. |
| ONT-RES/ONT-MDU or confirmed premise | IMB | Generic room/grid labels alone do not create IMB. |
| Numeric `FO` or `C/T` cable, loose/existing optical cable | CABLE | Optical topology; capacity is null when the row gives none. |
| Confirmed physical support such as Gorontalo `SLING WIRE` | INFRASTRUCTURE | Preserve source subtype; set the evidenced carrier type/role, with null fibre capacity/tube count and no optical-device relation. Exact PTECH physical endpoints are allowed. A stable INF identity may be generated only by an authorized drawing profile and must retain field-level evidence. |
| `DROP DUCT`, `FEEDER CABLE ROUTE` or other non-optical legend rows | profile-dependent | The legend family alone is insufficient; decide from engineering semantics and the target schema, otherwise retain as evidence/review. |
| Duct/GC/facade/adduction/pipe/boring/trenching/riser/guy | INFRASTRUCTURE | Requires explicit carrier evidence. INFRASTRUCTURE is never a fallback for an unrecognized CABLE. |
| Explicit ZPM/ZONE PM | ZPM | Never substitute an arbitrary drawing frame. |
| Explicit ZNRO/ZONE NRO | ZNRO | Never substitute an arbitrary drawing frame. |
| Power context, spare coil, label sample, curve/detail sample | none (evidence only) | Keep for interpretation; do not manufacture business geometry. |

## Field evidence and dependency policy

Every accepted generated value records its level, source type, rule, source
references, confidence, scope and decision status. CABLE `CODE`, `ORIGINE`,
`EXTREMITE`, `TYPE_CABLE` and `CAPACITE` require source, deterministic topology
or human-confirmed evidence. Profile defaults are permitted for reviewed
material/status fields such as `MODULO`, tube count and planned fibre usage,
but never for those strict topology fields.

Field edits are transactions: capacity/module changes recalculate only
rule-derived tube and fibre values; deployment changes invalidate planned-only
fibre defaults; endpoint/role changes invalidate dependent identity and
references. Source-strict and human-confirmed values are never silently
overwritten and instead produce a conflict for review. The current release
implements this dependency core and evidence report; QGIS form-side cascading
editing belongs to the later intelligent-design stage.

After topology finalizers and strict-evidence migration, run the shared final
field convergence over the actual delivery objects. An optical CABLE with a
strictly evidenced positive capacity divisible by 12 may receive MODULO=12 as
a reviewable PROFILE_DEFAULT (confidence 0.55), then a derived tube count.
Source or human-confirmed material values win. This engineering default does
not assert that a new drawing explicitly specifies 12 fibres per tube, and
does not authorize any strict identifier, capacity, role or endpoint default.
Expose low-confidence CABLE defaults in Shapefile COMMENT with the compact
INFERRED_DEFAULTS=REVIEWABLE marker when space permits; preserve existing text
and report length omissions. GPKG FIELD_EVIDENCE_JSON and JSON reports remain
the complete field-level audit, since QGZ reads the portable Shapefile layer.

Treat repeated human/LLM analysis as rule discovery, not as a hidden runtime
answer key. Once a drawing dialect has been reviewed, encode the decision as a
generic deterministic extractor plus a drawing-scoped profile, add positive and
negative regression samples, and write every accepted value to the field
evidence ledger. A future drawing may reuse the rule only when the same source,
topology and conflict gates pass. LLM output may propose a candidate for
ambiguous legend or text semantics, but it does not bypass a strict field gate
or directly mutate a formal delivery value without an accepted evidence path.

Project participants must be extracted by the system from the drawing, not
entered as an undocumented operator hint. Inspect title-block TEXT/MTEXT,
attributes, nested paper-space blocks and searchable text preserved beside
OLE/logo objects. Role labels such as `MASTER OF WORK`, `CLIENT` and
`ENTREPRISE` are stronger than brand knowledge; an organization registry only
normalizes names and supplies a fallback category. A unique title-block network
operator may populate `PROPRIETAIRE/GESTIONNAIRE` as lower-tier
`RULE_INFERRED` project defaults. Object-owned evidence such as a source layer
explicitly naming another operator overrides that project default. A design,
engineering or equipment supplier is not an asset owner/manager; when the
target schema has no participant field, retain a token in `COMMENT` and keep
its DWG source references and confidence in an independent
`PROJECT_ENGINEERING_SUPPLIER` evidence item. Do not supersede the evidence
for pre-existing COMMENT text. Existing source/manual values always win,
and ambiguous image-only logos remain unresolved for human review.

Recognize source families such as `IAM-CHA-031`, `IAM-FAC-439`,
`PBO-JAD-MAR-0040`, `BPE-JAD-MAR-1033`, `JAD-MAR-BAT-0009`, `PB242`,
`BJ01` and `Rack 01`. Country/profile formatting may normalize a confirmed
source token, but may not invent a missing token.

## Premise and service-relationship policy

Choose a resolver from source structure, never from a country/profile label:

- `Imm` source labels, polygonizable building boundaries and service PBOs form
  the terminal-building contract.
- `Home Number` source labels, an exact service-area layer and FAT/BOITE points
  form the Homepass-area contract.
- When both contracts are complete, run both and de-duplicate only immutable
  repeated source handles. When neither is complete, create no premise merely
  to fill IMB.

A Homepass IMB point is anchored at the source text point. Its service-area
polygon is relationship evidence only: do not use the polygon centroid as IMB
geometry and do not promote it to ZPM/ZNRO. Closed source polygons/rings may be
used directly. Ordered closure of an open source polyline is globally disabled
and requires a drawing-scoped profile backed by validation of every candidate
polygon.

Resolve area-to-BOITE assignment after cable and pole/support colocation, when
the delivered device point is final. Prefer a unique complete bipartite
matching across the whole drawing. If no complete matching exists, accept only
locally intrinsic one-to-one pairs; ambiguous areas and their premises remain
review candidates. Do not break ties with nearest distance or a country rule.

Generate a formal premise CODE only from an explicit approved drawing prefix
and an unambiguous numeric source token. Preserve named premises as names
without inventing numeric codes. `BPE_CODE` may be filled only from the formal
CODE of the uniquely related BOITE; bridge late code assignment through the
immutable BOITE source handle. Automatic service relations remain distinct
from human verification and must carry provenance/status fields.

## Topology policy

Topology is a graph invariant, not a visual styling trick.

- Prefer exact source contact and source symbol footprint intersections.
- When a block centre is offset but its symbol boundary contacts a route, use
  the boundary contact and preserve original centre/geometry as provenance.
- Preserve source branch identity when parallel routes are close. Nearest
  centre distance is only a fallback and must not merge distinct branch
  families.
- Detect explicitly named `TOPOLOGY`/`TOPOLOGI` layouts before physical
  snapping. Build stable framework components from their source HANDLEs and
  use shared framework membership to constrain branch candidates. Modelspace
  remains the GIS-coordinate source; diagram coordinates never replace the
  physical layout.
- When multiple topology sheets describe left/right halves, retain the layout
  name in the framework identity. Link them only through explicit shared
  identifiers, ports or source evidence; spatial proximity between paper
  layouts is not a network edge.
- When a drawing supplies rooted identifiers such as ``DMPH-1.010.A01``, use
  the unsuffixed ``DMPH-1.010`` parent as a stronger tree partition than
  paper-space viewport membership.  A HANDLE visible in two viewports remains
  shared drawing evidence; it does not join the two rooted optical trees.
- PBO/BOITE points must land on their intended network branch. PTECH aligns to
  compatible INFRASTRUCTURE, not arbitrarily to CABLE.
- When source or reviewed evidence confirms a carrier network, node and
  dissolve its accepted optical linework into links between junctions. Retain
  every contributing source CABLE handle on each derived INFRASTRUCTURE link;
  do not interpret the resulting link count as a count of independently
  observed ducts, and do not run this derivation without carrier evidence.
- Deterministic, unique, small gaps may be repaired automatically with a repair
  code, distance and original geometry. Require the same named TOPOLOGY
  framework and semantic network; similar candidates, conflicting schematic
  evidence or long gaps remain unresolved.
- When a BOITE moves from its source cable contact to a final evidenced support
  point, repair the source route before any downstream cable finalizer rebuilds
  business geometry. Move only exact route vertices on the BOITE's recorded
  cable HANDLE, and move every same-HANDLE route part incident on that exact
  old node together. Never drag a different HANDLE, a merely nearby route, or
  a ring. Validate the delivered BOITE as a formal CABLE endpoint; intersection
  with a quarantined review geometry is not a substitute for formal topology.
- If an accepted carrier was derived from that source CABLE before the final
  support mount, apply the same move only when the carrier records the matching
  source HANDLE and passes through the exact old route node. Preserve its
  pre-mount WKT and repair evidence. Source-drawn support such as Sling Wire,
  a different HANDLE, a nearby line or a visual crossing must not move. Validate
  both exact PTECH endpoints and continuous formal-CABLE coverage.
- A drawing-scoped profile may authorize contraction of a source route tree
  into device-to-device logical CABLE links only when the evidence group has a
  single source HANDLE, a unique SITE root, unique contiguous branch order, and
  a connected acyclic physical graph. Traverse from the root and stop each
  logical path at the next device only for an independently evidenced optical
  tree. A collapsed out-and-back corridor is not evidence of an optical fork.
  When a preserved model-space walk has a unique exact vertex contact for
  every ordered device (in either drawing direction), begins at its SITE,
  and independently confirms the complete device order, connect consecutive
  devices with the exact original vertex slice, preserving parallel offsets.
  The unique same-HANDLE corridor path remains a connectivity gate, not an
  output geometry substitute. Restore only existing source-matched derived
  carriers from the full walk; this is no new physical-facility evidence.
  If former centreline pole contacts no longer hold, undo their projection
  and mark source-offset review rather than bending either parallel cable.
  Returns through a
  road/pole junction must not acquire a new SITE endpoint. Preserve the
  original walk WKT, vertex indices, device HANDLE order and rule version.
  Conflicting walk order goes to review, never back to root fan-out. Shared
  physical corridors do not imply an optical splice; diagram layout, rendered
  stroke width, colours and device numbering alone cannot override source
  model-space continuity.
  Missing or ambiguous evidence remains in review. Never key this behavior to
  a country name, project name, coordinate, or hard-coded HANDLE.
- For an aerially mounted BOITE and pole, retain separate BOITE and PTECH
  records linked by `SUPPORT_POLE`/`CODE_PTC`, but emit one shared point when
  source block envelopes uniquely overlap. Never allow a pole identifier to
  become `CABLE.CODE`.
- FDT/Rack is a SITE identity on every drawing. Keep every unique source port
  and source footprint as provenance, then collapse all source-owned optical
  route endpoints to one logical SITE point. This deliberately prioritizes the
  communication graph over a parallel/radial depiction of the rack fan-out.
  Non-optical CABLE classes are excluded.

The SITE record point is the source device point or an evidence-resolved point
inside the footprint; provenance retains exact source footprint WKT/bounds and
all original ports. QGIS uses a fixed screen-size SITE marker. A CAD block
envelope is contact/audit evidence and must never become a giant filled
business polygon.

## Model-assisted review and evaluation

Local LLM inference produces suggestions, never human Ground Truth. Restrict
context to the same object's source evidence and matching drawing-local legend
rows, validate structured responses against the actual codebook, and record
calls, failures, abstentions and budget skips. Exclude ignored layout objects.
Keep frozen predictions and human labels separate, with source/sample digests,
reviewer identity and evidence notes. Output-stratified checks do not measure
source object recall; also sample source CAD for omissions. Report sampled
conformance and uncertainty without claiming whole-drawing 90% accuracy.

The executable subset in `project/config/semantic_model_contract.yaml` permits
an independent source certificate gate before GIS feature construction. Only an
exact, approved value in an object's dedicated type/role block attribute, with
compatible geometry and no conflicting typed or deterministic semantic evidence,
can promote a model proposal. Record the exact property, quote, source handle,
model digest and contract signature. Model confidence never opens this gate.
Free text, layer names, unknown aliases and all zone boundaries remain review
only. This narrow gate is not permission to implement the entire skill as a
probabilistic classifier or infer new source facts.

Reuse proposals only for byte-identical semantic cards, excluding coordinates
only when no spatial inference is requested. Reverify each source object after
cache retrieval. Include the complete prompt, schema, contract and model digest
in persistent keys. Group derived-feature reviews after final zone splitting;
these reviews must never promote geometries or business roles. Expose model
calls, cache hits, covered objects, accepts, failures and time budgets separately.

The legacy effective auto rate measures direct source semantic coverage against
final business features. Generated handles do not imply failed classification.
Report source-rule accepts, model-verified accepts, source reviews and objects
without direct source semantic records separately; do not count the last group
as automatically accepted from a field-level evidence ledger alone.

Structural health uses deduplicated affected-object rates. Report source-field
availability separately; a deliberate reprojection is not a CRS mismatch, and
a BOITE-specific value domain cannot validate another layer's overloaded TYPE.
Health is scoped to delivered objects and executed checks, not semantic truth.

## Labels and QGIS

Formal IMB markers have uniform size, color and outline even for unresolved
objects. Review flags belong in the audit and review workbench, not conditional
red boxes in the delivery renderer.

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

The shared pipeline may load an already reviewed drawing overlay from
`project/config/reviewed_drawings.json` only on an exact original-file SHA256
match. Record the matched digest and profile in the manifest. File names,
upload paths, countries and near-matching geometry never authorize an overlay.
Explicit operator profiles take precedence; unknown or changed sources remain
generic. Clone configuration per drawing so a batch cannot inherit a previous
drawing's profile. Missing region evidence must not create `UNSPECIFIED` asset
identifiers. All hosts use this same resolver and content-derived engine ID.

- Detect source and delivery capabilities first, then execute a dependency-ordered
  capability plan.  A drawing profile may authorize evidence selectors and
  reviewed defaults, but must not choose an entire country pipeline.
- Keep a locked semantic fingerprint for accepted deliveries.  Before publication,
  compare eight-layer counts, strict fields, normalized geometry and QGIS layer-tree,
  renderer, label, alias and scale semantics; ignore only proven generated UUIDs and
  container timestamps.
- Emit a versioned, relative-path-only `conversion_manifest.json` so external UI and
  plugin clients consume stable results rather than internal country routes.

- Eight Shapefile families each have `.shp/.shx/.dbf/.prj/.cpg/.qml/.qmd`.
- QGZ reopens with zero invalid business layers.
- Physical objects have populated attribute rows; schema existence alone is not
  field extraction success.
- Every FDT/Rack is in SITE, every owned optical cable meets its SITE point,
  and source ports/footprint contacts remain preserved as provenance.
- PTECH and PBO network invariants pass exact-distance validation.
- Evidence-derived INFRASTRUCTURE stays continuous over its formal CABLE and
  reaches exact physical PTECH endpoints after support colocation; source-drawn
  supports remain unchanged unless their own source evidence requires repair.
- Region boundaries/confidences and semantic evidence are present in audit
  output, while non-physical regions are absent from business geometry.
- Tests and fixed Morocco/Indonesia regression samples pass.
- Human GT remains separate from algorithm candidates.

## Canonical fields and zone identity

- Write only the official delivery field name in formal layers. Normalize aliases at ingestion; do not create a second semantic field such as `NB_LOC_TOTAL` when the official IMB field is `NB_LOC_TOT`.
- Zone references may be derived from a reviewed project CODE grammar, but the parser and relation engine remain generic. Keep the grammar, plate pattern and NRO template in the drawing semantic profile rather than checking a country or drawing name in code.
- `REF_SRO/REF_PM` must identify an actual, unique PM/SITE object. A matching string alone is insufficient when multiple or no objects qualify. `REF_PLAQUE` and a profile-approved NRO template must retain their rule, source references and confidence in the evidence ledger.
- Existing source/manual values take precedence. Malformed templates, ambiguous object matches and conflicts stay unresolved. Never derive service counts or capacities from an identifier substring.
- When one source ZPM contains several unique PM/FDT/SRO SITE roots, a reviewed
  profile may partition it into one ZPM per service tree.  Determine membership
  first from formal network relations (`REF_PM`, CABLE endpoints and
  `CABLE_AMONT`, BOITE `BPE_CODE`/`CODE_PTC`, and CABLE `CODE_INFRA`), never
  from country names or a left/right drawing cut.  Use the related SITE CODE as
  the child ZPM `CODE` and `REF_SRO/REF_PM`; inherit `REF_PLAQUE/REF_NRO` from
  the parent zone with field evidence.  A deterministic Voronoi partition of
  uniquely owned SITE/BOITE/IMB and route-vertex seeds may divide the remaining
  parent area only after service-tree ownership is fixed.  Child polygons must
  be non-overlapping and their union must equal the parent polygon.  Shared or
  conflicting roots stay unresolved rather than being forced into a child.
- Propagate the accepted zone identity through the same formal graph: SITE,
  BOITE and CABLE receive `REF_PLAQUE/REF_NRO`; BOITE and CABLE receive the
  unique `REF_PM`; IMB, PTECH and INFRASTRUCTURE receive `REF_PLAQUE` through
  their explicit service/support/carrier relations.  A profile-approved unique
  drawing-zone fallback may supply only an identity on disconnected objects;
  it must not choose between several PM roots.  FDT and SRO are valid SITE
  service-root dialects alongside the literal PM type.
