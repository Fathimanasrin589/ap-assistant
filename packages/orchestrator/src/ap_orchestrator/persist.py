"""The one helper every use case uses to move a job: transition + audit in one transaction.

Owner: Person A. Task #15. Copied from recon-assistant's ``persist``.

Every workflow step writes exactly one audit event, saved together with the job by
``JobStore.save``, so a state change and its audit record can never be separated.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import JsonValue

from ap_core.audit import Actor, AuditEventType, NewAuditEvent
from ap_core.jobs import Job
from ap_core.ports import Clock, JobStore
from ap_orchestrator.workflow import JobEvent, apply_event


def audit_event(
    job: Job,
    audit: AuditEventType,
    *,
    actor: Actor,
    payload: Mapping[str, JsonValue] | None = None,
    correlation_id: str | None = None,
) -> NewAuditEvent:
    """An audit event for a step that doesn't change the state (e.g. DUPLICATE_PRECHECKED)."""
    return NewAuditEvent(
        job_id=job.job_id,
        event_type=audit,
        actor=actor,
        from_state=job.state,
        to_state=job.state,
        correlation_id=correlation_id,
        payload=dict(payload or {}),
    )


async def advance(
    jobs: JobStore,
    clock: Clock,
    job: Job,
    event: JobEvent,
    *,
    actor: Actor,
    audit: AuditEventType,
    payload: Mapping[str, JsonValue] | None = None,
    update: Mapping[str, Any] | None = None,
    extra_events: Sequence[NewAuditEvent] = (),
    after_events: Sequence[NewAuditEvent] = (),
    correlation_id: str | None = None,
) -> Job:
    """Apply ``event`` (the only way to change state), then save the job and its audit events
    together.

    ``update`` holds data changes that belong to the same step (e.g. ``last_error``).
    ``extra_events`` are audited before the transition's own event, ``after_events`` after
    it. Guards see the job as passed in, so set guard inputs on ``job`` before calling.
    Raises ConcurrencyConflict when the job changed since it was read.
    """
    moved = apply_event(job, event, now=clock.now())
    if update:
        moved = moved.model_copy(update=dict(update))
    events = [
        *extra_events,
        NewAuditEvent(
            job_id=job.job_id,
            event_type=audit,
            actor=actor,
            from_state=job.state,
            to_state=moved.state,
            correlation_id=correlation_id,
            payload=dict(payload or {}),
        ),
        *after_events,
    ]
    return await jobs.save(moved, expected_version=job.version, events=events)


async def record(
    jobs: JobStore,
    clock: Clock,
    job: Job,
    *,
    actor: Actor,
    audit: AuditEventType,
    payload: Mapping[str, JsonValue] | None = None,
    update: Mapping[str, Any] | None = None,
    correlation_id: str | None = None,
) -> Job:
    """Save a step that is NOT a state change (e.g. GROUP_OPENED), with its audit event."""
    changed = job.model_copy(update={**dict(update or {}), "updated_at_utc": clock.now()})
    event = audit_event(job, audit, actor=actor, payload=payload, correlation_id=correlation_id)
    return await jobs.save(changed, expected_version=job.version, events=[event])
