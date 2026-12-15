# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Report CE permissions and their static witnesses. Review missing evidence before changing any grant."""

import argparse
import ast
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from mypy.build import BuildResult, build
from mypy.main import process_options
from mypy.nodes import ARG_POS, CallExpr, ImportFrom, IndexExpr, MemberExpr, MypyFile, RefExpr, TypeInfo, Var
from mypy.server.subexpr import get_subexpressions
from mypy.types import CallableType, Instance, TypedDictType, UnionType, get_proper_type
from mypy.util import correct_relative_import

AUDIENCE: dict[tuple[str, str | None], str] = {
    ("resources", None): "examples",
    ("interfaces-bundle", None): "packaging",
    ("runtime", "RandomSource"): "dynamic extension",
}


Contracts = dict[Path, dict[str, Any]]
Evidence = dict[tuple[str, str, str], set[tuple[str, str]]]


def _symbol(result: BuildResult, module: str, name: str) -> str:
    tree = result.files.get(module)
    symbol = tree.names.get(name) if tree else None
    return symbol.node.fullname if symbol and symbol.node else ""


def _operation_definition(result: BuildResult, binding: str) -> str:
    module, name = binding.split(":")
    target = _symbol(result, module, name)
    if target:
        # A facade can publish a static method as a module variable (DSL column_names).
        node = result.files[module].names[name].node
        if isinstance(node, Var) and isinstance(node.type, CallableType) and node.type.definition:
            return node.type.definition.fullname
    return target


def _imports(tree: MypyFile, path: Path, result: BuildResult, consumer: str, sites: Evidence) -> None:
    for imp in tree.imports:
        if not isinstance(imp, ImportFrom):
            continue
        module, ok = correct_relative_import(tree.fullname, imp.relative, imp.id, path.name == "__init__.py")
        if not ok:
            continue
        for name, _ in imp.names:
            target = _symbol(result, module, name)
            if target:
                sites[consumer, target, ""].add(("import", f"{path.as_posix()}:{imp.line}"))


def _type_sites(expr: CallExpr | MemberExpr, result: BuildResult, sites: Evidence, consumer: str, site: str) -> None:
    # Returned objects and protocols can cross a boundary without a named import.
    value = get_proper_type(result.types.get(expr))
    if value is None:
        return
    for item in value.items if isinstance(value, UnionType) else [value]:
        item = get_proper_type(item)
        if isinstance(item, Instance):
            mode = "possible-result" if isinstance(value, UnionType) else "result"
            sites[consumer, item.type.fullname, ""].add((mode, site))
    if not isinstance(expr, CallExpr):
        return
    callee = get_proper_type(result.types.get(expr.callee))
    if not isinstance(callee, CallableType):
        return
    for i, kind in enumerate(expr.arg_kinds):
        if kind == ARG_POS and i < len(callee.arg_types) and callee.arg_kinds[i].is_positional():
            formal = get_proper_type(callee.arg_types[i])
            if isinstance(formal, Instance):
                sites[consumer, formal.type.fullname, ""].add(("parameter", site))


def _witness(sites: Evidence, consumer: str, target: str, members: list[str]) -> tuple[str, str, str]:
    candidates = [
        (mode, site, member) for member in ["", *members] for mode, site in sites.get((consumer, target, member), ())
    ]
    # A direct reference is stronger than an inferred receiver. An import alone
    # cannot prove a call, even when the facade deliberately re-exports a symbol.
    priority = (
        "call",
        "reference",
        "typed",
        "class",
        "with",
        "key",
        "constructor",
        "result",
        "parameter",
        "union",
        "possible-result",
        "import",
    )
    return min(candidates, key=lambda x: (priority.index(x[0]), x[1:]), default=("unresolved", "", ""))


