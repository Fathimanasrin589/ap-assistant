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

The design, implementation plan and work split (Person A = Fathima Nasrin, Person B =
Nandhana; tasks #1-#26) are in the doc *Epicor AP invoice adapter: design*
(https://claude.ai/artifact/8evb6tVtkpRLipXcNrg62u). The project lead is Nishin (`@nishinmb`),
not in the repository yet. The verified Epicor calls are in
`docs/specs/AP_ASSISTANT_DEVELOPMENT_GUIDE.md` §8; what step 0 found on the real system is in
`docs/epicor/` and `packages/epicor_adapter/tests/fixtures/epicor/*/README.md`, and wins
where the two differ. Plumbing is copied from
`../recon-assistant` (money, errors, connection store, client, registry, safe import).

## Map
| Path | What |
|---|---|
| `packages/core` → `ap_core` | Model, money, enums, ports, errors. **Depends on nothing.** |
| `packages/epicor_adapter` → `ap_epicor` | Epicor client, lookups, writers (group, header, lines, GL, tax, verify, attach) |
| `packages/orchestrator` → `ap_orchestrator` | Import workflow, `run_safe_import`, registry, FastAPI app |
| `docs/` | `RULES.md` (rule IDs), `GIT_WORKFLOW.md` (git and repo rulebook), `OPEN_QUESTIONS.md` (decisions still open), `STATE_MACHINE.md` (job states), `epicor/` (step 0 findings), `specs/` (source documents, read-only) |
| `tools/` | `git_start_task.py`, `git_finish_task.py` (git routine helpers) |

## Non-negotiable rules
- **Never guess a value.** Missing is `None`, never 0. Never adjust extracted numbers to make
  an invoice balance. The adapter never chooses a supplier, group, GL or tax code itself.
- **Open questions** are in `docs/OPEN_QUESTIONS.md`. Never decide one silently: ask, or take
  the safe choice written there and cite its ID (`Q-FIN-01`). Add new ones as you find them.
- **Money is `Decimal`**, never `float`. Compare with `money.amounts_equal`. Round with
  ROUND_HALF_UP. Amounts are unsigned.
- **Unposted only.** The adapter never calls a posting method (`PrePostGroupInvoices`).
- **Safe import.** Audit IMPORT_SUBMITTED before any Epicor call. Check
  `find_duplicate_invoice` before writing. Never retry blindly: on an unknown outcome, look the
  invoice up first, then retry at most once. HTTP clients have no automatic retries.
- **Job state changes only through `workflow.apply_event`**, saved with its audit event by
  `persist.advance` (one audit event per step, in the same save). When `workflow.py` changes,
  update `docs/STATE_MACHINE.md` in the same PR.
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
Rules R-GIT-01..14 are in `docs/RULES.md`; the full rulebook is `docs/GIT_WORKFLOW.md`.
- **You are the check.** GitHub doesn't enforce the branch rules on the current plan. Go through
  the checklist in `docs/GIT_WORKFLOW.md` §11 before every change, commit, push and PR. When a
  rule blocks a step, stop and tell your developer which rule and why. They decide.
- **Before changing anything:** `git branch --show-current` must not be `main` or `develop`
  (work happens on a `<type>/<task>-<slug>` branch from `develop`). The tree is clean, or holds
  only the developer's work in progress, which you leave alone.
- **Ownership:** two developers share this repo. Only the owner edits the files in their part of
  the work split (`docs/GIT_WORKFLOW.md` §13). Shared files (`ap_core`, `wiring.py`) change
  only in small PRs both developers agree on.
- **PRs without review** (decided 2026-12-23): every change goes through a PR into `develop`,
  no approval is needed, and the author squash-merges it once CI is green. Never merge while
  CI is red or still running.
- **Commit, push and open PRs only when your developer asks.** Merge a PR only when your
  developer asks and CI is green. Never approve a PR, never enable auto-merge, never use
  `--no-verify`, never rewrite pushed history, never `--force` (`--force-with-lease` only on
  the developer's own work branch).
- **Before committing:** the full check list passes; read `git diff --cached --stat` and the
  diff itself; it holds no secrets, `.env`, `var/`, logs, real invoices or other runtime data.
  Subjects are imperative, sentence case, at most 72 characters, no type prefix; add the
  `Co-Authored-By` trailer. Update `CHANGELOG.md` → Unreleased for behaviour changes.
- Commit under the developer's folder-scoped identity (`includeIf`). Never change the global
  git config or stored credentials.
- On a `uv.lock` conflict: `git checkout --theirs uv.lock && python -m uv lock`. Never
  hand-merge `uv.lock` or `schemas/`; regenerate them.
- **In every PR, state the merge method: "Squash and merge"** (a merge commit only for release
  and back-merge PRs). When a PR touches a sensitive area, go through the sensitive-area
  checklist (`docs/GIT_WORKFLOW.md` §4) and say so in the description. PR titles carry no task
  number; the description says "Task N".
- The tool shell can't show GitHub sign-in prompts. Anything that needs interactive auth runs
  in the user's own terminal.
- The developer's routine is `tools/git_start_task.py` and `tools/git_finish_task.py`; they
  run them, not you, unless they ask.
