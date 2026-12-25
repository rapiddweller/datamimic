"""Evaluate expressions embedded in source values."""

from __future__ import annotations

import ast
import re
import types
from collections.abc import Callable, Iterable, Iterator, KeysView, Mapping
from functools import lru_cache
from typing import Protocol, SupportsIndex, TypeGuard, overload, runtime_checkable

from datamimic_ce.engine.dsl.api import ATTR_WHERE, EL_GENERATE
from datamimic_ce.engine.runtime.scripting.expression_globals import (
    BUILTINS_KEY,
    NON_VALUE_TYPES,
    UNOFFERED_BUILTINS,
    row_expression_globals,
)
from datamimic_ce.engine.runtime.scripting.plugins import SCRIPT_MODULE
from datamimic_ce.errors import (
    GUIDANCE_WHERE_SCOPE,
    DescriptorLocation,
    DomainError,
    IssueCode,
    UserErrorBase,
    condition_evaluation_error,
    task_config_error,
)

THIS_SCOPE = "this"
PARENT_SCOPE = "parent"
ROOT_SCOPE = "root"

_SCOPE_GUIDANCE = (
    "check spelling, definition order and value shape; current-scope names can resolve bare, "
    "but existing outermost bare names win collisions; intermediate ancestor names need qualification; "
    "use this.name for the current scope, parent.name for the immediate enclosing record, "
    "or root.name for an outermost field when these aliases are available, or use a qualified scope path"
)


class ExpressionContext(Protocol):
    def evaluate_python_expression(
        self, expr: str, local_namespace: dict[str, object] | None = None, *, text_from_data: bool = False
    ) -> object: ...


class DotableDict:
    """Expose dictionary fields through dot and mapping access while evaluating expressions."""

    def __init__(self, dictionary: dict[str, object]):
        self._dictionary = dictionary

    # WHY: not a Mapping subclass; inheriting would add items()/values() methods that shadow
    # rows with fields of those names. Registered as a virtual Mapping below instead.
    def __getitem__(self, key: str) -> object:
        return _dotable(self._dictionary[key])

    # copy and pickle build a new row through __init__: __getattr__ cannot read _dictionary before it is set.
    def __reduce__(self) -> tuple[type[DotableDict], tuple[dict[str, object]]]:
        return DotableDict, (self._dictionary,)

    def __getattr__(self, name: str) -> object:
        try:
            return self[name]
        except KeyError as error:
            raise AttributeError(f"Cannot find attribute '{name}'", name=name) from error

    def __iter__(self) -> Iterator[str]:
        return iter(self._dictionary)

    def __len__(self) -> int:
        return len(self._dictionary)

    def __contains__(self, key: str) -> bool:
        return key in self._dictionary

    def get(self, key: str, default: object = None) -> object:
        try:
            return self[key]
        except KeyError:
            return default

    def to_dict(self) -> dict[str, object]:
        """A copy: a script that changes it must not change the stored row, such as a memstore row (#421). Item access
        wraps each nested row, and _plain unwraps it through this method again, so every row level is rebuilt; other
        values stay shared, as in EE."""
        return {key: _plain(self[key]) for key in self._dictionary}

    def keys(self) -> KeysView[str]:
        return self._dictionary.keys()

    # As a plain dict: str(row) and row == {...} must not change when a list item becomes a row (#441). With __eq__
    # and no __hash__, a row is unhashable, as a dict is.
    def __repr__(self) -> str:
        return repr(self._dictionary)

    def __eq__(self, other: object) -> bool:
        return self._dictionary == (other._dictionary if isinstance(other, DotableDict) else other)


Mapping.register(DotableDict)


def _dotable(value: object) -> object:
    """A dict reads by dot and by key in an expression, and so does each item of a list: the item of a list that a
    script builds reads as a source row does (#441)."""
    if isinstance(value, dict):
        return DotableDict(value)
    if isinstance(value, list):
        return _RowList(value)
    return value


