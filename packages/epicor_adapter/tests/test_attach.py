"""Attaching the invoice PDF (task #20), on the step 0 recording (docs/epicor/step0-attach.md).

Never calls Epicor. The recording attached a synthetic PDF to AGTEST-FN-PO-01 with document
type APINV (File System storage).
"""

from __future__ import annotations

import base64
import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from ap_core.errors import ContractViolation, ErpAmbiguousError, ErpRejectedError
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.writer.attach import attach_invoice_document, stored_file_name

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "epicor" / "attach"
PDF = b"%PDF-1.4\n% synthetic test file\n%%EOF\n"
STORED = r"C:\EpicorData\Attachments\LB\APInvHed\AGTEST-FN-PO-01-step0-test.pdf"


def recorded(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data


def answer(name: str) -> dict[str, Any]:
    return copy.deepcopy(recorded(name)["response"])


def happy_answers() -> list[Any]:
    """Epicor's answers in the order this writer calls: upload, GetByID, new row, Update."""
    return [
        answer("05_UploadFileToDocTypeStorage"),
        answer("04_GetByID"),
        answer("06_GetNewAPInvHedAttch"),
        answer("07_Update"),
    ]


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


async def attach(replay: Replay, **changes: Any) -> None:
    connection = ErpConnection(
        base_url="https://epicor.example/server",
        company="LB",
        plant="MfgSys",
        username="testuser",
        api_key=SecretStr("k"),
        password=SecretStr("p"),
    )
    client = EpicorClient(connection, EpicorSettings(), transport=httpx.MockTransport(replay))
    arguments: dict[str, Any] = {
        "company": "LB",
        "vendor_internal_id": "1",
        "invoice_number": "AGTEST-FN-PO-01",
        "doc_type_id": "APINV",
        "file_name": "INV-0884.pdf",
        "content": PDF,
    } | changes
    await attach_invoice_document(client, **arguments, correlation_id="t")


# --------------------------------------------------------------------------- the recording
def test_the_recording_attached_one_pdf_to_the_test_invoice() -> None:
    upload = recorded("05_UploadFileToDocTypeStorage")
    assert set(upload["request"]["body"]) == {
        "docTypeID",
        "parentTable",
        "fileName",
        "data",
        "metadata",
    }
    assert upload["request"]["body"]["parentTable"] == "APInvHed"
    assert base64.b64decode(upload["request"]["body"]["data"]).startswith(b"%PDF-")
    # Epicor files it under <base>\<company>\<table>\ and keeps the name it was given.
    assert upload["response"]["returnObj"] == STORED

    before = recorded("04_GetByID")["response"]["returnObj"].get("APInvHedAttch", [])
    [after] = recorded("08_GetByID_final")["response"]["returnObj"]["APInvHedAttch"]
    assert before == []
    assert (after["FileName"], after["DocTypeID"]) == (STORED, "APINV")
    assert (after["DrawingSeq"], after["XFileRefNum"]) == (1, 1)
    # Saving the attachment did not leave the group locked.
    assert recorded("09_APInvGrps_after")["response"]["value"][0]["ActiveUserID"] == ""


def test_the_new_attachment_row_carries_only_its_keys() -> None:
    [row] = answer("06_GetNewAPInvHedAttch")["parameters"]["ds"]["APInvHedAttch"]
    assert row["RowMod"] == "A"
    assert (row["VendorNum"], row["InvoiceNum"]) == (1, "AGTEST-FN-PO-01")
    assert not row.get("FileName")
    assert not row.get("DocTypeID")


# --------------------------------------------------------------------------- the happy path
async def test_the_pdf_is_uploaded_and_linked_like_step_0() -> None:
    replay = Replay(*happy_answers())
    await attach(replay)

    assert replay.methods == [
        "UploadFileToDocTypeStorage",
        "GetByID",
        "GetNewAPInvHedAttch",
        "Update",
    ]
    assert replay.requests[0].url.path.endswith("Ice.BO.AttachmentSvc/UploadFileToDocTypeStorage")
    upload = replay.body(0)
    assert upload == {
        "docTypeID": "APINV",
        "parentTable": "APInvHed",
        "fileName": "V1-AGTEST-FN-PO-01.pdf",
        "data": base64.b64encode(PDF).decode(),
        "metadata": {},
    }
    assert replay.body(1) == {"vendorNum": 1, "invoiceNum": "AGTEST-FN-PO-01"}
    assert {k: v for k, v in replay.body(2).items() if k != "ds"} == {
        "vendorNum": 1,
        "invoiceNum": "AGTEST-FN-PO-01",
    }
    [row] = [r for r in replay.body(3)["ds"]["APInvHedAttch"] if r["RowMod"] == "A"]
    assert row["FileName"] == STORED  # Epicor's reference, as the upload returned it
    assert row["DocTypeID"] == "APINV"
    assert row["DrawDesc"] == "Supplier invoice AGTEST-FN-PO-01 (INV-0884.pdf)"


@pytest.mark.parametrize(
    ("vendor", "number", "name"),
    [
        ("1", "AGTEST-FN-PO-01", "V1-AGTEST-FN-PO-01.pdf"),
        ("2", "AGTEST-FN-PO-01", "V2-AGTEST-FN-PO-01.pdf"),  # same number, other supplier
        ("1", "INV/2026 #12", "V1-INV-2026-12.pdf"),  # path characters never reach Epicor
        ("1", "..\\..\\x", "V1-x.pdf"),
        ("1", "///", "V1-invoice.pdf"),
    ],
)
def test_the_stored_name_is_unique_per_supplier_and_safe(
    vendor: str, number: str, name: str
) -> None:
    assert stored_file_name(vendor, number) == name


async def test_an_invoice_that_already_holds_the_file_is_not_attached_twice() -> None:
    already = answer("08_GetByID_final")  # holds the stored file
    replay = Replay(answer("05_UploadFileToDocTypeStorage"), already)
    await attach(replay)
    assert replay.methods == ["UploadFileToDocTypeStorage", "GetByID"]


# --------------------------------------------------------------------------- refused, no call
@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"content": b""}, "the file is empty"),
        ({"content": b"PK\x03\x04 a zip, not a pdf"}, "the file is not a PDF"),
        ({"doc_type_id": " "}, "no document type"),
        ({"invoice_number": ""}, "no invoice number"),
    ],
)
async def test_what_cannot_be_attached_is_refused_without_a_call(
    changes: dict[str, Any], reason: str
) -> None:
    replay = Replay()
    with pytest.raises(ErpRejectedError) as caught:
        await attach(replay, **changes)
    assert reason in caught.value.user_message
    assert replay.requests == []


