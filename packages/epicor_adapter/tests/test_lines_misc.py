"""The non-PO line and GL writer (task #12). Never calls Epicor.

One line is tested on the step 0 recordings. Several lines were not recorded: FakeEpicor builds
those answers from the recorded rows, so those tests prove our requests and checks only.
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

from ap_core.enums import ExtractorUsed, TaxTreatment
from ap_core.errors import (
    ErpAmbiguousError,
    ErpPartialWriteError,
    ErpRejectedError,
    UnsupportedInvoice,
)
from ap_core.model import (
    CanonicalAPInvoice,
    ErpResolution,
    GlAllocation,
    InvoiceHeader,
    InvoiceLine,
    JobContext,
    LineResolution,
    TaxMapping,
)
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.writer.lines_misc import check_misc_lines, write_misc_lines

FIXTURES = Path(__file__).parent / "fixtures" / "epicor" / "non_po"
CALLS = (
    "09_GetNewAPInvDtlMiscellaneous",
    "10_ChangeVendorQty",
    "11_ChangeUnitCost",
    "12_UpdateMaster",
    "14_UpdateMaster",
)
METHODS = [name[3:] for name in CALLS]
GL = "601090|80001|2005|LB"
OTHER_GL = "602010|80002|2006|LB"


def recorded(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data


def answers() -> list[dict[str, Any]]:
    return [recorded(name)["response"] for name in CALLS]


def tables(answer: dict[str, Any]) -> dict[str, Any]:
    ds: dict[str, Any] = answer["parameters"]["ds"]
    return ds


def saved_header() -> dict[str, Any]:
    return tables(recorded("08_UpdateMaster")["response"])


def one_line(**changes: Any) -> dict[str, Any]:
    line: dict[str, Any] = {
        "line_number": 1,
        "description": recorded(CALLS[1])["request"]["body"]["ds"]["APInvDtl"][0]["Description"],
        "quantity": Decimal("1"),
        "unit_price": Decimal("100.00"),
        "line_total": Decimal("100.00"),
    }
    return line | changes


def make_invoice(
    *lines: dict[str, Any],
    gls: list[list[tuple[str, str]]] | None = None,
    header: dict[str, Any] | None = None,
    tax: str | None = None,
) -> CanonicalAPInvoice:
    """An invoice with these lines; ``gls`` holds the (account, amount) pairs per line."""
    items = [InvoiceLine(**line) for line in (lines or (one_line(),))]
    if gls is None:
        gls = [[(GL, str(item.line_total or 0))] for item in items]
    header_values: dict[str, Any] = {
        "invoice_number": "AGTEST-NP-001",
        "currency": "AED",
        "total_amount": sum((i.line_total or Decimal(0) for i in items), Decimal(tax or 0)),
    }
    mapping = TaxMapping(
        tax_code="20",
        treatment=next(iter(TaxTreatment)),
        taxable_amount=Decimal("100.00"),
        tax_amount=Decimal(tax or 0),
    )
    return CanonicalAPInvoice(
        job_context=JobContext(
            job_id=uuid4(),
            file_name="invoice.pdf",
            file_fingerprint_sha256="a" * 64,
            extractor_used=next(iter(ExtractorUsed)),
            company="LB",
        ),
        invoice_header=InvoiceHeader(**(header_values | (header or {}))),
        invoice_lines=items,
        erp_resolution=ErpResolution(
            batch_id="AGTEST02",
            lines=[
                LineResolution(
                    line_number=item.line_number,
                    gl_allocations=[
                        GlAllocation(gl_account=gl, amount=Decimal(amount)) for gl, amount in pairs
                    ],
                )
                for item, pairs in zip(items, gls, strict=True)
            ],
            tax_mappings=[mapping] if tax is not None else [],
        ),
    )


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


class FakeEpicor(Replay):
    """Adds and saves any number of lines, with rows copied from the recordings."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        ds = body["ds"]
        method = self.methods[-1]
        lines = ds.setdefault("APInvDtl", [])
        if method == "GetNewAPInvDtlMiscellaneous":
            row = copy.deepcopy(tables(answers()[0])["APInvDtl"][0])
            lines.append(row | {"InvoiceLine": len(lines) + 1})
        new = [row for row in lines if row["RowMod"] == "A"]
        if method == "ChangeVendorQty":
            new[0]["ScrVendorQty"] = body["ProposedVendorQty"]
        if method == "ChangeUnitCost":
            new[0]["ScrDocExtCost"] = new[0]["ScrVendorQty"] * body["ProposedUnitCost"]
        if method == "UpdateMaster":
            for row in new:
                row["DocExtCost"] = row["ScrDocExtCost"]
                line = {"InvoiceLine": row["InvoiceLine"]}
                saved = tables(answers()[3])
                expense = saved["APInvExp"][0] | line | {"DocExpAmt": row["DocExtCost"]}
                ds.setdefault("APInvExp", []).append(expense)
                ds.setdefault("APInvExpTGLC", []).append(saved["APInvExpTGLC"][0] | line)
            for table in ("APInvDtl", "APInvExp", "APInvExpTGLC"):
                for row in ds[table]:
                    row["RowMod"] = ""
        return httpx.Response(200, json={"parameters": {"ds": ds, "lUpdateRan": True}})


