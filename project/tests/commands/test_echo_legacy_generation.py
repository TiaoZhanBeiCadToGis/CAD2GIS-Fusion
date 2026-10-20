"""A new command envelope must not rename the inherited native generator."""

from cad2gis.commands.review import ReviewCommandProvider
from tests.commands.test_current_design import execute, request
from tests.commands.test_echo_project import service
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def test_new_host_preserves_native_checkpoint_family_and_current_installation(
    tmp_path, eja02_design
):
    host = service(tmp_path, eja02_design)
    execute(host, "project.migrate_review", {})
    generated, result, _ = execute(
        host,
        "design.regenerate_working_copy",
        {
            "output_name": "legacy_under_new_host",
            "reason": "Keep actual native algorithm provenance",
        },
    )
    assert result.contract_version == "1.12"
    source = host._generation_source(generated.execution_id)
    assert source.job["generator_contract"] == "1.11"
    assert source.checkpoint.executed_stages
    execute(
        host,
        "design.install_generation",
        {
            "generation_execution_id": str(generated.execution_id),
            "reason": "Select inherited native copy",
        },
    )
    current = host.read_snapshot().context()
    reopened = service(tmp_path, eja02_design, old=host)
    assert reopened.read_snapshot().context() == current
    read = ReviewCommandProvider(service=reopened).request(
        request(reopened, "design.read_current", {})
    )
    assert read.status == "SUCCEEDED" and read.contract_version == "1.12"
    assert read.data["generation_execution_id"] == str(generated.execution_id)
