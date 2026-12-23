"""Turn raw step 0 answers into committed fixtures (task #4).

Raw answers stay outside the repo. Each fixture keeps the request and status, and a trimmed,
anonymised response: few rows, synthetic names for people and companies, the server address
replaced.

    uv run python tools/epicor_clean_step0.py <raw_dir> <fixture_dir>

<fixture_dir> is packages/epicor_adapter/tests/fixtures/epicor/lookups.

After running it, search the fixtures for real names before committing (README there).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

RAW_HOST = "https://epicor-training.duckdns.org/server"
FAKE_HOST = "https://epicor.example/server"


def load(raw: Path, name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((raw / f"{name}.json").read_text(encoding="utf-8"))
    return data


def scrub(value: Any) -> Any:
    """Replace the server address everywhere (e.g. @odata.context)."""
    if isinstance(value, str):
        return value.replace(RAW_HOST, FAKE_HOST)
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    return value


def rows(record: dict[str, Any]) -> list[dict[str, Any]]:
    return list(record["response"].get("value", []))


def with_rows(record: dict[str, Any], new_rows: list[dict[str, Any]]) -> dict[str, Any]:
    record = dict(record)
    record["response"] = {**record["response"], "value": new_rows}
    return record


def main() -> int:
    raw, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    fixtures: dict[str, dict[str, Any]] = {}

    # 01 companies: keep the IDs, replace the real company names.
    rec = load(raw, "01_companies")
    companies = rec["response"]["returnObj"]["CompanyList"]
    rec["response"]["returnObj"]["CompanyList"] = [
        {"Company": c["Company"], "Name": f"Company {c['Company']}"} for c in companies
    ]
    fixtures["01_companies"] = rec

    # 02 suppliers: the test supplier plus two anonymised others (real people's names).
    rec = load(raw, "02_vendors_list")
    vendor_rows = rows(rec)
    test = [r for r in vendor_rows if r["VendorID"] == "SUP00001"]
    others = [r for r in vendor_rows if r["VendorID"] != "SUP00001"][:2]
    for i, r in enumerate(others, start=1):
        r.update({"Name": f"Synthetic Person Supplier {i}", "LegalName": "", "TaxPayerID": ""})
    fixtures["02_vendors_list"] = with_rows(rec, test + others)

    fixtures["03_vendor_by_id"] = load(raw, "03_vendor_by_id")
    fixtures["04_currencies"] = with_rows(
        (rec := load(raw, "04_currencies")),
        [r for r in rows(rec) if r["CurrencyID"] in {"AED", "USD", "EUR", "JPY"}],
    )

    # 05 groups: a few rows; lock holders anonymised, keeping one locked group as a case.
    rec = load(raw, "05_groups")
    group_rows = rows(rec)
    locked = [r for r in group_rows if r.get("ActiveUserID")][:1]
    free = [r for r in group_rows if not r.get("ActiveUserID")][:4]
    for r in locked:
        r["ActiveUserID"] = "clerk.one"
    fixtures["05_groups"] = with_rows(rec, free + locked)

    rec = load(raw, "06a_invoices_sample")
    fixtures["06a_invoices_sample"] = with_rows(rec, rows(rec)[:3])
    for name in ("06b_duplicate_found", "06c_duplicate_not_found", "06d_validate_invoice_id"):
        fixtures[name] = load(raw, name)

    rec = load(raw, "07_receipts_uninvoiced")
    fixtures["07_receipts_uninvoiced"] = with_rows(rec, rows(rec)[:3])
    rec = load(raw, "08_open_pos")
    fixtures["08_open_pos"] = with_rows(rec, rows(rec)[:3])

    # 09 GL: both kinds, to prove the adapter keeps only NormalBalance 'D'.
    rec = load(raw, "09_gl_expense_accounts")
    gl = rows(rec)
    fixtures["09_gl_expense_accounts"] = with_rows(
        rec,
        [r for r in gl if r["NormalBalance"] == "C"][:2]
        + [r for r in gl if r["NormalBalance"] == "D"][:4],
    )

    rec = load(raw, "10_gl_segments")
    seg = rows(rec)
    picked = [r for r in seg if r["SegmentNbr"] == 2][:3] + [
        r for r in seg if r["SegmentNbr"] == 3
    ][:3]
    for r in picked:  # names can carry the client's business names
        kind = "Department" if r["SegmentNbr"] == 2 else "Product"
        r["SegmentName"] = f" {kind} {r['SegmentCode']}"  # Epicor's leading space kept
    fixtures["10_gl_segments"] = with_rows(rec, picked)

    # 11 tax codes: every code, only the fields the adapter can use (the answer has ~80).
    rec = load(raw, "11_tax_codes")
    keep = ("Company", "TaxCode", "Description", "Manual", "EnableRevCharge", "InPrice")
    fixtures["11_tax_codes"] = with_rows(rec, [{k: r.get(k) for k in keep} for r in rows(rec)])
    fixtures["12_doc_types"] = load(raw, "12_doc_types")

    for name, record in fixtures.items():
        record = scrub(record)
        record["recorded"] = "2026-12-23, company LB (training); trimmed and anonymised"
        (out / f"{name}.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
        print(f"wrote {name}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
