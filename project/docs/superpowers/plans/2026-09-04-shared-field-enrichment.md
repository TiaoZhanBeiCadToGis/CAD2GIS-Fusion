# Shared field enrichment implementation plan

> Execute with test-driven-development directly in the main agent. User explicitly prohibited further subagents on 2026-09-04; the running subtask was stopped. User approved implementation on the current branch; do not create a worktree or push remotely. Preserve all pre-existing untracked files.

**Goal:** Complete evidence-backed BOITE relations and approved auxiliary fields, with opt-in address/postal lookup, and verify both delivered datasets.
**Architecture:** A final shared enrichment pass after final asset replacement and service-code backfill; reusable evidence writes, scoped configuration, independent geocoding module/CLI. No geometry repair.
**Tech:** Python, pytest, Shapely, existing FieldEvidence ledger, SQLite/GPKG and QGIS delivery scripts.
**Spec:** `project/docs/superpowers/specs/2026-09-04-shared-field-enrichment-design.md`

## Global Constraints

- Preserve source/manual values; defaults never impersonate source evidence. Do not change strict CODE, ORIGINE, EXTREMITE, TYPE_CABLE, CAPACITE or geometry.
- Apply common logic by evidence/profile capabilities, not country-name branches. New defaults must be explicit, provenance-bearing and idempotent.
- Formal fields use canonical schema; CODE_INFRA is a single real reference, full carrier relations live in audit.
- Network is off by default; no credentials in reports; no invented product models, diameters, addresses or postcodes.
- Archive final packages before replacement. Do not close QGIS, delete user files, or push remotely.

### Task 1: Final BOITE relations and household evidence

Files: new `project/cad2gis/boite_field_enrichment.py`, new focused tests, `project/cad2gis/pipeline.py`, `project/config/semantic_profiles/gorontalo_dmph.yaml`, registry/policy and dependency modules where needed.

- [x] Read repo semantic skill and relevant pipeline/model/evidence modules. Inspect official canonical schema/enums before writing TYPE_STRUCTURE.
- [x] RED: tests build formal incoming CABLE with CODE=C1, EXTREMITE=B1, REF_PM=PM1 and BOITE B1 with stale CONNECTED_CABLE handle; expect CABLE_AMONT=C1 and REF_PM=PM1. Multiple incoming/conflicting/manual-existing cases must not guess or overwrite.
- [x] RED: distinct validated household IMB links count once; repeated handle and school/unknown building do not fabricate households. Morocco building points not auto-counted. Approved household default writes provenance, and no-reserve evidence is explicitly PROFILE_DEFAULT.
- [x] GREEN: implement `enrich_boite_fields(features, config=None)` final-pass report; hook after `backfill_service_relation_codes`. Use canonical `NB_LOGEMENT`, `NB_FIBRE_UTIL`, `NB_SPLICES`, `TYPE_STRUCTURE`.
- [x] Add scoped config for validated household counting/default splices; no guessed field enums or products. Preserve unresolved cases with report reason.
- [x] Normalize stale registry aliases against existing schema (preserve canonical keys), ensure missing-field report is current after enrichment. Add evidence policy for newly managed fields and idempotency/staleness coverage.
- [x] Run focused tests RED/GREEN and related project-profile/rooted/multi-root/participant tests. Self-review and report exact commands/results. Do not commit or publish yet; controller reviews working diff.

### Task 2: Common carrier/material enrichment

Files: new `project/cad2gis/auxiliary_field_enrichment.py`, tests, shared/profile configuration and pipeline hook, field dependency/report integration.

