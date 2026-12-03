# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Use the normal CE parser for in-memory descriptor hard validation."""

import csv
import re
from contextlib import nullcontext, suppress
from hashlib import sha256
from io import StringIO
from pathlib import Path, PurePosixPath
from typing import Literal

from lxml import etree

from datamimic_ce.authoring.adapters.dryrun import (
    _BoundedPolicyRefusal,
    _IncludeBudgetExceeded,
    _InvalidIncludedXml,
    literal_include_graph,
)
from datamimic_ce.authoring.adapters.linter import _run_rules, project_root
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext, file_target_check
from datamimic_ce.authoring.adapters.xml_loader import load_source
from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic
from datamimic_ce.authoring.domain.diagnostics import (
    AuthoringRuleId,
    AuthoringSystemDiagnosticCode,
    Diagnostic,
    DiagnosticLocation,
    DiagnosticPhase,
    diagnostic_location,
)
from datamimic_ce.authoring.domain.requests import IncludedDescriptor, IncludeGraphResult, LintResult
from datamimic_ce.authoring.domain.rule_catalog import authoring_rule_definition
from datamimic_ce.authoring.domain.xml_diagnostics import Diagnostic as InternalDiagnostic
from datamimic_ce.engine.dsl.api import (
    EL_DATABASE,
    EL_MONGODB,
    EL_SETUP,
    DescriptorParser,
    DTDForbiddenError,
    parse_properties,
    parse_xml_source,
    resource_reader_scope,
)
from datamimic_ce.engine.dsl.parsers.base.client_config import ConnectionProfileLoader
from datamimic_ce.errors import (
    ATTRIBUTE_ESCAPE,
    file_target_scope,
    outside_target_project_error,
    source_leaves_project,
    source_outside_reason,
)
from datamimic_ce.errors.base import (
    MissingIncludeError,
    ParserValidationError,
    SourceOutsideProjectError,
    UserErrorBase,
)
from datamimic_ce.errors.codes import IssueCode

# The parser reason may quote the descriptor, so the remediation names the two usual causes instead.
_NOT_WELL_FORMED = "Descriptor is not well-formed XML."
_ESCAPE_HINT = (
    f"{ATTRIBUTE_ESCAPE}; or turn the comparison around (b >= a). Close every element and quote every attribute."
)


