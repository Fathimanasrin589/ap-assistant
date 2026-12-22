"""Helpers for Epicor tablesets (``ds``): the nested JSON a business object reads and writes.

Owner: Person B. Filled by task #9 (feat/9-tableset).

An AP invoice tableset holds the tables APInvHed, APInvDtl, APInvExp, APInvExpTGLC, APInvTax
and APInvHedAttch. Each row carries ``RowMod``: ``A`` added, ``U`` updated, ``D`` deleted,
empty unchanged. Step 0 (#5) records which answers return the tableset and where.
"""

from __future__ import annotations

from typing import Any

#: One tableset: table name -> rows.
Tableset = dict[str, list[dict[str, Any]]]


def ds_of(answer: dict[str, Any]) -> Tableset:
    """The tableset inside a method's answer (``parameters.ds`` or ``returnObj``)."""
    raise NotImplementedError("#9 (Person B): ds_of")


def rows(ds: Tableset, table: str) -> list[dict[str, Any]]:
    """All rows of a table; an empty list when the table is absent."""
    raise NotImplementedError("#9 (Person B): rows")


def first(ds: Tableset, table: str) -> dict[str, Any]:
    """The first row of a table. Raises when the table has no rows: never guess one."""
    raise NotImplementedError("#9 (Person B): first")


def mark_updated(row: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """Set fields on a row and mark it ``RowMod = "U"``."""
    raise NotImplementedError("#9 (Person B): mark_updated")