async def test_a_supplier_id_that_is_not_a_number_is_refused() -> None:
    replay = Replay()
    with pytest.raises(ContractViolation):
        await attach(replay, vendor_internal_id="SUP00001")
    assert replay.requests == []


# --------------------------------------------------------------------------- the upload
async def test_a_refused_upload_stops_and_links_nothing() -> None:
    refusal = (400, {"ErrorMessage": "Invalid Document Type.", "HttpStatus": 400})
    replay = Replay(refusal)
    with pytest.raises(ErpRejectedError):
        await attach(replay)
    assert replay.methods == ["UploadFileToDocTypeStorage"]


@pytest.mark.parametrize(
    "reply", [httpx.ReadTimeout("no answer"), {"returnObj": ""}, {"returnObj": None}]
)
async def test_an_upload_without_a_clear_answer_is_ambiguous(reply: Any) -> None:
    replay = Replay(reply)
    with pytest.raises(ErpAmbiguousError):
        await attach(replay)
    assert replay.methods == ["UploadFileToDocTypeStorage"]


# --------------------------------------------------------------------------- linking it
def refused(text: str) -> tuple[int, dict[str, Any]]:
    return (400, {"ErrorMessage": text, "HttpStatus": 400})


@pytest.mark.parametrize(
    "answers",
    [
        # GetByID refused
        [answer("05_UploadFileToDocTypeStorage"), refused("Record not found.")],
        # GetNewAPInvHedAttch refused
        [
            answer("05_UploadFileToDocTypeStorage"),
            answer("04_GetByID"),
            refused("Not allowed."),
        ],
        # Update refused
        [*happy_answers()[:3], refused("Invalid Document Type.")],
    ],
)
async def test_a_file_stored_but_not_linked_says_where_it_is(answers: list[Any]) -> None:
    with pytest.raises(ErpRejectedError) as caught:
        await attach(Replay(*answers))
    message = caught.value.user_message
    assert message.startswith("The PDF was stored in Epicor")
    assert STORED in message
    assert "Attach it in AP Invoice Entry" in message


def new_rows_answer(count: int) -> dict[str, Any]:
    """GetNewAPInvHedAttch's answer with ``count`` new rows instead of one."""
    reply = answer("06_GetNewAPInvHedAttch")
    table = reply["parameters"]["ds"]["APInvHedAttch"]
    reply["parameters"]["ds"]["APInvHedAttch"] = [copy.deepcopy(table[0]) for _ in range(count)]
    return reply


@pytest.mark.parametrize("count", [0, 2])
async def test_not_exactly_one_new_row_is_refused_before_saving(count: int) -> None:
    replay = Replay(
        answer("05_UploadFileToDocTypeStorage"), answer("04_GetByID"), new_rows_answer(count)
    )
    with pytest.raises(ErpRejectedError, match=f"gave {count} new attachment rows"):
        await attach(replay)
    assert "Update" not in replay.methods


async def test_a_timeout_while_saving_the_link_stays_ambiguous() -> None:
    replay = Replay(*happy_answers()[:3], httpx.ReadTimeout("no answer"))
    with pytest.raises(ErpAmbiguousError):
        await attach(replay)


async def test_a_save_that_lost_the_row_is_refused() -> None:
    lost = answer("07_Update")
    lost["parameters"]["ds"]["APInvHedAttch"] = []
    with pytest.raises(ErpRejectedError, match="did not save the attachment row"):
        await attach(Replay(*happy_answers()[:3], lost))
