"""A state change and its audit event are saved together (task #15, part 1)."""

from __future__ import annotations

import pytest

from ap_core.audit import SYSTEM_ACTOR, AuditEventType
from ap_core.enums import JobState
from ap_core.errors import ConcurrencyConflict, IllegalTransition
from ap_orchestrator.persist import advance, audit_event, record
from ap_orchestrator.workflow import JobEvent

from .fakes import FakeClock, FakeJobStore, make_job

pytestmark = pytest.mark.anyio


async def test_advance_saves_the_moved_job_and_its_audit_event() -> None:
    jobs, clock = FakeJobStore(), FakeClock()
    job = await jobs.create(make_job())

    saved = await advance(
        jobs,
        clock,
        job,
        JobEvent.IMPORT_SUBMITTED,
        actor=SYSTEM_ACTOR,
        audit=AuditEventType.IMPORT_SUBMITTED,
        payload={"attempt": 1},
        correlation_id="cid-1",
    )

    assert saved.state is JobState.IMPORTING
    assert saved.version == job.version + 1
    assert (await jobs.get(job.job_id)) == saved
    [event] = await jobs.audit.list_for_job(job.job_id)
    assert event.event_type is AuditEventType.IMPORT_SUBMITTED
    assert (event.from_state, event.to_state) == (JobState.APPROVED, JobState.IMPORTING)
    assert event.payload == {"attempt": 1}
    assert event.correlation_id == "cid-1"
    assert event.actor == SYSTEM_ACTOR


async def test_advance_keeps_the_audit_order_and_applies_the_update() -> None:
    jobs, clock = FakeJobStore(), FakeClock()
    job = await jobs.create(make_job())
    before = audit_event(job, AuditEventType.DUPLICATE_PRECHECKED, actor=SYSTEM_ACTOR)
    after = audit_event(job, AuditEventType.GROUP_UNLOCKED, actor=SYSTEM_ACTOR)

    saved = await advance(
        jobs,
        clock,
        job,
        JobEvent.IMPORT_SUBMITTED,
        actor=SYSTEM_ACTOR,
        audit=AuditEventType.IMPORT_SUBMITTED,
        update={"last_error": "note"},
        extra_events=[before],
        after_events=[after],
    )

    assert saved.last_error == "note"
    types = [e.event_type for e in await jobs.audit.list_for_job(job.job_id)]
    assert types == [
        AuditEventType.DUPLICATE_PRECHECKED,
        AuditEventType.IMPORT_SUBMITTED,
        AuditEventType.GROUP_UNLOCKED,
    ]
    assert await jobs.audit.verify_chain()


async def test_a_refused_transition_saves_nothing() -> None:
    jobs, clock = FakeJobStore(), FakeClock()
    job = await jobs.create(make_job())
    with pytest.raises(IllegalTransition):
        await advance(
            jobs,
            clock,
            job,
            JobEvent.IMPORT_CONFIRMED,
            actor=SYSTEM_ACTOR,
            audit=AuditEventType.IMPORT_CONFIRMED,
        )
    assert (await jobs.get(job.job_id)) == job
    assert await jobs.audit.list_for_job(job.job_id) == []


async def test_a_stale_job_is_refused_and_nothing_is_audited() -> None:
    jobs, clock = FakeJobStore(), FakeClock()
    job = await jobs.create(make_job())
    await record(jobs, clock, job, actor=SYSTEM_ACTOR, audit=AuditEventType.GROUP_OPENED)

    with pytest.raises(ConcurrencyConflict):  # ``job`` is the old version
        await advance(
            jobs,
            clock,
            job,
            JobEvent.IMPORT_SUBMITTED,
            actor=SYSTEM_ACTOR,
            audit=AuditEventType.IMPORT_SUBMITTED,
        )
    types = [e.event_type for e in await jobs.audit.list_for_job(job.job_id)]
    assert types == [AuditEventType.GROUP_OPENED]


async def test_record_saves_data_and_an_event_without_changing_the_state() -> None:
    jobs, clock = FakeJobStore(), FakeClock()
    job = await jobs.create(make_job(state=JobState.IMPORTING, import_attempts=1))

    saved = await record(
        jobs,
        clock,
        job,
        actor=SYSTEM_ACTOR,
        audit=AuditEventType.GROUP_OPENED,
        payload={"batch_id": "AP20261216"},
        update={"open_batch_id": "AP20261216"},
    )

    assert saved.state is JobState.IMPORTING
    assert saved.open_batch_id == "AP20261216"
    assert saved.version == job.version + 1
    [event] = await jobs.audit.list_for_job(job.job_id)
    assert (event.from_state, event.to_state) == (JobState.IMPORTING, JobState.IMPORTING)
    assert event.payload == {"batch_id": "AP20261216"}
