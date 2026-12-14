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
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from lxml import etree

from datamimic_ce.authoring.adapters.bounded_execution_policy import BoundedPolicyRefusal
from datamimic_ce.authoring.adapters.includes import (
    EXPRESSION_START,
    IncludedStep,
    IncludeSuffix,
    InvalidIncludedXml,
    literal_include_graph,
)
from datamimic_ce.authoring.adapters.setup_inspection import FileTarget, SetupBindings, classify_targets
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
from datamimic_ce.authoring.domain.include_sites import include_sites
from datamimic_ce.engine.dsl.api import (
    ATTR_COUNT,
    ATTR_WHERE,
    EL_EXECUTE,
    EL_GENERATE,
    EL_INCLUDE,
    NAME_SEPARATOR,
    CompositeStatement,
    ConnectionProfileLoader,
    DatabaseStatement,
    DescriptorParser,
    ExecuteStatement,
    GenerateStatement,
    IncludeStatement,
    MongoDBStatement,
    SetupStatement,
    Statement,
    iter_declarations,
    iter_generate_statements,
)
from datamimic_ce.engine.dsl.parsers.input.resource import resource_reader_scope
from datamimic_ce.engine.dsl.targets import (
    parse_consumer,
    plain_target_names,
    resolve_memstore_entity,
    resolve_target_client,
)
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import GENERATE_TAGS
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.dsl.vocabulary.product_identity import capture_product_name, resolve_source_entity
from datamimic_ce.engine.io.contracts import SmokeExportRequest
from datamimic_ce.engine.runtime.contracts import BoundedGeneration
from datamimic_ce.errors import (
    GUIDANCE_COUNT_SCOPE,
    GUIDANCE_WHERE_SCOPE,
    DescriptorLocation,
    DomainError,
    ExternalFailureCause,
    IncludeError,
    IssueCode,
    MissingMemstoreProductError,
    TaskConfigError,
    UserErrorBase,
    descriptor_scope,
    get_descriptor_name,
    get_issue_definition,
    is_user_error,
    parser_validation_error,
)

_ProductBudgets = dict[str, ProductBudget]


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


def _memstore_producers(
    root_stmt: SetupStatement,
    memstore_ids: set[str],
) -> tuple[MemstoreProducer, ...]:
    producers: list[MemstoreProducer] = []
    for statement in iter_generate_statements(root_stmt):
        entity = statement.export_declaration.memstore_entity
        for source_id in sorted(memstore_ids.intersection(plain_target_names(statement.targets).values())):
            producers.append(
                MemstoreProducer(
                    source_id=source_id,
                    entity=entity,
                    product=capture_product_name(statement.full_name),
                )
            )
    return tuple(producers)


def _memstore_source_binding(
    stmt: GenerateStatement,
    *,
    memstore_ids: set[str],
    producers: tuple[MemstoreProducer, ...],
    unresolved_includes: bool = False,
) -> MemstoreSourceBinding | None:
    if stmt.source is None or stmt.source not in memstore_ids or stmt.file_format is not None:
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
    root_stmt: SetupStatement, *, includes_validated: bool, allow_dynamic_includes: bool
) -> list[ExecuteStatement]:
    executes: list[ExecuteStatement] = []
    for stmt in iter_declarations(root_stmt):
        if isinstance(stmt, ExecuteStatement):
            executes.append(stmt)
        elif isinstance(stmt, IncludeStatement):
            if EXPRESSION_START in stmt.uri:
                if allow_dynamic_includes:
                    continue
            elif stmt.uri.endswith(IncludeSuffix.PROPERTIES) or (
                includes_validated and stmt.uri.endswith(IncludeSuffix.XML)
            ):
                continue
            raise BoundedPolicyRefusal("bounded execution refuses unresolved include side effects")
    return executes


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
    from datamimic_ce.engine.dsl.parsers.input.resource import read_resource_bytes

    if not setup_level or not admits_python_library(language, target=target, script=script):
        raise BoundedPolicyRefusal(
            "Bounded execution admits <execute> only as a setup-level Python library without target or script", path
        )
    if uri is not None:
        try:
            raw = str(read_resource_bytes(descriptor_dir / uri), "utf-8")
        except (FileNotFoundError, UnicodeDecodeError):
            return  # the runtime reports the missing or unreadable script itself
        except ValueError as error:  # the contained reader refuses paths outside the private workspace
            raise BoundedPolicyRefusal("Python library uri must name a file inside the workspace", path) from error
    else:
        raw = inline or ""
    # Check exactly what ExecuteTask will run: it normalizes file and inline code alike.
    refusal = python_library_refusal(ExecuteStatement.normalize_python_source(raw), seeded=seeded)
    if refusal is not None:
        script_file = None
        if uri is not None:
            p: PurePosixPath = PurePosixPath(uri)
            script_file = p.name if PurePosixPath.is_absolute(p) or os.pardir in p.parts else uri
        raise BoundedPolicyRefusal(
            refusal.message(),
            path,
            script_file=script_file,
            script_line=refusal.line,
            remediation=refusal.remediation(),
        )


