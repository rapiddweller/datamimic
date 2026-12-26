"""Static semantics shared by authoring feedback about script fields.

This module deliberately recognises only authoring constructs that have an
unambiguous runtime meaning. It does not evaluate scripts.
"""

import ast
from dataclasses import dataclass
from enum import StrEnum

from datamimic_ce.authoring.domain.dm_json import DmJsonDocumentV1, iter_dm_json_nodes
from datamimic_ce.engine.dsl.api import EL_EXECUTE, ExecuteLanguage
from datamimic_ce.errors import GUIDANCE_LOOKUP_POINTER


class ScriptScope(StrEnum):
    """Named record scopes recognised by the authoring script contract."""

    CURRENT = "this"
    PARENT = "parent"


def scope_reference(scope: ScriptScope, field_name: str) -> str:
    """Return the canonical explicit reference to a field in ``scope``."""

    return f"{scope}.{field_name}"


def current_scope_reference(field_name: str) -> str:
    """Return the canonical explicit script reference for a current-scope field."""

    return scope_reference(ScriptScope.CURRENT, field_name)


def exact_scope_field_reference(script: str, scope: ScriptScope) -> str | None:
    """Return the field name when a script is exactly one explicit ``scope.field`` reference, else None.

    Foreign keys that carry a related record's actual key require an exact
    reference; arithmetic and other transforms can produce a different key.
    """

    try:
        body = ast.parse(script, mode="eval").body
    except SyntaxError:
        return None
    if isinstance(body, ast.Attribute) and isinstance(body.value, ast.Name) and body.value.id == scope:
        return body.attr
    return None


def is_exact_scope_field_reference(script: str, scope: ScriptScope, field_name: str) -> bool:
    """Return whether a script is exactly one explicit reference to ``scope.field_name``."""

    return exact_scope_field_reference(script, scope) == field_name


def references_current_scope_field(script: str, field_name: str) -> bool:
    """Return whether a script reads ``field_name`` from its current record scope.

    DATAMIMIC accepts both the explicit ``this.field`` spelling and the bare
    ``field`` spelling in the current scope. Syntax validity remains the
    compiler/runtime's responsibility; unparsable expressions simply provide no
    static evidence of a source read.
    """

    try:
        expression = ast.parse(script, mode="eval")
    except SyntaxError:
        return False
    return any(
        (isinstance(node, ast.Name) and node.id == field_name)
        or (
            isinstance(node, ast.Attribute)
            and node.attr == field_name
            and isinstance(node.value, ast.Name)
            and node.value.id == ScriptScope.CURRENT
        )
        for node in ast.walk(expression)
    )


# Python libraries loaded by <execute> into a bounded run (#332). The check refuses what a library of
# functions, classes and constants does not need: imports outside the data modules, file or dynamic-code
# builtins, and under rngSeed imports inside a body, which the seeded rebinding cannot reach (#359). It is no
# sandbox: the bounded child process and its private workspace stay the isolation boundary, and deterministic
# replay proves what static rules cannot.

# Modules a library may import: the data modules expressions already know, plus DATAMIMIC domain types.
ADMITTED_IMPORT_ROOTS = frozenset(
    {
        "__future__",
        "abc",
        "base64",
        "calendar",
        "collections",
        "dataclasses",
        "datetime",
        "decimal",
        "enum",
        "faker",
        "functools",
        "hashlib",
        "itertools",
        "json",
        "logging",
        "math",
        "numpy",
        "pandas",
        "random",
        "re",
        "statistics",
        "string",
        "typing",
        "uuid",
    }
)
ADMITTED_PACKAGES = ("datamimic_ce.domains",)


class LibraryRefusalReason(StrEnum):
    IMPORT_NOT_ADMITTED = "import_not_admitted"
    FILE_OR_DYNAMIC_CODE_BUILTIN = "file_or_dynamic_code_builtin"
    IMPORT_INSIDE_BODY_UNDER_SEED = "import_inside_body_under_seed"


