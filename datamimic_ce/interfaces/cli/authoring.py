"""File/stdin transport for the typed Authoring application."""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath
from typing import Annotated

import typer
from pydantic import TypeAdapter, ValidationError

from datamimic_ce.authoring import create_authoring_application, init_project, open_model_inspection
from datamimic_ce.authoring.contracts import (
    PROJECT_ENTRY_PATH,
    AuthoringSchemaId,
    CandidateFileEdit,
    CandidateValidationResult,
    CapabilityDomain,
    CompileDocumentRequest,
    DecompileDocumentRequest,
    DescriptorEditRequest,
    DescriptorEditResult,
    DescriptorExcerpt,
    DmJsonDocumentV1,
    EditOutcome,
    ElementEditOutcome,
    ElementEditRequest,
    ElementEditResult,
    ExcerptOutcome,
    FieldImpactOutcome,
    FieldLineageOutcome,
    InspectionOutcome,
    LintRequest,
    LintResult,
    ProjectInitOutcome,
    ProjectOutputExcerpt,
    ProjectParam,
    ProjectPattern,
    ProjectRunOutcome,
    ProjectRunRequest,
    ProjectRunResult,
    ReadyCompileDocument,
    ReadyDecompileDocument,
    ReferenceRequest,
    ReferenceTopic,
    RejectedCompileDocument,
    RejectedDecompileDocument,
    RunPhase,
    RunRequest,
    RunResult,
)
from datamimic_ce.domains.api import get_datamimic_lib_version
from datamimic_ce.interfaces.cli.presenter import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    NEXT_STEP_HINT,
    CliOutputFormat,
    build_exit_code,
    emit_authoring,
)

app = typer.Typer(no_args_is_help=True, help="Compile, inspect and verify DATAMIMIC descriptors.")
OutputFormat = Annotated[CliOutputFormat, typer.Option("--format", "-f")]
STDIN_ARGUMENT = "-"
Input = Annotated[str, typer.Argument(help="UTF-8 input file; '-' reads stdin.")]
DescriptorPath = Annotated[
    str | None,
    typer.Option(
        "--descriptor-path",
        help="Workspace-relative path of the descriptor; default 'model.xml' for stdin, else the file's own path.",
    ),
]
WorkspaceRoot = Annotated[
    Path | None,
    typer.Option(
        "--workspace-root",
        exists=True,
        file_okay=False,
        readable=True,
        resolve_path=True,
        help="Host-owned project directory.",
    ),
]


class _UnreadableInput(ValueError):
    """The input channel itself failed, as opposed to its content."""


def _reads_stdin(source: str) -> bool:
    return source == STDIN_ARGUMENT


def _read(source: str) -> str:
    try:
        return sys.stdin.read() if _reads_stdin(source) else Path(source).read_text(encoding="utf-8")
    # Only the file name is echoed: the host directory must not leak into diagnostics.
    except FileNotFoundError as error:
        raise _UnreadableInput(f"Input file not found: {Path(source).name}") from error
    except (OSError, UnicodeError) as error:
        raise _UnreadableInput(f"Input must be a readable UTF-8 file or '-': {Path(source).name}") from error


def _input_message(error: ValueError, fallback: str) -> str:
    return str(error) if isinstance(error, _UnreadableInput) else fallback


def _workspace(source: str, workspace_root: Path | None = None) -> Path:
    return workspace_root or (Path.cwd() if _reads_stdin(source) else Path(source).resolve().parent)


def _descriptor_path(source: str, workspace_root: Path | None, override: str | None = None) -> PurePosixPath:
    if override is not None:
        return PurePosixPath(override)
    if _reads_stdin(source):
        return PurePosixPath("model.xml")
    return PurePosixPath(Path(source).resolve().relative_to(_workspace(source, workspace_root).resolve()).as_posix())


