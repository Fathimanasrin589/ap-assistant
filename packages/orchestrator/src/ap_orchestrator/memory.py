"""In-memory job store, audit log and the system clock, for the dev API (task #21).

Owner: Person A. Task #21 (feat/21-dev-api).

There is no database yet (the SQL job and audit store is a later milestone), so the dev API
keeps its jobs and audit events in memory: **everything is gone when the app stops**. The
behaviour is the real contract all the same:

- ``MemoryJobStore`` saves with optimistic locking, holds the in-flight lock per supplier and
  invoice number, and appends a job's audit events in the same step as the job write.
- ``MemoryAuditLog`` is append-only and hash-chained; ``verify_chain`` detects a change.
- ``SystemClock`` is the real, timezone-aware UTC clock.

The test fakes (``tests/fakes.py``) build on these classes, so the tests prove them too.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

from ap_core.audit import AuditEvent, NewAuditEvent
from ap_core.enums import JobState
from ap_core.errors import ConcurrencyConflict, ImportInFlight, NotFoundError
from ap_core.jobs import Job
from ap_core.ports import Clock

InvoiceKey = tuple[str, str, str]  # (company, vendor_internal_id, invoice_number)


class SystemClock:
    """The real clock: timezone-aware UTC."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class MemoryAuditLog:
    """Append-only, hash-chained audit log in memory."""

    def __init__(self, clock: Clock | None = None) -> None:
        self._clock: Clock = clock or SystemClock()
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


class MemoryJobStore:
    """Jobs with optimistic locking and the in-flight lock. A job's audit events are appended
    in the same step as the job write (the SQL store will do both in one transaction)."""

    def __init__(self, audit: MemoryAuditLog | None = None) -> None:
        self.audit = audit or MemoryAuditLog()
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
            raise NotFoundError(
                f"job {job_id} not found", user_message=f"Job {job_id} was not found."
            ) from None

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


__all__ = ["MemoryAuditLog", "MemoryJobStore", "SystemClock"]
