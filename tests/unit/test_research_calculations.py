from __future__ import annotations

from decimal import Decimal

import pytest
from nexus_core.research.calculations import calculate, check_calculation, inline_checks


def test_decimal_threshold_transform_and_denominator_are_checked() -> None:
    assert calculate("10 * 0.8 + 7") == Decimal("15.0")
    assert not check_calculation("10 * 0.8 + 7", "7.8")["valid"]
    assert check_calculation("80 / 9950", "0.008040201005")["valid"]
    assert not check_calculation("80 / 9950", "0.8")["valid"]
    assert calculate("0.1 + 0.2") == Decimal("0.3")


@pytest.mark.parametrize(
    "expression",
    ["__import__('os')", "(1).__class__", "2 ** 100000", "[1]", "True", "1/0", "1e300"],
)
def test_arithmetic_rejects_code_and_unbounded_operations(expression: str) -> None:
    assert check_calculation(expression, "1")["valid"] is False


def test_explicit_inline_equality_is_checked_without_interpreting_prose() -> None:
    checks = inline_checks("阈值为 10\u00d7 0.8+7=7.8, 需要核验。")
    assert len(checks) == 1
    assert checks[0]["actual"] == "15.0"
    assert checks[0]["valid"] is False
    assert inline_checks("需要核验实验条件, 不包含算式。") == []
    assert inline_checks("(10+7)*0.8=13.6")[0]["valid"] is True
