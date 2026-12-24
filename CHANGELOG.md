# Changelog

All notable changes to ap-assistant. Format: [Keep a Changelog](https://keepachangelog.com/),
versions: [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Repository setup: uv workspace with the `ap_core`, `ap_epicor` and `ap_orchestrator`
  packages, ruff, strict mypy, import-linter module boundaries, and smoke tests.
- Git workflow: rulebook (`docs/GIT_WORKFLOW.md`, R-GIT-01..14), CI check list, PR template,
  code owners, and the `git_start_task.py` / `git_finish_task.py` helper scripts.
- The invoice contract (`ap_core`): the canonical AP invoice, the three import types
  (non-PO, non-PO with tax, PO) decided by whether a tax code is set, reverse-charge invoices
  and credit notes refused with "enter it manually in Epicor", the ERP adapter port, money
  rules, and the JSON Schema in `schemas/` for the AP Invoice Extractor team.
- The Epicor client (`ap_epicor`): OData v2 reads and writes with explicit timeouts and no
  automatic retries; failures classified as configuration, rejected or ambiguous (a write
  with an unknown outcome); the connection stored with its secrets in Windows Credential
  Manager (`ap-assistant/epicor`); `EPICOR_*` settings.
- Epicor lookups for the review screens and checks: companies, currencies (ISO code to
  Epicor's own code, e.g. USD = "0"), suppliers by TRN, code or name, open AP groups (locked
  groups left out), open POs, uninvoiced PO receipts, expense GL accounts (revenue accounts
  left out), GL departments and products, tax codes and document types.
- The step 0 recordings of non-PO invoices (no tax, 5% VAT, zero-rated) and their findings in
  `docs/epicor/step0-non-po.md`; a duplicate invoice refused by Epicor now shows a clear message.
- The step 0 recordings of PO invoices billed from receipts (no tax, 5% VAT) and their findings
  in `docs/epicor/step0-po.md`, with the recording and cleaning scripts
  (`tools/epicor_step0_po.py`, `tools/epicor_clean_step0_calls.py`).
- Duplicate check against Epicor: finds an invoice with the same supplier and invoice number,
  posted or not, and tells whether it is complete (header and every line variance 0.00), so
  a half-written invoice is recognised after an unclear import.
- The AP group writer: creates the group or uses the existing one, and unlocks it afterwards.
  A group locked by another user, being posted, or with another apply date than the approved
  one is refused with a clear message; another user's lock is never removed. Tested in Epicor
  with a second user: Epicor also refuses a new invoice in a locked group and unlocking it, and
  both refusals show a clear message.
- The invoice header writer: creates the unposted invoice header in the AP group with the
  approved supplier, number, dates, currency and total. It stops before saving when a value is
  missing or Epicor changed one, and reports a header saved with other values. Epicor sets the
  due date from the supplier's terms. Foreign currency is not tested in Epicor yet.
- The non-PO line writer: adds every invoice line and replaces Epicor's default GL account with
  the approved one. A line without a quantity or unit price is entered as quantity 1 at the
  printed line total. Several lines are not tested in Epicor yet.
- The tax writer: adds the approved tax code with the printed amount as a manual tax row, also
  0.00 for zero-rated. An equal row that Epicor added itself is kept, so VAT is never entered
  twice; any other tax row stops the import. A printed tax that differs from Epicor's own
  calculation is not tested in Epicor yet.
- A check for invoices release 1 can't import (`ap_core.model.check_supported`): a discount, a
  line split over several GL accounts, or a non-PO line whose quantity x unit price is not its
  line total. It gives every reason, so a review screen can show them before approval.
- `docs/OPEN_QUESTIONS.md`: the decisions still open for Finance, the Epicor admin and the
  project lead, what the code does until each is answered, and what is not yet proven in
  Epicor.
- The import state machine (`docs/STATE_MACHINE.md`): an approved invoice is submitted once
  and retried at most once, and only after a lookup did not find it. A half-written invoice
  ends as IMPORT_INCOMPLETE, never retried. Every state change is saved together with its
  audit event.
- The safe import (`run_safe_import`): audits the submission before any Epicor call, refuses
  unsupported invoices and duplicates without writing, opens the group, writes the invoice,
  attaches the PDF and always unlocks the group. After a timeout it looks the invoice up
  before anything is sent again and retries at most once. A failed attachment or unlock is
  only a warning. At startup, groups a crash left locked are unlocked and interrupted imports
  are looked up, never resent.
- The PO receipt line writer: bills the approved receipt lines onto a PO invoice the way step 0
  proved (Epicor fills the line and the GL). Before the header is written it refuses a second
  PO or a partial quantity, and checks that every receipt is still billable and adds up to the
  invoice net amount. Before saving the lines it checks Epicor's selection and total; after
  saving, it checks that exactly those lines were billed, once each. Several lines and pack
  slips are not tested in Epicor yet.
- Attaching the invoice PDF (`docs/epicor/step0-attach.md`): uploads it to the document type's
  storage under a name unique per supplier and invoice number, and links it to the invoice
  once, never twice. Only real PDFs are accepted. A file stored but not linked is reported with
  its path. For testing, LB got an attachment type and the document type `APINV`.
- The final check of a written invoice: reads it back from Epicor and accepts it only when the
  header and every line variance are exactly 0.00, the header values and tax rows are the
  approved ones, and it is unposted. Otherwise it reports the invoice as incomplete, with every
  difference.
- The complete Epicor import (`EpicorAdapter.import_ap_invoice`): runs every check before anything
  is written, then the header, the non-PO or PO lines, the tax and the final check, for all three
  import types. The adapter now uses the stored Epicor connection, and says clearly when there is
  none. Not tested as a whole in Epicor yet.
- The dev API with Swagger (`http://127.0.0.1:8000/docs`, `tools/run_local.py`): set up and
  test the Epicor connection (`PUT /erp/connection`; a failed test puts the previous connection
  back, and no secret is ever returned), read every lookup live, and import a finished invoice
  JSON with the real safe import (`POST /dev/import`, only with `AP_DEV_ENDPOINTS=true`, never
  in production). Sample invoices for the four import types are in `samples/invoices/`
  (`tools/make_invoice_samples.py`). Jobs and audit events are kept in memory until the SQL
  store exists. The Epicor adapter is registered by task 22.

### Changed
- Git rules fitted to a two-developer team: branches use task numbers from the work split
  instead of GitHub issues.
- Pull requests need no review any more: the author merges their own PR once the GitHub checks
  are green, and goes through the sensitive-area checklist themselves (decided by both
  developers on 2026-12-23).

### Fixed
- The uninvoiced-receipts lookup offered receipt lines that were entered but never received.
  Epicor can't bill those, so an import would stop after writing the header. It now offers only
  received lines (`docs/epicor/step0-po.md`, finding 1).