@dataclass(frozen=True)
class LibraryRefusal:
    reason: LibraryRefusalReason
    line: int

    def message(self) -> str:
        """Static text that identifies the violated rule."""
        match self.reason:
            case LibraryRefusalReason.IMPORT_NOT_ADMITTED:
                rule = "imports a module outside the bounded library modules"
            case LibraryRefusalReason.FILE_OR_DYNAMIC_CODE_BUILTIN:
                rule = "uses a file or dynamic-code builtin (open, exec, eval, compile, __import__, getattr, ...)"
            case LibraryRefusalReason.IMPORT_INSIDE_BODY_UNDER_SEED:
                rule = "imports inside a function or class body, which <setup rngSeed> cannot seed"
        return f"Bounded Python library {rule}."

    def remediation(self) -> str:
        match self.reason:
            case LibraryRefusalReason.IMPORT_NOT_ADMITTED:
                return "Import only data modules such as random, datetime, math or datamimic_ce.domains."
            case LibraryRefusalReason.FILE_OR_DYNAMIC_CODE_BUILTIN:
                return (
                    "Pass data in from the model instead of reading files or building code at runtime; "
                    "call a module function with a builtin's name qualified, such as re.compile. "
                    f"{GUIDANCE_LOOKUP_POINTER}"
                )
            case LibraryRefusalReason.IMPORT_INSIDE_BODY_UNDER_SEED:
                return "Move the import to module level, where seeded runs rebind it to the run's stream."


# Calls whose result does not depend on the order in which they read a set argument. sorted, min and max lose this
# with key=: ties keep the set order.
_ORDER_FREE_CALLS = frozenset({"sorted", "len", "min", "max", "sum", "any", "all", "bool", "set", "frozenset"})
_KEYED_CALLS = frozenset({"sorted", "min", "max"})
# Conversions that keep the set order; an order-free call around them stays order-free: len(list(set(x))).
_ORDER_KEEPING_CALLS = frozenset({"list", "tuple"})
_SET_CONSTRUCTORS = frozenset({"set", "frozenset"})
_SET_PREDICATES = frozenset({"issubset", "issuperset", "isdisjoint"})
_DICT_VIEWS = frozenset({"keys", "items"})
_SET_OPERATORS = (ast.BitOr, ast.BitAnd, ast.Sub, ast.BitXor)
# Script attributes that hold one Python expression.
SCRIPT_PROPERTIES = ("script", "condition")


def _called_name(node: ast.AST | None) -> str | None:
    return node.func.id if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) else None


def _is_dict_view(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in _DICT_VIEWS
        and not node.args
    )


def _is_set(node: ast.AST) -> bool:
    if isinstance(node, ast.Set | ast.SetComp):
        return True
    if isinstance(node, ast.Call):
        return _called_name(node) in _SET_CONSTRUCTORS
    # d.keys() - e.keys() is a set too.
    return (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, _SET_OPERATORS)
        and any(_is_set(side) or _is_dict_view(side) for side in (node.left, node.right))
    )


def _has_fixed_order(node: ast.AST) -> bool:
    """A literal set of numbers iterates in the same order under every hash seed: a number hashes to its value."""
    elements: list[ast.expr] | None = None
    if isinstance(node, ast.Set):
        elements = node.elts
    elif (
        isinstance(node, ast.Call) and len(node.args) == 1 and isinstance(node.args[0], ast.List | ast.Tuple | ast.Set)
    ):
        elements = node.args[0].elts
    return elements is not None and all(
        isinstance(element, ast.Constant) and isinstance(element.value, int | float) for element in elements
    )


def _reads_order_free(node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    parent = parents.get(id(node))
    while isinstance(parent, ast.Call) and _called_name(parent) in _ORDER_KEEPING_CALLS:
        node, parent = parent, parents.get(id(parent))
    if isinstance(parent, ast.Compare | ast.UnaryOp) or (isinstance(parent, ast.BinOp) and _is_set(parent)):
        return True
    if isinstance(parent, ast.IfExp) and parent.test is node:
        return True
    # {...}.issubset(x) and x.issubset({...}) give a bool.
    if isinstance(parent, ast.Attribute) and parent.attr in _SET_PREDICATES:
        return True
    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Attribute) and parent.func.attr in _SET_PREDICATES:
        return True
    name = _called_name(parent)
    return (
        isinstance(parent, ast.Call)
        and name in _ORDER_FREE_CALLS
        and node in parent.args
        and not (name in _KEYED_CALLS and any(keyword.arg == "key" for keyword in parent.keywords))
    )


