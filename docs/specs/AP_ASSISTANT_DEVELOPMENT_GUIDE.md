# AP Assistant — Architecture, Epicor AP Process & Implementation Guide

**Project Name:** `ap-assistant`  
**Target MVP ERP:** Epicor Kinetic REST API v2 (Company `LB`, Plant `MfgSys`) via a replaceable ERP adapter  
**Target UIs:** Microsoft Teams Bot (`ap_teams`) and any separate Web/Portal UI (`ap_web`) via a UI-agnostic Orchestrator HTTP API  
**Scope:** Standard ERP invoice fields only (custom `*_c` user-defined fields are excluded).  
**Format:** Self-contained architecture, manual Epicor process walkthrough, JSON extraction contract, validation plan, and verified Epicor Kinetic REST API v2 reference.

---

## 1. System Overview & Core Design Goals

**AP Assistant** automates vendor invoice intake and ERP entry:

1. A user uploads or shares a vendor invoice (PDF or image) in **Microsoft Teams** or a separate **Web UI**.
2. An **external AP Invoice Extractor** service converts the document into a normalized JSON payload (`ExtractionResult`).
3. A pure **Validation Engine** checks schema, confidence, arithmetic, duplicates, and live ERP master data.
4. When fields are missing from the invoice or require accounting decisions (such as selecting an AP Batch, matching a PO/Receipt, or picking an Expense GL Account), the UI renders interactive prompts populated live from the ERP.
5. Once confirmed, the **ERP Adapter** writes the balanced (`0.00` variance) **unposted** invoice and attaches the original document inside the ERP, then releases any batch lock.

### Key Architectural Guarantees
- **Separate, Replaceable Frontend:** Microsoft Teams (`ap_teams`) is strictly a thin HTTP client with zero business logic. A standalone Web UI (`ap_web`) or any other client connects to the exact same `ap_orchestrator` HTTP endpoints.
- **Replaceable ERP Backend:** Every data model, state, validation rule, and API DTO in the core system uses ERP-neutral names (`batch_id`, `vendor_ref`, `po_reference`, `receipt_match`, `gl_allocations`). Epicor Kinetic is implemented inside `ap_epicor` behind an abstract `ErpAdapter` port; swapping to another ERP (such as SAP, NetSuite, or Dynamics 365) requires only a new adapter package.
- **Extractor Independence:** While the external AP Invoice Extractor is under development, the team can build and verify the entire system end-to-end using a local JSON simulator (`ap_extractor_sim`) and JSON uploads.

---

## 2. How AP Invoices Work in Epicor Kinetic (Business Process & UI Guide)

### 2.1 Core Epicor AP Concepts

| Concept | Epicor Identifier | How It Works | Integration Impact |
|---|---|---|---|
| **Company & Site (Plant)** | `Company` (`LB`), `Plant` (`MfgSys`) | Every ERP entity belongs to a legal **Company** (`LB`) and operating **Site/Plant** (`MfgSys`). Both are passed in the `CallSettings` HTTP header on every request. | API requests fail or hit the wrong entity if `CallSettings` omits `Company` or `Plant`. |
| **AP Invoice Group (Batch)** | `APInvGrp` (`GroupID`) | In Epicor, invoices are never created loose—they always live inside an unposted batch called a **Group**. Each Group carries an **Apply Date** (`ApplyDate`), which determines the GL **Fiscal Year** and **Fiscal Period** (e.g., `2026/12` on calendar `Main`). | Every import must either open an existing unposted Group or create a new one before adding an invoice header. |
| **Group Locking** | `ActiveUserID` | Epicor allows only **one user session at a time** to edit a Group. Opening a Group stamps `ActiveUserID` with that user's ID, blocking other AP clerks from opening or posting it until unlocked. | Always call `UnlockGroup` in a `finally` block after importing, and never use `GetByID` just to inspect a Group (it silently re-locks the Group). |
| **Invoice Entry vs. Posting** | `Posted = false` | **Invoice Entry** stages and validates the invoice inside a Group. **Posting** (`PrePostGroupInvoices`) permanently writes accounting journals to the General Ledger and AP Subledger. | AP Assistant **only enters unposted invoices** (`Posted = false`). Finance teams review and post batches directly inside Epicor. |
| **Supplier Identifiers** | `VendorNum` (int), `VendorID` (str) | `VendorID` is the human-facing supplier code (e.g., `SUP00001`), while `VendorNum` is Epicor's internal database key (e.g., `1`). Tax ID / TRN is stored in `TaxPayerID`. | Epicor enforces strict uniqueness on `(Company, VendorNum, InvoiceNum)` across both posted and unposted invoices. |
| **Document vs. Base Currency** | `Doc*` fields & `CurrencyCode` | Company `LB` keeps its accounting books in base currency `AED`. Foreign-currency invoices store transaction amounts in `Doc*` fields (e.g., `DocInvoiceAmt` in `USD`) and converted home amounts in base fields (`InvoiceAmt` in `AED`). | In `LB`, base currency uses `CurrencyCode = "AED"`, while foreign currencies use numeric internal codes (`"0"`=`USD`, `"1"`=`EUR`, `"2"`=`GBP`). Always map ISO `CurrencyID` → `CurrencyCode` via `CurrencySvc`. |
| **PO Receipt vs. Non-PO Expense** | `LineType = "R"` vs. `"M"` | **PO Receipt Billing (`R`)** links an invoice to a Purchase Order and Goods Receipt. When goods were received at the warehouse, Epicor credited a temporary accrual account (**Purchase Accruals / GRNI `222005`**); invoicing the receipt clears that accrual automatically. **Non-PO Miscellaneous (`M`)** invoices have no PO/receipt and are coded directly to an Expense GL Account. | PO invoices hit `222005` automatically via Receipt Billing methods; Non-PO invoices require an Expense GL Account + Cost Center segments. |
| **Chart of Accounts (COA)** | `COACode = "Main"` | Company `LB` uses a 4-segment GL structure: **`NaturalAccount - Department - Product - Company`** (stored pipe-delimited as `601090\|80001\|2005\|LB` and displayed hyphenated as `601090-80001-2005-LB`). | Used to code Non-PO expenses to the right expense account, department, and entity. |
| **Two-Level Variance (`0.00`)** | `DocInvoiceVariance`, `APInvDtl.DocVariance` | Epicor validates two separate balances:<br>1. **Header Variance** = `InvoiceVendorAmt` (grand total) − (`Sum of Lines` + `Tax`).<br>2. **Line Variance** = `Line Extended Cost` − `Sum of GL Distributions`. | Both Header Variance and every Line Variance **must equal `0.00`** before an invoice is ready for posting. |

---

### 2.2 Step-by-Step: Manual AP Invoice Entry in Epicor Kinetic UI

This is the exact workflow an AP clerk follows inside Epicor Kinetic without automation.

**Menu Path:** `Financial Management → Accounts Payable → General Operations → AP Invoice Entry`

#### Step 1 — Open or Create an AP Group
1. Open **AP Invoice Entry**.
2. Click the **Group** search icon to open an existing unposted, unlocked Group (where `Active User` is empty), **or** click **New Group**, enter a `Group ID` (e.g., `AP20261216`), and set the **Apply Date**.
3. Epicor looks up the Fiscal Year and Fiscal Period from Fiscal Calendar `Main` and locks the Group to your user (`ActiveUserID`).

#### Step 2 — Create a New Invoice Header
1. On the Invoices toolbar inside the Group, click **`+ New` → `New Invoice`**.
   *(Other document types in this menu: `New Debit Memo` for supplier credit notes, `New Bill of Exchange`, `Recurring Invoice`, `Correction Invoice`, and `Cancellation Invoice`.)*

#### Step 3 — Select the Supplier
1. Click the **Supplier ID** search field and find the vendor by Name, Supplier ID, or Tax ID (`TaxPayerID` / TRN).
2. When a supplier is selected, Epicor automatically populates:
   - Internal `VendorNum` and billing address
   - Payment Terms (`TermsCode`, e.g., `30D`)
   - Default Currency (`CurrencyCode`)
   - Default Tax Region (`TaxRegionCode`)
   - Default Expense GL Control account (used later for Non-PO lines)

