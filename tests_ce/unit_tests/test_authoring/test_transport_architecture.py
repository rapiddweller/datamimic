"""Check the public authoring transport surface."""

from pydantic import JsonValue

import datamimic_ce.authoring as authoring
from datamimic_ce.authoring.domain.requests import ProductEvidence, ReadyBuild, RejectedBuild, RunResult
from datamimic_ce.interfaces.cli import app


def test_authoring_payload_permissions_keep_complete_sample_shapes() -> None:
    assert ProductEvidence.model_fields["rows"].annotation == tuple[dict[str, JsonValue], ...]
    assert RunResult.model_fields["products"].annotation == tuple[ProductEvidence, ...]
    assert ReadyBuild.model_fields["evidence"].annotation == tuple[ProductEvidence, ...]
    assert RejectedBuild.model_fields["evidence"].annotation == tuple[ProductEvidence, ...]


def test_authoring_exports_only_the_deliberate_canonical_api() -> None:
    assert authoring.__all__ == [
        "AuthoringApplication",
        "create_authoring_application",
        "create_project_with_readme",
        "init_project",
    ]
    assert callable(authoring.init_project)
    assert callable(authoring.create_project_with_readme)


def test_rejected_build_owns_structured_diagnostics() -> None:
    assert "diagnostics" in RejectedBuild.model_fields
    assert "error" not in RejectedBuild.model_fields


def test_cli_has_exact_command_surface() -> None:
    assert {command.name for command in app.registered_commands} == {"version", "info", "init", "run"}
    authoring = next(group.typer_instance for group in app.registered_groups if group.name == "authoring")
    assert {command.name for command in authoring.registered_commands} == {
        "version",
        "schema",
        "capabilities",
        "capability",
        "reference",
        "compile",
        "decompile",
        "build",
        "model-overview",
        "field-references",
        "model-relationships",
        "validate-candidate",
        "read-descriptor",
        "read-run-output",
        "edit-descriptor",
        "run-project",
        "init",
        "lint",
        "dry-run",
        "run",
        "export-contract",
    }
