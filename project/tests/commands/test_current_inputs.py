"""A historical copy cannot silently become current after business facts change."""

import importlib.util
from types import SimpleNamespace

import pytest

from cad2gis.commands.adapters.generation_input import project_working_input
from cad2gis.design.staged_generation import effective_input_binding
from cad2gis.scene.service import SceneError
from tests.commands.test_effective_generation_input import fixture


@pytest.mark.parametrize("changed", [False, True])
def test_installation_matches_actual_current_public_fact_geometry(changed):
    snapshot, template, bindings = fixture()
    projected = project_working_input(snapshot, template, bindings=bindings)
    source = SimpleNamespace(
        checkpoint=SimpleNamespace(
            input_binding=effective_input_binding(projected.request)
        )
    )
    host = SimpleNamespace(
        generation_template=template,
        bindings=bindings,
        _generation_workspace=lambda: SimpleNamespace(options=[]),
    )
    if changed:
        next(
            x for x in snapshot.package.objects if x.object_type == "IMB"
        ).geometry.coordinates[0] += 10
    assert importlib.util.find_spec("cad2gis.commands.adapters.current_inputs"), (
        "installation input guard missing"
    )
    from cad2gis.commands.adapters.current_inputs import check_install_inputs

    if changed:
        with pytest.raises(SceneError) as exc:
            check_install_inputs(host, source, snapshot)
        assert exc.value.details["reason"] == "INSTALLATION_INPUT_CHANGED"
    else:
        check_install_inputs(host, source, snapshot)
