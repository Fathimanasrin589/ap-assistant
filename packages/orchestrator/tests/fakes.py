"""In-memory test doubles for the ap_core ports. TESTS ONLY: the application always talks to
the real ERP, job store and audit log.

Owner: Person A. Task #7 (test/7-fakes).

- ``FakeErpAdapter`` plays Epicor. ``ImportOutcome`` switches how ``import_ap_invoice``
  answers, so the safe import (#15) can rehearse every path in the design doc's adapter
  workflow: confirmed, rejected, half written, unknown outcome, retry.
- ``FakeJobStore`` keeps jobs with optimistic locking and the in-flight lock, and appends
  audit events in the same "transaction" as the job write.
- ``FakeAuditLog`` is append-only and hash-chained, like the real one.
- ``FakeClock`` returns a fixed UTC time that tests can move forward.

All data is synthetic. Every call is recorded in ``FakeErpAdapter.calls`` so tests can check
the order (audit before the first call, unlock after an error, no second write).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from ap_core.audit import AuditEvent, NewAuditEvent
from ap_core.enums import (
    BatchAction,
    BillingMode,
    ExtractorUsed,
    JobState,
    TargetErp,
    TaxTreatment,
)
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
    ImportedInvoiceRef,
    SubmittedInvoiceImport,
)
from ap_core.errors import (
    ConcurrencyConflict,
    ErpAmbiguousError,
    ErpConfigurationError,
    ErpPartialWriteError,
    ErpRejectedError,
    ImportInFlight,
    NotFoundError,
)
from ap_core.jobs import Job
from ap_core.model import (
    CanonicalAPInvoice,
    ErpResolution,
    GlAllocation,
    InvoiceHeader,
    InvoiceLine,
    JobContext,
    LineResolution,
    ReceiptMatch,
    ResolvedVendor,
    TaxMapping,
    invoice_type,
)

#: The user the fake ERP opens groups as (the real one: the integration user).
API_USER = "ap-assist"
#: Someone else who may hold a group lock.
OTHER_USER = "jane.clerk"

FIXED_NOW = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)


class ImportOutcome(StrEnum):
    """How ``FakeErpAdapter.import_ap_invoice`` answers (attempts are counted per invoice)."""

    OK = "OK"
    #: A definite refusal before anything is saved (e.g. a business rule). Never retried.
    REJECT = "REJECT"
    #: 401/403: login, access scope or URL.
    CONFIG_REJECT = "CONFIG_REJECT"
    #: The header is saved, then a later step fails: the invoice stays unbalanced.
    PARTIAL = "PARTIAL"
    #: Unknown outcome; nothing was saved. The next attempt succeeds.
    TIMEOUT_THEN_OK = "TIMEOUT_THEN_OK"
    #: Unknown outcome, but the invoice WAS saved balanced (recovery must find it).
    TIMEOUT_BUT_IMPORTED = "TIMEOUT_BUT_IMPORTED"
    #: Unknown outcome; the invoice was saved but is not balanced (recovery: INCOMPLETE).
    TIMEOUT_PARTIAL = "TIMEOUT_PARTIAL"
    #: Unknown outcome on every attempt; nothing is ever saved.
    ALWAYS_TIMEOUT = "ALWAYS_TIMEOUT"
    #: Something unexpected breaks after the request was sent (treated as unknown).
    CRASH_AFTER_SEND = "CRASH_AFTER_SEND"


InvoiceKey = tuple[str, str, str]  # (company, vendor_internal_id, invoice_number)


def _vendors() -> list[ErpVendor]:
    return [
        ErpVendor(
            vendor_internal_id="1",
            vendor_code="SUP00001",
            name="Synthetic Supplier LLC",
            tax_id="100000000000003",
            terms_code="30D",
            currency_erp_code="AED",
            tax_region_code="AP",
        ),
        ErpVendor(
            vendor_internal_id="2",
            vendor_code="SUP00002",
            name="Held Supplier LLC",
            tax_id="100000000000011",
            on_hold=True,
        ),
    ]


class FakeErpAdapter:
    """Implements the ``ErpAdapter`` port in memory."""

    target_erp = TargetErp.EPICOR

    def __init__(
        self,
        outcome: ImportOutcome = ImportOutcome.OK,
        *,
        attach_fails: bool = False,
        unlock_fails: bool = False,
        lookup_fails: bool = False,
    ) -> None:
        self.outcome = outcome
        self.attach_fails = attach_fails
        self.unlock_fails = unlock_fails
        self.lookup_fails = lookup_fails

        #: Every call in order: ("method", *key arguments).
        self.calls: list[tuple[str, ...]] = []
        #: Invoices "in Epicor", by (company, vendor, number).
        self.invoices: dict[InvoiceKey, ImportedInvoiceRef] = {}
        #: Groups and who holds each lock (None = nobody).
        self.batches: dict[str, ErpBatch] = {
            "AP20261215": ErpBatch(batch_id="AP20261215", apply_date=date(2026, 12, 15)),
        }
        self.attachments: list[tuple[str, str, str, str]] = []
        self.import_attempts: dict[InvoiceKey, int] = {}

        self.vendors = _vendors()
        self.receipts = [
            ErpReceiptLine(
                po_number="10",
                po_line=1,
                pack_slip="10-2",
                pack_line=1,
                part_number="PART-1",
                description="Synthetic part",
                quantity=Decimal("4"),
                unit_cost=Decimal("250.00"),
                currency_erp_code="AED",
            )
        ]

    # ------------------------------------------------------------------ test helpers
    def lock_batch(self, batch_id: str, user: str = OTHER_USER) -> None:
        """Make a group look open in someone's session."""
        batch = self.batches.get(batch_id) or ErpBatch(batch_id=batch_id)
        self.batches[batch_id] = batch.model_copy(update={"locked_by": user})

    def add_invoice(
        self,
        company: str,
        vendor_internal_id: str,
        invoice_number: str,
        *,
        balanced: bool = True,
        posted: bool = False,
        batch_id: str | None = "AP20261215",
    ) -> None:
        """Put an invoice "in Epicor" (e.g. one entered by hand earlier)."""
        key = (company, vendor_internal_id, invoice_number)
        self.invoices[key] = ImportedInvoiceRef(
            batch_id=batch_id,
            vendor_internal_id=vendor_internal_id,
            invoice_number=invoice_number,
            posted=posted,
            balanced=balanced,
            erp_invoice_ref=f"FAKE-{len(self.invoices) + 1:06d}",
        )

    def locked_by(self, batch_id: str) -> str | None:
        batch = self.batches.get(batch_id)
        return batch.locked_by if batch else None

    def call_names(self) -> list[str]:
        return [call[0] for call in self.calls]

    # ------------------------------------------------------------------ lookups
    def _lookup(self, name: str, *args: str) -> None:
        self.calls.append((name, *args))
        if self.lookup_fails:
            raise ErpAmbiguousError(f"{name}: timeout", user_message="Epicor did not answer.")

    async def list_companies(self) -> Sequence[ErpCompany]:
        self._lookup("list_companies")
        return [ErpCompany(target_erp=self.target_erp, company="LB", name="Training company")]

    async def get_currencies(self, company: str) -> Sequence[ErpCurrency]:
        self._lookup("get_currencies", company)
        return [
            ErpCurrency(iso_code="AED", erp_code="AED", description="UAE Dirham", is_base=True),
            ErpCurrency(iso_code="USD", erp_code="0", description="US Dollar"),
        ]

    async def search_vendors(
        self,
        company: str,
        *,
        tax_id: str | None = None,
        name_query: str | None = None,
        code: str | None = None,
        limit: int = 25,
    ) -> Sequence[ErpVendor]:
        self._lookup("search_vendors", company)
        found = [
            v
            for v in self.vendors
            if not v.inactive
            and (tax_id is None or v.tax_id == tax_id)
            and (code is None or v.vendor_code == code)
            and (name_query is None or name_query.lower() in v.name.lower())
        ]
        return found[:limit]

    async def list_open_batches(self, company: str, *, limit: int = 20) -> Sequence[ErpBatch]:
        self._lookup("list_open_batches", company)
        free = [
            b for b in self.batches.values() if b.locked_by is None and not b.posting_in_process
        ]
        return free[:limit]

    async def list_open_pos(
        self, company: str, vendor_internal_id: str
    ) -> Sequence[ErpPurchaseOrder]:
        self._lookup("list_open_pos", company, vendor_internal_id)
        if vendor_internal_id != "1":
            return []
        return [ErpPurchaseOrder(po_number="10", vendor_internal_id="1", currency_erp_code="AED")]

    async def list_uninvoiced_receipts(
        self, company: str, vendor_internal_id: str, po_number: str | None = None
    ) -> Sequence[ErpReceiptLine]:
        self._lookup("list_uninvoiced_receipts", company, vendor_internal_id)
        if vendor_internal_id != "1":
            return []
        return [r for r in self.receipts if po_number is None or r.po_number == po_number]

    async def list_expense_gl_accounts(self, company: str) -> Sequence[ErpGlAccount]:
        self._lookup("list_expense_gl_accounts", company)
        return [
            ErpGlAccount(
                gl_account="601090|80001|2005|LB",
                display="601090-80001-2005-LB",
                description="Consulting fees",
            )
        ]

    async def list_dimension_values(
        self, company: str, dimension_index: int
    ) -> Sequence[ErpDimensionValue]:
        self._lookup("list_dimension_values", company, str(dimension_index))
        code = {2: "80001", 3: "2005"}.get(dimension_index)
        return [ErpDimensionValue(dimension_index=dimension_index, code=code)] if code else []

    async def list_tax_codes(self, company: str) -> Sequence[ErpTaxCode]:
        self._lookup("list_tax_codes", company)
        return [
            ErpTaxCode(
                tax_code="20", description="Pur- Fully Recoverable", rate_percent=Decimal(5)
            ),
            ErpTaxCode(tax_code="ZR", description="Zero rated", rate_percent=Decimal(0)),
        ]

    async def list_doc_types(self, company: str) -> Sequence[ErpDocType]:
        self._lookup("list_doc_types", company)
        return [ErpDocType(doc_type_id="APINV", description="AP invoice")]

    # ------------------------------------------------------------------ duplicate + recovery
    async def find_duplicate_invoice(
        self, company: str, vendor_internal_id: str, invoice_number: str
    ) -> ImportedInvoiceRef | None:
        self._lookup("find_duplicate_invoice", company, vendor_internal_id, invoice_number)
        return self.invoices.get((company, vendor_internal_id, invoice_number))

    # ------------------------------------------------------------------ import building blocks
    async def create_or_open_batch(self, company: str, batch_id: str, apply_date: date) -> ErpBatch:
        self.calls.append(("create_or_open_batch", company, batch_id))
        holder = self.locked_by(batch_id)
        if holder not in (None, API_USER):
            raise ErpRejectedError(
                f"group {batch_id} locked by {holder}",
                user_message=f"Group {batch_id} is open in {holder}'s session. "
                "Pick another group or ask them to close it.",
            )
        existing = self.batches.get(batch_id)
        batch = (existing or ErpBatch(batch_id=batch_id, apply_date=apply_date)).model_copy(
            update={"locked_by": API_USER}
        )
        self.batches[batch_id] = batch
        return batch

    async def import_ap_invoice(
        self, invoice: CanonicalAPInvoice, *, correlation_id: str
    ) -> SubmittedInvoiceImport:
        resolution = invoice.erp_resolution
        company = invoice.job_context.company
        number = invoice.invoice_header.invoice_number or ""
        vendor_id = resolution.vendor.vendor_internal_id if resolution.vendor else ""
        batch_id = resolution.batch_id or ""
        key = (company, vendor_id, number)
        self.calls.append(("import_ap_invoice", company, vendor_id, number))
        kind = invoice_type(
            invoice
        )  # raises for credit notes and reverse charge, like the real one

        if self.locked_by(batch_id) != API_USER:
            raise ErpRejectedError(
                f"group {batch_id} is not open", user_message=f"Group {batch_id} is not open."
            )
        if key in self.invoices:  # Epicor's own uniqueness check on (company, vendor, number)
            raise ErpRejectedError(
                "duplicate invoice number",
                user_message=f"Invoice {number} already exists for this supplier in Epicor.",
            )
        attempt = self.import_attempts[key] = self.import_attempts.get(key, 0) + 1
        outcome = self.outcome

        if outcome is ImportOutcome.REJECT:
            raise ErpRejectedError("business error", user_message="Epicor rejected the invoice.")
        if outcome is ImportOutcome.CONFIG_REJECT:
            raise ErpConfigurationError(
                "Epicor HTTP 403",
                user_message="Epicor refused the login: check the API key's access scope.",
                http_status=403,
            )
        if outcome is ImportOutcome.CRASH_AFTER_SEND:
            raise RuntimeError("connection pool closed while reading the answer")
        if outcome is ImportOutcome.ALWAYS_TIMEOUT or (
            outcome is ImportOutcome.TIMEOUT_THEN_OK and attempt == 1
        ):
            raise ErpAmbiguousError("timeout", user_message="Epicor did not answer.")
        if outcome is ImportOutcome.PARTIAL:
            self.add_invoice(company, vendor_id, number, balanced=False, batch_id=batch_id)
            raise ErpPartialWriteError(
                "line 1 failed after the header was saved",
                group_id=batch_id,
                invoice_number=number,
            )
        if outcome is ImportOutcome.TIMEOUT_PARTIAL and attempt == 1:
            self.add_invoice(company, vendor_id, number, balanced=False, batch_id=batch_id)
            raise ErpAmbiguousError("timeout", user_message="Epicor did not answer.")

        self.add_invoice(company, vendor_id, number, balanced=True, batch_id=batch_id)
        if outcome is ImportOutcome.TIMEOUT_BUT_IMPORTED and attempt == 1:
            raise ErpAmbiguousError("timeout", user_message="Epicor did not answer.")
        return SubmittedInvoiceImport(
            batch_id=batch_id,
            vendor_internal_id=vendor_id,
            invoice_number=number,
            invoice_type=kind,
            erp_invoice_ref=self.invoices[key].erp_invoice_ref,
        )

    async def attach_invoice_document(
        self,
        company: str,
        vendor_internal_id: str,
        invoice_number: str,
        doc_type_id: str,
        file_name: str,
        content: bytes,
    ) -> None:
        self.calls.append(("attach_invoice_document", company, vendor_internal_id, invoice_number))
        if self.attach_fails:
            raise ErpConfigurationError(
                "no document type", user_message="PDF not attached: no document type in Epicor."
            )
        self.attachments.append((company, vendor_internal_id, invoice_number, file_name))

    async def release_batch(self, company: str, batch_id: str) -> None:
        self.calls.append(("release_batch", company, batch_id))
        if self.unlock_fails:
            raise ErpAmbiguousError("unlock timeout", user_message="Epicor did not answer.")
        if self.locked_by(batch_id) == API_USER:
            self.batches[batch_id] = self.batches[batch_id].model_copy(update={"locked_by": None})

    async def unlock_stale_groups(self, company: str, group_ids: Sequence[str]) -> None:
        self.calls.append(("unlock_stale_groups", company, *group_ids))
        for batch_id in group_ids:
            if self.locked_by(batch_id) == API_USER:  # never a group a person has open
                self.batches[batch_id] = self.batches[batch_id].model_copy(
                    update={"locked_by": None}
                )


