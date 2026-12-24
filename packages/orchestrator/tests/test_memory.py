"""The dev API's in-memory job store, audit log and clock (task #21)."""

from __future__ import annotations

from datetime import UTC

import pytest

from ap_core.audit import SYSTEM_ACTOR, AuditEventType, NewAuditEvent
from ap_core.enums import JobState
from ap_core.errors import ConcurrencyConflict, ImportInFlight, NotFoundError
from ap_core.ports import AuditLog, Clock, JobStore
from ap_orchestrator.adapters import ErpAdapterRegistry
from ap_orchestrator.memory import MemoryAuditLog, MemoryJobStore, SystemClock

from .fakes import make_job

pytestmark = pytest.mark.anyio


def event(job_id: object, kind: AuditEventType = AuditEventType.JOB_CREATED) -> NewAuditEvent:
    return NewAuditEvent(job_id=job_id, event_type=kind, actor=SYSTEM_ACTOR)  # type: ignore[arg-type]


async def test_they_match_the_ports() -> None:
    assert isinstance(SystemClock(), Clock)
    assert isinstance(MemoryAuditLog(), AuditLog)
    assert isinstance(MemoryJobStore(), JobStore)


async def test_the_system_clock_is_utc() -> None:
    assert SystemClock().now().tzinfo is UTC


async def test_a_job_and_its_events_are_saved_together() -> None:
    store = MemoryJobStore()
    job = make_job()
    await store.create(job, events=[event(job.job_id)])
    saved = await store.save(
        job.model_copy(update={"state": JobState.IMPORTING}),
        expected_version=1,
        events=[event(job.job_id, AuditEventType.IMPORT_SUBMITTED)],
    )
    assert saved.version == 2
    assert (await store.get(job.job_id)).state is JobState.IMPORTING
    assert [e.event_type for e in await store.audit.list_for_job(job.job_id)] == [
        AuditEventType.JOB_CREATED,
        AuditEventType.IMPORT_SUBMITTED,
    ]


async def test_a_stale_version_is_refused_and_writes_no_event() -> None:
    store = MemoryJobStore()
    job = await store.create(make_job())
    with pytest.raises(ConcurrencyConflict):
        await store.save(job, expected_version=5, events=[event(job.job_id)])
    assert store.audit.events == []


async def test_a_job_is_created_once() -> None:
    store = MemoryJobStore()
    job = await store.create(make_job())
    with pytest.raises(ConcurrencyConflict):
        await store.create(job)


async def test_an_unknown_job_is_not_found() -> None:
    with pytest.raises(NotFoundError):
        await MemoryJobStore().get(make_job().job_id)


async def test_the_inflight_lock_belongs_to_one_job() -> None:
    store = MemoryJobStore()
    first, second = make_job(), make_job()
    key = ("LB", "1", "INV-1")
    await store.acquire_inflight(*key, job_id=first.job_id)
    await store.acquire_inflight(*key, job_id=first.job_id)  # again: fine
    with pytest.raises(ImportInFlight):
        await store.acquire_inflight(*key, job_id=second.job_id)
    await store.release_inflight(*key, job_id=second.job_id)  # not its lock: no effect
    with pytest.raises(ImportInFlight):
        await store.acquire_inflight(*key, job_id=second.job_id)
    await store.release_inflight(*key, job_id=first.job_id)
    await store.acquire_inflight(*key, job_id=second.job_id)


async def test_the_audit_chain_detects_a_change() -> None:
    log = MemoryAuditLog()
    job = make_job()
    for kind in (AuditEventType.JOB_CREATED, AuditEventType.IMPORT_SUBMITTED):
        await log.append(event(job.job_id, kind))
    assert await log.verify_chain()
    assert log.events[1].prev_hash == log.events[0].hash
    log.events[0] = log.events[0].model_copy(update={"payload": {"changed": True}})
    assert not await log.verify_chain()


async def test_the_registry_refuses_a_second_adapter_for_one_erp() -> None:
    from .fakes import FakeErpAdapter

    registry = ErpAdapterRegistry()
    registry.register(FakeErpAdapter())
    with pytest.raises(ValueError, match="already registered"):
        registry.register(FakeErpAdapter())
