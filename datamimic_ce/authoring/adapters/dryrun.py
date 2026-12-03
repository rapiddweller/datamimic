# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""One CE capture core with bounded counts, neutralized targets and full provenance.

The bounded executor owns private workspaces, process cleanup and transport.
Smoke exporters consume the same validated full capture before projection.
"""

import os
import tempfile
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path, PurePosixPath

from lxml import etree
from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

from datamimic_ce.authoring.adapters.worker_messages import (
    CapturedRows,
    CountBoundaryKind,
    HintLink,
    MemstoreBindingStatus,
    MemstoreProducer,
    MemstoreSourceBinding,
    ProductBudget,
    WorkerFailure,
    WorkerMessage,
    WorkerSuccess,
    error_chain,
    exception_hint_chain,
    validated_capture_rows,
    validated_worker_success,
)
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.domain.capture import (
    MAX_CAPTURE_DEPTH,
    MAX_CAPTURE_ITEMS,
    CapturedObjectId,
    CapturedProduct,
    CapturedProducts,
    CaptureStatus,
    CaptureValue,
    ProductCaptureEvidence,
    SmokeExportCapture,
)
from datamimic_ce.authoring.domain.diagnostics import (
    AuthoringSystemDiagnosticCode,
    Diagnostic,
    DiagnosticPhase,
    diagnostic_location,
)
from datamimic_ce.engine.dsl.api import (
    ATTR_WHERE,
    NAME_SEPARATOR,
    CompositeStatement,
    Dbms,
    DTDForbiddenError,
    ExportOperation,
    GenerateStatement,
    NestedKeyStatement,
    capture_product_name,
    resource_reader_scope,
)
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import ATTR_COUNT
from datamimic_ce.engine.io.contracts import BSON_OBJECT_ID, SmokeExportRequest, has_optional_type
from datamimic_ce.errors import (
    GUIDANCE_COUNT_SCOPE,
    GUIDANCE_WHERE_SCOPE,
    DescriptorLocation,
    DomainError,
    ExternalFailureCause,
    IncludeError,
    MissingMemstoreProductError,
    TaskConfigError,
    UserErrorBase,
    include_error,
    is_user_error,
    operation_error,
    parser_validation_error,
)
from datamimic_ce.errors.catalog import get_issue_definition
from datamimic_ce.errors.codes import IssueCode
from datamimic_ce.errors.context.descriptor_identity import descriptor_scope, get_descriptor_name

_ProductBudgets = dict[str, ProductBudget]


class _BoundedPolicyRefusal(ValueError):
    """A parsed operation cannot inherit bounded execution guarantees."""

    def __init__(
        self,
        message: str,
        path: tuple[str, ...] = (),
        *,
        script_file: str | None = None,
        script_line: int | None = None,
        remediation: str | None = None,
        location: DescriptorLocation | None = None,
    ) -> None:
        ValueError.__init__(self, message)
        self.path = path
        self.script_file = script_file
        self.script_line = script_line
        self.remediation = remediation
        self.location = location


class _IncludeBudgetExceeded(_BoundedPolicyRefusal):
    """The include graph's aggregate bytes exceed the budget."""


class _InvalidIncludedXml(ValueError):
    def __init__(self, chain: tuple[str, ...], error: etree.XMLSyntaxError | DTDForbiddenError) -> None:
        ValueError.__init__(self, "Included step is not well-formed XML")
        self.chain = chain
        self.position = error.position if isinstance(error, etree.XMLSyntaxError) else (None, None)


_SCOPE_HINT = (
    "A script may reference an unavailable name or an unexpected value structure. Check spelling, definition order,"
    " and value shape. Names in the current scope can resolve bare or via this.name; existing outermost bare names"
    " take precedence on collisions. Use parent.name for the immediate enclosing scope, root.name for an"
    " outermost field, or a qualified scope path to select the intended value. Intermediate ancestor names are"
    " not automatically available bare. CSV columns arrive as strings (cast: int(parent.col))."
)


_VALUE_HINT = (
    "A function rejected the value that the script read. Check the value the script reads and the input that the "
    "function accepts; the error type and line above name the failing call."
)


_SCRIPT_ERROR_HINT = (
    "The script raised an error while it ran. The error type and line above name it; check the expression and the "
    "values it reads."
)


_OWN_CODE_HINT = (
    "A function that the project or a library provides raised this error. Check the function and the values that the "
    "script passes to it; the message above is the function's own, if it gave one."
)


_CONTAINMENT_HINT = (
    "Bounded execution writes only new files inside its private workspace, never the workspace files it was "
    "checked against, and starts no process (#361). Deliver data "
    "through the model's targets; use authoring run --allow-side-effects for declared database, MongoDB or "
    "Kafka-like targets, or run-project to keep project files."
)


_UNDERRUN_REASON = (
    "the captured rows differ from the count that the run resolved from where=, a count expression or a count range;"
    " a non-cyclic variable source or a generator ended early"
)
_NESTED_LIST_UNDERRUN_REASON = (
    "a <nestedKey> list ended before its count: a non-cyclic variable source or a generator ended early"
)


_KEPT_ROWS_HINT = "Raise max_count to at least the number of rows that where= keeps, or narrow the where= condition."


def _caused_by(link: HintLink, *families: type[BaseException]) -> bool:
    return link.cause_type is not None and issubclass(link.cause_type, families)


def _runtime_hint(chain: Sequence[HintLink]) -> str:
    """The remediation for a failed run, read from its error chain: live in the worker, from facts in the parent."""
    for link in chain:
        if issubclass(link.error_type, MissingMemstoreProductError):
            return MissingMemstoreProductError.guidance
        if issubclass(link.error_type, UserErrorBase) and link.issue_code is not None:
            if link.build_remediation is not None:
                return link.build_remediation
            issue = get_issue_definition(link.issue_code)
            if link.issue_code is IssueCode.TASK_EXPRESSION_EVAL_FAILED:
                if _caused_by(link, PermissionError):
                    return _CONTAINMENT_HINT
                # Only a failed name lookup is a scope problem; 1/0 or int('text') in a count is not.
                named = _caused_by(link, NameError, AttributeError)
                if link.attribute == ATTR_COUNT:
                    return GUIDANCE_COUNT_SCOPE if named else issue.resolution
                if link.attribute == ATTR_WHERE:
                    return GUIDANCE_WHERE_SCOPE if named else issue.resolution
                if _caused_by(link, ExternalFailureCause):
                    return _OWN_CODE_HINT
                # A value the function rejects (int('B01')) is no scope problem, and a cast does not repair text.
                if _caused_by(link, ValueError):
                    return _VALUE_HINT
                # Only a failed name lookup or a mistyped operand (text + number) fits the scope and cast advice.
                if _caused_by(link, NameError, AttributeError, TypeError):
                    return _SCOPE_HINT
                return _SCRIPT_ERROR_HINT
            if issubclass(link.error_type, TaskConfigError) and link.kept_rows is not None:
                return _KEPT_ROWS_HINT
            return issue.guidance or issue.resolution
        if issubclass(link.error_type, DomainError) and link.hint:
            return link.hint
        if issubclass(link.error_type, PermissionError):
            return _CONTAINMENT_HINT
        if issubclass(link.error_type, FileNotFoundError):
            return "Provide the referenced resource relative to the descriptor workspace."
    return "Repair the reported runtime input or workspace configuration."


def memstore_ids(root_stmt: object) -> set[str]:
    """The memstores a setup declares; the one owner for bounded runs and the external-effect check."""
    from datamimic_ce.engine.dsl.api import MemstoreStatement, SetupStatement

    assert isinstance(root_stmt, SetupStatement)
    return {stmt.id for stmt in root_stmt.sub_statements if isinstance(stmt, MemstoreStatement)}


def _generate_statements(root_stmt: object) -> tuple[GenerateStatement, ...]:
    """Collect generate statements without assuming their lexical or execution order."""

    from datamimic_ce.engine.dsl.api import CompositeStatement, GenerateStatement, SetupStatement

    assert isinstance(root_stmt, SetupStatement)
    statements: list[GenerateStatement] = []

    def _walk(stmt: object) -> None:
        if isinstance(stmt, GenerateStatement):
            statements.append(stmt)
        if isinstance(stmt, CompositeStatement):
            for child in stmt.sub_statements:
                _walk(child)

    for statement in root_stmt.sub_statements:
        _walk(statement)
    return tuple(statements)


def _memstore_producers(
    root_stmt: object,
    memstore_ids: set[str],
) -> tuple[MemstoreProducer, ...]:
    from datamimic_ce.engine.dsl.api import GenerateStatement

    producers: list[MemstoreProducer] = []
    for statement in _generate_statements(root_stmt):
        entity = GenerateStatement.memstore_entity(statement.target_entity, statement.name)
        for source_id in sorted(statement.targets & memstore_ids):
            producers.append(
                MemstoreProducer(
                    source_id=source_id,
                    entity=entity,
                    product=capture_product_name(statement.full_name),
                )
            )
    return tuple(producers)