class FakeAuditLog:
    """Append-only, hash-chained audit log in memory."""

    def __init__(self, clock: FakeClock | None = None) -> None:
        self._clock = clock or FakeClock()
        self.events: list[AuditEvent] = []

    @staticmethod
    def _hash(prev_hash: str | None, event: NewAuditEvent) -> str:
        canonical = json.dumps(event.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(f"{prev_hash or ''}{canonical}".encode()).hexdigest()

    async def append(self, event: NewAuditEvent) -> AuditEvent:
        prev_hash = self.events[-1].hash if self.events else None
        stored = AuditEvent(
            **event.model_dump(),
            event_id=uuid4(),
            sequence=len(self.events) + 1,
            timestamp_utc=self._clock.now(),
            prev_hash=prev_hash,
            hash=self._hash(prev_hash, event),
        )
        self.events.append(stored)
        return stored

    async def list_for_job(self, job_id: UUID) -> Sequence[AuditEvent]:
        return [e for e in self.events if e.job_id == job_id]

    async def verify_chain(self) -> bool:
        prev_hash: str | None = None
        for stored in self.events:
            fields = {
                k: v for k, v in stored.model_dump().items() if k in NewAuditEvent.model_fields
            }
            if stored.prev_hash != prev_hash:
                return False
            if stored.hash != self._hash(prev_hash, NewAuditEvent(**fields)):
                return False
            prev_hash = stored.hash
        return True


class FakeJobStore:
    """Jobs with optimistic locking, the in-flight lock, and audit events written together
    with the job (the real store does both in one transaction)."""

    def __init__(self, audit: FakeAuditLog | None = None) -> None:
        self.audit = audit or FakeAuditLog()
        self.jobs: dict[UUID, Job] = {}
        self.inflight: dict[InvoiceKey, UUID] = {}

    async def create(self, job: Job, *, events: Sequence[NewAuditEvent] = ()) -> Job:
        if job.job_id in self.jobs:
            raise ConcurrencyConflict(f"job {job.job_id} already exists")
        self.jobs[job.job_id] = job
        for event in events:
            await self.audit.append(event)
        return job

    async def get(self, job_id: UUID) -> Job:
        try:
            return self.jobs[job_id]
        except KeyError:
            raise NotFoundError(f"job {job_id} not found") from None

    async def save(
        self, job: Job, *, expected_version: int, events: Sequence[NewAuditEvent] = ()
    ) -> Job:
        current = await self.get(job.job_id)
        if current.version != expected_version:
            raise ConcurrencyConflict(
                f"job {job.job_id} is at version {current.version}, not {expected_version}"
            )
        saved = job.model_copy(update={"version": expected_version + 1})
        self.jobs[job.job_id] = saved
        for event in events:
            await self.audit.append(event)
        return saved

    async def list_in_states(self, states: Sequence[JobState]) -> Sequence[Job]:
        return [job for job in self.jobs.values() if job.state in states]

    async def acquire_inflight(
        self, company: str, vendor_internal_id: str, invoice_number: str, *, job_id: UUID
    ) -> None:
        key = (company, vendor_internal_id, invoice_number)
        holder = self.inflight.get(key)
        if holder is not None and holder != job_id:
            raise ImportInFlight(
                f"{key} is being imported by job {holder}",
                user_message=f"Invoice {invoice_number} is already being imported.",
            )
        self.inflight[key] = job_id

    async def release_inflight(
        self, company: str, vendor_internal_id: str, invoice_number: str, *, job_id: UUID
    ) -> None:
        key = (company, vendor_internal_id, invoice_number)
        if self.inflight.get(key) == job_id:
            del self.inflight[key]


def make_invoice(
    *,
    invoice_number: str = "INV-2026-0884",
    billing_mode: BillingMode = BillingMode.NON_PO,
    with_tax: bool = False,
    batch_id: str = "AP20261216",
    job_id: UUID | None = None,
) -> CanonicalAPInvoice:
    """A synthetic, fully resolved invoice for supplier SUP00001 in company LB.

    Non-PO lines carry a GL allocation; PO lines carry a receipt match; ``with_tax`` adds a
    5% tax mapping. The total always equals lines + tax, so it balances.
    """
    tax = Decimal("50.00") if with_tax else Decimal("0.00")
    line = (
        LineResolution(
            line_number=1,
            gl_allocations=[GlAllocation(gl_account="601090|80001|2005|LB", amount=Decimal(1000))],
        )
        if billing_mode is BillingMode.NON_PO
        else LineResolution(
            line_number=1,
            matched_receipts=[
                ReceiptMatch(
                    po_number="10", po_line=1, pack_slip="10-2", pack_line=1, quantity=Decimal(4)
                )
            ],
        )
    )
    return CanonicalAPInvoice(
        job_context=JobContext(
            job_id=job_id or uuid4(),
            file_name=f"{invoice_number}.pdf",
            file_fingerprint_sha256=hashlib.sha256(invoice_number.encode()).hexdigest(),
            extractor_used=ExtractorUsed.MANUAL_JSON,
            company="LB",
        ),
        invoice_header=InvoiceHeader(
            invoice_number=invoice_number,
            invoice_date="2026-12-16",
            currency="AED",
            supplier_name="Synthetic Supplier LLC",
            supplier_tax_id="100000000000003",
            po_number="10" if billing_mode is BillingMode.PO_RECEIPT else None,
            subtotal_amount=Decimal("1000.00"),
            tax_amount=tax,
            total_amount=Decimal("1000.00") + tax,
        ),
        invoice_lines=[
            InvoiceLine(
                line_number=1,
                description="Synthetic service",
                quantity=Decimal(1) if billing_mode is BillingMode.NON_PO else Decimal(4),
                unit_price=Decimal("1000.00")
                if billing_mode is BillingMode.NON_PO
                else Decimal("250.00"),
                line_total=Decimal("1000.00"),
            )
        ],
        erp_resolution=ErpResolution(
            billing_mode=billing_mode,
            vendor=ResolvedVendor(vendor_internal_id="1", vendor_code="SUP00001", terms_code="30D"),
            currency_erp_code="AED",
            batch_action=BatchAction.CREATE,
            batch_id=batch_id,
            apply_date=date(2026, 12, 16),
            lines=[line],
            tax_mappings=[
                TaxMapping(
                    tax_code="20",
                    treatment=TaxTreatment.STANDARD,
                    taxable_amount=Decimal("1000.00"),
                    tax_amount=tax,
                )
            ]
            if with_tax
            else [],
            doc_type_id="APINV",
        ),
    )


def make_job(
    *,
    state: JobState = JobState.APPROVED,
    invoice: CanonicalAPInvoice | None = None,
    import_attempts: int = 0,
    **invoice_options: Any,
) -> Job:
    """An approved job for company LB holding ``make_invoice(**invoice_options)``."""
    job_id = uuid4()
    return Job(
        job_id=job_id,
        state=state,
        company="LB",
        invoice=invoice if invoice is not None else make_invoice(job_id=job_id, **invoice_options),
        import_attempts=import_attempts,
        created_by="fathima",
        created_at_utc=FIXED_NOW,
        updated_at_utc=FIXED_NOW,
    )


class FakeClock:
    """A fixed UTC clock that tests move forward explicitly."""

    def __init__(self, start: datetime = FIXED_NOW) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, **delta: Any) -> None:
        self._now += timedelta(**delta)


if TYPE_CHECKING:
    # Static proof that the fakes match the ports: mypy fails here if a signature drifts.
    from ap_core.ports import AuditLog, Clock, ErpAdapter, JobStore

    _erp: ErpAdapter = FakeErpAdapter()
    _store: JobStore = FakeJobStore()
    _audit: AuditLog = FakeAuditLog()
    _clock: Clock = FakeClock()
