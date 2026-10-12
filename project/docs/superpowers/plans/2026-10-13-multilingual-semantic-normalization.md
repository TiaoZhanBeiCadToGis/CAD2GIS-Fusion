# CAD2GIS Multilingual Semantic Normalization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an offline-first, evidence-preserving multilingual normalization subsystem that reduces fixed profile-string dependence, safely exports unknown vocabulary, and allows optional LLM candidate generation without direct promotion to GIS truth.

**Architecture:** Add a sidecar `semantic_normalization` package between CAD parsing and profile resolution. It creates immutable normalization records and an accepted semantic view from global rules, drawing-local vocabulary, context checks, and optional LLM candidates; existing profile, region, legend, and semantic mapping consumers receive that view without mutating source CAD primitives. Roll out through shadow mode, deterministic regression gates, and a versioned corpus/feedback loop.

**Tech Stack:** Python 3, dataclasses, Enum, JSON/YAML configuration, Shapely, ezdxf, pytest, existing CAD2GIS pipeline/report/LLM infrastructure.

**Spec:** `project/docs/superpowers/specs/2026-10-13-multilingual-semantic-normalization-design.md`

## Global Constraints

- The complete main path must run without network access, an API key, Ollama, an embedding model, OCR, or a VLM.
- Never overwrite `CADPrimitive.text_content`, `layer`, `block_name`, `block_attrs`, HANDLE, XDATA, or source geometry; normalization is a sidecar view.
- LLM-only candidates have automatic acceptance rate `0` and cannot alone satisfy a profile contract or write a formal delivery field.
- Preserve the eight formal layers exactly: SITE, BOITE, PTECH, IMB, CABLE, INFRASTRUCTURE, ZPM, and ZNRO.
- Do not invent identifiers, capacities, endpoints, ownership, zones, or relations; unresolved and conflicting evidence stays empty or review-required.
- Drawing-local vocabulary defaults to drawing scope and cannot update the production registry during a conversion run.
- Non-physical schematic, legend, table/title, and frame geometry can supply evidence but cannot become business geometry.
- First release adds no large offline model dependency; use deterministic rules, drawing-local evidence, existing geometry/topology context, and optional existing LLM infrastructure.
- Fixed real drawings, multilingual mutations, full Python regression, current delivery validation, and QGIS fixed-project checks gate consumer enablement.

## Review Focus

- The same HANDLE reused in different layouts or fields must produce distinct stable evidence IDs; Task 1 pins this identity rule.
- A malformed registry, unknown concept, or ambiguous alias must fail validation or remain review-required, never partially load as accepted truth; Tasks 1 and 4 pin this.
- A legend word near several symbols must not create a drawing-local mapping or promote legend geometry; Task 3 pins this.
- LLM timeout, missing key, invalid JSON, or an out-of-schema concept must return byte-equivalent offline accepted decisions; Task 8 pins this.
- One new mapping that changes more than `20%` of source terms or causes a business-layer distribution jump must be held for review and reported; Tasks 4 and 10 pin this.

---

### Task 1: Core Records, Stable Identity, and Registry Validation

**Files:**
- Create: `project/cad2gis/semantic_normalization/__init__.py`
- Create: `project/cad2gis/semantic_normalization/models.py`
- Create: `project/cad2gis/semantic_normalization/registry.py`
- Create: `project/config/semantic_normalization.json`
- Modify: `project/cad2gis/config.py:139-212`
- Test: `project/tests/test_semantic_normalization_registry.py`

**Interfaces:**
- Consumes: existing `CADPrimitive` source metadata and `AppConfig` configuration directory.
- Produces: `DecisionStatus`, `SourceTerm`, `NormalizationCandidate`, `NormalizationRecord`, `SemanticView`, `NormalizationRegistry.load(path)`, and `AppConfig.semantic_normalization_registry`.

- [ ] **Step 1: Write failing model identity and round-trip tests**

Create tests named `test_record_id_separates_layout_and_field`, `test_record_json_round_trip_preserves_raw_evidence`, and `test_view_exposes_only_accepted_candidates`. Assert that `stable_record_id(source_fingerprint, layout, handle, field, raw_value)` changes when layout or field changes and that a `review_required` LLM candidate is absent from `SemanticView.accepted_candidates_for(handle, layout)`.

