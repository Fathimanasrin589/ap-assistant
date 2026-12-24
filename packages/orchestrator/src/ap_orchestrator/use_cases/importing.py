"""The safe import: an approved invoice into the ERP exactly once, the group always unlocked.

Owner: Person A. Task #15 (part 2 of 2). The states are in ``workflow.py`` and
docs/STATE_MACHINE.md; this module runs the steps between them. It only uses the ``ErpAdapter``
port, never Epicor directly, so it works with any ERP adapter and is tested with the fakes.

``run_safe_import`` (one approved job):
1. Take the in-flight lock for (company, supplier, invoice number). Another job holding it
   raises ImportInFlight and nothing changes.
2. Audit IMPORT_SUBMITTED (attempt 1) **before** any ERP call.
3. Refuse what release 1 can't import (``check_supported``, ``invoice_type``): IMPORT_FAILED,
   the ERP is never called.
4. Duplicate pre-check (``find_duplicate_invoice``). Found: IMPORT_FAILED, nothing written.
5. One attempt: open the group, write the invoice, attach the PDF, and **always** unlock the
   group (``release_batch`` in ``finally``). An unlock or attach failure is only a warning.
6. Decide: confirmed -> IMPORTED; a definite refusal -> IMPORT_FAILED; saved but not complete
   -> IMPORT_INCOMPLETE; an unknown outcome -> IMPORT_RECOVERY and the lookup below.

Recovery (never a blind retry): ``find_duplicate_invoice`` again.
- found and balanced -> IMPORTED (no second write);
- found, not balanced -> IMPORT_INCOMPLETE;
- not found -> retry once (step 5 again, same group), then IMPORT_FAILED;
- the lookup fails -> stay in IMPORT_RECOVERY, keeping the in-flight lock, for the next check.

``recover_interrupted_imports`` (at startup): unlock groups a crash left locked (the jobs'
``open_batch_id``), then run the recovery lookup for jobs left in IMPORTING or
IMPORT_RECOVERY. The duplicate pre-check is skipped there: it would find our own invoice.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import JsonValue

from ap_core.audit import SYSTEM_ACTOR, Actor, AuditEventType, NewAuditEvent
from ap_core.enums import TERMINAL_STATES, JobState
from ap_core.erp import ImportedInvoiceRef, SubmittedInvoiceImport
from ap_core.errors import (
    ErpAmbiguousError,
    ErpConfigurationError,
    ErpPartialWriteError,
    ErpRejectedError,
    IllegalTransition,
    PolicyViolation,
)
from ap_core.jobs import Job
from ap_core.model import CanonicalAPInvoice, check_supported, invoice_type
from ap_core.ports import Clock, ErpAdapter, JobStore
from ap_orchestrator.persist import advance, audit_event, record
from ap_orchestrator.workflow import JobEvent

log = logging.getLogger(__name__)

A = AuditEventType
E = JobEvent


@dataclass(frozen=True, slots=True)
class InvoiceDocument:
    """The original PDF to attach after the invoice is written."""

    file_name: str
    content: bytes


class _Outcome(StrEnum):
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    INCOMPLETE = "INCOMPLETE"
    UNKNOWN = "UNKNOWN"


@dataclass(slots=True)
class _Result:
    outcome: _Outcome
    message: str = ""
    submitted: SubmittedInvoiceImport | None = None
    attachment_uploaded: bool | None = None
    payload: dict[str, JsonValue] = field(default_factory=dict)


def _text(exc: BaseException) -> str:
    """What the user may see: the error's user message, never a stack trace."""
    user_message = getattr(exc, "user_message", None)
    return str(user_message or exc or type(exc).__name__)


async def run_safe_import(
    job: Job,
    *,
    erp: ErpAdapter,
    jobs: JobStore,
    clock: Clock,
    actor: Actor,
    correlation_id: str,
    document: InvoiceDocument | None = None,
) -> Job:
    """Import one APPROVED job and return it in its new state (see the module docstring).

    Raises IllegalTransition when the job is not APPROVED, and ImportInFlight when another
    job is importing the same invoice; in both cases nothing is changed or sent.
    """
    if job.state is not JobState.APPROVED:
        raise IllegalTransition(
            f"run_safe_import needs an APPROVED job, not {job.state.value}",
            user_message="Only an approved invoice can be imported.",
        )
    run = _SafeImport(job, erp, jobs, clock, actor, correlation_id, document)
    return await run.import_new()


