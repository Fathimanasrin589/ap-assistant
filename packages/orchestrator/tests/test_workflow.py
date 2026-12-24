"""The import state machine (task #15, part 1): docs/STATE_MACHINE.md as tests."""

from __future__ import annotations

from datetime import timedelta

import pytest

from ap_core.enums import TERMINAL_STATES, ImportStatus, JobState
from ap_core.errors import IllegalTransition
from ap_core.jobs import Job
from ap_orchestrator.workflow import (
    TRANSITIONS,
    JobEvent,
    allowed_events,
    apply_event,
    find_transition,
)

from .fakes import FIXED_NOW, make_job

S, E = JobState, JobEvent
LATER = FIXED_NOW + timedelta(minutes=1)


def moved(job: Job, *events: JobEvent) -> Job:
    for event in events:
        job = apply_event(job, event, now=LATER)
    return job


# --------------------------------------------------------------------------- the table
@pytest.mark.parametrize(
    ("source", "event", "target"),
    [
        (S.APPROVED, E.IMPORT_SUBMITTED, S.IMPORTING),
        (S.IMPORTING, E.IMPORT_CONFIRMED, S.IMPORTED),
        (S.IMPORTING, E.IMPORT_REJECTED, S.IMPORT_FAILED),
        (S.IMPORTING, E.IMPORT_INCOMPLETE, S.IMPORT_INCOMPLETE),
        (S.IMPORTING, E.IMPORT_OUTCOME_UNKNOWN, S.IMPORT_RECOVERY),
        (S.IMPORT_RECOVERY, E.RECOVERY_FOUND, S.IMPORTED),
        (S.IMPORT_RECOVERY, E.RECOVERY_FOUND_INCOMPLETE, S.IMPORT_INCOMPLETE),
        (S.IMPORT_RECOVERY, E.RECOVERY_RETRY, S.IMPORTING),
        (S.IMPORT_RECOVERY, E.RECOVERY_EXHAUSTED, S.IMPORT_FAILED),
    ],
)
def test_every_import_transition(source: JobState, event: JobEvent, target: JobState) -> None:
    transition = find_transition(source, event)
    assert transition is not None
    assert transition.target is target


def test_the_table_has_exactly_these_transitions() -> None:
    assert len(TRANSITIONS) == 9
    assert len({(t.source, t.event) for t in TRANSITIONS}) == 9  # no duplicates


def test_no_transition_leaves_a_terminal_state() -> None:
    assert not [t for t in TRANSITIONS if t.source in TERMINAL_STATES]


@pytest.mark.parametrize("state", sorted(TERMINAL_STATES))
def test_a_finished_job_refuses_every_event(state: JobState) -> None:
    job = make_job(state=state, import_attempts=1)
    for event in JobEvent:
        with pytest.raises(IllegalTransition, match="finished"):
            apply_event(job, event, now=LATER)
    assert allowed_events(job) == []


def test_an_event_from_the_wrong_state_is_refused() -> None:
    with pytest.raises(IllegalTransition) as caught:
        apply_event(make_job(), E.IMPORT_CONFIRMED, now=LATER)
    assert caught.value.user_message == "That action is not available at this step."


# --------------------------------------------------------------------------- one try + one retry
def test_submitting_counts_the_first_attempt_and_marks_the_invoice() -> None:
    job = moved(make_job(), E.IMPORT_SUBMITTED)
    assert job.state is S.IMPORTING
    assert job.import_attempts == 1
    assert job.updated_at_utc == LATER
    assert job.invoice is not None
    record = job.invoice.approval_and_import
    assert (record.import_status, record.import_attempts) == (ImportStatus.SUBMITTED, 1)


def test_an_invoice_is_never_submitted_twice() -> None:
    with pytest.raises(IllegalTransition, match="already been sent"):
        moved(make_job(import_attempts=1), E.IMPORT_SUBMITTED)


def test_a_job_without_an_invoice_cannot_be_submitted() -> None:
    job = make_job().model_copy(update={"invoice": None})
    with pytest.raises(IllegalTransition, match="no invoice"):
        moved(job, E.IMPORT_SUBMITTED)


