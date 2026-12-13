"""Parsing for target call syntax shared by linting and exporter routing."""

import ast
from typing import TypedDict


class TargetCall(TypedDict):
    """Literal syntax before checking that the target names an exporter or client."""

    function_name: object
    params: dict[str, object] | None


def _dotted_name(node: ast.expr) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        raise ValueError("Unsupported function type in function call.")
    parts.append(node.id)
    return ".".join(reversed(parts))


def parse_function_string(function_string: str) -> list[TargetCall]:
    parsed_functions: list[TargetCall] = []
    if function_string.strip() == "" or all(char in ", " for char in function_string):
        return parsed_functions

    try:
        module = ast.parse(f"[{function_string}]", mode="eval")
    except SyntaxError as e:
        raise ValueError(f"Error parsing function string: {e}") from e

    if not isinstance(module.body, ast.List):
        raise ValueError("Function string is not a valid list of function calls.")

    for element in module.body.elts:
        if isinstance(element, ast.Call):
            function_name = _dotted_name(element.func)
            if element.args:
                raise ValueError(f"Parameters of target '{function_name}' must be named explicitly.")
            params: dict[str, object] = {}
            for keyword in element.keywords:
                key = keyword.arg
                if key is None:
                    raise ValueError("Target parameters must be named explicitly.")
                if key in params:
                    raise ValueError(f"Duplicate target parameter '{key}' in '{function_name}'.")
                try:
                    value = ast.literal_eval(keyword.value)
                except (ValueError, SyntaxError):
                    raise ValueError(f"Non-literal parameter found: {keyword.value}") from None
                params[key] = value

            parsed_functions.append({"function_name": function_name, "params": params})
        elif isinstance(element, (ast.Attribute, ast.Name)):
            parsed_functions.append({"function_name": _dotted_name(element), "params": None})
        elif isinstance(element, ast.Constant):
            # Reject this while the AST still distinguishes a literal from an attribute.
            if isinstance(element.value, str) and "." in element.value:
                raise ValueError("A client operation requires an unquoted client.operation target.")
            parsed_functions.append({"function_name": element.value, "params": None})
        else:
            try:
                value = ast.literal_eval(element)
                parsed_functions.append({"function_name": str(value), "params": None})
            except (ValueError, SyntaxError):
                raise ValueError("Unsupported expression in function string.") from None

    return parsed_functions
