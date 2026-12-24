# Step 0: attaching the invoice PDF (task #20)

Recorded on **2026-12-24** in the training company **LB** with `tools/epicor_step0_attach.py`, and
cleaned into fixtures (`tests/fixtures/epicor/attach/`) with `tools/epicor_clean_step0_calls.py`.
Owner: Person A.

A **synthetic** one-page PDF (610 bytes, "AP Assistant step 0 test attachment"; no real invoice)
was attached to the unposted test invoice `AGTEST-FN-PO-01` (group `AGTEST05`). It is still in
Epicor; it goes when the test invoice is deleted (Q-EPI-07).

## Setup made for testing

LB had no attachment storage at all (step 0 lookups, finding 9). For testing, Person A created
(Q-EPI-03):

| Screen | Record | Settings |
|---|---|---|
| Attachment Type Maintenance | an attachment type | Storage Type **File System**, Transfer Type *File Transfer Using Service*, Enabled, Company Default |
| Document Type Maintenance | `APINV`, "AP invoice" | Storage Type *File System Document*, Base URL `C:\EpicorData\Attachments`, **not** reserved for specific tables |
| API Access Scope `APAssistScope` | `Ice.BO.Attachment` | method `UploadFileToDocTypeStorage` |
| | `Erp.BO.APInvoice` | methods `GetNewAPInvHedAttch`, `Update` |

Document Type Maintenance first refused with "You must first configure attachment types before
setting up document types." There was no *Database* storage type to choose; *Link* stores only a
reference and *ECM* or *SharePoint* need their own setup. A document type **reserved for specific
tables** (Receipt, Shipment) can't be used on AP invoices. Production needs its own decision
about storage.

## Call sequence

The parameters come from Epicor's REST Help (`/api/swagger/v2/methods/<service>.json`);
`ICE.BO.AttachmentTransfer` (also offered) only moves attachments between storages and is not
needed.

| # | Method | Parameters | Answer |
|---|---|---|---|
| 1 | `Ice.BO.AttachmentSvc/UploadFileToDocTypeStorage` | `docTypeID`, `parentTable` = `APInvHed`, `fileName`, `data` (base64), `metadata` = `{}` | `returnObj`: the stored path |
| 2 | `Erp.BO.APInvoiceSvc/GetByID` | `vendorNum`, `invoiceNum` | the invoice tableset |
| 3 | `GetNewAPInvHedAttch` | `ds`, `vendorNum`, `invoiceNum` | a new `APInvHedAttch` row |
| 4 | set `FileName` (the stored path), `DocTypeID`, `DrawDesc` on the new row | | |
| 5 | `Update` | `ds` | the saved tableset |

## Findings

1. **The upload answers with the full stored path:**
   `C:\EpicorData\Attachments\LB\APInvHed\<fileName>`. Epicor adds folders for the company and
   the table and **keeps the file name it is given**.
2. **⚠️ So the file name must be unique per invoice.** Two suppliers' invoices with the same
   number would otherwise share one file. The adapter stores it as `V<vendor>-<invoice>.pdf`
   (`stored_file_name`), with only letters, digits, `.`, `_` and `-`; the original name goes in
   the description.
3. **The new attachment row carries only its keys** (`Company`, `VendorNum`, `InvoiceNum`,
   `RowMod` A). `FileName` is the path the upload returned; after `Update` Epicor numbers it
   (`DrawingSeq` 1, `XFileRefNum` 1).
4. **`Update` needs the whole invoice tableset** from `GetByID` (30 tables), and answers with it.
5. **Saving the attachment did not lock the group** (`ActiveUserID` stayed empty). The import
   attaches before it unlocks anyway.
6. **The base path exists on the server.** `C:\EpicorData\Attachments` was accepted at the first
   upload.