def iterates_a_set(script: str) -> bool:
    """Whether a script reads a set in an order-dependent way (#425). The order of a set of strings follows the
    process hash seed, which rngSeed does not fix. Membership tests, comparisons, set predicates and order-free calls
    such as sorted(...) or len(...) are safe; a set that is iterated, converted or returned is not. This is a lint
    hint, not a proof: a set held in a name or returned by a helper is not seen. Build replays every
    seeded model under other hash seeds, which lowers the chance that such a miss stays hidden; it cannot remove it."""
    try:
        tree = ast.parse(script, mode="eval")
    except SyntaxError:
        return False
    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    return any(
        _is_set(node) and not _has_fixed_order(node) and not _reads_order_free(node, parents) for node in ast.walk(tree)
    )


class ReplayCause(StrEnum):
    """What a seeded model contains that a replay is known to catch; the cause a failed replay names."""

    PYTHON_LIBRARY = "python_library"
    SET_ORDER = "set_order"
    OTHER = "other"

    def failure_message(self) -> str:
        """Static text for a replay that differed. It names a possible cause, because a model can have several, and
        never source text or values."""
        match self:
            case ReplayCause.PYTHON_LIBRARY:
                return (
                    "A seeded model that loads Python must replay identically, and this one did not. A possible "
                    "cause: a value drawn outside the seeded names, such as a module-level draw in the library."
                )
            case ReplayCause.SET_ORDER:
                return (
                    "A seeded model whose script iterates a set must replay identically, and this one did not. A "
                    "possible cause: the order of a set of strings changes with the process hash seed, which rngSeed "
                    "does not fix. Use sorted(...), a list or a tuple."
                )
            case ReplayCause.OTHER:
                return (
                    "A seeded model must replay identically, and this one did not. A possible cause: a set of strings "
                    "held in a name or returned by a helper, read in an order-dependent way. Its "
                    "order changes with the process hash seed, which rngSeed does not fix. Use sorted(...), a list or "
                    "a tuple."
                )


def replay_causes(entry: DmJsonDocumentV1, steps: tuple[DmJsonDocumentV1, ...] = ()) -> tuple[ReplayCause, ...]:
    """The causes a failed replay of a seeded model names, in a fixed order; OTHER when the model shows none, and
    empty for an unseeded model, which Build does not replay. The entry's seed governs every included step."""
    if entry.root.properties.get("rng_seed") is None:
        return ()
    nodes = [node for document in (entry, *steps) for node, _ in iter_dm_json_nodes(document)]
    causes = []
    if any(node.kind == EL_EXECUTE for node in nodes):
        causes.append(ReplayCause.PYTHON_LIBRARY)
    if any(
        isinstance(script := node.properties.get(name), str) and iterates_a_set(script)
        for node in nodes
        for name in SCRIPT_PROPERTIES
    ):
        causes.append(ReplayCause.SET_ORDER)
    return tuple(causes) or (ReplayCause.OTHER,)


def admits_python_library(language: str | None, *, target: str | None, script: str | None) -> bool:
    """Only Python from a file or inline text, without a client target or code computed by an expression."""
    if language is None or target is not None or script is not None:
        return False
    try:
        return ExecuteLanguage(language) is ExecuteLanguage.PYTHON
    except ValueError:
        return False


# Names the library check refuses; the import hook name is also read by the interpolation lint.
_BUILTINS_NAME = "__builtins__"
IMPORT_NAME = "__import__"
_REFUSED_NAMES = frozenset(
    {
        "open",
        "exec",
        "eval",
        "compile",
        IMPORT_NAME,
        _BUILTINS_NAME,
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
    }
)
_REFUSED_ATTRIBUTES = frozenset(
    {
        _BUILTINS_NAME,
        "__globals__",
        "__code__",
        "__subclasses__",
        "__loader__",
        "__spec__",
        "__getattribute__",
        "__self__",
        IMPORT_NAME,
        "open",
        "exec",
        "eval",
    }
)


def _imported_modules(node: ast.Import | ast.ImportFrom) -> tuple[str, ...]:
    if isinstance(node, ast.Import):
        return tuple(alias.name for alias in node.names)
    # A relative import has no module root to admit.
    return (node.module or "",) if node.level == 0 else ("",)


def _admitted(module: str) -> bool:
    return module.split(".")[0] in ADMITTED_IMPORT_ROOTS or any(
        module == package or module.startswith(package + ".") for package in ADMITTED_PACKAGES
    )


