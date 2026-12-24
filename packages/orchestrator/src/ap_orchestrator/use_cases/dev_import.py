"""``POST /dev/import``: import a finished invoice JSON without extraction or review.

Owner: Person A. Task #21 (feat/21-dev-api).

A stand-in until the extractor, validator and review screens exist (design guide §7.1
``extracted-json``). Mounted only with ``AP_DEV_ENDPOINTS=true``; never in production.

1. Read the invoice: a ``CanonicalAPInvoice`` with ``erp_resolution`` filled in. Anything that
   doesn't match the contract is refused (ContractViolation) and no job is made.
2. Find the adapter first, so a missing one leaves no job behind.
3. Create the job **already approved**, with a new job id (a sample can be sent again) and two
   audit events: ``JOB_CREATED`` (payload ``source`` = ``dev_import``, ``validation`` =
   ``skipped``) and ``INVOICE_APPROVED`` by the caller. This is the only way a job starts in
   APPROVED, and the audit trail says so.
4. Run the real safe import (``run_safe_import``): the duplicate pre-check, the group, the
   write, the PDF and the unlock all happen exactly as they will after a review.
"""

from __future__ import annotations

from uuid import uuid4

from pydantic import ValidationError

from ap_core.audit import Actor, AuditEventType, NewAuditEvent
from ap_core.enums import InvoiceType, JobState
from ap_core.errors import ContractViolation, PolicyViolation
from ap_core.jobs import Job
from ap_core.model import CanonicalAPInvoice, invoice_type
from ap_core.ports import AuditLog, Clock, JobStore
from ap_orchestrator.adapters import ErpAdapterRegistry
from ap_orchestrator.api import DevImportResult
from ap_orchestrator.use_cases.importing import InvoiceDocument, run_safe_import

#: Errors shown for an invoice that doesn't match the contract (the first few only).
_MAX_ERRORS = 5


def parse_invoice(raw: bytes) -> CanonicalAPInvoice:
    """The invoice JSON as a ``CanonicalAPInvoice``; ContractViolation says what is wrong."""
    try:
        return CanonicalAPInvoice.model_validate_json(raw)
    except ValidationError as exc:
        problems = [
            f"{'.'.join(str(p) for p in error['loc']) or 'invoice'}: {error['msg']}"
            for error in exc.errors()[:_MAX_ERRORS]
        ]
        more = exc.error_count() - len(problems)
        if more > 0:
            problems.append(f"... and {more} more")
        raise ContractViolation(
            f"invoice JSON does not match canonical_ap_invoice: {problems}",
            user_message="The invoice JSON is not a valid canonical AP invoice: "
            + "; ".join(problems),
        ) from exc


def _type_of(invoice: CanonicalAPInvoice) -> InvoiceType | None:
    try:
        return invoice_type(invoice)
    except PolicyViolation:
        return None  # the safe import refuses it and its message says why


async def dev_import(
    invoice: CanonicalAPInvoice,
    *,
    document: InvoiceDocument | None,
    registry: ErpAdapterRegistry,
    jobs: JobStore,
    audit: AuditLog,
    clock: Clock,
    actor: Actor,
) -> DevImportResult:
    """Create the approved job and run the safe import (see the module docstring)."""
    context = invoice.job_context
    erp = registry.get(context.target_erp)

    job_id = uuid4()
    now = clock.now()
    invoice = invoice.model_copy(
        update={
            "job_context": context.model_copy(update={"job_id": job_id}),
            "approval_and_import": invoice.approval_and_import.model_copy(
                update={"approved_by": actor.id, "approved_at_utc": now}
            ),
        }
    )
    job = Job(
        job_id=job_id,
        state=JobState.APPROVED,
        company=context.company,
        target_erp=context.target_erp,
        invoice=invoice,
        created_by=actor.id,
        created_at_utc=now,
        updated_at_utc=now,
    )
    correlation_id = uuid4().hex
    created = [
        NewAuditEvent(
            job_id=job_id,
            event_type=AuditEventType.JOB_CREATED,
            actor=actor,
            to_state=JobState.APPROVED,
            correlation_id=correlation_id,
            payload={
                "source": "dev_import",
                "validation": "skipped",
                "file_name": context.file_name,
                "pdf": document.file_name if document else None,
            },
        ),
        NewAuditEvent(
            job_id=job_id,
            event_type=AuditEventType.INVOICE_APPROVED,
            actor=actor,
            from_state=JobState.APPROVED,
            to_state=JobState.APPROVED,
            correlation_id=correlation_id,
            payload={"source": "dev_import"},
        ),
    ]
    job = await jobs.create(job, events=created)

    job = await run_safe_import(
        job,
        erp=erp,
        jobs=jobs,
        clock=clock,
        actor=actor,
        correlation_id=correlation_id,
        document=document,
    )
    record = job.invoice.approval_and_import if job.invoice else None
    return DevImportResult(
        job_id=job.job_id,
        state=job.state,
        invoice_type=_type_of(invoice),
        batch_id=record.erp_batch_ref if record else None,
        erp_invoice_ref=record.erp_invoice_ref if record else None,
        attachment_uploaded=record.attachment_uploaded if record else None,
        message=job.last_error,
        warnings=list(job.warnings),
        audit=[event.event_type.value for event in await audit.list_for_job(job.job_id)],
    )


__all__ = ["dev_import", "parse_invoice"]