def _check_included_policy(
    node: etree._Element,
    document: etree._Element,
    uri: str | None,
    descriptor_dir: Path,
    seeded: bool,
    allow_side_effects: bool,
) -> tuple[str, ...]:
    from datamimic_ce.engine.dsl.api import BoundedExecutionStrategy, get_element_definition

    tag = node.tag
    if not isinstance(tag, str):
        raise BoundedPolicyRefusal("Included descriptor element must have a text tag")
    # The root has no step uri; a setup-level refusal still names its statement, so the transport does not
    # replace it with the descriptor path. Every other root refusal keeps the previous fallback.
    where: tuple[str, ...] = ()
    if uri is not None:
        where = ("include", uri, tag)
    elif tag == EL_EXECUTE:
        where = (tag,)
    definition = get_element_definition(tag)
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
                descriptor_dir=descriptor_dir,
                seeded=seeded,
                path=where,
            )
    elif definition is None or definition.bounded_execution_profile.strategy is BoundedExecutionStrategy.UNSUPPORTED:
        raise BoundedPolicyRefusal("Included descriptor has no proven bounded execution policy", where)
    return where


def _read_bounded_steps(
    path: Path, allow_side_effects: bool
) -> tuple[etree._Element, dict[etree._Element, IncludedStep] | None]:
    from datamimic_ce.engine.dsl.parsers.input.xml import parse_xml_file

    root = parse_xml_file(path)
    # Without steps the engine resolves properties includes itself and reports a missing file as a typed error.
    if all(PurePosixPath(site.uri).suffix != IncludeSuffix.XML for site in include_sites(root)):
        return root, None
    try:
        return root, literal_include_graph(root, path, defer_dynamic=allow_side_effects)
    except (BoundedPolicyRefusal, IncludeError):
        raise
    except InvalidIncludedXml as error:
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
        raise BoundedPolicyRefusal("An included file is missing or lies outside the workspace") from error


def _validate_bounded_includes(
    path: Path, *, allow_side_effects: bool
) -> tuple[set[str], tuple[MemstoreProducer, ...] | None, bool]:
    """Check the literal dependency graph and collect run-wide memstore and createTable discovery facts."""
    root, graph = _read_bounded_steps(path, allow_side_effects)
    if graph is None:
        return set(), None, False
    documents = (root, *(step.root for step in graph.values()))
    seeded = root.get("rngSeed") is not None
    products: dict[str, tuple[str | None, str]] = {}
    memstores = {node.get("id", "") for document in documents for node in document.iter("memstore")} - {""}
    producers: list[MemstoreProducer] = []

    def record_product(
        node: etree._Element, uri: str | None, lineage: tuple[str, ...], where: tuple[str, ...]
    ) -> tuple[str, ...]:
        name = node.get("name")
        identity = (uri, node.getroottree().getpath(node))
        if name is None or EXPRESSION_START in name or (name in products and products[name] != identity):
            raise BoundedPolicyRefusal("Included products require distinct capture identities", where)
        products[name] = identity
        lineage = (*lineage, name)
        # Run-wide producer facts: one statement tree alone cannot see what another step writes.
        entity = resolve_memstore_entity(node.get("targetEntity"), name)
        for source_id in sorted(
            memstores.intersection(plain_target_names(parse_consumer(node.get("target"))).values())
        ):
            producers.append(
                MemstoreProducer(
                    source_id=source_id, entity=entity, product=capture_product_name(NAME_SEPARATOR.join(lineage))
                )
            )
        return lineage

    def check(node: etree._Element, document: etree._Element, lineage: tuple[str, ...], uri: str | None) -> None:
        if node.tag == EL_INCLUDE:
            return  # the graph walk already checked every include
        where = _check_included_policy(node, document, uri, path.parent, seeded, allow_side_effects)
        if node.tag in GENERATE_TAGS:
            lineage = record_product(node, uri, lineage, where)
        for child in node:
            check(child, document, lineage, uri)

    check(root, root, (), None)
    for step in graph.values():
        check(step.root, step.root, (), step.uri)
    step_creates_table = any(
        node.get("createTable") is not None for step in graph.values() for node in step.root.iter(EL_GENERATE)
    )
    return memstores, tuple(producers), step_creates_table


