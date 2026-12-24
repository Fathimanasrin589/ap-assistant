"""The tax writer (task #17), on the step 0 recordings. Never calls Epicor.

``po_tax`` recorded exactly our calls; ``non_po_tax_zero`` also called ChangeRateCode. A printed
tax that differs from Epicor's, and several codes, were not recorded: FakeEpicor makes up those
answers, so those tests prove our requests and checks only.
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

from ap_core.enums import ExtractorUsed, TaxMode, TaxTreatment
from ap_core.errors import ErpAmbiguousError, ErpPartialWriteError, ErpRejectedError
from ap_core.model import (
    CanonicalAPInvoice,
    ErpResolution,
    InvoiceHeader,
    JobContext,
    TaxMapping,
)
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.writer.tax import check_tax, write_tax

FIXTURES = Path(__file__).parent / "fixtures" / "epicor"
PO_CALLS = (
    "po_tax/19_GetNewAPInvTax",
    "po_tax/20_ChangeTaxCode",
    "po_tax/21_ChangeTaxableAmt",
    "po_tax/22_ChangeTaxAmt",
    "po_tax/23_UpdateMaster",
)
ZERO_CALLS = (
    "non_po_tax_zero/11_GetNewAPInvTax",
    "non_po_tax_zero/12_ChangeTaxCode",
    "non_po_tax_zero/14_ChangeTaxableAmt",
    "non_po_tax_zero/15_ChangeTaxAmt",
    "non_po_tax_zero/16_UpdateMaster",
)
METHODS = [name.split("_", 2)[2] for name in PO_CALLS]


def recorded(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data


def answers(calls: tuple[str, ...] = PO_CALLS) -> list[dict[str, Any]]:
    return [recorded(name)["response"] for name in calls]


def tax_row(answer: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = answer["parameters"]["ds"]["APInvTax"][0]
    return row


def before_tax(calls: tuple[str, ...] = PO_CALLS) -> dict[str, Any]:
    """The saved invoice as it was sent to the first tax call."""
    ds: dict[str, Any] = recorded(calls[0])["request"]["body"]["ds"]
    return ds


def after_tax() -> dict[str, Any]:
    ds: dict[str, Any] = answers()[-1]["parameters"]["ds"]
    return ds


def tax(code: str = "20", taxable: str = "4000.00", amount: str = "200.00") -> TaxMapping:
    return TaxMapping(
        tax_code=code,
        treatment=TaxTreatment.STANDARD if Decimal(amount) else TaxTreatment.ZERO_RATED,
        taxable_amount=Decimal(taxable),
        tax_amount=Decimal(amount),
    )


def make_invoice(*mappings: TaxMapping, currency: str | None = "AED") -> CanonicalAPInvoice:
    return CanonicalAPInvoice(
        job_context=JobContext(
            job_id=uuid4(),
            file_name="invoice.pdf",
            file_fingerprint_sha256="a" * 64,
            extractor_used=next(iter(ExtractorUsed)),
            company="LB",
        ),
        invoice_header=InvoiceHeader(invoice_number="AGTEST-FN-PT-01", currency=currency),
        erp_resolution=ErpResolution(batch_id="AGTEST06", tax_mappings=list(mappings)),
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
    """Calculates 5% itself, keeps a ChangeTaxAmt override, and saves any number of rows."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        ds = body["ds"]
        method = self.methods[-1]
        if method == "GetNewAPInvTax":
            ds.setdefault("APInvTax", []).append(copy.deepcopy(tax_row(answers()[0])))
        new = next((r for r in ds["APInvTax"] if r["RowMod"] == "A"), {})
        if method == "ChangeTaxCode":
            new.update(TaxCode=body["ProposedTaxCode"], RateCode="5")
        if method == "ChangeTaxableAmt":
            amount = body["ProposedTaxableAmt"]
            new.update(ScrDocTaxableAmt=amount, ScrDocTaxAmt=round(amount * 0.05, 2))
        if method == "ChangeTaxAmt":
            new["ScrDocTaxAmt"] = body["ProposedTaxAmt"]
        if method == "UpdateMaster":
            new.update(
                DocTaxableAmt=new["ScrDocTaxableAmt"], DocTaxAmt=new["ScrDocTaxAmt"], RowMod=""
            )
        return httpx.Response(200, json={"parameters": {"ds": ds, "lUpdateRan": True}})