- [ ] **Step 2: Run the focused tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_normalization_registry.py -q`

Expected: FAIL because `cad2gis.semantic_normalization` does not exist.

- [ ] **Step 3: Implement the immutable model API**

In `models.py`, define exact frozen dataclasses and types:

```python
class DecisionStatus(str, Enum):
    ACCEPTED = "accepted"
    REVIEW_REQUIRED = "review_required"
    REJECTED = "rejected"

def stable_record_id(source_fingerprint: str, source_layout: str,
                     source_handle: str, source_field: str,
                     raw_value: str) -> str: ...

@dataclass(frozen=True)
class SourceTerm: ...

@dataclass(frozen=True)
class NormalizationCandidate: ...

@dataclass(frozen=True)
class NormalizationRecord: ...

class SemanticView:
    @classmethod
    def from_records(cls, records: Sequence[NormalizationRecord]) -> "SemanticView": ...
    def accepted_candidates_for(self, handle: str, layout: str = "Model") -> tuple[NormalizationCandidate, ...]: ...
    def has_concept(self, handle: str, concept: str, layout: str = "Model") -> bool: ...
```

Use these exact fields:

- `SourceTerm`: `source_fingerprint`, `source_handle`, `source_layout`, `source_field`, `raw_value`, `geometry_type`.
- `NormalizationCandidate`: `concept`, `attributes`, `method`, `rule_id`, `scope`, `confidence`, `evidence_classes`, `evidence_refs`.
- `NormalizationRecord`: `record_id`, `source_handle`, `source_layout`, `source_field`, `raw_value`, `normalized_surface`, `language_hints`, `candidates`, `decision`, `decision_reason`, `registry_version`.
- `ConceptDefinition`: `name`, `allowed_source_fields`, `allowed_geometry_types`, `target_layer`, `target_code`, `subtype`, `allowed_attributes`.

Use canonical JSON with sorted keys and SHA-256 for IDs. Store sequence fields as tuples in memory and JSON arrays on disk; expose candidate attributes as a read-only mapping.

- [ ] **Step 4: Write failing registry validation tests**

Add `test_registry_rejects_unknown_concept`, `test_registry_rejects_duplicate_conflicting_alias`, and `test_app_config_loads_versioned_registry`. Assert schema version `1`, unique `rule_id`, declared concept references, explicit `scope`, positive examples, negative examples, and no silent partial load.

- [ ] **Step 5: Implement and seed the registry**

Implement `NormalizationRegistry.load(path: Path) -> NormalizationRegistry`, `match(surface: str, source_field: str) -> tuple[NormalizationCandidate, ...]`, and `concept(name: str) -> ConceptDefinition`. Seed high-precision Chinese/English/French concepts for region headings, `Imm`, `Home Number`, FAT/PBO/BPE/FDT/Rack, pole/chamber, optical cable, fibre count, ZPM, and ZNRO. Include explicit negative examples for “盒/箱/节点”, isolated numbers, and non-optical support terms.

- [ ] **Step 6: Run tests and commit**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_normalization_registry.py project/tests/test_config_overlays.py -q`

Expected: PASS.

Commit: `git add project/cad2gis/semantic_normalization project/config/semantic_normalization.json project/cad2gis/config.py project/tests/test_semantic_normalization_registry.py && git commit -m "feat: add semantic normalization registry"`

### Task 2: Surface Normalization and Source-Term Extraction

**Files:**
- Create: `project/cad2gis/semantic_normalization/base.py`
- Test: `project/tests/test_semantic_normalization_base.py`

**Interfaces:**
- Consumes: `NormalizationRegistry`, `CADPrimitive`, and source file fingerprint.
- Produces: `normalize_surface(value: str) -> str`, `iter_source_terms(primitives, annotations, source_fingerprint) -> Iterator[SourceTerm]`, and `build_base_records(...) -> list[NormalizationRecord]`.

- [ ] **Step 1: Write failing Unicode, unit, and preservation tests**

Add parameterized tests proving that `光缆２４芯`, `24 FO`, `24 fibres`, and `MICRO  CABLE—24FO` normalize deterministically; assert raw values remain unchanged and an isolated `24` does not become fibre capacity.

