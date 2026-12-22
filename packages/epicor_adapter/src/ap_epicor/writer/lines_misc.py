"""Step 3a: non-PO lines (LineType M), each coded to an expense GL.

Owner: Person B. Filled by task #12 (feat/12-misc-lines-gl).

Per line: ``GetNewAPInvDtlMiscellaneous`` -> ``ChangeVendorQty`` -> ``ChangeUnitCost`` ->
``UpdateMaster``. Then override the default GL:
- don't call ``GetNewAPInvExp``: UpdateMaster already created the first distribution, and a
  second one causes a negative line variance;
- update **both** ``APInvExp`` and ``APInvExpTGLC`` with ``RowMod = "U"``, then UpdateMaster.

The GL account, Department and Product come from ``erp_resolution``; never chosen here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ap_core.model import CanonicalAPInvoice
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset


async def write_misc_lines(
    client: EpicorClient,
    ds: Tableset,
    invoice: CanonicalAPInvoice,
    *,
    correlation_id: str,
) -> Tableset:
    """Add every miscellaneous line with its GL allocation; return the saved tableset."""
    raise NotImplementedError("#12 (Person B): write_misc_lines")