class _RowList(list[object]):
    """A copy of a list that wraps an item only when the expression reads it. The copy runs in C: wrapping each item
    of a 20,000-item list made every expression that read it 25 times slower."""

    @overload
    def __getitem__(self, index: SupportsIndex) -> object: ...

    @overload
    def __getitem__(self, index: slice) -> list[object]: ...

    def __getitem__(self, index: SupportsIndex | slice) -> object:
        if isinstance(index, slice):
            return _RowList(list.__getitem__(self, index))
        return _dotable(list.__getitem__(self, index))

    def __iter__(self) -> Iterator[object]:
        return map(_dotable, list.__iter__(self))

    def __reversed__(self) -> Iterator[object]:
        return map(_dotable, list.__reversed__(self))

    # A script object can keep a list that an expression passed to it: a copy of it holds the plain items.
    def __reduce__(self) -> tuple[type[_RowList], tuple[list[object]]]:
        return _RowList, (list(list.__iter__(self)),)


def _code_names(code: _CodeObject) -> set[str]:
    names = set(code.co_names)
    for constant in code.co_consts:  # a comprehension, generator expression or lambda
        if type(constant) is type(code) and isinstance(constant, _CodeObject):  # same concrete code type from compile()
            names |= _code_names(constant)
    return names


@lru_cache(maxsize=8192)
def _read_names(expression: str) -> frozenset[str]:
    return frozenset(_code_names(_compiled(expression)))


def dotable_namespace(
    names: dict[str, object],
    expression: str,
    *,
    text_from_data: bool = False,
    script_names: Mapping[str, object] | None = None,
    bind_class: Callable[[type], object] | None = None,
) -> None:
    """Make each dict, and each list that the expression reads, read by dot and by key. Only a read list is copied:
    a copy of every list for every expression made a run with a 20,000-item setup list nine times slower. A list that
    a script module binds stays the script's own list: script code that receives it expects plain dicts."""
    own = {} if script_names is None else script_names
    try:
        read = frozenset(_code_names(_compile(expression))) if text_from_data else _read_names(expression)
    except SyntaxError:  # the colon retry of evaluate_python rewrites the text, so every list counts
        read = None
    for key, value in names.items():
        if isinstance(value, dict) or (
            isinstance(value, list) and (read is None or key in read) and not (key in own and own[key] is value)
        ):
            names[key] = _dotable(value)
        elif bind_class is not None and isinstance(value, type) and (read is None or key in read):
            names[key] = bind_class(value)


def _plain(value: object) -> object:
    """Export nested rows as plain dicts so `dict(row)` never leaks a DotableDict.

    A dict that holds no row keeps its identity, and a dict subclass (defaultdict, Counter) stays what it is:
    only exact dicts and lists are rebuilt.
    """
    if isinstance(value, DotableDict):
        value = value.to_dict()
    if type(value) is dict:
        plain = {key: _plain(value[key]) for key in value}
        for key in value:
            if plain[key] is not value[key]:
                return plain
        return value
    if type(value) is list or isinstance(value, _RowList):
        return [_plain(item) for item in value]
    return value


def _written_nodes(expression: str) -> tuple[ast.AST, ...]:
    """The syntax nodes written in the expression: descriptor structure, never a value."""
    try:
        return tuple(ast.walk(ast.parse(expression.lstrip(" \t"), mode="eval")))
    except SyntaxError:
        return ()


def _called(nodes: tuple[ast.AST, ...], name: str) -> bool:
    """A bare builtin name such as id can be an ancestor field that does not resolve; only a call is the builtin."""
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name for node in nodes
    )


_SCRIPT_MESSAGE_LIMIT = 300


def _failure_text(error: Exception, *, text_from_data: bool) -> str:
    """The type of a failure. A class that a project script defines also shows its message: the author wrote it for
    the reviewer. Any other message can quote a row value, and a diagnostic never shows a value (#707)."""
    if type(error).__module__ == SCRIPT_MODULE and not text_from_data:
        # One line and a bound: the message is author text, and a diagnostic is not a log.
        text: str = str(error)
        message = " ".join(text.split())[:_SCRIPT_MESSAGE_LIMIT]
        if message:
            return f"{type(error).__name__}: {message}"
    return type(error).__name__