#### Step 4 — Enter Header Fields
1. **Invoice Number (`InvoiceNum`):** Enter the supplier's invoice number exactly as printed. Epicor immediately validates that `(VendorNum, InvoiceNum)` does not already exist.
2. **Invoice Date (`InvoiceDate`):** Enter the document date. Epicor calculates the **Due Date** automatically from `TermsCode`.
3. **Currency:** Confirm or change the invoice currency if the PDF differs from the supplier's default.
4. **Invoice Amount (`InvoiceVendorAmt`):** Enter the **grand total** printed on the invoice (including tax). Until lines are added, Epicor displays a Header Variance of `-InvoiceVendorAmt`.
5. **PO Reference (Optional):** If the invoice references a Purchase Order, note or enter the PO number.

#### Step 5 — Add Invoice Lines
Choose the path matching the invoice:

- **Path A — PO-Based Invoice (Receipt Billing, `LineType = "R"`):**
  *Prerequisite:* The PO must be **Approved** and the goods/services must already be received in **Receipt Entry** (creating an uninvoiced packing slip).
  1. Go to **Lines / Actions → `Receipt Line(s)`** (or **Add Receipt Line**).
  2. Filter by **PO Number** (or view all uninvoiced receipts for that supplier).
  3. Select the matching **Packing Slip / Receipt Line(s)** (`PackSlip`, `PackLine`, `PartNum`, `Qty`, `UnitCost`) and confirm.
  4. Epicor automatically creates detail line(s) (`LineType = "R"`) and assigns the GL Distribution to **Purchase Accruals (`222005|||LB`)** so no manual Expense GL selection is needed.

- **Path B — Non-PO Invoice (Miscellaneous Expense, `LineType = "M"`):**
  1. Go to **Lines → `+ New` → `New Miscellaneous Line`**.
  2. Enter **Description**, **Vendor Qty** (e.g., `1`), and **Unit Cost** (the pre-tax line amount), then click **Save**.
  3. Saving the line causes Epicor to **automatically generate** a GL Distribution row (`APInvExp`) for 100% of the line cost using the supplier's default GL control (for example, `802003|||LB`).
  4. Open the line's **GL Distribution** panel and replace that default account with the actual **Expense GL Account** + **Department / Product segments** (e.g., `601090-80001-2005-LB`), or split the amount across multiple GL rows so the allocations equal the line total, then click **Save**.

##### All Invoice Line Creation Modes Available in Epicor UI
Beyond the two primary flows above, Epicor's *AP Invoice Entry* screen (`Erp.BO.APInvoiceSvc`) supports additional specialized line types when business scenarios require them:

| UI Line Option | Epicor Type / Method | When It Is Used |
|---|---|---|
| **Receipt Line(s)** *(Primary PO)* | `LineType = "R"` (`InvokeInvoiceSelectedLines`) | Goods/services were received against an approved PO in Receipt Entry. |
| **Miscellaneous Line** *(Primary Non-PO)* | `LineType = "M"` (`GetNewAPInvDtlMiscellaneous`) | Direct expense invoice with no PO (utilities, consulting, rent, travel). |
| **Unreceived PO Line(s)** | `GetNewAPInvDtlUnreceived` | Supplier billed an approved PO line before warehouse Receipt Entry occurred. |
| **Drop Shipment Receipt Line(s)** | `GetAPUninvoicedDropShipmentLines` | Supplier shipped directly to a customer (`Drop Ship` PO receipt). |
| **Job Miscellaneous Line(s)** | `GetNewAPInvDtlJobMiscellaneous` | Non-PO subcontract/expense cost charged directly to a manufacturing Job. |
| **Advance Billing / Prepayment** | `GetNewAPInvDtlAdvance` | Upfront deposit or advance payment invoice linked to a PO. |
| **Asset Addition Line** | `GetNewAPInvDtlAsset` | Capital expenditure / fixed asset purchase linked to Asset Management. |
| **DMR Credit Line** | `GetNewAPInvDtlDMRCredit` | Credit note against rejected/returned material (`DebitMemo`). |
| **Header / Line Misc Charges** | `GetNewHdrCharge`, `GetNewAPInvMsc` | Freight, customs duty, or landed costs added to the invoice header or line. |

#### Step 6 — Verify or Enter Tax (VAT)
1. Open **Header → Tax**.
2. If VAT applies and Epicor has not auto-calculated it via `TaxRegionCode = "AP"`, add or verify the manual tax row (e.g., Tax Code `20` *Pur- Fully Recoverable*, Rate `5%`, Taxable Amount, Tax Amount) so `Lines + Tax == Header Invoice Amount`.

#### Step 7 — Attach Original Invoice PDF / Image
1. Open **Header → Attachments**.
2. Click **`+ New`**, select the **Document Type** (configured in *Document Type Maintenance*), browse/upload the invoice PDF or image, enter a description, and click **Save**.

#### Step 8 — Confirm Zero Variance & Release the Group
1. Verify **Header Variance = `0.00`** and every **Line Variance = `0.00`**.
2. Leave the invoice **unposted** and exit the Group / close **AP Invoice Entry** so Epicor clears your user lock (`ActiveUserID = ""`), allowing Finance to review and post the batch.

---

### 2.3 How Epicor's REST API Mirrors the UI (`Tableset`, `RowMod`, `Change*`)

When automating Epicor Kinetic via REST API v2 (`/api/v2/odata/{Company}/{Service}/...`), three Epicor-specific mechanics explain the API call sequence:

1. **Tablesets (`ds`):** Epicor Business Objects (`Erp.BO.APInvoiceSvc`) operate on a nested JSON bundle called a **Tableset** (`ds`) containing `APInvHed`, `APInvDtl`, `APInvExp`, `APInvExpTGLC`, `APInvTax`, and `APInvHedAttch` arrays—not isolated single-table payloads.
2. **Row Modification Flags (`RowMod`):** Each row inside a Tableset carries `RowMod`:
   - `""` = unchanged
   - `"A"` = newly added (returned by `GetNew*` methods)
   - `"U"` = modified (must be set before sending updates to `UpdateMaster`)
   - `"D"` = marked for deletion
3. **`Change*` Methods & `TGLC`:** Assigning JSON fields directly does not run Epicor's UI field-change triggers. Calling `ChangeVendorID`, `ChangeInvoiceDate`, `ChangeVendorQty`, and `ChangeUnitCost` runs the exact server-side defaults and due-date/currency calculations as the UI. Likewise, Epicor mirrors every GL allocation in a Transaction GL Control table (`APInvExpTGLC`); overriding a GL account requires updating **both** `APInvExp` and `APInvExpTGLC` with `RowMod = "U"`.

---

## 3. Decoupled Architecture (`ap-assistant`)

`ap-assistant` is structured as a Python `uv` workspace with strict unidirectional package boundaries enforced via `import-linter`:

```text
┌──────────────────────┐   HTTP (JSON)   ┌───────────────────────────────── ap-assistant ──────────────────────────────────┐
│  MICROSOFT TEAMS     │ ──────────────▶ │  ap_orchestrator (FastAPI + State Machine + Use Cases)                          │
│  ap_teams (cards)    │ ◀────────────── │      │              │              │              │              │              │
└──────────────────────┘                 │      ▼              ▼              ▼              ▼              ▼              │
┌──────────────────────┐   HTTP (JSON)   │  ap_storage    ap_validator  ap_extractor_   ap_audit       ap_epicor           │
│  SEPARATE WEB UI     │ ──────────────▶ │  (files,       (pure L1/L2   client          (jobs, hash-   (implements         │
│  ap_web (React/etc.) │ ◀────────────── │   SHA-256)      + DUP)        │               chained log)   ErpAdapter)        │
└──────────────────────┘                 └───────────────────────────────┼──────────────────────────────────┼──────────────┘
                                                                         │ HTTPS POST /v1/extract           │ HTTPS / REST
                                                                         ▼                                  ▼
                                                         ┌──────────────────────────┐       ┌──────────────────────────────┐
                                                         │ EXTERNAL AP EXTRACTOR    │       │ ERP SYSTEM (Pluggable)       │
                                                         │ (Separate project)       │       │ 1st: Epicor Kinetic REST v2  │
                                                         │ Non-AI + AI → Normalize  │       │ Future: SAP / NetSuite / D365│
                                                         │ (Local dev: ap_extractor │       └──────────────────────────────┘
                                                         │  _sim on :8101)          │
                                                         └──────────────────────────┘
```

