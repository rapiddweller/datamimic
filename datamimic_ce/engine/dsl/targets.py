# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Public DSL contract for declared export targets. No registry, client or execution dependencies."""

import keyword
import tokenize
from dataclasses import dataclass
from enum import StrEnum
from io import StringIO
from typing import TypeAlias

from datamimic_ce.engine.dsl.parsers.input.target import parse_function_string

__all__ = [
    "EffectiveTargets",
    "ExportOperation",
    "ExportTarget",
    "names_statement_operation",
    "parse_consumer",
    "parse_export_targets",
    "resolve_memstore_entity",
    "resolve_target_client",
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

    @staticmethod
    def from_target(target: str) -> tuple[str, "ExportOperation"] | None:
        """Inspect one valid declaration without executing it. Full parsing reports invalid syntax."""
        name, operation = resolve_target_client(target)
        return (name, operation) if operation is not None else None

    @classmethod
    def for_rdbms(cls) -> tuple["ExportOperation", ...]:
        """What an RDBMS client accepts: everything except drop (use ``<execute>`` DDL for that)."""
        return (cls.UPDATE, cls.UPSERT, cls.DELETE, cls.CLEAR)

    @classmethod
    def for_mongodb(cls) -> tuple["ExportOperation", ...]:
        return (cls.UPDATE, cls.UPSERT, cls.DELETE, cls.CLEAR, cls.DROP)


def split_targets(target: str | None) -> list[str]:
    """Slice the original text at top-level commas. Leave malformed input intact for diagnostics."""
    if not target or not (text := target.strip()):
        return []
    if "," not in text:
        return [text]

    offsets = [0, *(i + 1 for i, char in enumerate(text) if char == "\n")]
    parts: list[str] = []
    start = 0
    closing: list[str] = []
    pairs = {"(": ")", "[": "]", "{": "}"}
    try:
        for token in tokenize.generate_tokens(StringIO(text).readline):
            if token.type == tokenize.ERRORTOKEN:
                return [text]
            if token.type != tokenize.OP:
                continue
            symbol = token.string
            if symbol in pairs:
                closing.append(pairs[symbol])
            elif symbol in (")", "]", "}"):
                if not closing or closing.pop() != symbol:
                    return [text]
            elif symbol == "," and not closing:
                row, column = token.start
                end = offsets[row - 1] + column
                if part := text[start:end].strip():
                    parts.append(part)
                start = end + 1
    except (tokenize.TokenError, IndentationError):
        return [text]
    if part := text[start:].strip():
        parts.append(part)
    return parts


def names_statement_operation(target: str | None) -> bool:
    """Whether any target is a source-free ``clear`` or ``drop`` operation."""
    if not target:
        return False
    try:
        entries = parse_export_targets(target)
    except ValueError:
        return False
    return any(operation.is_statement_operation for entry in entries if (operation := entry.operation) is not None)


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
        client, separator, suffix = self.name.partition(".")
        if not separator or not client.isidentifier() or keyword.iskeyword(client):
            return None
        try:
            return ExportOperation(suffix)
        except ValueError:
            return None


def resolve_target_client(target: str | ExportTarget) -> tuple[str, ExportOperation | None]:
    """Resolve one client operation. Keep the exact input name otherwise, even for an unknown suffix.

    Effective target sets use raw spellings. Callers with an already parsed entry use its declared name.
    Strict callers still use parse_export_targets to report invalid syntax.
    """
    if isinstance(target, str):
        try:
            entries = parse_export_targets(target)
        except ValueError:
            return target, None
        if len(entries) != 1:
            return target, None
        entry = entries[0]
        name = target
    else:
        entry = target
        name = entry.name
    operation = entry.operation
    return (entry.base_name if operation is not None else name), operation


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
    """Collapse identical stripped spellings after tokenization."""
    return set(split_targets(consumer_string))


def resolve_memstore_entity(target_entity: str | None, name: str) -> str:
    """CE writes to targetEntity or the product name. A memstore read can use type for a different entity."""
    return target_entity or name


def resolve_target_entity(target_entity: str | None, type_: str | None, name: str) -> str:
    """Resolve the declared output entity by targetEntity, type, then name."""
    return target_entity or type_ or name