def _memstore_source_binding(
    stmt: object,
    *,
    memstore_ids: set[str],
    producers: tuple[MemstoreProducer, ...],
    unresolved_includes: bool = False,
) -> MemstoreSourceBinding | None:
    from datamimic_ce.engine.dsl.api import EL_GENERATE, GenerateStatement
    from datamimic_ce.engine.dsl.vocabulary.source_capabilities import source_file_format_for
    from datamimic_ce.engine.io.api import resolve_source_entity

    if not isinstance(stmt, GenerateStatement) or stmt.source not in memstore_ids:
        return None
    if source_file_format_for(EL_GENERATE, stmt.source, stmt.type) is not None:
        return None
    entity = resolve_source_entity(stmt.source_entity, stmt.type, stmt.name)
    candidates = tuple(
        producer for producer in producers if producer.source_id == stmt.source and producer.entity == entity
    )
    if unresolved_includes:
        status = MemstoreBindingStatus.UNRESOLVED_INCLUDES
        candidates = ()
    elif len(candidates) == 1:
        status = MemstoreBindingStatus.RESOLVED
    elif candidates:
        status = MemstoreBindingStatus.AMBIGUOUS
    else:
        status = MemstoreBindingStatus.MISSING
    return MemstoreSourceBinding(
        source_id=stmt.source,
        entity=entity,
        status=status,
        producers=candidates,
    )


def _dry_run_hazards(
    root_stmt: object, *, includes_validated: bool, allow_dynamic_includes: bool
) -> tuple[tuple[object, ...], bool]:
    from datamimic_ce.engine.dsl.api import CompositeStatement, ExecuteStatement, IncludeStatement

    executes: list[object] = []
    has_unbounded_include = False
    pending = [root_stmt]
    while pending:
        stmt = pending.pop()
        if isinstance(stmt, ExecuteStatement):
            executes.append(stmt)
        elif isinstance(stmt, IncludeStatement):
            if allow_dynamic_includes and "{" in stmt.uri:
                continue  # the child resolves the URI and runs the same parser/transformer on the selected file
            if "{" in stmt.uri or not (
                stmt.uri.endswith(".properties") or (includes_validated and stmt.uri.endswith(".xml"))
            ):
                has_unbounded_include = True
        elif isinstance(stmt, CompositeStatement):
            pending.extend(stmt.sub_statements)
    return tuple(executes), has_unbounded_include


def _refuse_unbounded_execute(
    language: str | None,
    *,
    target: str | None,
    script: str | None,
    uri: str | None,
    inline: str | None,
    setup_level: bool,
    descriptor_dir: Path,
    seeded: bool,
    path: tuple[str, ...] = (),
) -> None:
    """Admit <execute> only as a setup-level Python library that passes the static library check (#332).

    ``path`` names the refusing statement so the transport does not fall back to the descriptor (#485)."""
    from datamimic_ce.authoring.domain.script_semantics import admits_python_library, python_library_refusal
    from datamimic_ce.engine.dsl.api import ExecuteStatement, read_resource_bytes

    if not setup_level or not admits_python_library(language, target=target, script=script):
        raise _BoundedPolicyRefusal(
            "Bounded execution admits <execute> only as a setup-level Python library without target or script", path
        )
    if uri is not None:
        try:
            raw = str(read_resource_bytes(descriptor_dir / uri), "utf-8")
        except (FileNotFoundError, UnicodeDecodeError):
            return  # the runtime reports the missing or unreadable script itself
        except ValueError as error:  # the contained reader refuses paths outside the private workspace
            raise _BoundedPolicyRefusal("Python library uri must name a file inside the workspace", path) from error
    else:
        raw = inline or ""
    # Check exactly what ExecuteTask will run: it normalizes file and inline code alike.
    refusal = python_library_refusal(ExecuteStatement.normalize_python_source(raw), seeded=seeded)
    if refusal is not None:
        script_file = None
        if uri is not None:
            p: PurePosixPath = PurePosixPath(uri)
            script_file = p.name if PurePosixPath.is_absolute(p) or ".." in p.parts else uri
        raise _BoundedPolicyRefusal(
            refusal.message(),
            path,
            script_file=script_file,
            script_line=refusal.line,
            remediation=refusal.remediation(),
        )


# Aggregate bytes one include graph may read; Build walks it in the authoring process, not in the bounded child.
_MAX_INCLUDE_GRAPH_BYTES = 64 * 1024 * 1024


def literal_include_graph(
    entry: etree._Element,
    entry_path: Path,
    *,
    logical_entry: str | None = None,
    chains: list[tuple[str, ...]] | None = None,
    defer_dynamic: bool = False,
    collect_failure: Callable[[Exception], None] | None = None,
) -> tuple[tuple[str, bytes], ...]:
    """The entry's literal include graph in execution order: (workspace-relative uri, file bytes) per ``.xml``
    step; ``.properties`` files are read for containment but not retained. Nested uris resolve against the entry
    directory, as the runtime resolves them. Raises _BoundedPolicyRefusal unless the graph is literal,
    setup-level, contained, acyclic and bounded in files and bytes; reads go through the active resource reader,
    so a contained reader refuses paths outside it."""
    from datamimic_ce.engine.dsl.api import parse_xml_source, read_resource_bytes

    descriptor_dir = entry_path.parent
    graph: list[tuple[str, bytes]] = []
    active = [os.path.abspath(entry_path)]
    visited = 0
    total = 0
    attempts = 0

    def visit(document: etree._Element, chain: tuple[str, ...]) -> None:
        nonlocal attempts
        if document.tag != "setup":
            raise _BoundedPolicyRefusal("XML include must contain a setup descriptor")
        for node in document.iter("include"):
            if collect_failure is not None:
                attempts += 1
                if attempts > 2000:
                    raise _IncludeBudgetExceeded("XML include dependency graph exceeds bounded limits")
            try:
                visit_include(node, document, chain)
            except _IncludeBudgetExceeded:
                raise
            except (IncludeError, OSError, ValueError) as error:
                if collect_failure is None:
                    raise
                collect_failure(error)

    def visit_include(node: etree._Element, document: etree._Element, chain: tuple[str, ...]) -> None:
        nonlocal visited, total
        uri = node.get("uri", "")
        if defer_dynamic and "{" in uri:
            return  # the bounded child checks the step selected by the runtime
        if node.getparent() is not document:
            root_name = logical_entry or get_descriptor_name() or entry_path.name
            raise _BoundedPolicyRefusal(
                "Bounded XML includes require literal setup-level workspace paths",
                location=DescriptorLocation(
                    "include",
                    attribute="uri",
                    descriptor_path=chain[-1] if chain else root_name,
                    line=node.sourceline,
                    include_chain=(root_name, *chain[:-1]) if chain else (),
                ),
                remediation="This include is inside a statement, where Runtime can invoke it per row. "
                "Bounded proof cannot attribute that include's products to the enclosing invocation.",
            )
        if not uri or any(mark in uri for mark in "{\\:") or Path(uri).is_absolute():
            raise _BoundedPolicyRefusal("Bounded XML includes require literal setup-level workspace paths")
        if len(node):
            raise _BoundedPolicyRefusal("Bounded XML includes require a uri without an inline setup")
        suffix = PurePosixPath(uri).suffix
        if suffix not in {".xml", ".properties"}:
            raise _BoundedPolicyRefusal("Unsupported bounded include dependency type")
        dependency = descriptor_dir / uri
        try:
            data = read_resource_bytes(dependency)
        except FileNotFoundError as error:
            root = logical_entry or get_descriptor_name() or entry_path.name
            raise include_error(
                code=IssueCode.INCLUDE_FILE_NOT_FOUND,
                uri=dependency.name,
                location=DescriptorLocation(
                    "include",
                    attribute="uri",
                    descriptor_path=chain[-1] if chain else root,
                    line=node.sourceline,
                    include_chain=(root, *chain[:-1]) if chain else (),
                ),
            ) from error
        total += len(data)
        if total > _MAX_INCLUDE_GRAPH_BYTES:
            raise _IncludeBudgetExceeded("XML include dependency graph exceeds the aggregate byte budget")
        if suffix == ".xml":
            visited += 1
            if visited > 2000 and collect_failure is not None:
                raise _IncludeBudgetExceeded("XML include dependency graph exceeds bounded limits")
            identity = os.path.abspath(dependency)
            if identity in active or len(active) >= 64 or visited > 2000:
                raise _BoundedPolicyRefusal("XML include dependency graph is cyclic or exceeds bounded limits")
            try:
                child = parse_xml_source(data)
                if collect_failure is not None:
                    data.decode("utf-8")
            except (etree.XMLSyntaxError, DTDForbiddenError) as error:
                raise _InvalidIncludedXml((*chain, uri), error) from error
            if child.tag != "setup":
                raise _BoundedPolicyRefusal("XML include must contain a setup descriptor")
            graph.append((uri, data))
            if chains is not None:
                chains.append(chain)
            active.append(identity)
            try:
                visit(child, (*chain, uri))
            finally:
                active.pop()

    visit(entry, ())
    return tuple(graph)


