"""The job record. One job = one uploaded supplier invoice.

The Job is the source of truth for workflow counters. State transitions are owned by
``ap_orchestrator.workflow``.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ap_core.enums import JobState, TargetErp
from ap_core.model import CanonicalAPInvoice


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: UUID
    state: JobState = JobState.CREATED
    version: int = Field(default=1, ge=1, description="Optimistic-lock counter.")

    company: str
    target_erp: TargetErp = TargetErp.EPICOR

    invoice: CanonicalAPInvoice | None = None

    ai_attempts_count: int = Field(default=0, ge=0, le=1, description="At most one AI attempt.")
    import_attempts: int = Field(default=0, ge=0, le=2, description="One try plus one retry.")

    #: The group this job opened in the ERP, kept until it is unlocked (crash recovery).
    open_batch_id: str | None = None

    #: The last problem to show the user (import failure, incomplete invoice, warnings).
    last_error: str | None = None
    warnings: list[str] = Field(default_factory=list)

    created_by: str
    created_at_utc: datetime
    updated_at_utc: datetime