- [x] RED: one CABLE overlaps two real INF; select maximum overlap as CODE_INFRA with stable tie-break, preserve both in audit; crossing at one point or nearby parallel line not a carrier. Missing CODE/zero-length geometry must not produce references.
- [x] RED: derive MODE_POSE only from compatible evidenced carrier types; preserve source/manual; conflicting types unresolved; source Sling Wire yields descriptive INF COMPOSITION, not fictional pipe count.
- [x] GREEN: implement deterministic carrier relation pass after Task 1. Handle multipart lines and geographic coordinates without pretending degree distances are metres; use exact shared segments or explicit metric CRS when tolerance needed.
- [x] Support explicit auxiliary defaults for FiberHome manufacturer and suitable TYPE_FIBRE only where configured. Label default separately from extracted supplier evidence; no source logo-as-certain-manufacturer shortcut.
- [x] Add catalog matching for REF_PRODUIT/DIAMETRE conditioned on capacity and structural/installation selectors; ambiguous/no match unresolved. Inspect local reference values before activating any diameter catalog records, no global capacity-only mapping.
- [x] Record dependencies and meaningful unresolved reasons, approved defaults and source conflicts. Test reruns preserve history without unbounded duplicate evidence and source values win.
- [x] Run focused plus related evidence/material/project tests, report RED/GREEN. No commit/publish until review.

### Task 3: Opt-in reverse geocoding and address/postcode utilities

Files: new `project/cad2gis/reverse_geocoding.py`, `project/scripts/enrich_addresses.py`, focused tests and usage documentation.

- [x] Controller verifies current Google/Nominatim official API and storage policies and gives bounded provider constraints before implementation.
- [x] RED: provider parsing fixtures for valid postcode, absent postcode, API error, invalid coordinates, country mismatch and fallback; explicit network opt-in; no false confidence from OSM importance.
- [x] GREEN: single-coordinate lookup, configured Google primary/OSM fallback, injectable HTTP transport, timeouts, retry/rate policy and source metadata. Separate NO_RESULT/NO_POSTCODE/ERROR/REVIEW_REQUIRED.
- [x] Batch GPKG fill-empty path with CRS-to-WGS84 conversion using existing geospatial dependencies; dry-run default, explicit output copy, no input overwrite, source/manual preservation; no insertion into unknown formal field aliases.
- [x] Google results not persisted/exported into GIS absent explicit compatible license; default Google online display result only. Cache only provider-permitted data; don't log keys or request URLs with keys.
- [x] Benchmarks from explicit user/local known labelled samples report coverage and exact postal match, no fabricated ground truth or live-success claims without service access.
- [x] Documentation covers approximate ADRESSSE vs postcode, proper administrative levels, privacy, attribution, costs and production service alternatives. Run focused tests and CLI offline checks; report limitations.

### Task 4: Integration review, two-dataset rebuild and recoverable delivery

- [x] Review all task diffs; fix important issues locally with regression tests (user prohibited further subagents).
- [x] Update ISSUES, HANDOFF, RUNBOOK and team methodology documentation with the approved corrected rules; distinguish delivered/awaiting external credentials/manual review.
- [x] Run full pytest once against integrated code, `git diff --check`, final field evidence/dependency regressions and synthetic unknown/mixed-profile tests.
- [x] Build Morocco and Indonesia from original source into new `project/data/output/staging/` locations; check feature counts, strict fields/geometry baseline, BOITE refs/counts, INF carrier joins, ledger and unresolved reasons.
- [x] Validate QGIS projects/styles through QGIS Python; archive previous final packages under `project/data/archive/final_snapshots/`, verify snapshot contents before replacing any final files. Stop replacement if locked; never close apps without permission.
- [x] Inspect latest outputs after replacement and summarize actual tests, filled/unresolved counts, archive locations and changes. Do not claim unrun live geocoder or manual visual verification.

### Task 5: Canonical IMB fields and code-derived zone identity

Files: `project/cad2gis/evidence_inference_enrichment.py`, `project/config/field_source_registry.json`, both semantic profiles, focused tests, validation script and progress documentation.

- [x] RED: change the Homepass fixture to require official `NB_LOC_TOT`; verify the old implementation fails and that ZNRO counting reads the same canonical field.
- [x] GREEN: replace the non-standard IMB aliases introduced by this enrichment pass and normalize the field-source registry to the official schema names.
- [x] RED: add literal template-derived cases for `ZPM.CODE -> REF_SRO/REF_PM`, approved plate/NRO patterns, multiple/no SITE match, malformed template and existing-value conflict.
- [x] GREEN: implement generic, profile-configured zone identity enrichment with complete evidence; do not key behavior to country names or overwrite source/manual values.
- [x] Configure Morocco and Indonesia with reviewed plate/NRO grammars; keep Indonesia multi-FDT ZPM unresolved when no unique PM relation exists.
- [x] Run focused and full tests, rebuild both original drawings into staging, compare strict topology/geometry fields, archive current finals, replace both packages and run delivery/QGIS reload validators.
- [x] Update ISSUES/HANDOFF/CHANGELOG with exact filled and unresolved counts. Do not commit or push unless separately requested.