def _lookup_failure(error: NameError | AttributeError, nodes: tuple[ast.AST, ...]) -> str:
    """Name the missing name only when the expression text holds it: a called function can raise a name built
    from data, and a diagnostic never shows a value."""
    written = {node.id for node in nodes if isinstance(node, ast.Name)}
    written |= {node.attr for node in nodes if isinstance(node, ast.Attribute)}
    if error.name not in written:
        return type(error).__name__
    if isinstance(error, NameError):
        return f"NameError: name '{error.name}' is not defined"
    return f"AttributeError: no attribute '{error.name}'"


def _replaced_engine_names(
    names: Iterable[str], global_namespace: dict[str, object], local_namespace: dict[str, object]
) -> str:
    """A library import such as `from datetime import datetime` replaces the engine's `datetime` in expressions,
    as in Python and in EE. When such an expression fails, say which of the given names are not the engine's."""
    replaced = sorted(
        name
        for name in set(names)
        if name in global_namespace and name in local_namespace and local_namespace[name] is not global_namespace[name]
    )
    return "".join(
        f"; the expression reads '{name}', which a script, variable or field binds in place of the engine's "
        f"'{name}': import it under another name or rename the field"
        for name in replaced
    )


_EXPRESSION_FILE = "<expression>"


def _compile(expression: str):
    # eval() of a string drops leading spaces and tabs; compile() does not, so drop them here (script=" a + b").
    return compile(expression.lstrip(" \t"), _EXPRESSION_FILE, "eval")


# As in EE: the same expression text runs once per row, so compile it once.
@lru_cache(maxsize=8192)
def _compiled(expression: str):
    return _compile(expression)


def is_unresolved_lookup(error: BaseException) -> bool:
    """Whether a TaskConfigError from ``evaluate_python`` stands for a name, ``row.x`` or ``row['x']`` that the
    namespace cannot resolve (yet), as opposed to a lookup that failed inside a call the expression made, such as a
    generator's constructor. A caller uses it to wait for a row context that binds the name.

    The decision reads the traceback of the original error and relies on exactly three facts of this module:
    1. every expression is compiled by ``_compile`` under the file name ``_EXPRESSION_FILE``, on the main path
       and on the colon-rewrite fallback alike;
    2. the only frames below that expression frame that belong to this module are the row accessors of
       ``DotableDict`` (``__getattr__`` and ``__getitem__``), identified by their compiled file name;
    3. ``evaluate_python`` wraps the original error as ``__cause__``.
    Any other frame below the expression frame belongs to code the expression called, so the failure is not an
    unresolved lookup. ``test_unresolved_lookup.py`` fails when one of these facts changes."""
    cause = error.__cause__
    if not isinstance(cause, (NameError, AttributeError, KeyError)):
        return False
    in_expression = False
    link = cause.__traceback__
    while link is not None:
        if link.tb_frame.f_code.co_filename == _EXPRESSION_FILE:
            in_expression = True
        elif in_expression and link.tb_frame.f_code.co_filename != __file__:
            return False
        link = link.tb_next
    return in_expression


