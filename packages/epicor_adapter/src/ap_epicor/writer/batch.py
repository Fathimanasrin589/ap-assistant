"""The AP group (APInvGrp): create or open it, and always unlock it.

Owner: Person B. Filled by task #10 (feat/10-group-writer).

Epicor lets one session edit a group at a time (``ActiveUserID``). Rules:
- ``GetNewAPInvGrp`` -> ``OnChangeofApplyDate`` -> ``Update``. The parameter is
  ``NewApplyDate``: any other key clears the apply date.
- On the one allowed retry, open the group ID from the first attempt; never a second group.
- ``UnlockGroup`` (parameter ``InGroupID``) runs in ``finally`` on every path.
- Never ``GetByID`` a group just to read it: that locks it again.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ap_core.erp import ErpBatch
    from ap_epicor.client import EpicorClient


async def create_or_open_batch(
    client: EpicorClient,
    company: str,
    batch_id: str,
    apply_date: date,
    *,
    correlation_id: str,
) -> ErpBatch:
    """Open the group ``batch_id`` if it exists, otherwise create it with this apply date."""
    raise NotImplementedError("#10 (Person B): create_or_open_batch")


async def release_batch(
    client: EpicorClient, company: str, batch_id: str, *, correlation_id: str
) -> None:
    """``APInvGrpSvc/UnlockGroup``. A failure is a warning and an alert, never a job failure."""
    raise NotImplementedError("#10 (Person B): release_batch")


async def unlock_stale_groups(
    client: EpicorClient,
    company: str,
    group_ids: Sequence[str],
    *,
    correlation_id: str,
) -> None:
    """On startup: unlock the listed groups, but only those our API user still holds."""
    raise NotImplementedError("#10 (Person B): unlock_stale_groups")
