"""Rendering and process exit policy for the CLI."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import NoReturn

import typer
from pydantic import BaseModel
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from datamimic_ce.authoring.domain.project_run import ProjectRunResult
from datamimic_ce.authoring.domain.requests import (
    BuildResult,
    ReadyBuild,
    ReadyCompileDocument,
    ReadyDecompileDocument,
    ReadyWithGapsBuild,
    RejectedBuild,
)

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_FAILED = 1
EXIT_READY_WITH_GAPS = 3


class CliOutputFormat(StrEnum):
    TEXT = "text"
    JSON = "json"


@dataclass(frozen=True)
class SystemInformation:
    version: str
    python_version: str
    operating_system: str
    config_file: str
    output_directory: str
    log_level: str


@dataclass(frozen=True)
class DemoInformation:
    name: str
    project_name: str
    description: str
    dependencies: str
    usage: str


@dataclass(frozen=True)
class DemoSummary:
    name: str
    description: str


def fail(message: str, *, code: int, output_format: CliOutputFormat = CliOutputFormat.TEXT) -> NoReturn:
    if output_format is CliOutputFormat.JSON:
        typer.echo(json.dumps({"ok": False, "error": message}, indent=2))
    else:
        typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code)


def emit_version(version: str) -> None:
    typer.echo(f"DATAMIMIC version: {version}")


def emit_system_information(information: SystemInformation) -> None:
    table = Table(title="System Information", show_header=True)
    table.add_column("Component", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("DATAMIMIC Version", information.version)
    table.add_row("Python Version", information.python_version)
    table.add_row("Operating System", information.operating_system)
    table.add_row("Config File", information.config_file)
    table.add_row("Output Directory", information.output_directory)
    table.add_row("Log Level", information.log_level)
    Console().print(table)


def emit_demo_information(information: DemoInformation) -> None:
    Console().print(
        Panel(
            "\n".join(
                (
                    "[bold]Demo Information[/bold]",
                    "",
                    f"Name: {information.project_name}",
                    f"Description: {information.description}",
                    "",
                    "Required Dependencies:",
                    information.dependencies,
                    "",
                    "Usage Example:",
                    information.usage,
                )
            ),
            title=f"Demo: {information.name}",
            border_style="green",
        )
    )


def emit_demo_list(demos: tuple[DemoSummary, ...]) -> None:
    table = Table(show_header=True, header_style="bold magenta")
    table.add_column("Name")
    table.add_column("Description")
    for demo in demos:
        table.add_row(demo.name, demo.description)
    Console().print(table)


NEXT_STEP_HINT = "Next: in that directory run datamimic authoring build . and datamimic run datamimic.xml"


def emit_project_created(project_name: str, project_dir: Path, overwritten: tuple[str, ...]) -> None:
    Console(width=80).print(
        Panel.fit(
            f"Project '{project_name}' created successfully!\n\nLocation: {project_dir}",
            title="DATAMIMIC Project Initialized",
            border_style="green",
        )
    )
    if overwritten:
        typer.echo(f"Overwritten: {', '.join(overwritten)}")
    typer.echo(NEXT_STEP_HINT)


def build_exit_code(result: BuildResult) -> int:
    if isinstance(result, ReadyBuild):
        return 0
    return EXIT_READY_WITH_GAPS if isinstance(result, ReadyWithGapsBuild) else EXIT_FAILED


def emit_authoring(
    result: BaseModel | Mapping[str, object], output_format: CliOutputFormat, *, exit_code: int
) -> NoReturn:
    if output_format is CliOutputFormat.TEXT and isinstance(result, ReadyCompileDocument):
        for diagnostic in result.diagnostics:
            typer.echo(f"{diagnostic.severity}: {diagnostic.message}", err=True)
        typer.echo(result.artifact.compiled_xml)
    elif output_format is CliOutputFormat.TEXT and isinstance(result, (ReadyBuild, ReadyWithGapsBuild)):
        for diagnostic in result.diagnostics:
            typer.echo(f"{diagnostic.severity}: {diagnostic.message}", err=True)
        for item in result.artifact.files:
            typer.echo(f"{item.sha256}  {item.path}")
        if isinstance(result, ReadyWithGapsBuild):
            typer.echo("Status: Ready with gaps")
            typer.echo(f"Action required: {result.action_required}")
    elif output_format is CliOutputFormat.TEXT and isinstance(result, ProjectRunResult):
        if result.outcome == "not_run":
            typer.echo(f"Not run: {result.not_run_reason}")
        if result.build_outcome is not None:
            typer.echo(f"Build outcome: {result.build_outcome}")
        if result.build_file_mismatches is not None:
            mismatches = ", ".join(result.build_file_mismatches)
            typer.echo(f"Build files: digest mismatch ({mismatches})" if mismatches else "Build files: digests match")
        if result.action_required is not None:
            typer.echo(f"Action required: {result.action_required}")
        for diagnostic in result.diagnostics:
            typer.echo(f"{diagnostic.severity}: {diagnostic.message}", err=True)
        if isinstance(result.build, RejectedBuild):
            for diagnostic in result.build.diagnostics:
                typer.echo(f"{diagnostic.severity}: {diagnostic.message}", err=True)
        typer.echo(f"Outcome: {result.outcome}")
    elif output_format is CliOutputFormat.TEXT and isinstance(result, ReadyDecompileDocument):
        for diagnostic in result.diagnostics:
            typer.echo(f"{diagnostic.severity}: {diagnostic.message}", err=True)
        typer.echo(result.document.model_dump_json(indent=2, exclude_none=True))
    elif isinstance(result, BaseModel):
        typer.echo(result.model_dump_json(indent=2))
    else:
        typer.echo(json.dumps(dict(result), indent=2, ensure_ascii=False))
    raise typer.Exit(exit_code)