class CeDescriptorValidator:
    def __init__(
        self,
        workspace_context: AuthoringWorkspaceContext,
        *,
        profile_loader: ConnectionProfileLoader,
        properties: dict[str, str] | dict[str, object] | None = None,
        runtime_environment: Literal["development", "production"] = "production",
    ) -> None:
        self._workspace_context = workspace_context
        self._profile_loader = profile_loader
        self._properties = properties
        self._runtime_environment = runtime_environment

    def validate(
        self, xml: str, *, descriptor_path: PurePosixPath | None = None, side_effect_run: bool = False
    ) -> LintResult:
        logical_path = descriptor_path or self._workspace_context.descriptor_path
        if logical_path != self._workspace_context.descriptor_path:
            return _rejected(logical_path, "Descriptor path does not match the bound workspace path.")
        try:
            physical_path = self._workspace_context.resolve_descriptor_path(logical_path)
            with (
                resource_reader_scope(self._workspace_context.read_resource_bytes),
                file_target_scope(
                    file_target_check(self._workspace_context.root, physical_path.parent, follow_links=False)
                )
                if side_effect_run
                else nullcontext(),
            ):
                self._refuse_oversized_includes(xml, physical_path)
                DescriptorParser.parse_xml(
                    xml,
                    physical_path,
                    self._properties,
                    self._runtime_environment,
                    profile_loader=self._profile_loader,
                    logical_descriptor_path=logical_path.as_posix(),
                )
        except UserErrorBase as error:
            prefix: tuple[str | int, ...] = ("descriptor", logical_path.as_posix())
            # I610 without a line is a forbidden DTD, not a syntax error, so the escape hint does not apply.
            if (
                error.issue_code is IssueCode.PARSER_DESCRIPTOR_INVALID_XML
                and error.location is not None
                and error.location.line is not None
            ):
                return _not_well_formed((*prefix, "line", error.location.line), diagnostic_location(error.location))
            if error.location is not None:
                prefix += (error.location.element_tag,)
                if error.location.line is not None:
                    prefix += ("line", error.location.line)
                if error.location.attribute is not None:
                    prefix += ("attribute", error.location.attribute)
            if side_effect_run and isinstance(error, SourceOutsideProjectError) and error.build_reason is not None:
                return LintResult(
                    ok=False,
                    diagnostics=(
                        Diagnostic.from_issue(
                            IssueCode.PARSER_VALIDATION_FAILED,
                            phase=DiagnosticPhase.XML,
                            message=error.build_reason,
                            path=prefix,
                            location=diagnostic_location(error.location),
                            remediation=error.build_remediation,
                        ),
                    ),
                )
            if isinstance(error, ParserValidationError) and error.validation_errors:
                projected_location = diagnostic_location(error.location)
                rules = _rule_diagnostics(parse_xml_source(xml), physical_path, logical_path)
                diagnostics = []
                for detail in error.validation_errors:
                    location = detail.get("loc", ())
                    if not isinstance(location, tuple | list) or not all(
                        isinstance(part, str | int) for part in location
                    ):
                        raise TypeError("parser validation location must contain only strings or integers") from error
                    # XML namespace URIs are values, while the local name identifies the attribute.
                    attribute = location[0] if len(location) == 1 else None
                    if isinstance(attribute, str):
                        attribute = re.sub(r"^\{.*\}", "", attribute)
                        location = (attribute,)
                    # #869: a declared file target that leaves the project keeps its reason and its full location,
                    # even when the runtime model rejects the value first (backslashes and '..' in exportUri). The
                    # generic parser message cannot carry either, and may echo a host path.
                    outside_target = _outside_target_diagnostic(
                        error, attribute, prefix, logical_path, xml, self._workspace_context
                    )
                    if outside_target is not None:
                        diagnostics.append(outside_target)
                        continue
                    if (
                        "type" in detail
                        and detail["type"] in ("extra_forbidden", "missing")
                        and isinstance(attribute, str)
                        and projected_location is not None
                        and projected_location.line is not None
                        and any(
                            item.code is error.issue_code
                            and item.location is not None
                            and item.location.file == projected_location.file
                            and item.location.element == projected_location.element
                            and item.location.line == projected_location.line
                            and item.location.attribute == attribute
                            for item in rules
                        )
                    ):
                        continue  # The lint rule already reports this exact attribute error.
                    diagnostics.append(
                        _diagnostic(
                            "Descriptor field failed parser validation.",
                            path=prefix + tuple(location),
                            issue_code=error.issue_code,
                            location=projected_location,
                        )
                    )
                # The parser message may echo resolved (possibly secret) values; the static rule
                # projection names the violated rule and the exact element, so its errors come first.
                errors = tuple(item for item in rules if item.severity == "error")
                rest = tuple(item for item in rules if item.severity != "error")
                return LintResult(ok=False, diagnostics=(*errors, *diagnostics, *rest))
            # The parser message may echo values, so a refusal that names no attribute (a mistyped element) gets the
            # static rules that do name it. A forbidden DTD has no tree to check.
            tree, _ = load_source(xml)
            rules = () if tree is None else _rule_diagnostics(tree, physical_path, logical_path)
            errors = tuple(item for item in rules if item.severity == "error")
            refusal = _diagnostic(
                "Descriptor failed parser validation.",
                path=prefix,
                issue_code=error.issue_code,
                location=diagnostic_location(error.location),
            )
            names_attribute = error.location is not None and error.location.attribute is not None
            return LintResult(ok=False, diagnostics=(refusal, *errors) if names_attribute else (*errors, refusal))
        except etree.XMLSyntaxError as error:
            return _not_well_formed(
                ("descriptor", logical_path.as_posix(), "line", error.position[0]),
                DiagnosticLocation(file=str(logical_path), line=error.position[0], column=error.position[1]),
            )
        except _IncludeBudgetExceeded as refusal:
            return LintResult(ok=False, diagnostics=_graph_refused(logical_path, str(refusal)).diagnostics)
        except (ValueError, OSError):
            # Parser/resource errors may contain credentials and physical host paths.
            return _rejected(logical_path, "Descriptor or its workspace resources failed validation.")
        root = parse_xml_source(xml)
        steps, complete = self._entry_project(root, physical_path)
        with resource_reader_scope(self._workspace_context.read_resource_bytes):
            _resolve_project_targets(root, steps, physical_path.parent)
        project = (root, *steps.values()) if steps else ()
        # #694: a declared delimiter that makes every row one column is visible in the file, not in the XML.
        # The entry and each literal included step are checked; source paths resolve against the project root.
        separator_candidates = _csv_separator_diagnostics(
            root, physical_path, logical_path, self._workspace_context
        ) + tuple(
            finding
            for uri, step in steps.items()
            for separator in _effective_default_separators(root, steps, uri)
            for finding in _csv_separator_diagnostics(
                step,
                physical_path,
                PurePosixPath(uri),
                self._workspace_context,
                default_separator=separator,
            )
        )
        # A source-level separator can yield the same finding under multiple inherited defaults.
        # Line numbers alone do not identify an element: several sources can share one line.
        separator_findings = tuple(
            {(item.path[1], position, item.message): item for position, item in separator_candidates}.values()
        )
        findings = (
            *_rule_diagnostics(root, physical_path, logical_path, project=project, declarations_complete=complete),
            *separator_findings,
        )
        return LintResult(ok=not any(item.severity == "error" for item in findings), diagnostics=findings)

    def _refuse_oversized_includes(self, xml: str, physical_path: Path) -> None:
        """The parser decodes literal ``.properties`` includes eagerly, so the byte budget has to hold before it
        runs. Every other graph problem (missing file, non-literal uri, cycle) is left to the parser and Build."""
        try:
            literal_include_graph(parse_xml_source(xml), physical_path)
        except _IncludeBudgetExceeded:
            raise
        except (etree.XMLSyntaxError, ValueError, OSError):
            return

    def _entry_project(self, root: etree._Element, physical_path: Path) -> tuple[dict[str, etree._Element], bool]:
        """The entry's literal steps by uri, so the entry sees what a step declares; empty for a single file. An
        unreadable graph leaves its declarations unknown, so the entry's lint does not pre-empt the graph refusal
        that Build and dry-run report."""
        try:
            with resource_reader_scope(self._workspace_context.read_resource_bytes):
                graph = literal_include_graph(root, physical_path)
            steps = {
                uri: parse_xml_source(str(data, "utf-8")) for uri, data in graph if PurePosixPath(uri).suffix == ".xml"
            }
        except (etree.XMLSyntaxError, ValueError, OSError):
            return {}, False
        return steps, True

    def include_graph(self, xml: str, *, collect: bool = False) -> IncludeGraphResult:
        """The ``.xml`` steps of the entry's literal include graph, read through the contained workspace reader
        with the same rules the bounded run applies."""
        logical_path = self._workspace_context.descriptor_path
        chains: list[tuple[str, ...]] = []
        failures: list[Exception] = []
        try:
            physical_path = self._workspace_context.resolve_descriptor_path(logical_path)
            with resource_reader_scope(self._workspace_context.read_resource_bytes):
                graph = literal_include_graph(
                    parse_xml_source(xml),
                    physical_path,
                    logical_entry=str(logical_path),
                    chains=chains,
                    collect_failure=failures.append if collect else None,
                )
        except (
            _BoundedPolicyRefusal,
            _InvalidIncludedXml,
            MissingIncludeError,
            etree.XMLSyntaxError,
            ValueError,
            OSError,
        ) as error:
            if collect and isinstance(error, (etree.XMLSyntaxError, DTDForbiddenError)):
                return IncludeGraphResult(ok=False)  # Entry lint already reports malformed XML.
            return self._include_refusal(logical_path, error)
        graph_findings = tuple(
            diagnostic for error in failures for diagnostic in self._include_refusal(logical_path, error).diagnostics
        )
        steps: list[tuple[str, str, str]] = []
        for uri, data in graph:
            if PurePosixPath(uri).suffix == ".xml":
                try:
                    steps.append((uri, str(data, "utf-8"), sha256(data).hexdigest()))
                except UnicodeDecodeError:
                    return _graph_refused(logical_path, "An included step is not UTF-8 encoded.")
        entry_root = parse_xml_source(xml)
        roots = [parse_xml_source(text) for _, text, _ in steps]
        with resource_reader_scope(self._workspace_context.read_resource_bytes):
            changed = _resolve_project_targets(
                entry_root, {uri: root for (uri, _, _), root in zip(steps, roots, strict=True)}, physical_path.parent
            )
        descriptors = [
            IncludedDescriptor(uri=uri, xml=_analysis_xml(root, text, changed), sha256=digest)
            for (uri, text, digest), root in zip(steps, roots, strict=True)
        ]
        # Bindings and sinks resolve against the entry, and a step's clients end with that step; refusing them
        # here keeps a step-declared client from surfacing first as an undeclared id in another step.
        refusals = []
        for step, root, chain in zip(descriptors, roots, chains, strict=True):
            for element in root:
                if isinstance(element.tag, str) and element.tag in (EL_DATABASE, EL_MONGODB):
                    refusals.append(
                        catalog_diagnostic(
                            AuthoringRuleId.INCLUDE,
                            "Clients belong to the entry descriptor, not to an included step.",
                            phase=DiagnosticPhase.POLICY,
                            path=(
                                "include",
                                step.uri,
                                element.tag,
                                *(("line", element.sourceline) if element.sourceline is not None else ()),
                            ),
                            location=DiagnosticLocation(
                                file=step.uri,
                                line=element.sourceline,
                                element=element.tag,
                                include_chain=(str(logical_path), *chain),
                            ),
                        )
                    )
        if refusals and not collect:
            return IncludeGraphResult(ok=False, diagnostics=tuple(refusals))
        project = (entry_root, *roots)
        findings = [*graph_findings, *refusals]
        for step, root, chain in zip(descriptors, roots, chains, strict=True):
            findings.extend(
                _rule_diagnostics(
                    root,
                    physical_path,
                    logical_path,
                    project=project,
                    prefix=("include", step.uri),
                    step_uri=step.uri,
                    include_chain=(str(logical_path), *chain),
                    declarations_complete=not failures,
                )
            )
        return IncludeGraphResult(
            ok=not any(item.severity == "error" for item in findings),
            descriptors=tuple(descriptors),
            diagnostics=tuple(findings),
            entry_xml=None if failures else _analysis_xml(entry_root, xml, changed),
        )

    @staticmethod
    def _include_refusal(logical_path: PurePosixPath, error: Exception) -> IncludeGraphResult:
        if isinstance(error, _BoundedPolicyRefusal):
            refusal = error
            return _graph_refused(
                logical_path,
                str(refusal),
                refusal.remediation,
                location=diagnostic_location(refusal.location),
            )
        if isinstance(error, _InvalidIncludedXml):
            syntax = error.position[0] is not None
            return _graph_refused(
                logical_path,
                "An included step is not well-formed XML." if syntax else "An included step declares a DTD.",
                _ESCAPE_HINT if syntax else "Remove the DOCTYPE declaration from the included step.",
                issue_code=IssueCode.PARSER_DESCRIPTOR_INVALID_XML,
                location=DiagnosticLocation(
                    file=error.chain[-1],
                    line=error.position[0],
                    column=error.position[1],
                    element="setup",
                    include_chain=(str(logical_path), *error.chain[:-1]),
                ),
            )
        if isinstance(error, MissingIncludeError):
            return _graph_refused(
                logical_path,
                "An included file is missing.",
                issue_code=IssueCode.INCLUDE_FILE_NOT_FOUND,
                location=diagnostic_location(error.location),
            )
        if isinstance(error, UnicodeDecodeError):
            return _graph_refused(logical_path, "An included step is not UTF-8 encoded.")
        if isinstance(error, etree.XMLSyntaxError):
            return _graph_refused(
                logical_path,
                "An included step is not well-formed XML.",
                _ESCAPE_HINT,
                issue_code=IssueCode.PARSER_DESCRIPTOR_INVALID_XML,
            )
        return _graph_refused(logical_path, "An included file is missing or lies outside the workspace.")


