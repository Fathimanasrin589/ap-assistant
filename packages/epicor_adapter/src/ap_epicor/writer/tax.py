"""Step 4: tax rows (APInvTax), manual for now.

Owner: Person B. Filled by task #17 (feat/17-tax-writer).

Saving lines can make Epicor add APInvTax rows itself (from the supplier's tax setup or the
PO). So read ``ds.APInvTax`` first:
- no rows -> add the manual row: ``GetNewAPInvTax`` -> ``ChangeTaxCode`` -> ``ChangeTaxAmt``
  -> ``UpdateMaster``, with the user-confirmed code and the printed amount (0.00 for
  zero-rated and exempt);
- a row equal to the printed tax -> keep it, add nothing;
- a row with another amount -> stop with ErpPartialWriteError. Without this check VAT can be
  written twice.

``TaxMode.CALCULATED`` (Epicor calculates from the tax region) raises NotImplementedError.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset


async def write_tax(
    client: EpicorClient,
    ds: Tableset,
    invoice: CanonicalAPInvoice,
    *,
    correlation_id: str,
) -> Tableset:
    """Make the invoice's tax rows match the extracted tax; return the saved tableset."""
    raise NotImplementedError("#17 (Person B): write_tax")
