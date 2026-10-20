# Network preview and four-level trace, wire1.4

Wire1.4 is an explicit consumer upgrade; it is not the product roadmap version.
Frozen wire1.0–1.3 contracts remain unchanged. Native QGIS/Agent consumer
acceptance remains a separate integration gate.

## Register and preview

Register `NetworkPolicy(policy_ref, assembly_rules, issue_rules)` with a trusted
`NetworkPreviewService(project_uuid, scene_uuid, actor_id, sample_kind,
scratch_root, policies, python_executable=None)`. The host chooses policy,
reviewed rules, roots and a compatible Python runtime. An embedded QGIS process
needs an explicit trusted Python executable. A caller supplies only a registered
policy reference, L0 and a bounded timeout; no paths, arbitrary rules, approval
flags or higher automation levels are accepted.

`NetworkCommandProvider(snapshot_loader, service=..., allowed_channel=...,
actor_id=...)` supports `preview()` for `topology.assemble_preview` and
`gap.generate_candidates`. Example parameters:

```json
{"policy_ref":"reviewed-network","automation_level":"L0","timeout_seconds":120}
```

The service captures a detached ReadSnapshot into a new private staging folder,
runs an isolated Python analysis worker and verifies the actual network and
issue inventory against captured input and policy. It pins input/policy/job,
worker status/log and derived JSON with hashes and sizes, then atomically
publishes a new temporary preview. `conversion_bundle.json` is the reused
generic integrity container; `artifact_kind=NETWORK_PREVIEW` distinguishes it
from CAD conversion. No source layer or engineering workspace is modified.

Previews bind namespace, actor, sample classification, snapshot, policy, engine,
Python runtime and dependency versions. Default TTL is15 minutes. Exact retries
revalidate current inputs and actual artifact binding; new intent needs a new
request UUID. Cancellation, timeout, source/context changes and failed readback
do not return a usable preview. Owner-scoped discard can clean expired previews.
Domain API `open(preview_id, current_snapshot)` requires the same current input
binding; it rejects changed policy/engine/source or repinned invented findings.
`open` also accepts bounded `timeout_seconds` and cooperative `cancelled`.
Cached command retries use these checks and reload/guard context after readback;
cancelled retries leave the existing owned artifact available until discard/TTL.

Result summaries include opaque artifact references, fingerprints, counts and
up to100 actual issues, L0 candidates, capacity checks and ZPM checks per list.
`has_more` reports truncation; domain `open()` provides the full inventory.
Wire issue summaries omit private native diagnostic metadata. A preview may
carry FAIL/UNVERIFIABLE validation; it is not engineering approval. L0 remains
unapplied, L1–L3 remain explicitly unavailable. `requires_approval=False` concerns
the temporary preview only. No revision increment, persistent execution record,
G3 commit or receipt is produced.

Inherited READs query the supplied engineering snapshot. Preview diagnostics do
not silently replace its facts; the host explicitly opens/selects the returned
view. Never keep a stale preview after the original context changes.

## Four-level trace

Wire1.4 `trace.run` uses these explicit parameters:

```json
{"policy_ref":"reviewed-network","start_uuid":"00000000-0000-0000-0000-000000000003","level":"NETWORK","direction":"BOTH","max_nodes":10000}
```

- OBJECT returns the actual object record and identity.
- NETWORK follows only confirmed active engineering relations. BOTH uses the
  confirmed subgraph; UPSTREAM/DOWNSTREAM require a confirmed structured
  `flow_direction` field (`FROM_TO`/`TO_FROM`) attached to each relation. Geometry,
  endpoint ordering, root distance and CODE prefixes never determine direction.
  TO_ROOT follows upstream to an explicitly selected root; TO_PREMISE follows
  downstream to IMB; TO_BREAK identifies known uncertain boundaries.
- FIBRE delegates to the existing verified native `fibre.trace` adapter with
  UPSTREAM/DOWNSTREAM/BOTH. Missing native context stays unknown; device topology
  is not substituted for fibres. Unconfirmed terminals/splices stop tracing.
- EVIDENCE follows explicit field associations and derivation anchors to source
  UUID/entity/row, raw/normalized values and rules. Unconfirmed or conflicting
  claims remain visible and UNVERIFIABLE. No source file is opened by this trace.

OBJECT/EVIDENCE accept BOTH only. NETWORK stops before candidates, unknown
connections or unconfirmed direction. Candidate/unknown objects never become
confirmed graph vertices. Source-object names do not prove terminal status.
The report states its coverage, boundaries, targets/path, source/network/native
bindings, truncation and fingerprint. PASS means the stated query scope was
read, not that the physical network or design is certified. Source ordering does
not change business trace fingerprints.

Use a consumer worker for previews and trace READs. Preview watchdogs cover
compute/readback; domain trace supports cooperative cancellation and node limits.
Native-query and full production-scale runtime guarantees remain later work.

## Validation

```text
python -m pytest tests/topology tests/commands/test_network_preview.py -q
python scripts/check_g1_network_contracts.py
```

Public goldens are synthetic transport examples. Tests exercise real isolated
workers and actual native topology packages; confidential acceptance stays local.
