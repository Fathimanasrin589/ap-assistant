"""Money rules (CLAUDE.md non-negotiables). Decimal only, quantized to the ISO-4217 minor unit.

- Never use ``float`` for money: not in code, not in arithmetic, not in comparisons.
- Compare amounts only after quantizing both sides to the currency precision
  (:func:`amounts_equal`).
- Rounding is ROUND_HALF_UP.
- Invoice amounts are unsigned. A credit note is a document kind, not a negative amount.

Copied from recon-assistant's ``recon_core.money`` (without the bank-statement direction
helpers).
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

#: ISO-4217 minor units that differ from the default of 2 decimals.
_EXPONENT_OVERRIDES: dict[str, int] = {
    # three decimals
    "BHD": 3, "IQD": 3, "JOD": 3, "KWD": 3, "LYD": 3, "OMR": 3, "TND": 3,
    # zero decimals
    "BIF": 0, "CLP": 0, "DJF": 0, "GNF": 0, "ISK": 0, "JPY": 0, "KMF": 0, "KRW": 0,
    "PYG": 0, "RWF": 0, "UGX": 0, "UYI": 0, "VND": 0, "VUV": 0, "XAF": 0, "XOF": 0, "XPF": 0,
}  # fmt: skip

DEFAULT_EXPONENT = 2


def currency_exponent(currency: str) -> int:
    """Number of decimals for ``currency`` (AED/USD/EUR -> 2, KWD/BHD/OMR -> 3, JPY -> 0).

    Surrounding spaces and case are ignored.
    """
    return _EXPONENT_OVERRIDES.get(currency.strip().upper(), DEFAULT_EXPONENT)


def quantum(currency: str) -> Decimal:
    """Smallest unit of ``currency`` as a Decimal, e.g. Decimal('0.01')."""
    return Decimal(1).scaleb(-currency_exponent(currency))


def to_decimal(value: object) -> Decimal:
    """Convert int / str / Decimal to Decimal. Floats and bools are refused."""
    if isinstance(value, bool):
        raise TypeError("bool is not a monetary amount")
    if isinstance(value, float):
        raise TypeError("float is not allowed for money; pass a str or Decimal")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int | str):
        try:
            result = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError(f"not a decimal amount: {value!r}") from exc
    else:
        raise TypeError(f"unsupported money type: {type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"amount must be finite: {value!r}")
    return result


def quantize(amount: Decimal, currency: str) -> Decimal:
    """Round ``amount`` to the currency precision with ROUND_HALF_UP.

    The decimal context precision is raised to what the amount needs, so a very large
    amount is quantized instead of raising InvalidOperation.
    """
    exponent = currency_exponent(currency)
    needed = max(amount.adjusted(), 0) + exponent + 2
    with localcontext() as context:
        context.prec = max(context.prec, needed)
        return amount.quantize(quantum(currency), rounding=ROUND_HALF_UP)


def amounts_equal(a: Decimal, b: Decimal, currency: str) -> bool:
    """Equality after quantizing both sides to the currency precision."""
    return quantize(a, currency) == quantize(b, currency)


def is_zero(amount: Decimal, currency: str) -> bool:
    """True when ``amount`` is 0 at the currency precision (e.g. an ERP variance)."""
    return quantize(amount, currency) == 0


def format_amount(amount: Decimal, currency: str) -> str:
    """Fixed-point string at currency precision, e.g. '1050.00'."""
    return f"{quantize(amount, currency):f}"


def total(amounts: Iterable[Decimal]) -> Decimal:
    """Exact Decimal sum (never ``sum()`` over floats)."""
    result = Decimal(0)
    for amount in amounts:
        result += amount
    return result
