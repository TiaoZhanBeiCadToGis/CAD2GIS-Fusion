# Task 1 Hidden-Truth Benchmark V2 Specification

## Objective

Upgrade the existing completed-design evaluator into a safe, explainable benchmark for the paired Task 1 survey/full-design sample. The evaluator must reward engineering validity first and compare the historical design only as a non-unique reference.

## Safety boundary

- The design runner reads only the public scenario package.
- The evaluator reads hidden truth only after receiving a completed immutable result.
- Reports contain aggregate metrics, counts and reason codes; they never expose hidden object assignments or geometries.
- `IMB.BPE_CODE` exact agreement is a soft historical similarity metric, not a design input or a hard acceptance rule.
- A different design can remain eligible when demand, topology, capacity and reference constraints pass.

## Metric model

Every metric has a value or an explicit unavailable reason, a basis label and a hard/soft classification.

### Hard engineering gates

- eight-layer presence;
- code uniqueness;
- CRS consistency;
- demand conservation;
- IMB-to-BOITE and CABLE endpoint referential integrity;
- declared capacity limits;
- root reachability for served demand.

### Soft hidden-truth comparisons

- per-layer code precision/recall/F1 and count ratio;
- historical service-assignment agreement;
- exact endpoint-pair precision/recall/F1;
- nearest-device distance within an explicit tolerance;
- cable-route nearest Hausdorff distance;
- best-match ZPM/ZNRO polygon IoU;
- aggregate capacity and demand differences.

Exact identifier or geometry equality is never the sole acceptance criterion.

## Topology interpretation

SITE and BOITE codes are nodes. Valid CABLE `ORIGINE/EXTREMITE` references form an undirected reachability graph because project endpoint direction is not yet a formally confirmed upstream/downstream contract. SITE nodes are roots. A building is root-reachable only when its result-side representative BOITE reference exists and is connected to at least one SITE.

This is a benchmark proxy, not proof of a valid optical path, splitter chain or per-fibre route.

## Compatibility

- Preserve current `BenchmarkReport.metrics` scalar keys.
- Add structured metric details and unavailable metric codes without breaking the CLI JSON shape.
- Existing perfect-copy and alternative-valid-design tests continue to pass.
- The report schema version becomes explicit.

## Non-goals

- No candidate design generation.
- No truth-guided repair or option selection.
- No automatic promotion to construction grade.
- No fibre, splitter, port, rack or optical-loss comparison until those result relations exist.
