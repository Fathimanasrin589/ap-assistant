"""Step 6: attach the original PDF to the invoice.

Owner: Person A. Filled by task #20 (feat/20-attachment).

Sequence: ``Ice.BO.AttachmentSvc/UploadFileToDocTypeStorage`` -> ``GetNewAPInvHedAttch`` ->
``Update``. Needs an active document type (``APINV``); LB has none until the admin creates it.
Runs before the group is unlocked. A failure is a warning ("PDF not attached"): the invoice
stays imported.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ap_epicor.client import EpicorClient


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
    """Upload the file to the document type's storage and link it to the invoice header."""
    raise NotImplementedError("#20 (Person A): attach_invoice_document")
