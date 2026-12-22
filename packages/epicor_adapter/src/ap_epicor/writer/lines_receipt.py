"""Step 3b: PO receipt lines (LineType R) billed from uninvoiced receipts.

Owner: Person A. Filled by task #16 (feat/16-receipt-lines).

Sequence: ``GetAPUninvoicedReceipts`` -> ``SelectUninvoicedRcptLines`` ->
``InvokeInvoiceSelectedLines``. The GL goes to Purchase Accruals (``222005|||LB``)
automatically; no GL choice is needed. Only the receipt lines matched in ``erp_resolution``
are selected.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset


async def write_receipt_lines(
    client: EpicorClient,
    ds: Tableset,
    invoice: CanonicalAPInvoice,
    *,
    correlation_id: str,
) -> Tableset:
    """Bill the matched receipt lines onto the invoice; return the saved tableset."""
    raise NotImplementedError("#16 (Person A): write_receipt_lines")
