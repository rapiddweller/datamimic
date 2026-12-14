# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Find the statements of a project that reach outside its directory."""

from __future__ import annotations

from collections.abc import Set
from pathlib import PurePosixPath

from lxml import etree

from datamimic_ce.authoring.adapters.includes import IncludeSuffix, literal_include_graph
from datamimic_ce.authoring.adapters.setup_inspection import (
    UNREADABLE_TARGET,
    SetupBindings,
    classify_targets,
)
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.domain.include_sites import include_sites
from datamimic_ce.authoring.domain.project_run import INLINE_SCRIPT, ExternalEffect, ExternalEffectKind
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH
from datamimic_ce.engine.dsl.api import (
    DatabaseStatement,
    DescriptorParser,
    ExecuteStatement,
    GenerateStatement,
    MongoDBStatement,
    SetupStatement,
    iter_declarations,
)
from datamimic_ce.engine.dsl.parsers.input.properties import parse_properties
from datamimic_ce.engine.dsl.parsers.input.resource import resource_reader_scope
from datamimic_ce.engine.dsl.parsers.input.xml import parse_xml_file
from datamimic_ce.engine.dsl.targets import resolve_target_client

UNREADABLE_PROJECT = "The project entry or an included step could not be read."


def external_effects(
    statement: SetupStatement,
    descriptor: str,
    memstores: Set[str],
    rdbms_clients: Set[str] = frozenset(),
    mongo_clients: Set[str] = frozenset(),
) -> tuple[ExternalEffect, ...]:
    """The effects of one statement tree. Files in the project, memstores, console and log are not external.
    The classification of targets is the bounded run's; this policy refuses what that policy neutralizes."""
    found: list[ExternalEffect] = []

    def effect(kind: ExternalEffectKind, name: str, *, declared_read_only: bool | None = None) -> None:
        found.append(
            ExternalEffect(
                kind=kind, name=name or "(unnamed)", descriptor=descriptor, declared_read_only=declared_read_only
            )
        )

    for node in iter_declarations(statement):
        if isinstance(node, DatabaseStatement):
            effect(ExternalEffectKind.DATABASE, node.model.id, declared_read_only=node.model.read_only)
        elif isinstance(node, MongoDBStatement):
            effect(ExternalEffectKind.MONGODB, node.model.id, declared_read_only=node.model.read_only)
        elif isinstance(node, ExecuteStatement):
            effect(ExternalEffectKind.EXECUTE, node.uri or INLINE_SCRIPT)
        elif isinstance(node, GenerateStatement):
            classified = classify_targets(node.targets, memstores)
            entity = node.export_declaration.output_entity
            for target in classified.external:
                name = target.name
                client, _ = resolve_target_client(target)
                # A MongoDB write creates its collection by name: show the collection, so that a typo is seen.
                effect(ExternalEffectKind.TARGET, f"{name} -> {entity}" if client in mongo_clients else name)
            if classified.unreadable:
                effect(ExternalEffectKind.UNRESOLVED, UNREADABLE_TARGET)
            if node.export_declaration.create_table:
                for client in sorted(node.target_client_ids & rdbms_clients):
                    effect(ExternalEffectKind.SCHEMA, f"{client}.{entity}")

    return tuple(found)


class CeExternalEffectsDetector:
    """Reads the entry and every literal included step, as the run would, and classifies their statements."""

    def __init__(self, workspace: AuthoringWorkspaceContext) -> None:
        self._workspace = workspace

    def effects(self) -> tuple[ExternalEffect, ...]:
        entry = self._workspace.resolve_descriptor_path(PROJECT_ENTRY_PATH)
        entry_name = PROJECT_ENTRY_PATH.as_posix()
        try:
            with resource_reader_scope(self._workspace.read_resource_bytes):
                root = parse_xml_file(entry)
                graph = literal_include_graph(root, entry)
                statements: list[tuple[str, SetupStatement]] = []
                bindings = SetupBindings()

                def visit(document: etree._Element, descriptor: str, inherited: dict[str, str]) -> None:
                    setup = DescriptorParser.parse_root(
                        document,
                        (entry.parent / descriptor).parent,
                        inherited,
                        "development",
                        profile_loader=self._workspace.load_connection_profile,
                    )
                    statements.append((descriptor, setup))
                    bindings.collect(setup)
                    properties = inherited.copy()
                    for site in include_sites(document):
                        if PurePosixPath(site.uri).suffix == IncludeSuffix.PROPERTIES:
                            properties.update(parse_properties(entry.parent / site.uri))
                        elif (step := graph.get(site.node)) is not None:
                            visit(step.root, step.uri, properties)

                visit(root, entry_name, {})
        except (OSError, ValueError):
            # A project that cannot be read as a whole cannot be shown safe.
            return (ExternalEffect(kind=ExternalEffectKind.UNRESOLVED, name=UNREADABLE_PROJECT, descriptor=entry_name),)
        return tuple(
            found
            for descriptor, statement in statements
            for found in external_effects(
                statement, descriptor, bindings.memstores, bindings.relational.keys(), bindings.mongo
            )
        )
