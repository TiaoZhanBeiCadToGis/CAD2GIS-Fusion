"""Install only a generation evaluated against the current canonical facts."""

from cad2gis.design.staged_generation import effective_input_binding
from cad2gis.scene.service import SceneError

from .generation_input import bindings_for, project_working_input


def check_install_inputs(host, source, snapshot):
    projected = project_working_input(
        snapshot,
        host.generation_template,
        bindings=bindings_for(host),
        native_workspace=host._generation_workspace(),
    )
    if effective_input_binding(projected.request) != source.checkpoint.input_binding:
        raise SceneError("VERSION_CONFLICT", reason="INSTALLATION_INPUT_CHANGED")
