"""Request and response models of the backend API (task #21). UI-neutral: no card layouts.

Owner: Person A. Task #21 (feat/21-dev-api).

The lookups answer with the ``ap_core.erp`` DTOs as they are. Secrets only ever travel
inward: ``ErpConnectionRequest`` takes them, no response carries them.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from ap_core.audit import AuditEvent
from ap_core.enums import InvoiceType, JobState
from ap_core.jobs import Job


class ErrorResponse(BaseModel):
    """Every error: a stable code and a message that is safe to show a finance user."""

    error: str
    message: str


class ErpConnectionRequest(BaseModel):
    """``PUT /erp/connection``: the Epicor connection, tested before it is kept."""

    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(
        min_length=1, description="https://{host}/{instance}, e.g. https://epicor.example/server"
    )
    company: str = Field(min_length=1, description="The Epicor company, e.g. LB")
    plant: str = Field(min_length=1, description="The site, e.g. MfgSys")
    username: str = Field(min_length=1)
    password: SecretStr = Field(description="Stored in Windows Credential Manager only")
    api_key: SecretStr = Field(description="Stored in Windows Credential Manager only")
    verify_tls: bool = True


class ErpConnectionStatus(BaseModel):
    """Is Epicor set up? Never holds a secret."""

    configured: bool
    base_url: str | None = None
    company: str | None = None
    plant: str | None = None
    username: str | None = None
    verify_tls: bool | None = None
    #: When the connection last answered a test call; None = saved but never tested OK.
    last_tested_at: datetime | None = None
    #: The companies the test call saw (PUT only).
    companies: list[str] = Field(default_factory=list)


class DevImportResult(BaseModel):
    """``POST /dev/import``: where the import ended. A refusal is a result, not an error."""

    job_id: UUID
    state: JobState
    #: None when the invoice is of a kind release 1 can't import (the message says why).
    invoice_type: InvoiceType | None
    batch_id: str | None = None
    erp_invoice_ref: str | None = None
    attachment_uploaded: bool | None = None
    #: Why it failed or is incomplete; None when it was imported.
    message: str | None = None
    warnings: list[str] = Field(default_factory=list)
    #: The audit events of this job, in order (the full ones: GET /dev/jobs/{job_id}).
    audit: list[str] = Field(default_factory=list)


class DevJobView(BaseModel):
    """``GET /dev/jobs/{job_id}``: the job and its audit trail."""

    job: Job
    audit: list[AuditEvent]


__all__ = [
    "DevImportResult",
    "DevJobView",
    "ErpConnectionRequest",
    "ErpConnectionStatus",
    "ErrorResponse",
]
