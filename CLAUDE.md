# CLAUDE.md: ap-assistant

The AI assistant's working brief, loaded every session. Read it before touching code.

## What this project is
The **AP Invoice Assistant**:
1. A user shares a supplier invoice (PDF or image) in Teams or a web UI.
2. The external **AP Invoice Extractor** (a separate project, not in this repo) returns JSON.
3. It is validated, and the Epicor choices are resolved: supplier, AP group, PO receipt lines
   or expense GL, tax code.
4. The user approves it.
5. The adapter enters it into **Epicor Kinetic** as a balanced, **unposted** AP invoice,
   attaches the PDF, and always unlocks the group. Finance posts in Epicor.

Three import types: **non-PO**, **non-PO with tax**, **PO with or without tax**.
`ap_core.invoice_type()` is the one place that decides the type.

The design, implementation plan and work split (Person A / Person B, task IDs A1-A9 and
B1-B12) are in the doc *Epicor AP invoice adapter: design*. The verified Epicor calls are in
`Bank-Extractor/AP_ASSISTANT_DEVELOPMENT_GUIDE.md` §8. Plumbing is copied from
`../recon-assistant` (money, errors, connection store, client, registry, safe import).

## Map
| Path | What |
|---|---|
| `packages/core` → `ap_core` | Model, money, enums, ports, errors. **Depends on nothing.** |
| `packages/epicor_adapter` → `ap_epicor` | Epicor client, lookups, writers (group, header, lines, GL, tax, verify, attach) |
| `packages/orchestrator` → `ap_orchestrator` | Import workflow, `run_safe_import`, registry, FastAPI app |

## Non-negotiable rules
- **Never guess a value.** Missing is `None`, never 0. Never adjust extracted numbers to make
  an invoice balance. The adapter never chooses a supplier, group, GL or tax code itself.
- **Money is `Decimal`**, never `float`. Compare with `money.amounts_equal`. Round with
  ROUND_HALF_UP. Amounts are unsigned.
- **Unposted only.** The adapter never calls a posting method (`PrePostGroupInvoices`).
- **Safe import.** Audit IMPORT_SUBMITTED before any Epicor call. Check
  `find_duplicate_invoice` before writing. Never retry blindly: on an unknown outcome, look the
  invoice up first, then retry at most once. HTTP clients have no automatic retries.
- **Always unlock the group** (`UnlockGroup` in `finally`). Never call `GetByID` on a group
  just to read it: that locks it.
- **Variance 0.00.** An invoice counts as imported only when the header and every line
  variance are 0.00.
- **Half-written invoices are never deleted silently.** Report them (`ErpPartialWriteError`).
- **Tax is manual for now** (`APInvTax` rows with the extracted amounts). Epicor-calculated
  tax is planned (`TaxMode.CALCULATED` raises `NotImplementedError`).
- **Module boundaries:** core ← epicor_adapter ← orchestrator; import-linter enforces them.
- **Secrets:** never put Epicor credentials in code, tests, fixtures or docs. No real invoices
  in the repo; samples and fixtures are synthetic or have secrets removed.
- **Tests never call Epicor.** They use `httpx.MockTransport` and fakes. Live tests are marked
  `epicor_live` and are opt-in.
- **Windows encoding:** write files as UTF-8 explicitly (`encoding="utf-8"`).

## Commands (repo root)
```bash
python -m uv sync
python -m uv run pytest
python -m uv run ruff check . && python -m uv run ruff format --check .
python -m uv run mypy
python -m uv run lint-imports
```
Run the full check list before every commit.

## Git
- Two developers share this repo. Work on a `<type>/<issue>-<slug>` branch from `develop`.
  Never commit on, push to or merge into `main` or `develop`.
- Only the owner edits the files in their task table (see the work split). Changes to
  `ap_core` after the first merge go in a small separate PR reviewed by both.
- On a `uv.lock` conflict, take the other version and run `uv lock` again.
- Commit only when your developer asks. Subjects are imperative and in sentence case. Update
  `CHANGELOG.md` → Unreleased for behaviour changes. In every PR, state **Squash and merge**.
- Never approve or merge a PR, and never use `--no-verify`.
