"""The PO receipt line writer (task #16). Never calls Epicor.

One receipt line is tested on the step 0 recordings (#14: PO 13 without tax, PO 9 with tax).
Several lines and several pack slips were not recorded: ``FakeReceiptEpicor`` builds those
answers from the recorded rows, so those tests prove our requests and checks only (Q-TEST-02).
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ap_core.enums import BillingMode, ExtractorUsed, TaxTreatment
from ap_core.errors import (
    ErpAmbiguousError,
    ErpPartialWriteError,
    ErpRejectedError,
    UnsupportedInvoice,
)
from ap_core.model import (
    CanonicalAPInvoice,
    ErpResolution,
    InvoiceHeader,
    InvoiceLine,
    JobContext,
    LineResolution,
    ReceiptMatch,
    ResolvedVendor,
    TaxMapping,
)
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.writer.lines_receipt import (
    check_receipt_lines,
    preflight_receipts,
    write_receipt_lines,
)

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "epicor"
BILLING = (
    "GetAPUninvoicedReceipts",
    "GetAPUninvoicedReceiptLines",
    "SelectUninvoicedRcptLines",
    "InvokeInvoiceSelectedLines",
    "GetByID",
)
ACCRUALS = "222005|||LB"


def recorded(folder: str, name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (FIXTURES / folder / f"{name}.json").read_text(encoding="utf-8")
    )
    return data


def saved_header(folder: str = "po") -> dict[str, Any]:
    ds: dict[str, Any] = recorded(folder, "13_UpdateMaster")["response"]["parameters"]["ds"]
    return ds


def recorded_billing(folder: str = "po") -> list[dict[str, Any]]:
    """Epicor's answers to the five billing calls, in order."""
    names = ("14_", "15_", "16_", "17_", "18_")
    files = sorted((FIXTURES / folder).glob("1[4-8]_*.json"))
    assert [f.name[:3] for f in files] == list(names)
    return [json.loads(f.read_text(encoding="utf-8"))["response"] for f in files]


# --------------------------------------------------------------------------- invoices
def match(
    pack_slip: str = "13-1",
    pack_line: int = 1,
    *,
    po: str = "13",
    po_line: int = 1,
    qty: str = "25",
) -> ReceiptMatch:
    return ReceiptMatch(
        po_number=po,
        po_line=po_line,
        po_release=1,
        pack_slip=pack_slip,
        pack_line=pack_line,
        quantity=Decimal(qty),
    )


def make_invoice(
    *lines: list[ReceiptMatch],
    total: str = "10000.00",
    tax: str | None = None,
    billing_mode: BillingMode = BillingMode.PO_RECEIPT,
    header: dict[str, Any] | None = None,
    number: str = "AGTEST-FN-PO-01",
) -> CanonicalAPInvoice:
    """A PO invoice whose line ``n`` bills the receipts in ``lines[n-1]``."""
    matches = list(lines) or [[match()]]
    values: dict[str, Any] = {
        "invoice_number": number,
        "invoice_date": "2026-12-23",
        "currency": "AED",
        "po_number": matches[0][0].po_number if matches[0] else None,
        "total_amount": Decimal(total),
    }
    return CanonicalAPInvoice(
        job_context=JobContext(
            job_id=uuid4(),
            file_name="invoice.pdf",
            file_fingerprint_sha256="b" * 64,
            extractor_used=ExtractorUsed.MANUAL_JSON,
            company="LB",
        ),
        invoice_header=InvoiceHeader(**(values | (header or {}))),
        invoice_lines=[
            InvoiceLine(line_number=n, description="Service -001")
            for n in range(1, len(matches) + 1)
        ],
        erp_resolution=ErpResolution(
            billing_mode=billing_mode,
            vendor=ResolvedVendor(vendor_internal_id="1", vendor_code="SUP00001"),
            currency_erp_code="AED",
            batch_id="AGTEST05",
            lines=[
                LineResolution(line_number=n, matched_receipts=found)
                for n, found in enumerate(matches, start=1)
            ],
            tax_mappings=[
                TaxMapping(
                    tax_code="20",
                    treatment=TaxTreatment.STANDARD,
                    taxable_amount=Decimal(total) - Decimal(tax),
                    tax_amount=Decimal(tax),
                )
            ]
            if tax is not None
            else [],
        ),
    )


