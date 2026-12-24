# Step 0: non-PO invoices (task #5)

Recorded on **2026-12-23** in the training company **LB**, through `EpicorClient` (task #6)
instead of by hand in REST Help. Owner: Person B.

Three **unposted** invoices for supplier `SUP00001` (VendorNum 1) in group `AGTEST02`:

| Invoice | Fixtures | Line | Tax | Total | Variance |
|---|---|---|---|---|---|
| `AGTEST-NP-001` | `non_po/` | 100.00 | none | 100.00 | 0.00 |
| `AGTEST-TX-001` | `non_po_tax/` | 100.00 | code 20, 5.00 | 105.00 | 0.00 |
| `AGTEST-ZR-001` | `non_po_tax_zero/` | 100.00 | code 24, 0.00 | 100.00 | 0.00 |

They are still in Epicor. Delete them by the admin's procedure when they are no longer needed.

The fixtures are in `packages/epicor_adapter/tests/fixtures/epicor/`, numbered in call order.
Each file holds `request`, `status`, `response` and `recorded`. Fields and tables that were empty
in every recording are dropped, except those the adapter checks (such as `Posted`, `DocVariance`
and an empty `APInvTax`). Bank details, the login name and
the server address are replaced.

## Call sequence

Every call is a POST. The `ds` of each answer goes into the next request.

| # | Method | Parameters besides `ds` |
|---|---|---|
| 1 | `APInvGrpSvc/GetNewAPInvGrp` | none; then set `GroupID` on the row |
| 2 | `APInvGrpSvc/OnChangeofApplyDate` | `GroupID`, `NewApplyDate` |
| 3 | `APInvGrpSvc/Update` | none |
| 4 | `APInvoiceSvc/GetNewAPInvHedInvoice` | `cGroupID` |
| 5 | `ChangeVendorID` | `ProposedVendorID`, `confirmCheck`; then set `InvoiceNum` on the row |
| 6 | `ChangeInvoiceDate` | `ProposedInvoiceDate`, `recalcAmts` |
| 7 | `ChangeInvoiceVendorAmt` | `ProposedInvoiceVendorAmt` (total including tax) |
| 8 | `UpdateMaster` | `cTableName` = `APInvHed`, `cGroupID` and the flags |
| 9 | `GetNewAPInvDtlMiscellaneous` | `iVendorNum`, `cInvoiceNum` |
| 10 | `ChangeVendorQty`, `ChangeUnitCost` | `ProposedVendorQty`; `ProposedUnitCost` |
| 11 | `UpdateMaster` | `cTableName` = `APInvDtl` |
| 12 | `UpdateMaster` (GL override) | `cTableName` = `APInvExp` |
| 13 | Tax calls below, then `UpdateMaster` | `cTableName` = `APInvTax` |
| 14 | `GetByID` | `vendorNum`, `invoiceNum` |
| 15 | `APInvGrpSvc/UnlockGroup` | `InGroupID` |

## Tax methods

| Method | Parameters besides `ds` |
|---|---|
| `GetNewAPInvTax` | `vendorNum`, `invoiceNum`, `taxCode`, `rateCode` (sent as `""`) |
| `ChangeTaxCode` | `ProposedTaxCode` |
| `ChangeRateCode` | none |
| `ChangeTaxableAmt` | `ProposedTaxableAmt` |
| `ChangeTaxAmt` | `ProposedTaxAmt` |

Rates are in `Erp.BO.SalesTaxSvc/TaxRates` (`TaxPercent`) and `SalesTRCs` (rate codes): code 20 uses
rate `5`, code 24 uses rate `0`.

## Findings

1. **Where the `ds` is.** `parameters.ds` for the methods that take a `ds`; `returnObj` for `GetByID`.
   `UnlockGroup` answers `{}`.
2. **Epicor added no tax rows itself** after the header, line or GL save. `SUP00001` has no tax
   region, so this says nothing about a supplier that has one.
3. **`ChangeTaxCode` sets the rate code, the percent and the calculated tax.** Until the save, the
   amounts are only in the `Scr*` fields (`ScrDocTaxAmt`); `DocTaxAmt` stays 0 until `UpdateMaster`.
4. **`ChangeRateCode` is not needed** when the code's default rate is right. Calling it after
   `ChangeTaxCode` doubled some calculated fields (`DocDefTaxableAmt` 100 to 200). The saved row
   was still right.
5. **⚠️ The variance check cannot see a missing 0.00 tax row.** The zero-rated invoice had variance
   0.00 before its tax row was added. The adapter must also compare the saved tax rows with the
   invoice.
6. **Default GL.** Epicor filled the line with `802003|||LB`. Overriding both `APInvExp` and
   `APInvExpTGLC` worked. `GLAccount` uses `|`; the display fields use `-`.
7. **Group lock.** Creating the group locks it to the API user. After `UnlockGroup`, neither the
   invoice's `GetByID` nor an `UpdateMaster` on it locked the group again.
8. **Opening a group in AP Invoice Entry did not lock it.** With `AGTEST02` and one of its invoices on
   screen, "In Use By" and `ActiveUserID` stayed empty. The screen has a separate **Lock Group**
   button. So an empty `ActiveUserID` does not prove that nobody is working in the group.
   A second user's **Lock Group** does fill it, see "Locked group" below.
9. **Duplicates are refused twice.** See the error texts. For an existing invoice `ValidateInvoiceID`
   answers HTTP 400, not `logAPInvFound: true`, so `EpicorClient` raises `ErpRejectedError`.

## Error texts

| Case | Call | HTTP | `ErrorMessage` |
|---|---|---|---|
| Duplicate, checked | `ValidateInvoiceID` | 400 | This invoice already exists for the selected supplier. |
| Duplicate, saved | `UpdateMaster` | 400 | The Invoice Number must be unique. |
| Group locked by another user, new invoice | `GetNewAPInvHedInvoice` | 400 | Group AGTEST02 is in use by another user. |
| Group locked by another user, unlock | `UnlockGroup` | 400 | The Group is locked by a different user. |

Fixtures: `non_po_errors/`.

## Locked group

Tested on **2026-12-24** (task #33). A second Epicor user clicked **Lock Group** on `AGTEST02`; the
API used its own login. No invoice was created or changed.

1. `ActiveUserID` held the second user's name. `IsDocumentLocked` stayed false and `LockStatus`
   said "Not Posted", so those two fields did not show this lock.
2. `create_or_open_batch` refused the group and named the holder. `release_batch` left the lock
   alone.
3. Epicor protects the lock itself: it refused a new invoice at the first call, and `UnlockGroup`
   from the API's login. The second user still held the group afterwards.
4. The names must differ. A person who signs in with the API's own login looks like the API, so
   the app needs its own Epicor user (Q-EPI-01).

## Not proven yet

- Whether Epicor accepts a new invoice while another user only has the group open on screen,
  without **Lock Group** (Q-EPI-02).
- Inactive or PayHold supplier: needs a test supplier in that state.
- A printed tax that differs from Epicor's calculation (for example 5.01). Here `ChangeTaxAmt` sent
  the amount Epicor had already calculated, so it does not show that an override is kept.
- A supplier with a tax region, and a foreign-currency invoice.
- Whether attaching a file locks the group (#20).