def _validate_bounded_includes(
    path: Path, *, allow_side_effects: bool
) -> tuple[set[str], tuple[MemstoreProducer, ...] | None, bool]:
    """Check the literal dependency graph and collect run-wide memstore and createTable discovery facts."""
    from datamimic_ce.engine.dsl.api import (
        ExecuteStatement,
        GenerateStatement,
        get_element_definition,
        parse_consumer,
        parse_xml_file,
        parse_xml_source,
    )
    from datamimic_ce.engine.dsl.vocabulary.contracts.dsl_element import BoundedExecutionStrategy

    root = parse_xml_file(path)
    # Without steps the engine resolves properties includes itself and reports a missing file as a typed error.
    if all(PurePosixPath(node.get("uri", "")).suffix != ".xml" for node in root.iter("include")):
        return set(), None, False
    try:
        graph = literal_include_graph(root, path, defer_dynamic=allow_side_effects)
    except (_BoundedPolicyRefusal, IncludeError):
        raise
    except _InvalidIncludedXml as error:
        raise parser_validation_error(
            code=IssueCode.PARSER_DESCRIPTOR_INVALID_XML,
            reason="syntax error" if error.position[0] is not None else "forbidden DTD declaration",
            location=DescriptorLocation(
                "setup",
                descriptor_path=error.chain[-1],
                line=error.position[0],
                column=error.position[1],
                include_chain=(get_descriptor_name() or path.name, *error.chain[:-1]),
            ),
        ) from error
    except (OSError, ValueError) as error:
        # Every step is checked before any runs, so a missing file stops the whole graph.
        raise _BoundedPolicyRefusal("An included file is missing or lies outside the workspace") from error
    step_uris = tuple(uri for uri, _ in graph if PurePosixPath(uri).suffix == ".xml")
    steps = tuple(parse_xml_source(data) for uri, data in graph if PurePosixPath(uri).suffix == ".xml")
    documents = (root, *steps)
    seeded = root.get("rngSeed") is not None
    products: dict[str, tuple[str | None, str]] = {}
    memstores = {node.get("id", "") for document in documents for node in document.iter("memstore")} - {""}
    producers: list[MemstoreProducer] = []

    def check(node: etree._Element, document: etree._Element, lineage: tuple[str, ...], uri: str | None) -> None:
        tag = node.tag
        if not isinstance(tag, str):
            raise _BoundedPolicyRefusal("Included descriptor element must have a text tag")
        # The root has no step uri; a setup-level refusal still names its statement, so the transport does not
        # replace it with the descriptor path. Every other root refusal keeps the previous fallback.
        where = (tag,) if uri is None and tag == "execute" else () if uri is None else ("include", uri, tag)
        definition = get_element_definition(tag)
        if tag == "include":
            return  # the graph walk already checked every include
        if (
            definition is not None
            and definition.bounded_execution_profile.strategy is BoundedExecutionStrategy.PYTHON_LIBRARY
        ):
            if not allow_side_effects:
                _refuse_unbounded_execute(
                    ExecuteStatement.language(node.get("type"), node.get("uri")),
                    target=node.get("target"),
                    script=node.get("script"),
                    uri=node.get("uri"),
                    inline=node.text,
                    setup_level=any(node is child for child in document),
                    descriptor_dir=path.parent,
                    seeded=seeded,
                    path=where,
                )
        elif (
            definition is None or definition.bounded_execution_profile.strategy is BoundedExecutionStrategy.UNSUPPORTED
        ):
            raise _BoundedPolicyRefusal("Included descriptor has no proven bounded execution policy", where)
        if tag == "generate" or tag == "iterate":
            name = node.get("name")
            identity = (uri, document.getroottree().getpath(node))
            if name is None or "{" in name or (name in products and products[name] != identity):
                raise _BoundedPolicyRefusal("Included products require distinct capture identities", where)
            products[name] = identity
            lineage = (*lineage, name)
            # Run-wide producer facts: one statement tree alone cannot see what another step writes.
            entity = GenerateStatement.memstore_entity(node.get("targetEntity"), name)
            for source_id in sorted(parse_consumer(node.get("target")) & memstores):
                producers.append(
                    MemstoreProducer(
                        source_id=source_id, entity=entity, product=capture_product_name(NAME_SEPARATOR.join(lineage))
                    )
                )
        for child in node:
            check(child, document, lineage, uri)

    for uri, document in zip((None, *step_uris), documents, strict=True):
        check(document, document, (), uri)
    step_creates_table = any(node.get("createTable") is not None for step in steps for node in step.iter("generate"))
    return memstores, tuple(producers), step_creates_table


def _sqlite_proof_databases(
    root: object,
    descriptor_dir: Path,
    workspace_root: Path,
    environment_properties: dict[str, str] | None,
    profile_loader: Callable[[Path, str], dict[str, str]] | None,
    inherited_sqlite: dict[str, dict[str, Path]],
) -> dict[Path, str]:
    """Assign one fresh database to each SQLite file a createTable producer owns."""
    from datamimic_ce.engine.dsl.api import (
        DatabaseStatement,
        DescriptorParser,
        IncludeStatement,
        MongoDBStatement,
        SetupStatement,
        parse_properties,
    )
    from datamimic_ce.engine.io.api import load_connection_profile, sqlite_database_path
    from datamimic_ce.engine.runtime.api import runtime_environment

    owned: set[Path] = set()

    def visit(setup: SetupStatement, inherited: dict[str, str], sqlite_bindings: dict[str, Path]) -> None:
        # Match native include scope: a properties include affects later siblings in
        # this setup, and an XML step inherits a copy of those properties.
        properties = dict(inherited)
        bindings = dict(sqlite_bindings)
        for stmt in setup.sub_statements:
            if isinstance(stmt, DatabaseStatement):
                if stmt.model.dbms is Dbms.SQLITE and stmt.model.database is not None:
                    bindings[stmt.db_id] = (workspace_root / sqlite_database_path(stmt.model.database)).resolve()
                else:
                    bindings.pop(stmt.db_id, None)
            elif isinstance(stmt, MongoDBStatement):
                bindings.pop(stmt.model.id, None)
            elif isinstance(stmt, GenerateStatement) and stmt.create_table is not None:
                owned.update(bindings[client] for client in stmt.target_client_ids & bindings.keys())

            if not isinstance(stmt, IncludeStatement):
                continue
            uri = stmt.uri
            dependency = descriptor_dir / uri
            if uri.endswith(".properties"):
                properties.update(parse_properties(dependency))
            elif uri.endswith(".xml"):
                with descriptor_scope(uri):
                    step = DescriptorParser.parse(
                        dependency,
                        properties,
                        runtime_environment(),
                        profile_loader=profile_loader or load_connection_profile,
                    )
                    inherited_sqlite[uri] = dict(bindings)
                    visit(step, properties, bindings)

    assert isinstance(root, SetupStatement)
    visit(root, environment_properties or {}, {})
    namespace = f".datamimic-proof-{uuid.uuid4().hex}"
    return {database: f"{namespace}/{index}" for index, database in enumerate(sorted(owned))}


# One stripped file target of a product: (exporter name in the registry, ctor params).
_FileTarget = tuple[str, dict[str, object]]
# product full_name -> basename, stripped file targets, resolved setup defaults
_StrippedTargets = dict[str, tuple[str, list[_FileTarget], str, str]]


def _parent_capture_name(stmt: object) -> str | None:
    from datamimic_ce.engine.dsl.api import GenerateStatement, Statement

    if not isinstance(stmt, Statement):
        return None
    parent = stmt.parent_stmt
    while parent is not None and not isinstance(parent, GenerateStatement):
        parent = parent.parent_stmt
    return capture_product_name(parent.full_name) if isinstance(parent, GenerateStatement) else None


