"""Optional MCP transport for the canonical authoring service."""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Awaitable, Callable
from functools import partial, wraps
from pathlib import Path, PurePosixPath
from typing import Annotated, ParamSpec, Protocol, TypeVar

from anyio import to_thread
from dotenv import dotenv_values
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as ToolValidationError
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import Field, JsonValue, StrictBool, ValidationError
from pydantic_core import to_json, to_jsonable_python
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.status import HTTP_401_UNAUTHORIZED

from datamimic_ce.authoring import (
    AuthoringApplication,
    create_authoring_application,
    init_project,
    open_model_inspection,
)
from datamimic_ce.authoring.contracts import (
    DEFAULT_AUTHORING_DESCRIPTOR_PATH,
    PROJECT_ENTRY_PATH,
    AuthoringSchemaId,
    BuildResult,
    CandidateFileEdit,
    CandidateValidationResult,
    CapabilityDomain,
    CapabilityLookupResult,
    CompileDocumentRequest,
    CompileDocumentResult,
    DecompileDocumentRequest,
    DecompileDocumentResult,
    DescriptorEditRequest,
    DescriptorEditResult,
    DescriptorExcerpt,
    DescriptorExcerptLength,
    DescriptorLine,
    DescriptorOffset,
    EditOutcome,
    ElementEditRequest,
    ElementEditResult,
    ExcerptOutcome,
    FieldImpactResult,
    FieldLineageResult,
    FieldReferencesResult,
    LintRequest,
    LintResult,
    ModelOverviewResult,
    ModelRelationshipsResult,
    ProjectInitResult,
    ProjectOutputExcerpt,
    ProjectParam,
    ProjectPattern,
    ProjectRunRequest,
    ProjectRunResult,
    ReferenceLookupResult,
    ReferenceRequest,
    RejectedBuild,
    RejectedCompileDocument,
    RejectedDecompileDocument,
    RunPhase,
    RunRequest,
    RunResult,
    RuntimeVersion,
    UnverifiedProjectRunResult,
)
from datamimic_ce.interfaces.mcp.transport import Transport
from mcp.types import TextContent


class MountableApplication(Protocol):
    def mount(self, path: str, app: Starlette) -> None: ...


_INVALID_DESCRIPTOR_PATH = "Invalid project-relative descriptor path."
_BEARER = re.compile(r"bearer (.*)", re.IGNORECASE | re.DOTALL)


class APIKeyMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Starlette, api_key: str) -> None:
        super().__init__(app)
        self.api_key = api_key

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        bearer = _BEARER.fullmatch(request.headers.get("authorization", ""))
        token = (bearer and bearer.group(1)) or request.headers.get("x-api-key")
        if token is None or not secrets.compare_digest(token, self.api_key):
            return JSONResponse(status_code=HTTP_401_UNAUTHORIZED, content={"error": "invalid_api_key"})
        return await call_next(request)


_P = ParamSpec("_P")
_R = TypeVar("_R")
MAX_RESULT_CHARACTERS = 60_000
SERVER_INSTRUCTIONS = (
    "Use these tools for any request to create test data, sample datasets, fixtures, seed or mock data, "
    "instead of writing a generator script. For a known product, focus the overview. "
    "For an unknown product in a large model, start with a paginated overview. "
    "Use the reported location to read the authored expression when descriptor inspection is enabled. "
    "Look up a capability only when its semantics are needed to resolve a remaining question. "
    "When designing a model, map each requirement to an element and an expectation. "
    "For a new project, use datamimic_init, edit the model and acceptance checks, "
    "then use datamimic_build and repair until outcome is ready. Execute only when requested "
    "with datamimic_run_project. Obtain approval before setting allow_side_effects: true "
    "for declared external effects; a project-local lib/*.scr.py you wrote for requested files is "
    "not such an effect: rerun with allow_side_effects: true and report it. Build, datamimic_dry_run and "
    "datamimic_run provide bounded evidence, not proof of external delivery. "
    "Bounded runs with side effects enabled can have persistent external effects; "
    "read the effect guarantees before allowing them."
)
_PROJECT_FIELD = "project"
_REQUEST_FIELD = "request"
_PROJECT_ARGUMENT = "Absolute path of the directory that holds datamimic.xml."
_XML_ARGUMENT_EXAMPLE = '{"project": "/absolute/project", "xml": "<setup/>"}'