def client_for(transport: Any) -> EpicorClient:
    connection = ErpConnection(
        base_url="https://epicor.example/server",
        company="LB",
        plant="MfgSys",
        username="testuser",
        api_key=SecretStr("k"),
        password=SecretStr("p"),
    )
    return EpicorClient(connection, EpicorSettings(), transport=httpx.MockTransport(transport))


class Replay:
    """Gives the answers in order and keeps the requests. An exception is raised instead."""

    def __init__(self, *items: Any) -> None:
        self._items: Iterator[Any] = iter(items)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = next(self._items)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, tuple):
            return httpx.Response(item[0], json=item[1])
        return httpx.Response(200, json=item)

    @property
    def methods(self) -> list[str]:
        return [r.url.path.rsplit("/", 1)[1] for r in self.requests]

    def body(self, index: int) -> Any:
        return json.loads(self.requests[index].content)


# --------------------------------------------------------------------------- a fake Epicor
def _template(table: str) -> dict[str, Any]:
    """A recorded row of ``table`` (from the call whose answer first holds a row of it)."""
    answers = recorded_billing()
    source = {"APUninvoicedReceipts": 0, "APUninvoicedRcptLines": 1}.get(table, 2)
    if table in {"APInvDtl", "APInvHed", "APInvExp"}:
        row: dict[str, Any] = answers[4]["returnObj"][table][0]
    else:
        row = answers[source]["parameters"]["ds"][table][0]
    return copy.deepcopy(row)


def receipt_row(
    pack_slip: str, pack_line: int, *, qty: str, cost: str, po: int = 13, po_line: int = 1
) -> dict[str, Any]:
    amount = float(Decimal(qty) * Decimal(cost))
    return _template("APUninvoicedRcptLines") | {
        "PackSlip": pack_slip,
        "PackLine": pack_line,
        "PONum": po,
        "POLine": po_line,
        "PORelNum": 1,
        "VendorQty": float(qty),
        "OurQty": float(qty),
        "SupplierUnInvcReceiptQty": float(qty),
        "DocVendorUnitCost": float(cost),
        "DocLineAmount": amount,
        "LineAmount": amount,
        "RowMod": "",
        "SelectLine": False,
    }


