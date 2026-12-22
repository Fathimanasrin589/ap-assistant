from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from ap_core import CANONICAL_SCHEMA_VERSION
from ap_core.enums import TERMINAL_STATES, ImportStatus, JobState
from ap_core.errors import ErpPartialWriteError, ErpRejectedError
from ap_core.model import CanonicalAPInvoice, GlAllocation, InvoiceHeader
from ap_core.ports import AuditLog, Clock, ErpAdapter, JobStore
from ap_core.schema import stale_files

Factory = Callable[..., CanonicalAPInvoice]
REPO_ROOT = Path(__file__).resolve().parents[3]


def test_round_trip_keeps_decimals_exact(invoice_factory: Factory) -> None:
    invoice = invoice_factory()
    again = CanonicalAPInvoice.model_validate_json(invoice.model_dump_json())
    assert again == invoice
    assert again.invoice_header.total_amount == Decimal("1050.00")


def test_unknown_fields_are_a_contract_violation() -> None:
    with pytest.raises(ValidationError):
        InvoiceHeader.model_validate({"invoice_number": "1", "surprise": "x"})


def test_missing_values_stay_none_never_zero() -> None:
    header = InvoiceHeader()
    assert header.total_amount is None
    assert header.tax_amount is None


def test_resolved_amounts_are_unsigned() -> None:
    with pytest.raises(ValidationError):
        GlAllocation(gl_account="601090|80001|2005|LB", amount=Decimal("-1.00"))


def test_new_invoice_has_not_started_importing(invoice_factory: Factory) -> None:
    invoice = invoice_factory()
    assert invoice.approval_and_import.import_status is ImportStatus.NOT_STARTED
    assert invoice.schema_version == CANONICAL_SCHEMA_VERSION


def test_import_incomplete_is_terminal() -> None:
    assert JobState.IMPORT_INCOMPLETE in TERMINAL_STATES
    assert JobState.IMPORT_RECOVERY not in TERMINAL_STATES


def test_partial_write_is_a_rejection_with_the_group_and_number() -> None:
    error = ErpPartialWriteError("line 2 failed", group_id="AP20261216", invoice_number="INV-1")
    assert isinstance(error, ErpRejectedError)
    assert "AP20261216" in error.user_message
    assert "INV-1" in error.user_message


def test_ports_are_runtime_checkable_protocols() -> None:
    for port in (ErpAdapter, JobStore, AuditLog, Clock):
        assert getattr(port, "_is_runtime_protocol", False), port


def test_committed_schemas_are_up_to_date() -> None:
    assert stale_files(REPO_ROOT / "schemas") == [], "run `uv run ap-schema --write`"
