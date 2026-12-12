# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Public DSL contract for declared export targets. No registry, client or execution dependencies."""

import ast
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeAlias

from datamimic_ce.engine.dsl.parsers.input.target import parse_function_string

__all__ = [
    "EffectiveTargets",
    "ExportOperation",
    "ExportTarget",
    "names_statement_operation",
    "parse_consumer",
    "parse_export_targets",
    "resolve_target_entity",
    "split_targets",
]


class ExportOperation(StrEnum):
    """Client write operation selected by a target suffix (``clientId.<operation>``).

    A plain ``clientId`` target inserts. The declared suffix selects the
    operation. IO checks whether the bound client supports it.
    """

    UPDATE = "update"
    UPSERT = "upsert"
    DELETE = "delete"
    # Source-free, one-time destructive intents (BC-4.0-016): clear keeps the table or collection, drop removes it.
    CLEAR = "clear"
    DROP = "drop"

    @property
    def is_statement_operation(self) -> bool:
        """A source-free operation that runs once instead of consuming rows."""
        return self in (ExportOperation.CLEAR, ExportOperation.DROP)

    @classmethod
    def from_target(cls, target: str) -> tuple[str, "ExportOperation"] | None:
        """``("db", ExportOperation.CLEAR)`` for the target ``db.clear``; None for a plain or unknown-suffix target.

        Inspect the operation without evaluating arguments. ``db.clear()``, ``db.clear(x=1)``
        and ``db . clear`` name the same operation as ``db.clear``."""
        try:
            expression = ast.parse(target.strip(), mode="eval").body
        except SyntaxError:
            return None
        named = expression.func if isinstance(expression, ast.Call) else expression
        if not (isinstance(named, ast.Attribute) and isinstance(named.value, ast.Name)):
            return None
        operation = _operation(named.attr)
        return (named.value.id, operation) if operation is not None else None

    @classmethod
    def for_rdbms(cls) -> tuple["ExportOperation", ...]:
        """What an RDBMS client accepts: everything except drop (use ``<execute>`` DDL for that)."""
        return (cls.UPDATE, cls.UPSERT, cls.DELETE, cls.CLEAR)

    @classmethod
    def for_mongodb(cls) -> tuple["ExportOperation", ...]:
        return (cls.UPDATE, cls.UPSERT, cls.DELETE, cls.CLEAR, cls.DROP)


def _operation(suffix: str) -> ExportOperation | None:
    try:
        return ExportOperation(suffix)
    except ValueError:
        return None


def split_targets(target: str | None) -> list[str]:
    """The targets of a ``target=`` attribute: split on commas outside parentheses."""
    if not target:
        return []
    parts = [part.strip() for part in re.split(r",\s*(?![^(]*\))", target)]
    return [part for part in parts if part]


def names_statement_operation(target: str | None) -> bool:
    """Whether any target is a source-free ``clear`` or ``drop`` operation."""
    for part in split_targets(target):
        parsed = ExportOperation.from_target(part)
        if parsed is not None and parsed[1].is_statement_operation:
            return True
    return False


EffectiveTargets: TypeAlias = set[str]
TargetParameters: TypeAlias = dict[str, object]


@dataclass(frozen=True, slots=True)
class ExportTarget:
    """One declared target. An unknown suffix remains distinguishable from a plain name."""

    name: str
    params: TargetParameters | None

    @property
    def base_name(self) -> str:
        return self.name.partition(".")[0]

    @property
    def suffix(self) -> str | None:
        _, separator, suffix = self.name.partition(".")
        return suffix if separator else None

    @property
    def operation(self) -> ExportOperation | None:
        suffix = self.suffix
        return _operation(suffix) if suffix is not None else None


def parse_export_targets(declaration: str) -> list[ExportTarget]:
    """Interpret target names and literal arguments in order, preserving duplicates and empty calls."""
    targets: list[ExportTarget] = []
    for call in parse_function_string(declaration):
        name = call["function_name"]
        if not isinstance(name, str):
            raise ValueError(f"target entry {name!r} is not a string target name")
        targets.append(ExportTarget(name, call["params"]))
    return targets


def parse_consumer(consumer_string: str | None) -> EffectiveTargets:
    """Parse consumer targets, splitting commas outside parentheses."""
    return set(split_targets(consumer_string))


def resolve_target_entity(target_entity: str | None, type_: str | None, name: str) -> str:
    """Resolve the declared output entity by targetEntity, type, then name."""
    return target_entity or type_ or name
