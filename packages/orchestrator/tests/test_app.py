"""The backend API (task #21) with FastAPI's TestClient and the fake ERP. Never calls Epicor."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ap_core.enums import JobState
from ap_epicor.connection import ErpConnection, MemoryConnectionStore, StoredConnection
from ap_orchestrator.adapters import ErpAdapterRegistry
from ap_orchestrator.app import create_app
from ap_orchestrator.settings import AppSettings
from ap_orchestrator.wiring import build_app

from .fakes import FIXED_NOW, FakeAuditLog, FakeClock, FakeErpAdapter, FakeJobStore, ImportOutcome

SAMPLES = Path(__file__).resolve().parents[3] / "samples" / "invoices"
KEY, PASSWORD = "fake-api-key-123", "fake-password-456"
PDF = b"%PDF-1.4\n% synthetic test file\n%%EOF\n"

CONNECTION = {
    "base_url": "https://epicor.example/server/",
    "company": "LB",
    "plant": "MfgSys",
    "username": "testuser",
    "password": PASSWORD,
    "api_key": KEY,
}


def stored(company: str = "LB", *, tested: bool = True) -> StoredConnection:
    return StoredConnection(
        connection=ErpConnection(
            base_url="https://old.example/server",
            company=company,
            plant="MfgSys",
            username="olduser",
            api_key=SecretStr("fake-old-key"),
            password=SecretStr("fake-old-password"),
        ),
        last_tested_at=FIXED_NOW if tested else None,
    )


@dataclass
class Api:
    client: TestClient
    erp: FakeErpAdapter
    connections: MemoryConnectionStore
    jobs: FakeJobStore
    audit: FakeAuditLog


def make_api(
    *,
    dev: bool = True,
    adapter: bool = True,
    connection: StoredConnection | None = None,
    erp: FakeErpAdapter | None = None,
    **settings: Any,
) -> Api:
    fake = erp or FakeErpAdapter()
    registry = ErpAdapterRegistry()
    if adapter:
        registry.register(fake)
    connections = MemoryConnectionStore(connection)
    clock = FakeClock()
    audit = FakeAuditLog(clock)
    jobs = FakeJobStore(audit)
    app = create_app(
        AppSettings(dev_endpoints=dev, **settings),
        registry=registry,
        connections=connections,
        jobs=jobs,
        audit=audit,
        clock=clock,
    )
    return Api(TestClient(app), fake, connections, jobs, audit)


@pytest.fixture
def api() -> Api:
    return make_api(connection=stored())


def send(api: Api, name: str = "non_po", *, pdf: bytes | None = None, **headers: str) -> Any:
    files: dict[str, Any] = {
        "invoice": (f"{name}.json", (SAMPLES / f"{name}.json").read_bytes(), "application/json")
    }
    if pdf is not None:
        files["pdf"] = ("INV-0884.pdf", pdf, "application/pdf")
    return api.client.post("/dev/import", files=files, headers=headers)


# --------------------------------------------------------------------------- health
def test_health(api: Api) -> None:
    response = api.client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_swagger_lists_the_routes(api: Api) -> None:
    paths = api.client.get("/openapi.json").json()["paths"]
    assert {"/erp/connection", "/erp/lookups/vendors", "/dev/import"} <= set(paths)


# --------------------------------------------------------------------------- connection
def test_no_connection_yet() -> None:
    api = make_api()
    assert api.client.get("/erp/connection").json()["configured"] is False


def test_a_working_connection_is_kept_and_tested() -> None:
    api = make_api()
    response = api.client.put("/erp/connection", json=CONNECTION)
    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is True
    assert body["base_url"] == "https://epicor.example/server"  # trailing / removed
    assert body["companies"] == ["LB"]
    assert body["last_tested_at"] is not None
    assert api.connections.stored is not None
    assert api.connections.stored.connection.api_key.get_secret_value() == KEY
    assert api.connections.stored.last_tested_at == FIXED_NOW
    assert ("list_companies",) in api.erp.calls


def test_no_secret_ever_comes_back() -> None:
    api = make_api()
    answers = [
        api.client.put("/erp/connection", json=CONNECTION).text,
        api.client.get("/erp/connection").text,
        api.client.get("/openapi.json").text,
    ]
    for text in answers:
        assert KEY not in text
        assert PASSWORD not in text


def test_a_company_the_login_cannot_see_puts_the_previous_connection_back() -> None:
    previous = stored()
    api = make_api(connection=previous)
    response = api.client.put("/erp/connection", json=CONNECTION | {"company": "XX"})
    assert response.status_code == 422
    assert response.json()["error"] == "ERP_CONFIGURATION"
    assert "company XX" in response.json()["message"]
    assert api.connections.stored == previous


def test_epicor_not_answering_puts_the_previous_connection_back() -> None:
    previous = stored()
    api = make_api(connection=previous, erp=FakeErpAdapter(lookup_fails=True))
    response = api.client.put("/erp/connection", json=CONNECTION)
    assert response.status_code == 502
    assert response.json()["error"] == "ERP_OUTCOME_UNKNOWN"
    assert api.connections.stored == previous


def test_a_first_connection_that_fails_stays_saved_untested() -> None:
    api = make_api(erp=FakeErpAdapter(lookup_fails=True))
    assert api.client.put("/erp/connection", json=CONNECTION).status_code == 502
    status = api.client.get("/erp/connection").json()
    assert status["configured"] is True
    assert status["last_tested_at"] is None


def test_without_an_adapter_nothing_is_saved() -> None:
    api = make_api(adapter=False)
    response = api.client.put("/erp/connection", json=CONNECTION)
    assert response.status_code == 422
    assert "No EPICOR adapter" in response.json()["message"]
    assert api.connections.stored is None


@pytest.mark.parametrize("missing", ["base_url", "api_key", "password", "company"])
def test_an_incomplete_connection_is_refused(missing: str) -> None:
    api = make_api()
    body = {k: v for k, v in CONNECTION.items() if k != missing}
    assert api.client.put("/erp/connection", json=body).status_code == 422
    assert api.connections.stored is None


# --------------------------------------------------------------------------- lookups
@pytest.mark.parametrize(
    ("path", "call"),
    [
        ("/erp/lookups/companies", "list_companies"),
        ("/erp/lookups/vendors?q=synthetic", "search_vendors"),
        ("/erp/lookups/batches", "list_open_batches"),
        ("/erp/lookups/pos?vendor_id=1", "list_open_pos"),
        ("/erp/lookups/receipts?vendor_id=1&po=10", "list_uninvoiced_receipts"),
        ("/erp/lookups/gl-accounts", "list_expense_gl_accounts"),
        ("/erp/lookups/gl-segments?index=2", "list_dimension_values"),
        ("/erp/lookups/tax-codes", "list_tax_codes"),
        ("/erp/lookups/currencies", "get_currencies"),
        ("/erp/lookups/doc-types", "list_doc_types"),
    ],
)
def test_every_lookup_reads_the_erp(api: Api, path: str, call: str) -> None:
    response = api.client.get(path)
    assert response.status_code == 200, response.text
    assert isinstance(response.json(), list)
    assert response.json(), "the fake has data for every lookup"
    assert api.erp.call_names() == [call]


def test_a_lookup_uses_the_stored_company_by_default(api: Api) -> None:
    api.client.get("/erp/lookups/tax-codes")
    api.client.get("/erp/lookups/tax-codes?company=EPIC06")
    assert api.erp.calls == [("list_tax_codes", "LB"), ("list_tax_codes", "EPIC06")]


def test_a_lookup_without_company_or_connection_is_refused() -> None:
    api = make_api()
    response = api.client.get("/erp/lookups/batches")
    assert response.status_code == 422
    assert "PUT /erp/connection" in response.json()["message"]
    assert api.erp.calls == []


def test_vendor_search_passes_every_key(api: Api) -> None:
    response = api.client.get("/erp/lookups/vendors?code=SUP00002")
    [vendor] = response.json()
    assert vendor["vendor_code"] == "SUP00002"
    assert vendor["on_hold"] is True  # included and marked


def test_receipts_are_filtered_by_po(api: Api) -> None:
    assert api.client.get("/erp/lookups/receipts?vendor_id=1&po=999").json() == []


def test_an_erp_failure_is_a_502_with_a_safe_message() -> None:
    api = make_api(connection=stored(), erp=FakeErpAdapter(lookup_fails=True))
    response = api.client.get("/erp/lookups/vendors")
    assert response.status_code == 502
    assert response.json() == {"error": "ERP_OUTCOME_UNKNOWN", "message": "Epicor did not answer."}


# --------------------------------------------------------------------------- dev import
def test_the_dev_routes_are_off_by_default() -> None:
    api = make_api(dev=False)
    assert send(api).status_code == 404
    assert api.client.get("/dev/jobs").status_code == 404
    assert "/dev/import" not in api.client.get("/openapi.json").json()["paths"]


def test_dev_routes_are_never_allowed_in_production() -> None:
    with pytest.raises(RuntimeError, match="AP_DEV_ENDPOINTS"):
        make_api(env="prod")


@pytest.mark.parametrize(
    ("name", "kind"),
    [("non_po", "NON_PO"), ("non_po_tax", "NON_PO_TAX"), ("po", "PO"), ("po_tax", "PO")],
)
def test_every_sample_is_imported(api: Api, name: str, kind: str) -> None:
    response = send(api, name)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["state"] == "IMPORTED"
    assert result["invoice_type"] == kind
    assert result["batch_id"] == "AGTEST07"
    assert result["erp_invoice_ref"]
    assert result["message"] is None
    assert result["audit"][:3] == ["JOB_CREATED", "INVOICE_APPROVED", "IMPORT_SUBMITTED"]
    assert result["audit"][-1] == "IMPORT_CONFIRMED"
    assert api.erp.call_names() == [
        "find_duplicate_invoice",
        "create_or_open_batch",
        "import_ap_invoice",
        "release_batch",
    ]


def test_the_job_starts_approved_and_the_audit_says_validation_was_skipped(api: Api) -> None:
    result = send(api, **{"X-User-Id": "fathima"}).json()
    [created, approved, *_] = api.audit.events
    assert created.to_state is JobState.APPROVED
    assert created.payload["source"] == "dev_import"
    assert created.payload["validation"] == "skipped"
    assert approved.actor.id == "fathima"
    job = api.jobs.jobs[next(iter(api.jobs.jobs))]
    assert str(job.job_id) == result["job_id"]
    assert job.invoice is not None
    assert job.invoice.job_context.job_id == job.job_id  # not the sample's placeholder
    assert job.invoice.approval_and_import.approved_by == "fathima"
    assert job.created_by == "fathima"


def test_sending_the_same_invoice_again_stops_at_the_duplicate_check(api: Api) -> None:
    first, second = send(api).json(), send(api).json()
    assert first["state"] == "IMPORTED"
    assert second["state"] == "IMPORT_FAILED"
    assert first["job_id"] != second["job_id"]
    assert "already exists in Epicor" in second["message"]
    assert api.erp.call_names().count("import_ap_invoice") == 1


def test_a_pdf_is_attached(api: Api) -> None:
    result = send(api, pdf=PDF).json()
    assert result["attachment_uploaded"] is True
    assert api.erp.attachments == [("LB", "1", "AGTEST-DEV-NP-001", "INV-0884.pdf")]
    assert "ATTACHMENT_ADDED" in result["audit"]


def test_without_a_pdf_nothing_is_attached(api: Api) -> None:
    result = send(api).json()
    assert result["attachment_uploaded"] is None
    assert "attach_invoice_document" not in api.erp.call_names()


def test_a_refusal_is_a_result_not_an_error() -> None:
    api = make_api(connection=stored(), erp=FakeErpAdapter(ImportOutcome.REJECT))
    response = send(api)
    assert response.status_code == 200
    assert response.json()["state"] == "IMPORT_FAILED"
    assert response.json()["message"] == "Epicor rejected the invoice."
    assert "release_batch" in api.erp.call_names()  # the group is still unlocked


def test_an_unknown_outcome_is_looked_up_before_the_retry() -> None:
    api = make_api(connection=stored(), erp=FakeErpAdapter(ImportOutcome.TIMEOUT_BUT_IMPORTED))
    result = send(api).json()
    assert result["state"] == "IMPORTED"
    assert api.erp.call_names().count("import_ap_invoice") == 1  # found: not sent again


@pytest.mark.parametrize(
    ("content", "where"),
    [
        (b"not json", "invoice"),
        (b'{"schema_version": "1.0"}', "job_context"),
        (
            (SAMPLES / "non_po.json").read_bytes().replace(b"{", b'{"surprise": 1,', 1),
            "surprise",  # an unknown field is refused, never ignored
        ),
        (
            (SAMPLES / "non_po.json").read_bytes().replace(b'"100.00"', b'"abc"', 1),
            "decimal",
        ),
    ],
)
def test_an_invoice_that_breaks_the_contract_makes_no_job(
    api: Api, content: bytes, where: str
) -> None:
    files = {"invoice": ("bad.json", content, "application/json")}
    response = api.client.post("/dev/import", files=files)
    assert response.status_code == 422
    assert response.json()["error"] == "CONTRACT_VIOLATION"
    assert where in response.json()["message"]
    assert api.jobs.jobs == {}
    assert api.erp.calls == []


def test_a_file_too_large_is_refused() -> None:
    api = make_api(connection=stored(), max_upload_bytes=100)
    response = send(api)
    assert response.status_code == 422
    assert "larger than" in response.json()["message"]
    assert api.jobs.jobs == {}


def test_without_an_adapter_no_job_is_made() -> None:
    api = make_api(adapter=False)
    assert send(api).status_code == 422
    assert api.jobs.jobs == {}


def test_an_unsupported_invoice_is_refused_without_writing(api: Api) -> None:
    data = json.loads((SAMPLES / "non_po.json").read_text(encoding="utf-8"))
    data["invoice_header"]["document_kind"] = "CREDIT_NOTE"
    files = {"invoice": ("credit.json", json.dumps(data).encode(), "application/json")}
    result = api.client.post("/dev/import", files=files).json()
    assert result["state"] == "IMPORT_FAILED"
    assert result["invoice_type"] is None
    assert "manually" in result["message"]
    assert api.erp.calls == []


def test_a_job_and_its_audit_trail_can_be_read(api: Api) -> None:
    job_id = send(api).json()["job_id"]
    view = api.client.get(f"/dev/jobs/{job_id}").json()
    assert view["job"]["state"] == "IMPORTED"
    assert [e["sequence"] for e in view["audit"]] == list(range(1, len(view["audit"]) + 1))
    assert [j["job_id"] for j in api.client.get("/dev/jobs").json()] == [job_id]


def test_an_unknown_job_is_404(api: Api) -> None:
    response = api.client.get("/dev/jobs/00000000-0000-0000-0000-000000000001")
    assert response.status_code == 404
    assert response.json()["error"] == "NOT_FOUND"


@pytest.mark.anyio
async def test_the_audit_chain_holds_after_an_import(api: Api) -> None:
    send(api, pdf=PDF)
    assert await api.audit.verify_chain()


# --------------------------------------------------------------------------- wiring
def test_the_real_app_starts_without_an_adapter_until_task_22(tmp_path: Path) -> None:
    client = TestClient(build_app(AppSettings(config_dir=tmp_path, dev_endpoints=True)))
    assert client.get("/health").status_code == 200
    assert client.get("/erp/connection").json() == {
        "configured": False,
        "base_url": None,
        "company": None,
        "plant": None,
        "username": None,
        "verify_tls": None,
        "last_tested_at": None,
        "companies": [],
    }
    response = client.get("/erp/lookups/companies")
    assert response.status_code == 422
    assert "No EPICOR adapter" in response.json()["message"]