- [ ] **Step 2: Run the focused tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_normalization_base.py -q`

Expected: FAIL because `base.py` is absent.

- [ ] **Step 3: Implement lossless source-term extraction**

Extract `text_content`, `layer`, `block_name`, and scalar `block_attrs` as separate `SourceTerm` records. Read layout from source attributes with `"Model"` fallback. Apply Unicode NFKC, whitespace/punctuation normalization, case folding for matching, and constrained number/unit tokenization while retaining the exact original value.

- [ ] **Step 4: Implement deterministic registry matching**

Implement:

```python
def build_base_records(
    primitives: Sequence[CADPrimitive],
    annotations: Sequence[CADPrimitive],
    source_fingerprint: str,
    registry: NormalizationRegistry,
) -> list[NormalizationRecord]: ...
```

Exact unambiguous rules may be marked as candidate method `offline_rule`; ambiguous aliases must keep all candidates for Task 4 rather than choose the highest score.

- [ ] **Step 5: Run tests and commit**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_normalization_base.py project/tests/test_semantic_normalization_registry.py -q`

Expected: PASS.

Commit: `git add project/cad2gis/semantic_normalization/base.py project/tests/test_semantic_normalization_base.py && git commit -m "feat: normalize multilingual CAD source terms"`

### Task 3: Drawing-Local Vocabulary Without Geometry Promotion

**Files:**
- Create: `project/cad2gis/semantic_normalization/local_vocabulary.py`
- Modify: `project/cad2gis/legend_recognizer.py:320-395`
- Test: `project/tests/test_semantic_local_vocabulary.py`
- Test: `project/tests/test_legend_recognizer.py`

**Interfaces:**
- Consumes: base records, primitives, annotations, existing `LegendRegion`/`LegendDictionary`, and registry concepts.
- Produces: `LocalVocabularyEntry` and `augment_with_local_vocabulary(...) -> list[NormalizationRecord]`; optional `semantic_view` argument on `build_legend_dictionary`.

- [ ] **Step 1: Write failing unique and ambiguous legend tests**

Create synthetic legend/table arrangements. Assert one uniquely matched symbol/text row produces a drawing-scoped candidate with both handles in `evidence_refs`; two equidistant symbols produce `review_required`; no legend sample handle appears as a business feature candidate.

- [ ] **Step 2: Run tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_local_vocabulary.py project/tests/test_legend_recognizer.py -q`

Expected: FAIL on missing local vocabulary API.

- [ ] **Step 3: Implement local vocabulary induction**

Define:

```python
def augment_with_local_vocabulary(
    primitives: Sequence[CADPrimitive],
    annotations: Sequence[CADPrimitive],
    records: Sequence[NormalizationRecord],
    registry: NormalizationRegistry,
) -> list[NormalizationRecord]: ...
```

Use evidence order: block/table ownership, explicit legend row, object-owned text, unique nearby text, repeated context, then proximity-only candidate. Require unique matching for automatic eligibility and set `scope="drawing"`; never persist entries during pipeline execution.

- [ ] **Step 4: Add semantic-view-aware legend mapping**

Extend `build_legend_dictionary(..., semantic_view: SemanticView | None = None)` and `_merge_entries(...)`. Raw text remains `LegendEntry.near_text`; accepted concepts may select the existing target layer/subtype mapping, while ambiguous/review candidates leave the target empty.

- [ ] **Step 5: Run tests and commit**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_local_vocabulary.py project/tests/test_legend_recognizer.py -q`

Expected: PASS.

Commit: `git add project/cad2gis/semantic_normalization/local_vocabulary.py project/cad2gis/legend_recognizer.py project/tests/test_semantic_local_vocabulary.py project/tests/test_legend_recognizer.py && git commit -m "feat: infer drawing local vocabulary"`

### Task 4: Context Resolution and Fail-Closed Decisions

**Files:**
- Create: `project/cad2gis/semantic_normalization/decision.py`
- Test: `project/tests/test_semantic_normalization_decision.py`

**Interfaces:**
- Consumes: candidate records, source primitives, registry concept constraints, and `max_impact_ratio=0.20`.
- Produces: `resolve_and_decide(...) -> tuple[list[NormalizationRecord], SemanticView, DecisionSummary]`.

- [ ] **Step 1: Write failing evidence-gate tests**

Cover: exact unambiguous rule acceptance; text plus compatible block/geometry acceptance; “盒” ambiguity; text/geometry conflict; unknown concept; unlocatable evidence; LLM-only candidate; and one alias affecting `21/100` source terms. Assert only the first two are accepted, LLM-only remains review-required, unlocatable/out-of-schema is rejected, and `21%` impact is held for review.

