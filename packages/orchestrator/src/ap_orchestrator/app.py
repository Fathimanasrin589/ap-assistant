"""The backend API, with Swagger at http://127.0.0.1:8000/docs (task #21).

Owner: Person A. Task #21 (feat/21-dev-api). Run it with ``uv run python tools/run_local.py``.

Routes (no business logic here: each calls a use case or one adapter method):

- ``GET /health``
- ``GET`` / ``PUT /erp/connection``: set up and test the Epicor connection. The API key and
  password go to Windows Credential Manager and are never returned.
- ``GET /erp/lookups/...``: companies, suppliers, open groups, open POs, uninvoiced receipts,
  expense GL accounts, GL segment values, tax codes, currencies and document types, read live.
  ``company`` defaults to the stored connection's company.
- ``POST /dev/import``, ``GET /dev/jobs``, ``GET /dev/jobs/{job_id}``: only with
  ``AP_DEV_ENDPOINTS=true`` (``use_cases/dev_import.py``).

Errors answer ``{"error": <code>, "message": <safe text>}``: 404 not found, 409 conflict or
import in flight, 422 a contract, policy or setup problem, 502 Epicor failed.

There is **no sign-in yet**: the caller is named by the optional ``X-User-Id`` header. The app
listens on 127.0.0.1 only, and ``AP_DEV_ENDPOINTS`` is refused when ``AP_ENV=prod``.
"""

# No `from __future__ import annotations`: FastAPI reads the route annotations at runtime.
import logging
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, File, Header, Query, Request, UploadFile
from fastapi.responses import JSONResponse

from ap_core.audit import Actor
from ap_core.enums import JobState, TargetErp
from ap_core.erp import (
    ErpBatch,
    ErpCompany,
    ErpCurrency,
    ErpDimensionValue,
    ErpDocType,
    ErpGlAccount,
    ErpPurchaseOrder,
    ErpReceiptLine,
    ErpTaxCode,
    ErpVendor,
)
from ap_core.errors import (
    ApError,
    ConcurrencyConflict,
    ContractViolation,
    ErpConfigurationError,
    ErpError,
    IllegalTransition,
    ImportInFlight,
    NotFoundError,
    PolicyViolation,
)
from ap_core.jobs import Job
from ap_core.ports import AuditLog, Clock, ErpAdapter, JobStore
from ap_epicor.connection import ConnectionStore
from ap_orchestrator import __version__
from ap_orchestrator.adapters import ErpAdapterRegistry
from ap_orchestrator.api import (
    DevImportResult,
    DevJobView,
    ErpConnectionRequest,
    ErpConnectionStatus,
    ErrorResponse,
)
from ap_orchestrator.settings import AppSettings
from ap_orchestrator.use_cases.connection import configure_connection, connection_status
from ap_orchestrator.use_cases.dev_import import dev_import, parse_invoice
from ap_orchestrator.use_cases.importing import InvoiceDocument

log = logging.getLogger("ap_orchestrator")

#: Checked in order: a subclass comes before its base class.
_STATUS_BY_ERROR: tuple[tuple[type[ApError], int], ...] = (
    (NotFoundError, 404),
    (ConcurrencyConflict, 409),
    (IllegalTransition, 409),
    (ImportInFlight, 409),
    (ContractViolation, 422),
    (PolicyViolation, 422),
    (ErpConfigurationError, 422),  # a setup problem the user can fix
    (ErpError, 502),
)

_ERRORS = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    502: {"model": ErrorResponse},
}