## Estimate and execution record

Initial estimate: 4–8 hours for implementation, tests and both rebuilds; live Google accuracy validation depends on an API key, service permission and labelled samples. This is an estimate, not a background scheduling promise.

### Executed 2026-09-04

- Main agent completed the remaining implementation/review after user prohibited subagents; no further delegation. Existing user files and the current branch were preserved.
- Final suite: **763 passed, 63 warnings** (existing dependency deprecation and no-CRS export fixtures). Source diff whitespace check passed. Generated Windows reports use CRLF; final full-tree check passed with `git -c core.whitespace=blank-at-eol,blank-at-eof,space-before-tab,cr-at-eol diff --check` (plain check otherwise flags CR as trailing whitespace).
- RED/GREEN regressions include source/manual precedence, withdrawal of own defaults, existing-reference validation expiration, catalog dependency invalidation, paper-space installation evidence, city-caption extraction and offline batch status preservation.
- Original-DWG staged builds: Morocco125 / Indonesia980; portable QGZ reload and counted legend validator passed. Strict CODE/ORIGINE/EXTREMITE/TYPE_CABLE/CAPACITE and exact geometries compared unchanged against prior final. A first comparison using HANDLE alone was corrected to unique CODE with HANDLE fallback because derived INF intentionally share source HANDLE.
- New field evidence gate: Indonesia0 invalid; Morocco2 legacy BOITE.CABLE_AMONT references (BPE05/BPE07) remain explicitly unsupported, values preserved, no false success claim for that gate. Existing structural delivery validator passes both packages.
- Both current final packages replaced only after SHA256-verified snapshots: `20260904_1632_before_shared_fields_Morocco_9464bf6` (69 old files), `20260904_1632_before_shared_fields_Indonesia_9464bf6` (67 old files). All67 published files per package matched staging hashes; unrelated pre-existing Morocco files remain untouched.
- Final `validate_current_deliveries.py`, QGIS counted legends and GPKG integrity checks passed. Both generated previews inspected; this is not a full manual CAD/QGIS correctness audit.
- Address CLI offline checks and an isolated real-GPKG synthetic two-row copy test passed, original input hash unchanged. No live external API calls or postal accuracy measurement; credentials, service permission and labelled samples remain external prerequisites.
- Source and deployment rules documented in `project/docs/gis/20260904_通用字段补全与地址工具.md`. No untested new skill revision was installed; no subagent pressure testing. Team documentation stays in the repository.
- No git commit or remote push performed.

### Executed 2026-09-05 — Task 5

- RED run: 6 failed / 41 passed for canonical `NB_LOC_TOT`, zone identity and registry cases; a separate capability-router test failed on the missing resolver before implementation. GREEN focused runs reached 127 passed.
- Full suite: **775 passed, 63 warnings**. Both original DWGs rebuilt into isolated staging packages; QGIS build-time reload and final counted-legend validator passed.
- Strict comparison against the immediately previous final found zero changes in every layer geometry and CABLE `CODE/NOM/ORIGINE/EXTREMITE/TYPE_CABLE/CAPACITE/LONGUEUR`. Only intended regional evidence and Indonesia `NB_LOC_TOT` changed.
- Morocco evidence inference filled 5 regional values with no unresolved item. Indonesia filled 4 regional values; ZPM `REF_SRO` reported `NO_UNIQUE_PM_SITE_CODE_MATCH` because two actual FDT objects exist.
- Previous finals were copied and SHA-256 checked at `20260905_174725_before_canonical_zone_identity_Morocco_9464bf6` (69 files) and `20260905_174725_before_canonical_zone_identity_Indonesia_9464bf6` (67 files). Each published standard 67-file package matches staging. No user file was deleted; no commit or push was performed.