def _source_row_count(
    stmt: object,
    *,
    descriptor_dir: Path | None,
    default_separator: str,
) -> int | None:
    """Return a file source's statically observable remaining rows, if supported."""

    from datamimic_ce.engine.dsl.api import EL_GENERATE, GenerateStatement
    from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceFileFormat, source_file_format_for
    from datamimic_ce.engine.io.api import CountSourceRequest, count_source

    if not isinstance(stmt, GenerateStatement) or descriptor_dir is None or stmt.source is None:
        return None
    source_format = source_file_format_for(EL_GENERATE, stmt.source, stmt.type)
    if source_format is None or source_format is SourceFileFormat.DBUNIT_XML:
        return None
    try:
        rows = count_source(
            CountSourceRequest(
                source=stmt.source,
                source_id=(stmt.full_name, stmt.source),
                descriptor_dir=descriptor_dir,
                element=EL_GENERATE,
                source_type=stmt.type,
                source_entity=stmt.source_entity,
                name=stmt.name,
                separator=stmt.separator,
                default_separator=default_separator,
                selector=stmt.selector,
                iteration_selector=None,
            ),
            None,
            None,
        )
    except Exception:
        # This is evidence discovery, not execution. The canonical runtime reports
        # the real file error; failure to prove a length must remain UNKNOWN.
        return None
    return None if rows is None else max(0, rows - stmt.offset)


def _range_upper_bound(stmt: object) -> int | None:
    from datamimic_ce.engine.dsl.api import GenerateStatement

    if not isinstance(stmt, GenerateStatement):
        return None
    if stmt.max_count is not None:
        return stmt.max_count
    if stmt.min_count is not None:
        return stmt.min_count + 5
    return None


