"""The tableset helpers (task #9), tested on the step 0 recordings where possible."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ap_core.errors import ErpAmbiguousError
from ap_epicor.tableset import ds_of, first, mark_updated, rows

FIXTURES = Path(__file__).parent / "fixtures" / "epicor"


def answer(name: str) -> dict[str, Any]:
    """The answer Epicor gave in one recorded call, e.g. ``non_po/15_GetByID``."""
    text = (FIXTURES / f"{name}.json").read_text(encoding="utf-8")
    response: dict[str, Any] = json.loads(text)["response"]
    return response


def test_ds_of_reads_parameters_ds() -> None:
    saved = answer("non_po/08_UpdateMaster")
    assert ds_of(saved) is saved["parameters"]["ds"]


def test_ds_of_reads_return_obj() -> None:
    read = answer("non_po/15_GetByID")
    assert ds_of(read) is read["returnObj"]


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"parameters": {}},
        {"parameters": None},
        {"parameters": {"ds": None}},
        {"parameters": {"ds": []}},
        {"returnObj": True},
    ],
)
def test_ds_of_without_a_tableset_is_an_unknown_outcome(bad: dict[str, Any]) -> None:
    with pytest.raises(ErpAmbiguousError, match="no tableset"):
        ds_of(bad)


def test_unlock_group_answer_has_no_tableset() -> None:
    with pytest.raises(ErpAmbiguousError):
        ds_of(answer("non_po/18_UnlockGroup"))


def test_rows_returns_every_row_in_order() -> None:
    lines = [{"InvoiceLine": 1}, {"InvoiceLine": 2}]
    assert rows({"APInvDtl": lines}, "APInvDtl") == lines


def test_rows_of_an_absent_empty_or_null_table_is_empty() -> None:
    null_table: dict[str, Any] = {"APInvTax": None}
    assert rows({}, "APInvTax") == []
    assert rows({"APInvTax": []}, "APInvTax") == []
    assert rows(null_table, "APInvTax") == []


def test_first_returns_the_first_row() -> None:
    header = first(ds_of(answer("non_po/15_GetByID")), "APInvHed")
    assert header["InvoiceNum"] == "AGTEST-NP-001"


def test_first_raises_when_there_is_no_row() -> None:
    with pytest.raises(ErpAmbiguousError, match="no APInvTax row"):
        first(ds_of(answer("non_po/15_GetByID")), "APInvTax")


def test_mark_updated_changes_the_row_inside_the_tableset() -> None:
    ds = ds_of(answer("non_po/12_UpdateMaster"))
    row = first(ds, "APInvExp")
    assert row["RowMod"] == ""

    result = mark_updated(row, GLAccount="601090|80001|2005|LB")

    assert result is row
    assert ds["APInvExp"][0]["GLAccount"] == "601090|80001|2005|LB"
    assert ds["APInvExp"][0]["RowMod"] == "U"
    assert first(ds, "APInvHed")["RowMod"] == ""


def test_mark_updated_can_update_a_row_twice() -> None:
    row = mark_updated({"RowMod": "", "Description": "a", "InvoiceLine": 1}, Description="b")
    mark_updated(row, Description="c")
    assert row == {"RowMod": "U", "Description": "c", "InvoiceLine": 1}


@pytest.mark.parametrize("row_mod", ["A", "D"])
def test_mark_updated_refuses_added_and_deleted_rows(row_mod: str) -> None:
    row = {"RowMod": row_mod, "Description": "a"}
    with pytest.raises(ValueError, match="cannot mark"):
        mark_updated(row, Description="b")
    assert row == {"RowMod": row_mod, "Description": "a"}