async def recover_interrupted_imports(
    *,
    erp: ErpAdapter,
    jobs: JobStore,
    clock: Clock,
    correlation_id: str,
    actor: Actor = SYSTEM_ACTOR,
) -> list[Job]:
    """Startup recovery after a crash; returns the jobs it moved or checked."""
    stale = [job for job in await jobs.list_in_states(list(JobState)) if job.open_batch_id]
    for company in sorted({job.company for job in stale}):
        company_jobs = [job for job in stale if job.company == company]
        group_ids = sorted({job.open_batch_id for job in company_jobs if job.open_batch_id})
        try:
            await erp.unlock_stale_groups(company, group_ids)
        except Exception as exc:  # a warning; the jobs keep their group
            log.warning("startup: could not unlock groups in %s (%s)", company, type(exc).__name__)
            for job in company_jobs:
                run = _SafeImport(job, erp, jobs, clock, actor, correlation_id, None)
                await run.unlock_failed(job.open_batch_id or "", exc)
            continue
        for job in company_jobs:
            await record(
                jobs,
                clock,
                job,
                actor=actor,
                audit=A.GROUP_UNLOCKED,
                payload={"batch_id": job.open_batch_id, "at_startup": True},
                update={"open_batch_id": None},
                correlation_id=correlation_id,
            )

    checked = []
    for job in await jobs.list_in_states([JobState.IMPORTING, JobState.IMPORT_RECOVERY]):
        run = _SafeImport(job, erp, jobs, clock, actor, correlation_id, None)
        checked.append(await run.recover_after_restart())
    return checked


