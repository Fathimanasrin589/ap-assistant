"""The lookups (task #8) against Epicor's real answers recorded in step 0 (task #4).

Each test replays a fixture from ``fixtures/epicor/lookups`` through httpx.MockTransport and
checks both the question sent (path, OData query) and how the answer is read. Never calls
Epicor; the credentials are fake test values.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from ap_core.errors import (
    ContractViolation,
    ErpAmbiguousError,
    ErpConfigurationError,
    ErpError,
)
from ap_epicor import lookups
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.currency import currency_map, epicor_currency_code

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "epicor" / "lookups"


def recorded(name: str) -> dict[str, Any]:
    """The response body Epicor gave in step 0."""
    data: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data["response"]  # type: ignore[no-any-return]


class Replay:
    """Answers each request with the next body (or an (status, body) pair) and records it."""

    def __init__(self, *answers: Any) -> None:
        self._answers: Iterator[Any] = iter(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = next(self._answers)
        if isinstance(answer, tuple):
            status, body = answer
            return httpx.Response(status, json=body)
        return httpx.Response(200, json=answer)

    def path(self, index: int = 0) -> str:
        """The service/resource part of the URL, e.g. 'Erp.BO.VendorSvc/Vendors'."""
        return self.requests[index].url.path.split("/odata/LB/", 1)[1]

    def param(self, name: str, index: int = 0) -> str | None:
        return self.requests[index].url.params.get(name)


def client_for(replay: Replay) -> EpicorClient:
    connection = ErpConnection(
        base_url="https://epicor.test/server",
        company="LB",
        plant="MfgSys",
        username="tester",
        api_key=SecretStr("test-api-key-not-real"),
        password=SecretStr("test-password-not-real"),
    )
    return EpicorClient(
        connection, EpicorSettings(timeout_seconds=5), transport=httpx.MockTransport(replay)
    )


# --------------------------------------------------------------------------- companies, currency
async def test_list_companies_reads_the_bo_reader_list() -> None:
    replay = Replay(recorded("01_companies"))
    companies = await lookups.list_companies(client_for(replay))

    assert replay.path() == "Ice.Lib.BOReaderSvc/GetList"
    assert json.loads(replay.requests[0].content)["serviceNamespace"] == "Ice:BO:Company"
    assert [c.company for c in companies] == ["FA", "KM", "LB", "NF", "RA"]
    assert companies[2].name == "Company LB"


async def test_currencies_map_iso_to_epicor_codes() -> None:
    replay = Replay(recorded("04_currencies"))
    currencies = await lookups.get_currencies(client_for(replay), "LB")

    assert replay.path() == "Erp.BO.CurrencySvc/Currencies"
    assert replay.param("$filter") == "Inactive eq false"
    mapping = currency_map(currencies)
    assert mapping["USD"] == "0"  # Epicor's own code, not the ISO one (step 0 finding 2)
    assert mapping["EUR"] == "1"
    assert epicor_currency_code(" usd ", mapping) == "0"
    assert epicor_currency_code("XYZ", mapping) is None  # never guessed


# --------------------------------------------------------------------------- suppliers
async def test_search_vendors_by_tax_id_and_mapping() -> None:
    replay = Replay(recorded("03_vendor_by_id"))
    vendors = await lookups.search_vendors(client_for(replay), "LB", tax_id="100000000000003")

    assert replay.path() == "Erp.BO.VendorSvc/Vendors"
    assert replay.param("$filter") == "Inactive eq false and (TaxPayerID eq '100000000000003')"
    assert replay.param("$top") == "25"
    vendor = vendors[0]
    assert (vendor.vendor_internal_id, vendor.vendor_code) == ("1", "SUP00001")
    assert vendor.tax_id is None  # SUP00001 has no TRN: empty becomes None, never ""
    assert vendor.terms_code == "Term"
    assert vendor.currency_erp_code == "AED"
    assert not vendor.on_hold


async def test_search_vendors_by_name_escapes_quotes() -> None:
    replay = Replay({"value": []})
    await lookups.search_vendors(client_for(replay), "LB", name_query="O'Brien", code="SUP1")
    assert replay.param("$filter") == (
        "Inactive eq false and (VendorID eq 'SUP1' or "
        "contains(Name,'O''Brien') or contains(LegalName,'O''Brien'))"
    )


async def test_search_vendors_without_keys_lists_active_suppliers() -> None:
    replay = Replay(recorded("02_vendors_list"))
    vendors = await lookups.search_vendors(client_for(replay), "LB", limit=10)
    assert replay.param("$filter") == "Inactive eq false"
    assert vendors[0].vendor_code == "SUP00001"
    assert len(vendors) == 3


# --------------------------------------------------------------------------- groups
async def test_open_batches_leave_out_locked_groups() -> None:
    replay = Replay(recorded("05_groups"))
    batches = await lookups.list_open_batches(client_for(replay), "LB")

    assert replay.path() == "Erp.BO.APInvGrpSvc/APInvGrps"  # a list read, never GetByID
    assert replay.param("$orderby") == "ApplyDate desc"
    assert [b.batch_id for b in batches] == ["AP202612", "AP202614", "AGTEST01", "autotest"]
    assert "Test" not in [b.batch_id for b in batches]  # locked by a user in step 0
    assert batches[0].apply_date == date(2026, 12, 21)
    assert (batches[0].fiscal_year, batches[0].fiscal_period) == (2026, 12)
    assert all(b.locked_by is None for b in batches)


async def test_open_batches_respect_the_limit() -> None:
    replay = Replay(recorded("05_groups"))
    assert len(await lookups.list_open_batches(client_for(replay), "LB", limit=2)) == 2


# --------------------------------------------------------------------------- POs and receipts
async def test_open_pos_for_a_supplier() -> None:
    replay = Replay(recorded("08_open_pos"))
    orders = await lookups.list_open_pos(client_for(replay), "LB", "1")

    assert replay.path() == "Erp.BO.POSvc/POes"
    assert replay.param("$filter") == "VendorNum eq 1 and OpenOrder eq true and Approve eq true"
    assert [o.po_number for o in orders] == ["5", "6", "7"]
    assert orders[0].order_date == date(2026, 2, 24)


def recorded_po_receipts() -> dict[str, Any]:
    """RcvDtls for PO 13 as recorded in step 0 for PO invoices (#14): received, not invoiced."""
    path = FIXTURES.parent / "po" / "02_RcvDtls_before.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data["response"]  # type: ignore[no-any-return]


async def test_received_receipts_with_exact_decimals_and_no_orderby() -> None:
    replay = Replay(recorded_po_receipts())
    receipts = await lookups.list_uninvoiced_receipts(client_for(replay), "LB", "1", "13")

    assert replay.path() == "Erp.BO.ReceiptSvc/RcvDtls"
    assert replay.param("$filter") == (
        "VendorNum eq 1 and Received eq true and Invoiced eq false and PONum eq 13"
    )
    assert "Received" in (replay.param("$select") or "").split(",")
    assert replay.param("$orderby") is None  # HTTP 500 on RcvDtls (AP guide 8.2)
    [receipt] = receipts
    assert (receipt.po_number, receipt.po_line, receipt.pack_slip, receipt.pack_line) == (
        "13",
        1,
        "13-1",
        1,
    )
    assert receipt.quantity == Decimal("25")
    assert receipt.unit_cost == Decimal("400")
    assert isinstance(receipt.unit_cost, Decimal)
    assert receipt.receipt_date == date(2026, 11, 27)


async def test_receipts_never_received_are_never_offered() -> None:
    # PO 11's lines were entered but never received (no ReceiptDate, no Received flag): Epicor
    # can't bill them (step0-po.md finding 1). Even if Epicor returned them, they are skipped.
    replay = Replay(recorded("07_receipts_uninvoiced"))
    receipts = await lookups.list_uninvoiced_receipts(client_for(replay), "LB", "1", "11")
    assert receipts == []


async def test_a_receipt_marked_not_received_is_skipped() -> None:
    answer = recorded_po_receipts()
    unreceived = {**answer["value"][0], "PackSlip": "13-2", "Received": False}
    replay = Replay({**answer, "value": [*answer["value"], unreceived]})
    receipts = await lookups.list_uninvoiced_receipts(client_for(replay), "LB", "1")
    assert [r.pack_slip for r in receipts] == ["13-1"]


@pytest.mark.parametrize("bad", ["SUP00001", "", "1; drop"])
async def test_a_non_numeric_supplier_id_is_refused_before_any_call(bad: str) -> None:
    replay = Replay()
    with pytest.raises(ContractViolation):
        await lookups.list_uninvoiced_receipts(client_for(replay), "LB", bad)
    assert replay.requests == []


# --------------------------------------------------------------------------- GL and segments
async def test_expense_accounts_keep_only_debit_accounts() -> None:
    replay = Replay(recorded("09_gl_expense_accounts"))
    accounts = await lookups.list_expense_gl_accounts(client_for(replay), "LB")

    assert replay.path() == "Erp.BO.GLAcctDispSvc/GLAcctDisps"
    assert replay.param("$filter") == "Active eq true and COACode eq 'Main' and CatType eq 'I'"
    assert replay.param("$skip") == "0"
    assert len(accounts) == 4  # the 2 revenue accounts are dropped (step 0 finding 6)
    assert "Revenue" not in " ".join(a.description or "" for a in accounts)
    assert accounts[0].display == accounts[0].gl_account  # GLAcctDisp1 is empty in LB


async def test_dimension_values_are_read_page_by_page() -> None:
    page1 = {"value": [{"SegmentNbr": 2, "SegmentCode": f"{n:05d}"} for n in range(100)]}
    page2 = recorded("10_gl_segments")
    page2 = {"value": [r for r in page2["value"] if r["SegmentNbr"] == 2]}
    replay = Replay(page1, page2)

    values = await lookups.list_dimension_values(client_for(replay), "LB", 2)

    assert len(values) == 103
    assert [replay.param("$skip", i) for i in range(2)] == ["0", "100"]
    assert "SegmentNbr eq 2" in (replay.param("$filter") or "")
    assert values[-1].name == "Department 90001"  # Epicor's leading space trimmed


async def test_dimension_index_must_be_positive() -> None:
    with pytest.raises(ContractViolation):
        await lookups.list_dimension_values(client_for(Replay()), "LB", 0)


# --------------------------------------------------------------------------- tax, doc types
async def test_tax_codes_are_listed_as_epicor_has_them() -> None:
    replay = Replay(recorded("11_tax_codes"))
    codes = await lookups.list_tax_codes(client_for(replay), "LB")

    assert replay.path() == "Erp.BO.SalesTaxSvc/SalesTaxes"
    assert [c.tax_code for c in codes][:3] == ["5", "10", "11"]
    by_code = {c.tax_code: c for c in codes}
    assert by_code["90"].description == "Reverse Charge"
    assert by_code["20"].rate_percent is None  # no rate on the code (step 0 finding 8)
    assert len(codes) == 12


async def test_doc_types_empty_until_the_admin_creates_apinv() -> None:
    replay = Replay(recorded("12_doc_types"))
    assert await lookups.list_doc_types(client_for(replay), "LB") == []
    assert replay.path() == "Ice.BO.DocTypeSvc/DocTypes"


async def test_doc_types_leave_out_inactive_ones() -> None:
    replay = Replay(
        {
            "value": [
                {"DocTypeID": "APINV", "Description": "AP invoice"},
                {"DocTypeID": "OLD", "Description": "Old", "Inactive": True},
            ]
        }
    )
    assert [d.doc_type_id for d in await lookups.list_doc_types(client_for(replay), "LB")] == [
        "APINV"
    ]


# --------------------------------------------------------------------------- failures
async def test_a_refused_lookup_is_a_configuration_error() -> None:
    replay = Replay((401, {"ErrorMessage": "Access denied"}))
    with pytest.raises(ErpConfigurationError):
        await lookups.get_currencies(client_for(replay), "LB")


async def test_a_failed_read_is_never_ambiguous() -> None:
    replay = Replay((500, {"ErrorMessage": "Server error"}))
    with pytest.raises(ErpError) as caught:
        await lookups.search_vendors(client_for(replay), "LB", code="SUP00001")
    assert not isinstance(caught.value, ErpAmbiguousError)  # a read changes nothing