- [ ] **Step 2: Run tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_normalization_decision.py -q`

Expected: FAIL because `resolve_and_decide` is absent.

- [ ] **Step 3: Implement context and conflict evaluation**

Implement exact signature:

```python
def resolve_and_decide(
    records: Sequence[NormalizationRecord],
    primitives: Sequence[CADPrimitive],
    registry: NormalizationRegistry,
    *,
    max_impact_ratio: float = 0.20,
) -> tuple[list[NormalizationRecord], SemanticView, DecisionSummary]: ...
```

Count independent evidence classes rather than adding raw confidence scores. Enforce allowed geometry/source fields per concept, reject mutually exclusive concepts, and assign stable reason codes including `UNAMBIGUOUS_RULE`, `INDEPENDENT_CONTEXT_CONFIRMED`, `LLM_ONLY`, `CONFLICTING_CONTEXT`, `OUT_OF_SCHEMA`, `UNLOCATABLE_SOURCE`, and `HIGH_IMPACT_MAPPING`. The `20%` impact hold applies to new drawing-local or LLM-derived mappings; a previously reviewed global rule is governed by registry regression instead of being rejected merely because it is common.

- [ ] **Step 4: Run tests and commit**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_normalization_decision.py project/tests/test_semantic_normalization_base.py -q`

Expected: PASS.

Commit: `git add project/cad2gis/semantic_normalization/decision.py project/tests/test_semantic_normalization_decision.py && git commit -m "feat: gate normalized semantics by evidence"`

### Task 5: Pipeline Shadow Mode and Audit Artifacts

**Files:**
- Create: `project/cad2gis/semantic_normalization/service.py`
- Create: `project/cad2gis/semantic_normalization/artifacts.py`
- Modify: `project/cad2gis/context.py:31-104`
- Modify: `project/cad2gis/pipeline.py:224-299,1674-1775`
- Modify: `project/cad2gis/report_writer.py:48-190`
- Modify: `project/config/default_config.yaml:100-119`
- Test: `project/tests/test_pipeline_semantic_normalization.py`
- Test: `project/tests/test_report_writer.py`

**Interfaces:**
- Consumes: Tasks 1-4 and parsed pipeline context.
- Produces: `normalize_context(ctx, config, llm_provider=None) -> None`, context fields `normalization_records` and `semantic_view`, and audit artifacts.

- [ ] **Step 1: Write failing pipeline order and immutability tests**

Monkeypatch pipeline stages and assert `_stage1b_semantic_normalization` runs after `_stage1_parse` and before `resolve_parsed_config`. Snapshot every primitive raw field before/after normalization and assert equality. With `semantic_normalization_shadow=true`, assert legacy GIS output is unchanged while normalization stats exist.

- [ ] **Step 2: Run tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_pipeline_semantic_normalization.py project/tests/test_report_writer.py -q`

Expected: FAIL because the new stage/context fields are absent.

- [ ] **Step 3: Implement the orchestration service and context fields**

Add `normalization_records: list[NormalizationRecord]` and `semantic_view: SemanticView | None` to `PipelineContext`. Implement `_stage1b_semantic_normalization(ctx)` and configuration keys:

```yaml
semantic_normalization_enabled: true
semantic_normalization_mode: offline
semantic_normalization_shadow: true
semantic_normalization_registry: semantic_normalization.json
semantic_normalization_max_impact_ratio: 0.20
```

The stage must be deterministic and must not mutate source primitives.

- [ ] **Step 4: Write failing artifact tests**

Assert the output audit directory contains `normalization_records.jsonl`, `normalization_summary.json`, `profile_evidence.json`, and `unknown_vocabulary.csv`; verify original text, decision reason, evidence references, and registry version are present. Assert report JSON contains separate accepted/review/rejected and method counts.

- [ ] **Step 5: Implement artifact and report output**

Implement `write_normalization_artifacts(ctx: PipelineContext, output_dir: Path) -> dict[str, str]`. Call it from the existing output/report path after an output directory is resolved. Add additive `semantic_normalization` and `profile_evidence` sections to `ReportWriter`; do not include raw CAD text in the eight-layer delivery tree.

- [ ] **Step 6: Run tests and commit**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_pipeline_semantic_normalization.py project/tests/test_report_writer.py project/tests/test_pipeline_e2e.py -q`