def _sqlite_proof_databases(
    root: SetupStatement,
    descriptor_dir: Path,
    workspace_root: Path,
    environment_properties: dict[str, str] | None,
    profile_loader: ConnectionProfileLoader | None,
    inherited_sqlite: dict[str, dict[str, Path]],
) -> dict[Path, str]:
    """Assign one fresh database to each SQLite file a createTable producer owns."""
    from datamimic_ce.engine.dsl.parsers.input.properties import parse_properties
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
            elif isinstance(stmt, GenerateStatement) and stmt.export_declaration.create_table:
                owned.update(bindings[client] for client in stmt.target_client_ids & bindings.keys())

            if not isinstance(stmt, IncludeStatement):
                continue
            uri = stmt.uri
            dependency = descriptor_dir / uri
            if uri.endswith(IncludeSuffix.PROPERTIES):
                properties.update(parse_properties(dependency))
            elif uri.endswith(IncludeSuffix.XML):
                with descriptor_scope(uri):
                    step = DescriptorParser.parse(
                        dependency,
                        properties,
                        runtime_environment(),
                        profile_loader=profile_loader or load_connection_profile,
                    )
                    inherited_sqlite[uri] = dict(bindings)
                    visit(step, properties, bindings)

    visit(root, environment_properties or {}, {})
    namespace = f".datamimic-proof-{uuid.uuid4().hex}"
    return {database: f"{namespace}/{index}" for index, database in enumerate(sorted(owned))}


# product full_name -> basename, stripped file targets, resolved setup defaults
_StrippedTargets = dict[str, tuple[str, list[FileTarget], str, str]]


@dataclass
class _CapturePlan:
    """Keep one current generation per product across the entry and all included steps."""

    max_count: int
    allow_side_effects: bool
    skipped: list[str] = field(default_factory=list, init=False)
    executed: list[str] = field(default_factory=list, init=False)
    budgets: _ProductBudgets = field(default_factory=dict, init=False)
    statements: dict[str, GenerateStatement] = field(default_factory=dict, init=False)
    generations: dict[GenerateStatement, BoundedGeneration] = field(default_factory=dict, init=False)
    _origins: dict[str, tuple[str | None, int | None]] = field(default_factory=dict, init=False)

    def register(
        self,
        stmt: GenerateStatement,
        budget: ProductBudget,
        table_clients: tuple[tuple[str, Dbms, str | None], ...],
        seen: set[str],
    ) -> None:
        name = budget.name
        origin = (get_descriptor_name(), stmt.source_line)
        if name in seen or self._origins.get(name, origin) != origin:
            raise BoundedPolicyRefusal("Included products require distinct canonical capture identities")
        seen.add(name)
        self._origins[name] = origin
        self.generations[stmt] = BoundedGeneration(
            limit=self.max_count, table_clients=table_clients, use_limit=budget.cap_applied
        )
        if name in self.statements:
            self.generations.pop(self.statements[name])
            # Exporter rows combine invocations. Without per-invocation observations, neither
            # requested cardinality nor source exhaustion can be attributed safely.
            budget = replace(
                budget,
                requested_per_parent=None,
                explicit_count=False,
                source_rows_per_parent=None,
                source_exhaustible=False,
                memstore_source=None,
                bounded_without_cap=False,
                cap_applied=False,
                reason="repeated include invocations have aggregated capture",
            )
        self.statements[name] = stmt
        self.budgets[name] = budget