def _rule_diagnostics(
    root: etree._Element,
    physical_path: Path,
    logical_path: PurePosixPath,
    *,
    project: tuple[etree._Element, ...] = (),
    declarations_complete: bool = True,
    prefix: tuple[str, ...] | None = None,
    step_uri: str | None = None,
    include_chain: tuple[str, ...] = (),
) -> tuple[Diagnostic, ...]:
    """Lint findings of one descriptor; an included step is linted with its project and reported at its uri."""
    location = prefix or ("descriptor", logical_path.as_posix())
    diagnostics = []
    for finding in _run_rules(
        root,
        base_dir=physical_path.parent,
        project=project,
        declarations_complete=declarations_complete,
        project_dir=project_root(physical_path),
        descriptor_path=step_uri if step_uri is not None else str(logical_path),
        include_chain=include_chain,
    ):
        definition = authoring_rule_definition(finding.rule)
        diagnostics.append(
            Diagnostic.from_rule(
                definition,
                phase=DiagnosticPhase.XML,
                path=(
                    *location,
                    finding.path,
                    *(("line", finding.line) if finding.line is not None else ()),
                ),
                location=_project_rule_location(finding, step_uri, logical_path, include_chain),
                allowed_names=finding.allowed_names,
                severity=finding.severity,
                names_only_fix=finding.names_only_fix,
            )
        )
    return tuple(diagnostics)


