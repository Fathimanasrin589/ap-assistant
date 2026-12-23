"""The step 0 lookup answers (task #4) are complete, well-formed and free of secrets.

Owner: Person A. The lookups (#8) and the duplicate check (#13) replay these files.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "epicor" / "lookups"
EXPECTED = [
    "01_companies",
    "02_vendors_list",
    "03_vendor_by_id",
    "04_currencies",
    "05_groups",
    "06a_invoices_sample",
    "06b_duplicate_found",
    "06c_duplicate_not_found",
    "06d_validate_invoice_id",
    "07_receipts_uninvoiced",
    "08_open_pos",
    "09_gl_expense_accounts",
    "10_gl_segments",
    "11_tax_codes",
    "12_doc_types",
]
FORBIDDEN = ("duckdns", "x-api-key", "authorization", "bearer ", "password")


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data


def test_every_lookup_was_recorded() -> None:
    assert sorted(p.stem for p in FIXTURES.glob("*.json")) == EXPECTED


@pytest.mark.parametrize("name", EXPECTED)
def test_fixture_shape_and_no_secrets(name: str) -> None:
    text = (FIXTURES / f"{name}.json").read_text(encoding="utf-8").lower()
    assert not [word for word in FORBIDDEN if word in text]
    record = load(name)
    assert set(record) == {"request", "status", "response", "recorded"}
    assert record["status"] == 200
    assert set(record["request"]) == {"method", "path", "query", "body"}


def test_findings_the_adapter_relies_on() -> None:
    vendor = load("03_vendor_by_id")["response"]["value"][0]
    assert (vendor["VendorID"], vendor["VendorNum"]) == ("SUP00001", 1)

    currencies = {
        r["CurrencyID"]: r["CurrencyCode"] for r in load("04_currencies")["response"]["value"]
    }
    assert currencies["USD"] == "0"  # Epicor's own code differs from ISO

    gl = load("09_gl_expense_accounts")["response"]["value"]
    assert {r["NormalBalance"] for r in gl} == {"C", "D"}  # revenue comes back too: filter 'D'

    tax = {r["TaxCode"]: r for r in load("11_tax_codes")["response"]["value"]}
    assert tax["90"]["Description"] == "Reverse Charge"
    assert tax["90"]["EnableRevCharge"] is False  # the flag can't identify reverse charge

    assert load("06c_duplicate_not_found")["response"]["value"] == []
    assert load("12_doc_types")["response"]["value"] == []  # APINV not created yet
