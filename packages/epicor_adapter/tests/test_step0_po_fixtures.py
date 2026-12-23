"""The step 0 PO recordings (task #14) hold what docs/epicor/step0-po.md says."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ap_core.errors import ErpRejectedError
from ap_epicor.errors import classify_http_failure

FIXTURES = Path(__file__).parent / "fixtures" / "epicor"
FOLDERS = ("po", "po_tax", "po_errors")
FILES = sorted(
    path
    for folder in FOLDERS
    for path in (FIXTURES / folder).glob("*.json")
    if path.name != "compare.json"
)
ERRORS = FIXTURES / "po_errors"
ACCRUALS = "222005|||LB"  # Purchase Accruals: Epicor's GL for a receipt line
GROUPS = {"po": "AGTEST05", "po_tax": "AGTEST06"}
INVOICES = {"po": "AGTEST-FN-PO-01", "po_tax": "AGTEST-FN-PT-01"}


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def call(folder: str, method: str) -> dict[str, Any]:
    """The only recording of ``method`` in a folder (file NN_<method>.json)."""
    paths = sorted((FIXTURES / folder).glob(f"[0-9][0-9]_{method}.json"))
    assert len(paths) == 1, paths
    return load(paths[0])


def ds(record: dict[str, Any]) -> dict[str, Any]:
    response = record["response"]
    found: dict[str, Any] = (response.get("parameters") or {}).get("ds") or response["returnObj"]
    return found


def sequence(folder: str) -> list[str]:
    return [
        load(p)["request"]["path"].rsplit("/", 1)[-1]
        for p in sorted((FIXTURES / folder).glob("[0-9]*.json"))
    ]


@pytest.mark.parametrize("path", FILES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_recording_is_complete_and_clean(path: Path) -> None:
    record = load(path)
    assert set(record) == {"request", "status", "response", "recorded"}
    assert record["request"]["method"] in {"GET", "POST"}
    text = path.read_text(encoding="utf-8").lower()
    for secret in ("authorization", "x-api-key", "password", "duckdns", '"manager"'):
        assert secret not in text
    # Ship-to names hold the client's company name.
    assert '"vrponumshipname": "company lb"' in text or "vrponumshipname" not in text


@pytest.mark.parametrize("folder", ["po", "po_tax"])
def test_receipt_billing_sequence(folder: str) -> None:
    calls = sequence(folder)
    start = calls.index("GetAPUninvoicedReceipts", calls.index("UpdateMaster"))
    # Header first (as non-PO), then billing, then the check; no UpdateMaster for the lines.
    assert calls[start : start + 5] == [
        "GetAPUninvoicedReceipts",
        "GetAPUninvoicedReceiptLines",
        "SelectUninvoicedRcptLines",
        "InvokeInvoiceSelectedLines",
        "GetByID",
    ]
    assert calls[-3:] == ["UnlockGroup", "APInvGrps", "RcvDtls"]


@pytest.mark.parametrize("folder", ["po", "po_tax"])
def test_billing_starts_from_an_empty_tableset(folder: str) -> None:
    body = call(folder, "GetAPUninvoicedReceipts")["request"]["body"]
    assert body["ds"] == {}
    assert body["InInvoiceNum"] == INVOICES[folder]


@pytest.mark.parametrize("folder", ["po", "po_tax"])
def test_the_pack_slip_line_comes_twice_and_is_billed_once(folder: str) -> None:
    lines = ds(call(folder, "GetAPUninvoicedReceiptLines"))["APUninvoicedRcptLines"]
    assert len(lines) == 2
    assert len({(r["PackSlip"], r["PackLine"]) for r in lines}) == 1

    selected = ds(call(folder, "SelectUninvoicedRcptLines"))
    assert sorted(r["RowMod"] for r in selected["APUninvoicedRcptLines"]) == ["D", "U"]
    assert len(selected["APSelectedRcptLines"]) == 1

    saved = ds(call(folder, "GetByID_final"))
    assert len(saved["APInvDtl"]) == 1


@pytest.mark.parametrize("folder", ["po", "po_tax"])
def test_invoke_saves_the_receipt_lines(folder: str) -> None:
    invoke = call(folder, "InvokeInvoiceSelectedLines")["response"]["parameters"]
    assert invoke["ds"]["APUninvoicedRcptLines"] == []
    lines = ds(call(folder, "GetByID"))["APInvDtl"]  # read right after, nothing saved between
    assert [line["LineType"] for line in lines] == ["R"]


@pytest.mark.parametrize(
    ("folder", "po", "slip", "total", "tax"),
    [
        ("po", 13, "13-1", 10000.0, []),
        ("po_tax", 9, "9", 4200.0, [("20", "5", 200.0, True)]),
    ],
)
def test_saved_invoice_is_balanced_and_unposted(
    folder: str, po: int, slip: str, total: float, tax: list[tuple[str, str, float, bool]]
) -> None:
    saved = ds(call(folder, "GetByID_final"))
    header = saved["APInvHed"][0]
    assert header["GroupID"] == GROUPS[folder]
    assert header["DocInvoiceVendorAmt"] == total
    assert header["DocInvoiceVariance"] == 0
    assert header["Posted"] is False
    assert header["REFPONum"] == 0  # never set, and not needed for receipt billing

    [line] = saved["APInvDtl"]
    assert (line["LineType"], line["PONum"], line["PackSlip"], line["PackLine"]) == (
        "R",
        po,
        slip,
        1,
    )
    assert line["DocVariance"] == 0
    assert [row["GLAccount"] for row in saved["APInvExp"]] == [ACCRUALS]
    assert [
        (t["TaxCode"], t["RateCode"], t["DocTaxAmt"], t["Manual"]) for t in saved["APInvTax"]
    ] == tax


def test_missing_standard_tax_shows_in_the_variance() -> None:
    before = ds(call("po_tax", "GetByID"))["APInvHed"][0]
    assert before["DocInvoiceVariance"] == -200.0


@pytest.mark.parametrize("folder", ["po", "po_tax"])
def test_group_is_unlocked_and_the_receipt_leaves_the_lookup(folder: str) -> None:
    unlock = call(folder, "UnlockGroup")
    assert unlock["request"]["body"] == {"InGroupID": GROUPS[folder]}
    assert call(folder, "APInvGrps_after")["response"]["value"] == [
        {"GroupID": GROUPS[folder], "ActiveUserID": ""}
    ]
    # Billed on an unposted invoice: RcvDtls says Invoiced at once.
    assert call(folder, "RcvDtls_before")["response"]["value"]
    assert call(folder, "RcvDtls_after")["response"]["value"] == []


def test_unreceived_receipts_are_not_billable() -> None:
    lookup = load(FIXTURES / "lookups" / "07_receipts_uninvoiced.json")["response"]["value"]
    po11 = [r for r in lookup if r["PONum"] == 11]
    assert po11
    assert all(not r.get("ReceiptDate") for r in po11)  # entered, never received

    # Epicor's billing list for PO 11 is empty: a 200, not an error.
    billing = load(ERRORS / "unreceived_GetAPUninvoicedReceipts.json")
    assert billing["status"] == 200
    assert billing["request"]["body"]["InPONum"] == 11
    assert ds(billing)["APUninvoicedReceipts"] == []


@pytest.mark.parametrize(
    ("name", "message"),
    [
        # A pack slip that is not in the billing list.
        ("unreceived_GetAPUninvoicedReceiptLines", "Invalid Uninvoiced Receipt."),
        # The billing list read before the header is saved: the invoice must exist first.
        ("before_header_GetAPUninvoicedReceipts", "Invalid AP Invoice."),
    ],
)
def test_receipt_billing_refusals(name: str, message: str) -> None:
    record = load(ERRORS / f"{name}.json")
    assert record["status"] == 400
    assert record["response"]["ErrorMessage"] == message
    error = classify_http_failure(
        status_code=record["status"],
        body_text=json.dumps(record["response"]),
        write=False,
        sent=True,
    )
    assert isinstance(error, ErpRejectedError)
    assert error.erp_message is not None
    assert message in error.erp_message