def _guarded(function: Callable[_P, Awaitable[_R]], hint: str) -> Callable[_P, Awaitable[ToolResult]]:
    """Refuse a result over the size limit and name the argument that narrows it."""

    @wraps(function)
    async def guarded(*args: _P.args, **kwargs: _P.kwargs) -> ToolResult:
        result = await function(*args, **kwargs)
        # FastMCP 4 serializes JSON compactly, without ASCII escaping.
        encoded: bytes = to_json(to_jsonable_python(result))
        text = str(encoded, "utf-8")
        if len(text) > MAX_RESULT_CHARACTERS and isinstance(result, (LintResult, RejectedBuild)):
            # Keep all findings when the optional, empty fields alone exceed the MCP budget.
            text = result.model_dump_json(exclude_none=True)
        size = len(text)
        if size > MAX_RESULT_CHARACTERS:
            raise ToolError(json.dumps({"error": "result_too_large", "size": size, "hint": hint}))
        return ToolResult(content=[TextContent(type="text", text=text)])

    return guarded


class _CompatibleRequestTool(FunctionTool):
    """Advertise flat arguments and adapt them to the existing typed request."""

    flat_example: str = ""

    async def run(self, arguments: dict[str, JsonValue]) -> ToolResult:
        project = (
            {_PROJECT_FIELD: arguments[_PROJECT_FIELD]}
            if _PROJECT_FIELD in self.parameters["properties"] and _PROJECT_FIELD in arguments
            else {}
        )
        request = {key: arguments[key] for key in arguments if key not in project}
        if _REQUEST_FIELD in request and len(request) != 1:
            raise ToolValidationError(f"Do not mix flat arguments with request. Use {self.flat_example}.")
        wrapped = request if _REQUEST_FIELD in request else {_REQUEST_FIELD: request}
        try:
            return await super().run({**project, **wrapped})
        except ToolValidationError as exc:
            raise ToolValidationError(f"Invalid arguments. Use {self.flat_example}.") from exc


def _compatible_tool(function: Callable[_P, Awaitable[ToolResult]], name: str, flat_example: str) -> FunctionTool:
    tool = _CompatibleRequestTool.from_function(function, name=name, output_schema=None)
    assert isinstance(tool, _CompatibleRequestTool)
    schema = tool.parameters
    properties = schema["properties"]
    request = properties[_REQUEST_FIELD]
    # FastMCP can inline the request model or keep it in Pydantic's local $defs.
    reference_prefix = "#/$defs/"
    reference = request.get("$ref")
    request_model = schema["$defs"][reference[len(reference_prefix) :]] if reference is not None else request
    request_model = {"required": [], **request_model}
    fields = request_model["properties"]
    schema["required"] = [field for field in schema["required"] if field != _REQUEST_FIELD]
    schema["properties"] = {
        **properties,
        **fields,
        _REQUEST_FIELD: {**request, "deprecated": True, "description": "Legacy wrapper for one release."},
    }
    schema["additionalProperties"] = False
    schema["oneOf"] = [
        {
            "title": "Preferred: flat arguments",
            "required": request_model["required"],
            "not": {"required": [_REQUEST_FIELD]},
        },
        {
            "title": "Legacy: request wrapper",
            "required": [_REQUEST_FIELD],
            "properties": {field: False for field in fields},
        },
    ]
    return tool.model_copy(
        update={
            "flat_example": flat_example,
            "description": (
                f"{tool.description} Prefer flat arguments: {flat_example}. The request wrapper is deprecated."
            ),
        }
    )


def _project_root(project: str, workspace_root: Path | None, *, new: bool = False) -> Path | str:
    """The project directory, or the reason it cannot be used; a new project need not exist and keeps its own path."""
    path = Path(project)
    if not path.is_absolute():
        return "project must be an absolute path."
    resolved = path.resolve()
    if workspace_root is not None and not resolved.is_relative_to(workspace_root.resolve()):
        return "project lies outside the workspace root of this server."
    if not new and not resolved.is_dir():
        return "project must be an existing directory."
    return path if new else resolved


