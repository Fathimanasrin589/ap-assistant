"""The safe import (task #15, part 2) against the fake ERP, on every path of
docs/STATE_MACHINE.md: confirmed, refused, half written, unknown outcome, retry, restart."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from ap_core.audit import SYSTEM_ACTOR, AuditEventType
from ap_core.enums import BillingMode, ImportStatus, JobState
from ap_core.errors import IllegalTransition, ImportInFlight
from ap_core.jobs import Job
from ap_orchestrator.use_cases.importing import (
    InvoiceDocument,
    recover_interrupted_imports,
    run_safe_import,
)

from .fakes import (
    API_USER,
    OTHER_USER,
    FakeClock,
    FakeErpAdapter,
    FakeJobStore,
    ImportOutcome,
    make_job,
)

pytestmark = pytest.mark.anyio

A = AuditEventType
PDF = InvoiceDocument(file_name="INV-2026-0884.pdf", content=b"%PDF-1.7 synthetic")
KEY = ("LB", "1", "INV-2026-0884")
GROUP = "AP20261216"


async def start(erp: FakeErpAdapter, job: Job | None = None) -> tuple[FakeJobStore, Job]:
    jobs = FakeJobStore()
    return jobs, await jobs.create(job or make_job())


async def run(
    erp: FakeErpAdapter, jobs: FakeJobStore, job: Job, document: InvoiceDocument | None = PDF
) -> Job:
    return await run_safe_import(
        job,
        erp=erp,
        jobs=jobs,
        clock=FakeClock(),
        actor=SYSTEM_ACTOR,
        correlation_id="cid-test",
        document=document,
    )


async def audit_types(jobs: FakeJobStore, job: Job) -> list[AuditEventType]:
    return [e.event_type for e in await jobs.audit.list_for_job(job.job_id)]


def import_calls(erp: FakeErpAdapter) -> int:
    return erp.call_names().count("import_ap_invoice")


# --------------------------------------------------------------------------- happy paths
async def test_an_approved_invoice_is_imported_attached_and_the_group_unlocked() -> None:
    erp = FakeErpAdapter()
    jobs, job = await start(erp)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORTED
    assert erp.call_names() == [
        "find_duplicate_invoice",
        "create_or_open_batch",
        "import_ap_invoice",
        "attach_invoice_document",
        "release_batch",
    ]
    assert await audit_types(jobs, job) == [
        A.IMPORT_SUBMITTED,
        A.DUPLICATE_PRECHECKED,
        A.GROUP_OPENED,
        A.ATTACHMENT_ADDED,
        A.GROUP_UNLOCKED,
        A.IMPORT_CONFIRMED,
    ]
    assert erp.locked_by(GROUP) is None
    assert done.open_batch_id is None
    assert done.last_error is None
    assert done.warnings == []
    assert jobs.inflight == {}
    assert await jobs.audit.verify_chain()

    assert done.invoice is not None
    result = done.invoice.approval_and_import
    assert result.import_status is ImportStatus.IMPORTED
    assert result.import_attempts == 1
    assert result.erp_batch_ref == GROUP
    assert result.erp_invoice_ref == "FAKE-000001"
    assert result.attachment_uploaded is True
    assert result.erp_correlation_id == "cid-test"


@pytest.mark.parametrize(
    ("billing_mode", "with_tax", "kind"),
    [
        (BillingMode.NON_PO, False, "NON_PO"),
        (BillingMode.NON_PO, True, "NON_PO_TAX"),
        (BillingMode.PO_RECEIPT, False, "PO"),
        (BillingMode.PO_RECEIPT, True, "PO"),
    ],
)
async def test_every_import_type_is_imported(
    billing_mode: BillingMode, with_tax: bool, kind: str
) -> None:
    erp = FakeErpAdapter()
    jobs, job = await start(erp, make_job(billing_mode=billing_mode, with_tax=with_tax))
    done = await run(erp, jobs, job)
    assert done.state is JobState.IMPORTED
    [confirmed] = [
        e for e in await jobs.audit.list_for_job(job.job_id) if e.event_type is A.IMPORT_CONFIRMED
    ]
    assert confirmed.payload["invoice_type"] == kind


async def test_import_submitted_is_audited_before_the_first_erp_call() -> None:
    erp = FakeErpAdapter()
    jobs, job = await start(erp)
    seen: list[list[AuditEventType]] = []
    real_lookup = erp.find_duplicate_invoice

    async def spy(*args: Any) -> Any:
        seen.append(await audit_types(jobs, job))
        return await real_lookup(*args)

    erp.find_duplicate_invoice = spy  # type: ignore[method-assign]
    await run(erp, jobs, job)
    assert seen[0] == [A.IMPORT_SUBMITTED]


async def test_without_a_pdf_nothing_is_attached() -> None:
    erp = FakeErpAdapter()
    jobs, job = await start(erp)
    done = await run(erp, jobs, job, document=None)
    assert done.state is JobState.IMPORTED
    assert "attach_invoice_document" not in erp.call_names()
    assert done.invoice is not None
    assert done.invoice.approval_and_import.attachment_uploaded is None


# --------------------------------------------------------------------------- refused before writing
async def test_an_unsupported_invoice_never_reaches_the_erp() -> None:
    erp = FakeErpAdapter()
    base = make_job()
    assert base.invoice is not None
    header = base.invoice.invoice_header.model_copy(update={"discount_amount": Decimal("10.00")})
    job = base.model_copy(
        update={"invoice": base.invoice.model_copy(update={"invoice_header": header})}
    )
    jobs, job = await start(erp, job)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORT_FAILED
    assert erp.calls == []
    assert done.last_error is not None
    assert "discount" in done.last_error
    assert await audit_types(jobs, job) == [A.IMPORT_SUBMITTED, A.IMPORT_FAILED]
    assert jobs.inflight == {}


async def test_a_duplicate_in_the_erp_stops_the_import_without_writing() -> None:
    erp = FakeErpAdapter()
    erp.add_invoice(*KEY, batch_id="AP20261215")
    jobs, job = await start(erp)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORT_FAILED
    assert erp.call_names() == ["find_duplicate_invoice"]
    assert done.last_error is not None
    assert "already exists" in done.last_error
    assert "AP20261215" in done.last_error
    events = await jobs.audit.list_for_job(job.job_id)
    assert events[1].event_type is A.DUPLICATE_PRECHECKED
    assert events[1].payload == {"found": True}


async def test_a_failed_duplicate_check_writes_nothing() -> None:
    erp = FakeErpAdapter(lookup_fails=True)
    jobs, job = await start(erp)
    done = await run(erp, jobs, job)
    assert done.state is JobState.IMPORT_FAILED
    assert erp.call_names() == ["find_duplicate_invoice"]
    assert done.last_error is not None
    assert "nothing was written" in done.last_error


async def test_a_group_locked_by_someone_else_is_refused_and_never_unlocked() -> None:
    erp = FakeErpAdapter()
    erp.lock_batch(GROUP, OTHER_USER)
    jobs, job = await start(erp)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORT_FAILED
    assert erp.call_names() == ["find_duplicate_invoice", "create_or_open_batch"]
    assert erp.locked_by(GROUP) == OTHER_USER
    assert done.last_error is not None
    assert OTHER_USER in done.last_error


# --------------------------------------------------------------------------- refused while writing
@pytest.mark.parametrize("outcome", [ImportOutcome.REJECT, ImportOutcome.CONFIG_REJECT])
async def test_a_definite_refusal_fails_once_and_still_unlocks(outcome: ImportOutcome) -> None:
    erp = FakeErpAdapter(outcome)
    jobs, job = await start(erp)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORT_FAILED
    assert import_calls(erp) == 1  # never retried
    assert erp.call_names()[-1] == "release_batch"
    assert erp.locked_by(GROUP) is None
    assert "attach_invoice_document" not in erp.call_names()
    assert done.invoice is not None
    assert done.invoice.approval_and_import.import_status is ImportStatus.FAILED


async def test_a_half_written_invoice_is_incomplete_never_retried_and_unlocked() -> None:
    erp = FakeErpAdapter(ImportOutcome.PARTIAL)
    jobs, job = await start(erp)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORT_INCOMPLETE
    assert import_calls(erp) == 1
    assert erp.locked_by(GROUP) is None
    assert done.last_error is not None
    assert GROUP in done.last_error
    assert "INV-2026-0884" in done.last_error
    assert A.IMPORT_INCOMPLETE in await audit_types(jobs, job)
    assert jobs.inflight == {}


# --------------------------------------------------------------------------- unknown outcome
async def test_timeout_but_imported_is_found_and_never_written_twice() -> None:
    erp = FakeErpAdapter(ImportOutcome.TIMEOUT_BUT_IMPORTED)
    jobs, job = await start(erp)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORTED
    assert import_calls(erp) == 1
    assert done.import_attempts == 1
    types = await audit_types(jobs, job)
    assert types[-3:] == [A.IMPORT_OUTCOME_UNKNOWN, A.RECOVERY_CHECKED, A.IMPORT_CONFIRMED]
    assert done.warnings
    assert "PDF was not attached" in done.warnings[0]
    assert done.invoice is not None
    assert done.invoice.approval_and_import.erp_invoice_ref == "FAKE-000001"


async def test_timeout_and_half_written_is_found_incomplete() -> None:
    erp = FakeErpAdapter(ImportOutcome.TIMEOUT_PARTIAL)
    jobs, job = await start(erp)
    done = await run(erp, jobs, job)
    assert done.state is JobState.IMPORT_INCOMPLETE
    assert import_calls(erp) == 1
    assert done.last_error is not None
    assert "not complete" in done.last_error


async def test_timeout_and_not_found_is_retried_once_in_the_same_group() -> None:
    erp = FakeErpAdapter(ImportOutcome.TIMEOUT_THEN_OK)
    jobs, job = await start(erp)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORTED
    assert done.import_attempts == 2
    assert import_calls(erp) == 2
    groups = [c[2] for c in erp.calls if c[0] == "create_or_open_batch"]
    assert groups == [GROUP, GROUP]
    assert erp.call_names().count("release_batch") == 2
    assert erp.locked_by(GROUP) is None
    assert A.IMPORT_RETRIED in await audit_types(jobs, job)
    assert done.invoice is not None
    assert done.invoice.approval_and_import.import_status is ImportStatus.IMPORTED


@pytest.mark.parametrize("outcome", [ImportOutcome.ALWAYS_TIMEOUT, ImportOutcome.CRASH_AFTER_SEND])
async def test_never_found_fails_after_exactly_one_retry(outcome: ImportOutcome) -> None:
    erp = FakeErpAdapter(outcome)
    jobs, job = await start(erp)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORT_FAILED
    assert done.import_attempts == 2
    assert import_calls(erp) == 2
    assert erp.locked_by(GROUP) is None
    assert done.last_error is not None
    assert "not found in Epicor after the retry" in done.last_error
    assert jobs.inflight == {}
    assert await jobs.audit.verify_chain()


async def test_a_failed_recovery_lookup_waits_and_keeps_the_lock() -> None:
    erp = FakeErpAdapter(ImportOutcome.ALWAYS_TIMEOUT)
    real_import = erp.import_ap_invoice

    async def import_then_lose_epicor(*args: Any, **kwargs: Any) -> Any:
        erp.lookup_fails = True  # Epicor goes away after the write was sent
        return await real_import(*args, **kwargs)

    erp.import_ap_invoice = import_then_lose_epicor  # type: ignore[method-assign]
    jobs, job = await start(erp)

    done = await run(erp, jobs, job)

    assert done.state is JobState.IMPORT_RECOVERY
    assert import_calls(erp) == 1  # nothing resent while the outcome is unknown
    assert done.last_error is not None
    assert "don't enter it by hand" in done.last_error
    assert jobs.inflight == {KEY: job.job_id}  # nobody else can import it meanwhile
    assert (await audit_types(jobs, job))[-1] is A.RECOVERY_CHECKED


# --------------------------------------------------------------------------- warnings only
async def test_an_attachment_failure_is_only_a_warning() -> None:
    erp = FakeErpAdapter(attach_fails=True)
    jobs, job = await start(erp)
    done = await run(erp, jobs, job)
    assert done.state is JobState.IMPORTED
    assert done.invoice is not None
    assert done.invoice.approval_and_import.attachment_uploaded is False
    assert any("PDF was not attached" in w for w in done.warnings)
    assert A.ATTACHMENT_FAILED in await audit_types(jobs, job)


async def test_an_unlock_failure_is_only_a_warning_and_kept_for_restart() -> None:
    erp = FakeErpAdapter(unlock_fails=True)
    jobs, job = await start(erp)
    done = await run(erp, jobs, job)
    assert done.state is JobState.IMPORTED
    assert done.open_batch_id == GROUP  # the startup recovery unlocks it
    assert any("could not be unlocked" in w for w in done.warnings)
    assert A.GROUP_UNLOCK_FAILED in await audit_types(jobs, job)


# --------------------------------------------------------------------------- guards
async def test_another_job_importing_the_same_invoice_blocks_this_one() -> None:
    erp = FakeErpAdapter()
    jobs, job = await start(erp)
    other = make_job()
    await jobs.acquire_inflight(*KEY, job_id=other.job_id)

    with pytest.raises(ImportInFlight):
        await run(erp, jobs, job)

    assert erp.calls == []
    assert (await jobs.get(job.job_id)).state is JobState.APPROVED
    assert await jobs.audit.list_for_job(job.job_id) == []


async def test_only_an_approved_job_is_imported() -> None:
    erp = FakeErpAdapter()
    jobs, job = await start(erp, make_job(state=JobState.IMPORTED, import_attempts=1))
    with pytest.raises(IllegalTransition):
        await run(erp, jobs, job)
    assert erp.calls == []


# --------------------------------------------------------------------------- startup recovery
async def recover(erp: FakeErpAdapter, jobs: FakeJobStore) -> list[Job]:
    return await recover_interrupted_imports(
        erp=erp, jobs=jobs, clock=FakeClock(), correlation_id="cid-startup"
    )


async def test_a_crash_after_the_write_is_found_at_startup_without_resending() -> None:
    erp = FakeErpAdapter()
    erp.add_invoice(*KEY, batch_id=GROUP)  # the write went through before the crash
    erp.lock_batch(GROUP, API_USER)
    crashed = make_job(state=JobState.IMPORTING, import_attempts=1).model_copy(
        update={"open_batch_id": GROUP}
    )
    jobs, job = await start(erp, crashed)

    [done] = await recover(erp, jobs)

    assert done.state is JobState.IMPORTED
    assert erp.call_names() == ["unlock_stale_groups", "find_duplicate_invoice"]
    assert erp.locked_by(GROUP) is None
    assert done.open_batch_id is None
    assert await audit_types(jobs, job) == [
        A.GROUP_UNLOCKED,
        A.IMPORT_OUTCOME_UNKNOWN,
        A.RECOVERY_CHECKED,
        A.IMPORT_CONFIRMED,
    ]


async def test_a_crash_before_the_write_is_retried_once_at_startup() -> None:
    erp = FakeErpAdapter()
    jobs, _ = await start(erp, make_job(state=JobState.IMPORTING, import_attempts=1))

    [done] = await recover(erp, jobs)

    assert done.state is JobState.IMPORTED
    assert done.import_attempts == 2
    assert import_calls(erp) == 1
    assert "find_duplicate_invoice" in erp.call_names()


async def test_startup_gives_up_when_the_retry_was_already_used() -> None:
    erp = FakeErpAdapter()
    jobs, _ = await start(erp, make_job(state=JobState.IMPORT_RECOVERY, import_attempts=2))
    [done] = await recover(erp, jobs)
    assert done.state is JobState.IMPORT_FAILED
    assert import_calls(erp) == 0


async def test_startup_never_unlocks_a_group_someone_else_holds() -> None:
    erp = FakeErpAdapter()
    erp.lock_batch(GROUP, OTHER_USER)
    finished = make_job(state=JobState.IMPORTED, import_attempts=1).model_copy(
        update={"open_batch_id": GROUP}
    )
    jobs, _ = await start(erp, finished)

    await recover(erp, jobs)

    assert erp.locked_by(GROUP) == OTHER_USER
    assert erp.call_names() == ["unlock_stale_groups"]


async def test_startup_leaves_finished_and_approved_jobs_alone() -> None:
    erp = FakeErpAdapter()
    jobs = FakeJobStore()
    await jobs.create(make_job())
    await jobs.create(make_job(state=JobState.IMPORTED, import_attempts=1))
    assert await recover(erp, jobs) == []
    assert erp.calls == []