# exportUri is the only DSL attribute that declares a file write. `uri` names an included step or a read-only
# library, and `directory` is a read resource; those must keep their own diagnostics.
_FILE_TARGET_ATTRIBUTES = frozenset({"exportUri", "export_uri"})


def _outside_target_diagnostic(
    error: ParserValidationError,
    attribute: str | None,
    prefix: tuple[str | int, ...],
    logical_path: PurePosixPath,
    xml: str,
    context: AuthoringWorkspaceContext,
) -> Diagnostic | None:
    """Project a refused outside file-target value into a located I605 with a reason, without quoting host paths."""
    if attribute not in _FILE_TARGET_ATTRIBUTES or error.location is None or error.location.line is None:
        return None
    descriptor = error.location.descriptor_path or logical_path.as_posix()
    source = xml
    if descriptor != logical_path.as_posix():
        try:
            source = context.read_project_file(PurePosixPath(descriptor)).decode("utf-8")
        except (FileNotFoundError, OSError):
            return None
    try:
        tree = parse_xml_source(source)
    except Exception:
        return None
    element_tag = error.location.element_tag
    value = next(
        (
            item.attrib[attribute]
            for item in tree.iter()
            if item.sourceline == error.location.line and item.tag == element_tag and attribute in item.attrib
        ),
        None,
    )
    if value is None or source_outside_reason(value) is None:
        return None
    refusal: SourceOutsideProjectError = outside_target_project_error(
        value,
        element_tag,
        line=error.location.line,
        attribute=attribute,
        descriptor_path=descriptor,
        include_chain=error.location.include_chain,
    )
    return _diagnostic(
        refusal.build_reason or str(refusal),
        path=(*prefix, attribute),
        issue_code=IssueCode.PARSER_VALIDATION_FAILED,
        location=diagnostic_location(refusal.location),
        remediation=refusal.build_remediation
        or "Write file targets relative to the project directory, or use run-project for real outside output.",
    )