async def write(replay: Replay, invoice: CanonicalAPInvoice | None = None) -> Any:
    connection = ErpConnection(
        base_url="https://epicor.example/server",
        company="LB",
        plant="MfgSys",
        username="testuser",
        api_key=SecretStr("k"),
        password=SecretStr("p"),
    )
    client = EpicorClient(connection, EpicorSettings(), transport=httpx.MockTransport(replay))
    return await write_misc_lines(
        client, saved_header(), invoice or make_invoice(), correlation_id="t"
    )


# ------------------------------------------------------------------ the check before the header
def test_a_good_line_is_entered_as_printed() -> None:
    line = one_line(quantity=Decimal("4"), unit_price=Decimal("25.00"))
    (checked,) = check_misc_lines(make_invoice(line))
    assert (checked.quantity, checked.unit_cost) == (Decimal("4"), Decimal("25.00"))
    assert checked.gl_account == GL


@pytest.mark.parametrize(
    ("quantity", "unit_price"),
    [
        (None, Decimal("100.00")),
        (Decimal("1"), None),
        (None, None),
    ],
)
def test_a_missing_quantity_or_price_gives_quantity_1_at_the_printed_total(
    quantity: Decimal | None, unit_price: Decimal | None
) -> None:
    line = one_line(quantity=quantity, unit_price=unit_price)
    (checked,) = check_misc_lines(make_invoice(line))
    assert (checked.quantity, checked.unit_cost) == (Decimal(1), Decimal("100.00"))


def test_lines_and_tax_must_add_up_to_the_total() -> None:
    assert len(check_misc_lines(make_invoice(tax="5.00"))) == 1
    wrong = make_invoice(tax="5.00", header={"total_amount": Decimal("100.00")})
    with pytest.raises(ErpRejectedError, match=r"add up to 105\.00, not to .* 100\.00"):
        check_misc_lines(wrong)


@pytest.mark.parametrize(
    ("invoice", "text"),
    [
        (make_invoice(one_line(description=" ")), "line 1 has no description"),
        (make_invoice(one_line(line_total=None)), "line 1 has no amount"),
        (make_invoice(one_line(quantity=None, line_total=Decimal("0"))), "line 1 has no amount"),
        (make_invoice(gls=[[]]), "line 1 has no GL account"),
        (make_invoice(gls=[[("601090", "100")]]), "GL account that is not complete"),
        (make_invoice(gls=[[("|80001|2005|LB", "100")]]), "GL account that is not complete"),
        (make_invoice(gls=[[(GL, "99.99")]]), "another amount than its GL allocation"),
        (make_invoice(one_line(), one_line()), "two lines have the same number"),
        (make_invoice(header={"currency": None}), "currency is missing"),
        (make_invoice(header={"total_amount": None}), "total amount is missing"),
    ],
)
def test_the_check_names_what_cannot_be_entered(invoice: CanonicalAPInvoice, text: str) -> None:
    with pytest.raises(ErpRejectedError) as caught:
        check_misc_lines(invoice)
    assert not isinstance(caught.value, ErpPartialWriteError)
    assert text in caught.value.user_message


@pytest.mark.parametrize(
    "invoice",
    [
        make_invoice(gls=[[(GL, "60"), (OTHER_GL, "40")]]),
        make_invoice(header={"discount_amount": Decimal("5")}),
        make_invoice(one_line(quantity=Decimal("3"), unit_price=Decimal("33.33"))),
    ],
)
def test_the_check_refuses_what_release_1_does_not_support(invoice: CanonicalAPInvoice) -> None:
    with pytest.raises(UnsupportedInvoice):
        check_misc_lines(invoice)


@pytest.mark.anyio
async def test_an_unsupported_invoice_after_the_header_is_a_partial_write() -> None:
    replay = Replay()
    with pytest.raises(ErpPartialWriteError, match="has a discount"):
        await write(replay, make_invoice(header={"discount_amount": Decimal("5")}))
    assert replay.requests == []


