"""Turn the raw answers of a recorded call sequence into committed fixtures (task #14).

    uv run python tools/epicor_clean_step0_calls.py <raw_dir> <fixture_dir> --recorded 2026-12-23

<raw_dir> holds the NN_<Method>.json files of tools/epicor_step0_po.py; <fixture_dir> is for
example packages/epicor_adapter/tests/fixtures/epicor/po. The fixtures follow the non-PO ones
(task #5):

- the login name (from the saved connection) becomes ``testuser``, in every field;
- bank details become ``REDACTED``; the server address becomes ``epicor.example``;
- in the tablesets, fields that are empty in every file are dropped, and so are empty tables,
  except the ones the adapter checks (``KEEP_FIELDS``, ``KEEP_TABLES``).

The login name is never printed. After running it, search the fixtures for real names before
committing (the README in tests/fixtures/epicor/lookups).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path
from typing import Any

from ap_epicor.connection import KeyringConnectionStore

CONFIG_DIR = Path(__file__).resolve().parents[1] / "var" / "config"
RAW_HOST = "https://epicor-training.duckdns.org/server"
FAKE_HOST = "https://epicor.example/server"
USER_FIELDS = {"ActiveUserID", "ChangedBy", "CreatedBy", "EntryPerson", "DcdUserID", "UserID"}
BANK_FIELD = re.compile(r"^(BankID|BankName|VendBank\w*|\w*IBAN\w*|\w*Swift\w*|\w*BankAcct\w*)$")
KEEP_FIELDS = {"Posted", "DocVariance", "DocInvoiceVariance", "SelectLine", "PackSlip", "RowMod"}
KEEP_TABLES = {
    "APInvHed",
    "APInvDtl",
    "APInvTax",
    "APInvExp",
    "APInvExpTGLC",
    # Receipt billing: an empty list is itself the finding (step0-po.md).
    "APUninvoicedReceipts",
    "APUninvoicedRcptLines",
    "APSelectedRcptLines",
}
#: Ship-to and company names: they hold the client's own name (e.g. ``vrPONumShipName``).
COMPANY_FIELD = re.compile(r"^\w*(ShipName|ShipToName|CompanyName)$")
EMPTY: tuple[Any, ...] = ("", None)


def tablesets(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The tablesets in a record: the request's ``ds`` and the answer's ds or returnObj."""
    found: list[Any] = []
    body = record["request"].get("body")
    if isinstance(body, dict):
        found.append(body.get("ds"))
    response = record.get("response")
    if isinstance(response, dict):
        parameters = response.get("parameters")
        if isinstance(parameters, dict):
            found.append(parameters.get("ds"))
        found.append(response.get("returnObj"))
    return [
        ds
        for ds in found
        if isinstance(ds, dict) and ds and all(isinstance(v, list) for v in ds.values())
    ]


def table_rows(ds: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for table in ds.values() for row in table if isinstance(row, dict)]


def scrub(value: Any, login: str, field: str = "") -> Any:
    if isinstance(value, dict):
        return {k: scrub(v, login, k) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v, login, field) for v in value]
    if not isinstance(value, str) or value in EMPTY:
        return value
    if field in USER_FIELDS or (login and value.casefold() == login.casefold()):
        return "testuser"
    if BANK_FIELD.match(field):
        return "REDACTED"
    if COMPANY_FIELD.match(field):
        return "Company LB"
    if login:
        value = re.sub(re.escape(login), "testuser", value, flags=re.IGNORECASE)
    return value.replace(RAW_HOST, FAKE_HOST)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("raw_dir", type=Path)
    parser.add_argument("fixture_dir", type=Path)
    parser.add_argument("--recorded", required=True, help="the day of the recording")
    args = parser.parse_args()
    raw, out = args.raw_dir, args.fixture_dir

    stored = KeyringConnectionStore(CONFIG_DIR).load()
    login = stored.connection.username if stored else ""
    if not login:
        print("No saved connection: the login name can't be replaced. Stopping.")
        return 1

    files = sorted(p for p in raw.glob("[0-9][0-9]_*.json"))
    if not files:
        print(f"No NN_<Method>.json files in {raw}.")
        return 1
    records = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in files}

    # A field is dropped when it is empty in every row of every tableset of every file.
    filled: set[str] = set()
    seen: set[str] = set()
    for record in records.values():
        for ds in tablesets(record):
            for row in table_rows(ds):
                seen.update(row)
                filled.update(k for k, v in row.items() if v not in EMPTY)
    drop = (seen - filled) - KEEP_FIELDS

    out.mkdir(parents=True, exist_ok=True)
    for name, record in records.items():
        for ds in tablesets(record):
            for table in [t for t, r in ds.items() if not r and t not in KEEP_TABLES]:
                del ds[table]
            for row in table_rows(ds):
                for field in drop & set(row):
                    del row[field]
        record = scrub(record, login)
        record["recorded"] = (
            f"{args.recorded}, company LB (training); "
            "always-empty fields dropped, sensitive values replaced"
        )
        (out / name).write_text(
            json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
        print(f"wrote {name}")
    if (raw / "compare.json").exists():
        shutil.copyfile(raw / "compare.json", out / "compare.json")
        print("wrote compare.json")
    print(f"{len(drop)} always-empty fields dropped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
