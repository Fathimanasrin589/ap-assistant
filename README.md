# ap-assistant

The **AP Invoice Assistant**. A supplier invoice is extracted (by the external AP Invoice
Extractor), validated, and approved by a user. It is then entered into **Epicor Kinetic** as a
balanced, **unposted** AP invoice with the original PDF attached. Finance posts it in Epicor.

Three import types:

| Type | Lines | Tax |
|---|---|---|
| Non-PO | Miscellaneous lines coded to an expense GL | None |
| Non-PO with tax | Miscellaneous lines coded to an expense GL | Manual `APInvTax` rows |
| PO (with or without tax) | Receipt lines from uninvoiced PO receipts | Manual `APInvTax` rows when VAT is present |

Design, implementation plan and work split: the doc *Epicor AP invoice adapter: design*.

## Packages

| Path | Package | What |
|---|---|---|
| `packages/core` | `ap_core` | Canonical invoice model, money, enums, the `ErpAdapter` port, errors. Depends on nothing else. |
| `packages/epicor_adapter` | `ap_epicor` | Epicor Kinetic adapter: OData client, lookups, AP invoice writes |
| `packages/orchestrator` | `ap_orchestrator` | Import state machine, safe import, adapter registry, API (Swagger at `/docs`) |

## Getting started

```bash
python -m uv sync                                   # install the workspace
python -m uv run pytest                             # tests (never call Epicor)
python -m uv run ruff check . && python -m uv run ruff format --check .
python -m uv run mypy                               # strict
python -m uv run lint-imports                       # module boundaries
```

Run that whole check list before every commit.

## Git
Work on a `<type>/<task>-<slug>` branch from `develop` (for example `feat/2-core-contracts`,
where 2 is the task number from the work split).
Never commit or push to `main` or `develop` directly. Open a PR to `develop`, wait for the
green CI tick, and **Squash and merge** it yourself: no review is needed.

```bash
python tools/git_start_task.py feat 16 receipt-lines   # fresh branch from an up-to-date develop
python tools/git_finish_task.py --pr                   # rebase, check list, secret scan, push, PR
```

The full rulebook is [docs/GIT_WORKFLOW.md](docs/GIT_WORKFLOW.md) (rules R-GIT-01..14 in
[docs/RULES.md](docs/RULES.md)).