def python_library_refusal(source: str, *, seeded: bool) -> LibraryRefusal | None:
    """The earliest rule ``source`` breaks, or None. Unparseable source is left to the runtime's diagnostic."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    nested_imports = {
        id(inner)
        for body in ast.walk(tree)
        if isinstance(body, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        for inner in ast.walk(body)
        if isinstance(inner, (ast.Import, ast.ImportFrom))
    }
    refusals: list[LibraryRefusal] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if not all(_admitted(module) for module in _imported_modules(node)):
                refusals.append(LibraryRefusal(LibraryRefusalReason.IMPORT_NOT_ADMITTED, node.lineno))
            elif seeded and id(node) in nested_imports:
                refusals.append(LibraryRefusal(LibraryRefusalReason.IMPORT_INSIDE_BODY_UNDER_SEED, node.lineno))
            continue
        if isinstance(node, ast.Name):
            # Aliases reach builtins too. Even an imported `compile` can fall back to the builtin
            # after `del` or a failed import, so only the qualified `re.compile` is admitted.
            # Refuse computed attribute access too: aliases defeat a narrower rule.
            name = node.id
            refused = type(name) is str and name in _REFUSED_NAMES
        elif isinstance(node, ast.Attribute):
            # Introspection can reach the builtins, running code or the file loader.
            # Builtins can also be reached as attributes (print.__self__.open). Keep re.compile admitted.
            name = node.attr
            refused = type(name) is str and name in _REFUSED_ATTRIBUTES
        elif isinstance(node, ast.Constant):
            # Covers the literal key in module.__dict__["__builtins__"].
            value = node.value
            refused = type(value) is str and value == _BUILTINS_NAME
        else:
            continue
        if refused:
            refusals.append(LibraryRefusal(LibraryRefusalReason.FILE_OR_DYNAMIC_CODE_BUILTIN, node.lineno))
    return min(refusals, key=lambda refusal: refusal.line) if refusals else None


class PythonReferenceKind(StrEnum):
    SUBSCRIPT_READ = "subscript_read"
    ATTRIBUTE_READ = "attribute_read"
    GET_CALL = "get_call"


class PythonUnresolvedKind(StrEnum):
    DYNAMIC_BUILTIN = "dynamic_builtin"
    DYNAMIC_SUBSCRIPT = "dynamic_subscript"
    DYNAMIC_DICT_KEY = "dynamic_dict_key"
    UNPARSEABLE_PYTHON = "unparseable_python"


@dataclass(frozen=True, slots=True)
class PythonFieldHit:
    line: int
    function: str
    kind: PythonReferenceKind
    snippet: str


@dataclass(frozen=True, slots=True)
class PythonUnresolvedSite:
    line: int | None
    kind: PythonUnresolvedKind
    reason: str


_DYNAMIC_REFLECTION_BUILTINS = frozenset({"getattr", "setattr", "delattr", "eval", "exec"})
_KEY_LOOKUP_METHODS = frozenset({"get", "pop"})
_TYPING_GENERIC_NAMES = frozenset(
    {
        "Mapping",
        "MutableMapping",
        "Sequence",
        "MutableSequence",
        "Collection",
        "Iterable",
        "Iterator",
        "Callable",
        "Optional",
        "Union",
        "Literal",
        "Final",
        "ClassVar",
        "Annotated",
        "Counter",
        "dict",
        "list",
        "tuple",
        "set",
        "frozenset",
    }
)
_MAX_SNIPPET_CHARS = 120


@dataclass(frozen=True, slots=True)
class ExpressionFieldScan:
    """Static field-read result for one XML or Acceptance Python expression."""

    field_names: frozenset[str]
    unresolved_reason: str | None = None


def _comprehension_targets(tree: ast.AST) -> frozenset[str]:
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.comprehension):
            for target in ast.walk(node.target):
                if isinstance(target, ast.Name):
                    targets.add(target.id)
    return frozenset(targets)


def attribute_path(node: ast.Attribute) -> tuple[ast.Name, tuple[str, ...]] | None:
    parts = [node.attr]
    base = node.value
    while isinstance(base, ast.Attribute):
        parts.append(base.attr)
        base = base.value
    if not isinstance(base, ast.Name):
        return None
    return base, tuple(reversed(parts))


def scan_expression_fields(expression: str) -> ExpressionFieldScan:
    """Extract literal field reads from an expression and report unparseable or dynamic reads.

    Recognises ``this.f``, ``parent.f``, ``var.f``, bare ``f``, constant-string subscripts
    (``row['f']``) and ``.get('f')`` / ``.pop('f')`` calls. Never silently swallows syntax errors.
    """
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        return ExpressionFieldScan(frozenset(), unresolved_reason="Expression could not be parsed statically.")
    call_funcs = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    member_bases = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    loop_vars = _comprehension_targets(tree)
    names: set[str] = set()
    unresolved: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _DYNAMIC_REFLECTION_BUILTINS:
                unresolved.append(f"Dynamic call to {node.func.id}(...) cannot be resolved statically.")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _DYNAMIC_REFLECTION_BUILTINS:
                unresolved.append(f"Dynamic call to .{node.func.attr}(...) cannot be resolved statically.")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _KEY_LOOKUP_METHODS and node.args:
                key_arg = node.args[0]
                if isinstance(key_arg, ast.Constant) and isinstance(key_arg.value, str):
                    names.add(key_arg.value)
                else:
                    unresolved.append(
                        f"Call to .{node.func.attr}({ast.unparse(key_arg)}) with non-literal key "
                        "cannot be resolved statically."
                    )
        elif isinstance(node, ast.Subscript):
            if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                names.add(node.slice.value)
            elif not _is_static_index(node.slice):
                unresolved.append(
                    f"Subscript with non-literal key `{ast.unparse(node.slice)}` cannot be resolved statically."
                )
        elif isinstance(node, ast.Attribute) and id(node) not in call_funcs and id(node) not in member_bases:
            path = attribute_path(node)
            if path is not None:
                names.add(".".join(path[1]))
        elif (
            isinstance(node, ast.Name)
            and id(node) not in call_funcs
            and id(node) not in member_bases
            and node.id not in loop_vars
            and node.id != ScriptScope.CURRENT
            and node.id != ScriptScope.PARENT
        ):
            names.add(node.id)
    reason = unresolved[0] if unresolved else None
    return ExpressionFieldScan(frozenset(names), unresolved_reason=reason)


def referenced_field_names(expression: str) -> frozenset[str]:
    """Return statically extracted field names from an expression.

    Prefer ``scan_expression_fields`` when callers need explicit unresolved reporting.
    """
    return scan_expression_fields(expression).field_names


def _is_typing_alias_value(node: ast.expr) -> bool:
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        return node.value.id in _TYPING_GENERIC_NAMES
    return False


def _annotation_node_ids(tree: ast.Module) -> frozenset[int]:
    skipped: set[int] = set()

    def mark(root: ast.AST | None) -> None:
        if root is None:
            return
        for item in ast.walk(root):
            skipped.add(id(item))

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            mark(node.returns)
            for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                mark(arg.annotation)
            if node.args.vararg is not None:
                mark(node.args.vararg.annotation)
            if node.args.kwarg is not None:
                mark(node.args.kwarg.annotation)
        elif isinstance(node, ast.AnnAssign):
            mark(node.annotation)
        elif isinstance(node, ast.Assign) and _is_typing_alias_value(node.value):
            mark(node.value)
    return frozenset(skipped)


def _trimmed_line(lines: list[str], line: int) -> str:
    if 1 <= line <= len(lines):
        text = lines[line - 1].strip()
        return text if len(text) <= _MAX_SNIPPET_CHARS else text[: _MAX_SNIPPET_CHARS - 3] + "..."
    return ""


def _is_literal_str(node: ast.AST, allowed: frozenset[str]) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in allowed


def _is_static_index(node: ast.expr) -> bool:
    if isinstance(node, ast.Slice):
        return True
    return isinstance(node, ast.Constant) and isinstance(node.value, (str, int))


_MODULE_SCOPE_LABEL = "<module>"


def _scope_label(scope: tuple[str, ...]) -> str:
    return ".".join(scope) if scope else _MODULE_SCOPE_LABEL


def scan_python_script_for_fields(
    source: str, field_names: frozenset[str]
) -> tuple[tuple[PythonFieldHit, ...], tuple[PythonUnresolvedSite, ...]]:
    """Statically scan one Python helper for literal field reads and dynamic unresolved constructs."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return (), (
            PythonUnresolvedSite(
                line=exc.lineno,
                kind=PythonUnresolvedKind.UNPARSEABLE_PYTHON,
                reason="Python helper could not be parsed statically.",
            ),
        )
    lines = source.splitlines()
    annotation_ids = _annotation_node_ids(tree)
    hits: list[PythonFieldHit] = []
    unresolved: list[PythonUnresolvedSite] = []
    seen_hits: set[tuple[int, PythonReferenceKind]] = set()
    seen_unresolved: set[tuple[int | None, PythonUnresolvedKind, str]] = set()

    def record_hit(line: int, function: str, kind: PythonReferenceKind) -> None:
        key = (line, kind)
        if key not in seen_hits:
            seen_hits.add(key)
            hits.append(PythonFieldHit(line=line, function=function, kind=kind, snippet=_trimmed_line(lines, line)))

    def record_unresolved(line: int | None, kind: PythonUnresolvedKind, reason: str) -> None:
        key = (line, kind, reason)
        if key not in seen_unresolved:
            seen_unresolved.add(key)
            unresolved.append(PythonUnresolvedSite(line=line, kind=kind, reason=reason))

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        if id(node) in annotation_ids:
            return
        next_scope = (
            (*scope, node.name) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else scope
        )
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _DYNAMIC_REFLECTION_BUILTINS:
                record_unresolved(
                    node.lineno,
                    PythonUnresolvedKind.DYNAMIC_BUILTIN,
                    f"Dynamic call to {node.func.id}(...) cannot be resolved statically.",
                )
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _DYNAMIC_REFLECTION_BUILTINS:
                record_unresolved(
                    node.lineno,
                    PythonUnresolvedKind.DYNAMIC_BUILTIN,
                    f"Dynamic call to .{node.func.attr}(...) cannot be resolved statically.",
                )
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _KEY_LOOKUP_METHODS and node.args:
                key_arg = node.args[0]
                if _is_literal_str(key_arg, field_names):
                    record_hit(node.lineno, _scope_label(scope), PythonReferenceKind.GET_CALL)
                elif not (isinstance(key_arg, ast.Constant) and isinstance(key_arg.value, str)):
                    record_unresolved(
                        node.lineno,
                        PythonUnresolvedKind.DYNAMIC_SUBSCRIPT,
                        f"Call to .{node.func.attr}({ast.unparse(key_arg)}) with non-literal key "
                        "cannot be resolved statically.",
                    )
        elif isinstance(node, ast.Subscript):
            if _is_literal_str(node.slice, field_names):
                record_hit(node.lineno, _scope_label(scope), PythonReferenceKind.SUBSCRIPT_READ)
            elif not _is_static_index(node.slice):
                record_unresolved(
                    node.lineno,
                    PythonUnresolvedKind.DYNAMIC_SUBSCRIPT,
                    f"Subscript with non-literal key `{ast.unparse(node.slice)}` cannot be resolved statically.",
                )
        elif isinstance(node, ast.Attribute):
            if node.attr in field_names:
                record_hit(node.lineno, _scope_label(scope), PythonReferenceKind.ATTRIBUTE_READ)
        elif isinstance(node, ast.DictComp):
            if not (isinstance(node.key, ast.Constant) and isinstance(node.key.value, str)):
                record_unresolved(
                    node.lineno,
                    PythonUnresolvedKind.DYNAMIC_DICT_KEY,
                    f"Dynamic dict key `{ast.unparse(node.key)}` cannot be resolved statically.",
                )
        elif isinstance(node, ast.Dict):
            for key in node.keys:
                if key is None:
                    record_unresolved(
                        node.lineno,
                        PythonUnresolvedKind.DYNAMIC_DICT_KEY,
                        "Dict unpacking (**mapping) cannot be resolved statically.",
                    )
                elif not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                    record_unresolved(
                        node.lineno,
                        PythonUnresolvedKind.DYNAMIC_DICT_KEY,
                        f"Dynamic dict key `{ast.unparse(key)}` cannot be resolved statically.",
                    )
        for child in ast.iter_child_nodes(node):
            visit(child, next_scope)

    visit(tree, ())
    hits.sort(key=lambda item: (item.line, item.kind))
    unresolved.sort(key=lambda item: (item.line or 0, item.kind))
    return tuple(hits), tuple(unresolved)
