"""CLI application actions for runtime, projects, and packaged demos."""

from __future__ import annotations

import json
import logging
import os
import platform
from pathlib import Path

import toml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from datamimic_ce.authoring.contracts import ProjectParam
from datamimic_ce.domains.api import get_datamimic_lib_version
from datamimic_ce.engine.runtime.api import load_descriptor_properties, run
from datamimic_ce.engine.runtime.contracts import PlatformConfiguration, RunRequest
from datamimic_ce.errors import DomainError, IssueCode, UserErrorBase, parser_validation_error

# isort: split
import datamimic_ce.interfaces.cli.presenter as cli_presenter
from datamimic_ce.interfaces.cli.presenter import DemoInformation, DemoSummary, SystemInformation
from datamimic_ce.interfaces.demo import handle_demo
from datamimic_ce.interfaces.project import (
    create_project_structure,
    validate_project_name,
)
from datamimic_ce.resources.api import demo_names, demo_root

logger = logging.getLogger("DATAMIMIC")


class DemoMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore")

    project_name: str = Field("Unknown", validation_alias="projectName")
    description: str = "No description available"
    dependencies: str = "No dependencies specified"
    usage: str = "No usage example available"


def show_version() -> None:
    cli_presenter.emit_version(get_datamimic_lib_version() or "unknown")


def show_system_information() -> None:
    cli_presenter.emit_system_information(
        SystemInformation(
            version=get_datamimic_lib_version() or "unknown",
            python_version=platform.python_version(),
            operating_system=platform.platform(),
            config_file=os.getenv("DATAMIMIC_CONFIG", "Default"),
            output_directory=os.getenv("DATAMIMIC_OUTPUT_DIR", "Current Directory"),
            log_level=os.getenv("DATAMIMIC_LOG_LEVEL", "INFO"),
        )
    )


def initialize_project(project_name: str, target_directory: Path | None, force: bool) -> None:
    if not validate_project_name(project_name):
        cli_presenter.fail(
            "Project name can only contain letters, numbers, underscores, and dashes", code=cli_presenter.EXIT_USAGE
        )
    project_dir = (target_directory or Path.cwd()) / project_name
    if project_dir.exists() and not force:
        cli_presenter.fail(
            f"Directory '{project_dir}' already exists. Use --force to overwrite", code=cli_presenter.EXIT_FAILED
        )
    if project_dir.is_file():
        cli_presenter.fail(f"'{project_dir}' exists and is a file", code=cli_presenter.EXIT_FAILED)
    try:
        overwritten = create_project_structure(project_dir, overwrite=force)
    except (OSError, ValueError) as error:
        cli_presenter.fail(f"Init failed: {error}", code=cli_presenter.EXIT_FAILED)
    cli_presenter.emit_project_created(project_name, project_dir, overwritten)


def show_demo_information(demo_name: str) -> None:
    demo_dir = Path(str(demo_root())) / demo_name
    metadata_path = demo_dir / "info.toml"
    if not metadata_path.is_file():
        cli_presenter.fail(f"Demo '{demo_name}' not found", code=cli_presenter.EXIT_FAILED)
    try:
        metadata = DemoMetadata.model_validate(toml.load(str(metadata_path)))
    except (OSError, ValidationError) as error:
        cli_presenter.fail(f"Cannot read demo metadata: {error}", code=cli_presenter.EXIT_FAILED)
    cli_presenter.emit_demo_information(
        DemoInformation(
            name=demo_name,
            project_name=metadata.project_name,
            description=metadata.description,
            dependencies=metadata.dependencies,
            usage=metadata.usage,
        )
    )


def list_demos() -> None:
    demos_path = Path(str(demo_root()))
    summaries: list[DemoSummary] = []
    for demo_dir in sorted(demos_path.iterdir()):
        metadata_path = demo_dir / "info.toml"
        if demo_dir.is_dir() and metadata_path.is_file():
            metadata = DemoMetadata.model_validate(toml.load(str(metadata_path)))
            summaries.append(DemoSummary(metadata.project_name, metadata.description))
    cli_presenter.emit_demo_list(tuple(summaries))


