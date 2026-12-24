"""Step 6: attach the original PDF to the invoice.

Owner: Person A. Task #20 (feat/20-attachment). Proven in step 0 (docs/epicor/step0-attach.md)
with document type ``APINV`` (File System storage) on an unposted test invoice.

Sequence:
1. ``Ice.BO.AttachmentSvc/UploadFileToDocTypeStorage`` (``docTypeID``, ``parentTable`` =
   ``APInvHed``, ``fileName``, ``data`` = the file as base64, ``metadata``) -> ``returnObj``: the
   stored file's path. Epicor files it under ``<base>\\<company>\\APInvHed\\`` with **our** file
   name, so the name is made unique per invoice (``stored_file_name``).
2. ``Erp.BO.APInvoiceSvc/GetByID``; if the invoice already holds this file, stop: never twice.
3. ``GetNewAPInvHedAttch`` (``ds``, ``vendorNum``, ``invoiceNum``) adds a row with ``RowMod`` A;
   set ``FileName`` = the stored path, ``DocTypeID`` and ``DrawDesc``.
4. ``Update`` (``ds``): Epicor numbers the row (``DrawingSeq``, ``XFileRefNum``).

The safe import (#15) calls this after a confirmed write and before the group is unlocked. Any
failure raises an ``ErpError`` and becomes a warning there ("PDF not attached"): the invoice
stays imported. Nothing is retried here and nothing is deleted.
"""

from __future__ import annotations

import base64
import re
from typing import TYPE_CHECKING, Any

from ap_core.errors import ContractViolation, ErpAmbiguousError, ErpError, ErpRejectedError
from ap_epicor.errors import UNKNOWN_OUTCOME_MESSAGE
from ap_epicor.tableset import ds_of, first, rows
from ap_epicor.writer.header import SERVICE, change_in_memory

if TYPE_CHECKING:
    from ap_epicor.client import EpicorClient
    from ap_epicor.tableset import Tableset

ATTACHMENT_SERVICE = "Ice.BO.AttachmentSvc"
PARENT_TABLE = "APInvHed"
TABLE = "APInvHedAttch"
#: The start of every PDF file.
PDF_SIGNATURE = b"%PDF-"
#: Characters kept in a stored file name; everything else becomes "-".
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
#: Our message prefix when the file is stored but not linked (so it is not wrapped twice).
_STORED_NOT_LINKED = "The PDF was stored in Epicor"


def stored_file_name(vendor_internal_id: str, invoice_number: str) -> str:
    """The file name Epicor stores the PDF under: unique per supplier and invoice number.

    Epicor keeps the name it is given, so two suppliers' invoices with the same number would
    otherwise share one file. Only letters, digits, ``.``, ``_`` and ``-`` are kept.
    """
    number = _UNSAFE.sub("-", invoice_number.strip()).strip("-.") or "invoice"
    return f"V{vendor_internal_id.strip()}-{number}.pdf"


def _checked(
    vendor_internal_id: str, invoice_number: str, doc_type_id: str, content: bytes
) -> tuple[int, str, str]:
    """Refuse before any call what can't be attached; return (vendor, number, doc type)."""
    vendor = vendor_internal_id.strip()
    if not vendor.isdigit():
        raise ContractViolation(f"vendor_internal_id must be numeric, got {vendor_internal_id!r}")
    problems = []
    number, doc_type = invoice_number.strip(), doc_type_id.strip()
    if not number:
        problems.append("no invoice number")
    if not doc_type:
        problems.append("no document type")
    if not content:
        problems.append("the file is empty")
    elif not content.startswith(PDF_SIGNATURE):
        problems.append("the file is not a PDF")
    if problems:
        reason = "; ".join(problems)
        raise ErpRejectedError(
            f"attachment refused: {reason}", user_message=f"The PDF was not attached: {reason}."
        )
    return int(vendor), number, doc_type


def _attached(ds: Tableset, reference: str) -> dict[str, Any] | None:
    """The invoice's attachment row for this stored file, if there is one."""
    for row in rows(ds, TABLE):
        if str(row.get("FileName") or "").casefold() == reference.casefold():
            return row
    return None


async def attach_invoice_document(
    client: EpicorClient,
    company: str,
    vendor_internal_id: str,
    invoice_number: str,
    doc_type_id: str,
    file_name: str,
    content: bytes,
    *,
    correlation_id: str,
) -> None:
    """Upload the file to the document type's storage and link it to the invoice header.

    ``file_name`` is the original name; it goes in the description. Raises ErpRejectedError
    (refused, or Epicor didn't save the link), ErpAmbiguousError (unknown outcome), or another
    ErpError; the caller records each as a warning.
    """
    vendor_num, number, doc_type = _checked(
        vendor_internal_id, invoice_number, doc_type_id, content
    )
    stored = stored_file_name(vendor_internal_id, number)

    uploaded = await client.post(
        ATTACHMENT_SERVICE,
        "UploadFileToDocTypeStorage",
        {
            "docTypeID": doc_type,
            "parentTable": PARENT_TABLE,
            "fileName": stored,
            "data": base64.b64encode(content).decode("ascii"),
            "metadata": {},
        },
        write=True,
        correlation_id=correlation_id,
    )
    reference = uploaded.get("returnObj")
    if not isinstance(reference, str) or not reference.strip():
        raise ErpAmbiguousError(
            "UploadFileToDocTypeStorage answered without a file reference",
            user_message=UNKNOWN_OUTCOME_MESSAGE,
            correlation_id=correlation_id,
        )
    reference = reference.strip()

    def not_linked(reason: str, cause: ErpError | None = None) -> ErpRejectedError:
        return ErpRejectedError(
            f"file stored at {reference} but not linked: {reason}",
            user_message=f"{_STORED_NOT_LINKED} ({reference}) but not linked to invoice "
            f"{number}: {reason}. Attach it in AP Invoice Entry.",
            erp_message=cause.erp_message if cause else None,
            correlation_id=correlation_id,
        )

    try:
        ds = ds_of(
            await client.post(
                SERVICE,
                "GetByID",
                {"vendorNum": vendor_num, "invoiceNum": number},
                write=False,
                correlation_id=correlation_id,
            )
        )
        first(ds, "APInvHed")
        if _attached(ds, reference) is not None:
            return  # already linked (e.g. an earlier attempt): never twice

        ds = ds_of(
            await change_in_memory(
                client,
                "GetNewAPInvHedAttch",
                ds,
                {"vendorNum": vendor_num, "invoiceNum": number},
                correlation_id=correlation_id,
            )
        )
        new = [row for row in rows(ds, TABLE) if row.get("RowMod") == "A"]
        if len(new) != 1:
            raise not_linked(f"Epicor gave {len(new)} new attachment rows, not one")
        new[0].update(
            {
                "FileName": reference,
                "DocTypeID": doc_type,
                "DrawDesc": f"Supplier invoice {number} ({file_name.strip() or stored})"[:100],
            }
        )

        saved = ds_of(
            await client.post(
                SERVICE, "Update", {"ds": ds}, write=True, correlation_id=correlation_id
            )
        )
    except ErpAmbiguousError:
        raise
    except ErpError as exc:
        if exc.user_message.startswith(_STORED_NOT_LINKED):
            raise
        raise not_linked(exc.user_message.rstrip("."), exc) from exc

    row = _attached(saved, reference)
    if row is None or str(row.get("DocTypeID") or "") != doc_type:
        raise not_linked("Epicor did not save the attachment row")