def _write_inventory(
    contracts: Contracts, result: BuildResult, sites: Evidence, signatures: dict[str, tuple[str, str]], public: bool
) -> None:
    declarations = {}
    for c in contracts.values():
        for port in c.get("provides", []):
            for op in port["operations"]:
                declarations[c["id"], "operation", f"{port['id']}.{op['name']}"] = op
        for kind in ("type", "constant"):
            for item in c.get(kind + "s", []):
                declarations[c["id"], kind, item["name"]] = item

    writer = csv.writer(sys.stdout, lineterminator="\n")
    if public:
        identity_fields = ["consumer", "owner", "kind", "grant", "binding", "definition"]
        signature_fields = ["inputs", "output", "contract_signature"]
        writer.writerow([*identity_fields, *signature_fields, "purpose", "audience", "evidence", "site", "member"])
    else:
        writer.writerow(["consumer", "owner", "type", "member", "purpose", "audience", "evidence", "site"])
    for _, contract in sorted(contracts.items()):
        consumer = contract["id"]
        for requirement in contract.get("requires", []):
            owner = requirement["component"]
            purpose = requirement["rationale"]
            grants = [("type", use["type"], use["members"]) for use in requirement.get("uses", [])]
            if public:
                grants.extend(("operation", name, []) for name in requirement["through"])
                grants.extend(("constant", name, []) for name in requirement.get("constants", []))
            for kind, name, members in grants:
                declaration = declarations[owner, kind, name]
                binding = declaration["binding"]
                target = _symbol(result, *binding.split(":"))
                audience = AUDIENCE.get((consumer, name), AUDIENCE.get((consumer, None), "production"))
                if not public:
                    for member in members:
                        mode, site = min(sites.get((consumer, target, member), ()), default=("unresolved", ""))
                        writer.writerow([consumer, owner, name, member, purpose, audience, mode, site])
                    continue
                definition = _operation_definition(result, binding) if kind == "operation" else target
                inputs, output = signatures.get(definition, ("", "")) if kind == "operation" else ("", "")
                signature = json.dumps(declaration["signature"], sort_keys=True) if "signature" in declaration else ""
                identity = [consumer, owner, kind, name, binding, definition]
                witness = _witness(sites, consumer, target, members)
                writer.writerow([*identity, inputs, output, signature, purpose, audience, *witness])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--public", action="store_true", help="Report operation, type and constant grants instead of members."
    )
    args = parser.parse_args()
    contracts = {
        p.parent: json.loads(p.read_text())
        for p in [Path(".archkeel.json"), *Path("datamimic_ce").rglob(".archkeel.json")]
    }
    # 3.12 includes the conditional RandomSource.binomialvariate script binding.
    sources, options = process_options(["--check-untyped-defs", "--python-version", "3.12", "datamimic_ce"])
    options.export_types = options.preserve_asts = True
    options.incremental = False
    result = build(sources, options)
    for diagnostic in result.errors:
        print(diagnostic, file=sys.stderr)
    signatures: dict[str, tuple[str, str]] = {}
    evidence: Evidence = defaultdict(set)
    for source in sources:
        tree = result.files[source.module]
        path = Path(tree.path).resolve().relative_to(Path.cwd())
        consumer = next(contracts[p]["id"] for p in path.parents if p in contracts)
        syntax = ast.parse(path.read_bytes())
        if args.public:
            _imports(tree, path, result, consumer, evidence)
            for node in syntax.body:
                prefix = f"{source.module}.{node.name}" if isinstance(node, ast.ClassDef) else source.module
                for function in node.body if isinstance(node, ast.ClassDef) else [node]:
                    if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        signatures[f"{prefix}.{function.name}"] = (
                            ast.unparse(function.args),
                            ast.unparse(function.returns) if function.returns else "",
                        )
        contexts = {
            (
                node.context_expr.lineno,
                node.context_expr.col_offset,
                node.context_expr.end_lineno,
                node.context_expr.end_col_offset,
            )
            for node in ast.walk(syntax)
            if isinstance(node, ast.withitem)
        }
        for expr in get_subexpressions(tree):
            site = f"{path.as_posix()}:{expr.line}"
            if args.public:
                if isinstance(expr, (CallExpr, MemberExpr)):
                    _type_sites(expr, result, evidence, consumer, site)
                ref = expr.callee if isinstance(expr, CallExpr) else expr
                if isinstance(ref, RefExpr) and ref.node and ref.node.fullname:
                    kind = "call" if isinstance(expr, CallExpr) else "reference"
                    evidence[consumer, ref.node.fullname, ""].add((kind, f"{path.as_posix()}:{ref.line}"))
            if (expr.line, expr.column, expr.end_line, expr.end_column) in contexts:
                context = get_proper_type(result.types.get(expr))
                if isinstance(context, Instance):
                    for method in ("__enter__", "__exit__"):
                        evidence[consumer, context.type.fullname, method].add(("with", site))
            if isinstance(expr, IndexExpr) and isinstance(expr.index, RefExpr) and isinstance(expr.index.node, Var):
                mapping = get_proper_type(result.types.get(expr.base))
                field = expr.index.node.final_value
                if isinstance(mapping, TypedDictType) and isinstance(field, str) and field in mapping.items:
                    evidence[consumer, mapping.fallback.type.fullname, field].add(("key", site))
            if isinstance(expr, CallExpr):
                callee = get_proper_type(result.types.get(expr.callee))
                if isinstance(callee, CallableType) and callee.is_type_obj():
                    for index, arg in enumerate(expr.arg_names):
                        if expr.arg_kinds[index] == ARG_POS and index < len(callee.arg_names):
                            arg = callee.arg_names[index]
                        if arg:
                            evidence[consumer, callee.type_object().fullname, arg].add(("constructor", site))
            if not isinstance(expr, MemberExpr):
                continue
            if isinstance(expr.expr, RefExpr) and isinstance(expr.expr.node, TypeInfo):
                evidence[consumer, expr.expr.node.fullname, expr.name].add(("class", site))
            receiver = get_proper_type(result.types.get(expr.expr))
            if receiver is None:
                continue
            for item in receiver.items if isinstance(receiver, UnionType) else [receiver]:
                item = get_proper_type(item)
                if isinstance(item, CallableType) and item.is_type_obj():
                    item = get_proper_type(item.ret_type)
                if not isinstance(item, Instance):
                    continue
                for base in item.type.mro:
                    kind = "union" if isinstance(receiver, UnionType) else "typed"
                    evidence[consumer, base.fullname, expr.name].add((kind, site))
    _write_inventory(contracts, result, evidence, signatures, args.public)


if __name__ == "__main__":
    main()