def create_demo(
    demo_name: str | None,
    target_directory: Path | None,
    overwrite: bool,
    all_demos: bool,
) -> None:
    demos_path = Path(str(demo_root()))
    if all_demos:
        if target_directory is None:
            cli_presenter.fail("Target directory is required with --all", code=cli_presenter.EXIT_FAILED)
        else:
            target_directory.mkdir(parents=True, exist_ok=True)
            for demo in sorted(demos_path.iterdir()):
                if demo.is_dir():
                    handle_demo(demo.name, demo, overwrite, target_directory / demo.name)
        return
    if demo_name is None:
        cli_presenter.fail("Specify a demo name or use --all", code=cli_presenter.EXIT_FAILED)
        return
    if demo_name not in demo_names():
        # Before the target directory is made: an unknown name must leave nothing behind.
        cli_presenter.fail(f"Demo '{demo_name}' not found", code=cli_presenter.EXIT_FAILED)
    handle_demo(demo_name, demos_path / demo_name, overwrite, target_directory)


def _runtime_parameters(params: list[str] | None, params_env: list[str] | None) -> dict[str, str]:
    properties: dict[str, str] = {}
    for option, entries in (("--param", params), ("--param-env", params_env)):
        for entry in entries or []:
            try:
                param = ProjectParam.parse(entry, "ENV_NAME" if option == "--param-env" else "VALUE")
            except ValueError as error:
                cli_presenter.fail(f"{option} {error}", code=cli_presenter.EXIT_USAGE)
            name, value = param.name, param.value
            if name in properties:
                cli_presenter.fail(f"Duplicate runtime property: {name}", code=cli_presenter.EXIT_USAGE)
            if option == "--param-env":
                if not value.isidentifier():
                    cli_presenter.fail(
                        "--param-env requires a valid environment variable name", code=cli_presenter.EXIT_USAGE
                    )
                if value not in os.environ:
                    cli_presenter.fail(
                        f"Environment variable for runtime property '{name}' is not set", code=cli_presenter.EXIT_USAGE
                    )
                value = os.environ[value]
            properties[name] = value
    return properties


def execute_descriptor(
    descriptor_path: Path,
    platform_configs: str | None,
    task_id: str | None,
    test_mode: bool,
    params: list[str] | None = None,
    params_env: list[str] | None = None,
) -> None:
    """Production execution uses the normal runtime lifecycle."""
    parameters = _runtime_parameters(params, params_env)
    try:
        platform_config_values = json.loads(platform_configs) if platform_configs is not None else {}
    except ValueError as error:
        # The JSON decoder raises plain ValueError for integers above Python's digit limit.
        cli_presenter.fail(f"Invalid platform configuration JSON: {error}", code=cli_presenter.EXIT_USAGE)
    try:
        validated_configs = PlatformConfiguration.model_validate(platform_config_values)
    except ValidationError as error:
        location = error.errors(include_input=False)[0]["loc"]
        if location:
            cli_presenter.fail(f"Invalid --platform-configs value for {location[0]}", code=cli_presenter.EXIT_USAGE)
        cli_presenter.fail("--platform-configs must be a JSON object", code=cli_presenter.EXIT_USAGE)
    descriptor = descriptor_path.resolve()
    if not descriptor.is_file():
        missing = parser_validation_error(code=IssueCode.PARSER_DESCRIPTOR_NOT_FOUND, name=str(descriptor))
        cli_presenter.fail(str(missing), code=cli_presenter.EXIT_FAILED)
    original_directory = Path.cwd()
    try:
        os.chdir(descriptor.parent)
        logger.info(f"Changed working directory to: {descriptor.parent}")
        request = RunRequest(
            descriptor_path=descriptor,
            task_id=task_id,
            platform_props={**load_descriptor_properties(descriptor), **parameters},
            platform_configs=validated_configs,
            test_mode=test_mode,
        )
        run(request)
    except (UserErrorBase, DomainError) as error:
        cli_presenter.fail(
            error.message if isinstance(error, DomainError) else str(error), code=cli_presenter.EXIT_FAILED
        )
    finally:
        os.chdir(original_directory)
        logger.info(f"Reverted working directory to: {original_directory}")
