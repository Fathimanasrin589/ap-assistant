# Job state machine

The prose version of `packages/orchestrator/src/ap_orchestrator/workflow.py`. When one changes,
the other changes in the same PR.

One job is one supplier invoice. A job changes state **only** through `workflow.apply_event`,
and every change is saved together with its audit event by `persist.advance`, so a state and
its audit record can never disagree. Steps that don't change the state (opening the group,
the duplicate pre-check, unlocking) are saved with `persist.record`.

So far only the **import** part exists (task 15). The states before `APPROVED` (extraction,
validation, review) come with the validator and review milestones.

**Until then, one way in: `POST /dev/import`** (task 21, only with `AP_DEV_ENDPOINTS=true`,
refused when `AP_ENV=prod`). It creates the job directly in `APPROVED` with a new job id and
two audit events, then runs the safe import below:

| Audit event | From → to | Payload |
|---|---|---|
| `JOB_CREATED` | — → `APPROVED` | `source` = `dev_import`, `validation` = `skipped`, the file names |
| `INVOICE_APPROVED` | `APPROVED` → `APPROVED` | `source` = `dev_import`; the actor is the caller (`X-User-Id`) |

This is not a transition: no event of the table leads to `APPROVED` yet. The review
milestone replaces it with the real path (`AWAITING_APPROVAL` → `APPROVED`).

## Import states

```text
APPROVED
  └─ IMPORT_SUBMITTED (attempt 1) ───▶ IMPORTING
        ├─ IMPORT_CONFIRMED ─────────────▶ IMPORTED
        ├─ IMPORT_REJECTED ──────────────▶ IMPORT_FAILED
        ├─ IMPORT_INCOMPLETE ────────────▶ IMPORT_INCOMPLETE
        └─ IMPORT_OUTCOME_UNKNOWN ───────▶ IMPORT_RECOVERY
              ├─ RECOVERY_FOUND ─────────────────▶ IMPORTED
              ├─ RECOVERY_FOUND_INCOMPLETE ──────▶ IMPORT_INCOMPLETE
              ├─ RECOVERY_RETRY (attempt 2) ─────▶ IMPORTING   (only once)
              └─ RECOVERY_EXHAUSTED ─────────────▶ IMPORT_FAILED (only after the retry)
```

| From | Event | To | Guard |
|---|---|---|---|
| `APPROVED` | `IMPORT_SUBMITTED` | `IMPORTING` | The job has an invoice and was never sent (`import_attempts` = 0). Counts attempt 1. |
| `IMPORTING` | `IMPORT_CONFIRMED` | `IMPORTED` | — |
| `IMPORTING` | `IMPORT_REJECTED` | `IMPORT_FAILED` | — |
| `IMPORTING` | `IMPORT_INCOMPLETE` | `IMPORT_INCOMPLETE` | — |
| `IMPORTING` | `IMPORT_OUTCOME_UNKNOWN` | `IMPORT_RECOVERY` | — |
| `IMPORT_RECOVERY` | `RECOVERY_FOUND` | `IMPORTED` | — |
| `IMPORT_RECOVERY` | `RECOVERY_FOUND_INCOMPLETE` | `IMPORT_INCOMPLETE` | — |
| `IMPORT_RECOVERY` | `RECOVERY_RETRY` | `IMPORTING` | Only one retry (`import_attempts` < 2). Counts attempt 2. |
| `IMPORT_RECOVERY` | `RECOVERY_EXHAUSTED` | `IMPORT_FAILED` | Only after the retry (`import_attempts` = 2). |

`IMPORTED`, `IMPORT_INCOMPLETE`, `IMPORT_FAILED`, `REJECTED` and `CANCELLED` are final: no event
leaves them.

## What each outcome means

| State | Meaning | What the user sees |
|---|---|---|
| `IMPORTED` | The invoice is in Epicor, unposted, header and every line variance 0.00 | Done; Finance posts it in Epicor |
| `IMPORT_FAILED` | Nothing usable was written: the ERP refused (a definite no), the invoice is not supported, it already exists, or it was not found after the retry | The reason; fix it and start again |
| `IMPORT_INCOMPLETE` | The invoice was saved in Epicor but is not complete (a later step was refused, or the variance is not 0.00). The app never deletes it | "Finish or delete invoice X in group Y in AP Invoice Entry" (Q-FIN-07) |
| `IMPORT_RECOVERY` | The outcome is unknown (timeout, server error, crash). The invoice is looked up before anything is sent again | "Checking Epicor" |