### 3.1 Package Responsibilities & Dependency Rules

| Package | Path | Owns | May Import | Must Never |
|---|---|---|---|---|
| **`ap_core`** | `packages/core` | `CanonicalAPInvoice`, `ExtractionRequest`/`Result`, abstract `ports.py` (`ErpAdapter`, `ExtractorClient`, `FileStore`, `JobStore`, `AuditLog`), `Decimal` money helpers, `errors.py`, HTTP DTOs (`api.py`), JSON schema exporter | Standard lib + `pydantic` only | Import any other `ap_*` package, HTTP clients, SQL, or contain ERP/UI-specific terms |
| **`ap_validator`** | `packages/validator` | Pure rules `L1-01..07`, `L2-01..08`, `DUP-01..02`, missing-field gap detector (`MissingFieldPrompt`), confidence scoring, routing (`recommend_next_step`) | `ap_core` | Perform network/DB I/O, mutate inputs, or execute state transitions |
| **`ap_storage`** | `packages/storage` | Write-once local/blob file store + SHA-256 fingerprinting | `ap_core` | Mutate stored bytes or trust raw filenames as paths |
| **`ap_audit`** | `packages/audit` | SQLAlchemy `jobs` table (`version` optimistic lock), append-only hash-chained `audit_events`, `imported_invoices` history | `ap_core` | Update/delete audit rows or hold ERP-specific columns |
| **`ap_extractor_client`** | `packages/extractor_client` | `HttpExtractorClient` (`POST /v1/extract`) + `FixtureExtractorClient` for unit tests | `ap_core` | Parse PDFs/images or accept unknown contract fields |
| **`ap_extractor_sim`** | `packages/extractor_sim` | Local HTTP `:8101` simulator reading sample JSON fixtures for end-to-end development before Extractor finishes | `ap_core` | Contain OCR/LLM logic |
| **`ap_epicor`** | `packages/epicor_adapter` | `EpicorAdapter` implementing `ErpAdapter` (`APInvGrpSvc`, `APInvoiceSvc`, `VendorSvc`, `ReceiptSvc`, `POSvc`, `GLAcctDispSvc`, `COASegValuesSvc`, `CurrencySvc`, `AttachmentSvc`) + `ConnectionStore` | `ap_core` | Auto-retry mutations (`POST`), log secrets, or be imported by `ap_core`/`ap_validator`/`ap_teams` |
| **`ap_orchestrator`** | `packages/orchestrator` | FastAPI HTTP API (`app.py`), `workflow.py` state machine, use cases, `ErpAdapterRegistry`, background worker | All leaf `ap_*` packages (in `wiring.py` only) | Contain ERP payload formats, validation math, or UI-specific card payloads |
| **`ap_teams`** | `packages/teams` | MS Teams Bot + Adaptive Card renderer consuming `JobView` and `ResolutionForm` over HTTP | `ap_core` (HTTP DTOs only) | Import `ap_orchestrator` or `ap_epicor`, or make business/validation decisions |
| **`ap_web`** *(Separate UI)* | Separate repo or `apps/web` | Standalone Web/Portal UI calling the exact same `ap_orchestrator` REST endpoints as `ap_teams` | HTTP REST client | Bypass `ap_orchestrator` to call ERP or DB directly |

### 3.2 Replaceable UI Design (Teams as One Thin Frontend)

`ap_teams` contains **zero business logic** and communicates solely over HTTP with `ap_orchestrator`:
- When the user uploads a file in Teams, the bot downloads the attachment bytes and posts them to `POST /jobs/{job_id}/file`.
- `ap_orchestrator` returns a UI-neutral `JobView` containing `state`, `allowed_actions[]`, `validation_report`, and structured `missing_prompts[]` (each specifying field key, label, input type, and lookup endpoint or options).
- **Teams** renders those prompts as Adaptive Cards (`Input.Text`, `Input.Date`, `Input.ChoiceSet`), while a **separate Web UI (`ap_web`)** renders HTML/React form controls and searchable dropdowns from the exact same endpoints.

### 3.3 Replaceable ERP Design (`ErpAdapter` Port & Neutral Models)

Every model and port in `ap_core` is strictly ERP-neutral:

```python
# packages/core/src/ap_core/ports.py
@runtime_checkable
class ErpAdapter(Protocol):
    target_erp: TargetErp  # EPICOR | SAP | NETSUITE | DYNAMICS365

    # Pre-import live lookups (used by Validator L2 + UI Dropdowns)
    async def list_companies(self) -> Sequence[ErpCompany]: ...
    async def get_currencies(self, company: str) -> Sequence[ErpCurrency]: ...
    async def search_vendors(
        self,
        company: str,
        *,
        tax_id: str | None = None,
        name_query: str | None = None,
        code: str | None = None,
        limit: int = 25,
    ) -> Sequence[ErpVendor]: ...
    async def list_open_batches(self, company: str, *, limit: int = 20) -> Sequence[ErpBatch]: ...
    async def list_open_pos(
        self, company: str, vendor_internal_id: str
    ) -> Sequence[ErpPurchaseOrder]: ...
    async def list_uninvoiced_receipts(
        self, company: str, vendor_internal_id: str, po_number: str | None = None
    ) -> Sequence[ErpReceiptLine]: ...
    async def list_expense_gl_accounts(self, company: str) -> Sequence[ErpGlAccount]: ...
    async def list_dimension_values(
        self, company: str, dimension_index: int
    ) -> Sequence[ErpDimensionValue]: ...
    async def list_tax_codes(self, company: str) -> Sequence[ErpTaxCode]: ...
    async def list_doc_types(self, company: str) -> Sequence[ErpDocType]: ...

    # Duplicate & safe-recovery lookup
    async def find_duplicate_invoice(
        self, company: str, vendor_internal_id: str, invoice_number: str
    ) -> ImportedInvoiceRef | None: ...

    # Import primitives
    async def create_or_open_batch(
        self, company: str, batch_id: str, apply_date: date
    ) -> ErpBatch: ...
    async def import_ap_invoice(
        self, invoice: CanonicalAPInvoice, *, correlation_id: str
    ) -> SubmittedInvoiceImport: ...
    async def attach_invoice_document(
        self,
        company: str,
        vendor_internal_id: str,
        invoice_number: str,
        doc_type_id: str,
        file_name: str,
        content: bytes,
    ) -> None: ...
    async def release_batch(self, company: str, batch_id: str) -> None: ...
```

Swapping Epicor Kinetic for another ERP requires only implementing a new `ap_<erp>` package conforming to `ErpAdapter` and registering it in `ErpAdapterRegistry` inside `ap_orchestrator/wiring.py`. No changes touch `ap_core`, `ap_validator`, `ap_orchestrator`, `ap_teams`, `ap_web`, or the Extractor.

---

## 4. Document Extractor JSON Contract (Extractor Team Integration)

The external **AP Invoice Extractor** is a standalone service. Once complete, its HTTP output connects directly to `ap_extractor_client` inside AP Assistant.

### 4.1 HTTP Endpoint

```http
POST {AP_EXTRACTOR_BASE_URL}/v1/extract
Content-Type: multipart/form-data
X-API-Key: {AP_EXTRACTOR_API_KEY}
X-Correlation-Id: {uuid}

form field "request": ExtractionRequest JSON
form field "file":    original PDF or image bytes (SHA-256 must match request.file_sha256)
```

- **`200 OK`**: Returns `ExtractionResult` JSON (validated strictly with `extra="forbid"`; unknown fields trigger `ContractViolation`).
- **`422 Unprocessable Entity`**: `{"error": "NO_TEMPLATE_MATCHED", "message": "..."}` (in `NON_AI_TEMPLATE` mode only → orchestrator falls back once to `AI_EXTRACTOR`).
- **`4xx` / `5xx` / Timeout**: `{"error": "...", "message": "..."}` → transitions job to `NEEDS_ATTENTION`.

### 4.2 `ExtractionRequest` JSON (AP Assistant → Extractor)