def evaluate_python(
    expression: str,
    global_namespace: dict[str, object],
    local_namespace: dict[str, object],
    *,
    diagnostic_expression: str | None = None,
    text_from_data: bool = False,
) -> object:
    """Evaluate actual input while callers may name a synthesized expression safely. An expression read from source
    data (``text_from_data``) is a value, so its error names nothing that it holds."""
    diagnostic = "configured expression" if diagnostic_expression is None else diagnostic_expression
    shown = "" if text_from_data else expression

    def normalized_result(result: object, source: str) -> object:
        result = _plain(result)
        if callable(result) or isinstance(result, types.ModuleType):
            raise task_config_error(
                code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
                expr=diagnostic,
                error=f"'{source}' is an callable function, not a valid type (string, integer, float,...)",
            )
        if type(result) in NON_VALUE_TYPES:
            raise task_config_error(
                code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
                expr=diagnostic,
                error=f"'{source}' is {type(result).__name__} function, not a valid type (string, integer, float,...)",
            )
        return result

    def single_namespace(names: dict[str, object]) -> dict[str, object]:
        """One dict as globals: a comprehension, generator expression or lambda sees only globals, so with
        separate locals it would not see the record (#423). Local names win, as at the top level."""
        # A local never chose the builtins, so a field of that name must not either: the globals keep theirs.
        offered = {key: value for key, value in names.items() if key != BUILTINS_KEY}
        return {**global_namespace, **offered}

    # Data text is a new value on each row: a cache would only keep every distinct text alive.
    try:
        code = _compile(expression) if text_from_data else _compiled(expression)
        return normalized_result(eval(code, single_namespace(local_namespace)), diagnostic)
    except (UserErrorBase, DomainError):
        raise
    except (NameError, AttributeError) as error:
        nodes = _written_nodes(shown)
        # Only a name the expression text holds is shown; a builtin name is no descriptor value.
        if isinstance(error, NameError) and error.name in UNOFFERED_BUILTINS and _called(nodes, error.name):
            raise task_config_error(
                code=IssueCode.TASK_EXPRESSION_BUILTIN_UNAVAILABLE,
                expr=diagnostic,
                builtin=error.name,
            ) from error
        # A missing name is never the replaced name, and only `replaced.missing` blames the replacement.
        receivers = (
            []
            if isinstance(error, NameError)
            else [
                node.value.id
                for node in nodes
                if isinstance(node, ast.Attribute) and node.attr == error.name and isinstance(node.value, ast.Name)
            ]
        )
        raise task_config_error(
            code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
            expr=diagnostic,
            error=(
                f"{_lookup_failure(error, nodes)}: {_SCOPE_GUIDANCE}"
                f"{_replaced_engine_names(receivers, global_namespace, local_namespace)}"
            ),
            shown_in_build=True,
        ) from error
    except KeyError as error:
        raise task_config_error(
            code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
            expr=diagnostic,
            error="KeyError: missing mapping key",
            shown_in_build=True,
        ) from error
    except TypeError as error:
        read = (node.id for node in _written_nodes(shown) if isinstance(node, ast.Name))
        raise task_config_error(
            code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
            expr=diagnostic,
            error=(
                f"Failed while evaluate '{diagnostic}': '{diagnostic}' have undefined item or wrong structure"
                f"{_replaced_engine_names(read, global_namespace, local_namespace)}"
            ),
            shown_in_build=True,
        ) from error
    except SyntaxError as error:
        if not expression.partition(":")[1]:
            raise task_config_error(
                code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
                expr=diagnostic,
                error=(
                    f"Evaluation error for expression '{diagnostic}': "
                    "The expression may contain undefined elements, formatting errors, "
                    "or unsupported parameter names. Ensure that boolean values and all parameter names "
                    "(e.g., 'True' vs 'true') adhere to the required formats."
                ),
            ) from error

        colon_replacement = "__"
        expression = expression.replace(r"\:", "__")

        def process_after_dot(match):
            return "." + re.sub(":", "__", match.group(1))

        expression = re.sub(r"\.(.*)", process_after_dot, expression)

        def replace_colons(values):
            updated = {}
            for key, value in values.items():
                if isinstance(value, dict):
                    value = replace_colons(value)
                if isinstance(value, DotableDict):
                    value = DotableDict(replace_colons(value.to_dict()))
                updated[key.replace(":", colon_replacement)] = value
            return updated

        try:
            return normalized_result(
                eval(_compile(expression), single_namespace(replace_colons(local_namespace))), diagnostic
            )
        except (UserErrorBase, DomainError):
            raise
        except Exception as retry_error:
            raise task_config_error(
                code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
                expr=diagnostic,
                error=(
                    f"Evaluation error for expression '{diagnostic}': "
                    "The expression may contain undefined items, improper structure, "
                    "or case-sensitive issues (e.g., using 'true' instead of 'True'). "
                    "Please double-check that all parameters and type notations are correct and supported."
                ),
            ) from retry_error
    except Exception as error:
        raise task_config_error(
            code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
            expr=diagnostic,
            error=_failure_text(error, text_from_data=text_from_data),
            shown_in_build=True,
        ) from error


