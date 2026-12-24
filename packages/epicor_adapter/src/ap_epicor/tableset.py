"""Helpers for Epicor tablesets (``ds``): the nested JSON a business object reads and writes.

Owner: Person B. Task #9 (feat/9-tableset).

An AP invoice tableset holds the tables APInvHed, APInvDtl, APInvExp, APInvExpTGLC, APInvTax
and APInvHedAttch. Each row carries ``RowMod``: ``A`` added, ``U`` updated, ``D`` deleted,
empty unchanged. Step 0 (#5) recorded where each answer holds it: ``parameters.ds`` for the
methods that take a ``ds``, ``returnObj`` for ``GetByID``. ``UnlockGroup`` returns none.

The helpers return Epicor's own rows, not copies: a change to a row is a change to the ``ds``
sent back in the next call.

A missing tableset or row raises ErpAmbiguousError: Epicor answered 2xx, so the call may have
saved something, and the invoice must be looked up before any retry.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from ap_core.errors import ErpAmbiguousError, ErpRejectedError
from ap_core.money import amounts_equal
from ap_epicor.errors import UNKNOWN_OUTCOME_MESSAGE

#: One tableset: table name -> rows.
Tableset = dict[str, list[dict[str, Any]]]


def ds_of(answer: dict[str, Any]) -> Tableset:
    """The tableset inside a method's answer (``parameters.ds`` or ``returnObj``).

    Raises ErpAmbiguousError when the answer holds neither.
    """
    parameters = answer.get("parameters")
    ds = parameters.get("ds") if isinstance(parameters, dict) else None
    if ds is None:
        ds = answer.get("returnObj")
    if not isinstance(ds, dict):
        raise ErpAmbiguousError(
            f"Epicor's answer holds no tableset (keys: {sorted(answer)})",
            user_message=UNKNOWN_OUTCOME_MESSAGE,
        )
    return ds


def rows(ds: Tableset, table: str) -> list[dict[str, Any]]:
    """All rows of a table; an empty list when the table is absent."""
    return ds.get(table) or []


def first(ds: Tableset, table: str) -> dict[str, Any]:
    """The first row of a table. Raises when the table has no rows: never guess one."""
    found = rows(ds, table)
    if not found:
        raise ErpAmbiguousError(
            f"Epicor's tableset has no {table} row",
            user_message=UNKNOWN_OUTCOME_MESSAGE,
        )
    return found[0]


def only(found: list[dict[str, Any]], what: str) -> dict[str, Any]:
    """The single row, or ErpRejectedError: with more than one, choosing would be a guess."""
    if len(found) != 1:
        raise ErpRejectedError(f"expected one {what}, Epicor has {len(found)}")
    return found[0]


def amount_is(row: dict[str, Any], field: str, amount: Decimal, currency: str) -> bool:
    """True when the field holds this amount at the currency's precision; missing is False."""
    value = row.get(field)
    return value is not None and amounts_equal(Decimal(str(value)), amount, currency)


def mark_updated(row: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """Set fields on a saved row and mark it ``RowMod = "U"``. Returns the same row.

    Raises ValueError for an added (``A``) or deleted (``D``) row: ``U`` would replace that
    mark. Set the fields of a new row directly; it is saved because of its ``A``.
    """
    row_mod = row.get("RowMod")
    if row_mod in ("A", "D"):
        raise ValueError(f"cannot mark a row with RowMod {row_mod!r} as updated")
    row.update(fields)
    row["RowMod"] = "U"
    return row
