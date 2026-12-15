# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Classify declared clients and destinations before a bounded run or a project effects check."""

from collections.abc import Iterable, Set
from dataclasses import dataclass, field

from datamimic_ce.engine.dsl.api import (
    DIAGNOSTIC_EXPORTERS,
    DatabaseStatement,
    MemstoreStatement,
    MongoDBStatement,
    SetupStatement,
)
from datamimic_ce.engine.dsl.targets import ExportTarget, parse_export_targets
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms

FileTarget = tuple[str, dict[str, object]]


@dataclass(slots=True)
class SetupBindings:
    """Direct declarations in the caller's scope. Later relational declarations replace earlier metadata."""

    memstores: set[str] = field(default_factory=set)
    relational: dict[str, tuple[Dbms, str | None]] = field(default_factory=dict)
    mongo: set[str] = field(default_factory=set)

    def collect(self, setup: SetupStatement) -> None:
        for declaration in setup.sub_statements:
            if isinstance(declaration, MemstoreStatement):
                self.memstores.add(declaration.id)
            elif isinstance(declaration, DatabaseStatement):
                model = declaration.model
                self.relational[model.id] = (model.dbms, model.db_schema)
            elif isinstance(declaration, MongoDBStatement):
                self.mongo.add(declaration.mongodb_id)


UNREADABLE_TARGET = "A target of this statement could not be read."


@dataclass(frozen=True, slots=True)
class TargetClassification:
    """Where the raw targets of one statement lead. Policies decide what each group means."""

    files: tuple[FileTarget, ...] = ()
    # Registered exporters that only show output: console, log and the test result.
    diagnostics: tuple[str, ...] = ()
    # Everything else: database or MongoDB clients, unknown names, unresolved placeholders.
    external: tuple[ExportTarget, ...] = ()
    unreadable: bool = False


def classify_targets(targets: Iterable[str], memstores: Set[str]) -> TargetClassification:
    """Split raw target strings into buffered file exporters, diagnostics and external targets.
    Membership in the exporter registry is the dispatch; memstores are in-memory and never listed."""
    from datamimic_ce.engine.io.api import buffered_exporter_names

    buffered_names = buffered_exporter_names()
    files: list[FileTarget] = []
    diagnostics: list[str] = []
    external: list[ExportTarget] = []
    unreadable = False
    # Resolve built-ins before excluding memory-only bindings, including bare names.
    for raw in sorted(set(targets)):
        try:
            entries = parse_export_targets(raw)
        except ValueError:
            unreadable = True  # the engine's own path reports the malformed target
            continue
        for entry in entries:
            name = entry.name
            if name in buffered_names:
                files.append((name, entry.params or {}))
            elif name in DIAGNOSTIC_EXPORTERS:
                diagnostics.append(name)
            elif name not in memstores:
                external.append(entry)
    return TargetClassification(tuple(files), tuple(diagnostics), tuple(external), unreadable)