```json
{
  "job_id": "7f3b9a20-2c1e-4b3a-8c2d-9f0e1a2b3c4d",
  "file_name": "supplier_inv_0884.pdf",
  "file_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "document_type": null,
  "mode": "NON_AI_TEMPLATE",
  "hints": {
    "company": "LB",
    "expected_base_currency": "AED"
  }
}
```
*(Hints are strictly advisory. The extractor must always emit what is actually printed on the document.)*

### 4.3 `ExtractionResult` JSON (Extractor → AP Assistant)

Envelope fields (`schema_version`, `extractor_used`, `extractor_version`) are strict, while extracted business fields (`dates`, `amounts`, `currency`, `confidence_score`) are typed leniently (`str | None`, `Decimal | str | None`) so misread values reach `ap_validator` with exact rule and line diagnostics rather than failing at JSON parse time.

```json
{
  "schema_version": "1.0",
  "extractor_used": "AI_EXTRACTOR",
  "extractor_template_id": null,
  "extractor_version": "1.0.0",
  "invoice_header": {
    "document_kind": "INVOICE",
    "supplier_name": "Supplier Test01",
    "supplier_tax_id": "TX098765432345678",
    "supplier_code_hint": null,
    "supplier_address": "One Central Offices 2, Dubai, UAE",
    "supplier_email": "billing@example.com",
    "invoice_number": "INV-2026-0884",
    "invoice_date": "2026-12-16",
    "due_date": "2027-01-15",
    "currency": "AED",
    "subtotal_amount": "100.00",
    "tax_amount": "5.00",
    "discount_amount": "0.00",
    "total_amount": "105.00",
    "payment_terms_text": "30 Days",
    "po_number": "10",
    "pack_slip_number": "10-2",
    "description": "Service -001 December",
    "header_confidence_score": 0.95
  },
  "invoice_lines": [
    {
      "line_number": 1,
      "description": "Service -001",
      "part_number": "SER001",
      "vendor_part_number": null,
      "po_number": "10",
      "po_line_number": 1,
      "pack_slip_number": "10-2",
      "quantity": "5.00",
      "uom": "EA",
      "unit_price": "20.00",
      "tax_rate_percent": "5.00",
      "tax_amount": "5.00",
      "line_total": "100.00",
      "expense_category_hint": null,
      "source_page": 1,
      "confidence_score": 0.94,
      "user_corrected": false
    }
  ],
  "tax_lines": [
    {
      "tax_description": "VAT 5%",
      "tax_rate_percent": "5.00",
      "taxable_amount": "100.00",
      "tax_amount": "5.00"
    }
  ],
  "notes": []
}
```

### 4.4 Mandatory Extractor Contract Rules

1. **Never Invent or Guess Values:** Any missing or illegible field (`invoice_number`, `invoice_date`, `total_amount`, `supplier_tax_id`, `po_number`) **must** be `null` (with `confidence_score < 0.50`)—never defaulted to `0.00` or `""`.
2. **Never Adjust Numbers to Balance:** Emit printed `subtotal_amount`, `tax_amount`, `total_amount`, `quantity`, `unit_price`, and `line_total` **verbatim**. `ap_validator` detects arithmetic mismatches.
3. **Unsigned Positive Amounts:** Strip currency symbols and thousand separators, serialize decimals accurately (`"105.00"`), and keep amounts unsigned (`>= 0`). For supplier credit notes, set `document_kind = "CREDIT_NOTE"`.
4. **Dates & Currency:** Normalize valid dates to ISO `YYYY-MM-DD`; invalid/unreadable dates become `null` (`confidence_score < 0.50`). Normalize unambiguous currency symbols (`$`→`USD`, `€`→`EUR`, `د.إ`→`AED`), else leave verbatim or `null` for the validator to catch.
5. **Preserve Descriptions:** Merge wrapped multi-line item descriptions using a single space `" "` without truncating part numbers or PO/delivery references.
6. **Zero Orchestrator or ERP Fields:** Never emit `job_context`, `validation_report`, `gl_account`, `batch_id`, or internal ERP IDs (`VendorNum`, `GroupID`).
7. **Working with Extracted JSON Before Extractor Completion:** Implement `ap_extractor_sim` (local HTTP service on `:8101` serving JSON fixture files) and `POST /jobs/{job_id}/extracted-json` so validation, UI prompts, and Epicor import can be developed and tested immediately using JSON files, then switched to the live Extractor by updating `AP_EXTRACTOR_BASE_URL`.

---

## 5. Validation Plan (`ap_validator` — Pure Engine on Extracted JSON)

`ap_validator` is a pure Python module with **zero I/O**. It evaluates `(invoice: CanonicalAPInvoice, context: ValidationContext) -> ValidationReport`, where `ValidationContext` supplies read-only ERP master snapshots and `ap_audit` duplicate history fetched by `ap_orchestrator`. All monetary comparisons use `Decimal` quantized to the currency's minor unit (`ROUND_HALF_UP`, never `float`).

### 5.1 Level 1 Rules (Completeness, Format, Precision & Confidence)

| Rule ID | Name | Pass Condition | Severity | AI Retry Eligible? |
|---|---|---|---|---|
| `L1-01` | **Header Completeness** | `invoice_number`, `invoice_date`, `currency` (3-letter ISO code after trim), `total_amount` non-null and `total_amount > 0`; at least one of `supplier_name` or `supplier_tax_id` non-blank; `document_kind ∈ {"INVOICE", "CREDIT_NOTE"}`. | `HARD_FAIL` *(one finding per missing field)* | Yes *(if `NON_AI_TEMPLATE`)* |
| `L1-02` | **Date Validity** | Every non-null date (`invoice_date`, `due_date`) parses as a valid `YYYY-MM-DD` calendar date; if both exist, `due_date >= invoice_date`. | `HARD_FAIL` | Yes |
| `L1-03` | **Line Completeness & Uniqueness** | `invoice_lines` has `>= 1` row; every row has unique `line_number >= 1`, non-empty `description`, `quantity > 0`, and `line_total > 0` (or `unit_price >= 0`). | `HARD_FAIL` *(carries `line_number` + `field`)* | Yes |
| `L1-04` | **Confidence Threshold** | `header_confidence_score >= 0.85` and every line `confidence_score >= 0.85` (`null` counts as `< 0.85`). | `LOW_CONFIDENCE_FAIL` | Yes |
| `L1-05` | **Amount Precision** | No monetary field exceeds the currency's decimal scale (`AED`/`USD`/`EUR`/`GBP`: 2, `KWD`/`BHD`/`OMR`: 3, `JPY`: 0). Never rounded silently. | `HARD_FAIL` | Yes |
| `L1-06` | **No Future Invoice Date** | `invoice_date <= today + 1 day` (timezone tolerance). | `HARD_FAIL` | Yes |
| `L1-07` | **Non-Negative Amounts** | `subtotal_amount`, `tax_amount`, `discount_amount`, `total_amount`, `quantity`, `unit_price`, `line_total` are all `>= 0`. | `HARD_FAIL` | Yes |

### 5.2 Level 2 Rules (Invoice Arithmetic & Live ERP Context)

| Rule ID | Name | Pass Condition | Severity | AI Retry Eligible? |
|---|---|---|---|---|
| `L2-01` | **Line-to-Subtotal Math** | If `subtotal_amount` is printed: quantized `Σ(lines[].line_total) == subtotal_amount`. | `HARD_FAIL` *(reports exact variance)* | Yes |
| `L2-02` | **Master Total Equation** | Quantized `(subtotal_amount or Σ lines) + (tax_amount or 0) - (discount_amount or 0) == total_amount`. | `HARD_FAIL` *(reports variance)* | Yes |
| `L2-03` | **Line Multiplication Cross-Check** | If both `quantity` and `unit_price` exist: quantized `quantity * unit_price == line_total` (within 1 minor unit rounding tolerance; otherwise flags the exact line). | `HARD_FAIL` | Yes |
| `L2-04` | **ERP Currency Support** | `currency` resolves in `ErpAdapter.get_currencies()` (e.g., Epicor `"AED"` → `"AED"`, `"USD"` → `"0"`). | `NEEDS_USER_INPUT` / `HARD_FAIL` | **No** *(prompt user)* |
| `L2-05` | **ERP Supplier Resolution** | Extracted `supplier_tax_id` / `supplier_name` matches **1 active, non-held** ERP vendor (`Inactive == false`, `PayHold == false`). `0` or `>1` matches emit a missing/ambiguous supplier prompt; `PayHold` or `Inactive` fails hard. | `NEEDS_USER_INPUT` / `HARD_FAIL` | **No** *(show Vendor dropdown)* |
| `L2-06` | **PO & Receipt Match** *(when `po_number` present or PO mode)* | PO exists, is approved/open, and uninvoiced receipt line(s) exist (`Invoiced == false`). Compares extracted qty and unit price against ERP receipt/PO values. | `NEEDS_USER_INPUT` / `WARNING` / `HARD_FAIL` | **No** *(show Receipt picker)* |
| `L2-07` | **ERP Batch & GL Completeness** | Target AP Batch (`batch_id`) is chosen/creatable and unlocked; for Non-PO invoices, every line has a valid active Expense GL Account (`gl_account`) in ERP COA. | `NEEDS_USER_INPUT` | **No** *(show Batch & GL dropdowns)* |
| `L2-08` | **Tax & Attachment Readiness** | If `tax_amount > 0`, ERP `tax_code` is selected/resolved. If `list_doc_types()` returns none, emits a non-blocking `WARNING` that attachment storage requires ERP setup. | `NEEDS_USER_INPUT` / `WARNING` | **No** |

