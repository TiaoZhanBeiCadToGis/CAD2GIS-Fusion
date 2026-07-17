from cad2gis.contracts import ConfidenceLevel, DecisionSource, Evidence, SemanticCandidate, SourceRef
from cad2gis.domain.ftth import FTTHProfile
from cad2gis.llm.client import resolve_unresolved_candidates

from conftest import profile_dir


class FakeResolver:
    calls = 0

    def __init__(self, target_layer="BOITE"):
        self.target_layer = target_layer

    def resolve_signature(self, signature):
        self.calls += 1
        return {"target_layer": self.target_layer, "candidate_attributes": {"TYPE": "PBO"}, "reason": "test", "review_required": True}


def test_llm_resolves_group_once_and_keeps_review_gate(tmp_path) -> None:
    source = SourceRef("sample.dxf", None, "99")
    candidate = SemanticCandidate(
        source, "UNRESOLVED", {"type": "Point", "coordinates": [0, 0]}, {},
        [Evidence("unmapped_signature", {"layer": "X", "block": "Y", "texts": []})],
        ConfidenceLevel.UNRESOLVED, DecisionSource.RULE, True,
    )
    resolver = FakeResolver()
    cache_path = tmp_path / "llm_cache.json"
    output = resolve_unresolved_candidates([candidate], resolver, FTTHProfile.load(profile_dir()), cache_path)
    assert resolver.calls == 1
    assert output[0].target_layer == "BOITE"
    assert output[0].decision_source == DecisionSource.LLM
    assert output[0].review_required is True
    assert cache_path.exists()


def test_llm_cannot_turn_equipment_point_into_service_area(tmp_path) -> None:
    candidate = SemanticCandidate(
        SourceRef("sample.dxf", None, "100"),
        "UNRESOLVED",
        {"type": "Point", "coordinates": [0, 0]},
        {},
        [Evidence("unmapped_signature", {"layer": "HUB", "block": "UNKNOWN", "texts": []})],
        ConfidenceLevel.UNRESOLVED,
        DecisionSource.RULE,
        True,
    )
    output = resolve_unresolved_candidates(
        [candidate], FakeResolver("ZPM"), FTTHProfile.load(profile_dir()), tmp_path / "llm_cache.json"
    )
    assert output[0].target_layer == "UNRESOLVED"
    assert output[0].decision_source == DecisionSource.RULE
