"""Audit trail vocabulary.

Every workflow step writes exactly one append-only event, in the same transaction as the job
update. Events are never updated or deleted. The store chains events by hash so tampering is
detectable. Copied from recon-assistant's ``recon_core.audit`` and adapted to AP invoices.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from ap_core.enums import JobState


class Actor(BaseModel):
    """Who did something: the SYSTEM or a user."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["SYSTEM", "USER"]
    id: str
    display_name: str | None = None


SYSTEM_ACTOR = Actor(kind="SYSTEM", id="system", display_name="AP Assistant")


class AuditEventType(StrEnum):
    JOB_CREATED = "JOB_CREATED"
    FILE_STORED = "FILE_STORED"
    EXTRACTION_COMPLETED = "EXTRACTION_COMPLETED"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    VALIDATION_COMPLETED = "VALIDATION_COMPLETED"
    FIELD_CORRECTED = "FIELD_CORRECTED"
    ERP_CHOICES_RESOLVED = "ERP_CHOICES_RESOLVED"  # supplier, group, GL / receipts, tax codes
    INVOICE_APPROVED = "INVOICE_APPROVED"
    INVOICE_REJECTED = "INVOICE_REJECTED"
    IMPORT_SUBMITTED = "IMPORT_SUBMITTED"  # written BEFORE the first ERP call
    DUPLICATE_PRECHECKED = "DUPLICATE_PRECHECKED"  # payload: found (bool)
    GROUP_OPENED = "GROUP_OPENED"  # payload: batch_id (crash recovery unlocks it)
    IMPORT_CONFIRMED = "IMPORT_CONFIRMED"
    IMPORT_OUTCOME_UNKNOWN = "IMPORT_OUTCOME_UNKNOWN"
    RECOVERY_CHECKED = "RECOVERY_CHECKED"  # payload: found, balanced
    IMPORT_RETRIED = "IMPORT_RETRIED"
    IMPORT_INCOMPLETE = "IMPORT_INCOMPLETE"  # payload: batch_id, invoice_number
    IMPORT_FAILED = "IMPORT_FAILED"
    ATTACHMENT_ADDED = "ATTACHMENT_ADDED"
    ATTACHMENT_FAILED = "ATTACHMENT_FAILED"  # a warning; the invoice stays imported
    GROUP_UNLOCKED = "GROUP_UNLOCKED"
    GROUP_UNLOCK_FAILED = "GROUP_UNLOCK_FAILED"  # a warning plus an alert
    STATE_CHANGED = "STATE_CHANGED"


class NewAuditEvent(BaseModel):
    """What callers submit. The store assigns sequence, timestamp and hashes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: UUID
    event_type: AuditEventType
    actor: Actor
    from_state: JobState | None = None
    to_state: JobState | None = None
    correlation_id: str | None = None
    payload: dict[str, JsonValue] = Field(default_factory=dict)


class AuditEvent(NewAuditEvent):
    """A stored, immutable event."""

    event_id: UUID
    sequence: int = Field(ge=1, description="Global, gap-free order of events.")
    timestamp_utc: datetime
    prev_hash: str | None = Field(description="Hash of the previous event; None for the first.")
    hash: str = Field(description="sha256(prev_hash + canonical JSON of this event).")
