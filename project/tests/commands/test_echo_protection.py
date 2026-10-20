"""Unsupported human decisions must remain an explicit planning barrier."""

from types import SimpleNamespace

import pytest

from tests.commands.test_real_read_provider import snapshot


@pytest.mark.parametrize(
    "scope", ["native-modification", "stage-decision", "pbo-location"]
)
def test_human_decisions_are_not_ignored_by_independent_echo_candidates(scope):
    from cad2gis.commands.adapters.echo_artifacts import _protection

    value = snapshot()
    stages = {}
    events = []
    if scope == "native-modification":
        events = [{"option_key": "test", "transaction": {"action": "MODIFY"}}]
    elif scope == "stage-decision":
        stages["decisions"] = [{"decision": "unsupported-existing-decision"}]
    else:
        stages["pbo_locations"] = [{"request_id": "existing-human-location"}]
    value.source_binding["working_state"] = {"stage_reviews": stages}
    host = SimpleNamespace(
        _native=lambda: SimpleNamespace(_events=events),
        _generation_workspace=lambda: SimpleNamespace(options=[]),
    )
    with pytest.raises(ValueError, match="CAPABILITY_UNAVAILABLE"):
        _protection(host, value)
