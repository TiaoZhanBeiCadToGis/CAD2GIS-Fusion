"""Ledger projections preserve the exhaustive reader's decisions and ordering."""
from __future__ import annotations

import json
import random

import pytest
from shapely.geometry import LineString, Point, Polygon

from cad2gis import field_evidence as ledger
from fusion_test_helpers import feature


def _row(field, value, status="ACCEPTED", level="SOURCE_STRICT"):
    return dict(field=field, value=value, decision_status=status,
                evidence_level=level, source_type=" SOURCE ", rule_id="original",
                source_refs=[" source:1 ", "", "source:2"], confidence="0.9",
                scope=" object ")


def _exhaustive_index(obj):
    result = {}
    for item in ledger.field_evidence_history(obj):
        if item.decision_status == "ACCEPTED":
            result[item.field] = item
    return result


@pytest.mark.parametrize("encoded", [False, True])
@pytest.mark.parametrize("geometry", [Point(0, 0), LineString([(0, 0), (1, 1)]),
                                     Polygon([(0, 0), (2, 0), (0, 2)])])
def test_lookup_matches_exhaustive_history_with_mixed_decisions(encoded, geometry):
    rows = [_row(" capACITE ", 48), _row("MODULO", 6, "SUPERSEDED"),
            None, "bad", _row("CAPACITE", 96, "UNRESOLVED"),
            _row("modulo", 12, " accepted ", "HUMAN_CONFIRMED"),
            _row("CODE", {"nested": ["original"]}),
            _row("CAPACITE", 144, "STALE"), _row("", None)]
    # Inconsistent accepted duplicates must retain the existing last-wins
    # behavior; a read optimization does not decide new evidence precedence.
    rows += [_row("capACITE", 72, level="RULE_INFERRED")]
    obj = feature("CABLE", "mixed", geometry)
    for seed in range(12):
        shuffled = list(rows)
        random.Random(seed).shuffle(shuffled)
        obj.fixed_props["FIELD_EVIDENCE_JSON"] = json.dumps(shuffled) if encoded else shuffled
        expected = _exhaustive_index(obj)
        assert list(ledger.field_evidence_index(obj).items()) == list(expected.items())
        for field in ("CAPACITE", " modulo ", "CODE", "", "missing"):
            assert ledger.evidence_for(obj, field) == expected.get(field.strip().upper())


def test_single_field_lookup_normalizes_only_the_selected_decision(monkeypatch):
    rows = [_row(f"F{i}", i) for i in range(100)]
    rows += [_row("TARGET", "original"), _row("TARGET", "reject", "UNRESOLVED")]
    obj = feature("SITE", "one", Point(0, 0), {"FIELD_EVIDENCE_JSON": json.dumps(rows)})
    calls = []
    original = ledger.FieldEvidence.from_dict

    def tracked(row):
        calls.append(row)
        return original(row)

    monkeypatch.setattr(ledger.FieldEvidence, "from_dict", tracked)
    assert ledger.evidence_for(obj, "target").value == "original"
    assert len(calls) == 1


def test_lookup_observes_external_edits_and_ledger_writes():
    rows = [_row("CODE", "first")]
    obj = feature("SITE", "edit", Point(0, 0), {"FIELD_EVIDENCE_JSON": rows})
    assert ledger.evidence_for(obj, "CODE").value == "first"
    rows[0]["value"] = "external"
    assert ledger.evidence_for(obj, "CODE").value == "external"
    obj.fixed_props["FIELD_EVIDENCE_JSON"] = json.dumps([_row("CODE", "replacement")])
    assert ledger.evidence_for(obj, "CODE").value == "replacement"
    ledger.attach_field_evidence(obj, ledger.FieldEvidence.from_dict(_row("CODE", "reviewed")))
    assert ledger.evidence_for(obj, "CODE").value == "reviewed"
    ledger.invalidate_field_evidence(obj, "CODE")
    assert ledger.evidence_for(obj, "CODE") is None
    assert [item.value for item in ledger.field_evidence_history(obj)] == ["replacement", "reviewed"]


@pytest.mark.parametrize("raw", [None, "broken", "{}", 12, {}, []])
def test_lookup_preserves_malformed_history_behavior(raw):
    obj = feature("SITE", "bad", Point(0, 0), {"FIELD_EVIDENCE_JSON": raw})
    assert ledger.field_evidence_history(obj) == []
    assert ledger.field_evidence_index(obj) == {}
    assert ledger.evidence_for(obj, "CODE") is None
