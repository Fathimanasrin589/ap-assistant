"""Step 5: verify the saved invoice with GetByID.

Owner: Person B. Filled by task #18 (feat/18-verify).

An invoice counts as imported only when the header ``DocInvoiceVariance`` and every line
``DocVariance`` are 0.00 (compared with ``money.amounts_equal``). This runs before the group is
unlocked.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ap_epicor.client import EpicorClient


@dataclass(frozen=True)
class VarianceCheck:
    """The variances read back from Epicor. Missing values stay None, never 0."""

    header_variance: Decimal | None
    line_variances: tuple[Decimal | None, ...]

    @property
    def balanced(self) -> bool:
        """True only when the header and every line variance are exactly 0.00."""
        raise NotImplementedError("#18 (Person B): VarianceCheck.balanced")


async def verify_invoice(
    client: EpicorClient,
    company: str,
    vendor_num: int,
    invoice_num: str,
    *,
    correlation_id: str,
) -> VarianceCheck:
    """``APInvoiceSvc/GetByID`` and read the header and line variances."""
    raise NotImplementedError("#18 (Person B): verify_invoice")
