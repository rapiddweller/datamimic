# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Public DSL contract for declared export targets. No registry, client or execution dependencies."""

import ast
import keyword
import token
import tokenize
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from io import StringIO
from itertools import accumulate
from typing import TypeAlias

__all__ = [
    "EffectiveTargets",
    "ExportDeclaration",
    "ExportOperation",
    "ExportTarget",
    "names_statement_operation",
    "parse_consumer",
    "parse_export_targets",
    "plain_target_names",
    "resolve_memstore_entity",
    "resolve_memstore_target",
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


def split_targets(target: str | None) -> list[str]:
    """Slice the original text at top-level commas. Leave malformed input intact for diagnostics."""
    if not target or not (text := target.strip()):
        return []
    if text.find(",") < 0:
        return [text]

    offsets = list(accumulate(map(len, StringIO(text)), initial=0))
    parts: list[str] = []
    start = 0
    closing: list[int] = []
    pairs = {token.LPAR: token.RPAR, token.LSQB: token.RSQB, token.LBRACE: token.RBRACE}
    try:
        for item in tokenize.generate_tokens(StringIO(text).readline):
            if item.type == tokenize.ERRORTOKEN:
                return [text]
            if item.type != tokenize.OP:
                continue
            symbol = item.exact_type
            if symbol in pairs:
                closing.append(pairs[symbol])
            elif symbol in pairs.values():
                if not closing or closing.pop() != symbol:
                    return [text]
            elif symbol == token.COMMA and not closing:
                row, column = item.start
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
MemstoreMembership: TypeAlias = Callable[[str], bool]
TargetClientIds: TypeAlias = frozenset[str]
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
    """Resolve a single declaration exactly as IO does. Preserve malformed input for diagnostics."""
    if isinstance(target, str):
        try:
            entries = parse_export_targets(target)
        except ValueError:
            return target, None
        if len(entries) != 1:
            return target, None
        entry = entries[0]
    else:
        entry = target
    operation = entry.operation
    return (entry.base_name if operation is not None else entry.name), operation


def _dotted_name(node: ast.expr) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        raise ValueError("Unsupported function type in function call.")
    parts.append(node.id)
    return ".".join(reversed(parts))


def parse_export_targets(declaration: str) -> list[ExportTarget]:
    """Parse names and literal keyword arguments directly into ordered DSL targets."""
    if not declaration.strip() or not declaration.strip(", "):
        return []
    try:
        expression = ast.parse(f"[{declaration}]", mode="eval").body
    except SyntaxError as error:
        raise ValueError(f"Error parsing function string: {error}") from error
    if not isinstance(expression, ast.List):
        raise ValueError("Function string is not a valid list of function calls.")
    return [_parse_target(element) for element in expression.elts]


def _parse_target(element: ast.expr) -> ExportTarget:
    if isinstance(element, (ast.Attribute, ast.Name)):
        return ExportTarget(_dotted_name(element), None)
    if isinstance(element, ast.Constant) and isinstance(element.value, str):
        target = ExportTarget(element.value, None)
        if target.suffix is not None:
            raise ValueError("A client operation requires an unquoted client.operation target.")
        return target
    if not isinstance(element, ast.Call):
        raise ValueError("target entry is not a string target name")

    name = _dotted_name(element.func)
    if element.args:
        raise ValueError(f"Parameters of target '{name}' must be named explicitly.")
    params: TargetParameters = {}
    for argument in element.keywords:
        key = argument.arg
        if key is None:
            raise ValueError("Target parameters must be named explicitly.")
        if key in params:
            raise ValueError(f"Duplicate target parameter '{key}' in '{name}'.")
        try:
            params[key] = ast.literal_eval(argument.value)
        except (ValueError, SyntaxError):
            raise ValueError(f"Non-literal parameter found: {key}") from None
    return ExportTarget(name, params)


def parse_consumer(consumer_string: str | None) -> EffectiveTargets:
    """Collapse identical stripped spellings after tokenization."""
    return set(split_targets(consumer_string))


def plain_target_names(targets: EffectiveTargets) -> dict[str, str]:
    """Map original spellings to resolved names for bindings that accept no operation suffix.

    Preserve the spelling for dispatch and keep invalid declarations out of binding decisions.
    Lint and exporter construction report syntax errors with their original context.
    """
    names: dict[str, str] = {}
    for raw in targets:
        try:
            entries = parse_export_targets(raw)
        except ValueError:
            continue
        if len(entries) == 1 and entries[0].suffix is None:
            names[raw] = entries[0].name
    return names


def resolve_memstore_target(targets: EffectiveTargets, contains: MemstoreMembership) -> str | None:
    """CE delivers to the first known plain name in lexical order, once per product."""
    return next((name for name in sorted(plain_target_names(targets).values()) if contains(name)), None)


def resolve_memstore_entity(target_entity: str | None, name: str) -> str:
    """CE writes to targetEntity or the product name. A memstore read can use type for a different entity."""
    return target_entity or name


def resolve_target_entity(target_entity: str | None, type_: str | None, name: str) -> str:
    """Resolve the declared output entity by targetEntity, type, then name."""
    return target_entity or type_ or name


@dataclass(frozen=True, slots=True)
class TableDeclaration:
    """Authored createTable facts, independent of the database and generated values."""

    name: str
    entity: str
    primary_key: tuple[str, ...]
    typed_keys: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ExportDeclaration:
    """Export names and options stay fixed when a run restricts the active targets."""

    name: str
    entity_type: str | None
    target_entity: str | None
    export_uri: str | None
    create_table: bool

    @property
    def output_entity(self) -> str:
        return resolve_target_entity(self.target_entity, self.entity_type, self.name)

    @property
    def file_basename(self) -> str:
        return resolve_target_entity(self.target_entity, None, self.name)

    @property
    def memstore_entity(self) -> str:
        return resolve_memstore_entity(self.target_entity, self.name)