Expected: PASS with shadow mode output parity.

Commit: `git add project/cad2gis/semantic_normalization project/cad2gis/context.py project/cad2gis/pipeline.py project/cad2gis/report_writer.py project/config/default_config.yaml project/tests/test_pipeline_semantic_normalization.py project/tests/test_report_writer.py && git commit -m "feat: run semantic normalization in shadow mode"`

### Task 6: Profile Contracts and Region Detection Consume Accepted Concepts

**Files:**
- Modify: `project/cad2gis/profile_layers.py:38-203`
- Modify: `project/cad2gis/spatial_zone.py:503-826`
- Modify: `project/cad2gis/pipeline.py:269-278,454-619`
- Test: `project/tests/test_profile_layers.py`
- Test: `project/tests/test_spatial_zone.py`
- Test: `project/tests/test_profile_layers_multilingual.py`

**Interfaces:**
- Consumes: `SemanticView` from Task 5.
- Produces: optional `semantic_view` arguments on `detect_family`, `resolve_parsed_config`, `detect_stacked_schematic_zone`, and `finalize_spatial_partition`.

- [ ] **Step 1: Write failing Chinese and mixed-language family tests**

Translate the synthetic `building_evidence()` and `homepass_evidence()` labels/layers into registered Chinese and mixed variants. Assert the same family is selected only when the complete structural contract remains present. Assert one LLM-only concept cannot select a family and conflicting complete contracts return `AMBIGUOUS`; `resolve_parsed_config` may run both only if a future explicit hybrid family contract is installed.

- [ ] **Step 2: Run tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_profile_layers_multilingual.py project/tests/test_profile_layers.py -q`

Expected: FAIL because profile detection ignores the semantic view.

- [ ] **Step 3: Replace raw-language requirements with structure contracts**

Change signatures to:

```python
def detect_family(primitives, annotations, semantic_view: SemanticView | None = None): ...
def resolve_parsed_config(config, input_path, primitives, annotations,
                          semantic_view: SemanticView | None = None): ...
```

Keep raw legacy matches as versioned compatibility evidence, but express required groups as concepts such as premise label, boundary/service area, terminal device, optical route, and support. Include accepted evidence references, missing groups, conflicts, and registry version in `profile_resolution`.

- [ ] **Step 4: Write and implement multilingual region-title tests**

Add tests where Chinese/mixed schematic, legend, material-table, and title-block headings produce the same region roles as English headings. Extend both spatial functions with `semantic_view=None`; accepted heading concepts may support a region, while review/LLM-only concepts cannot exclude geometry by themselves.

- [ ] **Step 5: Wire the view through pipeline consumers and run tests**

Pass `ctx.semantic_view` only when `semantic_normalization_shadow` is false. Run:

`project/.venv/Scripts/python.exe -m pytest project/tests/test_profile_layers.py project/tests/test_profile_layers_multilingual.py project/tests/test_spatial_zone.py project/tests/test_no_country_pipeline_dispatch.py -q`

Expected: PASS; incomplete evidence still abstains.

- [ ] **Step 6: Commit**

Commit: `git add project/cad2gis/profile_layers.py project/cad2gis/spatial_zone.py project/cad2gis/pipeline.py project/tests/test_profile_layers.py project/tests/test_profile_layers_multilingual.py project/tests/test_spatial_zone.py && git commit -m "feat: resolve profiles from normalized structure"`

### Task 7: Object and Legend Mapping Consume Normalized Evidence

**Files:**
- Modify: `project/cad2gis/drawing_semantics.py:34-220`
- Modify: `project/cad2gis/semantic_mapper.py:94-340,658-805`
- Modify: `project/cad2gis/legend_recognizer.py:320-452`
- Modify: `project/cad2gis/pipeline.py:534-665`
- Test: `project/tests/test_drawing_semantics.py`
- Test: `project/tests/test_layer3_semantic_mapper.py`
- Test: `project/tests/test_semantic_mapper_multilingual.py`

**Interfaces:**
- Consumes: accepted `NormalizationCandidate` values and registry concept-to-target metadata.
- Produces: `map_normalized_candidate(prim, semantic_view, config) -> SemanticResult | None` and `SemanticMapper(..., semantic_view=None)`.

- [ ] **Step 1: Write failing multilingual semantic mapping tests**

Assert accepted Chinese equivalents of optical cable, FAT/PBO/FDT, pole, chamber, and infrastructure map to the same standard codes/subtypes as existing English/French examples. Assert “接头盒” does not become FAT, and `SLING WIRE`/“吊线” never receives fibre capacity or optical device relations.

- [ ] **Step 2: Run tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_mapper_multilingual.py project/tests/test_drawing_semantics.py -q`