class _SafeImport:
    """One run for one job. ``self.job`` is always the latest saved version."""

    def __init__(
        self,
        job: Job,
        erp: ErpAdapter,
        jobs: JobStore,
        clock: Clock,
        actor: Actor,
        correlation_id: str,
        document: InvoiceDocument | None,
    ) -> None:
        if job.invoice is None:
            raise IllegalTransition(
                f"job {job.job_id} has no invoice", user_message="The job has no invoice."
            )
        self.job = job
        self.invoice: CanonicalAPInvoice = job.invoice
        self.erp = erp
        self.jobs = jobs
        self.clock = clock
        self.actor = actor
        self.cid = correlation_id
        self.document = document

        resolution = self.invoice.erp_resolution
        self.company = job.company
        self.vendor_id = resolution.vendor.vendor_internal_id if resolution.vendor else ""
        self.number = self.invoice.invoice_header.invoice_number or ""
        self.batch_id = resolution.batch_id or ""

    # ------------------------------------------------------------------ entry points
    async def import_new(self) -> Job:
        await self.jobs.acquire_inflight(*self._key(), job_id=self.job.job_id)
        try:
            await self._advance(
                E.IMPORT_SUBMITTED,
                A.IMPORT_SUBMITTED,
                payload={"attempt": 1, "batch_id": self.batch_id or None},
            )
            refusal = self._not_importable()
            if refusal:
                await self._conclude(_Result(_Outcome.REJECTED, refusal, payload={"step": "check"}))
                return self.job
            if not await self._duplicate_precheck():
                return self.job
            await self._conclude(await self._attempt())
            return self.job
        finally:
            await self._release_inflight_when_done()

    async def recover_after_restart(self) -> Job:
        """A job a crash left in IMPORTING or IMPORT_RECOVERY: look it up, never resend."""
        await self.jobs.acquire_inflight(*self._key(), job_id=self.job.job_id)
        try:
            if self.job.state is JobState.IMPORTING:
                await self._advance(
                    E.IMPORT_OUTCOME_UNKNOWN,
                    A.IMPORT_OUTCOME_UNKNOWN,
                    payload={"reason": "the app stopped during the import"},
                )
            await self._recover()
            return self.job
        finally:
            await self._release_inflight_when_done()

    # ------------------------------------------------------------------ steps
    def _not_importable(self) -> str | None:
        """Why this invoice can't be written now, or None. Pure: no ERP call."""
        try:
            invoice_type(self.invoice)  # credit notes, reverse charge, no billing mode
            check_supported(self.invoice)  # discount, GL split, qty x price
        except PolicyViolation as exc:
            return _text(exc)
        missing = [
            name
            for name, value in (
                ("supplier", self.vendor_id),
                ("invoice number", self.number),
                ("AP group", self.batch_id),
                ("apply date", self.invoice.erp_resolution.apply_date),
            )
            if not value
        ]
        if missing:
            return f"The invoice can't be imported: missing {', '.join(missing)}."
        return None

    async def _duplicate_precheck(self) -> bool:
        """True when the import may go on. A found invoice or a failed check ends the job."""
        try:
            found = await self.erp.find_duplicate_invoice(*self._key())
        except Exception as exc:  # nothing was written yet
            await self._record(A.DUPLICATE_PRECHECKED, {"found": None, "error": _text(exc)})
            await self._conclude(
                _Result(
                    _Outcome.REJECTED,
                    "Epicor could not be checked for this invoice, so nothing was written "
                    f"({_text(exc)}). Try the import again later.",
                    payload={"step": "duplicate check"},
                )
            )
            return False
        await self._record(A.DUPLICATE_PRECHECKED, {"found": found is not None})
        if found is not None:
            where = "posted" if found.posted else f"unposted, in group {found.batch_id}"
            await self._conclude(
                _Result(
                    _Outcome.REJECTED,
                    f"Invoice {self.number} already exists in Epicor for this supplier ({where}). "
                    "Nothing was written.",
                    payload={"step": "duplicate check", "duplicate": True},
                )
            )
            return False
        return True

    async def _attempt(self) -> _Result:
        """Open the group, write, attach; always unlock a group we may have opened."""
        refusal = self._not_importable()
        if refusal:
            return _Result(_Outcome.REJECTED, refusal, payload={"step": "check"})
        apply_date = self.invoice.erp_resolution.apply_date
        assert apply_date is not None  # checked by _not_importable

        may_be_open = False
        try:
            try:
                await self.erp.create_or_open_batch(self.company, self.batch_id, apply_date)
            except (ErpRejectedError, ErpConfigurationError) as exc:
                # Refused, e.g. another user's group: it is not ours, never unlock it.
                return _Result(_Outcome.REJECTED, _text(exc), payload={"step": "open group"})
            except Exception as exc:  # ambiguous: the group may be open now
                may_be_open = True
                return _Result(_Outcome.UNKNOWN, _text(exc), payload={"step": "open group"})
            may_be_open = True
            await self._record(
                A.GROUP_OPENED,
                {"batch_id": self.batch_id},
                update={"open_batch_id": self.batch_id},
            )

            try:
                submitted = await self.erp.import_ap_invoice(self.invoice, correlation_id=self.cid)
            except ErpPartialWriteError as exc:  # before ErpRejectedError: it is a subclass
                return _Result(
                    _Outcome.INCOMPLETE,
                    _text(exc),
                    payload={"batch_id": exc.group_id, "invoice_number": exc.invoice_number},
                )
            except (ErpRejectedError, ErpConfigurationError, PolicyViolation) as exc:
                return _Result(_Outcome.REJECTED, _text(exc), payload={"step": "write"})
            except ErpAmbiguousError as exc:
                return _Result(_Outcome.UNKNOWN, _text(exc), payload={"step": "write"})
            except Exception as exc:  # unexpected after sending: unknown
                log.exception("import_ap_invoice failed unexpectedly (correlation=%s)", self.cid)
                return _Result(_Outcome.UNKNOWN, _text(exc), payload={"step": "write"})

            attached = await self._attach() if self.document is not None else None
            return _Result(_Outcome.CONFIRMED, submitted=submitted, attachment_uploaded=attached)
        finally:
            if may_be_open:
                await self._unlock()

    async def _attach(self) -> bool:
        """Attach the PDF before the unlock. A failure is a warning: the import stands."""
        assert self.document is not None
        try:
            await self.erp.attach_invoice_document(
                self.company,
                self.vendor_id,
                self.number,
                self.invoice.erp_resolution.doc_type_id or "",
                self.document.file_name,
                self.document.content,
            )
        except Exception as exc:  # never a reason to undo the import
            warning = f"The PDF was not attached ({_text(exc)}). Attach it in Epicor by hand."
            await self._record(
                A.ATTACHMENT_FAILED,
                {"error": _text(exc)},
                update={"warnings": [*self.job.warnings, warning]},
            )
            return False
        await self._record(A.ATTACHMENT_ADDED, {"file_name": self.document.file_name})
        return True

    async def _unlock(self) -> None:
        try:
            await self.erp.release_batch(self.company, self.batch_id)
        except Exception as exc:  # a warning; the result stands
            await self.unlock_failed(self.batch_id, exc)
            return
        await self._record(
            A.GROUP_UNLOCKED, {"batch_id": self.batch_id}, update={"open_batch_id": None}
        )

    async def unlock_failed(self, batch_id: str, exc: BaseException) -> None:
        """Keep ``open_batch_id`` so the startup recovery unlocks the group later."""
        warning = (
            f"Group {batch_id} could not be unlocked ({_text(exc)}). "
            "It is unlocked again when the app restarts, or unlock it in AP Invoice Entry."
        )
        await self._record(
            A.GROUP_UNLOCK_FAILED,
            {"batch_id": batch_id, "error": _text(exc)},
            update={"warnings": [*self.job.warnings, warning]},
        )

    async def _conclude(self, result: _Result) -> None:
        """Move the job by the attempt's outcome."""
        if result.outcome is _Outcome.CONFIRMED:
            assert result.submitted is not None
            self._set_refs(
                batch_id=result.submitted.batch_id,
                erp_invoice_ref=result.submitted.erp_invoice_ref,
                attachment_uploaded=result.attachment_uploaded,
            )
            await self._advance(
                E.IMPORT_CONFIRMED,
                A.IMPORT_CONFIRMED,
                payload={
                    "batch_id": result.submitted.batch_id,
                    "erp_invoice_ref": result.submitted.erp_invoice_ref,
                    "invoice_type": result.submitted.invoice_type.value,
                },
                update={"last_error": None},
            )
        elif result.outcome is _Outcome.REJECTED:
            await self._advance(
                E.IMPORT_REJECTED,
                A.IMPORT_FAILED,
                payload={**result.payload, "reason": result.message},
                update={"last_error": result.message},
            )
        elif result.outcome is _Outcome.INCOMPLETE:
            await self._advance(
                E.IMPORT_INCOMPLETE,
                A.IMPORT_INCOMPLETE,
                payload={**result.payload, "reason": result.message},
                update={"last_error": result.message},
            )
        else:
            await self._advance(
                E.IMPORT_OUTCOME_UNKNOWN,
                A.IMPORT_OUTCOME_UNKNOWN,
                payload={**result.payload, "error": result.message},
            )
            await self._recover()

    async def _recover(self) -> None:
        """Look the invoice up before anything is sent again (never a blind retry)."""
        try:
            found = await self.erp.find_duplicate_invoice(*self._key())
        except Exception as exc:  # unknown still: stay in recovery
            await self._record(
                A.RECOVERY_CHECKED,
                {"found": None, "error": _text(exc)},
                update={
                    "last_error": (
                        f"Epicor did not answer, so it is not known yet whether invoice "
                        f"{self.number} was imported. It is checked again; don't enter it by hand."
                    )
                },
            )
            return

        checked = self._event(
            A.RECOVERY_CHECKED,
            {"found": found is not None, "balanced": found.balanced if found else None},
        )
        if found is not None and found.balanced:
            await self._found_complete(found, checked)
        elif found is not None:
            message = (
                f"Invoice {self.number} was saved in group {found.batch_id} but is not complete. "
                "Finish or delete it in AP Invoice Entry; it is not imported again."
            )
            await self._advance(
                E.RECOVERY_FOUND_INCOMPLETE,
                A.IMPORT_INCOMPLETE,
                payload={"batch_id": found.batch_id, "invoice_number": self.number},
                update={"last_error": message},
                extra_events=[checked],
            )
        elif self.job.import_attempts < 2:
            await self._advance(
                E.RECOVERY_RETRY,
                A.IMPORT_RETRIED,
                payload={"attempt": self.job.import_attempts + 1},
                extra_events=[checked],
            )
            await self._conclude(await self._attempt())
        else:
            message = (
                f"Invoice {self.number} was not found in Epicor after the retry, so it was not "
                f"imported. Check group {self.batch_id} in AP Invoice Entry, then import it again."
            )
            await self._advance(
                E.RECOVERY_EXHAUSTED,
                A.IMPORT_FAILED,
                payload={"reason": message},
                update={"last_error": message},
                extra_events=[checked],
            )

    async def _found_complete(self, found: ImportedInvoiceRef, checked: NewAuditEvent) -> None:
        """The write went through although we didn't hear back: IMPORTED, nothing resent."""
        warnings = [*self.job.warnings]
        if self.document is not None or self.invoice.erp_resolution.doc_type_id:
            warnings.append(
                f"The PDF was not attached to invoice {self.number}: attach it in Epicor by hand."
            )
        self._set_refs(
            batch_id=found.batch_id, erp_invoice_ref=found.erp_invoice_ref, attachment_uploaded=None
        )
        await self._advance(
            E.RECOVERY_FOUND,
            A.IMPORT_CONFIRMED,
            payload={
                "batch_id": found.batch_id,
                "erp_invoice_ref": found.erp_invoice_ref,
                "found_by_recovery": True,
            },
            update={"last_error": None, "warnings": warnings},
            extra_events=[checked],
        )

    # ------------------------------------------------------------------ helpers
    def _key(self) -> tuple[str, str, str]:
        return (self.company, self.vendor_id, self.number)

    def _set_refs(
        self, *, batch_id: str | None, erp_invoice_ref: str | None, attachment_uploaded: bool | None
    ) -> None:
        """Put the ERP references on the invoice before the move saves it."""
        record_ = self.invoice.approval_and_import.model_copy(
            update={
                "erp_batch_ref": batch_id,
                "erp_invoice_ref": erp_invoice_ref,
                "attachment_uploaded": attachment_uploaded,
                "erp_correlation_id": self.cid,
            }
        )
        current = self.job.invoice or self.invoice
        self.invoice = current.model_copy(update={"approval_and_import": record_})
        self.job = self.job.model_copy(update={"invoice": self.invoice})

    def _event(self, audit: AuditEventType, payload: Mapping[str, JsonValue]) -> NewAuditEvent:
        return audit_event(
            self.job, audit, actor=self.actor, payload=payload, correlation_id=self.cid
        )

    async def _advance(
        self,
        event: JobEvent,
        audit: AuditEventType,
        *,
        payload: Mapping[str, JsonValue] | None = None,
        update: Mapping[str, Any] | None = None,
        extra_events: Sequence[NewAuditEvent] = (),
    ) -> None:
        self.job = await advance(
            self.jobs,
            self.clock,
            self.job,
            event,
            actor=self.actor,
            audit=audit,
            payload=payload,
            update=update,
            extra_events=extra_events,
            correlation_id=self.cid,
        )
        if self.job.invoice is not None:
            self.invoice = self.job.invoice

    async def _record(
        self,
        audit: AuditEventType,
        payload: Mapping[str, JsonValue] | None = None,
        *,
        update: Mapping[str, Any] | None = None,
    ) -> None:
        self.job = await record(
            self.jobs,
            self.clock,
            self.job,
            actor=self.actor,
            audit=audit,
            payload=payload,
            update=update,
            correlation_id=self.cid,
        )

    async def _release_inflight_when_done(self) -> None:
        """Keep the lock while the outcome is unknown, so nobody imports it meanwhile."""
        if self.job.state in TERMINAL_STATES:
            await self.jobs.release_inflight(*self._key(), job_id=self.job.job_id)


__all__ = [
    "InvoiceDocument",
    "recover_interrupted_imports",
    "run_safe_import",
]