async def write(
    replay: Replay, *mappings: TaxMapping, ds: dict[str, Any] | None = None, mode: str = "MANUAL"
) -> Any:
    connection = ErpConnection(
        base_url="https://epicor.example/server",
        company="LB",
        plant="MfgSys",
        username="testuser",
        api_key=SecretStr("k"),
        password=SecretStr("p"),
    )
    client = EpicorClient(
        connection,
        EpicorSettings(tax_mode=TaxMode(mode)),
        transport=httpx.MockTransport(replay),
    )
    return await write_tax(
        client,
        before_tax() if ds is None else ds,
        make_invoice(*mappings),
        correlation_id="t",
    )


# ------------------------------------------------------------------ the check before the header
def test_the_check_returns_the_approved_tax_by_code() -> None:
    assert check_tax(make_invoice(), TaxMode.MANUAL) == {}
    zero = tax("24", "100.00", "0.00")
    assert check_tax(make_invoice(tax(), zero), TaxMode.MANUAL) == {"20": tax(), "24": zero}


@pytest.mark.parametrize(
    ("invoice", "text"),
    [
        (make_invoice(tax(), tax()), "tax code 20 is used twice"),
        (make_invoice(tax(" ")), "a tax has no tax code"),
        (make_invoice(tax(taxable="0.00")), "tax code 20 has no taxable amount"),
        (make_invoice(tax(), currency=None), "the currency is missing"),
    ],
)
def test_the_check_names_what_is_wrong(invoice: CanonicalAPInvoice, text: str) -> None:
    with pytest.raises(ErpRejectedError) as caught:
        check_tax(invoice, TaxMode.MANUAL)
    assert not isinstance(caught.value, ErpPartialWriteError)
    assert text in caught.value.user_message


def test_calculated_tax_is_not_built() -> None:
    with pytest.raises(NotImplementedError):
        check_tax(make_invoice(tax()), TaxMode.CALCULATED)


# ------------------------------------------------------------------ adding a row
@pytest.mark.anyio
async def test_adds_the_tax_row_with_the_recorded_requests() -> None:
    replay = Replay(*answers())
    saved = await write(replay, tax())
    assert replay.methods == METHODS
    for index, name in enumerate(PO_CALLS):
        assert replay.body(index) == recorded(name)["request"]["body"], name
    assert saved["APInvHed"][0]["DocInvoiceVariance"] == 0


@pytest.mark.anyio
async def test_a_zero_rated_tax_gets_its_0_00_row() -> None:
    replay = Replay(*answers(ZERO_CALLS))
    saved = await write(replay, tax("24", "100.00", "0.00"), ds=before_tax(ZERO_CALLS))
    assert replay.methods == METHODS
    assert replay.body(3)["ProposedTaxAmt"] == 0
    assert [(r["TaxCode"], r["DocTaxAmt"]) for r in saved["APInvTax"]] == [("24", 0.0)]


@pytest.mark.anyio
async def test_the_printed_tax_wins_over_epicors_calculation() -> None:
    replay = FakeEpicor()
    saved = await write(replay, tax(amount="200.01"))
    assert replay.methods.index("ChangeTaxAmt") > replay.methods.index("ChangeTaxableAmt")
    assert [r["DocTaxAmt"] for r in saved["APInvTax"]] == [200.01]


