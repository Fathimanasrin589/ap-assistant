"""The invoice header writer (task #11), on the step 0 recordings. Never calls Epicor.

ChangeCurrencyMaster was not recorded in step 0: its answers here are made up from the recorded
rows, so those tests prove our requests and checks, not Epicor's behaviour.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ap_core.enums import ExtractorUsed
from ap_core.errors import ErpAmbiguousError, ErpPartialWriteError, ErpRejectedError
from ap_core.model import (
    CanonicalAPInvoice,
    ErpResolution,
    InvoiceHeader,
    JobContext,
    ResolvedVendor,
)
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.writer.header import write_header

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "epicor" / "non_po"
CALLS = (
    "04_GetNewAPInvHedInvoice",
    "05_ChangeVendorID",
    "06_ChangeInvoiceDate",
    "07_ChangeInvoiceVendorAmt",
    "08_UpdateMaster",
)
METHODS = [name[3:] for name in CALLS]


def recorded(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data


def answers() -> list[dict[str, Any]]:
    """Epicor's five recorded answers, in call order."""
    return [recorded(name)["response"] for name in CALLS]


def row_of(answer: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = answer["parameters"]["ds"]["APInvHed"][0]
    return row


def make_invoice(
    header: dict[str, Any] | None = None, resolution: dict[str, Any] | None = None
) -> CanonicalAPInvoice:
    """The step 0 invoice AGTEST-NP-001, with some values changed."""
    header_values: dict[str, Any] = {
        "invoice_number": "AGTEST-NP-001",
        "invoice_date": "2026-12-23",
        "currency": "AED",
        "total_amount": Decimal("100.00"),
    }
    resolution_values: dict[str, Any] = {
        "vendor": ResolvedVendor(vendor_internal_id="1", vendor_code="SUP00001"),
        "currency_erp_code": "AED",
        "batch_id": "AGTEST02",
        "apply_date": date(2026, 12, 23),
    }
    return CanonicalAPInvoice(
        job_context=JobContext(
            job_id=uuid4(),
            file_name="invoice.pdf",
            file_fingerprint_sha256="a" * 64,
            extractor_used=next(iter(ExtractorUsed)),
            company="LB",
        ),
        invoice_header=InvoiceHeader(**(header_values | (header or {}))),
        erp_resolution=ErpResolution(**(resolution_values | (resolution or {}))),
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
    return await write_header(client, invoice or make_invoice(), correlation_id="t")


# ------------------------------------------------------------------ the normal path
async def test_writes_the_header_with_the_recorded_requests() -> None:
    replay = Replay(*answers())

    saved = await write(replay)

    assert replay.methods == METHODS
    for index, name in enumerate(CALLS):
        expected = recorded(name)["request"]["body"]
        # Step 0 also typed a test description, which the adapter doesn't set.
        for row in expected["ds"].get("APInvHed", []):
            row["Description"] = ""
        sent = replay.body(index)
        for row in sent["ds"].get("APInvHed", []):
            row["Description"] = ""
        assert sent == expected, name
    assert saved["APInvHed"][0]["InvoiceNum"] == "AGTEST-NP-001"
    assert saved["APInvHed"][0]["RowMod"] == ""


async def test_the_total_is_sent_exactly() -> None:
    items = answers()
    row_of(items[3])["ScrDocInvoiceVendorAmt"] = 1234567.89
    row_of(items[4])["DocInvoiceVendorAmt"] = 1234567.89
    replay = Replay(*items)
    await write(replay, make_invoice({"total_amount": Decimal("1234567.89")}))
    assert b'"ProposedInvoiceVendorAmt":1234567.89,' in replay.requests[3].content.replace(
        b" ", b""
    )


# ------------------------------------------------------------------ before Epicor is called
@pytest.mark.parametrize(
    ("header", "resolution", "text"),
    [
        ({"invoice_number": None}, {}, "invoice number"),
        ({"invoice_number": "  "}, {}, "invoice number"),
        ({"invoice_date": None}, {}, "invoice date"),
        ({"invoice_date": "23/12/2026"}, {}, "invoice date"),
        ({"currency": None}, {}, "currency"),
        ({"total_amount": None}, {}, "total amount"),
        ({"total_amount": Decimal("0")}, {}, "total amount"),
        ({}, {"vendor": None}, "supplier"),
        ({}, {"currency_erp_code": None}, "currency"),
        ({}, {"batch_id": None}, "AP group"),
        ({}, {"apply_date": None}, "apply date"),
    ],
)
async def test_a_missing_value_stops_before_any_call(
    header: dict[str, Any], resolution: dict[str, Any], text: str
) -> None:
    replay = Replay()
    with pytest.raises(ErpRejectedError) as caught:
        await write(replay, make_invoice(header, resolution))
    assert caught.value.user_message.endswith(f"Missing or not valid: {text}.")
    assert replay.requests == []


# ------------------------------------------------------------------ before the save
async def test_a_supplier_warning_stops_before_the_save() -> None:
    items = answers()
    items[1]["parameters"]["confirmMsg"] = "Supplier is on payment hold."
    replay = Replay(*items)
    with pytest.raises(ErpRejectedError, match="confirm the supplier") as caught:
        await write(replay)
    assert "Supplier is on payment hold." in caught.value.user_message
    assert replay.methods == METHODS[:2]


@pytest.mark.parametrize(
    ("field", "value", "text"),
    [
        ("VendorNum", 2, "supplier"),
        ("InvoiceNum", "AGTEST-NP-00", "invoice number"),
        ("InvoiceDate", "2026-12-24T00:00:00", "invoice date"),
        ("ApplyDate", "2026-11-30T00:00:00", "apply date"),
        ("CurrencyCode", "0", "currency"),
        ("ScrDocInvoiceVendorAmt", 100.01, "total amount"),
        ("ScrDocInvoiceVendorAmt", None, "total amount"),
        ("GroupID", "OTHER", "AP group"),
    ],
)
async def test_a_value_epicor_changed_stops_before_the_save(
    field: str, value: Any, text: str
) -> None:
    items = answers()
    row_of(items[3])[field] = value
    replay = Replay(*items)
    with pytest.raises(ErpRejectedError, match=f"did not accept the {text}$") as caught:
        await write(replay)
    assert not isinstance(caught.value, ErpPartialWriteError)
    assert "UpdateMaster" not in replay.methods


@pytest.mark.parametrize("failing", range(4))
async def test_a_dropped_connection_before_the_save_is_rejected(failing: int) -> None:
    replay = Replay(*answers()[:failing], httpx.ReadTimeout("no answer"))
    with pytest.raises(ErpRejectedError):
        await write(replay)
    assert replay.methods == METHODS[: failing + 1]


# ------------------------------------------------------------------ foreign currency
def usd_answers(rate: float = 3.6725) -> list[dict[str, Any]]:
    """The recorded answers with a made-up ChangeCurrencyMaster answer after the date."""
    items = answers()
    currency = copy.deepcopy(items[2])
    for item in (currency, items[3], items[4]):
        row_of(item).update({"CurrencyCode": "0", "ExchangeRate": rate})
    return [*items[:3], currency, *items[3:]]


USD = ({"currency": "USD"}, {"currency_erp_code": "0"})


async def test_another_currency_is_set_with_epicors_code_and_rate_group() -> None:
    replay = Replay(*usd_answers())
    await write(replay, make_invoice(*USD))
    assert replay.methods == [*METHODS[:3], "ChangeCurrencyMaster", *METHODS[3:]]
    body = replay.body(3)
    assert (body["ProposedCurrencyCode"], body["vRateGrpCode"]) == ("0", "MAIN")


async def test_a_currency_without_an_exchange_rate_is_rejected() -> None:
    replay = Replay(*usd_answers(rate=0.0))
    with pytest.raises(ErpRejectedError, match="no exchange rate"):
        await write(replay, make_invoice(*USD))
    assert "UpdateMaster" not in replay.methods


# ------------------------------------------------------------------ a locked group
async def test_a_group_locked_after_our_check_stops_at_the_first_call() -> None:
    path = FIXTURES.parent / "non_po_errors" / "locked_GetNewAPInvHedInvoice.json"
    error = json.loads(path.read_text(encoding="utf-8"))
    replay = Replay((error["status"], error["response"]))
    with pytest.raises(ErpRejectedError) as caught:
        await write(replay)
    assert not isinstance(caught.value, ErpPartialWriteError)
    assert "Another user has this AP group locked" in caught.value.user_message
    assert replay.methods == METHODS[:1]


# ------------------------------------------------------------------ the save
async def test_a_refused_save_is_rejected_and_sent_once() -> None:
    error = json.loads(
        (FIXTURES.parent / "non_po_errors" / "duplicate_UpdateMaster.json").read_text(
            encoding="utf-8"
        )
    )
    replay = Replay(*answers()[:4], (error["status"], error["response"]))
    with pytest.raises(ErpRejectedError) as caught:
        await write(replay)
    assert not isinstance(caught.value, ErpPartialWriteError)
    assert "already exists in Epicor" in caught.value.user_message
    assert replay.methods == METHODS


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("no answer"), (500, {})])
async def test_an_unclear_save_is_ambiguous_and_sent_once(failure: Any) -> None:
    replay = Replay(*answers()[:4], failure)
    with pytest.raises(ErpAmbiguousError):
        await write(replay)
    assert replay.methods == METHODS


@pytest.mark.parametrize("flags", [{"lUpdateRan": False}, {"requiresUserInput": True}])
async def test_an_unconfirmed_save_is_ambiguous(flags: dict[str, bool]) -> None:
    items = answers()
    items[4]["parameters"].update({"opMessage": "Continue?"} | flags)
    with pytest.raises(ErpAmbiguousError) as caught:
        await write(Replay(*items))
    assert caught.value.erp_message == "Continue?"


async def test_a_header_saved_with_other_values_is_a_partial_write() -> None:
    items = answers()
    row_of(items[4])["DocInvoiceVendorAmt"] = 99.0
    with pytest.raises(ErpPartialWriteError, match="total amount") as caught:
        await write(Replay(*items))
    assert (caught.value.group_id, caught.value.invoice_number) == ("AGTEST02", "AGTEST-NP-001")


async def test_a_message_beside_a_confirmed_save_is_logged_without_its_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    items = answers()
    items[4]["parameters"]["opMessage"] = "private text"
    await write(Replay(*items))
    assert "opMessage" in caplog.text
    assert "private text" not in caplog.text