def _project_rule_location(
    finding: InternalDiagnostic,
    step_uri: str | None,
    logical_path: PurePosixPath,
    include_chain: tuple[str, ...],
) -> DiagnosticLocation:
    """Project the lint rule's own location; a directly built finding gets the same step context."""
    if finding.location is not None:
        return finding.location
    return DiagnosticLocation(
        file=step_uri if step_uri is not None else str(logical_path),
        line=finding.line,
        element=finding.element,
        attribute=finding.attribute,
        include_chain=include_chain,
    )


def _diagnostic(
    message: str,
    *,
    path: tuple[str | int, ...],
    issue_code: IssueCode | None = None,
    location: DiagnosticLocation | None = None,
    remediation: str = "Repair the indicated descriptor field or its workspace-local resource configuration.",
) -> Diagnostic:
    if issue_code is not None:
        return Diagnostic.from_issue(
            issue_code,
            phase=DiagnosticPhase.XML,
            message=message,
            path=path,
            location=location,
            remediation=remediation,
        )
    return Diagnostic(
        code=AuthoringSystemDiagnosticCode.DESCRIPTOR,
        phase=DiagnosticPhase.XML,
        message=message,
        path=path,
        location=location,
        remediation=remediation,
    )


_CSV_SAMPLE_BYTES = 8 * 1024
_CSV_SAMPLE_ROWS = 20
_CSV_SEPARATOR_CANDIDATES = ("|", ";", "\t", ",")


def _csv_rows(
    sample: str, separator: str, *, truncated: bool = False, strict: bool = True
) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    try:
        for row in csv.reader(StringIO(sample, newline=""), delimiter=separator, strict=strict):
            rows.append(tuple(row))
    except csv.Error:
        return tuple(rows) if truncated else ()
    return tuple(rows)