def test_the_check_refuses_no_lines_and_coding_for_other_lines() -> None:
    no_lines = make_invoice()
    no_lines.invoice_lines.clear()
    with pytest.raises(ErpRejectedError, match="has no lines; the GL coding does not match"):
        check_misc_lines(no_lines)


# ------------------------------------------------------------------ writing
@pytest.mark.anyio
async def test_writes_one_line_with_the_recorded_requests() -> None:
    replay = Replay(*answers())
    saved = await write(replay)
    assert replay.methods == METHODS
    for index, name in enumerate(CALLS):
        assert replay.body(index) == recorded(name)["request"]["body"], name
    assert saved["APInvHed"][0]["DocInvoiceVariance"] == 0


@pytest.mark.anyio
async def test_each_of_several_lines_gets_its_own_gl() -> None:
    invoice = make_invoice(
        one_line(description="Hotel"),
        one_line(
            line_number=2,
            description="Taxi",
            unit_price=Decimal("50.00"),
            line_total=Decimal("50.00"),
        ),
        gls=[[(GL, "100")], [(OTHER_GL, "50")]],
    )
    replay = FakeEpicor()

    saved = await write(replay, invoice)

    assert replay.methods == METHODS * 2
    assert [r["Description"] for r in saved["APInvDtl"]] == ["Hotel", "Taxi"]
    for table in ("APInvExp", "APInvExpTGLC"):
        assert [r["GLAccount"] for r in saved[table]] == [GL, OTHER_GL]
    # The second GL save marks only the second line's rows.
    assert [r["RowMod"] for r in replay.body(9)["ds"]["APInvExp"]] == ["", "U"]
    assert [r["RowMod"] for r in replay.body(9)["ds"]["APInvExpTGLC"]] == ["", "U"]


@pytest.mark.anyio
@pytest.mark.parametrize("failing", range(5))
async def test_a_refusal_is_a_partial_write_and_stops(failing: int) -> None:
    refusal = (400, {"ErrorMessage": "GL account is not valid."})
    replay = Replay(*answers()[:failing], refusal)
    with pytest.raises(ErpPartialWriteError) as caught:
        await write(replay)
    error = caught.value
    assert (error.group_id, error.invoice_number) == ("AGTEST02", "AGTEST-NP-001")
    assert "line 1 failed" in error.user_message
    assert "GL account is not valid." in error.user_message
    assert replay.methods == METHODS[: failing + 1]


@pytest.mark.anyio
async def test_a_refused_login_after_the_header_is_a_partial_write() -> None:
    with pytest.raises(ErpPartialWriteError):
        await write(Replay((401, {})))


@pytest.mark.anyio
@pytest.mark.parametrize("failing", [3, 4])
async def test_an_unclear_save_is_ambiguous_and_sent_once(failing: int) -> None:
    replay = Replay(*answers()[:failing], httpx.ReadTimeout("no answer"))
    with pytest.raises(ErpAmbiguousError):
        await write(replay)
    assert replay.methods == METHODS[: failing + 1]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("index", "table", "changes", "text"),
    [
        (2, "APInvDtl", {"ScrDocExtCost": 99.99}, "calculated another line amount"),
        (3, "APInvDtl", {"DocExtCost": 99.99}, "saved another line amount"),
        (3, "APInvDtl", {"DocExtCost": None}, "saved another line amount"),
        (3, "APInvExp", {"DocExpAmt": 99.99}, "saved another GL amount"),
        (3, "APInvExp", {"InvoiceLine": 9}, "expected one GL distribution"),
        (4, "APInvExp", {"GLAccount": "802003|||LB"}, "did not save the approved GL"),
        (4, "APInvExpTGLC", {"GLAccount": "802003|||LB"}, "did not save the approved GL"),
    ],
)
async def test_a_value_epicor_changed_is_a_partial_write(
    index: int, table: str, changes: dict[str, Any], text: str
) -> None:
    items = answers()
    tables(items[index])[table][0].update(changes)
    replay = Replay(*items)
    with pytest.raises(ErpPartialWriteError, match=text):
        await write(replay)
    assert replay.methods == METHODS[: index + 1]


@pytest.mark.anyio
async def test_two_gl_distributions_on_a_line_are_not_guessed_between() -> None:
    items = answers()
    expenses = tables(items[3])["APInvExp"]
    expenses.append(copy.deepcopy(expenses[0]))
    with pytest.raises(ErpPartialWriteError, match="expected one GL distribution, Epicor has 2"):
        await write(Replay(*items))