def interpolate_variables(
    context: ExpressionContext, expression: str, prefix: str, suffix: str, *, text_from_data: bool = False
) -> str:
    """Replace configured variable markers with values from the current context."""
    pattern = rf"{re.escape(prefix)}([^{re.escape(prefix)}]\S*?){re.escape(suffix)}"
    if re.search(pattern, expression) is None:
        return expression
    return re.sub(
        pattern,
        lambda match: str(context.evaluate_python_expression(match.group(1), text_from_data=text_from_data)),
        expression,
    )


def evaluate_condition_value(context: ExpressionContext, element_name: str | None, value: str | None) -> bool:
    """Evaluate a DSL condition and reject non-boolean results."""
    condition = context.evaluate_python_expression(value) if value else True
    if isinstance(condition, bool):
        return condition
    raise condition_evaluation_error(
        code=IssueCode.CONDITION_NOT_BOOLEAN,
        condition="configured condition",
        element_label=f"element '{element_name}'",
        value=type(condition).__name__,
    )


class WhereCondition:
    """The where= condition of one file or memstore source statement. It reads one row (bare columns and ``this``)
    and the row globals, never parent., variables or setup names, so every process and every pass keep the same rows."""

    def __init__(self, where: str, stmt_name: str) -> None:
        self._where = where
        self._stmt_name = stmt_name
        self._globals = row_expression_globals()
        self._location = DescriptorLocation(EL_GENERATE, attribute=ATTR_WHERE)

    def __call__(self, row: Mapping[str, object]) -> bool:
        names = dict(row)
        dotable_namespace(names, self._where)
        names.setdefault(THIS_SCOPE, DotableDict(dict(row)))
        try:
            result = evaluate_python(self._where, self._globals, names, diagnostic_expression=ATTR_WHERE)
        except UserErrorBase as error:
            cause = error.__cause__
            if error.issue_code is IssueCode.TASK_EXPRESSION_EVAL_FAILED and isinstance(
                cause, NameError | AttributeError
            ):
                raise task_config_error(
                    code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
                    expr=ATTR_WHERE,
                    error=f"{_lookup_failure(cause, _written_nodes(self._where))}: {GUIDANCE_WHERE_SCOPE}",
                    location=self._location,
                ) from cause
            error.locate_if_missing(self._location)
            raise
        if isinstance(result, bool):
            return result
        raise condition_evaluation_error(
            code=IssueCode.CONDITION_NOT_BOOLEAN,
            condition=ATTR_WHERE,
            element_label=f"<generate> '{self._stmt_name}'",
            value=type(result).__name__,
            location=self._location,
        )


def _dictionary(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def _evaluate_list(context: ExpressionContext, data: list[object], prefix: str, suffix: str) -> list[object]:
    result: list[object] = []
    for value in data:
        if isinstance(value, list):
            result.extend(_evaluate_list(context, value, prefix, suffix))
        else:
            result.append(evaluate_source_template(context, value, prefix, suffix))
    return result


def evaluate_source_template(context: ExpressionContext, data: object, prefix: str, suffix: str) -> object:
    """Recursively evaluate expressions embedded in source values."""
    if _dictionary(data):
        return {key: evaluate_source_template(context, value, prefix, suffix) for key, value in data.items()}
    if isinstance(data, list):
        return _evaluate_list(context, data, prefix, suffix)
    if not isinstance(data, str) or not data.strip():
        return data
    if data.startswith("{") and data.endswith("}"):
        match = re.fullmatch(r"{(.*)}", data)
        return context.evaluate_python_expression(match.group(1), text_from_data=True) if match is not None else None
    return interpolate_variables(context, data, prefix, suffix, text_from_data=True)


# Declared here so the source locations of the functions above stay stable.
@runtime_checkable
class _CodeObject(Protocol):
    """The read-only surface of a compiled expression, without binding a library symbol."""

    @property
    def co_names(self) -> tuple[str, ...]: ...

    @property
    def co_consts(self) -> tuple[object, ...]: ...


__all__ = [
    "DotableDict",
    "WhereCondition",
    "dotable_namespace",
    "evaluate_condition_value",
    "evaluate_python",
    "evaluate_source_template",
    "interpolate_variables",
    "is_unresolved_lookup",
]