def _observed_csv_separator(sample: str, declared: str, *, truncated: bool = False) -> str | None:
    """The delimiter that splits the sample when the configured one yields one column on every sampled row."""
    configured = _csv_rows(sample, declared, truncated=truncated, strict=False)[:_CSV_SAMPLE_ROWS]
    if not configured or any(len(row) != 1 for row in configured):
        return None
    for candidate in _CSV_SEPARATOR_CANDIDATES:
        if candidate == declared:
            continue
        rows = _csv_rows(sample, candidate, truncated=truncated)[:_CSV_SAMPLE_ROWS]
        if len(rows) < 2 or len(rows[0]) < 2:
            continue
        width = len(rows[0])
        if all(len(row) == width for row in rows):
            return candidate
    return None


def _csv_separator_remediation(*, declared: str, observed: str, explicit_separator: bool) -> str:
    action = "Change" if explicit_separator else "Set"
    return (
        f'{action} the source separator to "{observed}", or rewrite the file with "{declared}" as its field '
        "separator. Confirm the file delimiter before changing the configuration."
    )


def _setup_default_separator(root: etree._Element) -> str | None:
    for setup in root.iter(EL_SETUP):
        configured_default = setup.get("defaultSeparator")
        if configured_default:
            return configured_default
    return None


def _effective_default_separators(entry: etree._Element, steps: dict[str, etree._Element], uri: str) -> tuple[str, ...]:
    """Collect every inherited default for a step, independent of include order."""
    found: set[str] = set()

    def visit(document: etree._Element, inherited: str, active: frozenset[str]) -> None:
        separator = _setup_default_separator(document) or inherited
        for include in document.iter("include"):
            include_uri = include.get("uri")
            if not include_uri or include_uri in active:
                continue
            step = steps.get(include_uri)
            if step is None:
                continue
            if include_uri == uri:
                found.add(_setup_default_separator(step) or separator)
            visit(step, separator, active | {include_uri})

    visit(entry, "|", frozenset())
    return tuple(sorted(found))


def _csv_separator_diagnostics(
    root: etree._Element,
    physical_path: Path,
    logical_path: PurePosixPath,
    workspace: AuthoringWorkspaceContext,
    *,
    default_separator: str | None = None,
) -> tuple[tuple[int, Diagnostic], ...]:
    """Report a configured separator that the project file itself contradicts (#694).

    The source is read through the contained workspace reader, no file value is copied into the message, and a
    one-column file stays untouched: only a consistent wider split by another common delimiter is reported.
    The finding is advisory lint (warning DM rule), not a malformed-CSV error.
    """
    project_dir = project_root(physical_path)
    if project_dir is None:
        return ()  # a standalone descriptor has no project-relative source to compare
    effective_default = default_separator or _setup_default_separator(root) or "|"
    diagnostics: list[tuple[int, Diagnostic]] = []
    for position, element in enumerate(root.iter()):
        if not isinstance(element.tag, str):
            continue
        source = element.get("source")
        if not source or not source.lower().endswith(".csv"):
            continue
        if any(marker in source for marker in ("{", "}", "__")) or source_leaves_project(source):
            continue
        declared = element.get("separator") or effective_default
        if len(declared) != 1:
            continue
        try:
            data = workspace.read_resource_bytes(project_dir / source)
            truncated = len(data) > _CSV_SAMPLE_BYTES
            sample_bytes = data[:_CSV_SAMPLE_BYTES]
            if truncated:
                # Discard the incomplete physical line, including a partial UTF-8 character.
                end = max(sample_bytes.rfind(b"\n"), sample_bytes.rfind(b"\r"))
                sample_bytes = sample_bytes[: end + 1]
            sample = sample_bytes.decode("utf-8")
        except (OSError, ValueError, UnicodeDecodeError):
            continue
        observed = _observed_csv_separator(sample, declared, truncated=truncated)
        if observed is None:
            continue
        local_name = etree.QName(element).localname
        attribute = "separator" if element.get("separator") is not None else "source"
        line = element.sourceline or 1
        diagnostics.append(
            (
                position,
                Diagnostic(
                    code=AuthoringRuleId.VALIDATION,
                    rule="DM408",
                    phase=DiagnosticPhase.XML,
                    message=(
                        f'The CSV source uses "{observed}" between fields, but separator="{declared}" reads each row '
                        "as one column."
                    ),
                    severity="warning",
                    remediation=_csv_separator_remediation(
                        declared=declared,
                        observed=observed,
                        explicit_separator=element.get("separator") is not None,
                    ),
                    path=(
                        "descriptor",
                        logical_path.as_posix(),
                        local_name,
                        "line",
                        line,
                        "attribute",
                        attribute,
                    ),
                    location=DiagnosticLocation(
                        file=str(logical_path), line=line, element=local_name, attribute=attribute
                    ),
                    actual=observed,
                ),
            )
        )
    return tuple(diagnostics)