### 5.3 Duplicate Rules (`DUP-01..02`)

| Rule ID | Match Condition | Severity & Handling |
|---|---|---|
| `DUP-01` | Exact PDF/image `file_fingerprint_sha256` already exists in `ap_audit.imported_invoices` (`IMPORTED`). | `DUPLICATE_WARNING` (blocks accidental re-upload; user may cancel or override with an audited reason if ERP business key differs). |
| `DUP-02` | `(company, vendor_internal_id, invoice_number)` already exists in the ERP (`ErpAdapter.find_duplicate_invoice`) or `ap_audit`. | `HARD_FAIL` — cannot be overridden in Epicor because `(Company, VendorNum, InvoiceNum)` is strictly unique. |

### 5.4 Routing Decision Matrix (`recommend_next_step`)

```text
1. If any L1 or L2-01..03 failure (ai_can_fix=True) AND extractor_used == NON_AI_TEMPLATE AND ai_attempts_count == 0:
       -> ROUTE_TO_AI_EXTRACTOR   (at most 1 AI attempt per job)
2. Else if any extraction rule failed after AI (or unfixable HARD_FAIL such as PayHold vendor / DUP-02):
       -> NEEDS_ATTENTION         (user edits extracted values or re-uploads file)
3. Else if DUP-01 matched:
       -> DUPLICATE_WARNING       (cancel or audited override)
4. Else if any ERP enrichment field is missing/ambiguous (Vendor, Currency, Batch, PO/Receipt, Expense GL, Tax Code):
       -> NEEDS_USER_INPUT        (UI renders live ERP dropdowns + required inputs; never triggers AI)
5. Else (all checks PASS + all ERP mappings resolved + 0 duplicates):
       -> AWAITING_APPROVAL       (Final 1-click Review & Import confirmation)
```

---

## 6. ERP-Neutral State Machine & Canonical Data Model

### 6.1 Job State Machine (`ap_orchestrator/workflow.py`)

```text
CREATED ─FILE_UPLOADED─▶ FILE_STORED ─START_EXTRACTION─▶ EXTRACTING
EXTRACTING ─EXTRACTED─▶ VALIDATING      ─NO_TEMPLATE [ai_unused]─▶ AI_EXTRACTING  ─EXTRACTION_FAILED─▶ NEEDS_ATTENTION
VALIDATING ─EXTRACTION_FAILED─▶ NEEDS_ATTENTION
           ─ROUTED_TO_AI [ai_unused]─▶ AI_EXTRACTING
           ─PASSED─▶ DUPLICATE_CHECKING
AI_EXTRACTING ─EXTRACTED─▶ REVALIDATING ─PASSED─▶ DUPLICATE_CHECKING
                                        ─FAILED─▶ NEEDS_ATTENTION   (never back to AI)
NEEDS_ATTENTION ─CORRECTIONS_SUBMITTED─▶ REVALIDATING  │  ─REUPLOAD─▶ FILE_STORED  │  ─REJECT─▶ REJECTED
DUPLICATE_CHECKING ─DUPLICATE_FOUND─▶ DUPLICATE_WARNING ─CANCEL─▶ CANCELLED
                   ─NO_DUPLICATE_AND_GAPS─▶ NEEDS_USER_INPUT
                   ─NO_DUPLICATE_AND_READY─▶ AWAITING_APPROVAL
NEEDS_USER_INPUT ─USER_INPUTS_SUBMITTED─▶ REVALIDATING  │  ─CANCEL─▶ CANCELLED
AWAITING_APPROVAL ─USER_INPUTS_SUBMITTED─▶ REVALIDATING │  ─REJECT─▶ REJECTED  │  ─APPROVED─▶ APPROVED
APPROVED ─IMPORT_SUBMITTED─▶ IMPORTING ─IMPORT_CONFIRMED─▶ IMPORTED
                                       ─IMPORT_OUTCOME_UNKNOWN─▶ IMPORT_RECOVERY ─RECOVERY_FOUND─▶ IMPORTED
                                       ─IMPORT_REJECTED─▶ IMPORT_FAILED          ─RETRY [attempts<2]─▶ IMPORTING
                                                                                 ─EXHAUSTED─▶ IMPORT_FAILED
Terminal States: IMPORTED · IMPORT_FAILED · REJECTED · CANCELLED
```

**Core Operational Safety Rules:**
1. **Single AI Guard:** `ai_attempts_count` never exceeds `1` per job; user edits always route to `REVALIDATING`, never back to AI.
2. **Safe ERP Recovery:** Persist `IMPORT_SUBMITTED` in `ap_audit` **before** calling `ErpAdapter.import_ap_invoice()`. On timeout or ambiguous HTTP response, enter `IMPORT_RECOVERY` and call `ErpAdapter.find_duplicate_invoice(...)` before allowing a single retry (`import_attempts < 2`).
3. **Always Release Batch Lock:** `EpicorAdapter.import_ap_invoice()` wraps writes in `try ... finally: release_batch()` so `UnlockGroup` executes even on partial failures.
4. **Append-Only Audit Chain:** Every state transition and `FieldCorrection` (`old_value` → `new_value`) writes an immutable hash-chained audit record in the same database transaction as the `Job` update (`expected_version` optimistic locking).

### 6.2 `CanonicalAPInvoice` State Object (ERP-Neutral)

| Block | Owner | Contents (ERP-Neutral) |
|---|---|---|
| `schema_version` | `ap_core` | `"1.0"` |
| `job_context` | `ap_orchestrator` | `job_id`, `file_name`, `file_fingerprint_sha256`, `extractor_used`, `ai_attempts_count`, `target_erp`, `company_code`, `target_batch_id` |
| `invoice_header` | Extractor + User Corrections | Extracted header fields verbatim + `header_confidence_score` |
| `invoice_lines[]` | Extractor + User Corrections | Extracted lines verbatim + `confidence_score` + `user_corrected` |
| `tax_lines[]` | Extractor + User Corrections | Extracted tax lines |
| `erp_resolution` | `ErpLookupResolver` + User Inputs | `billing_mode` (`PO_RECEIPT` \| `NON_PO`), `vendor` (`vendor_internal_id`, `vendor_code`, `vendor_name`, `terms_code`), `currency_erp_code`, `batch_action` (`CREATE` \| `OPEN`), `batch_id`, `apply_date`, `lines[]` mappings (`matched_receipts[]` OR `gl_allocations[]`), `tax_mappings[]`, `doc_type_id` |
| `validation_report` | `ap_validator` | `overall_status`, `recommended_next_step`, `rules_version`, `failed_rules[]`, `warnings[]`, `missing_prompts[]`, `duplicate_check`, `invoice_score` |
| `approval_and_import` | `ap_orchestrator` + `ErpAdapter` | `approved_by`, `approved_at_utc`, `import_status`, `import_attempts`, `erp_batch_ref`, `erp_invoice_ref`, `attachment_uploaded`, `erp_correlation_id` |

---

## 7. UI-Agnostic Orchestrator API & Missing-Field Prompting

