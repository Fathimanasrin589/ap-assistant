"""find_duplicate_invoice (task #13): "is this supplier + invoice number already in Epicor?"

The header and line rows are taken from Epicor's real answers: the step 0 lookups (task #4,
``fixtures/epicor/lookups``) and Nandhana's step 0 invoice AGTEST-NP-001 in group AGTEST02
(task #5, ``fixtures/epicor/non_po/15_GetByID.json``), which proved the field names
DocInvoiceVariance, InvoiceLine and DocVariance. Never calls Epicor.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from ap_core.errors import ContractViolation, ErpAmbiguousError, ErpError
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.lookups import find_duplicate_invoice

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "epicor"


def _load(relative: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / relative).read_text(encoding="utf-8"))
    return data


def _real_invoice() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """AGTEST-NP-001 as Epicor answered for it: header row and line rows."""
    tables = _load("non_po/15_GetByID.json")["response"]["returnObj"]
    return copy.deepcopy(tables["APInvHed"][0]), copy.deepcopy(tables["APInvDtl"])


def header_answer(**changes: Any) -> dict[str, Any]:
    header, _ = _real_invoice()
    header.update(changes)
    return {"value": [header]}


def lines_answer(*variances: Any) -> dict[str, Any]:
    _, lines = _real_invoice()
    rows = []
    for number, variance in enumerate(variances, start=1):
        row = copy.deepcopy(lines[0])
        row.update({"InvoiceLine": number, "DocVariance": variance})
        rows.append(row)
    return {"value": rows}


class Replay:
    def __init__(self, *answers: Any) -> None:
        self._answers: Iterator[Any] = iter(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = next(self._answers)
        if isinstance(answer, tuple):
            return httpx.Response(answer[0], json=answer[1])
        return httpx.Response(200, json=answer)

    def path(self, index: int) -> str:
        return self.requests[index].url.path.split("/odata/LB/", 1)[1]

    def param(self, index: int, name: str) -> str | None:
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


async def check(replay: Replay, number: str = "AGTEST-NP-001") -> Any:
    return await find_duplicate_invoice(client_for(replay), "LB", "1", number)


# --------------------------------------------------------------------------- not found
async def test_not_found_is_none_and_reads_no_lines() -> None:
    replay = Replay(_load("lookups/06c_duplicate_not_found.json")["response"])

    assert await check(replay, "NO-SUCH-INV-0001") is None

    assert len(replay.requests) == 1  # no line lookup when there is no invoice
    assert replay.path(0) == "Erp.BO.APInvoiceSvc/APInvoices"
    assert replay.param(0, "$filter") == "VendorNum eq 1 and InvoiceNum eq 'NO-SUCH-INV-0001'"


# --------------------------------------------------------------------------- found
async def test_found_and_balanced_like_the_real_step0_invoice() -> None:
    replay = Replay(header_answer(), lines_answer(0.0))

    found = await check(replay)

    assert found is not None
    assert (found.batch_id, found.vendor_internal_id, found.invoice_number) == (
        "AGTEST02",
        "1",
        "AGTEST-NP-001",
    )
    assert not found.posted
    assert found.balanced
    assert replay.param(0, "$select") == "GroupID,VendorNum,InvoiceNum,Posted,DocInvoiceVariance"
    assert replay.path(1) == "Erp.BO.APInvoiceSvc/APInvDtls"
    assert replay.param(1, "$filter") == "VendorNum eq 1 and InvoiceNum eq 'AGTEST-NP-001'"
    assert replay.param(1, "$select") == "InvoiceLine,DocVariance"


async def test_the_step0_duplicate_answer_is_found_too() -> None:
    row = _load("lookups/06b_duplicate_found.json")["response"]["value"][0]
    replay = Replay({"value": [{**row, "DocInvoiceVariance": 0.0}]}, lines_answer(0.0))
    found = await find_duplicate_invoice(client_for(replay), "LB", "1", row["InvoiceNum"])
    assert found is not None
    assert found.batch_id == row["GroupID"]


@pytest.mark.parametrize(
    ("header_variance", "line_variances"),
    [
        (-1050.0, ()),  # header saved, no lines yet: the classic half-written invoice
        (-50.0, (0.0,)),  # the tax row is missing
        (0.0, (0.0, 12.5)),  # a line's GL distribution doesn't match its cost
        (None, (0.0,)),  # Epicor gave no header variance: never assumed to be 0
        (0.0, (None,)),  # no line variance: never assumed to be 0
        (0.0, ()),  # no lines at all
    ],
)
async def test_any_variance_or_missing_value_is_not_balanced(
    header_variance: Any, line_variances: tuple[Any, ...]
) -> None:
    replay = Replay(
        header_answer(DocInvoiceVariance=header_variance), lines_answer(*line_variances)
    )
    found = await check(replay)
    assert found is not None
    assert not found.balanced


async def test_a_posted_invoice_is_reported_as_posted() -> None:
    replay = Replay(header_answer(Posted=True, GroupID=""), lines_answer(0.0))
    found = await check(replay)
    assert found is not None
    assert found.posted
    assert found.batch_id is None  # empty becomes None, never ""


async def test_many_lines_are_read_page_by_page() -> None:
    first_page = lines_answer(*([0.0] * 100))
    replay = Replay(header_answer(), first_page, lines_answer(0.0, 3.0))
    found = await check(replay)
    assert found is not None
    assert not found.balanced  # the bad line was on the second page
    assert [replay.param(i, "$skip") for i in (1, 2)] == ["0", "100"]


# --------------------------------------------------------------------------- input and failures
async def test_quotes_in_the_invoice_number_are_escaped() -> None:
    replay = Replay({"value": []})
    await check(replay, "INV'7")
    assert replay.param(0, "$filter") == "VendorNum eq 1 and InvoiceNum eq 'INV''7'"


@pytest.mark.parametrize(("vendor", "number"), [("SUP00001", "INV-1"), ("1", "  ")])
async def test_bad_keys_are_refused_before_any_call(vendor: str, number: str) -> None:
    replay = Replay()
    with pytest.raises(ContractViolation):
        await find_duplicate_invoice(client_for(replay), "LB", vendor, number)
    assert replay.requests == []


async def test_two_matching_invoices_stop_instead_of_picking_one() -> None:
    header, _ = _real_invoice()
    replay = Replay({"value": [header, copy.deepcopy(header)]})
    with pytest.raises(ContractViolation):
        await check(replay)


@pytest.mark.parametrize("status", [401, 500])
async def test_a_failed_lookup_raises_and_never_says_not_found(status: int) -> None:
    replay = Replay((status, {"ErrorMessage": "nope"}))
    with pytest.raises(ErpError) as caught:
        await check(replay)
    assert not isinstance(caught.value, ErpAmbiguousError)  # a read is never ambiguous
