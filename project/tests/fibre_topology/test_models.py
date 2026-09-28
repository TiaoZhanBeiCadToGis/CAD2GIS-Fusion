from dataclasses import FrozenInstanceError

import pytest

from cad2gis.fibre_topology.models import (
    ConnectionState,
    Fibre,
    RelationStatus,
    ServiceState,
    make_fibre_id,
)


def test_unknown_is_not_available_and_connection_state_is_independent():
    fibre = Fibre(
        fibre_id="C1:T01:F01",
        cable_code="C1",
        tube_no=1,
        fibre_no=1,
        global_no=1,
        service_state=ServiceState.UNKNOWN,
        connection_state=ConnectionState.SPLICED,
    )

    assert fibre.service_state is ServiceState.UNKNOWN
    assert fibre.connection_state is ConnectionState.SPLICED
    assert not fibre.is_available_for_design


def test_only_confirmed_available_fibre_is_eligible_for_design():
    fibre = Fibre(
        fibre_id="C1:T01:F02",
        cable_code="C1",
        tube_no=1,
        fibre_no=2,
        global_no=2,
        service_state=ServiceState.AVAILABLE_CONFIRMED,
        connection_state=ConnectionState.UNCONNECTED,
        certainty=RelationStatus.CONFIRMED,
    )

    assert fibre.is_available_for_design


def test_stable_fibre_id_uses_two_digit_tube_and_fibre():
    assert make_fibre_id("CDI-JAD-MAR-01-1006", 1, 1) == (
        "CDI-JAD-MAR-01-1006:T01:F01"
    )


@pytest.mark.parametrize("tube_no,fibre_no", [(0, 1), (1, 0), (-1, 1)])
def test_fibre_identity_rejects_non_positive_positions(tube_no, fibre_no):
    with pytest.raises(ValueError, match="positive"):
        make_fibre_id("C1", tube_no, fibre_no)


def test_fibre_records_are_immutable():
    fibre = Fibre(
        fibre_id="C1:T01:F01",
        cable_code="C1",
        tube_no=1,
        fibre_no=1,
        global_no=1,
        service_state=ServiceState.UNKNOWN,
        connection_state=ConnectionState.UNKNOWN,
    )

    with pytest.raises(FrozenInstanceError):
        fibre.fibre_no = 2


def test_corridor_segment_records_keep_local_extent_and_are_immutable():
    from cad2gis.fibre_topology import models

    CorridorSegment = models.CorridorSegment
    CorridorSegmentMember = models.CorridorSegmentMember
    segment = CorridorSegment(
        segment_id="corridor-segment:shared",
        geometry_wkb_hex="010200000000000000000000000000000000000000",
        length_m=3.919,
        derivation="GEOMETRY_OVERLAP",
        status=RelationStatus.CONFIRMED,
    )
    member = CorridorSegmentMember(
        segment_id=segment.segment_id,
        cable_code="CDI-JAD-MAR-01-1006",
        start_measure=0.0,
        end_measure=0.1,
        direction="FORWARD",
        source_feature_id="12",
    )

    assert segment.length_m == 3.919
    assert member.direction == "FORWARD"
    with pytest.raises(FrozenInstanceError):
        member.direction = "REVERSE"
