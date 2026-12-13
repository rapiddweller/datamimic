# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Print one CSV row per member permission. A missing witness requires review, not automatic removal."""

import ast
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from mypy.build import build
from mypy.main import process_options
from mypy.nodes import ARG_POS, CallExpr, IndexExpr, MemberExpr, RefExpr, TypeInfo, Var
from mypy.server.subexpr import get_subexpressions
from mypy.types import CallableType, Instance, TypedDictType, UnionType, get_proper_type

AUDIENCE: dict[tuple[str, str | None], str] = {
    ("resources", None): "examples",
    ("interfaces-bundle", None): "packaging",
    ("runtime", "RandomSource"): "dynamic extension",
}


def main() -> None:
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
    bindings = {}
    for contract in contracts.values():
        for declaration in contract.get("types", []):
            if "binding" in declaration:
                module, name = declaration["binding"].split(":")
                if module in result.files and name in result.files[module].names:
                    symbol = result.files[module].names[name].node
                    if symbol is not None:
                        bindings[contract["id"], declaration["name"]] = symbol.fullname
    evidence: dict[tuple[str, str, str], set[tuple[str, str]]] = defaultdict(set)
    for source in sources:
        tree = result.files[source.module]
        path = Path(tree.path).resolve().relative_to(Path.cwd())
        consumer = next(contracts[p]["id"] for p in path.parents if p in contracts)
        contexts = {
            (
                node.context_expr.lineno,
                node.context_expr.col_offset,
                node.context_expr.end_lineno,
                node.context_expr.end_col_offset,
            )
            for node in ast.walk(ast.parse(path.read_bytes()))
            if isinstance(node, ast.withitem)
        }
        for expr in get_subexpressions(tree):
            site = f"{path}:{expr.line}"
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
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["consumer", "owner", "type", "member", "purpose", "audience", "evidence", "site"])
    for _, contract in sorted(contracts.items()):
        consumer = contract["id"]
        for requirement in contract.get("requires", []):
            owner = requirement["component"]
            for use in requirement.get("uses", []):
                name = use["type"]
                audience = AUDIENCE.get((consumer, name), AUDIENCE.get((consumer, None), "production"))
                for member in use["members"]:
                    key = consumer, bindings[owner, name], member
                    kind, site = min(evidence[key], default=("unresolved", ""))
                    writer.writerow([consumer, owner, name, member, requirement["rationale"], audience, kind, site])


if __name__ == "__main__":
    main()
