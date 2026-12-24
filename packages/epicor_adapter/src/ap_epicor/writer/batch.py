"""The AP group (APInvGrp): create or open it, and always unlock it.

Owner: Person B. Task #10 (feat/10-group-writer).

Epicor lets one session edit a group at a time (``ActiveUserID``). Rules:
- ``GetNewAPInvGrp`` -> ``OnChangeofApplyDate`` -> ``Update``. The parameter is
  ``NewApplyDate``: any other key clears the apply date.
- On the one allowed retry, open the group ID from the first attempt; never a second group.
- ``UnlockGroup`` (parameter ``InGroupID``) runs in ``finally`` on every path.
- Never ``GetByID`` a group just to read it: that locks it again. Groups are read as a list.
- Never unlock a group another user holds.

Tested with a second Epicor user (#33): Lock Group puts that user's name in ``ActiveUserID``, and
the group is refused here. Epicor itself also refuses a new invoice in the group and the unlock
(HTTP 400), so a lock made after our check is respected too.

Creating a group locks it to the API user. An existing group is used without locking it: step 0
(#5) saved invoices in an unlocked group, and Epicor's lock call is not proven yet.

An empty ``ActiveUserID`` does not prove that nobody works in the group (step 0, finding 8), and
a person who signs in with the API's own login cannot be told apart from the API.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date
from typing import TYPE_CHECKING, Any

from ap_core.erp import ErpBatch
from ap_core.errors import ErpError, ErpRejectedError
from ap_epicor.lookups import odata_string
from ap_epicor.tableset import ds_of, first

if TYPE_CHECKING:
    from ap_epicor.client import EpicorClient

log = logging.getLogger(__name__)

SERVICE = "Erp.BO.APInvGrpSvc"
TABLE = "APInvGrp"
GROUP_SELECT = "GroupID,ApplyDate,FiscalYear,FiscalPeriod,ActiveUserID,PostInProcess"


def _same(left: str, right: str) -> bool:
    """Epicor ids and user names, compared without case or outer spaces."""
    return left.strip().casefold() == right.strip().casefold()


def _to_batch(row: dict[str, Any]) -> ErpBatch:
    apply_date = row.get("ApplyDate")
    return ErpBatch(
        batch_id=str(row.get("GroupID") or "").strip(),
        # "2026-12-23T00:00:00Z": only the day counts, never shifted by a time zone.
        apply_date=date.fromisoformat(str(apply_date)[:10]) if apply_date else None,
        fiscal_year=row.get("FiscalYear"),
        fiscal_period=row.get("FiscalPeriod"),
        locked_by=str(row.get("ActiveUserID") or "").strip() or None,
        posting_in_process=bool(row.get("PostInProcess")),
    )


async def _find_group(
    client: EpicorClient, batch_id: str, *, correlation_id: str
) -> ErpBatch | None:
    """The group as Epicor lists it, or None. A list read, so it never locks the group."""
    data = await client.get(
        SERVICE,
        "APInvGrps",
        params={"$filter": f"GroupID eq {odata_string(batch_id)}", "$select": GROUP_SELECT},
        correlation_id=correlation_id,
    )
    value = data.get("value")
    if not isinstance(value, list):
        # Without a list we can't say "no such group": creating one could be a second group.
        raise ErpRejectedError(
            "Epicor's group list has no value",
            user_message="Epicor gave an unexpected answer about the AP group. Try again.",
            correlation_id=correlation_id,
        )
    for row in value:
        batch = _to_batch(row)
        if _same(batch.batch_id, batch_id):
            return batch
    return None


def _held_by_other(client: EpicorClient, batch: ErpBatch) -> bool:
    return batch.locked_by is not None and not _same(batch.locked_by, client.username)


def _check_usable(
    client: EpicorClient, batch: ErpBatch, apply_date: date, *, correlation_id: str
) -> None:
    """Raise ErpRejectedError when the existing group must not take this invoice."""
    problem = None
    if batch.posting_in_process:
        problem = "is being posted. Choose another group."
    elif _held_by_other(client, batch):
        problem = (
            f"is open in {batch.locked_by}'s session. "
            "Ask them to close it, or choose another group."
        )
    elif batch.apply_date != apply_date:
        found = f"apply date {batch.apply_date}" if batch.apply_date else "no apply date"
        problem = (
            f"has {found}, but {apply_date.isoformat()} was approved. "
            "Choose another group or approve the group's date."
        )
    if problem:
        raise ErpRejectedError(
            f"AP group {batch.batch_id} cannot be used",
            user_message=f"AP group {batch.batch_id} {problem}",
            correlation_id=correlation_id,
        )


async def create_or_open_batch(
    client: EpicorClient,
    company: str,
    batch_id: str,
    apply_date: date,
    *,
    correlation_id: str,
) -> ErpBatch:
    """Open the group ``batch_id`` if it exists, otherwise create it with this apply date.

    Raises ErpRejectedError when the existing group is being posted, is locked by another user,
    or has another apply date. If the save's outcome is unknown (ErpAmbiguousError), a retry
    with the same ``batch_id`` finds the group and opens it.
    """
    existing = await _find_group(client, batch_id, correlation_id=correlation_id)
    if existing is not None:
        _check_usable(client, existing, apply_date, correlation_id=correlation_id)
        return existing
    return await _create(client, batch_id, apply_date, correlation_id=correlation_id)


async def _create(
    client: EpicorClient, batch_id: str, apply_date: date, *, correlation_id: str
) -> ErpBatch:
    # The first two calls only prepare the row; nothing is saved before Update.
    ds = ds_of(
        await client.post(
            SERVICE,
            "GetNewAPInvGrp",
            {"ds": {TABLE: []}},
            write=False,
            correlation_id=correlation_id,
        )
    )
    first(ds, TABLE)["GroupID"] = batch_id  # a new row: it keeps RowMod "A"
    answer = await client.post(
        SERVICE,
        "OnChangeofApplyDate",
        {"GroupID": batch_id, "NewApplyDate": f"{apply_date.isoformat()}T00:00:00", "ds": ds},
        write=False,
        correlation_id=correlation_id,
    )
    ds = ds_of(answer)
    prepared = _to_batch(first(ds, TABLE))
    warning = str((answer.get("parameters") or {}).get("DateMessage") or "").strip()
    if warning or prepared.apply_date != apply_date:
        raise ErpRejectedError(
            f"Epicor did not accept the apply date of group {batch_id}",
            user_message=f"Epicor did not accept apply date {apply_date.isoformat()} for AP group "
            f"{batch_id}. The group was not created."
            + (f" Epicor said: {warning}" if warning else ""),
            erp_message=warning or None,
            correlation_id=correlation_id,
        )

    saved = _to_batch(
        first(
            ds_of(
                await client.post(
                    SERVICE, "Update", {"ds": ds}, write=True, correlation_id=correlation_id
                )
            ),
            TABLE,
        )
    )
    if not _same(saved.batch_id, batch_id) or saved.apply_date != apply_date:
        raise ErpRejectedError(
            f"Epicor saved group {saved.batch_id!r} with apply date {saved.apply_date}, "
            f"not {batch_id!r} with {apply_date}",
            user_message=f"Epicor saved AP group {batch_id} with other values than requested. "
            "No invoice was entered. Check the group in Epicor.",
            correlation_id=correlation_id,
        )
    return saved


async def _unlock(client: EpicorClient, batch_id: str, *, correlation_id: str) -> None:
    await client.post(
        SERVICE,
        "UnlockGroup",
        {"InGroupID": batch_id},
        write=True,
        correlation_id=correlation_id,
    )


async def release_batch(
    client: EpicorClient, company: str, batch_id: str, *, correlation_id: str
) -> None:
    """``APInvGrpSvc/UnlockGroup``. A failure is a warning and an alert, never a job failure.

    Raises ErpError when the unlock fails; the safe import turns it into that warning. Does
    nothing when the group doesn't exist or another user holds it. When the group can't be
    read, it is unlocked anyway: a group must not stay locked after an import.
    """
    try:
        batch = await _find_group(client, batch_id, correlation_id=correlation_id)
    except ErpError as exc:
        log.warning(
            "could not read group %s before unlocking it (%s, correlation=%s)",
            batch_id,
            exc.code,
            correlation_id,
        )
    else:
        if batch is None or _held_by_other(client, batch):
            log.warning(
                "group %s not unlocked: %s (correlation=%s)",
                batch_id,
                "it does not exist" if batch is None else "another user holds it",
                correlation_id,
            )
            return
    await _unlock(client, batch_id, correlation_id=correlation_id)


async def unlock_stale_groups(
    client: EpicorClient,
    company: str,
    group_ids: Sequence[str],
    *,
    correlation_id: str,
) -> None:
    """On startup: unlock the listed groups, but only those our API user still holds.

    Every group is tried, even when one fails; the first failure is raised at the end. Here a
    group that can't be read is left alone: after a crash somebody else may hold it by now.
    """
    failure: ErpError | None = None
    for group_id in group_ids:
        try:
            batch = await _find_group(client, group_id, correlation_id=correlation_id)
            if batch is not None and batch.locked_by and not _held_by_other(client, batch):
                await _unlock(client, group_id, correlation_id=correlation_id)
        except ErpError as exc:
            log.warning(
                "could not unlock stale group %s (%s, correlation=%s)",
                group_id,
                exc.code,
                correlation_id,
            )
            failure = failure or exc
    if failure is not None:
        raise failure
