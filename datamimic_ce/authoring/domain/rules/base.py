# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Rule contract for the DSL linter. Rules walk the lxml tree via LintContext and
emit Diagnostics; they never raise. The engine parse (phase 2) stays the authority."""

from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator, Mapping, Sequence
from functools import cached_property
from pathlib import Path
from typing import ClassVar

from lxml import etree

from datamimic_ce.authoring.domain.diagnostics import DiagnosticLocation
from datamimic_ce.authoring.domain.rule_catalog import RuleDefinition, RuleSeverity
from datamimic_ce.authoring.domain.rules.schema_facts import SchemaIndex
from datamimic_ce.authoring.domain.xml_diagnostics import Diagnostic
from datamimic_ce.engine.dsl.api import EL_COMMENT, EL_MEMSTORE, ConstraintViolation, inspect_constraints
from datamimic_ce.engine.dsl.targets import ExportOperation
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import DATABASE_TAGS


class LintContext:
    def __init__(
        self,
        root: etree._Element,
        schemas: SchemaIndex,
        buffered_exporter_names: frozenset[str],
        base_dir: Path | None = None,
        project: tuple[etree._Element, ...] = (),
        declarations_complete: bool = True,
        project_dir: Path | None = None,
        descriptor_path: str | None = None,
        include_chain: tuple[str, ...] = (),
        *,
        client_operations: Mapping[str, Sequence[ExportOperation]],
    ):
        self.root = root
        self.schemas = schemas
        self.buffered_exporter_names = buffered_exporter_names
        self._client_operations = client_operations
        self.base_dir = base_dir  # descriptor dir; None for inline XML without one
        # The project directory, where a source file resolves (also for a step linted alone); None outside a project.
        self.project_dir = project_dir
        # A complete project contains the entry followed by all included steps.
        self.project = project
        # False when part of the project could not be read: an id may be declared there, so none is "unknown".
        self.declarations_complete = declarations_complete
        # Logical, project-relative descriptor and its including files; lxml gives a line, never a column, for an
        # element. Build and lint therefore leave a rule finding's column null instead of inventing one.
        self.descriptor_path = descriptor_path
        self.include_chain = include_chain

    def iter(self, *tags: str) -> Iterator[etree._Element]:
        """All elements (document order); with tags, only those. Comments are never yielded."""
        for element in self.root.iter():
            if not isinstance(element.tag, str) or element.tag == EL_COMMENT:
                continue  # lxml yields XML comments/PIs with non-str tags
            if not tags or element.tag in tags:
                yield element

    @property
    def run_root(self) -> etree._Element:
        """The entry supplies the run seed and the clients visible to included steps."""
        return self.project[0] if self.project else self.root

    @cached_property
    def declared_clients(self) -> Mapping[str, Sequence[ExportOperation]]:
        """Local declarations take precedence over the entry. Sibling steps are out of scope."""
        clients: dict[str, Sequence[ExportOperation]] = {}
        roots = (self.root,) if self.run_root is self.root else (self.root, self.run_root)
        for root in roots:
            for element in root.iter(*DATABASE_TAGS):
                name = element.get("id")
                if name and name not in clients:
                    assert isinstance(element.tag, str)
                    clients[name] = self._client_operations[element.tag]
        return clients

    @cached_property
    def declared_memstores(self) -> frozenset[str]:
        """Memstores are shared across the entire include graph."""
        return frozenset(
            name for root in self.project or (self.root,) for el in root.iter(EL_MEMSTORE) if (name := el.get("id"))
        )

    @cached_property
    def constraint_failures(self) -> tuple[tuple[etree._Element, tuple[ConstraintViolation, ...]], ...]:
        """Evaluate declarations once per lint invocation and keep only failing elements."""
        rows = []
        for element in self.iter():
            schema = self.schemas.get(str(element.tag))
            if schema is not None and schema.constraints:
                failures = inspect_constraints(schema.tag, dict(element.attrib), schema.constraints)
                if failures:
                    rows.append((element, failures))
        return tuple(rows)

    def diag(
        self,
        rule: "type[Rule]",
        element: etree._Element,
        *,
        evidence: str | None = None,
        fix_context: str | None = None,
        severity: RuleSeverity | None = None,
        names_only: bool = False,
        allowed_names: tuple[str, ...] | None = None,
        attribute: str | None = None,
    ) -> Diagnostic:
        """``names_only`` marks a ``fix_context`` built from element, attribute and schema names only."""
        definition = rule.definition
        message = definition.explanation
        if evidence:
            message = f"{message} Evidence: {evidence}"
        fix_hint = definition.fix_hint
        if fix_context:
            fix_hint = f"{fix_hint} {fix_context}"
        local_name = etree.QName(element).localname
        name = element.get("name") or element.get("id")
        return Diagnostic(
            rule=definition.id,
            severity=severity or definition.severity,
            message=message,
            fix_hint=fix_hint,
            # A namespaced tag is {uri}local and the URI is a value that can carry credentials.
            element=local_name,
            path=element.getroottree().getpath(element),
            name=name,
            line=element.sourceline,
            location=DiagnosticLocation(
                file=self.descriptor_path,
                line=element.sourceline,
                element=local_name,
                attribute=attribute,
                include_chain=self.include_chain,
            ),
            docs=definition.docs,
            names_only_fix=fix_context if names_only else None,
            allowed_names=allowed_names,
            attribute=attribute,
        )


class Rule(ABC):
    definition: ClassVar[RuleDefinition]

    @abstractmethod
    def check(self, ctx: LintContext) -> Iterable[Diagnostic]: ...