def _product_budget(
    stmt: GenerateStatement, parent_name: str | None, max_count: int, memstore_source: MemstoreSourceBinding | None
) -> ProductBudget:
    declaration = stmt.declared_count
    requested = None
    time_series = stmt.get_time_series_config()
    output_multiplier = time_series.ticks_per_series if time_series is not None else 1
    if isinstance(declaration, int):
        requested = declaration
        count_kind = CountBoundaryKind.STATIC
        bounded_without_cap = requested <= max_count
        reason = (
            f"static count {requested} is within the per-invocation limit"
            if bounded_without_cap
            else f"static count {requested} exceeds per-invocation limit {max_count}"
        )
    elif isinstance(declaration, str):
        count_kind = CountBoundaryKind.DYNAMIC
        if stmt.source is None:
            # The expression is evaluated per invocation and the runtime guard refuses a value above
            # max_count; _check_runtime_counts compares the capture with the evaluated total.
            bounded_without_cap = True
            reason = "dynamic count was evaluated at runtime within the per-invocation limit"
        else:
            # A source may end before the evaluated count, so only the replaced count is provable.
            bounded_without_cap = False
            reason = "dynamic count was replaced by the per-invocation limit"
    elif isinstance(declaration, tuple):
        _, range_bound = declaration
        count_kind = CountBoundaryKind.RANGE
        bounded_without_cap = range_bound <= max_count
        reason = (
            f"count range has static upper bound {range_bound}"
            if bounded_without_cap
            else f"count range can exceed per-invocation limit {max_count}"
        )
    elif stmt.where is not None:
        # Only the run counts kept rows and refuses more than max_count; _check_runtime_counts compares them.
        count_kind = CountBoundaryKind.DYNAMIC
        bounded_without_cap = True
        reason = "file source rows kept by where= were counted at runtime within the per-invocation limit"
    else:
        # The run can lower this provisional cap to the measured file length. Never query a
        # live client here or infer its size from the number of captured rows.
        count_kind = CountBoundaryKind.SOURCE
        bounded_without_cap = False
        reason = (
            "runtime cardinality is not statically known; give the generate a literal count, a count "
            "expression over the rows it produces, minCount/maxCount, or a finite source"
            if stmt.source is None
            else "runtime cardinality is not statically known"
        )

    return ProductBudget(
        name=capture_product_name(stmt.full_name),
        parent_name=parent_name,
        requested_per_parent=requested,
        explicit_count=requested is not None,
        count_kind=count_kind,
        source_rows_per_parent=None,
        source_exhaustible=stmt.source_exhaustible,
        memstore_source=memstore_source,
        source_offset=stmt.offset,
        cyclic=bool(stmt.cyclic),
        output_multiplier=output_multiplier,
        bounded_without_cap=bounded_without_cap,
        cap_applied=not bounded_without_cap,
        reason=reason,
    )


def _check_executes(
    root_stmt: SetupStatement, includes_validated: bool, allow_side_effects: bool, descriptor_dir: Path | None
) -> None:
    executes = _dry_run_hazards(
        root_stmt, includes_validated=includes_validated, allow_dynamic_includes=allow_side_effects
    )
    if executes and not allow_side_effects and descriptor_dir is not None:
        # Preserve the first refusal from the original right-to-left traversal.
        direct = {id(child) for child in root_stmt.sub_statements}
        for execute in reversed(executes):
            _refuse_unbounded_execute(
                execute.type,
                target=execute.target,
                script=execute.script,
                uri=execute.uri,
                inline=execute.code,
                setup_level=id(execute) in direct,
                descriptor_dir=descriptor_dir,
                seeded=root_stmt.rng_seed is not None,
                # Without XML includes this is the first check to see the statement; name it in the refusal (#485).
                path=("execute",),
            )
    elif not allow_side_effects and executes:
        raise BoundedPolicyRefusal("bounded execution refuses execute without a descriptor directory")