@pytest.mark.anyio
async def test_several_codes_get_one_row_each() -> None:
    replay = FakeEpicor()
    saved = await write(replay, tax("20", "3000.00", "150.00"), tax("24", "1000.00", "0.00"))
    assert replay.methods == METHODS * 2
    assert [(r["TaxCode"], r["DocTaxAmt"]) for r in saved["APInvTax"]] == [
        ("20", 150.0),
        ("24", 0.0),
    ]


# ------------------------------------------------------------------ rows Epicor has already
@pytest.mark.anyio
async def test_an_equal_row_is_kept_and_nothing_is_added() -> None:
    replay = Replay()
    ds = after_tax()
    assert await write(replay, tax(), ds=ds) == ds
    assert replay.requests == []


@pytest.mark.anyio
async def test_no_tax_and_no_rows_does_nothing() -> None:
    replay = Replay()
    await write(replay)
    assert replay.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("mappings", "text"),
    [
        ((), "tax code 20, which is not approved"),
        ((tax("24", "4000.00", "0.00"),), "tax code 20, which is not approved"),
        ((tax(amount="200.01"),), "but 200.01 on 4000.00 was approved"),
        ((tax(taxable="3000.00"),), "but 200.00 on 3000.00 was approved"),
    ],
)
async def test_another_tax_row_stops_without_a_call(
    mappings: tuple[TaxMapping, ...], text: str
) -> None:
    replay = Replay()
    with pytest.raises(ErpPartialWriteError) as caught:
        await write(replay, *mappings, ds=after_tax())
    assert text in caught.value.user_message
    assert (caught.value.group_id, caught.value.invoice_number) == ("AGTEST06", "AGTEST-FN-PT-01")
    assert replay.requests == []


@pytest.mark.anyio
async def test_the_same_code_twice_in_epicor_stops() -> None:
    ds = after_tax()
    ds["APInvTax"].append(copy.deepcopy(ds["APInvTax"][0]))
    with pytest.raises(ErpPartialWriteError, match="tax code 20 twice"):
        await write(Replay(), tax(), ds=ds)


# ------------------------------------------------------------------ failures
@pytest.mark.anyio
@pytest.mark.parametrize("failing", range(5))
async def test_a_refusal_is_a_partial_write_and_stops(failing: int) -> None:
    replay = Replay(*answers()[:failing], (400, {"ErrorMessage": "Tax code is not valid."}))
    with pytest.raises(ErpPartialWriteError) as caught:
        await write(replay, tax())
    assert "Tax code is not valid." in caught.value.user_message
    assert replay.methods == METHODS[: failing + 1]


@pytest.mark.anyio
async def test_an_unclear_save_is_ambiguous_and_sent_once() -> None:
    replay = Replay(*answers()[:4], httpx.ReadTimeout("no answer"))
    with pytest.raises(ErpAmbiguousError):
        await write(replay, tax())
    assert replay.methods == METHODS


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("index", "changes", "text"),
    [
        (3, {"TaxCode": "21"}, "did not accept tax code 20"),
        (3, {"RateCode": ""}, "it has no rate"),
        (3, {"ScrDocTaxAmt": 199.99}, "did not accept the approved amounts"),
        (3, {"ScrDocTaxableAmt": 8000.0}, "did not accept the approved amounts"),
        (4, {"DocTaxAmt": 199.99}, "Epicor has tax 199.99"),
        (4, {"DocTaxAmt": None}, "Epicor has tax None"),
    ],
)
async def test_a_value_epicor_changed_is_a_partial_write(
    index: int, changes: dict[str, Any], text: str
) -> None:
    items = answers()
    tax_row(items[index]).update(changes)
    replay = Replay(*items)
    with pytest.raises(ErpPartialWriteError, match=text):
        await write(replay, tax())
    assert replay.methods == METHODS[: index + 1]


@pytest.mark.anyio
async def test_a_row_missing_after_the_save_is_a_partial_write() -> None:
    items = answers()
    items[4]["parameters"]["ds"]["APInvTax"] = []
    with pytest.raises(ErpPartialWriteError, match="did not save tax code 20"):
        await write(Replay(*items), tax())
