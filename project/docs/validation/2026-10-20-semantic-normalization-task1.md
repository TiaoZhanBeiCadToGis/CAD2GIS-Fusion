# Multilingual normalization — Task 1 validation

Base branch: `develop/0-basic-environment` at `744ca98139123b0f3ef32201caf9220a70a19e09`.
Scope: Task 1 of `docs/superpowers/plans/2026-10-13-multilingual-semantic-normalization.md`.

## Changes

- Frozen source terms, candidates, records and concept definitions; tuple sequences and recursively read-only, defensively copied JSON attributes. `to_dict`/`from_dict` round-trip records without changing raw text. Immutable objects support `deepcopy`, used by `AppConfig.profile_base()`.
- Evidence ID is SHA-256 over UTF-8 canonical JSON with sorted keys and compact separators: exact source fingerprint, layout, HANDLE, field and raw value. Full-width text is preserved in identity; component delimiters cannot collide.
- `SemanticView` snapshots accepted records by `(handle, layout)`; review/rejected records are excluded. Records default to review-required. Registry matching emits candidates, never accepted records.
- Registry schema 1 / version 1.0.0 validates the whole document before publication: duplicate JSON keys/rule IDs/concepts, unknown concept references and attributes, malformed lists/source fields/geometry/layers, scope, approval state, normalized conflicting aliases, positive and negative examples. Matching is whole-term NFKC/casefold/whitespace matching, not substring inference.
- Seed vocabulary covers Chinese/English/French terms, region headings, Imm, Home Number, FAT/PBO/BPE/FDT/Rack, pole/chamber, optical cable, fibre count, ZPM/ZNRO. Generic box/node terms, isolated numbers and non-optical support terms remain unmatched.
- `AppConfig` loads the registry from its config directory using existing fallback conventions; an invalid registry raises `ConfigError` and clears the previously loaded registry. The optional YAML `semantic_normalization_registry` filename is honored.

No source CAD model, pipeline stage, profile recognizer, layer writer, or formal output integration is changed.

## Commands actually run

Linux, Python 3.12.14, pytest 9.1.1. The Windows executable from the plan is unavailable here, so commands ran from `project/` with `python`.

| Command | Result |
| --- | --- |
| Initial `python -m pytest tests/test_semantic_normalization_registry.py -q` before implementation | Expected collection failure: missing `cad2gis.semantic_normalization` |
| Final `python -m pytest tests/test_semantic_normalization_registry.py -q` | **45 passed** |
| `python -m pytest tests/test_semantic_normalization_registry.py tests/test_config_overlays.py -q` | **47 passed, 2 failed** (missing real DWG inputs below) |
| `python -m pytest tests/test_profile_layers.py -k 'not known_recipe_reconstructs' -q` | **18 passed, 1 deselected** |
| `python -m pytest -q` on the reconstructed local subset | **65 passed, 3 failed** (missing real DWG inputs below) |
| Upstream unmodified `config.py`, same existing overlay/profile tests | **20 passed, the same 3 failed** |
| `python -m compileall -q cad2gis/semantic_normalization cad2gis/config.py` | Passed |
| `git diff --check` | Passed |

Missing-input failures (also reproduced using upstream `config.py`):

1. `tests/test_config_overlays.py::test_gorontalo_profile_enables_validated_homepass_area_contract`
2. `tests/test_config_overlays.py::test_aga_profile_authorizes_building_and_schematic_capabilities`
3. `tests/test_profile_layers.py::test_known_recipe_reconstructs_previous_effective_configuration`

The first two raise `FileNotFoundError`; the third raises `StopIteration` while locating real source files. Inputs unavailable locally:

- `data/cad_input/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg`
- `data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg`

Git HTTPS clone could not authenticate. Repository text files needed for these tests were fetched through the GitHub connector at the fixed base SHA; this local subset is **not the entire repository**. The bare pytest result above is not a full repository regression result. Full regression, real delivery validation and QGIS acceptance remain unverified in this environment; none are claimed to pass.

## Review and deliberate boundaries

An independent read-only review found a direct-construction scalar immutability gap in `ConceptDefinition`. Although classified minor by the reviewer because registry loading already validates scalars, it was treated as an API invariant issue and fixed: a new test failed first, scalar validation was added, and the 45-test suite passed. No remaining review findings.

- Context/geometry acceptance, LLM-only rejection decisions, impact gates and evidence localization remain Task 4. No automatic acceptance path exists in this task. Callers must not manually label unchecked records accepted.
- Scoped rules can be validated and stored, but `match(surface, source_field)` only returns approved global rules because it has no project/drawing scope argument. Cost: scoped recall waits for explicit scope resolution rather than leaking into global matching.
- The initial fibre-count seed covers exact `24芯`, `24 FO`, `24 fibres` evidence only; parameterized number/unit grammar belongs to Task 2. These are capacity candidates, not permission to write a capacity field without context.
- Native `text_content` and legacy/spec `text` source-field names are both explicit supported names. Tagged attributes use `block_attrs:TAG`; generic `block_attrs` authorizes such tags without rewriting the original key.
- Unknown text matches nothing. Unknown candidate concepts are rejected by registry loading. This task does not add a runtime engine or grant manually constructed candidates schema authority.
