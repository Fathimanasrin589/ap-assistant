# Step 0: Epicor lookup answers (task #4)

Recorded on **2026-12-23** from the training company **LB** with the `APAssistScope` API key,
using `tools/epicor_step0_lookups.py`. Every call answered **HTTP 200**.

Owner: Person A. These files are the test answers for the lookups (#8) and the duplicate check
(#13), replayed through `httpx.MockTransport`.

## What is in each file

Each file holds `request` (method, path, OData query or body; never headers), `status`, the
trimmed `response`, and `recorded`.

They were cleaned with `tools/epicor_clean_step0.py`:

- **Rows trimmed.** A few rows per answer.
- **Server address replaced** with `https://epicor.example/server`.
- **Anonymised.** Real people's and companies' names were replaced (suppliers 2–3, company
  names, GL segment names, the user holding a group lock is now `clerk.one`).
- **Tax codes cut to the useful fields.** The full answer has about 80 fields per code.

The raw answers stay outside the repo: the LB training company contains real data.

| File | Call | Rows kept |
|---|---|---|
| `01_companies.json` | `POST Ice.Lib.BOReaderSvc/GetList` (Ice:BO:Company) | all 5 (names anonymised) |
| `02_vendors_list.json` | `GET Erp.BO.VendorSvc/Vendors` | SUP00001 + 2 anonymised |
| `03_vendor_by_id.json` | `GET Vendors?$filter=VendorID eq 'SUP00001'` | 1 |
| `04_currencies.json` | `GET Erp.BO.CurrencySvc/Currencies` | AED, USD, EUR, JPY |
| `05_groups.json` | `GET Erp.BO.APInvGrpSvc/APInvGrps` | 4 free + 1 locked |
| `06a_invoices_sample.json` | `GET Erp.BO.APInvoiceSvc/APInvoices` | 3 |
| `06b_duplicate_found.json` | `GET APInvoices?$filter=VendorNum … and InvoiceNum …` | 1 |
| `06c_duplicate_not_found.json` | the same, with a number that doesn't exist | 0 |
| `06d_validate_invoice_id.json` | `POST Erp.BO.APInvoiceSvc/ValidateInvoiceID` | — |
| `07_receipts_uninvoiced.json` | `GET Erp.BO.ReceiptSvc/RcvDtls` | 3 |
| `08_open_pos.json` | `GET Erp.BO.POSvc/POes?$expand=PODetails` | 3 |
| `09_gl_expense_accounts.json` | `GET Erp.BO.GLAcctDispSvc/GLAcctDisps` | 2 revenue + 4 expense |
| `10_gl_segments.json` | `GET Erp.BO.COASegValuesSvc/COASegValues` | 3 department + 3 product |
| `11_tax_codes.json` | `GET Erp.BO.SalesTaxSvc/SalesTaxes` | all 12, 6 fields |
| `12_doc_types.json` | `GET Ice.BO.DocTypeSvc/DocTypes` | 0 |

## Findings (read these before coding #8 and #13)

1. **Test supplier.** `SUP00001` "Supplier Test01", VendorNum `1`, currency `AED`, terms
   `Term`. It has **no TRN** (`TaxPayerID` empty) and **no tax region**. The admin still has
   to add a TRN before TRN matching can be tested.
2. **Currency codes.** Epicor's own `CurrencyCode` differs from the ISO `CurrencyID`: `0` =
   USD, `1` = EUR, `10` = JPY; `AED` = AED. The ISO-to-Epicor mapping is needed, as the guide
   says.
3. **Groups.** Reading `APInvGrps` with `$select` does not lock anything. One group (`Test`)
   was held by a user at the time: a real example of the locked-group case.
4. **Duplicate check.** The `APInvoices` filter on `VendorNum` + `InvoiceNum` finds an
   existing invoice and returns nothing for an unknown number. `ValidateInvoiceID` answers
   `{"parameters": {"intVendorNum": 1, "logAPInvFound": false}}` (the RPC alternative).
   Earlier test invoices already exist for SUP00001 (groups `AGTEST01`, `AP202614`), so the
   duplicate check matters even on the training company.
5. **Receipts.** SUP00001 has uninvoiced receipts (PO 11, pack slips `11-1`…).
   `ReceiptDate` comes back empty because they were **never received**, so Epicor can't bill
   them; the lookup now asks for received lines only (`docs/epicor/step0-po.md`, finding 1).
6. **⚠️ "Expense" GL accounts.** The guide's filter `CatType eq 'I'` also returns **revenue**
   accounts (13 of 50 had `NormalBalance = 'C'`). The adapter must keep only
   `NormalBalance = 'D'` (filtering in OData answered 400 according to the guide).
   `GLAcctDisp1` is empty and `GLAccount` holds the natural account only (e.g. `401101`);
   the full account is built from the segments.
7. **GL segments.** Segment 2 (department, 64 values) and 3 (product, 36 values). The
   100-row `$top` cut the list, so the adapter must page.
8. **⚠️ Tax codes carry no rate.** The rate lives in another table (to find for #8). Purchase
   codes: `20` fully recoverable, `21` partial, `23` blocked, `24` zero-rated purchase,
   `25` exempt purchase, `26` out of scope, `90` reverse charge (also `5` "Stantard"). Sales
   codes `10`–`14` must not be offered for AP invoices. **`EnableRevCharge` is false even on
   code 90**, so reverse charge must be recognised by a configured code list, not by the flag.
9. **⚠️ No document types.** `DocTypes` is empty: the admin must create `APINV` before PDF
   attachments (#20) can work.

## Access scope test (2026-12-22)

With the `APAssistScope` key:

- a service **not** in the scope (`Erp.BO.CustomerSvc`) answered **401**;
- an RPC method **not** in the scope (`Erp.BO.APInvoiceSvc/GetList`) answered **401**;
- but an OData read on a scoped service (`GET Erp.BO.APInvoiceSvc/List`) answered **200**.
  OData reads are checked by service only. Whether OData **deletes** are blocked is not
  tested yet: our adapter never calls them.

## Re-recording

1. `uv run python tools/save_epicor_connection.py` (once; asks for the secrets hidden).
2. `uv run python tools/epicor_step0_lookups.py <folder outside the repo> [--vendor-id ...]`
3. `uv run python tools/epicor_clean_step0.py <that folder> packages/epicor_adapter/tests/fixtures/epicor/lookups`
4. Search the fixtures for real names before committing; the cleaner only knows today's data.
