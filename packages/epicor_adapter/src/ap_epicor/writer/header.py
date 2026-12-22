"""Step 2: the invoice header (APInvHed).

Owner: Person B. Filled by task #11 (feat/11-header-writer).

Sequence: ``GetNewAPInvHedInvoice`` -> ``ChangeVendorID`` -> (foreign currency:
``ChangeCurrencyMaster`` with ``ProposedCurrencyCode`` and ``vRateGrpCode``) ->
``ChangeInvoiceDate`` -> ``ChangeInvoiceVendorAmt`` -> ``UpdateMaster``.

Set ``InvoiceNum`` directly on ``APInvHed[0]`` before ``UpdateMaster``:
``ChangeInvoiceNumber`` only renames a saved invoice. Once ``UpdateMaster`` has saved the
header, a later definite failure is a partial write (ErpPartialWriteError); an unknown outcome
stays ErpAmbiguousError.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset


async def write_header(
    client: EpicorClient,
    invoice: CanonicalAPInvoice,
    *,
    correlation_id: str,
) -> Tableset:
    """Create and save the header in the invoice's group; return the saved tableset."""
    raise NotImplementedError("#11 (Person B): write_header")
