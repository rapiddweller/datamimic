# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Construct the CE adapters only when an application is explicitly requested."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from datamimic_ce.authoring.domain.project_scaffold import (
    ProjectInitResult,
    ProjectPattern,
    ProjectScaffold,
    ProjectScaffoldFile,
)
from datamimic_ce.authoring.domain.requests import DEFAULT_AUTHORING_DESCRIPTOR_PATH, PROJECT_ENTRY_PATH

if TYPE_CHECKING:
    from datamimic_ce.authoring.application.app import AuthoringApplication
    from datamimic_ce.authoring.application.queries import ModelInspection


def open_model_inspection(root: Path) -> ModelInspection:
    """Bind the static project API without constructing executors, runners or writers."""
    from datamimic_ce.authoring.adapters.bounded_execution_policy import CeBoundedExecutionPolicy
    from datamimic_ce.authoring.adapters.catalog import CeDslCatalog
    from datamimic_ce.authoring.adapters.dm_json_codec import CeDmJsonCodec
    from datamimic_ce.authoring.adapters.validator import CeDescriptorValidator
    from datamimic_ce.authoring.adapters.workspace import WorkspaceReader
    from datamimic_ce.authoring.application.build import BuildPreflight
    from datamimic_ce.authoring.application.queries import ModelInspection

    project = WorkspaceReader(root, PROJECT_ENTRY_PATH)
    codec = CeDmJsonCodec()
    validator = CeDescriptorValidator(project, profile_loader=project.load_connection_profile)
    preflight = BuildPreflight(codec, validator, CeBoundedExecutionPolicy())
    return ModelInspection(project, preflight, CeDslCatalog.exporter_names)


def create_authoring_application(
    workspace_root: Path | None = None,
    descriptor_path: PurePosixPath = DEFAULT_AUTHORING_DESCRIPTOR_PATH,
    environment: Mapping[str, str] | None = None,
    *,
    canonical_descriptor_path: bool = False,
) -> AuthoringApplication:
    from datamimic_ce.authoring.adapters.bounded_execution_policy import CeBoundedExecutionPolicy
    from datamimic_ce.authoring.adapters.bounded_executor import CeBoundedExecutor
    from datamimic_ce.authoring.adapters.catalog import CeDslCatalog
    from datamimic_ce.authoring.adapters.dm_json_codec import CeDmJsonCodec
    from datamimic_ce.authoring.adapters.external_effects import CeExternalEffectsDetector
    from datamimic_ce.authoring.adapters.project_runner import CeProjectRunner
    from datamimic_ce.authoring.adapters.validator import CeDescriptorValidator
    from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
    from datamimic_ce.authoring.application.app import AuthoringApplication

    workspace = AuthoringWorkspaceContext(workspace_root if workspace_root is not None else Path.cwd(), descriptor_path)
    if canonical_descriptor_path:
        canonical = workspace.resolve_descriptor_path().relative_to(workspace.root).as_posix()
        workspace = AuthoringWorkspaceContext(workspace.root, PurePosixPath(canonical))
    # Build always proves the project entry, whichever descriptor the other operations are bound to.
    project = AuthoringWorkspaceContext(workspace.root, PROJECT_ENTRY_PATH)

    codec = CeDmJsonCodec()
    return AuthoringApplication(
        catalog=CeDslCatalog(codec),
        validator=CeDescriptorValidator(workspace, profile_loader=workspace.load_connection_profile),
        executor=CeBoundedExecutor(workspace, environment),
        descriptor_contract=codec,
        bounded_execution_policy=CeBoundedExecutionPolicy(),
        files=project,
        descriptor_path=workspace.descriptor_path,
        project_validator=CeDescriptorValidator(project, profile_loader=project.load_connection_profile),
        project_executor=CeBoundedExecutor(project, environment),
        external_effects=CeExternalEffectsDetector(project),
        project_runner=CeProjectRunner(project, environment),
    )


def init_project(root: Path, pattern: ProjectPattern) -> ProjectInitResult:
    """Create the canonical Authoring starter without replacing existing files."""
    from datamimic_ce.authoring.adapters.workspace import write_project_scaffold

    scaffold = create_authoring_application().scaffold(pattern)
    try:
        write_project_scaffold(root, scaffold)
    except FileExistsError as error:
        return ProjectInitResult.from_input_error(f"these files exist already: {error}")
    except (ValueError, OSError) as error:
        return ProjectInitResult.from_input_error(str(error))
    return ProjectInitResult.written(pattern, tuple(file.path for file in scaffold.files))


def create_project_with_readme(root: Path, readme: str, *, overwrite: bool) -> tuple[str, ...]:
    """Write the full starter layout and report the files that were replaced."""
    from datamimic_ce.authoring.adapters.workspace import write_project_scaffold

    starter = create_authoring_application().scaffold(ProjectPattern.FLAT)
    project_files = (*starter.files, ProjectScaffoldFile(PurePosixPath("README.md"), readme))
    return write_project_scaffold(
        root,
        ProjectScaffold(starter.pattern, project_files),
        overwrite=overwrite,
        directories=("data", "output", "script", "config"),
    )