def _restrict_database(
    stmt: DatabaseStatement | MongoDBStatement,
    descriptor_dir: Path | None,
    workspace_root: Path | None,
    proof_databases: Mapping[Path, str],
    sqlite_proof_clients: set[str],
) -> None:
    if isinstance(stmt, DatabaseStatement):
        proof_database = None
        if descriptor_dir is not None and stmt.model.dbms is Dbms.SQLITE and stmt.model.database is not None:
            from datamimic_ce.engine.io.api import sqlite_database_path

            private_root = workspace_root or descriptor_dir
            database = (private_root / sqlite_database_path(stmt.model.database)).resolve(strict=False)
            if not database.is_relative_to(private_root):
                raise BoundedPolicyRefusal("SQLite source resolves outside the private bounded workspace")
            proof_database = proof_databases.get(database)
        stmt.restrict_for_dry_run(proof_database)
        if proof_database is not None:
            sqlite_proof_clients.add(stmt.db_id)
        else:
            sqlite_proof_clients.discard(stmt.db_id)
    else:
        stmt.restrict_for_dry_run()
        sqlite_proof_clients.discard(stmt.mongodb_id)


def _record_file_targets(
    stmt: GenerateStatement,
    memstores: set[str],
    stripped_file_targets: _StrippedTargets,
    plan: _CapturePlan,
    root: SetupStatement,
) -> None:
    file_targets = list(classify_targets(stmt.targets, memstores).files)
    if capture_product_name(stmt.full_name) in plan.budgets and (
        file_targets or stmt.full_name in stripped_file_targets
    ):
        raise BoundedPolicyRefusal(
            "Repeated included products with file targets cannot be smoke exported from aggregated rows"
        )
    if file_targets:
        stripped_file_targets[stmt.full_name] = (
            stmt.export_declaration.file_basename,
            file_targets,
            root.default_separator or "|",
            root.default_line_separator or "\n",
        )


def _restrict_targets(
    stmt: GenerateStatement,
    nested: bool,
    bindings: SetupBindings,
    sqlite_proof_clients: set[str],
    stripped_file_targets: _StrippedTargets | None,
    plan: _CapturePlan,
    root_stmt: SetupStatement,
) -> tuple[tuple[str, Dbms, str | None], ...]:
    table_clients: tuple[tuple[str, Dbms, str | None], ...] = ()
    # Check the full target list and keep the DDL plan even for private SQLite writes.
    if stmt.export_declaration.create_table:
        stmt.validate_create_table(
            nested=nested,
            rdbms_clients=tuple((client, dbms) for client, (dbms, _) in bindings.relational.items()),
        )
        table_clients = tuple(
            (client, *bindings.relational[client])
            for client in sorted(stmt.target_client_ids & bindings.relational.keys())
        )
    stmt.validate_delete(source_is_database=stmt.source in bindings.relational or stmt.source in bindings.mongo)
    if stripped_file_targets is not None:
        _record_file_targets(stmt, bindings.memstores, stripped_file_targets, plan, root_stmt)
    kept_targets = {raw for raw, name in plain_target_names(stmt.targets).items() if name in bindings.memstores}
    if sqlite_proof_clients:
        for target in stmt.targets:
            client, _ = resolve_target_client(target)
            if client in sqlite_proof_clients:
                kept_targets.add(target)
    stmt.restrict_targets(kept_targets)
    return table_clients


def _walk_statements(
    stmt: CompositeStatement,
    parent_name: str | None,
    plan: _CapturePlan,
) -> Iterator[tuple[Statement, str | None]]:
    dropped: list[Statement] = []
    for sub in stmt.sub_statements:
        if isinstance(sub, GenerateStatement) and sub.is_statement_operation:
            sub.validate_statement_operation(nested=parent_name is not None)
            if plan.allow_side_effects:
                plan.executed.append(sub.name)
            else:
                dropped.append(sub)
                plan.skipped.append(sub.name)
            continue
        yield sub, parent_name
        parent = capture_product_name(sub.full_name) if isinstance(sub, GenerateStatement) else parent_name
        if isinstance(sub, CompositeStatement):
            yield from _walk_statements(sub, parent, plan)
    if dropped:
        stmt.omit_children(dropped)