@app.command("read-descriptor")
def read_descriptor(
    project: Path,
    descriptor_path: str = "datamimic.xml",
    start_line: Annotated[int, typer.Option(min=1)] = 1,
    offset: Annotated[int | None, typer.Option(min=0)] = None,
    limit: Annotated[int, typer.Option(min=1, max=8000)] = 4000,
) -> None:
    """Read authored XML or the saved Build acceptance contract."""
    try:
        application = create_authoring_application(
            workspace_root=project, descriptor_path=PurePosixPath(descriptor_path)
        )
        result = application.descriptor_excerpt(start_line=start_line, offset=offset, limit=limit)
    except (OSError, ValueError):
        result = DescriptorExcerpt(outcome=ExcerptOutcome.REJECTED, message="Invalid project-relative descriptor path.")
    emit_authoring(
        result, CliOutputFormat.JSON, exit_code=EXIT_OK if result.outcome == ExcerptOutcome.READ else EXIT_FAILED
    )


@app.command("edit-descriptor")
def edit_descriptor(project: Path, descriptor_path: str, request: Input) -> None:
    """Replace one unique authored excerpt using revision, before and after from JSON."""
    try:
        application = create_authoring_application(
            workspace_root=project, descriptor_path=PurePosixPath(descriptor_path)
        )
        result = application.edit_descriptor(DescriptorEditRequest.model_validate_json(_read(request)))
    except (OSError, ValueError):
        result = DescriptorEditResult(outcome=EditOutcome.REJECTED, message="Invalid descriptor path or edit request.")
    emit_authoring(
        result, CliOutputFormat.JSON, exit_code=EXIT_OK if result.outcome == EditOutcome.UPDATED else EXIT_FAILED
    )


def _parse_attr_assignment(entry: str) -> tuple[str, str]:
    key, sep, value = entry.partition("=")
    if not sep or not key:
        raise ValueError("Use KEY=VALUE with a nonempty attribute name for --set.")
    return key, value