Expected: FAIL because mapper APIs do not accept normalized evidence.

- [ ] **Step 3: Implement normalized candidate mapping without precedence inversion**

Add `semantic_view` to `SemanticMapper.__init__`. Apply original structured block/table and exact source rules first; use accepted normalization only when compatible with the selected business class. Emit evidence kind `semantic_normalization`, the rule ID, source field/value, scope, decision reason, and registry version. Never accept a review-required candidate or use INFRASTRUCTURE as fallback for unrecognized CABLE.

- [ ] **Step 4: Pass the semantic view into legend and mapper stages**

Update `_stage2d_legend` and `_stage3_semantic_map` to pass the view when consumer mode is enabled. Preserve raw designer labels and source field evidence in all mapped technical attributes.

- [ ] **Step 5: Run tests and commit**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_mapper_multilingual.py project/tests/test_drawing_semantics.py project/tests/test_layer3_semantic_mapper.py project/tests/test_legend_recognizer.py project/tests/test_semantic_delivery_gate.py -q`

Expected: PASS with no strict-field fabrication.

Commit: `git add project/cad2gis/drawing_semantics.py project/cad2gis/semantic_mapper.py project/cad2gis/legend_recognizer.py project/cad2gis/pipeline.py project/tests/test_semantic_mapper_multilingual.py project/tests/test_drawing_semantics.py project/tests/test_layer3_semantic_mapper.py && git commit -m "feat: map accepted multilingual CAD semantics"`

### Task 8: Optional Language LLM Provider and Runtime Modes

**Files:**
- Create: `project/cad2gis/semantic_normalization/llm_provider.py`
- Modify: `project/cad2gis/semantic_normalization/service.py`
- Modify: `project/cad2gis/llm_engine.py:38-248`
- Modify: `project/cad2gis/application.py:20-220`
- Modify: `project/cad2gis/__main__.py:65-153`
- Modify: `project/services/worker_cli.py:19-58`
- Modify: `project/services/conversion_api.py` at `ConversionRequest` construction/form parsing sites
- Test: `project/tests/test_semantic_language_llm.py`
- Test: `project/tests/test_application.py`
- Test: `project/tests/test_services_api.py`

**Interfaces:**
- Consumes: unresolved offline records, registry concept list, existing LLM transport/cache, and explicit runtime mode.
- Produces: `LanguageCandidateProvider.propose(records, registry) -> list[NormalizationRecord]` and modes `offline`, `offline-with-review-export`, `llm-assisted`.

- [ ] **Step 1: Write failing provider safety tests**

Inject a fake provider and cover valid candidate JSON, timeout, missing key/model, malformed JSON, invented concept, and a candidate proposing a source-absent capacity. Assert valid candidates remain `review_required`; every failure returns the exact offline accepted set and records a fallback reason.

- [ ] **Step 2: Run tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_language_llm.py project/tests/test_application.py -q`

Expected: FAIL because the language provider/mode field is absent.

- [ ] **Step 3: Implement constrained prompts, schema checks, and cache keys**

Send only unresolved short phrases, source-field type, minimal non-coordinate context, allowed concepts, and output JSON schema. Cache by input digest, context digest, registry version, prompt version, provider/model, and model digest. Reject unknown concepts/attributes before Task 4 decisions; never send full drawing geometry or coordinates.

- [ ] **Step 4: Propagate and validate runtime modes**

Add `semantic_normalization_mode: str = "offline"` to `ConversionRequest`; validate against the three exact values. `llm-assisted` may call the provider only when `enable_llm` and provider configuration are usable. All other cases degrade to offline with an audit reason. Add matching CLI/worker/API parameters without changing the existing `enable_llm` meaning for later field-candidate stages.

