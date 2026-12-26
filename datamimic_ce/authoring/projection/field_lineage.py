# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Conservative static lineage; lexical evidence never implies runtime selection."""

import ast

from datamimic_ce.authoring.domain.field_impact import XmlExpressionSite
from datamimic_ce.authoring.domain.field_lineage import (
    FieldLineageOutcome,
    FieldLineageResult,
    LineageKind,
    LineageOrigin,
)
from datamimic_ce.authoring.domain.model_facts import Declaration, ModelFacts
from datamimic_ce.authoring.domain.model_overview import (
    SOURCE_COLUMN_KIND,
    EndpointKind,
    OverviewDiagnostic,
    OverviewLocation,
)
from datamimic_ce.authoring.domain.script_semantics import ScriptScope, attribute_path
from datamimic_ce.engine.dsl.api import ATTR_SCRIPT, EL_VARIABLE

_SCALAR_CONVERSIONS = frozenset({"int", "str", "float", "bool"})


def field_lineage(facts: ModelFacts, product: str, field_path: str, declaration_id: str | None) -> FieldLineageResult:
    evidence = facts.impact_facts
    if evidence is None or not facts.scope.lineage:
        raise ValueError("Inspection does not cover lineage.")
    origins: list[LineageOrigin] = []
    gaps: list[OverviewDiagnostic] = []
    active: set[tuple[int, str]] = set()
    MAX_DEPTH = 100
    visited: set[tuple[int, str]] = set()

    def gap(location: OverviewLocation, message: str) -> None:
        gaps.append(OverviewDiagnostic(code="unresolved_origin", location=location, message=message))

    def add(kind: LineageKind, location: OverviewLocation, **kwargs: str | None) -> None:
        origins.append(LineageOrigin(kind=kind, location=location, **kwargs))

    def upstream(item: Declaration, field: str, variable: str | None = None, *, explicit: bool = False) -> None:
        if facts.name_counts.get(item.name or "", 0) > 1:
            gap(item.location, "Repeated product prevents unique binding resolution.")
            return
        edges = [
            edge
            for edge in evidence.memstore_edges
            if edge.consumer_product == item.name and edge.variable_name == variable
        ]
        if edges:
            for edge in edges:
                add(LineageKind.MEMSTORE, edge.location, product=item.name, name=variable, source=edge.source_entity)
                candidates = [
                    p
                    for p in facts.declarations
                    if p.name == edge.source_entity and any(t.value == edge.client_id for t in p.targets)
                ]
                if len(candidates) == 1:
                    walk(candidates[0], field)
                else:
                    gap(edge.location, "Memstore producer is missing or ambiguous.")
            return
        if variable is None and item.source.kind == EndpointKind.FILE and explicit:
            add(LineageKind.FILE_SOURCE, item.location, product=item.name, name=field, source=item.source.value)
        else:
            gap(item.location, "No statically resolvable upstream source.")

    def expression(item: Declaration, site: XmlExpressionSite, field: str) -> None:
        location = OverviewLocation(file=site.file, line=site.line)
        add(LineageKind.EXPRESSION, location, product=item.name, name=site.name, expression=site.expression)
        try:
            tree = ast.parse(site.expression, mode="eval")
        except SyntaxError:
            gap(location, "Expression cannot be parsed statically.")
            return
        local_names = {
            target.id
            for node in ast.walk(tree)
            if isinstance(node, ast.comprehension)
            for target in ast.walk(node.target)
            if isinstance(target, ast.Name)
        }
        nested_attributes = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
        members = [
            node for node in ast.walk(tree) if isinstance(node, ast.Attribute) and id(node) not in nested_attributes
        ]
        bases: set[int] = set()
        calls = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
        for member in members:
            path = attribute_path(member)
            if path is None:
                gap(location, "Computed member path is unresolved.")
                continue
            base, parts = path
            bases.add(id(base))
            member_path = ".".join(parts)
            if base.id == ScriptScope.CURRENT:
                if member_path == field:
                    upstream(item, member_path, explicit=True)
                else:
                    walk(item, member_path)
            elif base.id == ScriptScope.PARENT and item.parent_declaration_index is not None:
                walk(facts.declarations[item.parent_declaration_index], member_path)
            elif base.id not in local_names:
                variable_origin(item, base.id, member_path, location)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Name)
                and id(node) not in bases
                and id(node) not in calls
                and node.id not in local_names
            ):
                variable_origin(item, node.id, field, location)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id not in _SCALAR_CONVERSIONS
            ):
                for helper in evidence.python_scripts:
                    if helper.unreadable_reason is not None:
                        continue
                    try:
                        module = ast.parse(helper.source)
                    except SyntaxError:
                        continue
                    for definition in module.body:
                        if (
                            isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef))
                            and definition.name == node.func.id
                        ):
                            add(
                                LineageKind.PYTHON_HELPER,
                                OverviewLocation(file=helper.uri, line=definition.lineno),
                                name=node.func.id,
                                source=helper.uri,
                            )
                gap(location, "Helper call cannot be resolved to a returned value statically.")
        if any(
            isinstance(node, (ast.Subscript, ast.comprehension, ast.Lambda))
            or (isinstance(node, ast.Call) and not isinstance(node.func, ast.Name))
            for node in ast.walk(tree)
        ):
            gap(location, "Computed lookup or iteration may affect the value; selection is unresolved.")

    def variable_origin(item: Declaration, name: str, field: str, location: OverviewLocation) -> None:
        if facts.name_counts.get(item.name or "", 0) > 1:
            gap(location, "Repeated product prevents unique binding resolution.")
            return
        variables = [
            site
            for site in evidence.xml_expressions
            if site.product == item.name
            and site.name == name
            and site.element_tag == EL_VARIABLE
            and site.attribute == ATTR_SCRIPT
        ]
        edges = [
            edge
            for edge in evidence.memstore_edges
            if edge.consumer_product == item.name and edge.variable_name == name
        ]
        marker = (item.declaration_index, f"variable:{name}:{field}")
        if marker in active:
            gap(location, "Cyclic variable dependency.")
            return
        if marker in visited:
            return
        if len(active) >= MAX_DEPTH:
            gap(location, "Lineage depth limit reached.")
            return
        visited.add(marker)
        active.add(marker)
        try:
            if len(variables) == 1 and not edges:
                site = variables[0]
                add(
                    LineageKind.VARIABLE, OverviewLocation(file=site.file, line=site.line), product=item.name, name=name
                )
                expression(item, site, field)
            elif not variables and len(edges) == 1:
                upstream(item, field, name)
            else:
                for include in evidence.property_includes:
                    if name in include.keys:
                        add(LineageKind.PROPERTY_INCLUDE, include.location, name=name, source=include.uri)
                    if include.unreadable:
                        gap(include.location, "Property include could not be read statically.")
                gap(location, f"Binding of {name} is missing, ambiguous or dynamic.")
        finally:
            active.remove(marker)

    def walk(item: Declaration, field: str) -> None:
        marker = (item.declaration_index, field)
        if marker in active:
            gap(item.location, "Cyclic field dependency.")
            return
        if marker in visited:
            return
        if len(active) >= MAX_DEPTH:
            gap(item.location, "Lineage depth limit reached.")
            return
        active.add(marker)
        visited.add(marker)
        try:
            matches = item.fields_at((item.name or "", *field.split(".")))
            if len(matches) > 1:
                gap(item.location, "Field declaration is ambiguous.")
                return
            if not matches:
                upstream(item, field)
                return
            declared = matches[0]
            add(LineageKind.FIELD, declared.location, product=item.name, name=field)
            sites = [
                site
                for site in evidence.xml_expressions
                if site.file == declared.location.file
                and site.line == declared.location.line
                and site.product == item.name
                and site.name == declared.name
                and site.attribute == ATTR_SCRIPT
            ]
            if len(sites) == 1:
                expression(item, sites[0], field)
            elif declared.kind == SOURCE_COLUMN_KIND:
                upstream(item, field, explicit=True)
            else:
                gap(declared.location, "Value rule or field selection cannot be resolved statically.")
        finally:
            active.remove(marker)

    candidates = [
        item
        for item in facts.declarations
        if item.name == product and (declaration_id is None or item.declaration_id == declaration_id)
    ]
    if len(candidates) != 1:
        return FieldLineageResult(
            outcome=FieldLineageOutcome.NOT_FOUND if not candidates else FieldLineageOutcome.PARTIAL,
            product=product,
            field_path=field_path,
            unresolved=tuple(
                OverviewDiagnostic(code="ambiguous_product", location=item.location) for item in candidates
            ),
            diagnostics=facts.diagnostics,
        )
    if (
        not candidates[0].fields_at((product, *field_path.split(".")))
        and candidates[0].source.kind == EndpointKind.NONE
    ):
        return FieldLineageResult(
            outcome=FieldLineageOutcome.NOT_FOUND, product=product, field_path=field_path, diagnostics=facts.diagnostics
        )
    for diagnostic in facts.diagnostics:
        if not any(site.location == diagnostic.location and not site.unreadable for site in evidence.property_includes):
            gaps.append(diagnostic)
    walk(candidates[0], field_path)
    return FieldLineageResult(
        outcome=FieldLineageOutcome.PARTIAL if gaps else FieldLineageOutcome.COMPLETE,
        product=product,
        field_path=field_path,
        origins=tuple(dict.fromkeys(origins)),
        unresolved=tuple(dict.fromkeys(gaps)),
        diagnostics=facts.diagnostics,
    )
