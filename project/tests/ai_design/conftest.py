from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from shapely.geometry import Point

from cad2gis.design.gaps import EngineeringGap, GapKind, GapSeverity
from cad2gis.knowledge.models import StandardChunk, StandardDocument


class _Inventory:
    def __init__(self, gap: EngineeringGap) -> None:
        self.gaps = (gap,)
        self.input_version = "RUN-FIXTURE"
        self.profile = "indonesia"
        self.spatial_status = SimpleNamespace(value="GEOREFERENCED")

    def select(self, gap_ids):
        selected = tuple(item for item in self.gaps if item.gap_id in set(gap_ids))
        if len(selected) != len(set(gap_ids)):
            raise ValueError("Unknown gap_id")
        return selected


class _Workspace:
    def __init__(self, root: Path, package, inventory: _Inventory) -> None:
        self.root = root
        self._package = package
        self._inventory = inventory

    def _load_or_freeze_input(self):
        return self._package, {}, {"name": "indonesia"}

    def _validated_inventory(self, package, profile):
        return self._inventory

    def _latest_gap_decisions(self, inventory):
        return {}


@pytest.fixture
def standard_chunks() -> tuple[StandardChunk, ...]:
    document = StandardDocument(
        document_id="fixture-standard",
        title="Fixture telecom standard",
        version="v1",
        source_path=Path("fixture-standard.pdf"),
        sha256="B" * 64,
        profiles=("*",),
        review_status="REVIEWED_REFERENCE",
        object_types=("IMB", "CABLE"),
        rule_ids=("RES-001",),
    )
    return (
        StandardChunk.create(
            chunk_id="KCH-FIXTURE-1",
            document=document,
            section="Hausanschluss",
            page_start=12,
            page_end=12,
            text="Synthetic fixture evidence, not a real engineering threshold.",
            extraction_status="EXTRACTED",
        ),
    )


@pytest.fixture
def ai_workspace(tmp_path: Path):
    gap = EngineeringGap.create(
        input_version="RUN-FIXTURE",
        kind=GapKind.UNCONNECTED_PREMISE,
        severity=GapSeverity.REVIEW,
        layer="IMB",
        object_ids=("IMB:1", "BOITE:B1"),
        rule_id="RES-001",
        summary="Synthetic unconnected premise",
        evidence=({"object_ref": "IMB:1", "candidate_anchor_ref": "BOITE:B1"},),
        allowed_actions=("CONFIRMED_VALID", "EXCLUDED", "NEEDS_INFORMATION"),
    )
    layers = {
        "IMB": pd.DataFrame([
            {
                "CODE": "1",
                "TYPE_IMB": "HOUSE",
                "CAPACITY": 8,
                "OPENAI_API_KEY": "must-not-leak",
                "geometry": Point(0, 0),
            },
            {"CODE": "UNRELATED", "TYPE_IMB": "HOUSE", "geometry": Point(99, 99)},
        ]),
        "BOITE": pd.DataFrame([
            {"CODE": "B1", "TYPE_BOITE": "PBO", "geometry": Point(5, 0)},
        ]),
    }
    relation = SimpleNamespace(
        rule_id="REL-001",
        relation_type="SERVICE",
        confirmation_status="CONFIRMED",
        source_layer="IMB",
        source_code="1",
        target_layer="BOITE",
        target_object_code="B1",
    )
    manifest = SimpleNamespace(
        conversion_run_id="RUN-FIXTURE",
        project_profile="indonesia",
        crs_status="CONFIRMED_FROM_SOURCE",
        files=(SimpleNamespace(role="GPKG", sha256="A" * 64),),
    )
    package = SimpleNamespace(manifest=manifest, layers=layers, relations=(relation,), issues=())
    return _Workspace(tmp_path, package, _Inventory(gap))


@pytest.fixture
def packet(ai_workspace, standard_chunks):
    from cad2gis.ai_design.evidence import build_evidence_packet

    gap_id = ai_workspace._inventory.gaps[0].gap_id
    return build_evidence_packet(ai_workspace, [gap_id], standard_chunks)


@pytest.fixture
def valid_intent():
    def factory(packet):
        return {
            "task_kind": "PREMISE_CONNECTION",
            "target_refs": ["IMB:1"],
            "anchor_refs": ["BOITE:B1"],
            "via_refs": [],
            "route_policy": "REUSE_FIRST",
            "proposed_actions": [
                {"action": "CONNECT_TO_ANCHOR", "capacity": 8, "source_ref": "IMB:1"}
            ],
            "assumptions": ["Uses only the selected fixture facts."],
            "blocking_inputs": [],
            "standard_refs": [packet.standard_chunks[0]["chunk_id"]],
            "evidence_refs": [packet.selected_gap_ids[0], "IMB:1", "BOITE:B1"],
            "rationale": "Connect the selected premise to the explicitly related anchor.",
            "expected_benefits": ["Closes the selected service gap."],
            "risks": ["Requires deterministic route validation."],
            "alternative_rank": 1,
        }

    return factory