### 7.1 FastAPI Endpoints (`ap_orchestrator`)

Both `ap_teams` and any separate Web UI (`ap_web`) interact exclusively with these REST endpoints:

| Method & Path | Purpose | Caller |
|---|---|---|
| `PUT /erp/connection`, `GET /erp/connection` | Configure/inspect ERP connection (never returns secrets) | Admin setup |
| `GET /me/settings`, `PUT /me/settings` | Read/save caller's default `company` | Teams / Web UI |
| `POST /jobs` | Create an AP invoice job (or auto-created on file upload) | Teams / Web UI |
| `POST /jobs/{job_id}/file` | Upload PDF/image (`multipart/form-data`) → storage → extraction → validation → ERP lookup | Teams / Web UI |
| `POST /jobs/{job_id}/extracted-json` | *(Dev/QA)* Bypass file extractor and feed `ExtractionResult` JSON directly into validation & import | Dev / QA / Sim |
| `GET /jobs/{job_id}` | Fetch `JobView` (`state`, `allowed_actions`, `validation_report`, `missing_prompts[]`) | Teams / Web UI |
| `GET /jobs/{job_id}/invoice` | Fetch full `CanonicalAPInvoice` for line-by-line review/editing | Teams / Web UI |
| `GET /erp/lookups/vendors?company=...&q=...` | Live supplier search for dropdowns (`VendorID`, `Name`, `TaxPayerID`) | Teams / Web UI |
| `GET /erp/lookups/batches?company=...` | Open unlocked AP batches/groups | Teams / Web UI |
| `GET /erp/lookups/receipts?company=...&vendor_id=...&po=...` | Uninvoiced receipt lines (`PackSlip`, `PackLine`, `PONum`, `Qty`, `UnitCost`) | Teams / Web UI |
| `GET /erp/lookups/gl-accounts?company=...` | Active Expense GL accounts + COA Department/Product segment choices | Teams / Web UI |
| `GET /erp/lookups/currencies?company=...` & `/tax-codes` | Currencies & VAT tax codes | Teams / Web UI |
| `POST /jobs/{job_id}/resolve` | Submit corrections to extracted fields **and/or** dropdown selections (`vendor_code`, `batch_id`, `billing_mode`, `receipt_selections`, `gl_allocations`, `tax_code`) → triggers `REVALIDATING` | Teams / Web UI |
| `POST /jobs/{job_id}/ai-retry` | Trigger single allowed AI re-extraction (`Node A`) | Teams / Web UI |
| `POST /jobs/{job_id}/approve` | Confirm & execute import (`IMPORTING` → ERP → Attachment → `UnlockGroup`) | Teams / Web UI |
| `POST /jobs/{job_id}/reject` or `/cancel` | Terminal cancel/reject (audited) | Teams / Web UI |

### 7.2 Dynamic Missing-Field Resolution Mapping

When `validation_report.missing_prompts[]` contains items, the UI renders only the missing/ambiguous controls alongside a summary of extracted invoice values:

| Missing / Ambiguous Condition | UI Control Rendered | Source Endpoint |
|---|---|---|
| Vendor unmatched or >1 match | Searchable **Supplier Dropdown** | `GET /erp/lookups/vendors` |
| `invoice_number` missing (`null`) | Required **Text Input** | User input |
| `invoice_date` missing/invalid | Required **Date Input** | User input |
| `currency` missing or unmapped | **Currency Dropdown** | `GET /erp/lookups/currencies` |
| `total_amount` / line math mismatch | Editable **Number Inputs** showing variance | User confirmation/edit |
| Target AP Batch not chosen | **AP Batch Dropdown** + `"Create New Batch (AGYYYYMMDD)"` | `GET /erp/lookups/batches` |
| `po_number` missing or ambiguous | **Billing Mode Toggle** (`PO Receipt` vs. `Non-PO Expense`) + **Receipt Multi-Select** | `GET /erp/lookups/receipts` |
| Non-PO Expense GL missing | **Expense GL Dropdown** + optional **Dept / Product Dropdowns** per line | `GET /erp/lookups/gl-accounts` |
| `tax_amount > 0` without tax code | **Tax Code Dropdown** | `GET /erp/lookups/tax-codes` |

---

## 8. Epicor Kinetic Adapter Reference (`ap_epicor`)

### 8.1 Connection & Headers

Every Epicor REST v2 call targets `{EPICOR_BASE_URL}/api/v2/odata/{EPICOR_COMPANY}/{ServiceName}/{Endpoint}` (company `LB`, site `MfgSys`) with these headers:

| Header | Value | Notes |
|---|---|---|
| `x-api-key` | `{EPICOR_API_KEY}` | Bound to the locked-down Access Scope (Section 8.5). |
| `Authorization` | `Basic <base64(EPICOR_USER:EPICOR_PASS)>` | Loaded from secret store / `.env`. Never hardcode or log. |
| `CallSettings` | `{"Company":"LB","Plant":"MfgSys"}` | Single-line JSON string. |
| `Accept` / `Content-Type` | `application/json` | Use `application/xml` only for `$metadata`. |

### 8.2 `ErpAdapter` → Epicor Endpoint Mapping

| `ErpAdapter` Method | Epicor Kinetic REST v2 Endpoint(s) | Key Implementation Rules (Verified on `LB`) |
|---|---|---|
| `search_vendors` | `GET Erp.BO.VendorSvc/Vendors` | Filter `Inactive eq false`; match `TaxPayerID`, `VendorID`, `Name`, `LegalName`. |
| `get_currencies` | `GET Erp.BO.CurrencySvc/Currencies` | Map ISO `CurrencyID` (`USD`) → numeric `CurrencyCode` (`"0"`); base `AED` is `"AED"`. |
| `list_open_batches` | `GET Erp.BO.APInvGrpSvc/APInvGrps` | Filter `PostInProcess == false` & `ActiveUserID == ""`. **Never** query `APInvGrps('LB','...')` (`GetByID` auto-locks the Group). |
| `find_duplicate_invoice` | `GET Erp.BO.APInvoiceSvc/APInvoices` & `POST .../ValidateInvoiceID` | Checks both posted & unposted invoices on `(Company, VendorNum, InvoiceNum)`. |
| `list_uninvoiced_receipts` | `GET Erp.BO.ReceiptSvc/RcvDtls` (`Invoiced eq false`) | **Never** pass `$orderby=ReceiptDate desc` (`HTTP 500`); sort client-side. |
| `list_open_pos` | `GET Erp.BO.POSvc/POes?$expand=PODetails` | `PODetail` uses uppercase `PONUM`; avoid `$orderby` directly on `PODetails`/`PORels` (`HTTP 500`). |
| `list_expense_gl_accounts` | `GET Erp.BO.GLAcctDispSvc/GLAcctDisps` (`CatType eq 'I'`) | Filter `NormalBalance == "D"` and `CategoryDesc` client-side (`HTTP 400` if filtered in OData). |
| `list_dimension_values` | `GET Erp.BO.COASegValuesSvc/COASegValues` | `SegmentNbr eq 2` (Department) and `SegmentNbr eq 3` (Product) under `COACode eq 'Main'`. |
| `create_or_open_batch` | `POST APInvGrpSvc/GetNewAPInvGrp` → *(optional `OnChangeofApplyDate`)* → `Update` | `OnChangeofApplyDate` parameter is `NewApplyDate`; passing another key clears `ApplyDate` to `null`. |
| `import_ap_invoice` (Header) | `GetNewAPInvHedInvoice` → `ChangeVendorID` → set `InvoiceNum`/`REFPONum` → `ChangeInvoiceDate` → *(optional `ChangeCurrencyMaster`)* → `ChangeInvoiceVendorAmt` → `UpdateMaster` | `ChangeInvoiceNumber` only renames saved invoices; set `InvoiceNum` directly on `APInvHed[0]` before `UpdateMaster`. |
| `import_ap_invoice` (Non-PO) | `GetNewAPInvDtlMiscellaneous` → `ChangeVendorQty` → `ChangeUnitCost` → `UpdateMaster` → update `APInvExp` & `APInvExpTGLC` (`RowMod="U"`) → `UpdateMaster` | `UpdateMaster` auto-creates `InvExpSeq=1`; do **not** call `GetNewAPInvExp` for a single GL (creates negative line variance). Always update **both** `APInvExp` and `APInvExpTGLC`. |
| `import_ap_invoice` (PO) | `GetAPUninvoicedReceipts` → `GetAPUninvoicedReceiptLines` → mark `SelectLine=true` → `SelectUninvoicedRcptLines` → `InvokeInvoiceSelectedLines` | Automatically generates `LineType="R"` + `222005\|\|\|LB` Purchase Accruals. Re-fetch `GetByID` and assert Header & Line `DocVariance == 0.0`. |
| `attach_invoice_document` | `Ice.BO.AttachmentSvc/UploadFileToDocTypeStorage` → `APInvoiceSvc/GetNewAPInvHedAttch` → `Update` | **Admin Prerequisite:** `DocTypes` currently has `0` rows in `LB`; configure a `DocType` (e.g., `APINV`) in *Document Type Maintenance* first. |
| `release_batch` | `POST Erp.BO.APInvGrpSvc/UnlockGroup` (`{"InGroupID": batch_id}`) | Parameter name is **`InGroupID`**. Always run in `finally` and verify with `APInvGrps?$filter=...` or `IsLockedByUser`. |

