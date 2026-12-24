# Job state machine

The prose version of `packages/orchestrator/src/ap_orchestrator/workflow.py`. When one changes,
the other changes in the same PR.

One job is one supplier invoice. A job changes state **only** through `workflow.apply_event`,
and every change is saved together with its audit event by `persist.advance`, so a state and
its audit record can never disagree. Steps that don't change the state (opening the group,
the duplicate pre-check, unlocking) are saved with `persist.record`.

So far only the **import** part exists (task 15). The states before `APPROVED` (extraction,
validation, review) come with the validator and review milestones.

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