def _not_well_formed(path: tuple[str | int, ...], location: DiagnosticLocation | None) -> LintResult:
    return LintResult(
        ok=False,
        diagnostics=(
            _diagnostic(
                _NOT_WELL_FORMED,
                path=path,
                issue_code=IssueCode.PARSER_DESCRIPTOR_INVALID_XML,
                location=location,
                remediation=_ESCAPE_HINT,
            ),
        ),
    )


# The undotted form of the runtime's whole-value rule (dispatch.retrieve_element_attributes, which is not DSL
# API); a .properties file is flat. Keep the two in step.
_PLACEHOLDER = r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}"


def _resolve_project_targets(
    entry: etree._Element, steps: dict[str, etree._Element], base_dir: Path
) -> set[etree._Element]:
    """Substitute whole-value ``{name}`` placeholders in ``target`` attributes in place, in the order the runtime
    parses them: a literal ``.properties`` include applies to the siblings after it and their subtrees, and a step
    starts from the properties its include saw. An undefined name stays as written. A step's own ``.properties``
    include is resolved by the runtime against the step's directory, which analysis does not follow, so the
    placeholders after it stay as written and are rejected rather than proved against the wrong values. Returns
    the documents that changed."""
    changed: set[etree._Element] = set()

    def walk(
        element: etree._Element, inherited: dict[str, str], document: etree._Element, in_step: bool, known: bool
    ) -> None:
        properties = dict(inherited)
        for child in element:
            if not isinstance(child.tag, str):
                continue
            uri = child.get("uri", "")
            if child.tag == "include":
                if PurePosixPath(uri).suffix == ".properties" and not any(m in uri for m in "{\\:"):
                    if in_step:
                        known = False
                    else:
                        with suppress(OSError, ValueError):  # an unreadable file adds nothing: the parser reports it
                            properties.update(parse_properties(base_dir / uri))
                elif uri in steps:
                    walk(steps[uri], properties, steps[uri], True, known)
                continue
            target = child.get("target")
            placeholder = re.fullmatch(_PLACEHOLDER, target) if target else None
            if known and placeholder is not None and placeholder[1] in properties:
                child.attrib["target"] = properties[placeholder[1]]
                changed.add(document)
            walk(child, properties, document, in_step, known)

    walk(entry, {}, entry, False, True)
    return changed


def _analysis_xml(root: etree._Element, xml: str, changed: set[etree._Element]) -> str:
    """The document as analysis reads it: re-serialised only when a placeholder resolved, so line numbers move
    only for a descriptor that uses one."""
    return etree.tostring(root, encoding="unicode") if root in changed else xml


def _graph_refused(
    path: PurePosixPath,
    message: str,
    remediation: str | None = None,
    *,
    location: DiagnosticLocation | None = None,
    issue_code: IssueCode | None = None,
) -> IncludeGraphResult:
    field_path = ("descriptor", str(path), "include")
    diagnostic = (
        Diagnostic.from_issue(
            issue_code,
            phase=DiagnosticPhase.XML,
            message=message,
            path=field_path,
            remediation=remediation,
            location=location,
        )
        if issue_code is not None
        else catalog_diagnostic(
            AuthoringRuleId.INCLUDE,
            message,
            phase=DiagnosticPhase.POLICY,
            path=field_path,
            remediation=remediation,
            location=location,
        )
    )
    return IncludeGraphResult(ok=False, diagnostics=(diagnostic,))


def _rejected(path: PurePosixPath, message: str) -> LintResult:
    return LintResult(ok=False, diagnostics=(_diagnostic(message, path=("descriptor", path.as_posix())),))