### 8.3 Live-Verified Epicor OData Lookup Queries

- **Suppliers (by TRN/ID, Name, or Fallback List):**
  ```http
  GET /api/v2/odata/LB/Erp.BO.VendorSvc/Vendors?$filter=Inactive eq false and (TaxPayerID eq '{trn}' or VendorID eq '{vendorId}')&$select=VendorNum,VendorID,Name,LegalName,TaxPayerID,TermsCode,CurrencyCode,TaxRegionCode,PayHold,Inactive&$top=10
  GET /api/v2/odata/LB/Erp.BO.VendorSvc/Vendors?$filter=Inactive eq false and (contains(Name,'{nameFragment}') or contains(LegalName,'{nameFragment}'))&$select=VendorNum,VendorID,Name,LegalName,TaxPayerID,TermsCode,CurrencyCode,TaxRegionCode,PayHold&$top=10
  GET /api/v2/odata/LB/Erp.BO.VendorSvc/Vendors?$filter=Inactive eq false and PayHold eq false&$select=VendorNum,VendorID,Name,TaxPayerID,TermsCode,CurrencyCode,TaxRegionCode&$orderby=Name&$top=25
  ```
- **Currencies, Duplicate Checks, & Open Groups:**
  ```http
  GET /api/v2/odata/LB/Erp.BO.CurrencySvc/Currencies?$filter=Inactive eq false&$select=CurrencyCode,CurrencyID,CurrDesc,CurrSymbol,BaseCurr&$top=50
  GET /api/v2/odata/LB/Erp.BO.APInvoiceSvc/APInvoices?$filter=VendorNum eq {vendorNum} and InvoiceNum eq '{invoiceNum}'&$select=GroupID,VendorNum,InvoiceNum,InvoiceDate,Posted,DocInvoiceAmt,CurrencyCode,SysRowID
  POST /api/v2/odata/LB/Erp.BO.APInvoiceSvc/ValidateInvoiceID   ->   { "txtVendorID": "SUP00001", "txtInvoiceNum": "INV-2026-0884" }
  GET /api/v2/odata/LB/Erp.BO.APInvGrpSvc/APInvGrps?$select=GroupID,ApplyDate,FiscalYear,FiscalPeriod,ActiveUserID,PostInProcess,IsDocumentLocked,LockStatus,BaseTotal,BaseCurrCode&$orderby=ApplyDate desc&$top=20
  ```
- **Uninvoiced Receipts, Open POs, Expense GLs & COA Segments:**
  ```http
  GET /api/v2/odata/LB/Erp.BO.ReceiptSvc/RcvDtls?$filter=VendorNum eq {vendorNum} and Invoiced eq false&$select=VendorNum,PurPoint,PackSlip,PackLine,PONum,POLine,PORelNum,PartNum,PartDescription,VendorQty,PUM,SupplierUnInvcReceiptQty,DocVendorUnitCost,CurrencyCode,ReceiptDate,Invoiced&$top=25
  GET /api/v2/odata/LB/Erp.BO.POSvc/POes?$filter=VendorNum eq {vendorNum} and OpenOrder eq true and Approve eq true&$select=PONum,VendorNum,OrderDate,TermsCode,CurrencyCode,TaxRegionCode,DocTotalOrder&$expand=PODetails($select=PONUM,POLine,PartNum,LineDesc,OrderQty,DocUnitCost,OpenLine)&$top=20
  GET /api/v2/odata/LB/Erp.BO.GLAcctDispSvc/GLAcctDisps?$filter=Active eq true and COACode eq 'Main' and CatType eq 'I'&$select=COACode,GLAccount,GLAcctDisp1,AccountDesc,COACategory,CategoryDesc,NormalBalance,SegValue1&$top=200
  GET /api/v2/odata/LB/Erp.BO.GLAccountSvc/GLAccounts?$filter=Active eq true and COACode eq 'Main' and SegValue1 ge '500000'&$select=COACode,GLAccount1,AccountDesc,SegValue1,SegValue2,SegValue3,SegValue4,GLAcctDispGLAcctDisp&$orderby=SegValue1&$top=100
  GET /api/v2/odata/LB/Erp.BO.COASegValuesSvc/COASegValues?$filter=COACode eq 'Main' and ActiveFlag eq true and (SegmentNbr eq 2 or SegmentNbr eq 3)&$select=COACode,SegmentNbr,SegmentCode,SegmentName,SegmentDesc&$top=100
  ```

### 8.4 Verified Epicor Import Sequences (Minimal Request Payloads)

1. **Create / Open AP Group (`Erp.BO.APInvGrpSvc`):**
   - `POST .../GetNewAPInvGrp` with `{"ds": {"APInvGrp": []}}` → set `ds.APInvGrp[0].GroupID = "{batch_id}"` → *(only if changing date from today)* `POST .../OnChangeofApplyDate` with `{"GroupID": "{batch_id}", "NewApplyDate": "2026-12-16T00:00:00", "ds": ds}` → `POST .../Update` with `{"ds": ds}`.
2. **Create Shared Header (`Erp.BO.APInvoiceSvc`):**
   - `POST .../GetNewAPInvHedInvoice` (`{"cGroupID": "{batch_id}", "ds": {}}`)
   - `POST .../ChangeVendorID` (`{"ProposedVendorID": "{vendor_code}", "confirmCheck": false, "ds": ds}`)
   - Set `ds.APInvHed[0].InvoiceNum`, `InvoiceRef`, `Description` *(and `REFPONum` for PO invoices)*
   - `POST .../ChangeInvoiceDate` (`{"ProposedInvoiceDate": "2026-12-16T00:00:00", "recalcAmts": "", "ds": ds}`)
   - *(If foreign currency)* `POST .../ChangeCurrencyMaster` (`{"ProposedCurrencyCode": "0", "vRateGrpCode": "MAIN", "ds": ds}`)
   - `POST .../ChangeInvoiceVendorAmt` (`{"ProposedInvoiceVendorAmt": 100.0, "ds": ds}`)
   - `POST .../UpdateMaster` (`{"ds": ds, "cGroupID": "{batch_id}", "cTableName": "APInvHed", "runChkCPay": true, "runChkBankRef": true, "runChkRevChrg": true, "suppressUserPrompts": true}`)
