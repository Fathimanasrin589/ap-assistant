"""Map ISO currency codes to Epicor currency codes.

Owner: Person A. Filled by task #8 (feat/8-lookups).

Epicor keys a currency by ``CurrencyCode``, not by the ISO ``CurrencyID`` (in LB, USD is
``"0"``). The map comes from ``GET Erp.BO.CurrencySvc/Currencies``.
"""

from __future__ import annotations

from collections.abc import Mapping


def epicor_currency_code(iso_code: str, iso_to_epicor: Mapping[str, str]) -> str | None:
    """The Epicor CurrencyCode for an ISO code, or None when the company has none."""
    raise NotImplementedError("#8 (Person A): epicor_currency_code")