@app.command("edit-element")
def edit_element(
    project: Annotated[
        Path,
        typer.Argument(exists=True, file_okay=False, readable=True, help="Project directory holding datamimic.xml."),
    ],
    file: Annotated[str | None, typer.Option("--file", help="Project-relative XML path.")] = None,
    expected_revision: Annotated[
        str | None, typer.Option("--expected-revision", help="SHA-256 hex revision of the current file.")
    ] = None,
    line: Annotated[int | None, typer.Option("--line", min=1, help="1-based line number of the opening tag.")] = None,
    tag: Annotated[str | None, typer.Option("--tag", help="XML element tag name.")] = None,
    name: Annotated[str | None, typer.Option("--name", help="Optional name attribute disambiguator.")] = None,
    set_attrs: Annotated[
        list[str] | None, typer.Option("--set", help="Attribute assignment KEY=VALUE; repeatable.")
    ] = None,
    remove_attrs: Annotated[list[str] | None, typer.Option("--remove", help="Attribute name to remove.")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Preview diff and validation without writing.")] = False,
    request_json: Annotated[
        str | None, typer.Option("--request-json", help="JSON ElementEditRequest file, or '-' for stdin.")
    ] = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Surgically update attributes on one XML opening tag and validate before writing."""
    target_file = file or "project"
    try:
        if request_json is not None:
            parsed_request = ElementEditRequest.model_validate_json(_read(request_json))
        else:
            if file is None or expected_revision is None or line is None or tag is None:
                raise ValueError("--file, --expected-revision, --line and --tag are required without --request-json.")
            assignments: dict[str, str] = {}
            for entry in set_attrs or ():
                key, value = _parse_attr_assignment(entry)
                assignments[key] = value
            parsed_request = ElementEditRequest(
                file=file,
                expected_revision=expected_revision,
                line=line,
                tag=tag,
                name=name,
                set_attributes=assignments,
                remove_attributes=tuple(remove_attrs or ()),
                dry_run=dry_run,
            )
    except (OSError, ValueError, ValidationError) as error:
        message = (
            _input_message(error, "Invalid element edit request.")
            if isinstance(error, ValueError)
            else "Invalid element edit request."
        )
        result = ElementEditResult.from_input_error(message, target_file, dry_run=dry_run)
        emit_authoring(result, output_format, exit_code=EXIT_FAILED)

    try:
        application = create_authoring_application(
            workspace_root=project, descriptor_path=PurePosixPath(parsed_request.file)
        )
        result = application.edit_element(parsed_request)
    except (OSError, ValueError):
        result = ElementEditResult.from_input_error(
            "Invalid project-relative XML path.", parsed_request.file, dry_run=parsed_request.dry_run
        )
    ok = result.outcome in (ElementEditOutcome.DRY_RUN, ElementEditOutcome.APPLIED)
    emit_authoring(result, output_format, exit_code=EXIT_OK if ok else EXIT_FAILED)


@app.command("read-run-output")
def read_run_output(
    project: Path,
    record_path: str,
    artifact_path: str,
    offset: Annotated[int, typer.Option(min=0)] = 0,
    limit: Annotated[int, typer.Option(min=1, max=8000)] = 4000,
) -> None:
    """Read a bounded recorded CSV from a completed project run."""
    try:
        application = create_authoring_application(workspace_root=project)
        result = application.run_output_excerpt(record_path, artifact_path, offset=offset, limit=limit)
    except (OSError, ValueError):
        result = ProjectOutputExcerpt(outcome=ExcerptOutcome.REJECTED, message="The project cannot be read.")
    emit_authoring(
        result, CliOutputFormat.JSON, exit_code=EXIT_OK if result.outcome == ExcerptOutcome.READ else EXIT_FAILED
    )


@app.command("version", help="Show the CE version, Python version, git commit (git install only) and Build protocol.")
def version(output_format: OutputFormat = CliOutputFormat.JSON) -> None:
    emit_authoring(create_authoring_application().version(), output_format, exit_code=EXIT_OK)


@app.command("schema", help="Show an authoring schema; defaults to the DM JSON document schema.")
def schema(
    name: Annotated[AuthoringSchemaId, typer.Option("--name")] = AuthoringSchemaId.DM_JSON_DOCUMENT_V1,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    emit_authoring(create_authoring_application().schema(name), output_format, exit_code=EXIT_OK)


@app.command("capabilities", help="List DSL capabilities; use --full for their contracts.")
def capabilities(
    full: Annotated[bool, typer.Option("--full")] = False,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    snapshot = create_authoring_application().capabilities()
    emit_authoring(snapshot.to_dict() if full else snapshot.to_index_dict(), output_format, exit_code=EXIT_OK)


@app.command("capability", help="Inspect one DSL capability by domain and name.")
def capability(
    domain: Annotated[CapabilityDomain, typer.Option("--domain")],
    name: Annotated[str, typer.Option("--name")],
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    result = create_authoring_application().capability(domain, name)
    emit_authoring(result, output_format, exit_code=EXIT_OK if result.ok else EXIT_FAILED)


@app.command(
    "reference",
    help="Read guidance by topic, starting with overview. Data files: --topic learning --name data_files.",
)
def reference(
    topic: Annotated[ReferenceTopic, typer.Option("--topic")] = ReferenceTopic.OVERVIEW,
    name: Annotated[str | None, typer.Option("--name")] = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    try:
        request = ReferenceRequest(topic=topic, name=name)
    except ValidationError:
        emit_authoring({"ok": False, "error": "Invalid reference request."}, output_format, exit_code=EXIT_FAILED)
    result = create_authoring_application().reference(request)
    emit_authoring(result, output_format, exit_code=EXIT_OK if result.ok else EXIT_FAILED)


@app.command("compile", help="Compile a DM JSON document to XML; this does not prove the project.")
def compile_document(
    source: Input,
    descriptor_path: Annotated[str, typer.Option("--descriptor-path")] = "model.xml",
    workspace_root: WorkspaceRoot = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    try:
        document = DmJsonDocumentV1.model_validate_json(_read(source))
        request = CompileDocumentRequest(document=document, descriptor_path=PurePosixPath(descriptor_path))
    except ValidationError as error:
        emit_authoring(
            RejectedCompileDocument.from_model_validation(error),
            output_format,
            exit_code=EXIT_FAILED,
        )
    except ValueError as error:
        emit_authoring(
            RejectedCompileDocument.from_input_error(
                _input_message(error, "Invalid DM JSON input or descriptor path.")
            ),
            output_format,
            exit_code=EXIT_FAILED,
        )
    application = create_authoring_application(
        workspace_root=_workspace(source, workspace_root), descriptor_path=request.descriptor_path
    )
    result = application.compile_document(request)
    emit_authoring(
        result, output_format, exit_code=EXIT_OK if isinstance(result, ReadyCompileDocument) else EXIT_FAILED
    )


@app.command("decompile", help="Decompile XML to DM JSON; this does not prove the project.")
def decompile_document(
    source: Input,
    descriptor_path: DescriptorPath = None,
    workspace_root: WorkspaceRoot = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    try:
        logical_path = _descriptor_path(source, workspace_root, descriptor_path)
        request = DecompileDocumentRequest(xml=_read(source), descriptor_path=logical_path)
    except ValidationError as error:
        emit_authoring(
            RejectedDecompileDocument.from_model_validation(error),
            output_format,
            exit_code=EXIT_FAILED,
        )
    except ValueError as error:
        emit_authoring(
            RejectedDecompileDocument.from_input_error(_input_message(error, "Invalid XML input or descriptor path.")),
            output_format,
            exit_code=EXIT_FAILED,
        )
    application = create_authoring_application(
        workspace_root=_workspace(source, workspace_root), descriptor_path=request.descriptor_path
    )
    result = application.decompile_document(request)
    emit_authoring(
        result, output_format, exit_code=EXIT_OK if isinstance(result, ReadyDecompileDocument) else EXIT_FAILED
    )


@app.command("build")
def build(
    project: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Project directory holding datamimic.xml and acceptance/build.json.",
        ),
    ] = Path("."),
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Prove a project: its datamimic.xml entry and steps against its acceptance/build.json.

    Only outcome ready is a clean proof. Outcome ready_with_gaps passed the run but has open coverage
    gaps: see action_required and the coverage_gap warnings, and fix every one before you report success.

    \b
    Exit code 0: ready. Exit code 3: ready_with_gaps.
    Exit code 1: rejected, or input that Build cannot read.
    JSON evidence can include sample row values; do not share transcripts of real data.
    """
    application = create_authoring_application(workspace_root=project, descriptor_path=PROJECT_ENTRY_PATH)
    result = application.build()
    emit_authoring(result, output_format, exit_code=build_exit_code(result))


@app.command("model-overview")
def model_overview(
    project: Annotated[
        Path,
        typer.Argument(exists=True, file_okay=False, readable=True, help="Project directory holding datamimic.xml."),
    ],
    product: Annotated[str | None, typer.Option("--product", help="Focus on one product by name.")] = None,
    limit: Annotated[int | None, typer.Option("--limit", min=1, max=100, help="Maximum products per page.")] = None,
    offset: Annotated[int, typer.Option("--offset", min=0, help="Product page starting offset.")] = 0,
    topology: Annotated[bool, typer.Option("--topology", help="Show bounded aggregate declaration topology.")] = False,
    topology_product: Annotated[
        str | None, typer.Option("--topology-product", help="Show incident topology for this product name.")
    ] = None,
    identify: Annotated[
        bool, typer.Option("--identify", help="Show revision-bound declaration and field IDs for a product.")
    ] = False,
    declaration_id: Annotated[str | None, typer.Option("--declaration-id")] = None,
    client: Annotated[
        str | None, typer.Option("--client", help="Find authored product reads or writes for a client ID.")
    ] = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Inspect a project's declared model without running it or proving Build readiness."""
    inspection = open_model_inspection(project)
    result = inspection.model_overview(
        product,
        limit=limit,
        offset=offset,
        topology=topology,
        topology_product=topology_product,
        identify=identify,
        declaration_id=declaration_id,
        client=client,
    )
    emit_authoring(
        result, output_format, exit_code=EXIT_FAILED if result.outcome == InspectionOutcome.REJECTED else EXIT_OK
    )


@app.command("field-references")
def field_references(
    project: Annotated[
        Path,
        typer.Argument(exists=True, file_okay=False, readable=True, help="Project directory holding datamimic.xml."),
    ],
    product: Annotated[str, typer.Option("--product", help="Product name.")],
    field_path: Annotated[
        list[str], typer.Option("--field-path", help="Field path segment; repeat for nested fields.")
    ],
    declaration_id: Annotated[str | None, typer.Option("--declaration-id")] = None,
    field_id: Annotated[str | None, typer.Option("--field-id")] = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Find statically identifiable references to one declared field without running the project."""
    if not product or not field_path or any(not segment for segment in field_path):
        emit_authoring(
            {"ok": False, "error": "Product and field path segments must be nonempty."},
            output_format,
            exit_code=EXIT_USAGE,
        )
    inspection = open_model_inspection(project)
    result = inspection.field_references(product, tuple(field_path), declaration_id=declaration_id, field_id=field_id)
    emit_authoring(
        result, output_format, exit_code=EXIT_FAILED if result.outcome == InspectionOutcome.REJECTED else EXIT_OK
    )


@app.command("field-impact")
def field_impact(
    project: Annotated[
        Path,
        typer.Argument(exists=True, file_okay=False, readable=True, help="Project directory holding datamimic.xml."),
    ],
    product: Annotated[str, typer.Option("--product", help="Product name.")],
    field_path: Annotated[str | None, typer.Option("--field-path", help="Field name or dotted path.")] = None,
    declaration_id: Annotated[str | None, typer.Option("--declaration-id")] = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Analyze downstream impact of a declared field across XML, memstore, Acceptance and Python helpers."""
    if not product:
        emit_authoring({"ok": False, "error": "Product must be nonempty."}, output_format, exit_code=EXIT_USAGE)
    inspection = open_model_inspection(project)
    result = inspection.field_impact(product, field_path, declaration_id=declaration_id)
    emit_authoring(
        result, output_format, exit_code=EXIT_FAILED if result.outcome == FieldImpactOutcome.NOT_FOUND else EXIT_OK
    )


@app.command("field-lineage")
def field_lineage(
    project: Annotated[
        Path,
        typer.Argument(exists=True, file_okay=False, readable=True, help="Project directory holding datamimic.xml."),
    ],
    product: Annotated[str, typer.Option("--product", help="Product name.")],
    field_path: Annotated[str, typer.Option("--field-path", help="Field name or dotted path.")],
    declaration_id: Annotated[str | None, typer.Option("--declaration-id")] = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Trace static value origins without running the project."""
    if not product:
        emit_authoring({"ok": False, "error": "Product must be nonempty."}, output_format, exit_code=EXIT_USAGE)
    inspection = open_model_inspection(project)
    result = inspection.field_lineage(product, field_path, declaration_id=declaration_id)
    emit_authoring(
        result, output_format, exit_code=EXIT_FAILED if result.outcome == FieldLineageOutcome.NOT_FOUND else EXIT_OK
    )


@app.command("model-relationships")
def model_relationships(
    project: Annotated[
        Path,
        typer.Argument(exists=True, file_okay=False, readable=True, help="Project directory holding datamimic.xml."),
    ],
    product: Annotated[str | None, typer.Option("--product", help="Focus on one product by name.")] = None,
    identify: Annotated[
        bool, typer.Option("--identify", help="Show revision-bound declaration and field IDs for a product.")
    ] = False,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Inspect how a project's products relate without running it or proving Build readiness."""
    inspection = open_model_inspection(project)
    result = inspection.inspect_relationships(product=product, identify=identify)
    emit_authoring(
        result, output_format, exit_code=EXIT_FAILED if result.outcome == InspectionOutcome.REJECTED else EXIT_OK
    )


@app.command("validate-candidate")
def validate_candidate(
    project: Annotated[
        Path,
        typer.Argument(exists=True, file_okay=False, readable=True, help="Project directory holding datamimic.xml."),
    ],
    edits: Annotated[
        str, typer.Argument(help="UTF-8 JSON file of path/content/expected_revision edits; '-' reads stdin.")
    ] = STDIN_ARGUMENT,
    product: Annotated[str | None, typer.Option("--product", help="Focus on one product by name.")] = None,
    identify: Annotated[
        bool, typer.Option("--identify", help="Show revision-bound declaration and field IDs for a product.")
    ] = False,
) -> None:
    """Check proposed multi-file edits and relationships without writing files or running the model."""
    try:
        parsed = TypeAdapter(list[CandidateFileEdit]).validate_json(_read(edits))
    except ValidationError:
        result = CandidateValidationResult.from_input_error(
            "Edits must be a JSON list of path/content objects.", "edits"
        )
    except ValueError as error:
        result = CandidateValidationResult.from_input_error(_input_message(error, "Invalid edits input."), "edits")
    else:
        inspection = open_model_inspection(project)
        result = inspection.validate_candidate(parsed, product=product, identify=identify)
    emit_authoring(
        result, CliOutputFormat.JSON, exit_code=EXIT_FAILED if result.outcome == InspectionOutcome.REJECTED else EXIT_OK
    )


@app.command("run-project")
def run_project(
    project: Annotated[
        Path,
        typer.Argument(exists=True, file_okay=False, readable=True, help="Project directory holding datamimic.xml."),
    ] = Path("."),
    allow_side_effects: Annotated[
        bool,
        typer.Option(
            "--allow-side-effects",
            help="Allow effects outside the project; local output/ files are written without this option.",
        ),
    ] = False,
    params: Annotated[
        list[str] | None, typer.Option("--param", help="Runtime property NAME=VALUE; repeatable.")
    ] = None,
    timeout: Annotated[int, typer.Option("--timeout")] = 600,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Build the project, then run it for its real data.

    A completed run can exit code 0 even when build_outcome is ready_with_gaps.
    Inspect action_required and fix the gaps before reporting a clean proof.
    """
    try:
        request = ProjectRunRequest(
            allow_side_effects=allow_side_effects,
            params=tuple(ProjectParam.parse(item) for item in params or []),
            timeout_seconds=timeout,
        )
    except (ValueError, ValidationError):
        # An invalid option value found before any work is a usage error: exit 2, as for `run` and `init`.
        emit_authoring(
            ProjectRunResult.from_input_error("Run options are invalid: check --param NAME=VALUE and --timeout."),
            output_format,
            exit_code=EXIT_USAGE,
        )
    application = create_authoring_application(workspace_root=project, descriptor_path=PROJECT_ENTRY_PATH)
    result = application.run_project(request)
    emit_authoring(
        result, output_format, exit_code=EXIT_OK if result.outcome == ProjectRunOutcome.COMPLETED else EXIT_FAILED
    )


@app.command("init")
def init(
    project: Annotated[
        Path,
        typer.Argument(metavar="PROJECT", help="Directory for the new project; it is created when it is missing."),
    ] = Path("."),
    pattern: Annotated[
        ProjectPattern,
        typer.Option("--pattern", help="Starter project; each one is ready as written."),
    ] = ProjectPattern.FLAT,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Write a starter project (datamimic.xml and acceptance/build.json) that Build accepts. Never overwrites."""
    result = init_project(project, pattern)
    exit_code = EXIT_FAILED if result.outcome == ProjectInitOutcome.NOT_WRITTEN else EXIT_OK
    if output_format is CliOutputFormat.JSON:
        emit_authoring(result, output_format, exit_code=exit_code)
    if exit_code:
        typer.echo(f"Init failed: {result.diagnostics[0].message}", err=True)
        raise typer.Exit(code=exit_code)
    typer.echo(f"Wrote the {pattern.value} project to {project}: {', '.join(result.files)}")
    typer.echo(NEXT_STEP_HINT)


@app.command("lint", help="Validate an XML descriptor without executing it.")
def lint(
    source: Input,
    descriptor_path: DescriptorPath = None,
    workspace_root: WorkspaceRoot = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    try:
        logical_path = _descriptor_path(source, workspace_root, descriptor_path)
        request = LintRequest(xml=_read(source))
        # Builds the application inside the handler: it rejects an invalid descriptor path.
        application = create_authoring_application(
            workspace_root=_workspace(source, workspace_root), descriptor_path=logical_path
        )
    except ValidationError as error:
        emit_authoring(
            LintResult.from_model_validation(error),
            output_format,
            exit_code=EXIT_FAILED,
        )
    except ValueError as error:
        emit_authoring(
            LintResult.from_input_error(_input_message(error, "Invalid or unreadable XML input or descriptor path.")),
            output_format,
            exit_code=EXIT_FAILED,
        )
    result = application.lint(request)
    emit_authoring(result, output_format, exit_code=EXIT_OK if result.ok else EXIT_FAILED)


def _run(
    source: str,
    workspace_root: Path | None,
    output_format: CliOutputFormat,
    max_count: int,
    sample_rows: int,
    timeout: int,
    allow_side_effects: bool,
    descriptor_path: str | None,
    *,
    dry: bool,
) -> None:
    phase = RunPhase.DRY_RUN if dry else RunPhase.RUN
    try:
        logical_path = _descriptor_path(source, workspace_root, descriptor_path)
        request = RunRequest(
            xml=_read(source),
            descriptor_path=logical_path,
            max_count=max_count,
            sample_rows=sample_rows,
            timeout_seconds=timeout,
            allow_side_effects=allow_side_effects,
        )
    except ValidationError as error:
        emit_authoring(
            RunResult.from_model_validation(error, phase),
            output_format,
            exit_code=EXIT_FAILED,
        )
    except ValueError as error:
        emit_authoring(
            RunResult.from_input_error(
                _input_message(error, "Invalid XML input or bounded-run options."),
                phase,
            ),
            output_format,
            exit_code=EXIT_FAILED,
        )
    application = create_authoring_application(
        workspace_root=_workspace(source, workspace_root), descriptor_path=logical_path
    )
    result = application.dry_run(request) if dry else application.run(request)
    emit_authoring(result, output_format, exit_code=EXIT_OK if result.ok else EXIT_FAILED)


@app.command("dry-run")
def dry_run(
    source: Input,
    max_count: Annotated[int, typer.Option("--max-count")] = 10,
    sample_rows: Annotated[int, typer.Option("--sample-rows")] = 5,
    timeout: Annotated[int, typer.Option("--timeout")] = 30,
    descriptor_path: DescriptorPath = None,
    workspace_root: WorkspaceRoot = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Dry-run bounded XML with side effects disabled, without reading acceptance/build.json.

    The default --max-count is 10, independent of the project's Build limit.
    JSON output can include sample row values; do not share transcripts of real data.
    """
    _run(source, workspace_root, output_format, max_count, sample_rows, timeout, False, descriptor_path, dry=True)


@app.command("run")
def bounded_run(
    source: Input,
    max_count: Annotated[int, typer.Option("--max-count")] = 10,
    sample_rows: Annotated[int, typer.Option("--sample-rows")] = 5,
    timeout: Annotated[int, typer.Option("--timeout")] = 30,
    allow_side_effects: Annotated[bool, typer.Option("--allow-side-effects")] = False,
    descriptor_path: DescriptorPath = None,
    workspace_root: WorkspaceRoot = None,
    output_format: OutputFormat = CliOutputFormat.JSON,
) -> None:
    """Run bounded XML with optional side effects, without reading acceptance/build.json.

    The default --max-count is 10, independent of the project's Build limit.
    JSON output can include sample row values; do not share transcripts of real data.
    """
    _run(
        source,
        workspace_root,
        output_format,
        max_count,
        sample_rows,
        timeout,
        allow_side_effects,
        descriptor_path,
        dry=False,
    )


@app.command("export-contract", help="Write the authoring contract bundle to the specified path.")
def export_contract(
    output: Annotated[Path, typer.Argument()],
    package_version: Annotated[str | None, typer.Option("--package-version")] = None,
    commit_sha: Annotated[str, typer.Option("--commit-sha")] = "local",
) -> None:
    from datamimic_ce.interfaces.bundle import write_contract_bundle

    path = write_contract_bundle(
        output, package_version=package_version or get_datamimic_lib_version() or "unknown", commit_sha=commit_sha
    )
    typer.echo(path)