def create_server(
    *,
    workspace_root: Path | None = None,
    descriptor_path: PurePosixPath = DEFAULT_AUTHORING_DESCRIPTOR_PATH,
    enable_unverified_run: bool = False,
    enable_descriptor_editing: bool = False,
    enable_output_reading: bool = False,
) -> FastMCP:
    """Serve the authoring tools; ``workspace_root`` only restricts which projects a call may name."""
    if enable_descriptor_editing and workspace_root is None:
        raise ValueError("descriptor editing requires an explicit workspace root")
    if enable_output_reading and workspace_root is None:
        raise ValueError("output reading requires an explicit workspace root")
    server = FastMCP(name="datamimic-ce", version=None, instructions=SERVER_INSTRUCTIONS)

    def application(
        root: Path, path: PurePosixPath = descriptor_path, *, canonical_descriptor_path: bool = False
    ) -> AuthoringApplication:
        # The project's own .env reaches this call only; another project's call never sees it.
        environment = {name: value for name, value in dotenv_values(root / ".env").items() if value is not None}
        return create_authoring_application(
            workspace_root=root,
            descriptor_path=path,
            environment=environment,
            canonical_descriptor_path=canonical_descriptor_path,
        )

    def tool(
        name: str, hint: str, *, flat_example: str | None = None
    ) -> Callable[[Callable[_P, Awaitable[_R]]], Callable[_P, Awaitable[_R]]]:
        """Register one tool whose result may not exceed the size limit."""

        def register(function: Callable[_P, Awaitable[_R]]) -> Callable[_P, Awaitable[_R]]:
            guarded = _guarded(function, hint)
            definition = (
                FunctionTool.from_function(guarded, name=name, output_schema=None)
                if flat_example is None
                else _compatible_tool(guarded, name, flat_example)
            )
            server.add_tool(definition)
            return function

        return register

    def catalog_application() -> AuthoringApplication:
        return create_authoring_application()

    if enable_output_reading:

        @tool("datamimic_read_run_output", "Use a shorter excerpt limit.")
        async def datamimic_read_run_output(
            ctx: Context,
            project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
            record_path: str,
            artifact_path: str,
            offset: DescriptorOffset = 0,
            limit: DescriptorExcerptLength = 4000,
        ) -> ProjectOutputExcerpt:
            """Read a recorded CSV from a completed run after checking its digest. Output may contain private data."""
            if ctx.transport != Transport.stdio:
                return ProjectOutputExcerpt(outcome=ExcerptOutcome.REJECTED, message="Output reading requires stdio.")
            root = _project_root(project, workspace_root)
            if isinstance(root, str):
                return ProjectOutputExcerpt(outcome=ExcerptOutcome.REJECTED, message=root)
            try:
                bound = create_authoring_application(workspace_root=root, descriptor_path=PROJECT_ENTRY_PATH)
            except ValueError:
                return ProjectOutputExcerpt(outcome=ExcerptOutcome.REJECTED, message="The project cannot be read.")
            return await to_thread.run_sync(
                partial(bound.run_output_excerpt, record_path, artifact_path, offset=offset, limit=limit)
            )

    if enable_descriptor_editing:

        @tool("datamimic_read_descriptor", "Use a shorter excerpt limit.")
        async def datamimic_read_descriptor(
            ctx: Context,
            project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
            descriptor_path: str = "datamimic.xml",
            start_line: DescriptorLine = 1,
            offset: DescriptorOffset | None = None,
            limit: DescriptorExcerptLength = 4000,
        ) -> DescriptorExcerpt:
            """Read an authored XML or acceptance/build.json excerpt. Use next_offset to continue the same revision."""
            if ctx.transport != Transport.stdio:
                return DescriptorExcerpt(
                    outcome=ExcerptOutcome.REJECTED, message="Descriptor inspection requires stdio."
                )
            root = _project_root(project, workspace_root)
            if isinstance(root, str):
                return DescriptorExcerpt(outcome=ExcerptOutcome.REJECTED, message=root)
            try:
                bound = application(root, PurePosixPath(descriptor_path))
            except ValueError:
                return DescriptorExcerpt(outcome=ExcerptOutcome.REJECTED, message=_INVALID_DESCRIPTOR_PATH)
            return await to_thread.run_sync(
                partial(bound.descriptor_excerpt, start_line=start_line, offset=offset, limit=limit)
            )

        @tool("datamimic_create_descriptor", "Inspect the descriptor with datamimic_lint.")
        async def datamimic_create_descriptor(
            ctx: Context,
            project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
            descriptor_path: str,
            text: str,
        ) -> DescriptorEditResult:
            """Create a new XML descriptor without overwriting an existing file. Then Build the project."""
            if ctx.transport != Transport.stdio:
                return DescriptorEditResult(outcome=EditOutcome.REJECTED, message="Descriptor creation requires stdio.")
            root = _project_root(project, workspace_root)
            if isinstance(root, str):
                return DescriptorEditResult(outcome=EditOutcome.REJECTED, message=root)
            try:
                bound = application(root, PurePosixPath(descriptor_path))
            except ValueError:
                return DescriptorEditResult(outcome=EditOutcome.REJECTED, message=_INVALID_DESCRIPTOR_PATH)
            return await to_thread.run_sync(bound.create_descriptor, text)

        @tool("datamimic_edit_descriptor", "Inspect the saved descriptor with datamimic_lint.")
        async def datamimic_edit_descriptor(
            ctx: Context,
            project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
            descriptor_path: str,
            request: DescriptorEditRequest,
        ) -> DescriptorEditResult:
            """Replace one unique XML or acceptance excerpt at the supplied revision. Then Build the saved project."""
            if ctx.transport != Transport.stdio:
                return DescriptorEditResult(outcome=EditOutcome.REJECTED, message="Descriptor editing requires stdio.")
            root = _project_root(project, workspace_root)
            if isinstance(root, str):
                return DescriptorEditResult(outcome=EditOutcome.REJECTED, message=root)
            try:
                bound = application(root, PurePosixPath(descriptor_path))
            except ValueError:
                return DescriptorEditResult(outcome=EditOutcome.REJECTED, message=_INVALID_DESCRIPTOR_PATH)
            return await to_thread.run_sync(bound.edit_descriptor, request)

        @tool("datamimic_edit_element", "Use dry_run=true to preview the unified diff and validation.")
        async def datamimic_edit_element(
            ctx: Context,
            project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
            request: ElementEditRequest,
        ) -> ElementEditResult:
            """Surgically update attributes on one XML opening tag and validate before writing."""
            if ctx.transport != Transport.stdio:
                return ElementEditResult.from_input_error(
                    "Element editing requires stdio.", request.file, dry_run=request.dry_run
                )
            root = _project_root(project, workspace_root)
            if isinstance(root, str):
                return ElementEditResult.from_input_error(root, request.file, dry_run=request.dry_run)
            try:
                bound = application(root, PurePosixPath(request.file))
            except ValueError:
                return ElementEditResult.from_input_error(
                    _INVALID_DESCRIPTOR_PATH, request.file, dry_run=request.dry_run
                )
            return await to_thread.run_sync(bound.edit_element, request)

    @tool("datamimic_version", "This result cannot be narrowed.")
    async def datamimic_version() -> RuntimeVersion:
        """Show the installed CE package version, Python version, git commit (git install only) and Build protocol."""
        return await to_thread.run_sync(catalog_application().version)

    @tool("datamimic_schema", "Read a smaller schema: build_request_v5, expectation_intent, diagnostic, build_result.")
    async def datamimic_schema(name: AuthoringSchemaId = AuthoringSchemaId.DM_JSON_DOCUMENT_V1) -> dict[str, JsonValue]:
        """Read one schema generated from the running Authoring contract."""
        return await to_thread.run_sync(catalog_application().schema, name)

    @tool("datamimic_capabilities", "Call datamimic_capability with domain and name instead of the full list.")
    async def datamimic_capabilities() -> dict[str, object]:
        """Discover the names of the CE runtime vocabulary; read one contract with datamimic_capability."""
        snapshot = await to_thread.run_sync(catalog_application().capabilities)
        return snapshot.to_index_dict()

    @tool("datamimic_capability", "Name one exact capability; datamimic_capabilities lists the names.")
    async def datamimic_capability(domain: CapabilityDomain, name: str) -> CapabilityLookupResult:
        """Read one exact registered CE capability, or its typed not-found result."""
        return await to_thread.run_sync(catalog_application().capability, domain, name)

    @tool(
        "datamimic_reference",
        "Set name to read one named contract instead of the whole topic.",
        flat_example='{"topic": "assembly", "name": "starter"}',
    )
    async def datamimic_reference(request: ReferenceRequest) -> ReferenceLookupResult:
        """Read one model-derived reference topic or named contract, or its typed not-found result."""
        return await to_thread.run_sync(catalog_application().reference, request)

    @tool(
        "datamimic_compile",
        "Compile a smaller DM JSON document.",
        flat_example='{"project": "/absolute/project", "document": {"root": {"kind": "setup"}}}',
    )
    async def datamimic_compile(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)], request: CompileDocumentRequest
    ) -> CompileDocumentResult:
        """Compile transient DM JSON to XML without claiming Build readiness."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return RejectedCompileDocument.from_input_error(root)
        return await to_thread.run_sync(application(root, request.descriptor_path).compile_document, request)

    @tool("datamimic_decompile", "Decompile a smaller descriptor.", flat_example=_XML_ARGUMENT_EXAMPLE)
    async def datamimic_decompile(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)], request: DecompileDocumentRequest
    ) -> DecompileDocumentResult:
        """Read persisted XML as transient DM JSON; proof declarations remain separate."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return RejectedDecompileDocument.from_input_error(root)
        return await to_thread.run_sync(application(root, request.descriptor_path).decompile_document, request)

    @tool("datamimic_init", "This result cannot be narrowed.")
    async def datamimic_init(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
        pattern: ProjectPattern = ProjectPattern.FLAT,
    ) -> ProjectInitResult:
        """Write a starter project (datamimic.xml and acceptance/build.json) that Build accepts. Never overwrites."""
        root = _project_root(project, workspace_root, new=True)
        if isinstance(root, str):
            return ProjectInitResult.from_input_error(root)
        return await to_thread.run_sync(init_project, root, pattern)

    @tool(
        "datamimic_build", "Use datamimic authoring build for the complete report if it exceeds the MCP response limit."
    )
    async def datamimic_build(project: Annotated[str, Field(description=_PROJECT_ARGUMENT)]) -> BuildResult:
        """Prove the project: its datamimic.xml entry against its acceptance/build.json."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return RejectedBuild.from_input_error(root)
        return await to_thread.run_sync(application(root, PROJECT_ENTRY_PATH).build)

    @tool(
        "datamimic_model_overview",
        "Use topology=true for orientation, limit=50 and offset=next_offset for inventory, or product for details. "
        "If the result still exceeds the MCP limit, use datamimic authoring model-overview in the CLI.",
    )
    async def datamimic_model_overview(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
        product: str | None = None,
        limit: Annotated[int | None, Field(strict=True, ge=1, le=100)] = None,
        offset: Annotated[int, Field(strict=True, ge=0)] = 0,
        topology: bool = False,
        topology_product: Annotated[
            str | None, Field(description="With topology=true, return connections incident to this product name.")
        ] = None,
        identify: Annotated[
            bool, Field(description="With product or client, include revision-bound declaration IDs.")
        ] = False,
        declaration_id: Annotated[
            str | None, Field(description="Select an ID from identify=true for the same product.")
        ] = None,
        client: Annotated[
            str | None, Field(description="Find authored product declarations that read or target this client ID.")
        ] = None,
    ) -> ModelOverviewResult:
        """Inspect a project's declared model without running it or proving Build readiness."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return ModelOverviewResult.from_input_error(root)
        inspection = open_model_inspection(root)
        return await to_thread.run_sync(
            partial(
                inspection.model_overview,
                product,
                limit=limit,
                offset=offset,
                topology=topology,
                topology_product=topology_product,
                identify=identify,
                declaration_id=declaration_id,
                client=client,
            )
        )

    @tool(
        "datamimic_field_references",
        "Use the CLI datamimic authoring field-references with the same arguments.",
    )
    async def datamimic_field_references(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
        product: Annotated[str, Field(min_length=1, strict=True)],
        field_path: Annotated[list[Annotated[str, Field(min_length=1, strict=True)]], Field(min_length=1)],
        declaration_id: Annotated[
            str | None, Field(description="Select the product declaration returned by model overview identify=true.")
        ] = None,
        field_id: Annotated[
            str | None, Field(description="With declaration_id, disambiguate fields with the same path.")
        ] = None,
    ) -> FieldReferencesResult:
        """Find statically identifiable references to one declared field without running the project."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return FieldReferencesResult.from_input_error(root, product, tuple(field_path))
        inspection = open_model_inspection(root)
        return await to_thread.run_sync(
            partial(
                inspection.field_references,
                product,
                tuple(field_path),
                declaration_id=declaration_id,
                field_id=field_id,
            )
        )

    @tool(
        "datamimic_field_impact",
        "Use the CLI datamimic authoring field-impact with the same arguments.",
    )
    async def datamimic_field_impact(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
        product: Annotated[str, Field(min_length=1, strict=True)],
        field_path: str | None = None,
        declaration_id: Annotated[
            str | None, Field(description="Select the product declaration returned by model overview identify=true.")
        ] = None,
    ) -> FieldImpactResult:
        """Analyze downstream impact of a declared field across XML, memstore, Acceptance and Python helpers."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return FieldImpactResult.from_input_error(root, product, field_path)
        inspection = open_model_inspection(root)
        return await to_thread.run_sync(
            partial(inspection.field_impact, product, field_path, declaration_id=declaration_id)
        )

    @tool(
        "datamimic_field_lineage",
        "Use the CLI datamimic authoring field-lineage with the same arguments.",
    )
    async def datamimic_field_lineage(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
        product: Annotated[str, Field(min_length=1, strict=True)],
        field_path: Annotated[str, Field(min_length=1, strict=True)],
        declaration_id: Annotated[
            str | None, Field(description="Select the product declaration returned by model overview identify=true.")
        ] = None,
    ) -> FieldLineageResult:
        """Trace static value origins without running the model."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return FieldLineageResult.from_input_error(root, product, field_path)
        inspection = open_model_inspection(root)
        return await to_thread.run_sync(
            partial(inspection.field_lineage, product, field_path, declaration_id=declaration_id)
        )

    @tool(
        "datamimic_model_relationships",
        "Use the CLI datamimic authoring model-relationships with the same arguments.",
    )
    async def datamimic_model_relationships(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
        product: Annotated[str | None, Field(strict=True)] = None,
        identify: Annotated[
            bool, Field(description="With product, include revision-bound declaration and field IDs.")
        ] = False,
    ) -> ModelRelationshipsResult:
        """Inspect how a project's products relate without running it or proving Build readiness."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return ModelRelationshipsResult.from_input_error(root)
        inspection = open_model_inspection(root)
        return await to_thread.run_sync(partial(inspection.inspect_relationships, product=product, identify=identify))

    @tool(
        "datamimic_validate_candidate",
        "Use the CLI datamimic authoring validate-candidate with the same edits.",
    )
    async def datamimic_validate_candidate(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
        edits: list[CandidateFileEdit],
        product: Annotated[str | None, Field(strict=True)] = None,
        identify: bool = False,
    ) -> CandidateValidationResult:
        """Check proposed multi-file edits and relationships without writing files or running the model."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return CandidateValidationResult.from_input_error(root)
        inspection = open_model_inspection(root)
        return await to_thread.run_sync(
            partial(inspection.validate_candidate, edits, product=product, identify=identify)
        )

    @tool("datamimic_run_project", "Read the generated files from disk; the result lists their paths.")
    async def datamimic_run_project(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
        allow_side_effects: bool = False,
        params: dict[str, str] | None = None,
        timeout_seconds: int = 600,
    ) -> ProjectRunResult:
        """Build the project, then run it for its real data. Targets outside the project need allow_side_effects."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return ProjectRunResult.from_input_error(root)
        values: dict[str, str] = params or {}
        try:
            request = ProjectRunRequest(
                allow_side_effects=allow_side_effects,
                params=tuple(ProjectParam(name=name, value=values[name]) for name in values),
                timeout_seconds=timeout_seconds,
            )
        except ValidationError:
            return ProjectRunResult.from_input_error("Run options are invalid: check params and timeout_seconds.")
        return await to_thread.run_sync(application(root, PROJECT_ENTRY_PATH).run_project, request)

    async def datamimic_run_project_unverified(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)],
        confirm_unverified: StrictBool = False,
        allow_side_effects: StrictBool = False,
        params: dict[str, str] | None = None,
        timeout_seconds: int = 600,
    ) -> UnverifiedProjectRunResult:
        """Run without Build or acceptance checks. Require user approval for all effects, including partial effects."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return UnverifiedProjectRunResult.from_input_error(root)
        values = params or {}
        try:
            request = ProjectRunRequest(
                allow_side_effects=allow_side_effects,
                params=tuple(ProjectParam(name=name, value=values[name]) for name in values),
                timeout_seconds=timeout_seconds,
            )
        except ValidationError:
            return UnverifiedProjectRunResult.from_input_error("Run options are invalid.")
        result = await to_thread.run_sync(
            application(root, PROJECT_ENTRY_PATH).run_project_unverified, request, confirm_unverified
        )
        if result.execution is not None and len(to_json(to_jsonable_python(result))) > MAX_RESULT_CHARACTERS - 10_000:
            execution = result.execution.model_copy(update={"log_tail": (), "artifacts": ()})
            result = result.model_copy(update={"execution": execution, "details_truncated": True})
        return result

    if enable_unverified_run:
        tool("datamimic_run_project_unverified", "Inspect the run result and verify its effects independently.")(
            datamimic_run_project_unverified
        )

    @tool(
        "datamimic_lint",
        "Use datamimic authoring lint for the complete report if it exceeds the MCP response limit.",
        flat_example=_XML_ARGUMENT_EXAMPLE,
    )
    async def datamimic_lint(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)], request: LintRequest
    ) -> LintResult:
        """Validate a saved descriptor or supplied XML without executing it."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return LintResult.from_input_error(root)
        try:
            default_path = PROJECT_ENTRY_PATH if request.xml is None else descriptor_path
            path = PurePosixPath(request.descriptor_path) if request.descriptor_path is not None else default_path
            lint_application = application(
                root, path, canonical_descriptor_path=request.xml is None or request.descriptor_path is not None
            )
        except ValueError:
            return LintResult.from_input_error("Invalid or unreadable XML input or descriptor path.")
        return await to_thread.run_sync(lint_application.lint, request)

    @tool("datamimic_dry_run", "Lower sample_rows or max_count.", flat_example=_XML_ARGUMENT_EXAMPLE)
    async def datamimic_dry_run(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)], request: RunRequest
    ) -> RunResult:
        """Inspect bounded XML execution with write targets isolated."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return RunResult.from_input_error(root, RunPhase.DRY_RUN)
        return await to_thread.run_sync(application(root, request.descriptor_path).dry_run, request)

    @tool("datamimic_run", "Lower sample_rows or max_count.", flat_example=_XML_ARGUMENT_EXAMPLE)
    async def datamimic_run(
        project: Annotated[str, Field(description=_PROJECT_ARGUMENT)], request: RunRequest
    ) -> RunResult:
        """Execute bounded XML; external writes require explicit allow_side_effects."""
        root = _project_root(project, workspace_root)
        if isinstance(root, str):
            return RunResult.from_input_error(root, RunPhase.RUN)
        return await to_thread.run_sync(application(root, request.descriptor_path).run, request)

    return server


def build_sse_app(server: FastMCP, api_key: str | None = None) -> Starlette:
    application = server.http_app(path="/sse", transport="sse")
    if api_key:
        application.add_middleware(APIKeyMiddleware, api_key=api_key)
    return application


def mount_mcp(
    application: MountableApplication,
    *,
    path: str = "/mcp",
    api_key: str | None = None,
    server: FastMCP | None = None,
) -> FastMCP:
    mcp_server = server or create_server()
    application.mount(path, build_sse_app(mcp_server, api_key))
    return mcp_server


__all__ = ["build_sse_app", "create_server", "mount_mcp"]
