"""Bounded decimal arithmetic; never execute provider-generated Python code."""

from __future__ import annotations

import ast
import re
from decimal import Decimal, DecimalException, localcontext
from typing import Any

_INLINE = re.compile(
    r"([(+\-]*[0-9][0-9 .()+*\u00d7/\u00f7\u2212-]{0,160})\s*=\s*(-?\d+(?:\.\d+)?)"
)


def calculate(expression: str) -> Decimal:
    normalized = (
        expression.replace("\u00d7", "*").replace("\u00f7", "/").replace("\u2212", "-").strip()
    )
    if not normalized or len(normalized) > 200:
        raise ValueError("Expression length is outside the supported bound")
    tree = ast.parse(normalized, mode="eval")
    if len(list(ast.walk(tree))) > 48:
        raise ValueError("Expression is too complex")

    def visit(node: ast.AST, depth: int = 0) -> Decimal:
        if depth > 12:
            raise ValueError("Expression nesting is too deep")
        if isinstance(node, ast.Constant) and type(node.value) in {int, float}:
            value = Decimal(ast.get_source_segment(normalized, node) or "")
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd | ast.USub):
            operand = visit(node.operand, depth + 1)
            value = -operand if isinstance(node.op, ast.USub) else operand
        elif isinstance(node, ast.BinOp):
            left, right = visit(node.left, depth + 1), visit(node.right, depth + 1)
            if isinstance(node.op, ast.Add):
                value = left + right
            elif isinstance(node.op, ast.Sub):
                value = left - right
            elif isinstance(node.op, ast.Mult):
                value = left * right
            elif isinstance(node.op, ast.Div):
                value = left / right
            else:
                raise ValueError(
                    "Only addition, subtraction, multiplication and division are supported"
                )
        else:
            raise ValueError("Only numeric arithmetic is supported")
        if not value.is_finite() or abs(value) > Decimal("1e30"):
            raise ValueError("Numeric result is outside the supported bound")
        return value

    with localcontext() as context:
        context.prec = 40
        return visit(tree.body)


def check_calculation(expression: str, expected: str) -> dict[str, Any]:
    try:
        target = Decimal(expected)
        if not target.is_finite():
            raise ValueError("Expected value must be finite")
        actual = calculate(expression)
        valid = abs(actual - target) <= Decimal("1e-9") * max(Decimal(1), abs(target))
        return {
            "expression": expression,
            "expected": expected,
            "actual": str(actual),
            "valid": valid,
            "error": None if valid else "ARITHMETIC_MISMATCH",
        }
    except (ValueError, SyntaxError, DecimalException):
        return {
            "expression": expression,
            "expected": expected,
            "actual": None,
            "valid": False,
            "error": "ARITHMETIC_NOT_SUPPORTED",
        }


def inline_checks(text: str) -> list[dict[str, Any]]:
    return [
        check_calculation(match[1], match[2])
        for match in _INLINE.finditer(text)
        if any(
            operator in match[1] for operator in ("+", "-", "*", "/", "\u00d7", "\u00f7", "\u2212")
        )
    ][:8]
