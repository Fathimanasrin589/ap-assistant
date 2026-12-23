"""Map ISO currency codes to Epicor currency codes.

Owner: Person A. Filled by task #8 (feat/8-lookups).

Epicor keys a currency by ``CurrencyCode``, not by the ISO ``CurrencyID`` (in LB, USD is
``"0"``, EUR ``"1"``, AED ``"AED"``; step 0 finding 2). The map comes from
``GET Erp.BO.CurrencySvc/Currencies`` (``lookups.get_currencies``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ap_core.erp import ErpCurrency


def currency_map(currencies: Iterable[ErpCurrency]) -> dict[str, str]:
    """{ISO code: Epicor CurrencyCode} from the company's currency list."""
    return {c.iso_code.upper(): c.erp_code for c in currencies}


def epicor_currency_code(iso_code: str, iso_to_epicor: Mapping[str, str]) -> str | None:
    """The Epicor CurrencyCode for an ISO code, or None when the company has none.

    Case and surrounding spaces are ignored. Never guessed: an unknown code gives None.
    """
    return iso_to_epicor.get(iso_code.strip().upper())