3. **Add Lines (Branch by Mode):**
   - **Non-PO Miscellaneous:** `GetNewAPInvDtlMiscellaneous` (`{"ds": ds, "iVendorNum": 1, "cInvoiceNum": "..."}`) → set `Description` → `ChangeVendorQty` (`{"ProposedVendorQty": 1.0, "ds": ds}`) → `ChangeUnitCost` (`{"ProposedUnitCost": 100.0, "ds": ds}`) → `UpdateMaster` (`cTableName="APInvDtl"`). To override the auto-generated Expense GL, set `GLAccount`, `ExpDispGLAcct`, `RowMod="U"` on `ds.APInvExp[i]` **and** `GLAccount`, `SegValue1..4`, `GLAccountGLShortAcct`, `GLAccountGLAcctDisp`, `RowMod="U"` on `ds.APInvExpTGLC[i]`, then call `UpdateMaster` (`cTableName="APInvExp"`). *(Call `GetNewAPInvExp` + `ChangeExpLineAmt` only when splitting a line across multiple GLs.)*
   - **PO Receipt Billing:** `GetAPUninvoicedReceipts` (`{"ds": {}, "InVendorNum": 1, "InInvoiceNum": "...", "InPONum": 10}`) → `GetAPUninvoicedReceiptLines` (`{"ds": rb_ds, "VendorNum": 1, "PurPoint": "", "PackSlip": "10-2", "isFirstReceipt": true, "InvoiceNum": "...", "InPONum": 10}`) → set `SelectLine=true`, `RowMod="U"` on matching `APUninvoicedRcptLines` → `SelectUninvoicedRcptLines` (`{"ds": rb_ds, "InVendorNum": 1, "InPurPoint": "", "InPONum": 10, "InPackSlip": "10-2", "InDropShip": false, "InvoiceNum": "...", "InGRNIClearing": false}`) → `InvokeInvoiceSelectedLines` (`{"ds": rb_ds}`).
   - **Tax (Optional VAT):** When manual VAT rows apply (`TaxRegionCode = "AP"`), call `GetNewAPInvTax` → `ChangeTaxCode` / `ChangeTaxAmt` → `UpdateMaster`.
4. **Verify Variance, Attach File & Unlock Group:**
   - `POST Erp.BO.APInvoiceSvc/GetByID` (`{"vendorNum": 1, "invoiceNum": "..."}`) → assert `APInvHed[0].DocInvoiceVariance == 0.0` and `all(d["DocVariance"] == 0.0 for d in APInvDtl)`.
   - Attach PDF *(once `DocType` is configured)*: `POST Ice.BO.AttachmentSvc/UploadFileToDocTypeStorage` (`{"docTypeID": "APINV", "parentTable": "APInvHed", "fileName": "...", "data": "<base64>", "metadata": {}}`) → `POST Erp.BO.APInvoiceSvc/GetNewAPInvHedAttch` → set `FileName` (returned path), `DrawDesc`, `DocTypeID`, `ForeignSysRowID` (`APInvHed.SysRowID`) → `POST Erp.BO.APInvoiceSvc/Update`.
   - `finally`: `POST Erp.BO.APInvGrpSvc/UnlockGroup` (`{"InGroupID": "{batch_id}"}`).

### 8.5 Exact Access Scope Specification (*Access Scope Maintenance*)

Configure these Business Objects and methods in Epicor *System Setup → Security Maintenance → Access Scope Maintenance* (do **not** grant posting methods like `PrePostGroupInvoices`):

| Access Scope BO ID | REST v2 Service Name | Exact Methods Required | Mode |
|---|---|---|---|
| `Erp.BO.Vendor` | `Erp.BO.VendorSvc` | `GetRows`, `GetList`, `GetByID`, `GetByVendID` | Read |
| `Erp.BO.APInvGrp` | `Erp.BO.APInvGrpSvc` | `GetRows`, `GetByID`, `GetNewAPInvGrp`, `OnChangeofApplyDate`, `LockAPGroup`, `UnlockGroup`, `UnlockAPGroup`, `IsLockedByUser`, `Update` | Read / Write |
| `Erp.BO.APInvoice` | `Erp.BO.APInvoiceSvc` | `GetRows`, `GetByID`, `ValidateInvoiceID`, `GetNewAPInvHedInvoice`, `ChangeVendorID`, `ChangeInvoiceDate`, `ChangeInvoiceVendorAmt`, `ChangeCurrencyMaster`, `ChangeCurrency`, `UpdateMaster`, `Update`, `GetNewAPInvDtlMiscellaneous`, `ChangeVendorQty`, `ChangeUnitCost`, `GetNewAPInvExp`, `ChangeExpLineAmt`, `GetAPUninvoicedReceipts`, `GetAPUninvoicedReceiptLines`, `SelectUninvoicedRcptLines`, `InvokeInvoiceSelectedLines`, `GetNewAPInvHedAttch` | Read / Write |
| `Erp.BO.APInvoice` *(Optional Tax)* | `Erp.BO.APInvoiceSvc` | `GetNewAPInvTax`, `ChangeTaxCode`, `ChangeRateCode`, `ChangeTaxAmt`, `ChangeTaxableAmt` | Write |
| `Erp.BO.Receipt` | `Erp.BO.ReceiptSvc` | `GetRows`, `GetByID` | Read |
| `Erp.BO.PO` | `Erp.BO.POSvc` | `GetRows`, `GetByID` | Read |
| `Erp.BO.GLAccount` | `Erp.BO.GLAccountSvc` | `GetRows`, `GetList` | Read |
| `Erp.BO.GLAcctDisp` | `Erp.BO.GLAcctDispSvc` | `GetRows` | Read |
| `Erp.BO.COASegValues` | `Erp.BO.COASegValuesSvc` | `GetRows` | Read |
| `Erp.BO.Currency` | `Erp.BO.CurrencySvc` | `GetRows` | Read |
| `Erp.BO.TaxRgn` *(Optional)* | `Erp.BO.TaxRgnSvc` | `GetRows` | Read |
| `Erp.BO.SalesTax` *(Optional)* | `Erp.BO.SalesTaxSvc` | `GetRows` | Read |
| `Erp.BO.PurTerms` *(Optional)* | `Erp.BO.PurTermsSvc` | `GetRows` | Read |
| `Ice.BO.DocType` | `Ice.BO.DocTypeSvc` | `GetRows` | Read |
| `Ice.BO.Attachment` | `Ice.BO.AttachmentSvc` | `DetermineTransferModeByStorageType`, `UploadFileToDocTypeStorage`, `UploadFile`, `GetNewXFileAttch`, `Update` | Read / Write |

---

## 9. Development Roadmap & Team Workstreams

| Milestone | Deliverables | Dependencies |
|---|---|---|
| **M0 — Repo & `ap_core` Foundation** | `uv` workspace, `import-linter` rules, `ap_core` Pydantic contracts, `ErpAdapter` Protocol, `ap-schema --write` JSON Schemas (`extraction_request.v1`, `extraction_result.v1`, `canonical_ap_invoice.v1`) | None — **Share JSON Schemas immediately with Extractor Team** |
| **M1 — `ap_validator` + Golden JSON Fixtures** | Pure `L1-01..07`, `L2-01..08`, `DUP-01..02`, `MissingPrompt` builder, unit tests + synthetic edge-case invoice JSON fixtures | M0 schemas |
| **M2 — `ap_orchestrator`, `ap_audit`, `ap_storage`, `ap_extractor_sim`** | FastAPI endpoints, `workflow.py` state machine, SQL job/audit store, SHA-256 file store, HTTP `:8101` JSON simulator (`ap_extractor_sim`) | M0 + M1 |
| **M3 — `ap_epicor` Adapter** | `EpicorAdapter` implementing `ErpAdapter` with `httpx` + `MockTransport` unit tests + live integration test against `LB` (`AGTEST*`) | M0 + Epicor Access Scope + `DocType` setup |
| **M4 — Frontends (`ap_teams` + Separate Web UI `ap_web`)** | Thin MS Teams Bot (file upload + Adaptive Cards for missing fields & review) and/or standalone Web UI calling `ap_orchestrator` HTTP API | M2 |
| **M5 — Connect Live AP Invoice Extractor** | Point `AP_EXTRACTOR_BASE_URL` from `ap_extractor_sim` (`:8101`) to the completed AP Extractor service and run end-to-end contract tests | Extractor team delivers `POST /v1/extract` |

### Epicor Admin Prerequisites Before Production
1. **Document Type Maintenance:** Create an active Document Type (e.g., `APINV`) with storage settings (SharePoint / DocStar / File System / Database) so PDF attachments succeed.
2. **Access Scope Maintenance:** Create a dedicated API Key bound to the locked-down Access Scope (Section 8.5) with **no posting permissions**.
3. **Supplier Maintenance:** Populate `TaxPayerID` (UAE TRN) on active vendors for reliable automatic PDF-to-supplier matching.
4. **Tax Policy Confirmation:** Confirm with Finance whether UAE 5% VAT should auto-calculate via `TaxRegionCode="AP"` or be submitted as manual `APInvTax` rows (`TaxCode="20"`).
