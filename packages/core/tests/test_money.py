from decimal import Decimal

import pytest

from ap_core.money import (
    amounts_equal,
    currency_exponent,
    format_amount,
    is_zero,
    quantize,
    to_decimal,
    total,
)


@pytest.mark.parametrize(
    ("currency", "decimals"), [("AED", 2), ("usd", 2), (" KWD", 3), ("BHD", 3), ("JPY", 0)]
)
def test_currency_exponent(currency: str, decimals: int) -> None:
    assert currency_exponent(currency) == decimals


def test_floats_and_bools_are_refused() -> None:
    with pytest.raises(TypeError):
        to_decimal(1.5)
    with pytest.raises(TypeError):
        to_decimal(True)


@pytest.mark.parametrize("value", ["abc", "NaN", "Infinity"])
def test_non_amounts_are_refused(value: str) -> None:
    with pytest.raises(ValueError, match="amount"):
        to_decimal(value)


def test_round_half_up() -> None:
    assert quantize(Decimal("2.345"), "AED") == Decimal("2.35")
    assert quantize(Decimal("2.3445"), "KWD") == Decimal("2.345")


def test_amounts_equal_uses_currency_precision() -> None:
    assert amounts_equal(Decimal("1050.004"), Decimal("1050.00"), "AED")
    assert not amounts_equal(Decimal("1050.01"), Decimal("1050.00"), "AED")


def test_is_zero_for_a_variance() -> None:
    assert is_zero(Decimal("0.004"), "AED")
    assert not is_zero(Decimal("-0.01"), "AED")


def test_very_large_amount_is_quantized() -> None:
    assert quantize(Decimal("1E+30"), "AED") == Decimal("1E+30")


def test_format_and_total() -> None:
    assert format_amount(Decimal("1050"), "AED") == "1050.00"
    assert total([Decimal("0.10"), Decimal("0.20")]) == Decimal("0.30")
