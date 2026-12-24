# Step 0: PO invoices (task #14)

Recorded on **2026-12-23** in the training company **LB** with `tools/epicor_step0_po.py`, and
cleaned into fixtures with `tools/epicor_clean_step0_calls.py`. Owner: Person A.

Two **unposted** invoices for supplier `SUP00001` (VendorNum 1), each in its own group, billing
one received pack slip:

| Invoice | Group | Fixtures | Receipt | Tax | Total | Variance |
|---|---|---|---|---|---|---|
| `AGTEST-FN-PO-01` | `AGTEST05` | `po/` | PO 13, pack slip `13-1`, 25 × 400.00 | none | 10,000.00 | 0.00 |
| `AGTEST-FN-PT-01` | `AGTEST06` | `po_tax/` | PO 9, pack slip `9`, 20 × 200.00 | code 20, 200.00 | 4,200.00 | 0.00 |

A first attempt left a header-only invoice, `AGTEST-PT-001` in `AGTEST04` (variance −5,250.00),
because PO 11 could not be billed (finding 1). Its refusals are in `po_errors/`. All three
invoices are still in Epicor. Delete them by the admin's procedure when they are no longer
needed. Until then, PO 13 and PO 9 are no longer billable.

The fixtures are in `packages/epicor_adapter/tests/fixtures/epicor/`, numbered in call order,
in the same format as the non-PO ones (`step0-non-po.md`). Each folder also holds the reads
around the invoice (supplier, receipts, duplicate and group checks) and `compare.json`, which
compares the receipt lookup with Epicor's billing list. The client's company name in
`vrPONumShipName` is replaced with `Company LB`. `tests/test_step0_po_fixtures.py` checks the
findings below against the fixtures.

## Call sequence

The header is written with the non-PO calls (`step0-non-po.md`, calls 1–8). Then:

| # | Method | Parameters besides `ds` |
|---|---|---|
| 9 | `GetAPUninvoicedReceipts` | `ds` = `{}`, `InVendorNum`, `InInvoiceNum`, `InPONum` |
| 10 | `GetAPUninvoicedReceiptLines` | `VendorNum`, `PurPoint` = `""`, `PackSlip`, `isFirstReceipt` = `true`, `InvoiceNum`, `InPONum` |
| 11 | set `SelectLine = true`, `RowMod = "U"` on the pack slip's rows in `APUninvoicedRcptLines` | |
| 12 | `SelectUninvoicedRcptLines` | `InVendorNum`, `InPurPoint` = `""`, `InPONum`, `InPackSlip`, `InDropShip` = `false`, `InvoiceNum`, `InGRNIClearing` = `false` |
| 13 | `InvokeInvoiceSelectedLines` | none |
| 14 | `GetByID` | `vendorNum`, `invoiceNum` |
| 15 | Tax: the non-PO tax calls, then `UpdateMaster` | `cTableName` = `APInvTax` (only with tax) |
| 16 | `GetByID` | `vendorNum`, `invoiceNum` |
| 17 | `APInvGrpSvc/UnlockGroup` | `InGroupID` |

Calls 9–13 use their **own tableset**: the billing tableset starts as `{}` and is passed from
call to call. It is not the invoice's tableset. The tax calls use the tableset from call 14.

## Findings

1. **⚠️ Only received receipts can be billed.** `RcvDtls` with `Invoiced eq false` also lists
   receipt lines that were entered but never received: PO 11's pack slips `11-1`…`11-3` have no
   `ReceiptDate`. Epicor's billing list for PO 11 was empty, and asking for the lines of `11-2`
   was refused with **"Invalid Uninvoiced Receipt."** The receipt lookup must also filter
   `Received eq true`, or the review screen offers receipts that the import can't bill.
   **Fixed:** `list_uninvoiced_receipts` filters `Received eq true and Invoiced eq false` and
   skips any row not marked received.
2. **The billing list needs the saved header.** `GetAPUninvoicedReceipts` before the header's
   `UpdateMaster` is refused with **"Invalid AP Invoice."** So Epicor can't check a receipt
   before anything is written. When nothing can be billed, it answers 200 with empty tables,
   not an error.
3. **The pack slip's line comes twice.** `GetAPUninvoicedReceiptLines` returned two identical
   rows for one receipt line (`13-1/1`, `9/1`). Both were marked. Epicor then answered one
   with `RowMod` `D` and one with `U`, put one row in `APSelectedRcptLines`, and billed **one**
   invoice line. Task #16 must match rows by `PackSlip` + `PackLine` and must not count rows
   as lines. **Why:** `GetAPUninvoicedReceipts` already returns the first pack slip's lines in
   `APUninvoicedRcptLines`, and `GetAPUninvoicedReceiptLines` adds them again. Task #16 marks
   every copy and checks `APSelectedRcptLines` before saving.
4. **`InvokeInvoiceSelectedLines` saves the lines.** No `UpdateMaster` is needed. Its answer
   holds only the totals (`APReceiptTotals.DocSelectedTotal`) and empty billing tables, so
   `GetByID` is needed to see the lines. It is a write: an unknown outcome is ambiguous.
5. **Epicor fills the receipt line itself.** `LineType` `R`, `PONum`/`POLine`/`PORelNum`,
   `PackSlip`/`PackLine`, quantity and unit cost come from the receipt, the description from
   the PO line. The GL is **Purchase Accruals `222005|||LB`**, set by Epicor. The adapter
   chooses no GL for a PO line.
6. **The variance is 0.00 when the header total equals the receipts plus the tax.** Header
   total 10,000.00 against a 10,000.00 receipt; 4,200.00 against 4,000.00 + 200.00.
7. **A missing standard tax row shows in the variance.** Before its tax row, `AGTEST-FN-PT-01`
   had variance −200.00. (A missing 0.00 row can't show: `step0-non-po.md` finding 5.)
8. **Tax works as for non-PO.** `ChangeTaxCode` with `20` set rate code `5` and 5%;
   `ChangeTaxableAmt` 4,000.00 and `ChangeTaxAmt` 200.00 gave a saved row with `Manual` true.
9. **`REFPONum` is not needed.** It stayed `0` from `GetNewAPInvHedInvoice` to the final
   `GetByID`, and the receipt billing worked without it. The header writer doesn't need to set it.
10. **The receipt leaves the lookup at once.** Right after billing, on the **unposted**
    invoice, `RcvDtls` with `Invoiced eq false` no longer listed the pack slip. A second
    invoice for the same receipt can't be prepared from the lookup.
11. **The group lock.** After `UnlockGroup`, the group's `ActiveUserID` was empty, as for
    non-PO.