def create_app(
    settings: AppSettings,
    *,
    registry: ErpAdapterRegistry,
    connections: ConnectionStore,
    jobs: JobStore,
    audit: AuditLog,
    clock: Clock,
) -> FastAPI:
    """Build the API from its parts. ``wiring.build_app`` passes the real ones, tests fakes."""
    if settings.dev_endpoints and settings.env.lower() in {"prod", "production"}:
        raise RuntimeError("AP_DEV_ENDPOINTS must not be true when AP_ENV is prod")

    app = FastAPI(
        title="AP Assistant",
        version=__version__,
        description="Supplier invoices into Epicor Kinetic as unposted AP invoices.",
        responses=_ERRORS,  # type: ignore[arg-type]
    )

    async def caller(x_user_id: Annotated[str | None, Header()] = None) -> Actor:
        return Actor(kind="USER", id=(x_user_id or "").strip() or "local-dev-user")

    def epicor() -> ErpAdapter:
        return registry.get(TargetErp.EPICOR)

    def company_or_stored(company: str | None) -> str:
        if company and company.strip():
            return company.strip()
        stored = connections.load()
        if stored is None:
            raise ErpConfigurationError(
                "no company given and no connection stored",
                user_message="Set up the Epicor connection first (PUT /erp/connection).",
            )
        return stored.connection.company

    Caller = Annotated[Actor, Depends(caller)]  # noqa: N806 - a type alias, used below
    Erp = Annotated[ErpAdapter, Depends(epicor)]  # noqa: N806
    Company = Annotated[  # noqa: N806
        str | None, Query(description="Epicor company; default: the stored connection's")
    ]

    @app.exception_handler(ApError)
    async def _ap_error(_: Request, exc: ApError) -> JSONResponse:
        status = next((s for kind, s in _STATUS_BY_ERROR if isinstance(exc, kind)), 500)
        if status >= 500:
            log.warning("request failed: %s: %s", exc.code, exc)
        body = ErrorResponse(error=exc.code, message=exc.user_message)
        return JSONResponse(status_code=status, content=body.model_dump())

    # ------------------------------------------------------------------ health
    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "ap-orchestrator", "version": __version__}

    # ------------------------------------------------------------------ connection
    @app.get("/erp/connection", tags=["connection"])
    async def get_connection(actor: Caller) -> ErpConnectionStatus:
        """Is Epicor set up, and when did it last answer? Never returns a secret."""
        return connection_status(connections)

    @app.put("/erp/connection", tags=["connection"])
    async def put_connection(body: ErpConnectionRequest, actor: Caller) -> ErpConnectionStatus:
        """Test the connection and keep it only when Epicor answers with the company.

        A failed test puts the previous connection back.
        """
        log.info("connection set up by %s for company %s", actor.id, body.company)
        return await configure_connection(
            body, connections=connections, registry=registry, clock=clock
        )

    # ------------------------------------------------------------------ lookups (read only)
    @app.get("/erp/lookups/companies", tags=["lookups"])
    async def companies(erp: Erp) -> list[ErpCompany]:
        return list(await erp.list_companies())

    @app.get("/erp/lookups/vendors", tags=["lookups"])
    async def vendors(
        erp: Erp,
        company: Company = None,
        q: Annotated[str | None, Query(description="Part of the supplier name")] = None,
        tax_id: Annotated[str | None, Query(description="TRN as printed")] = None,
        code: Annotated[str | None, Query(description="Supplier ID, e.g. SUP00001")] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> list[ErpVendor]:
        """Active suppliers matching any key; suppliers on hold are included and marked."""
        return list(
            await erp.search_vendors(
                company_or_stored(company), tax_id=tax_id, name_query=q, code=code, limit=limit
            )
        )

    @app.get("/erp/lookups/batches", tags=["lookups"])
    async def batches(
        erp: Erp, company: Company = None, limit: Annotated[int, Query(ge=1, le=100)] = 20
    ) -> list[ErpBatch]:
        """Unposted AP groups nobody has locked. Reading never locks a group."""
        return list(await erp.list_open_batches(company_or_stored(company), limit=limit))

    @app.get("/erp/lookups/pos", tags=["lookups"])
    async def purchase_orders(
        erp: Erp, vendor_id: Annotated[str, Query(description="VendorNum")], company: Company = None
    ) -> list[ErpPurchaseOrder]:
        return list(await erp.list_open_pos(company_or_stored(company), vendor_id))

    @app.get("/erp/lookups/receipts", tags=["lookups"])
    async def receipts(
        erp: Erp,
        vendor_id: Annotated[str, Query(description="VendorNum")],
        company: Company = None,
        po: Annotated[str | None, Query(description="PO number")] = None,
    ) -> list[ErpReceiptLine]:
        """Receipt lines Epicor can bill now: received and not yet invoiced."""
        return list(await erp.list_uninvoiced_receipts(company_or_stored(company), vendor_id, po))

    @app.get("/erp/lookups/gl-accounts", tags=["lookups"])
    async def gl_accounts(erp: Erp, company: Company = None) -> list[ErpGlAccount]:
        """Active expense GL accounts (revenue accounts left out)."""
        return list(await erp.list_expense_gl_accounts(company_or_stored(company)))

    @app.get("/erp/lookups/gl-segments", tags=["lookups"])
    async def gl_segments(
        erp: Erp,
        index: Annotated[int, Query(ge=1, le=20, description="2 = department, 3 = product")],
        company: Company = None,
    ) -> list[ErpDimensionValue]:
        return list(await erp.list_dimension_values(company_or_stored(company), index))

    @app.get("/erp/lookups/tax-codes", tags=["lookups"])
    async def tax_codes(erp: Erp, company: Company = None) -> list[ErpTaxCode]:
        return list(await erp.list_tax_codes(company_or_stored(company)))

    @app.get("/erp/lookups/currencies", tags=["lookups"])
    async def currencies(erp: Erp, company: Company = None) -> list[ErpCurrency]:
        """ISO codes with Epicor's own currency code (e.g. USD = "0")."""
        return list(await erp.get_currencies(company_or_stored(company)))

    @app.get("/erp/lookups/doc-types", tags=["lookups"])
    async def doc_types(erp: Erp, company: Company = None) -> list[ErpDocType]:
        """Attachment document types, e.g. APINV."""
        return list(await erp.list_doc_types(company_or_stored(company)))

    # ------------------------------------------------------------------ dev only
    if settings.dev_endpoints:
        log.warning("AP_DEV_ENDPOINTS is on: /dev/* imports invoices without review")

        @app.post("/dev/import", tags=["dev"])
        async def import_invoice(
            actor: Caller,
            invoice: Annotated[
                UploadFile, File(description="A finished invoice JSON, e.g. samples/invoices/")
            ],
            pdf: Annotated[UploadFile | None, File(description="Optional PDF to attach")] = None,
        ) -> DevImportResult:
            """Import a finished invoice JSON (``erp_resolution`` filled in) into Epicor.

            Skips extraction, validation and review; runs the real safe import. Sending the
            same invoice again stops at the duplicate check: change ``invoice_number`` first.
            """
            limit = settings.max_upload_bytes
            parsed = parse_invoice(await _read(invoice, limit, "invoice JSON"))
            document = None
            if pdf is not None and pdf.filename:
                content = await _read(pdf, limit, "PDF")
                document = InvoiceDocument(file_name=pdf.filename, content=content)
            return await dev_import(
                parsed,
                document=document,
                registry=registry,
                jobs=jobs,
                audit=audit,
                clock=clock,
                actor=actor,
            )

        @app.get("/dev/jobs", tags=["dev"])
        async def list_jobs() -> list[Job]:
            """Every job since the app started (kept in memory only)."""
            return list(await jobs.list_in_states(list(JobState)))

        @app.get("/dev/jobs/{job_id}", tags=["dev"])
        async def get_job(job_id: UUID) -> DevJobView:
            """A job with its full audit trail."""
            job = await jobs.get(job_id)
            return DevJobView(job=job, audit=list(await audit.list_for_job(job_id)))

    return app


async def _read(upload: UploadFile, limit: int, what: str) -> bytes:
    """The uploaded file, refused when it is larger than ``limit``."""
    content = await upload.read(limit + 1)
    if len(content) > limit:
        raise ContractViolation(
            f"{what} larger than {limit} bytes",
            user_message=f"The {what} is larger than {limit // (1024 * 1024)} MB.",
        )
    return content


__all__ = ["create_app"]