## Rules the table enforces

- **One try plus one retry.** `import_attempts` goes to 1 on `IMPORT_SUBMITTED` and to 2 on
  `RECOVERY_RETRY`. A third attempt is impossible.
- **Never a blind retry.** The only way back to `IMPORTING` is from `IMPORT_RECOVERY`, after
  the lookup did not find the invoice. A definite refusal or a half-written invoice is never
  sent again.
- **A lookup that fails** (Epicor can't be reached) changes nothing: the job stays in
  `IMPORT_RECOVERY` for the next try or for a person to check.
- **The invoice follows the job.** `approval_and_import.import_status` and `import_attempts`
  on the invoice are set by the same transition: `SUBMITTED`, `RETRIED`, `IMPORTED`,
  `INCOMPLETE` or `FAILED`.

## How the import runs

`use_cases/importing.py` runs the steps between the states. It uses only the `ErpAdapter`
port, so it works with any ERP adapter and is tested against the fakes.

`run_safe_import` (one `APPROVED` job):

| # | Step | Audit | If it goes wrong |
|---|---|---|---|
| 1 | Take the in-flight lock for company + supplier + invoice number | — | Another job holds it: `ImportInFlight`, the job stays `APPROVED`, nothing is sent |
| 2 | `IMPORT_SUBMITTED` (attempt 1), **before any ERP call** | `IMPORT_SUBMITTED` | — |
| 3 | `invoice_type` and `check_supported` (no ERP call) | — | Credit note, reverse charge, discount, GL split, qty × price ≠ total, a missing group or apply date: `IMPORT_FAILED`, the ERP is never called |
| 4 | Duplicate pre-check (`find_duplicate_invoice`) | `DUPLICATE_PRECHECKED` | Found, or the check fails: `IMPORT_FAILED`, nothing written |
| 5 | Open the group (`create_or_open_batch`) | `GROUP_OPENED` | Refused (e.g. another user's group): `IMPORT_FAILED`, the group is **not** unlocked. No answer: unknown outcome |
| 6 | Write the invoice (`import_ap_invoice`) | — | See the outcomes below |
| 7 | Attach the PDF, only after a confirmed write and before the unlock | `ATTACHMENT_ADDED` | A **warning** (`ATTACHMENT_FAILED`); the invoice stays imported |
| 8 | Unlock the group (`release_batch`), **always**, in `finally` | `GROUP_UNLOCKED` | A **warning** (`GROUP_UNLOCK_FAILED`); `open_batch_id` is kept so the startup recovery unlocks it |
| 9 | Release the in-flight lock, once the job is finished | — | Kept while the outcome is unknown, so nobody imports it meanwhile |

| Outcome of step 6 | Event | State |
|---|---|---|
| Written and balanced | `IMPORT_CONFIRMED` | `IMPORTED` |
| `ErpRejectedError`, `ErpConfigurationError` (nothing saved) | `IMPORT_REJECTED` | `IMPORT_FAILED` |
| `ErpPartialWriteError` (saved, not complete) | `IMPORT_INCOMPLETE` | `IMPORT_INCOMPLETE` |
| `ErpAmbiguousError`, or anything unexpected after sending | `IMPORT_OUTCOME_UNKNOWN` | `IMPORT_RECOVERY`, then the lookup |

**Recovery** looks the invoice up (`find_duplicate_invoice`, audited as `RECOVERY_CHECKED`):
found and balanced → `IMPORTED` with nothing resent (the PDF is then attached by hand: a
warning); found but not balanced → `IMPORT_INCOMPLETE`; not found → one retry of steps 3–8 in
the same group, then `IMPORT_FAILED`; the lookup fails → stays in `IMPORT_RECOVERY`.

**Startup recovery** (`recover_interrupted_imports`), after a crash:
1. unlock the groups that jobs still hold (`open_batch_id`) with `unlock_stale_groups`, which
   never unlocks a group someone else has open;
2. jobs left in `IMPORTING` get `IMPORT_OUTCOME_UNKNOWN`, then the recovery lookup; jobs in
   `IMPORT_RECOVERY` get the lookup. Nothing is resent before the lookup, and the duplicate
   pre-check is skipped: it would find our own invoice.
