"""The step 0 non-PO recordings (task #5) hold what docs/epicor/step0-non-po.md says."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ap_core.errors import ErpRejectedError
from ap_epicor.errors import classify_http_failure

FIXTURES = Path(__file__).parent / "fixtures" / "epicor"
FOLDERS = ("non_po", "non_po_tax", "non_po_tax_zero", "non_po_errors")
FILES = sorted(path for folder in FOLDERS for path in (FIXTURES / folder).glob("*.json"))
GL_ACCOUNT = "601090|80001|2005|LB"


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def saved_invoice(folder: str) -> dict[str, Any]:
    """The tableset of the last GetByID in a folder."""
    path = sorted((FIXTURES / folder).glob("*_GetByID.json"))[-1]
    ds: dict[str, Any] = load(path)["response"]["returnObj"]
    return ds


@pytest.mark.parametrize("path", FILES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_recording_is_complete_and_clean(path: Path) -> None:
    call = load(path)
    assert set(call) == {"request", "status", "response", "recorded"}
    assert call["request"]["method"] == "POST"
    assert call["status"] == (400 if path.parent.name == "non_po_errors" else 200)
    text = path.read_text(encoding="utf-8").lower()
    for secret in ("authorization", "x-api-key", "password", "duckdns", '"manager"'):
        assert secret not in text


@pytest.mark.parametrize(
    ("folder", "total", "tax"),
    [
        ("non_po", 100.0, []),
        ("non_po_tax", 105.0, [("20", "5", 5.0)]),
        ("non_po_tax_zero", 100.0, [("24", "0", 0.0)]),
    ],
)
def test_saved_invoice_is_balanced_and_unposted(
    folder: str, total: float, tax: list[tuple[str, str, float]]
) -> None:
    ds = saved_invoice(folder)
    header = ds["APInvHed"][0]
    assert header["DocInvoiceVendorAmt"] == total
    assert header["DocInvoiceVariance"] == 0
    assert [line["DocVariance"] for line in ds["APInvDtl"]] == [0]
    assert header["Posted"] is False
    assert [(t["TaxCode"], t["RateCode"], t["DocTaxAmt"]) for t in ds["APInvTax"]] == tax
    for table in ("APInvExp", "APInvExpTGLC"):
        assert [row["GLAccount"] for row in ds[table]] == [GL_ACCOUNT]


@pytest.mark.parametrize("folder", ["non_po", "non_po_tax", "non_po_tax_zero"])
def test_every_recording_ends_with_the_group_unlocked(folder: str) -> None:
    last = load(sorted((FIXTURES / folder).glob("*.json"))[-1])
    assert last["request"]["path"] == "Erp.BO.APInvGrpSvc/UnlockGroup"
    assert last["request"]["body"] == {"InGroupID": "AGTEST02"}


@pytest.mark.parametrize("name", ["duplicate_ValidateInvoiceID", "duplicate_UpdateMaster"])
def test_duplicate_invoice_gets_a_clear_message(name: str) -> None:
    call = load(FIXTURES / "non_po_errors" / f"{name}.json")
    error = classify_http_failure(
        status_code=call["status"], body_text=json.dumps(call["response"]), write=True, sent=True
    )
    assert isinstance(error, ErpRejectedError)
    assert error.user_message.startswith("This invoice number already exists in Epicor")
    assert error.erp_message is not None
    assert call["response"]["ErrorMessage"] in error.erp_message


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("locked_GetNewAPInvHedInvoice", "Another user has this AP group locked in Epicor."),
        ("locked_UnlockGroup", "so it was not unlocked."),
    ],
)
def test_a_group_locked_by_another_user_gets_a_clear_message(name: str, text: str) -> None:
    call = load(FIXTURES / "non_po_errors" / f"{name}.json")
    error = classify_http_failure(
        status_code=call["status"], body_text=json.dumps(call["response"]), write=True, sent=True
    )
    assert isinstance(error, ErpRejectedError)
    assert text in error.user_message
    assert error.erp_message is not None
    assert call["response"]["ErrorMessage"] in error.erp_message


def test_recorded_error_texts() -> None:
    folder = FIXTURES / "non_po_errors"
    messages = {p.stem: load(p)["response"]["ErrorMessage"] for p in folder.glob("*.json")}
    assert messages == {
        "duplicate_ValidateInvoiceID": "This invoice already exists for the selected supplier.",
        "duplicate_UpdateMaster": "The Invoice Number must be unique.",
        "locked_GetNewAPInvHedInvoice": "Group AGTEST02 is in use by another user.",
        "locked_UnlockGroup": "The Group is locked by a different user.",
    }