def _static_count(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


UNREADABLE_TARGET = "A target of this statement could not be read."


@dataclass(frozen=True, config=ConfigDict(extra="forbid", strict=True, revalidate_instances="always"))
class TargetClassification:
    """Where the raw targets of one statement lead. Policies decide what each group means."""

    files: tuple[_FileTarget, ...] = ()
    # Registered exporters that only show output: console, log and the test result.
    diagnostics: tuple[str, ...] = ()
    # Everything else: database or MongoDB clients, unknown names, unresolved placeholders.
    external: tuple[str, ...] = ()
    unreadable: bool = False


def classify_targets(targets: Iterable[str], memstores: set[str] | frozenset[str]) -> TargetClassification:
    """Split raw target strings into buffered file exporters, diagnostics and external targets.
    Membership in the exporter registry is the dispatch; memstores are in-memory and never listed."""
    from datamimic_ce.engine.dsl.parsers.input.target import parse_function_string
    from datamimic_ce.engine.dsl.vocabulary.constants.exporter_constants import (
        EXPORTER_CONSOLE_EXPORTER,
        EXPORTER_LOG_EXPORTER,
        EXPORTER_TEST_RESULT_EXPORTER,
    )
    from datamimic_ce.engine.io.api import buffered_exporter_names

    buffered_names = buffered_exporter_names()
    diagnostic_names = {EXPORTER_CONSOLE_EXPORTER, EXPORTER_LOG_EXPORTER, EXPORTER_TEST_RESULT_EXPORTER}
    files: list[_FileTarget] = []
    diagnostics: list[str] = []
    external: list[str] = []
    unreadable = False
    for raw in sorted(set(targets) - memstores):
        try:
            entries = parse_function_string(raw)
        except ValueError:
            unreadable = True  # the engine's own path reports the malformed target
            continue
        for entry in entries:
            name = entry["function_name"]
            if name in buffered_names:
                files.append((name, entry.get("params") or {}))
            elif name in diagnostic_names:
                diagnostics.append(name)
            elif name not in memstores:
                external.append(name)
    return TargetClassification(tuple(files), tuple(diagnostics), tuple(external), unreadable)


def neutralize_for_dry_run(
    root_stmt: object,
    *,
    max_count: int,
    allow_side_effects: bool,
    stripped_file_targets: _StrippedTargets | None = None,
    product_budgets: _ProductBudgets | None = None,
    bounded_statements: dict[str, GenerateStatement] | None = None,
    budget_origins: dict[str, tuple[str | None, int | None]] | None = None,
    descriptor_dir: Path | None = None,
    workspace_root: Path | None = None,
    includes_validated: bool = False,
    included_memstores: set[str] | None = None,
    graph_producers: tuple[MemstoreProducer, ...] | None = None,
    skipped_operations: list[str] | None = None,
    executed_operations: list[str] | None = None,
    database_ids: set[str] | None = None,
    rdbms_clients: dict[str, tuple[Dbms, str | None]] | None = None,
    sqlite_proof_databases: Mapping[Path, str] | None = None,
    inherited_sqlite: Mapping[str, dict[str, Path]] | None = None,
) -> None:
    """Statement transformer: cap counts, isolate targets, force one process.
    A source-free clear or drop is checked for its shape (I928, as at runtime) and then skipped: bounded execution
    must neither run it nor invent a row count for it. Its name goes to ``skipped_operations`` for the report.
    With side effects allowed it stays as written and its name goes to ``executed_operations``.
    When a collector dict is given, the FILE targets removed from each product are
    recorded so smoke_export can replay the captured rows through them afterwards."""
    from datamimic_ce.engine.dsl.api import (
        CompositeStatement,
        DatabaseStatement,
        ExecuteStatement,
        GenerateStatement,
        MongoDBStatement,
        SetupStatement,
    )
    from datamimic_ce.engine.io.api import resolve_target_entity

    assert isinstance(root_stmt, SetupStatement)
    executes, has_include = _dry_run_hazards(
        root_stmt, includes_validated=includes_validated, allow_dynamic_includes=allow_side_effects
    )
    if has_include:
        raise _BoundedPolicyRefusal("bounded execution refuses unresolved include side effects")
    if not allow_side_effects and descriptor_dir is not None:
        for execute in executes:
            assert isinstance(execute, ExecuteStatement)
            _refuse_unbounded_execute(
                execute.type,
                target=execute.target,
                script=execute.script,
                uri=execute.uri,
                inline=execute.code,
                setup_level=any(execute is child for child in root_stmt.sub_statements),
                descriptor_dir=descriptor_dir,
                seeded=root_stmt.rng_seed is not None,
                # Without XML includes this is the first check to see the statement; name it in the refusal (#485).
                path=("execute",),
            )
    elif not allow_side_effects and executes:
        raise _BoundedPolicyRefusal("bounded execution refuses execute without a descriptor directory")
    memstores = memstore_ids(root_stmt) | (included_memstores or set())
    # With steps, producers come from the whole graph: a step may read what another step wrote.
    memstore_producers = graph_producers if graph_producers is not None else _memstore_producers(root_stmt, memstores)
    root_stmt.num_process = 1

    default_separator = root_stmt.default_separator or "|"
    default_line_separator = root_stmt.default_line_separator or "\n"

    dropped: set[int] = set()
    # The entry runs first and its clients stay visible to every included step through the shared set.
    if database_ids is None:
        database_ids = set()
    database_ids.update(
        stmt.model.id for stmt in root_stmt.sub_statements if isinstance(stmt, (DatabaseStatement, MongoDBStatement))
    )
    if rdbms_clients is None:
        rdbms_clients = {}
    proof_databases = sqlite_proof_databases or {}
    sqlite_proof_clients = {
        client
        for client, database in (inherited_sqlite or {}).get(get_descriptor_name() or "", {}).items()
        if database in proof_databases
    }
    rdbms_clients.update(
        (stmt.model.id, (stmt.model.dbms, stmt.model.db_schema))
        for stmt in root_stmt.sub_statements
        if isinstance(stmt, DatabaseStatement)
    )

    seen_product_names: set[str] = set()

    def _neutralize(stmt: object, nested: bool = False) -> None:
        if isinstance(stmt, GenerateStatement) and stmt.is_statement_operation:
            problem = stmt.operation_intent_problem(nested=nested)
            if problem is not None:
                raise operation_error(
                    code=IssueCode.OPERATION_INTENT_INVALID,
                    target=stmt.operation_target,
                    reason=problem[0],
                    migration=problem[1],
                )
            if not allow_side_effects:
                dropped.add(id(stmt))
                if skipped_operations is not None:
                    skipped_operations.append(stmt.name)
            elif executed_operations is not None:
                executed_operations.append(stmt.name)
            return
        proof_database = None
        if not allow_side_effects and isinstance(stmt, DatabaseStatement) and descriptor_dir is not None:
            from datamimic_ce.engine.io.api import sqlite_database_path

            if stmt.model.dbms is Dbms.SQLITE and stmt.model.database is not None:
                private_root = workspace_root or descriptor_dir
                database = (private_root / sqlite_database_path(stmt.model.database)).resolve(strict=False)
                if not database.is_relative_to(private_root):
                    raise _BoundedPolicyRefusal("SQLite source resolves outside the private bounded workspace")
                proof_database = proof_databases.get(database)
        if not allow_side_effects and isinstance(stmt, (DatabaseStatement, MongoDBStatement)):
            if isinstance(stmt, DatabaseStatement) and proof_database is not None:
                stmt.model.database = proof_database
                stmt.read_queries_only = True
                sqlite_proof_clients.add(stmt.db_id)
            else:
                stmt.model.read_only = True
                sqlite_proof_clients.discard(stmt.model.id)
        if isinstance(stmt, GenerateStatement):
            if not allow_side_effects:
                # Check the full target list and keep the DDL plan even for private SQLite writes.
                create_problem = stmt.create_table_problem(
                    nested=nested,
                    rdbms_clients=tuple((client, dbms) for client, (dbms, _) in rdbms_clients.items()),
                )
                if create_problem is None and stmt.create_table is not None:
                    stmt.planned_table_clients = tuple(
                        (client, *rdbms_clients[client])
                        for client in sorted(stmt.target_client_ids & rdbms_clients.keys())
                    )
                if create_problem is not None:
                    raise operation_error(
                        code=IssueCode.OPERATION_CREATE_TABLE_INVALID,
                        target=stmt.name,
                        reason=create_problem[0],
                        migration=create_problem[1],
                    )
                # The strip below removes the delete target, so the engine would never see it.
                delete_problem = stmt.delete_intent_problem(source_is_database=stmt.source in database_ids)
                if delete_problem is not None:
                    raise operation_error(
                        code=IssueCode.OPERATION_INTENT_INVALID,
                        target=stmt.delete_target,
                        reason=delete_problem[0],
                        migration=delete_problem[1],
                    )
                if stripped_file_targets is not None:
                    file_targets = list(classify_targets(stmt.targets, memstores).files)
                    if (
                        product_budgets is not None
                        and capture_product_name(stmt.full_name) in product_budgets
                        and (file_targets or stmt.full_name in stripped_file_targets)
                    ):
                        raise _BoundedPolicyRefusal(
                            "Repeated included products with file targets cannot be smoke exported from aggregated rows"
                        )
                    if file_targets:
                        # same basename resolution as the real exporter factory
                        basename = resolve_target_entity(stmt.target_entity, None, stmt.name)
                        stripped_file_targets[stmt.full_name] = (
                            basename,
                            file_targets,
                            default_separator,
                            default_line_separator,
                        )
                kept_targets = stmt.targets & memstores
                if sqlite_proof_clients:
                    for target in stmt.targets:
                        operation = ExportOperation.from_target(target)
                        client = target if operation is None else operation[0]
                        if client in sqlite_proof_clients:
                            kept_targets.add(target)
                stmt.targets = kept_targets
            stmt.num_process = 1
            # Check final rows, including time-series expansion, before runtime planning.
            stmt.bounded_count_limit = max_count
            requested = _static_count(stmt.count)
            source_rows = _source_row_count(
                stmt,
                descriptor_dir=descriptor_dir,
                default_separator=default_separator,
            )
            memstore_source = _memstore_source_binding(
                stmt,
                memstore_ids=memstores,
                producers=memstore_producers,
                unresolved_includes=bool(included_memstores) and graph_producers is None,
            )
            from datamimic_ce.engine.dsl.api import SourceDistribution

            source_exhaustible = (
                source_rows is not None and not stmt.cyclic and stmt.distribution is not SourceDistribution.CUMULATED
            )
            range_bound = _range_upper_bound(stmt) if stmt.count is None else None
            time_series = stmt.get_time_series_config()
            output_multiplier = time_series.ticks_per_series if time_series is not None else 1
            cap_applied = False
            bounded_without_cap = False
            # Only a generate without a source can be fixed by its count; a source's row count stays unproven.
            reason = (
                "runtime cardinality is not statically known; give the generate a literal count, a count "
                "expression over the rows it produces, minCount/maxCount, or a finite source"
                if stmt.source is None
                else "runtime cardinality is not statically known"
            )

            if requested is not None:
                count_kind = CountBoundaryKind.STATIC
                bounded_without_cap = requested <= max_count
                if not bounded_without_cap:
                    stmt.count = str(max_count)
                    cap_applied = True
                    reason = f"static count {requested} exceeds per-invocation limit {max_count}"
                else:
                    reason = f"static count {requested} is within the per-invocation limit"
            elif stmt.count is not None:
                count_kind = CountBoundaryKind.DYNAMIC
                if stmt.source is None:
                    # The expression is evaluated per invocation and the runtime guard refuses a value above
                    # max_count; _check_runtime_counts compares the capture with the evaluated total.
                    stmt.bounded_count_limit = max_count
                    bounded_without_cap = True
                    reason = "dynamic count was evaluated at runtime within the per-invocation limit"
                else:
                    # A source may end before the evaluated count, so only the replaced count is provable.
                    stmt.count = str(max_count)
                    cap_applied = True
                    reason = "dynamic count was replaced by the per-invocation limit"
            elif range_bound is not None:
                count_kind = CountBoundaryKind.RANGE
                bounded_without_cap = range_bound <= max_count
                if not bounded_without_cap:
                    stmt.count = str(max_count)
                    cap_applied = True
                    reason = f"count range can exceed per-invocation limit {max_count}"
                else:
                    reason = f"count range has static upper bound {range_bound}"
            elif isinstance(stmt, GenerateStatement) and stmt.where is not None:
                # Only the run counts kept rows and refuses more than max_count; _check_runtime_counts compares them.
                count_kind = CountBoundaryKind.DYNAMIC
                bounded_without_cap = True
                reason = "file source rows kept by where= were counted at runtime within the per-invocation limit"
            elif source_rows is not None:
                count_kind = CountBoundaryKind.SOURCE
                bounded_without_cap = source_rows <= max_count
                if not bounded_without_cap:
                    stmt.count = str(max_count)
                    cap_applied = True
                    reason = f"file source has {source_rows} rows, above limit {max_count}"
                else:
                    reason = f"file source has {source_rows} statically observable rows"
            else:
                count_kind = CountBoundaryKind.SOURCE
                # Includes DB, Mongo, memstore, scripted, and unresolved sources. The
                # explicit count bypasses their potentially unbounded cardinality scans.
                stmt.count = str(max_count)
                cap_applied = True

            if product_budgets is not None:
                name = capture_product_name(stmt.full_name)
                if name in seen_product_names:
                    raise _BoundedPolicyRefusal("Included products require distinct canonical capture identities")
                seen_product_names.add(name)
                origin = (get_descriptor_name(), stmt.source_line)
                repeated = name in product_budgets
                if repeated and (budget_origins is None or budget_origins.get(name) != origin):
                    raise _BoundedPolicyRefusal("Included products require distinct canonical capture identities")
                if budget_origins is not None:
                    budget_origins[name] = origin
                requested_per_parent: int | None = requested
                if requested_per_parent is None and range_bound is None and count_kind is not CountBoundaryKind.DYNAMIC:
                    requested_per_parent = source_rows
                if bounded_statements is not None:
                    bounded_statements[name] = stmt
                product_budgets[name] = ProductBudget(
                    name=name,
                    parent_name=_parent_capture_name(stmt),
                    requested_per_parent=requested_per_parent,
                    explicit_count=requested is not None,
                    count_kind=count_kind,
                    source_rows_per_parent=source_rows,
                    source_exhaustible=source_exhaustible,
                    memstore_source=memstore_source,
                    source_offset=stmt.offset,
                    cyclic=bool(stmt.cyclic),
                    output_multiplier=output_multiplier,
                    bounded_without_cap=bounded_without_cap,
                    cap_applied=cap_applied,
                    reason=reason,
                )
                if repeated:
                    # Exporter rows combine invocations. Without per-invocation observations, neither
                    # requested cardinality nor source exhaustion can be attributed safely.
                    product_budgets[name] = replace(
                        product_budgets[name],
                        requested_per_parent=None,
                        explicit_count=False,
                        source_rows_per_parent=None,
                        source_exhaustible=False,
                        memstore_source=None,
                        bounded_without_cap=False,
                        cap_applied=False,
                        reason="repeated include invocations have aggregated capture",
                    )
        if isinstance(stmt, CompositeStatement):
            for sub in stmt.sub_statements:
                _neutralize(sub, nested or isinstance(stmt, GenerateStatement))
            stmt.sub_statements = [sub for sub in stmt.sub_statements if id(sub) not in dropped]

    for stmt in root_stmt.sub_statements:
        _neutralize(stmt)
    root_stmt.sub_statements = [stmt for stmt in root_stmt.sub_statements if id(stmt) not in dropped]


def _smoke_exporter(
    descriptor_dir: Path,
    task_id: str,
    basename: str,
    full_name: str,
    rows: list[dict[str, object]],
    exporter_name: str,
    params: dict[str, object],
    default_separator: str,
    default_line_separator: str,
) -> Diagnostic | None:
    from datamimic_ce.engine.io.api import smoke_export

    path = ("product", full_name)
    try:
        written_rows = smoke_export(
            SmokeExportRequest(
                descriptor_dir=descriptor_dir,
                task_id=task_id,
                basename=basename,
                full_name=full_name,
                rows=rows,
                exporter_name=exporter_name,
                params=params,
                default_separator=default_separator,
                default_line_separator=default_line_separator,
            )
        )
        if written_rows == len(rows):
            return None
        return Diagnostic(
            code=AuthoringSystemDiagnosticCode.CHILD_EXECUTION,
            phase=DiagnosticPhase.EVIDENCE,
            message="The requested file-export smoke check wrote an unexpected number of rows.",
            remediation="Repair the file exporter configuration or generated value types.",
            path=path,
            expected=len(rows),
            actual=written_rows,
        )
    except Exception as err:
        if isinstance(err, UserErrorBase) and err.issue_code is not None:
            return Diagnostic.from_issue(
                err.issue_code,
                phase=DiagnosticPhase.EVIDENCE,
                remediation=_runtime_hint(exception_hint_chain(err)),
                location=diagnostic_location(err.location),
                path=path,
            )
    return Diagnostic(
        code=AuthoringSystemDiagnosticCode.CHILD_EXECUTION,
        phase=DiagnosticPhase.EVIDENCE,
        message="A captured row failed the requested file-export smoke check.",
        remediation="Repair the file exporter configuration or generated value types.",
        path=path,
    )


def _project_capture_object_ids(value: object) -> object:
    """Copy bounded capture containers, projecting only native BSON identifiers."""
    remaining = MAX_CAPTURE_ITEMS
    ancestors: set[int] = set()

    def project(current: object, depth: int) -> object:
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > MAX_CAPTURE_DEPTH:
            raise ValueError("capture exceeds its item or depth budget")
        if has_optional_type(current, BSON_OBJECT_ID):
            return CapturedObjectId(value=str(current))
        if not isinstance(current, dict | list | tuple):
            return current
        identity = id(current)
        if identity in ancestors:
            raise ValueError("capture contains a cyclic container")
        if len(current) > remaining:
            raise ValueError("capture exceeds its item budget")
        ancestors.add(identity)
        try:
            if isinstance(current, dict):
                if not all(isinstance(key, str) for key in current):
                    raise ValueError("capture object keys must be strings")
                return {key: project(item, depth + 1) for key, item in current.items()}
            if isinstance(current, tuple):
                return tuple(project(item, depth + 1) for item in current)
            return [project(item, depth + 1) for item in current]
        finally:
            ancestors.remove(identity)

    return project(value, 0)


def _export_capture_value(value: CaptureValue) -> object:
    """Restore native exporter inputs only after the complete capture is validated."""
    if isinstance(value, CapturedObjectId):
        from bson import ObjectId

        return ObjectId(value.value)
    if isinstance(value, dict):
        return {key: _export_capture_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return tuple(_export_capture_value(item) for item in value)
    if isinstance(value, list):
        return [_export_capture_value(item) for item in value]
    return value


class _PathRemovedDirectory(tempfile.TemporaryDirectory[str]):
    """Removes its tree by absolute path: shutil.rmtree deletes by descriptor, which the bounded child's audit hook
    refuses for a non-empty tree."""

    @classmethod
    def _rmtree(cls, name: str, *_args: object, **_kwargs: object) -> None:
        for directory, subdirectories, files in os.walk(name, topdown=False):
            for entry in files + [sub for sub in subdirectories if os.path.islink(os.path.join(directory, sub))]:
                os.remove(os.path.join(directory, entry))
            for entry in subdirectories:
                if not os.path.islink(os.path.join(directory, entry)):
                    os.rmdir(os.path.join(directory, entry))
        os.rmdir(name)


def _smoke_export(
    captured: Mapping[str, Sequence[object]],
    stripped: _StrippedTargets,
) -> tuple[list[Diagnostic], SmokeExportCapture]:
    """Replay the captured rows through each stripped file exporter inside a temp dir
    (write + finalize — the two phases where serialization crashes live). The tempdir
    context manager guarantees zero artifacts. Failures become DM002 diagnostics."""
    captured = validated_capture_rows(captured)
    diagnostics: list[Diagnostic] = []
    applicable_exporters = 0
    attempted_exporters = 0
    failed_exporters = 0
    with _PathRemovedDirectory(prefix="datamimic_smoke_") as tmp:
        descriptor_dir = Path(tmp).resolve()
        task_id = f"smoke_{uuid.uuid4().hex}"
        # Export readback is contained in its own private artifact directory.
        with resource_reader_scope(AuthoringWorkspaceContext(descriptor_dir).read_resource_bytes):
            for full_name, (basename, file_targets, default_separator, default_line_separator) in sorted(
                stripped.items()
            ):
                rows = [
                    {key: _export_capture_value(value) for key, value in row.items()}
                    for row in captured.get(capture_product_name(full_name), ())
                ]
                if not rows:
                    continue
                applicable_exporters += len(file_targets)
                for exporter_name, params in file_targets:
                    attempted_exporters += 1
                    diagnostic = _smoke_exporter(
                        descriptor_dir,
                        task_id,
                        basename,
                        full_name,
                        rows,
                        exporter_name,
                        params,
                        default_separator,
                        default_line_separator,
                    )
                    if diagnostic is not None:
                        failed_exporters += 1
                        diagnostics.append(diagnostic)
    return diagnostics, SmokeExportCapture(
        requested=True,
        applicable_exporters=applicable_exporters,
        attempted_exporters=attempted_exporters,
        failed_exporters=failed_exporters,
    )


@contextmanager
def _suppress_worker_stderr() -> Iterator[None]:
    """Silence engine logs at FD 2 inside the isolated dry-run child only."""

    saved_stderr: int | None = None
    null_stderr: int | None = None
    redirected = False
    try:
        null_stderr = os.open(os.devnull, os.O_WRONLY)
        saved_stderr = os.dup(2)
        os.dup2(null_stderr, 2)
        redirected = True
    except OSError:
        # A closed or unavailable stderr must not turn an otherwise valid dry-run
        # into a runtime failure. The worker still returns structured evidence by IPC.
        pass
    try:
        yield
    finally:
        if redirected and saved_stderr is not None:
            with suppress(OSError):
                os.dup2(saved_stderr, 2)
        if saved_stderr is not None:
            os.close(saved_stderr)
        if null_stderr is not None:
            os.close(null_stderr)


def _check_runtime_counts(
    budgets: _ProductBudgets, statements: dict[str, GenerateStatement], captured: CapturedRows
) -> None:
    """A bound without a requested count (where=, a count expression, a range) proves a complete capture only when
    the capture holds every row that the run resolved: a non-cyclic variable source or a generator that ends early
    stops the rows without an error (GenerateWorker). A requested count is compared in _capture_evidence."""
    for name, stmt in statements.items():
        budget = budgets[name]
        observed = len(captured[name]) if name in captured else 0
        if _nested_list_ended_early(stmt):
            # Every row is there, but a list in a row is short: neither a bound nor an exhausted source proves it.
            budgets[name] = replace(
                budget, bounded_without_cap=False, source_exhaustible=False, reason=_NESTED_LIST_UNDERRUN_REASON
            )
        elif budget.bounded_without_cap and budget.requested_per_parent is None and observed != stmt.bounded_rows:
            budgets[name] = replace(budget, bounded_without_cap=False, reason=_UNDERRUN_REASON)


def _check_memstore_rows(
    budgets: _ProductBudgets,
    statements: dict[str, GenerateStatement],
    captured: dict[str, list[object]],
    memstore_rows: Callable[[str, str], Sequence[object] | None],
) -> None:
    """A script can change a memstore after the product wrote its rows (consume, removeNotExistingIds). A reader then
    sees rows that Build did not capture, so the capture of the product proves nothing about them. Both mutators only
    add or remove rows, so the final store shows every lasting change."""
    for name, stmt in statements.items():
        entity = GenerateStatement.memstore_entity(stmt.target_entity, stmt.name)
        # Only the first memstore target of a product receives its rows; a store that never got them is not a change.
        held = {store: rows for store in sorted(stmt.targets) if (rows := memstore_rows(store, entity)) is not None}
        if held and captured.get(name, []) not in held.values():
            store = next(iter(held))
            budgets[name] = replace(
                budgets[name],
                bounded_without_cap=False,
                source_exhaustible=False,
                reason=f"a script changed memstore '{store}': it does not hold the captured rows of entity '{entity}'",
            )


def _nested_list_ended_early(stmt: CompositeStatement) -> bool:
    """Whether a <nestedKey> list of this product ended before its count (#450). A nested <generate> is a product of
    its own and has its own budget."""
    return any(
        (isinstance(sub, NestedKeyStatement) and sub.ended_early)
        or (
            isinstance(sub, CompositeStatement)
            and not isinstance(sub, GenerateStatement)
            and _nested_list_ended_early(sub)
        )
        for sub in stmt.sub_statements
    )


def _stopped_capture(
    capture: dict[str, list[object]] | None,
    budgets: _ProductBudgets,
    statements: dict[str, GenerateStatement],
    max_count: int,
) -> WorkerSuccess | None:
    """The products a run completed before a failed <assert>. The engine captures an outermost generate only when
    it completes, so no product is partial. None means the products do not validate (an unsupported value or
    inconsistent provenance): Build then keeps nothing, reports the capture failure and evaluates no check."""
    try:
        rows = validated_capture_rows(_project_capture_object_ids(capture or {}))
        _check_runtime_counts(budgets, statements, rows)
        return validated_worker_success(
            WorkerSuccess(
                rows,
                tuple(sorted((budgets[name] for name in rows), key=lambda budget: budget.name)),
                (),
                SmokeExportCapture.not_requested(),
            ),
            max_count=max_count,
        )
    except (KeyError, TypeError, ValueError):
        return None


def _run_engine_capture(
    path: Path,
    max_count: int,
    allow_side_effects: bool,
    smoke_export: bool,
    *,
    profile_loader: Callable[[Path, str], dict[str, str]] | None = None,
    environment_properties: dict[str, str] | None = None,
    logical_descriptor_path: str | None = None,
    workspace_root: Path | None = None,
) -> WorkerMessage:
    """Execute and capture exactly one engine run inside the cancellable process."""

    with _suppress_worker_stderr(), descriptor_scope(logical_descriptor_path or path.name):
        from functools import partial

        from datamimic_ce.engine.io.api import SourceAccessCapture
        from datamimic_ce.engine.runtime.api import create_run_session
        from datamimic_ce.engine.runtime.contracts import RunRequest, RunSession

        budgets: _ProductBudgets = {}
        statements: dict[str, GenerateStatement] = {}
        budget_origins: dict[str, tuple[str | None, int | None]] = {}
        skipped: list[str] = []
        executed: list[str] = []
        stripped: _StrippedTargets | None = {} if smoke_export else None
        session: RunSession | None = None
        source_accesses = SourceAccessCapture()
        transport_error: Exception | None = None
        try:
            included_memstores, graph_producers, step_creates_table = _validate_bounded_includes(
                path, allow_side_effects=allow_side_effects
            )
            sqlite_proof_databases: dict[Path, str] = {}
            inherited_sqlite: dict[str, dict[str, Path]] = {}
            transformer = partial(
                neutralize_for_dry_run,
                max_count=max_count,
                allow_side_effects=allow_side_effects,
                stripped_file_targets=stripped,
                product_budgets=budgets,
                bounded_statements=statements,
                budget_origins=budget_origins,
                descriptor_dir=path.parent,
                workspace_root=workspace_root,
                includes_validated=True,
                included_memstores=included_memstores,
                graph_producers=graph_producers,
                skipped_operations=skipped,
                executed_operations=executed,
                database_ids=set(),
                rdbms_clients={},
                sqlite_proof_databases=sqlite_proof_databases,
                inherited_sqlite=inherited_sqlite,
            )

            def transform_root(root: object) -> None:
                if not allow_side_effects:
                    root_creates_table = any(stmt.create_table is not None for stmt in _generate_statements(root))
                    if step_creates_table or root_creates_table:
                        sqlite_proof_databases.update(
                            _sqlite_proof_databases(
                                root,
                                path.parent,
                                workspace_root or path.parent,
                                environment_properties,
                                profile_loader,
                                inherited_sqlite,
                            )
                        )
                transformer(root)

            session = create_run_session(
                RunRequest(
                    descriptor_path=path,
                    task_id=f"dryrun_{uuid.uuid4().hex}",
                    test_mode=True,
                    profile_loader=profile_loader,
                    platform_props=environment_properties,
                    statement_transformer=transform_root,
                    included_statement_transformer=transformer,
                    total_row_limit=max_count,
                ),
            )
            with source_accesses:
                session.execute()
            capture = session.capture_test_result()
            raw_capture = validated_capture_rows(_project_capture_object_ids(capture if capture is not None else {}))
            if set(raw_capture) - set(budgets):
                raise ValueError("runtime capture has no canonical product provenance")
            # The engine omits zero-row products; keep their explicit empty capture.
            raw_capture = {name: raw_capture.get(name, ()) for name in budgets}
            _check_runtime_counts(budgets, statements, raw_capture)
            _check_memstore_rows(budgets, statements, capture if capture is not None else {}, session.memstore_rows)
            validated_worker_success(
                WorkerSuccess(raw_capture, tuple(budgets.values()), (), SmokeExportCapture.not_requested()),
                max_count=max_count,
            )
            if stripped is None:
                smoke_diagnostics: list[Diagnostic] = []
                smoke_export_capture = SmokeExportCapture.not_requested()
            else:
                smoke_diagnostics, smoke_export_capture = _smoke_export(raw_capture, stripped)
            captured = raw_capture
            message: WorkerMessage = WorkerSuccess(
                captured=captured,
                budgets=tuple(sorted(budgets.values(), key=lambda budget: budget.name)),
                smoke_diagnostics=tuple(diagnostic.model_dump(mode="json") for diagnostic in smoke_diagnostics),
                smoke_export=smoke_export_capture,
                source_accesses=source_accesses.snapshot(),
                skipped_operations=tuple(skipped),
                executed_operations=tuple(executed),
                planned_tables=tuple(table for stmt in statements.values() for table in stmt.planned_tables),
            )
        except Exception as err:
            transport_error = err
        if transport_error is not None:
            # Normalize after leaving `except`: the caught error cannot become the new context;
            # `raise ... from` supplies only the typed cause.
            if is_user_error(transport_error):
                from datamimic_ce.engine.io.api import (
                    normalize_error_cause_for_transport,
                    normalize_exporter_error_cause_for_transport,
                )

                normalize_exporter_error_cause_for_transport(transport_error)
                normalize_error_cause_for_transport(transport_error)
            failure = transport_error
            stopped_capture = (
                _stopped_capture(session.capture_test_result(), budgets, statements, max_count)
                if session is not None
                and isinstance(failure, UserErrorBase)
                and failure.issue_code is IssueCode.TASK_ASSERT_FAILED
                else None
            )
            # The process is the untyped runtime boundary: every engine exception must
            # become a stable DM002 response rather than killing the authoring transport.
            # The failure carries the error as typed facts (UnsupportedErrorState when it has none); the run's own
            # error object, with its native causes, stays in this process.
            message = WorkerFailure(
                stopped_capture=stopped_capture,
                message=str(failure) or type(failure).__name__,
                fix_hint=(failure.remediation if isinstance(failure, _BoundedPolicyRefusal) else None)
                or _runtime_hint(exception_hint_chain(failure)),
                error=error_chain(failure) if isinstance(failure, UserErrorBase | DomainError) else (),
                policy_refusal=isinstance(failure, _BoundedPolicyRefusal),
                policy_path=failure.path if isinstance(failure, _BoundedPolicyRefusal) else (),
                script_file=failure.script_file if isinstance(failure, _BoundedPolicyRefusal) else None,
                script_line=failure.script_line if isinstance(failure, _BoundedPolicyRefusal) else None,
                source_accesses=source_accesses.snapshot(),
            )
        return message


def _capture_evidence(
    budget: ProductBudget | None,
    *,
    observed: int,
    max_count: int,
    observed_by_name: dict[str, int],
) -> ProductCaptureEvidence:
    parent_observed = 1
    if budget is not None and budget.parent_name is not None:
        parent_observed = observed_by_name.get(budget.parent_name, 0)
    output_multiplier = budget.output_multiplier if budget is not None else 1
    limit = max_count
    if budget is None:
        return ProductCaptureEvidence(
            status=CaptureStatus.UNKNOWN,
            requested=None,
            observed=observed,
            limit=limit,
            reason="runtime product has no transformed statement-boundary evidence",
        )

    requested = (
        budget.requested_per_parent * parent_observed * output_multiplier
        if budget.requested_per_parent is not None
        else None
    )
    available = (
        budget.source_rows_per_parent * parent_observed * output_multiplier
        if budget.source_rows_per_parent is not None
        else None
    )
    if (
        budget.count_kind is not CountBoundaryKind.DYNAMIC
        and budget.source_exhaustible
        and available is not None
        and observed == available
        and (not budget.explicit_count or requested is None or requested >= available)
    ):
        return ProductCaptureEvidence(
            status=CaptureStatus.EXHAUSTED,
            requested=requested,
            observed=observed,
            limit=limit,
            reason=f"finite file source exhausted after {available} available rows",
        )
    if budget.cap_applied and observed == limit:
        return ProductCaptureEvidence(
            status=CaptureStatus.CAPPED,
            requested=requested,
            observed=observed,
            limit=limit,
            reason=budget.reason,
        )
    if budget.bounded_without_cap and (requested is None or observed == requested):
        return ProductCaptureEvidence(
            status=CaptureStatus.COMPLETE,
            requested=requested,
            observed=observed,
            limit=limit,
            reason=budget.reason,
        )
    return ProductCaptureEvidence(
        status=CaptureStatus.UNKNOWN,
        requested=requested,
        observed=observed,
        limit=limit,
        reason=(
            f"{budget.reason}; observed rows do not prove whether the runtime source "
            "or dynamic cardinality was exhausted"
        ),
    )


def _unknown_from(
    evidence: ProductCaptureEvidence,
    reason: str,
) -> ProductCaptureEvidence:
    return ProductCaptureEvidence(
        status=CaptureStatus.UNKNOWN,
        requested=evidence.requested,
        observed=evidence.observed,
        limit=evidence.limit,
        reason=reason,
    )


def _memstore_capture_evidence(
    budget: ProductBudget,
    base: ProductCaptureEvidence,
    *,
    producer_evidence: ProductCaptureEvidence,
    producer_observed: int,
    parent_observed: int,
) -> ProductCaptureEvidence:
    binding = budget.memstore_source
    if binding is None:
        return base
    if not producer_evidence.complete:
        return _unknown_from(
            base,
            (
                f"memstore '{binding.source_id}' entity '{binding.entity}' depends on "
                "a producer capture that is not proven complete"
            ),
        )
    available_per_parent = max(0, producer_observed - budget.source_offset)
    available = available_per_parent * parent_observed * budget.output_multiplier
    if budget.count_kind is CountBoundaryKind.DYNAMIC:
        return (
            base
            if base.status is CaptureStatus.CAPPED
            else _unknown_from(
                base,
                "dynamic count replacement prevents a complete memstore-read proof",
            )
        )
    if budget.cyclic:
        return _unknown_from(
            base,
            "cyclic memstore reads do not provide finite exhaustion evidence",
        )
    if budget.count_kind is CountBoundaryKind.SOURCE:
        return _source_memstore_capture_evidence(base, available)
    if budget.count_kind is CountBoundaryKind.STATIC and base.requested is not None:
        return _static_memstore_capture_evidence(base, available)
    return base


def _source_memstore_capture_evidence(
    base: ProductCaptureEvidence,
    available: int,
) -> ProductCaptureEvidence:
    if available > base.limit:
        if base.observed == base.limit:
            return ProductCaptureEvidence(
                status=CaptureStatus.CAPPED,
                requested=available,
                observed=base.observed,
                limit=base.limit,
                reason=(f"finite memstore source has {available} available rows, above capture limit {base.limit}"),
            )
        return _unknown_from(base, "memstore source did not reach its proven finite window")
    if base.observed == available:
        return ProductCaptureEvidence(
            status=CaptureStatus.EXHAUSTED,
            requested=available,
            observed=base.observed,
            limit=base.limit,
            reason=(f"uniquely resolved memstore producer was fully read: {available} finite rows"),
        )
    return _unknown_from(base, "memstore source did not exhaust its proven finite window")


def _static_memstore_capture_evidence(
    base: ProductCaptureEvidence,
    available: int,
) -> ProductCaptureEvidence:
    if base.requested is None or base.observed != min(base.requested, available):
        return base
    if base.requested >= available:
        return ProductCaptureEvidence(
            status=CaptureStatus.EXHAUSTED,
            requested=base.requested,
            observed=base.observed,
            limit=base.limit,
            reason=(f"static request reached all {available} rows of the uniquely resolved memstore producer"),
        )
    if base.requested <= base.limit:
        return ProductCaptureEvidence(
            status=CaptureStatus.COMPLETE,
            requested=base.requested,
            observed=base.observed,
            limit=base.limit,
            reason="static memstore read completed within the finite source window",
        )
    return base


def _capture_evidence_by_product(
    budgets: _ProductBudgets,
    captured: Mapping[str, tuple[object, ...]],
    *,
    max_count: int,
) -> dict[str, ProductCaptureEvidence]:
    """Resolve ancestry and memstore provenance recursively, independent of name order."""

    return _CaptureEvidenceResolver(budgets, captured, max_count).resolve_all()


class _CaptureEvidenceResolver:
    """Resolve capture completeness from typed ancestry and memstore facts."""

    def __init__(
        self,
        budgets: _ProductBudgets,
        captured: Mapping[str, tuple[object, ...]],
        max_count: int,
    ) -> None:
        self._budgets = budgets
        self._observed = {name: len(rows) for name, rows in captured.items()}
        self._product_names = tuple(captured)
        self._max_count = max_count
        self._resolved: dict[str, ProductCaptureEvidence] = {}
        self._visiting: set[str] = set()

    def resolve_all(self) -> dict[str, ProductCaptureEvidence]:
        for product_name in self._product_names:
            self._resolve(product_name)
        return self._resolved

    def _resolve(self, name: str) -> ProductCaptureEvidence:
        existing = self._resolved.get(name)
        if existing is not None:
            return existing
        budget = self._budgets.get(name)
        base = _capture_evidence(
            budget,
            observed=self._observed.get(name, 0),
            max_count=self._max_count,
            observed_by_name=self._observed,
        )
        if name in self._visiting:
            return _unknown_from(
                base,
                "capture dependency cycle prevents a completeness proof",
            )
        self._visiting.add(name)
        evidence, dependency_blocked = self._parent_evidence(budget, base)
        if budget is not None and budget.memstore_source is not None and not dependency_blocked:
            evidence = self._memstore_evidence(budget, base)
        self._visiting.remove(name)
        self._resolved[name] = evidence
        return evidence

    def _parent_evidence(
        self,
        budget: ProductBudget | None,
        base: ProductCaptureEvidence,
    ) -> tuple[ProductCaptureEvidence, bool]:
        if budget is None or budget.parent_name is None:
            return base, False
        if budget.parent_name not in self._observed:
            return _unknown_from(base, "parent product is missing from runtime capture"), True
        parent_evidence = self._resolve(budget.parent_name)
        if not parent_evidence.complete:
            return _unknown_from(base, "parent product capture is not proven complete"), True
        return base, False

    def _memstore_evidence(
        self,
        budget: ProductBudget,
        base: ProductCaptureEvidence,
    ) -> ProductCaptureEvidence:
        binding = budget.memstore_source
        if binding is None:
            return base
        if binding.status is MemstoreBindingStatus.UNRESOLVED_INCLUDES:
            return _unknown_from(base, "XML include graph has no complete run-wide memstore producer proof")
        if binding.status is MemstoreBindingStatus.MISSING:
            return _unknown_from(
                base,
                (f"memstore '{binding.source_id}' entity '{binding.entity}' has no captured producer"),
            )
        if binding.status is MemstoreBindingStatus.AMBIGUOUS:
            return _unknown_from(
                base,
                (f"memstore '{binding.source_id}' entity '{binding.entity}' has multiple possible producers"),
            )
        return self._resolved_memstore_evidence(budget, binding, base)

    def _resolved_memstore_evidence(
        self,
        budget: ProductBudget,
        binding: MemstoreSourceBinding,
        base: ProductCaptureEvidence,
    ) -> ProductCaptureEvidence:
        producer = next(iter(binding.producers), None)
        if producer is None or producer.product not in self._observed:
            return _unknown_from(
                base,
                "resolved memstore producer is missing from runtime capture",
            )
        return _memstore_capture_evidence(
            budget,
            base,
            producer_evidence=self._resolve(producer.product),
            producer_observed=self._observed[producer.product],
            parent_observed=self._parent_observed(budget),
        )

    def _parent_observed(self, budget: ProductBudget) -> int:
        if budget.parent_name is None:
            return 1
        return self._observed.get(budget.parent_name, 0)


def _captured_products(message: WorkerSuccess, max_count: int) -> CapturedProducts:
    message = validated_worker_success(message, max_count=max_count)
    budgets = {budget.name: budget for budget in message.budgets}
    evidence = _capture_evidence_by_product(budgets, message.captured, max_count=max_count)
    return CapturedProducts(
        products=tuple(
            CapturedProduct(name=name, rows=rows, capture=evidence[name])
            for name, rows in sorted(message.captured.items())
        ),
        max_count=max_count,
    )
