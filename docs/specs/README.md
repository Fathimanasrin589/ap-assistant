# Source documents (read-only reference)

The documents this project was designed from. They are kept as received and are **not**
updated as the code changes: the current design is the doc *Epicor AP invoice adapter:
design* (https://claude.ai/artifact/8evb6tVtkpRLipXcNrg62u), and what the real Epicor system
does is recorded in `docs/epicor/` and in the step 0 fixtures' READMEs
(`packages/epicor_adapter/tests/fixtures/epicor/*/README.md`). Where they differ from these
documents, the step 0 findings win.

| Document | What it is |
|---|---|
| `AP_ASSISTANT_DEVELOPMENT_GUIDE.md` | The AP Assistant guide: Epicor's AP process, the architecture, the extractor contract, validation rules, and the verified Epicor REST calls (§8) and access scope (§8.5) |
| `SCA_AI_Architecture_and_Process_At_a_Glance.md` | SCA AI: the architecture and process on one page |
| `SCA_AI_Master_Product_Architecture_and_Implementation_Plan_Revised.md` | SCA AI: the master product architecture and implementation plan (revised) |

Copied from the Bank-Extractor repository on 2026-12-23. The AP guide copy is the newer one
(signatures re-wrapped; no content changes compared with Bank-Extractor's copy of
2026-12-21). They hold placeholders only: no real keys, passwords, servers or personal data.

Known differences found in step 0 (task #4), so nobody trusts the guide over the system:

- The "expense GL" query (`CatType eq 'I'`) also returns revenue accounts; keep
  `NormalBalance = 'D'`.
- Tax codes carry no rate, and code `90` (reverse charge) has `EnableRevCharge = false`.
- `ValidateInvoiceID` answers HTTP 400 for an invoice that exists (task #5), so the duplicate
  check uses `GET APInvoices` only.
