"""The fakes behave like the real ERP, job store and audit log on every path the safe import
(#15) relies on. Task #7."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest

from ap_core.audit import SYSTEM_ACTOR, AuditEventType, NewAuditEvent
from ap_core.enums import BillingMode, InvoiceType, JobState
from ap_core.errors import (
    ConcurrencyConflict,
    ErpAmbiguousError,
    ErpConfigurationError,
    ErpPartialWriteError,
    ErpRejectedError,
    ImportInFlight,
    NotFoundError,
)
from ap_core.jobs import Job
from ap_core.ports import AuditLog, Clock, ErpAdapter, JobStore

from .fakes import (
    API_USER,
    OTHER_USER,
    FakeAuditLog,
    FakeClock,
    FakeErpAdapter,
    FakeJobStore,
    ImportOutcome,
    make_invoice,
)

pytestmark = pytest.mark.anyio

KEY = ("LB", "1", "INV-2026-0884")


def test_fakes_implement_the_ports() -> None:
    # Static check too: mypy/pyright reject these assignments if a signature drifts.
    erp: ErpAdapter = FakeErpAdapter()
    store: JobStore = FakeJobStore()
    audit: AuditLog = FakeAuditLog()
    clock: Clock = FakeClock()
    assert isinstance(erp, ErpAdapter)
    assert isinstance(store, JobStore)
    assert isinstance(audit, AuditLog)
    assert isinstance(clock, Clock)


async def _open_and_import(erp: FakeErpAdapter) -> None:
    invoice = make_invoice()
    await erp.create_or_open_batch("LB", invoice.erp_resolution.batch_id or "", date(2026, 12, 16))
    await erp.import_ap_invoice(invoice, correlation_id="c1")


# --------------------------------------------------------------------------- ERP: happy path
@pytest.mark.parametrize(
    ("billing_mode", "with_tax", "expected"),
    [
        (BillingMode.NON_PO, False, InvoiceType.NON_PO),
        (BillingMode.NON_PO, True, InvoiceType.NON_PO_TAX),
        (BillingMode.PO_RECEIPT, False, InvoiceType.PO),
        (BillingMode.PO_RECEIPT, True, InvoiceType.PO),
    ],
)
async def test_ok_import_saves_a_balanced_invoice(
    billing_mode: BillingMode, with_tax: bool, expected: InvoiceType
) -> None:
    erp = FakeErpAdapter()
    invoice = make_invoice(billing_mode=billing_mode, with_tax=with_tax)
    batch = await erp.create_or_open_batch("LB", "AP20261216", date(2026, 12, 16))
    assert batch.locked_by == API_USER

    result = await erp.import_ap_invoice(invoice, correlation_id="c1")

    assert result.invoice_type is expected
    found = await erp.find_duplicate_invoice(*KEY)
    assert found is not None
    assert found.balanced
    assert not found.posted
    await erp.release_batch("LB", "AP20261216")
    assert erp.locked_by("AP20261216") is None
    assert erp.call_names() == [
        "create_or_open_batch",
        "import_ap_invoice",
        "find_duplicate_invoice",
        "release_batch",
    ]


async def test_import_needs_the_group_open() -> None:
    erp = FakeErpAdapter()
    with pytest.raises(ErpRejectedError, match="not open"):
        await erp.import_ap_invoice(make_invoice(), correlation_id="c1")


async def test_a_group_someone_else_has_open_is_refused() -> None:
    erp = FakeErpAdapter()
    erp.lock_batch("AP20261216", OTHER_USER)
    with pytest.raises(ErpRejectedError) as caught:
        await erp.create_or_open_batch("LB", "AP20261216", date(2026, 12, 16))
    assert OTHER_USER in caught.value.user_message


async def test_epicor_refuses_a_duplicate_invoice_number() -> None:
    erp = FakeErpAdapter()
    erp.add_invoice(*KEY)
    with pytest.raises(ErpRejectedError, match="duplicate"):
        await _open_and_import(erp)


# --------------------------------------------------------------------------- ERP: failure paths
async def test_reject_saves_nothing() -> None:
    erp = FakeErpAdapter(ImportOutcome.REJECT)
    with pytest.raises(ErpRejectedError):
        await _open_and_import(erp)
    assert await erp.find_duplicate_invoice(*KEY) is None


async def test_config_reject_is_a_configuration_error() -> None:
    erp = FakeErpAdapter(ImportOutcome.CONFIG_REJECT)
    with pytest.raises(ErpConfigurationError) as caught:
        await _open_and_import(erp)
    assert caught.value.http_status == 403


async def test_partial_write_leaves_an_unbalanced_invoice() -> None:
    erp = FakeErpAdapter(ImportOutcome.PARTIAL)
    with pytest.raises(ErpPartialWriteError) as caught:
        await _open_and_import(erp)
    assert caught.value.group_id == "AP20261216"
    found = await erp.find_duplicate_invoice(*KEY)
    assert found is not None
    assert not found.balanced


async def test_timeout_but_imported_is_found_balanced_by_recovery() -> None:
    erp = FakeErpAdapter(ImportOutcome.TIMEOUT_BUT_IMPORTED)
    with pytest.raises(ErpAmbiguousError):
        await _open_and_import(erp)
    found = await erp.find_duplicate_invoice(*KEY)
    assert found is not None
    assert found.balanced


async def test_timeout_partial_is_found_unbalanced_by_recovery() -> None:
    erp = FakeErpAdapter(ImportOutcome.TIMEOUT_PARTIAL)
    with pytest.raises(ErpAmbiguousError):
        await _open_and_import(erp)
    found = await erp.find_duplicate_invoice(*KEY)
    assert found is not None
    assert not found.balanced


async def test_timeout_then_ok_saves_on_the_retry_only() -> None:
    erp = FakeErpAdapter(ImportOutcome.TIMEOUT_THEN_OK)
    invoice = make_invoice()
    await erp.create_or_open_batch("LB", "AP20261216", date(2026, 12, 16))
    with pytest.raises(ErpAmbiguousError):
        await erp.import_ap_invoice(invoice, correlation_id="c1")
    assert await erp.find_duplicate_invoice(*KEY) is None
    result = await erp.import_ap_invoice(invoice, correlation_id="c1")
    assert result.invoice_number == "INV-2026-0884"


@pytest.mark.parametrize("outcome", [ImportOutcome.ALWAYS_TIMEOUT, ImportOutcome.CRASH_AFTER_SEND])
async def test_unknown_outcomes_save_nothing(outcome: ImportOutcome) -> None:
    erp = FakeErpAdapter(outcome)
    with pytest.raises((ErpAmbiguousError, RuntimeError)):
        await _open_and_import(erp)
    assert await erp.find_duplicate_invoice(*KEY) is None


async def test_attach_and_unlock_can_be_made_to_fail() -> None:
    erp = FakeErpAdapter(attach_fails=True, unlock_fails=True)
    with pytest.raises(ErpConfigurationError):
        await erp.attach_invoice_document("LB", "1", "INV-1", "APINV", "INV-1.pdf", b"%PDF")
    with pytest.raises(ErpAmbiguousError):
        await erp.release_batch("LB", "AP20261215")


async def test_stale_unlock_never_frees_a_persons_group() -> None:
    erp = FakeErpAdapter()
    await erp.create_or_open_batch("LB", "AP20261216", date(2026, 12, 16))
    erp.lock_batch("AP20261215", OTHER_USER)

    await erp.unlock_stale_groups("LB", ["AP20261216", "AP20261215"])

    assert erp.locked_by("AP20261216") is None
    assert erp.locked_by("AP20261215") == OTHER_USER


async def test_lookups() -> None:
    erp = FakeErpAdapter()
    assert [v.vendor_code for v in await erp.search_vendors("LB", tax_id="100000000000003")] == [
        "SUP00001"
    ]
    assert len(await erp.search_vendors("LB", name_query="supplier")) == 2
    erp.lock_batch("AP20261215")
    assert await erp.list_open_batches("LB") == []
    assert [r.pack_slip for r in await erp.list_uninvoiced_receipts("LB", "1", "10")] == ["10-2"]
    assert [t.tax_code for t in await erp.list_tax_codes("LB")] == ["20", "ZR"]

    failing = FakeErpAdapter(lookup_fails=True)
    with pytest.raises(ErpAmbiguousError):
        await failing.find_duplicate_invoice(*KEY)


# --------------------------------------------------------------------------- job store + audit
def _job(clock: FakeClock) -> Job:
    return Job(
        job_id=uuid4(),
        company="LB",
        state=JobState.APPROVED,
        invoice=make_invoice(),
        created_by="tester",
        created_at_utc=clock.now(),
        updated_at_utc=clock.now(),
    )


def _event(job: Job, event_type: AuditEventType) -> NewAuditEvent:
    return NewAuditEvent(job_id=job.job_id, event_type=event_type, actor=SYSTEM_ACTOR)


async def test_job_store_saves_with_optimistic_locking_and_audits_together() -> None:
    clock = FakeClock()
    store = FakeJobStore(FakeAuditLog(clock))
    new = _job(clock)
    job = await store.create(new, events=[_event(new, AuditEventType.JOB_CREATED)])

    saved = await store.save(
        job.model_copy(update={"state": JobState.IMPORTING}),
        expected_version=1,
        events=[_event(job, AuditEventType.IMPORT_SUBMITTED)],
    )

    assert saved.version == 2
    assert [j.job_id for j in await store.list_in_states([JobState.IMPORTING])] == [job.job_id]
    assert [e.event_type for e in await store.audit.list_for_job(job.job_id)] == [
        AuditEventType.JOB_CREATED,
        AuditEventType.IMPORT_SUBMITTED,
    ]
    with pytest.raises(ConcurrencyConflict):
        await store.save(job, expected_version=1)
    with pytest.raises(NotFoundError):
        await store.get(uuid4())


async def test_inflight_lock_blocks_a_second_job_only() -> None:
    store = FakeJobStore()
    first, second = uuid4(), uuid4()

    await store.acquire_inflight(*KEY, job_id=first)
    await store.acquire_inflight(*KEY, job_id=first)  # the same job again: a retry or restart
    with pytest.raises(ImportInFlight):
        await store.acquire_inflight(*KEY, job_id=second)

    await store.release_inflight(*KEY, job_id=second)  # not the holder: nothing happens
    await store.release_inflight(*KEY, job_id=first)
    await store.acquire_inflight(*KEY, job_id=second)


async def test_audit_log_is_hash_chained_and_detects_tampering() -> None:
    clock = FakeClock()
    audit = FakeAuditLog(clock)
    job = _job(clock)
    for event_type in (AuditEventType.IMPORT_SUBMITTED, AuditEventType.GROUP_OPENED):
        clock.advance(seconds=1)
        await audit.append(_event(job, event_type))

    assert [e.sequence for e in audit.events] == [1, 2]
    assert audit.events[1].prev_hash == audit.events[0].hash
    assert await audit.verify_chain()

    audit.events[0] = audit.events[0].model_copy(update={"payload": {"edited": True}})
    assert not await audit.verify_chain()