def neutralize_for_dry_run(
    root_stmt: SetupStatement,
    *,
    plan: _CapturePlan,
    stripped_file_targets: _StrippedTargets | None = None,
    descriptor_dir: Path | None = None,
    workspace_root: Path | None = None,
    includes_validated: bool = False,
    included_memstores: set[str] | None = None,
    graph_producers: tuple[MemstoreProducer, ...] | None = None,
    clients: SetupBindings | None = None,
    sqlite_proof_databases: Mapping[Path, str] | None = None,
    inherited_sqlite: Mapping[str, dict[str, Path]] | None = None,
) -> None:
    """Cap counts and isolate targets. Runtime runs bounded captures in one process.
    A source-free clear or drop is checked for its shape (I928, as at runtime) and then skipped: bounded execution
    must neither run it nor invent a row count for it. Its name goes to ``skipped_operations`` for the report.
    With side effects allowed it stays as written and its name goes to ``executed_operations``.
    When a collector dict is given, the FILE targets removed from each product are
    recorded so smoke_export can replay the captured rows through them afterwards."""
    _check_executes(root_stmt, includes_validated, plan.allow_side_effects, descriptor_dir)
    # Database clients persist across steps. Memstores come from this setup and the include graph.
    bindings = SetupBindings() if clients is None else SetupBindings(relational=clients.relational, mongo=clients.mongo)
    bindings.collect(root_stmt)
    memstores = bindings.memstores
    memstores.update(included_memstores or ())
    memstore_producers = graph_producers if graph_producers is not None else _memstore_producers(root_stmt, memstores)
    proof_databases = sqlite_proof_databases or {}
    sqlite_proof_clients = {
        client
        for client, database in (inherited_sqlite or {}).get(get_descriptor_name() or "", {}).items()
        if database in proof_databases
    }

    seen_product_names: set[str] = set()
    unresolved_includes = bool(included_memstores) and graph_producers is None

    for stmt, parent_name in _walk_statements(root_stmt, None, plan):
        if not plan.allow_side_effects and isinstance(stmt, DatabaseStatement | MongoDBStatement):
            _restrict_database(stmt, descriptor_dir, workspace_root, proof_databases, sqlite_proof_clients)
        elif isinstance(stmt, GenerateStatement):
            table_clients: tuple[tuple[str, Dbms, str | None], ...] = ()
            if not plan.allow_side_effects:
                table_clients = _restrict_targets(
                    stmt,
                    parent_name is not None,
                    bindings,
                    sqlite_proof_clients,
                    stripped_file_targets,
                    plan,
                    root_stmt,
                )
            memstore_source = _memstore_source_binding(
                stmt,
                memstore_ids=memstores,
                producers=memstore_producers,
                unresolved_includes=unresolved_includes,
            )

            budget = _product_budget(stmt, parent_name, plan.max_count, memstore_source)
            plan.register(stmt, budget, table_clients, seen_product_names)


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
        if (type(current).__module__, type(current).__qualname__) == ("bson.objectid", "ObjectId"):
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
    plan: _CapturePlan,
    captured: CapturedRows,
) -> None:
    """A bound without a requested count (where=, a count expression, a range) proves a complete capture only when
    the capture holds every row that the run resolved: a non-cyclic variable source or a generator that ends early
    stops the rows without an error (GenerateWorker). A requested count is compared in _capture_evidence."""
    for name, stmt in plan.statements.items():
        budget = plan.budgets[name]
        observed = len(captured[name]) if name in captured else 0
        generation = plan.generations[stmt]
        # Repeated includes have an aggregate capture and no attributable invocation budget.
        # A filtered count is an execution result. It cannot certify an explicit request
        # that ran short as a complete physical traversal (scenario 22).
        rows = generation.file_rows if stmt.where is None else None
        if rows is not None and (budget.cap_applied or budget.bounded_without_cap):
            budget = replace(budget, source_rows_per_parent=rows)
            if budget.count_kind is CountBoundaryKind.SOURCE:
                capped = rows > generation.limit
                budget = replace(
                    budget,
                    requested_per_parent=rows,
                    bounded_without_cap=not capped,
                    cap_applied=capped,
                    reason=(
                        f"file source has {rows} rows, above limit {generation.limit}"
                        if capped
                        else f"file source has {rows} rows at runtime"
                    ),
                )
            plan.budgets[name] = budget
        if generation.nested_list_ended_early:
            # Every row is there, but a list in a row is short: neither a bound nor an exhausted source proves it.
            plan.budgets[name] = replace(
                budget, bounded_without_cap=False, source_exhaustible=False, reason=_NESTED_LIST_UNDERRUN_REASON
            )
        elif (
            budget.bounded_without_cap and budget.requested_per_parent is None and observed != generation.resolved_rows
        ):
            plan.budgets[name] = replace(budget, bounded_without_cap=False, reason=_UNDERRUN_REASON)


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
        entity = stmt.export_declaration.memstore_entity
        # Only the first memstore target of a product receives its rows; a store that never got them is not a change.
        held = {
            store: rows
            for store in sorted(plain_target_names(stmt.targets).values())
            if (rows := memstore_rows(store, entity)) is not None
        }
        if held and captured.get(name, []) not in held.values():
            store = next(iter(held))
            budgets[name] = replace(
                budgets[name],
                bounded_without_cap=False,
                source_exhaustible=False,
                reason=f"a script changed memstore '{store}': it does not hold the captured rows of entity '{entity}'",
            )


