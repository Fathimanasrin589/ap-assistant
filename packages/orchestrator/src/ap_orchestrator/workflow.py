"""The job state machine: the import part (docs/STATE_MACHINE.md is the prose version).

Owner: Person A. Task #15 (feat/15-safe-import). Copied from recon-assistant's workflow and
cut down to the import; the states before APPROVED come with the validator and review
milestones.

``apply_event`` is the only way a job changes state. It enforces:
- one submission plus at most **one** retry (``import_attempts`` 1, then 2), counted when the
  job enters IMPORTING, and a retry only from IMPORT_RECOVERY (never a blind retry);
- the invoice's own import record (``approval_and_import``) follows the job, so the two can
  never disagree.

Persisting the moved job and its audit event in one transaction is ``persist.advance``.
Authorisation (who may import) is checked by the use cases, not here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from ap_core.enums import TERMINAL_STATES, ImportStatus, JobState
from ap_core.errors import IllegalTransition
from ap_core.jobs import Job

S = JobState


class JobEvent(StrEnum):
    IMPORT_SUBMITTED = "IMPORT_SUBMITTED"  # audited before the first ERP call
    IMPORT_CONFIRMED = "IMPORT_CONFIRMED"  # written and balanced (variance 0.00)
    IMPORT_REJECTED = "IMPORT_REJECTED"  # a definite no: nothing usable was written
    IMPORT_INCOMPLETE = "IMPORT_INCOMPLETE"  # saved in the ERP but not complete
    IMPORT_OUTCOME_UNKNOWN = "IMPORT_OUTCOME_UNKNOWN"  # timeout, 5xx, crash: look it up
    RECOVERY_FOUND = "RECOVERY_FOUND"  # the lookup found it, balanced
    RECOVERY_FOUND_INCOMPLETE = "RECOVERY_FOUND_INCOMPLETE"  # found, not balanced
    RECOVERY_RETRY = "RECOVERY_RETRY"  # not found: send it once more
    RECOVERY_EXHAUSTED = "RECOVERY_EXHAUSTED"  # not found after the retry


#: A guard returns None when the transition may happen, else the reason it may not.
Guard = Callable[[Job], str | None]


# --------------------------------------------------------------------------- guards
def ready_to_submit(job: Job) -> str | None:
    """The first submission: an approved invoice that was never sent."""
    if job.invoice is None:
        return "The job has no invoice to import."
    if job.import_attempts != 0:
        return "This invoice has already been sent to the ERP."
    return None


def retry_available(job: Job) -> str | None:
    if job.import_attempts < 2:
        return None
    return "The import has already been retried once."


def retries_exhausted(job: Job) -> str | None:
    if job.import_attempts >= 2:
        return None
    return "A retry is still available: run the retry instead of failing."


# --------------------------------------------------------------------------- table
@dataclass(frozen=True, slots=True)
class Transition:
    source: JobState
    event: JobEvent
    target: JobState
    guard: Guard | None = None


E = JobEvent
TRANSITIONS: tuple[Transition, ...] = (
    Transition(S.APPROVED, E.IMPORT_SUBMITTED, S.IMPORTING, ready_to_submit),
    Transition(S.IMPORTING, E.IMPORT_CONFIRMED, S.IMPORTED),
    Transition(S.IMPORTING, E.IMPORT_REJECTED, S.IMPORT_FAILED),
    Transition(S.IMPORTING, E.IMPORT_INCOMPLETE, S.IMPORT_INCOMPLETE),
    Transition(S.IMPORTING, E.IMPORT_OUTCOME_UNKNOWN, S.IMPORT_RECOVERY),
    Transition(S.IMPORT_RECOVERY, E.RECOVERY_FOUND, S.IMPORTED),
    Transition(S.IMPORT_RECOVERY, E.RECOVERY_FOUND_INCOMPLETE, S.IMPORT_INCOMPLETE),
    Transition(S.IMPORT_RECOVERY, E.RECOVERY_RETRY, S.IMPORTING, retry_available),
    Transition(S.IMPORT_RECOVERY, E.RECOVERY_EXHAUSTED, S.IMPORT_FAILED, retries_exhausted),
)  # fmt: skip

_BY_KEY: dict[tuple[JobState, JobEvent], Transition] = {(t.source, t.event): t for t in TRANSITIONS}

#: The invoice's import status once the job reaches each state.
_IMPORT_STATUS: dict[JobState, ImportStatus] = {
    S.IMPORTED: ImportStatus.IMPORTED,
    S.IMPORT_INCOMPLETE: ImportStatus.INCOMPLETE,
    S.IMPORT_FAILED: ImportStatus.FAILED,
}


def find_transition(state: JobState, event: JobEvent) -> Transition | None:
    return _BY_KEY.get((state, event))


def allowed_events(job: Job) -> list[JobEvent]:
    """Events whose transition exists from the current state and whose guard passes."""
    return [
        t.event
        for t in TRANSITIONS
        if t.source is job.state and (t.guard is None or t.guard(job) is None)
    ]


def apply_event(job: Job, event: JobEvent, *, now: datetime) -> Job:
    """Return a NEW Job moved by ``event``. Raises IllegalTransition if not allowed.

    Persisting the returned job (with optimistic locking) and writing the audit event in the
    same transaction is the caller's job (``persist.advance``).
    """
    if job.state in TERMINAL_STATES:
        raise IllegalTransition(
            f"{event.value} is not allowed: the job is finished ({job.state.value})",
            user_message="This invoice's import is already finished.",
        )
    transition = find_transition(job.state, event)
    if transition is None:
        raise IllegalTransition(
            f"{event.value} is not allowed while the job is {job.state.value}",
            user_message="That action is not available at this step.",
        )
    if transition.guard is not None and (reason := transition.guard(job)) is not None:
        raise IllegalTransition(f"{event.value} blocked: {reason}", user_message=reason)

    update: dict[str, Any] = {"state": transition.target, "updated_at_utc": now}
    attempts = job.import_attempts
    if transition.target is S.IMPORTING:
        attempts += 1
        update["import_attempts"] = attempts

    status = _IMPORT_STATUS.get(transition.target)
    if transition.target is S.IMPORTING:
        status = ImportStatus.SUBMITTED if attempts == 1 else ImportStatus.RETRIED
    if job.invoice is not None and status is not None:
        record = job.invoice.approval_and_import.model_copy(
            update={"import_status": status, "import_attempts": attempts}
        )
        update["invoice"] = job.invoice.model_copy(update={"approval_and_import": record})
    return job.model_copy(update=update)