def test_one_retry_from_recovery_counts_the_second_attempt() -> None:
    job = moved(make_job(), E.IMPORT_SUBMITTED, E.IMPORT_OUTCOME_UNKNOWN, E.RECOVERY_RETRY)
    assert job.state is S.IMPORTING
    assert job.import_attempts == 2
    assert job.invoice is not None
    assert job.invoice.approval_and_import.import_status is ImportStatus.RETRIED


def test_there_is_never_a_second_retry() -> None:
    job = moved(
        make_job(),
        E.IMPORT_SUBMITTED,
        E.IMPORT_OUTCOME_UNKNOWN,
        E.RECOVERY_RETRY,
        E.IMPORT_OUTCOME_UNKNOWN,
    )
    assert job.state is S.IMPORT_RECOVERY
    with pytest.raises(IllegalTransition, match="already been retried once"):
        moved(job, E.RECOVERY_RETRY)
    assert allowed_events(job) == [
        E.RECOVERY_FOUND,
        E.RECOVERY_FOUND_INCOMPLETE,
        E.RECOVERY_EXHAUSTED,
    ]
    assert moved(job, E.RECOVERY_EXHAUSTED).state is S.IMPORT_FAILED


def test_giving_up_is_refused_while_a_retry_is_left() -> None:
    job = moved(make_job(), E.IMPORT_SUBMITTED, E.IMPORT_OUTCOME_UNKNOWN)
    with pytest.raises(IllegalTransition, match="retry is still available"):
        moved(job, E.RECOVERY_EXHAUSTED)
    assert allowed_events(job) == [
        E.RECOVERY_FOUND,
        E.RECOVERY_FOUND_INCOMPLETE,
        E.RECOVERY_RETRY,
    ]


def test_there_is_no_retry_without_recovery() -> None:
    # A definite refusal or a half-written invoice is final: never sent again.
    for outcome in (E.IMPORT_REJECTED, E.IMPORT_INCOMPLETE):
        job = moved(make_job(), E.IMPORT_SUBMITTED, outcome)
        assert job.state in TERMINAL_STATES
        assert allowed_events(job) == []


# --------------------------------------------------------------------------- the invoice follows
@pytest.mark.parametrize(
    ("events", "status"),
    [
        ((E.IMPORT_SUBMITTED, E.IMPORT_CONFIRMED), ImportStatus.IMPORTED),
        ((E.IMPORT_SUBMITTED, E.IMPORT_REJECTED), ImportStatus.FAILED),
        ((E.IMPORT_SUBMITTED, E.IMPORT_INCOMPLETE), ImportStatus.INCOMPLETE),
        ((E.IMPORT_SUBMITTED, E.IMPORT_OUTCOME_UNKNOWN, E.RECOVERY_FOUND), ImportStatus.IMPORTED),
        (
            (E.IMPORT_SUBMITTED, E.IMPORT_OUTCOME_UNKNOWN, E.RECOVERY_FOUND_INCOMPLETE),
            ImportStatus.INCOMPLETE,
        ),
    ],
)
def test_the_invoice_import_status_follows_the_job(
    events: tuple[JobEvent, ...], status: ImportStatus
) -> None:
    job = moved(make_job(), *events)
    assert job.invoice is not None
    assert job.invoice.approval_and_import.import_status is status
    assert job.invoice.approval_and_import.import_attempts == job.import_attempts


def test_recovery_keeps_the_submitted_status() -> None:
    job = moved(make_job(), E.IMPORT_SUBMITTED, E.IMPORT_OUTCOME_UNKNOWN)
    assert job.invoice is not None
    assert job.invoice.approval_and_import.import_status is ImportStatus.SUBMITTED


def test_apply_event_returns_a_new_job() -> None:
    job = make_job()
    after = apply_event(job, E.IMPORT_SUBMITTED, now=LATER)
    assert job.state is S.APPROVED
    assert job.import_attempts == 0
    assert after is not job