- [ ] **Step 5: Run tests and commit**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_language_llm.py project/tests/test_application.py project/tests/test_services_api.py project/tests/test_layer3b_llm_cache.py -q`

Expected: PASS; offline snapshots match with and without a failed provider.

Commit: `git add project/cad2gis/semantic_normalization project/cad2gis/llm_engine.py project/cad2gis/application.py project/cad2gis/__main__.py project/services/worker_cli.py project/services/conversion_api.py project/tests/test_semantic_language_llm.py project/tests/test_application.py project/tests/test_services_api.py && git commit -m "feat: add optional language candidate provider"`

### Task 9: Reviewed Feedback and Versioned Corpus Promotion

**Files:**
- Create: `project/cad2gis/semantic_normalization/feedback.py`
- Create: `project/scripts/review_semantic_vocabulary.py`
- Modify: `project/cad2gis/active_learning.py`
- Test: `project/tests/test_semantic_feedback.py`

**Interfaces:**
- Consumes: normalization records, operator decisions, base registry, positive and negative samples.
- Produces: `record_feedback`, `build_rule_proposals`, and `publish_approved_registry`; no pipeline runtime writes.

- [ ] **Step 1: Write failing feedback-scope tests**

Test `confirm_candidate`, `correct_candidate`, and `leave_unknown`. Assert corrections preserve the rejected candidate as a negative example, a single-drawing observation defaults to `drawing` scope, and an unreviewed proposal cannot modify a registry file.

- [ ] **Step 2: Run tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_feedback.py -q`

Expected: FAIL because feedback APIs do not exist.

- [ ] **Step 3: Implement append-only feedback and proposal compilation**

Define:

```python
def record_feedback(record, action, selected_concept, path) -> dict: ...
def build_rule_proposals(feedback_rows: Sequence[dict]) -> list[dict]: ...
def publish_approved_registry(base_path: Path, proposals_path: Path,
                              output_path: Path) -> str: ...
```

Require `review_status="approved"`, explicit scope, at least one positive example, at least one negative example for ambiguous terms, and a new semantic version. Publishing writes a new file, never edits the loaded production file in place.

- [ ] **Step 4: Adapt existing active-learning export**

Allow `ActiveLearner` to export normalization review rows, but keep existing semantic-result behavior compatible. Remove any path by which a conversion run calls `update_rules(..., apply=True)` automatically.

- [ ] **Step 5: Run tests and commit**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_feedback.py project/tests/test_active_learning.py -q`

Expected: PASS.

Commit: `git add project/cad2gis/semantic_normalization/feedback.py project/scripts/review_semantic_vocabulary.py project/cad2gis/active_learning.py project/tests/test_semantic_feedback.py && git commit -m "feat: add reviewed semantic vocabulary feedback"`

### Task 10: Deterministic Mutation Suite and Semantic Diff Metrics

**Files:**
- Create: `project/cad2gis/semantic_normalization/mutations.py`
- Create: `project/cad2gis/semantic_normalization/metrics.py`
- Create: `project/scripts/run_semantic_mutation_suite.py`
- Create: `project/config/semantic_regression_contract.json`
- Create: `project/tests/test_semantic_mutations.py`
- Create: `project/tests/test_semantic_metrics.py`

**Interfaces:**
- Consumes: a DXF input, seed, mutation recipe, baseline/variant contexts, and immutable source identity.
- Produces: `generate_variants(...) -> list[MutationManifest]`, `compare_semantics(...) -> SemanticDiff`, JSON/CSV/Markdown reports, and nonzero exit on hard-gate failure.

- [ ] **Step 1: Write failing reproducibility and manifest tests**

Generate a tiny DXF in `tmp_path`. Run the same recipe twice with seed `20261013` and assert identical output hashes/manifests. Assert different seeds change selected handles but never modify the source file. Cover text, language, layer/block rename, geometry jitter, evidence deletion, conflict, region-title, and combined mutations.

- [ ] **Step 2: Run tests and verify failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_mutations.py -q`

Expected: FAIL because mutation APIs do not exist.

- [ ] **Step 3: Implement non-destructive mutation generation**

Define `MutationRecipe`, `MutationOperation`, and `MutationManifest`. Copy the parsed DXF to a requested output directory, edit only manifest-selected entities, and record source/variant SHA-256, seed, HANDLE, field, before/after value, and expected invariant. Never write beside or over the source input by default.

- [ ] **Step 4: Write failing semantic diff tests**