class FakeReceiptEpicor(Replay):
    """Plays Epicor's receipt billing for any pack slips and lines, as step 0 saw it:
    ``GetAPUninvoicedReceipts`` already loads the first pack slip's lines, and
    ``GetAPUninvoicedReceiptLines`` adds them again (so they come twice)."""

    def __init__(self, receipts: dict[str, list[dict[str, Any]]], **misbehave: Any) -> None:
        super().__init__()
        self.receipts = receipts
        self.misbehave = misbehave
        self.billed: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        method = self.methods[-1]
        fail = self.misbehave.get("fail", {}).get(method)
        if isinstance(fail, Exception):
            raise fail
        if isinstance(fail, tuple):
            return httpx.Response(fail[0], json=fail[1])
        handler = getattr(self, f"_{method}")
        return httpx.Response(200, json=handler(body))

    def _GetAPUninvoicedReceipts(self, body: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        heads = [
            _template("APUninvoicedReceipts") | {"PackSlip": slip}
            for slip in self.receipts
            if slip not in self.misbehave.get("hide_slips", ())
        ]
        first_slip = next(iter(self.receipts))
        ds = {
            "APUninvoicedReceipts": heads,
            "APUninvoicedRcptLines": copy.deepcopy(self.receipts[first_slip]),
            "APReceiptTotals": [_template("APReceiptTotals") | {"DocSelectedTotal": 0.0}],
            "APSelectedRcptLines": [],
        }
        return {"parameters": {"ds": ds}}

    def _GetAPUninvoicedReceiptLines(self, body: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        ds = body["ds"]
        ds["APUninvoicedRcptLines"].extend(copy.deepcopy(self.receipts[body["PackSlip"]]))
        return {"parameters": {"ds": ds}}

    def _SelectUninvoicedRcptLines(self, body: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        ds = body["ds"]
        chosen = {
            (r["PackSlip"], r["PackLine"]): r
            for r in ds["APUninvoicedRcptLines"]
            if r.get("SelectLine") and r["PackSlip"] == body["InPackSlip"]
        }
        for key, row in chosen.items():
            if key in self.misbehave.get("skip_select", ()):
                continue
            qty = self.misbehave.get("select_qty", {}).get(key, row["SupplierUnInvcReceiptQty"])
            ds["APSelectedRcptLines"].append(
                _template("APSelectedRcptLines")
                | {k: row[k] for k in ("PackSlip", "PackLine", "PONum", "POLine", "DocLineAmount")}
                | {"InvoiceQty": qty}
            )
        selected = sum(r["DocLineAmount"] for r in ds["APSelectedRcptLines"])
        ds["APReceiptTotals"][0]["DocSelectedTotal"] = selected + self.misbehave.get(
            "total_off", 0.0
        )
        return {"parameters": {"ds": ds}}

    def _InvokeInvoiceSelectedLines(self, body: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        ds = body["ds"]
        self.billed = [dict(r) for r in ds["APSelectedRcptLines"]]
        if self.misbehave.get("no_tableset_on_invoke"):
            return {"parameters": {"opLOCMsg": ""}}
        totals = ds["APReceiptTotals"]
        empty = {"APUninvoicedReceipts": [], "APUninvoicedRcptLines": [], "APSelectedRcptLines": []}
        return {"parameters": {"ds": empty | {"APReceiptTotals": totals}, "opLOCMsg": ""}}

    def _GetByID(self, body: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        saved = copy.deepcopy(recorded_billing()[4]["returnObj"])
        lines = []
        billed = list(self.billed)
        drop = self.misbehave.get("drop_billed")
        if drop:
            billed = [r for r in billed if (r["PackSlip"], r["PackLine"]) != drop]
        if self.misbehave.get("bill_twice"):
            billed = [*billed, *billed[:1]]
        for number, row in enumerate(billed, start=1):
            key = (row["PackSlip"], row["PackLine"])
            amount = self.misbehave.get("saved_amount", {}).get(key, row["DocLineAmount"])
            lines.append(
                _template("APInvDtl")
                | {
                    "InvoiceLine": number,
                    "LineType": self.misbehave.get("line_type", "R"),
                    "PackSlip": row["PackSlip"],
                    "PackLine": row["PackLine"],
                    "PONum": row["PONum"],
                    "POLine": row["POLine"],
                    "DocExtCost": amount,
                }
            )
        saved["APInvDtl"] = lines
        return {"returnObj": saved}


PO13 = {"13-1": [receipt_row("13-1", 1, qty="25", cost="400")]}


async def write(
    transport: Any, invoice: CanonicalAPInvoice | None = None, folder: str = "po"
) -> dict[str, Any]:
    return await write_receipt_lines(
        client_for(transport), saved_header(folder), invoice or make_invoice(), correlation_id="t"
    )


# --------------------------------------------------------------------------- 1. the check
def test_a_good_po_invoice_gives_its_receipt_lines() -> None:
    [receipt] = check_receipt_lines(make_invoice())
    assert (receipt.po_number, receipt.po_line, receipt.po_release) == (13, 1, 1)
    assert (receipt.pack_slip, receipt.pack_line, receipt.quantity) == ("13-1", 1, Decimal(25))
    assert receipt.line_number == 1


def test_several_lines_and_pack_slips_of_one_po_are_accepted() -> None:
    invoice = make_invoice(
        [match("13-1", 1), match("13-1", 2, po_line=2)], [match("13-2", 1)], total="30000.00"
    )
    assert [r.key for r in check_receipt_lines(invoice)] == [("13-1", 1), ("13-1", 2), ("13-2", 1)]


@pytest.mark.parametrize(
    ("invoice", "reason"),
    [
        (make_invoice(billing_mode=BillingMode.NON_PO), "not billed from PO receipts"),
        (make_invoice([]), "line 1 has no matched receipt"),
        (make_invoice([match()], [match("9", po="9")]), "release 1 bills one PO per invoice"),
        (make_invoice([match()], [match()]), "pack slip 13-1 line 1 is matched more than once"),
        (make_invoice([match(po="PO-13")]), "PO number that is not a number"),
        (make_invoice([match(qty="0")]), "bills no quantity"),
        (make_invoice(header={"total_amount": None}), "the total amount is missing"),
        (make_invoice(header={"currency": None}), "the currency is missing"),
        (make_invoice(total="200.00", tax="200.00"), "the tax leaves no amount"),
    ],
)
def test_what_cannot_be_billed_is_refused_before_the_header(
    invoice: CanonicalAPInvoice, reason: str
) -> None:
    with pytest.raises(ErpRejectedError) as caught:
        check_receipt_lines(invoice)
    assert reason in caught.value.user_message


def test_lines_and_matching_must_be_the_same_lines() -> None:
    invoice = make_invoice()
    extra = [*invoice.invoice_lines, InvoiceLine(line_number=2, description="extra")]
    with pytest.raises(ErpRejectedError, match="does not match the invoice lines"):
        check_receipt_lines(invoice.model_copy(update={"invoice_lines": extra}))


def test_every_problem_is_listed_at_once() -> None:
    invoice = make_invoice([match()], [match()], header={"currency": None})
    with pytest.raises(ErpRejectedError) as caught:
        check_receipt_lines(invoice)
    assert "matched more than once" in caught.value.user_message
    assert "currency is missing" in caught.value.user_message


def test_a_discount_is_refused_as_unsupported() -> None:
    with pytest.raises(UnsupportedInvoice, match="discount"):
        check_receipt_lines(make_invoice(header={"discount_amount": Decimal("10.00")}))


# --------------------------------------------------------------------------- 2. the recordings
async def test_po13_is_billed_with_exactly_the_recorded_calls() -> None:
    replay = Replay(*recorded_billing("po"))
    saved = await write(replay)

    assert replay.methods == list(BILLING)
    sent = [replay.body(i) for i in range(5)]
    recorded_requests = [
        json.loads(f.read_text(encoding="utf-8"))["request"]["body"]
        for f in sorted((FIXTURES / "po").glob("1[4-8]_*.json"))
    ]
    for ours, proven in zip(sent, recorded_requests, strict=True):
        assert {k: v for k, v in ours.items() if k != "ds"} == {
            k: v for k, v in proven.items() if k != "ds"
        }
    assert sent[0]["ds"] == {}  # the billing tableset starts empty
    marked = sent[2]["ds"]["APUninvoicedRcptLines"]
    assert len(marked) == 2  # the line came twice: both copies marked
    assert all(r["SelectLine"] is True and r["RowMod"] == "U" for r in marked)
    assert "UpdateMaster" not in replay.methods  # Invoke saves the lines itself

    [line] = saved["APInvDtl"]
    assert (line["LineType"], line["PackSlip"], line["PackLine"], line["DocExtCost"]) == (
        "R",
        "13-1",
        1,
        10000.0,
    )
    assert [r["GLAccount"] for r in saved["APInvExp"]] == [ACCRUALS]


async def test_po9_with_tax_is_billed_for_the_net_amount() -> None:
    invoice = make_invoice(
        [match("9", po="9", qty="20")], total="4200.00", tax="200.00", number="AGTEST-FN-PT-01"
    )
    replay = Replay(*recorded_billing("po_tax"))
    saved = await write(replay, invoice, folder="po_tax")
    assert replay.methods == list(BILLING)
    assert replay.body(0)["InPONum"] == 9
    assert [(r["PackSlip"], r["DocExtCost"]) for r in saved["APInvDtl"]] == [("9", 4000.0)]


async def test_the_returned_tableset_is_ready_for_the_tax_writer() -> None:
    saved = await write(Replay(*recorded_billing("po")))
    assert {"APInvHed", "APInvDtl", "APInvExp"} <= set(saved)
    assert saved["APInvHed"][0]["InvoiceNum"] == "AGTEST-FN-PO-01"


# --------------------------------------------------------------------------- 3. never recorded
async def test_two_lines_of_one_pack_slip_need_one_select() -> None:
    epicor = FakeReceiptEpicor(
        {
            "13-1": [
                receipt_row("13-1", 1, qty="25", cost="400"),
                receipt_row("13-1", 2, qty="5", cost="100", po_line=2),
            ]
        }
    )
    invoice = make_invoice(
        [match("13-1", 1)], [match("13-1", 2, po_line=2, qty="5")], total="10500"
    )

    saved = await write(epicor, invoice)

    assert epicor.methods == list(BILLING)
    assert sorted((r["PackLine"], r["DocExtCost"]) for r in saved["APInvDtl"]) == [
        (1, 10000.0),
        (2, 500.0),
    ]


async def test_two_pack_slips_are_selected_one_after_the_other_then_saved_once() -> None:
    epicor = FakeReceiptEpicor(
        {
            "13-1": [receipt_row("13-1", 1, qty="25", cost="400")],
            "13-2": [receipt_row("13-2", 1, qty="10", cost="400")],
        }
    )
    invoice = make_invoice([match("13-1", 1)], [match("13-2", 1, qty="10")], total="14000.00")

    saved = await write(epicor, invoice)

    assert epicor.methods == [
        "GetAPUninvoicedReceipts",
        "GetAPUninvoicedReceiptLines",
        "SelectUninvoicedRcptLines",
        "GetAPUninvoicedReceiptLines",
        "SelectUninvoicedRcptLines",
        "InvokeInvoiceSelectedLines",
        "GetByID",
    ]
    assert [epicor.body(i)["isFirstReceipt"] for i in (1, 3)] == [True, False]
    assert [epicor.body(i)["InPackSlip"] for i in (2, 4)] == ["13-1", "13-2"]
    assert sorted(r["PackSlip"] for r in saved["APInvDtl"]) == ["13-1", "13-2"]


async def test_only_the_matched_line_is_marked_when_the_slip_has_more() -> None:
    epicor = FakeReceiptEpicor(
        {
            "13-1": [
                receipt_row("13-1", 1, qty="25", cost="400"),
                receipt_row("13-1", 2, qty="5", cost="100", po_line=2),
            ]
        }
    )
    await write(epicor)
    marked = epicor.body(2)["ds"]["APUninvoicedRcptLines"]
    assert {r["PackLine"] for r in marked if r["SelectLine"]} == {1}
    assert all(r["RowMod"] == "" for r in marked if r["PackLine"] == 2)


# --------------------------------------------------------------------------- stopped before saving
@pytest.mark.parametrize(
    ("epicor", "invoice", "said"),
    [
        (
            FakeReceiptEpicor(PO13, hide_slips={"13-1"}),
            make_invoice(),
            "no longer offers pack slip",
        ),
        (FakeReceiptEpicor(PO13), make_invoice([match("13-1", 2)]), "does not offer pack slip"),
        (FakeReceiptEpicor(PO13), make_invoice([match(qty="10")], total="4000"), "whole receipt"),
        (FakeReceiptEpicor(PO13), make_invoice([match(po_line=2)]), "belongs to PO 13 line 1"),
        (FakeReceiptEpicor(PO13), make_invoice(total="9999.99"), "add up to 10000.00"),
        (FakeReceiptEpicor(PO13, total_off=0.01), make_invoice(), "not to the invoice net"),
        (FakeReceiptEpicor(PO13, skip_select={("13-1", 1)}), make_invoice(), "other receipt"),
        (
            FakeReceiptEpicor(PO13, select_qty={("13-1", 1): 24.0}),
            make_invoice(),
            "another quantity",
        ),
    ],
)
async def test_a_mismatch_stops_before_the_lines_are_saved(
    epicor: FakeReceiptEpicor, invoice: CanonicalAPInvoice, said: str
) -> None:
    with pytest.raises(ErpPartialWriteError) as caught:
        await write(epicor, invoice)
    assert "InvokeInvoiceSelectedLines" not in epicor.methods  # nothing more was saved
    assert said in caught.value.user_message
    assert "AGTEST05" in caught.value.user_message  # where to finish or delete it
    assert caught.value.group_id == "AGTEST05"
    assert caught.value.invoice_number == "AGTEST-FN-PO-01"


async def test_a_bad_invoice_makes_no_call_and_is_a_partial_write() -> None:
    epicor = FakeReceiptEpicor(PO13)
    with pytest.raises(ErpPartialWriteError, match="the PO receipt lines failed"):
        await write(epicor, make_invoice([match()], [match("9", po="9")]))
    assert epicor.requests == []


@pytest.mark.parametrize(
    "method",
    ["GetAPUninvoicedReceipts", "GetAPUninvoicedReceiptLines", "SelectUninvoicedRcptLines"],
)
async def test_an_epicor_refusal_while_selecting_is_a_partial_write(method: str) -> None:
    refusal = (400, {"ErrorMessage": "Invalid Uninvoiced Receipt.", "HttpStatus": 400})
    epicor = FakeReceiptEpicor(PO13, fail={method: refusal})
    with pytest.raises(ErpPartialWriteError):
        await write(epicor)
    assert "InvokeInvoiceSelectedLines" not in epicor.methods


# --------------------------------------------------------------------------- the save and after
async def test_a_timeout_on_the_save_stays_ambiguous() -> None:
    epicor = FakeReceiptEpicor(
        PO13, fail={"InvokeInvoiceSelectedLines": httpx.ReadTimeout("no answer")}
    )
    with pytest.raises(ErpAmbiguousError):
        await write(epicor)
    assert epicor.methods[-1] == "InvokeInvoiceSelectedLines"


async def test_a_save_answer_without_a_tableset_is_ambiguous() -> None:
    with pytest.raises(ErpAmbiguousError):
        await write(FakeReceiptEpicor(PO13, no_tableset_on_invoke=True))


async def test_a_refused_save_is_a_partial_write() -> None:
    refusal = (400, {"ErrorMessage": "Receipt already invoiced.", "HttpStatus": 400})
    with pytest.raises(ErpPartialWriteError):
        await write(FakeReceiptEpicor(PO13, fail={"InvokeInvoiceSelectedLines": refusal}))


@pytest.mark.parametrize(
    "failure",
    [httpx.ReadTimeout("no answer"), (500, {"ErrorMessage": "server error", "HttpStatus": 500})],
)
async def test_no_read_back_after_the_save_is_ambiguous(failure: Any) -> None:
    epicor = FakeReceiptEpicor(PO13, fail={"GetByID": failure})
    with pytest.raises(ErpAmbiguousError):
        await write(epicor)


@pytest.mark.parametrize(
    ("misbehave", "said"),
    [
        ({"drop_billed": ("13-1", 1)}, "billed other receipt lines"),
        ({"bill_twice": True}, "billed other receipt lines"),
        ({"saved_amount": {("13-1", 1): 9000.0}}, "with another amount"),
        ({"line_type": "M"}, "not PO receipt lines"),
    ],
)
async def test_the_saved_invoice_must_hold_exactly_the_matched_lines(
    misbehave: dict[str, Any], said: str
) -> None:
    epicor = FakeReceiptEpicor(PO13, **misbehave)
    with pytest.raises(ErpPartialWriteError) as caught:
        await write(epicor)
    assert said in caught.value.user_message
    assert epicor.methods[-1] == "GetByID"


# --------------------------------------------------------------------------- 2. the preflight
def receipts_answer(**changes: Any) -> dict[str, Any]:
    answer = copy.deepcopy(recorded("po", "02_RcvDtls_before")["response"])
    answer["value"][0].update(changes)
    return answer


async def preflight(replay: Replay, invoice: CanonicalAPInvoice | None = None) -> Any:
    return await preflight_receipts(
        client_for(replay), invoice or make_invoice(), correlation_id="t"
    )


async def test_the_preflight_only_reads_and_passes_a_good_invoice() -> None:
    replay = Replay(receipts_answer())
    [receipt] = await preflight(replay)
    assert receipt.key == ("13-1", 1)
    assert [r.method for r in replay.requests] == ["GET"]
    assert replay.requests[0].url.path.endswith("Erp.BO.ReceiptSvc/RcvDtls")
    assert "PONum eq 13" in replay.requests[0].url.params["$filter"]
    assert "Received eq true" in replay.requests[0].url.params["$filter"]


@pytest.mark.parametrize(
    ("changes", "invoice", "said"),
    [
        ({"PackSlip": "13-9"}, make_invoice(), "is not offered for billing"),
        ({"Received": False}, make_invoice(), "is not offered for billing"),
        ({}, make_invoice([match(qty="10")], total="4000"), "only whole receipt lines"),
        ({}, make_invoice([match(po_line=2)]), "belongs to PO 13 line 1"),
        ({}, make_invoice(total="10500.00"), "not to the invoice net amount 10500.00"),
    ],
)
async def test_the_preflight_finds_a_mismatch_before_anything_is_written(
    changes: dict[str, Any], invoice: CanonicalAPInvoice, said: str
) -> None:
    replay = Replay(receipts_answer(**changes))
    with pytest.raises(ErpRejectedError) as caught:
        await preflight(replay, invoice)
    assert said in caught.value.user_message
    assert not isinstance(caught.value, ErpPartialWriteError)  # nothing was written
    assert [r.method for r in replay.requests] == ["GET"]


async def test_the_preflight_counts_the_tax_out_of_the_total() -> None:
    replay = Replay(receipts_answer())
    await preflight(replay, make_invoice(total="10500.00", tax="500.00"))
