"""Ports: the interfaces the orchestrator wires together (hexagonal architecture).

Implementations live in the leaf packages (``ap_epicor``, later the audit and storage
packages). The orchestrator depends on these Protocols, never on a concrete class, except in
its composition root (``ap_orchestrator.wiring``). All I/O ports are async.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from ap_core.audit import AuditEvent, NewAuditEvent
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
    ImportedInvoiceRef,
    SubmittedInvoiceImport,
)
from ap_core.jobs import Job
from ap_core.model import CanonicalAPInvoice


@runtime_checkable
class Clock(Protocol):
    def now(self) -> datetime:
        """Timezone-aware UTC now. Inject this; never call datetime.now() in domain code."""
        ...


@runtime_checkable
class ErpAdapter(Protocol):
    """One implementation per ERP; Epicor first (``ap_epicor.EpicorAdapter``).

    The adapter offers primitives and makes no choices of its own: the invoice it receives
    has a complete ``erp_resolution``. The orchestrator runs the ERP-neutral safe import
    around these primitives and audits every step (design doc: "Safe import and recovery").

    Errors: ``ErpRejectedError`` (definitive, never retried), ``ErpPartialWriteError`` (the
    invoice was saved but is not complete), ``ErpAmbiguousError`` (outcome unknown: look it
    up before any retry), ``ErpConfigurationError`` (login, access scope, setup).
    """

    target_erp: TargetErp

    # ---------------------------------------------------------------- lookups (read only)
    async def list_companies(self) -> Sequence[ErpCompany]: ...

    async def get_currencies(self, company: str) -> Sequence[ErpCurrency]: ...

    async def search_vendors(
        self,
        company: str,
        *,
        tax_id: str | None = None,
        name_query: str | None = None,
        code: str | None = None,
        limit: int = 25,
    ) -> Sequence[ErpVendor]:
        """Active suppliers matching any of the given keys. Includes suppliers on hold, so
        the validator can say why one cannot be used."""
        ...

    async def list_open_batches(self, company: str, *, limit: int = 20) -> Sequence[ErpBatch]:
        """Unposted groups nobody has open. Must never lock a group to read it."""
        ...

    async def list_open_pos(
        self, company: str, vendor_internal_id: str
    ) -> Sequence[ErpPurchaseOrder]: ...

    async def list_uninvoiced_receipts(
        self, company: str, vendor_internal_id: str, po_number: str | None = None
    ) -> Sequence[ErpReceiptLine]:
        """Receipt lines the ERP can bill now: received and not yet invoiced. A line that was
        entered but never received is left out, because the ERP refuses to bill it."""
        ...

    async def list_expense_gl_accounts(self, company: str) -> Sequence[ErpGlAccount]: ...

    async def list_dimension_values(
        self, company: str, dimension_index: int
    ) -> Sequence[ErpDimensionValue]: ...

    async def list_tax_codes(self, company: str) -> Sequence[ErpTaxCode]: ...

    async def list_doc_types(self, company: str) -> Sequence[ErpDocType]: ...

    # ---------------------------------------------------------------- duplicate + recovery
    async def find_duplicate_invoice(
        self, company: str, vendor_internal_id: str, invoice_number: str
    ) -> ImportedInvoiceRef | None:
        """The invoice with this supplier + number, posted or unposted, or None.

        Used twice: as the duplicate pre-check before writing, and as the safe-recovery
        lookup after an unknown outcome. ``balanced`` tells IMPORTED from IMPORT_INCOMPLETE.
        """
        ...

    # ---------------------------------------------------------------- import building blocks
    async def create_or_open_batch(self, company: str, batch_id: str, apply_date: date) -> ErpBatch:
        """Create the group, or use it if it exists. A retry passes the same ``batch_id``:
        a second group is never created.

        A group another user has locked (Epicor's ``ActiveUserID``) is refused with
        ``ErpRejectedError``. An existing group is not locked explicitly: the ERP may lock it
        to the API user while the invoice is written (Epicor does), so the caller always
        calls ``release_batch`` in ``finally``.

        Known gap: a group a person only has open on screen shows no ``ActiveUserID`` in
        Epicor, so it can't be detected here; to be tested with a second Epicor user
        (Q-EPI-01, Q-EPI-02).
        """
        ...

    async def import_ap_invoice(
        self, invoice: CanonicalAPInvoice, *, correlation_id: str
    ) -> SubmittedInvoiceImport:
        """Write header, lines (by ``invoice_type``), tax, then check the variance.

        The group must already be open. A definite failure after the header is saved (an
        ERP refusal, or a variance that is not 0.00) raises ``ErpPartialWriteError``. An
        unknown outcome (timeout, 5xx) stays ``ErpAmbiguousError``, so the caller looks the
        invoice up before deciding. The adapter never deletes what it wrote.
        """
        ...

    async def attach_invoice_document(
        self,
        company: str,
        vendor_internal_id: str,
        invoice_number: str,
        doc_type_id: str,
        file_name: str,
        content: bytes,
    ) -> None:
        """Attach the original PDF. Called before the group is unlocked. A failure is a
        warning for the caller, never a reason to undo the import."""
        ...

    async def release_batch(self, company: str, batch_id: str) -> None:
        """Unlock the group (Epicor: UnlockGroup). Safe to call more than once, and on a
        group that isn't locked (Epicor answers 200 with no error, proven in step 0).

        Never unlocks a group another user holds: it leaves it locked and only logs a
        warning. Raises an ``ErpError`` when the unlock itself fails; the caller records that
        as a warning, never as a reason to change the import's result.
        """
        ...

    async def unlock_stale_groups(self, company: str, group_ids: Sequence[str]) -> None:
        """Startup recovery: unlock groups a crashed import left locked.

        Only groups held by the API user are unlocked, never a group a person has open.
        ``group_ids`` come from the audit trail (GROUP_OPENED without GROUP_UNLOCKED).
        """
        ...


@runtime_checkable
class JobStore(Protocol):
    """Jobs with optimistic locking.

    ``events`` are appended to the audit trail in the same transaction as the job write, so
    a state change and its audit record can never be separated.
    """

    async def create(self, job: Job, *, events: Sequence[NewAuditEvent] = ()) -> Job: ...

    async def get(self, job_id: UUID) -> Job: ...

    async def save(
        self, job: Job, *, expected_version: int, events: Sequence[NewAuditEvent] = ()
    ) -> Job:
        """Persist with optimistic locking; raises ConcurrencyConflict on a version mismatch.

        Returns the job with ``version = expected_version + 1``.
        """
        ...

    async def list_in_states(self, states: Sequence[JobState]) -> Sequence[Job]:
        """Jobs currently in any of ``states`` (startup recovery)."""
        ...

    async def acquire_inflight(
        self, company: str, vendor_internal_id: str, invoice_number: str, *, job_id: UUID
    ) -> None:
        """Take the in-flight lock for this supplier + invoice number before importing.

        Raises ImportInFlight when another job holds it. Taking it again for the same job
        succeeds (a retry or a restart).
        """
        ...

    async def release_inflight(
        self, company: str, vendor_internal_id: str, invoice_number: str, *, job_id: UUID
    ) -> None:
        """Release the lock; does nothing when this job does not hold it."""
        ...


@runtime_checkable
class AuditLog(Protocol):
    """Append-only, hash-chained audit trail."""

    async def append(self, event: NewAuditEvent) -> AuditEvent: ...

    async def list_for_job(self, job_id: UUID) -> Sequence[AuditEvent]: ...

    async def verify_chain(self) -> bool: ...