Assert the diff reports family status, eight-layer counts, identity preservation, geometry delta after expected transforms, topology endpoint/edge preservation, strict-field additions, region leakage, accepted/review/rejected counts, unknown vocabulary, and method contribution. Assert a `21%` distribution change fails the configured `0.20` impact gate even when structural health is `1.0`.

- [ ] **Step 5: Implement metrics and CLI runner**

Implement:

```python
def compare_semantics(baseline: PipelineContext, variant: PipelineContext,
                      manifest: MutationManifest,
                      contract: RegressionContract) -> SemanticDiff: ...
```

Write `mutation_manifest.json`, `semantic_diff.json`, `summary.csv`, and `RESULTS.md`. Keep human ground truth separate from algorithm and LLM candidates.

- [ ] **Step 6: Run tests and commit**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_mutations.py project/tests/test_semantic_metrics.py -q`

Expected: PASS.

Commit: `git add project/cad2gis/semantic_normalization/mutations.py project/cad2gis/semantic_normalization/metrics.py project/scripts/run_semantic_mutation_suite.py project/config/semantic_regression_contract.json project/tests/test_semantic_mutations.py project/tests/test_semantic_metrics.py && git commit -m "test: add multilingual CAD mutation suite"`

### Task 11: Consumer Enablement and Full Acceptance Gate

**Files:**
- Modify: `project/config/default_config.yaml`
- Create: `project/tests/test_semantic_normalization_e2e.py`
- Modify: `project/scripts/validate_current_deliveries.py`
- Modify: `project/docs/README.md`

**Interfaces:**
- Consumes: all prior task interfaces and fixed Morocco/Indonesia drawings.
- Produces: default consumer-enabled offline normalization and a release-blocking acceptance command.

- [ ] **Step 1: Write failing end-to-end acceptance tests**

Add synthetic baseline, all-Chinese, mixed-language, missing-evidence, and conflict runs. Assert baseline parity; registered translation preserves family, object identity, geometry, and topology; missing evidence abstains; LLM-only stays review-required; and non-physical leakage is zero.

- [ ] **Step 2: Run acceptance tests in shadow mode and capture expected failure**

Run: `project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_normalization_e2e.py -q`

Expected: FAIL because consumers are still shadowed.

- [ ] **Step 3: Enable accepted semantic consumers by default**

Set `semantic_normalization_shadow: false` only after Tasks 1-10 pass. Preserve a runtime switch back to shadow mode. Extend delivery validation to fail on normalization misacceptance, strict-field fabrication, unresolved profile conflicts promoted to MATCHED, or any non-physical geometry leakage.

- [ ] **Step 4: Run the fixed real-drawing mutation suite**

Run against the existing approved Morocco DXF, then run normal Indonesia source conversion and delivery validation:

`project/.venv/Scripts/python.exe project/scripts/run_semantic_mutation_suite.py --input "project/data/output/AGA-Al Baraka TR2-含坐标系/AGA-Al Baraka TR2-含坐标系.dxf" --output project/data/output/_tmp/semantic_mutations --seed 20261013 --contract project/config/semantic_regression_contract.json`

Expected: original parity; known multilingual replacements preserve object identity/topology; missing/conflicting evidence produces review rather than guessed truth; LLM-only auto-acceptance and region leakage both equal `0`.

- [ ] **Step 5: Run focused, full, and delivery verification**

Run:

```powershell
project/.venv/Scripts/python.exe -m pytest project/tests/test_semantic_normalization_e2e.py project/tests/test_profile_layers.py project/tests/test_spatial_zone.py project/tests/test_drawing_semantics.py project/tests/test_layer3_semantic_mapper.py -q
project/.venv/Scripts/python.exe -m pytest project/tests -q
project/.venv/Scripts/python.exe project/scripts/validate_current_deliveries.py
python-qgis-ltr.bat project/scripts/acceptance_portable_qgis.py
```

Expected: all tests pass; both canonical deliveries validate; QGIS fixed projects reopen with zero invalid business layers and unchanged source evidence.

- [ ] **Step 6: Document operation and commit**

Document the three modes, shadow rollback, audit artifacts, vocabulary-review workflow, mutation command, and the distinction between automatic acceptance and human verification.

Commit: `git add project/config/default_config.yaml project/tests/test_semantic_normalization_e2e.py project/scripts/validate_current_deliveries.py project/docs/README.md && git commit -m "feat: enable offline multilingual semantic normalization"`
