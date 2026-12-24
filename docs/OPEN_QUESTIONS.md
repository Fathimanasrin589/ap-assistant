# Open questions

Decisions that only Finance, the Epicor admin or the project lead can take, and things not yet
proven in Epicor. Until a question is answered, the code takes the safe choice in the "Until
answered" column; nobody decides it silently (CLAUDE.md, "How to work here").

The "Proposal" column is the developers' recommendation, so the owner can answer "agree" or
say what to change. A proposal is **not** a decision and is not built until the owner agrees.

When a question is answered: write the answer and the date in its row, update the code, tests and
docs it affects, and write an ADR if a rule changes. Cite the ID (for example `Q-FIN-01`) in code,
commits and PRs.

Started as task 32; kept up to date with every task, and completed in task 26.

## Finance (Q-FIN)

| ID | Question | Why it matters | Until answered | Proposal | Owner | Blocks |
|---|---|---|---|---|---|---|
| **Q-FIN-01** | How should an invoice **discount** be entered: a negative line, a reduced line amount, or Epicor's discount terms? | There is no agreed way. A wrong one changes the cost posted to the GL | `check_supported` refuses it: "enter it manually in Epicor" (task 31) | Release 1: keep refusing a header discount. Later: a negative miscellaneous line on a "purchase discount" GL that Finance names. A discount already inside the printed line totals needs nothing. On a PO invoice a discount means the price differs from the PO: keep refusing | Finance | Invoices with a discount |
| **Q-FIN-02** | May one invoice line be **split over several GL accounts**, and how is the split given (amounts or percentages)? | Epicor needs `GetNewAPInvExp` + `ChangeExpLineAmt` per split; a wrong split gives a line variance | Refused by `check_supported` | Release 1: refuse. Later, if Finance says splits are common: allow them **by amount**, never by percentage (percentages leave rounding cents and a line variance) | Finance | Multi-GL lines |
| **Q-FIN-03** | When a line's **quantity × unit price is not its line total**, which wins? And is **quantity 1 at the printed line total** acceptable when the quantity or the price is missing? | A mismatch usually means a misread number; quantity 1 loses the quantity and price detail in Epicor | Mismatch: refused by `check_supported`. Missing quantity or price: quantity 1 at the line total (task 12), amount never adjusted | Mismatch: shown in the review screen, and the user corrects the line before approval. Missing quantity or price: quantity 1 at the line total, as Epicor users enter services by hand | Finance | Non-PO lines |
| **Q-FIN-04** | **Due date:** Epicor's, calculated from the supplier's terms, or the date printed on the invoice? | The payment run uses it | Epicor's date from the terms (task 11) | Epicor's date from the supplier's terms (the agreed contract), with a review-screen warning when the printed due date differs by more than a few days (Finance picks the number) | Finance | Header writer |
| **Q-FIN-05** | Confirm the **tax-code mapping** for company LB: `20` standard 5%, `24` zero-rated, `25` exempt, `90` reverse charge. Epicor's tax codes carry no rate, and code 90 has `EnableRevCharge` false | The resolver picks the code; a wrong one posts the wrong VAT | Mapping taken from the codes' descriptions and step 0; the adapter never decides a code | Finance confirms it once; it is kept as a per-company **setting**, not in the code, so it can change without a release. Reverse charge stays refused | Finance | Tax rows |
| **Q-FIN-06** | Should **credit notes** be imported, and how (Epicor's debit memo)? | Not in release 1 | Refused: "enter it manually in Epicor" (`invoice_type`) | Release 2, as Epicor's debit memo, after its own step 0 recording | Finance + project lead | Credit notes |
| **Q-FIN-07** | A **half-written invoice** (the header saved, a later step refused) is never deleted by the app. Who finishes or deletes it in AP Invoice Entry, and how quickly? | It stays unposted with a variance in the group until someone acts | The job ends IMPORT_FAILED with "finish or delete invoice X in group Y" | The user who approved it is told at once, with the invoice and group; Finance finishes or deletes it the same day. The app never deletes: a wrong lookup would then delete a real invoice | Finance | Safe import (task 15) |
| **Q-FIN-08** | **PO invoices:** may one invoice bill **part** of a receipt line, or receipts from several POs? | Step 0 billed one whole pack slip per invoice (`docs/epicor/step0-po.md`) | To decide in task 16 | Release 1: whole receipt lines from **one PO** per invoice, and the invoice net must equal the matched receipts before anything is written. Partial quantities and several POs later, each after its own step 0 recording | Finance | PO lines (task 16) |
| **Q-FIN-09** | **AP group:** does the user pick an existing open group or always get a new one? If new, how is it named, and which apply date (invoice date or today)? | Groups are how Finance batches and posts invoices | The approved invoice carries the group and apply date (`erp_resolution`); nothing is chosen by the adapter | The app writes **only into its own groups**: one per company per day, with a fixed prefix (for example `AA241226`), never a group a person made. Finance sees at a glance what the app entered and posts it as one batch, and the user doesn't pick a group. Apply date: the day of import (Finance confirms, since it sets the period). This also answers Q-EPI-02 | Finance + project lead | Review screen, dev API (task 21) |

## Epicor admin and test system (Q-EPI)

| ID | Question | Why it matters | Until answered | Proposal | Owner | Blocks |
|---|---|---|---|---|---|---|
| **Q-EPI-01** | A **separate Epicor user for the API** (both developers use `manager` today) | A group locked by another user can't be tested, and the app's writes can't be told apart from a person's | The `ActiveUserID` check is untested with a second user (known gap in `ports.py`) | Yes, before going live: a user used only by the app (for example `apassist`), with the API key bound to it. Epicor's own history then shows what the app wrote | Epicor admin + project lead | Group-lock test; production |
| **Q-EPI-02** | A group that a person only has **open on screen** shows no `ActiveUserID` (step0-non-po.md, finding 8). Should Finance always use **Lock Group**, or is there another way to see it? | The app could write into a group someone is working in | Only groups with an `ActiveUserID` are refused | Solved by Q-FIN-09's proposal: the app writes only into its own groups, where no person works | Epicor admin + Finance | Group writer |
| **Q-EPI-03** | Create the **document type `APINV`** in Document Type Maintenance (LB has none) | Attaching the PDF needs it | Attachment can't be tested | Ask the admin now, in one message with Q-EPI-04 and Q-EPI-05 | Epicor admin | Attachment (task 20) |
| **Q-EPI-04** | Add a **TRN (`TaxPayerID`) on supplier `SUP00001`** | Suppliers are matched by the TRN on the invoice | TRN matching can't be tested on the test supplier | Ask the admin now (any synthetic, valid-looking TRN) | Epicor admin | Supplier matching |
| **Q-EPI-05** | **Receive more POs** for `SUP00001` in Receipt Entry | Only PO 119, pack slip `234`, is still billable; PO 11 was entered but never received | PO tests limited to that one receipt | Ask the admin for 2–3 received POs, one with two lines (for Q-TEST-02) | Epicor admin | PO tests (tasks 16, 24) |
| **Q-EPI-06** | ~~Whose are `AGTEST-PO-001` and `AGTEST-PO-002` in group `AGTEST01`?~~ **Answered (2026-12-24): Person A's**, from early tests in REST Help. Added to Q-EPI-07 | — | — | — | Person A | Done |
| **Q-EPI-07** | **Delete the test invoices** when no longer needed: `AGTEST-PO-001`, `AGTEST-PO-002` (`AGTEST01`), `AGTEST-NP-001`, `AGTEST-TX-001`, `AGTEST-ZR-001` (`AGTEST02`), `AGTEST-PT-001` (header only, `AGTEST04`), `AGTEST-FN-PO-01` (`AGTEST05`), `AGTEST-FN-PT-01` (`AGTEST06`) | They hold receipts as "invoiced" (PO 13, PO 9) and clutter the groups | Left in Epicor, unposted | Delete them after the PO tests (tasks 16, 24), so no new test data is needed in between | Epicor admin | More PO tests |

## Not yet proven in Epicor (Q-TEST)

| ID | Question | Why it matters | Until answered | Proposal | Owner | Blocks |
|---|---|---|---|---|---|---|
| **Q-TEST-01** | Does a **foreign-currency** invoice work (`ChangeCurrencyMaster` with the rate group, an exchange rate for the day)? Needs a supplier in another currency and a rate in LB | Wrong rates give wrong AED amounts | The header writer has the code, but step 0 didn't record it | First check read-only whether LB has such a supplier and today's rate; if not, ask the admin. Then one step 0 recording | Person B | Foreign-currency invoices |
| **Q-TEST-02** | Does an invoice with **several lines** work, for non-PO and for PO? | Step 0 recorded one line per invoice | Test one in Epicor before real use (task 12 notes) | Person B records a 2-line non-PO invoice now; Person A records a 2-line PO invoice in task 16 | Person B (non-PO), Person A (PO) | Multi-line invoices |

## Security (Q-SEC)

| ID | Question | Why it matters | Until answered | Proposal | Owner | Blocks |
|---|---|---|---|---|---|---|
| **Q-SEC-01** | Are the API keys **`APAssist` and `APAssist2` disabled**? Both were exposed (in a chat and a screenshot) | A leaked key is rotated first (R-GIT-09) | Use only the newest key, kept in Windows Credential Manager | Check today in API Key Maintenance and disable both; record the date here | Person A + Epicor admin | **Now** |