def _stopped_capture(
    capture: dict[str, list[object]] | None,
    plan: _CapturePlan,
) -> WorkerSuccess | None:
    """The products a run completed before a failed <assert>. The engine captures an outermost generate only when
    it completes, so no product is partial. None means the products do not validate (an unsupported value or
    inconsistent provenance): Build then keeps nothing, reports the capture failure and evaluates no check."""
    try:
        rows = validated_capture_rows(_project_capture_object_ids(capture or {}))
        _check_runtime_counts(plan, rows)
        return validated_worker_success(
            WorkerSuccess(
                rows,
                tuple(sorted((plan.budgets[name] for name in rows), key=lambda budget: budget.name)),
                (),
                SmokeExportCapture.not_requested(),
            ),
            max_count=plan.max_count,
        )
    except (KeyError, TypeError, ValueError):
        return None


def _run_engine_capture(
    path: Path,
    max_count: int,
    allow_side_effects: bool,
    smoke_export: bool,
    *,
    profile_loader: ConnectionProfileLoader | None = None,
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

        plan = _CapturePlan(max_count, allow_side_effects=allow_side_effects)
        budgets = plan.budgets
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
                plan=plan,
                stripped_file_targets=stripped,
                descriptor_dir=path.parent,
                workspace_root=workspace_root,
                includes_validated=True,
                included_memstores=included_memstores,
                graph_producers=graph_producers,
                clients=SetupBindings(),
                sqlite_proof_databases=sqlite_proof_databases,
                inherited_sqlite=inherited_sqlite,
            )

            def transform_root(root: SetupStatement) -> None:
                if not allow_side_effects:
                    root_creates_table = any(
                        stmt.export_declaration.create_table for stmt in iter_generate_statements(root)
                    )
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
                    bounded_generations=plan.generations,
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
            _check_runtime_counts(plan, raw_capture)
            _check_memstore_rows(
                budgets, plan.statements, capture if capture is not None else {}, session.memstore_rows
            )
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
                skipped_operations=tuple(plan.skipped),
                executed_operations=tuple(plan.executed),
                planned_tables=tuple(
                    table for stmt in plan.statements.values() for table in plan.generations[stmt].planned_tables
                ),
            )
        except Exception as err:
            transport_error = err
        if transport_error is not None:
            # Normalize after leaving `except`: the caught error cannot become the new context;
            # `raise ... from` supplies only the typed cause.
            if is_user_error(transport_error):
                from datamimic_ce.engine.io.api import normalize_error_cause_for_transport

                normalize_error_cause_for_transport(transport_error)
            failure = transport_error
            stopped_capture = (
                _stopped_capture(session.capture_test_result(), plan)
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
                fix_hint=(failure.remediation if isinstance(failure, BoundedPolicyRefusal) else None)
                or _runtime_hint(exception_hint_chain(failure)),
                error=error_chain(failure) if isinstance(failure, UserErrorBase | DomainError) else (),
                policy_refusal=isinstance(failure, BoundedPolicyRefusal),
                policy_path=failure.path if isinstance(failure, BoundedPolicyRefusal) else (),
                script_file=failure.script_file if isinstance(failure, BoundedPolicyRefusal) else None,
                script_line=failure.script_line if isinstance(failure, BoundedPolicyRefusal) else None,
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
    available = budget.source_rows_per_parent * parent_observed if budget.source_rows_per_parent is not None else None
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
    available = available_per_parent * parent_observed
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
        return _unknown_from(base, "cyclic memstore reads do not provide finite exhaustion evidence")
    if not budget.source_exhaustible:
        # A complete replacement sample proves its count, never full traversal of its producer.
        return base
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
