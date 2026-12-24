"""Classify Epicor failures into ap_core's error classes.

Owner: Person B. Task #6 (feat/6-epicor-client), copied from recon-assistant's
``recon_epicor.errors`` and extended with reads (``write=False``) and connect failures.

The class decides recovery: ErpRejectedError is never retried; ErpAmbiguousError makes the
safe import look the invoice up before any retry; ErpConfigurationError needs a person to fix
the connection or Epicor's setup.

| Outcome | write=True | write=False (read) |
|---|---|---|
| 401, 403, 404 | ErpConfigurationError | ErpConfigurationError |
| Connect failure (nothing sent) | ErpRejectedError | ErpRejectedError |
| Timeout or dropped connection after sending | ErpAmbiguousError | ErpRejectedError |
| 5xx, 408, 429 | ErpAmbiguousError | ErpRejectedError |
| 2xx without a JSON object | ErpAmbiguousError | ErpRejectedError |
| Other 4xx (Epicor's ErrorMessage shown) | ErpRejectedError | ErpRejectedError |

A read never changes Epicor, so a read failure is never ambiguous.

KNOWN_MESSAGES holds the AP texts recorded in Epicor (#5, #33), each with the fix shown to the
user: duplicate supplier + invoice number, and a group locked by another user. Still to record:
supplier inactive or on PayHold. Any other 4xx shows Epicor's own message.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from ap_core.errors import (
    ErpAmbiguousError,
    ErpConfigurationError,
    ErpError,
    ErpRejectedError,
)

#: The raw Epicor text kept for the audit trail is cut to this length.
ERP_MESSAGE_LIMIT = 2000
#: Epicor's own message shown to the user is cut to this length.
USER_DETAIL_LIMIT = 500

UNKNOWN_OUTCOME_MESSAGE = "Epicor did not confirm the change. Checking whether it was saved..."


@dataclass(frozen=True, slots=True)
class KnownMessage:
    """An Epicor error text we recognise, and the fix to show the user."""

    fragment: str  # case-insensitive substring of the Epicor error text
    user_message: str


_DUPLICATE_INVOICE = (
    "This invoice number already exists in Epicor for this supplier. Nothing new was saved. "
    "Check the existing invoice in Epicor before entering it again."
)

# Neither text says "nothing was saved": Epicor could refuse a later call for the same reason.
_GROUP_LOCKED = (
    "Another user has this AP group locked in Epicor. Ask them to unlock it, or choose another "
    "group."
)
_GROUP_NOT_UNLOCKED = (
    "This AP group is locked by another user in Epicor, so it was not unlocked. Ask them to "
    "unlock it when they are done."
)

#: The error texts recorded in Epicor (#5, #33), see docs/epicor/step0-non-po.md.
KNOWN_MESSAGES: tuple[KnownMessage, ...] = (
    # APInvoiceSvc/ValidateInvoiceID
    KnownMessage("This invoice already exists for the selected supplier", _DUPLICATE_INVOICE),
    # APInvoiceSvc/UpdateMaster, saving the header
    KnownMessage("The Invoice Number must be unique", _DUPLICATE_INVOICE),
    # APInvoiceSvc/GetNewAPInvHedInvoice: "Group <id> is in use by another user."
    KnownMessage("is in use by another user", _GROUP_LOCKED),
    # APInvGrpSvc/UnlockGroup
    KnownMessage("The Group is locked by a different user", _GROUP_NOT_UNLOCKED),
)


def epicor_error_message(body_text: str | None) -> str | None:
    """Epicor's own error text from a failed answer's body, or None.

    Epicor's RPC errors carry ``ErrorMessage``; OData errors carry ``error.message``.
    """
    if not body_text:
        return None
    try:
        body = json.loads(body_text)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    candidates = [body.get(key) for key in ("ErrorMessage", "Message", "message")]
    nested = body.get("error")
    if isinstance(nested, dict):
        candidates.append(nested.get("message"))
    for value in candidates:
        if isinstance(value, str) and value.strip():
            return value.strip()[:USER_DETAIL_LIMIT]
    return None


def _raw(body_text: str | None) -> str | None:
    return body_text[:ERP_MESSAGE_LIMIT] if body_text else None


def _known_user_message(body_text: str | None) -> str | None:
    text = (body_text or "").lower()
    for known in KNOWN_MESSAGES:
        if known.fragment.lower() in text:
            return known.user_message
    return None


def classify_http_failure(
    *,
    status_code: int | None,
    body_text: str | None,
    write: bool,
    sent: bool,
    correlation_id: str | None = None,
) -> ErpError:
    """The ap_core error for a failed call.

    ``status_code`` is None when no answer came back. ``sent=False`` means the request never
    reached Epicor (connect failure), so nothing can have changed there.
    """
    raw = _raw(body_text)

    if not sent:
        return ErpRejectedError(
            "could not connect to Epicor",
            user_message="Epicor could not be reached. Check the Base URL and the network, "
            "then try again.",
            correlation_id=correlation_id,
        )

    if status_code in (401, 403, 404):
        if status_code == 404:
            hint = (
                "Epicor service not found. Check the Base URL (e.g. https://host/server) "
                "and the company."
            )
        else:
            hint = (
                "Epicor refused the login. Check the API key, user name and password, and "
                "that the API key's access scope allows this service."
            )
        detail = epicor_error_message(body_text)
        return ErpConfigurationError(
            f"Epicor HTTP {status_code}",
            user_message=hint + (f" Epicor said: {detail}" if detail else ""),
            erp_message=raw,
            correlation_id=correlation_id,
            http_status=status_code,
        )

    no_clear_answer = status_code is None or status_code >= 500 or status_code in (408, 429)
    if no_clear_answer:
        if write:
            return ErpAmbiguousError(
                f"Epicor outcome unknown (HTTP {status_code})",
                user_message=UNKNOWN_OUTCOME_MESSAGE,
                erp_message=raw,
                correlation_id=correlation_id,
                http_status=status_code,
            )
        return ErpRejectedError(
            f"Epicor did not answer the read (HTTP {status_code})",
            user_message="Epicor did not answer in time. Try again in a moment.",
            erp_message=raw,
            correlation_id=correlation_id,
            http_status=status_code,
        )

    detail = epicor_error_message(body_text)
    user_message = _known_user_message(body_text) or (
        f"Epicor rejected the request: {detail}"
        if detail
        else f"Epicor rejected the request (HTTP {status_code})."
    )
    return ErpRejectedError(
        f"Epicor rejected the request (HTTP {status_code})",
        user_message=user_message,
        erp_message=raw,
        correlation_id=correlation_id,
        http_status=status_code,
    )


def classify_unconfirmed_success(
    *,
    status_code: int,
    body_text: str | None,
    write: bool,
    correlation_id: str | None = None,
) -> ErpError:
    """A 2xx answer without Epicor's JSON object (empty, HTML, 202 Accepted).

    It does not show that Epicor did the work: for a write the outcome is unknown, for a read
    the answer is unusable (often a proxy or login page at the Base URL).
    """
    message = f"Epicor answered HTTP {status_code} without a JSON result"
    if write:
        return ErpAmbiguousError(
            message,
            user_message=UNKNOWN_OUTCOME_MESSAGE,
            erp_message=_raw(body_text),
            correlation_id=correlation_id,
            http_status=status_code,
        )
    return ErpRejectedError(
        message,
        user_message="Epicor gave an unexpected answer. Check the Base URL (it must be the "
        "Epicor server, not a login or proxy page) and try again.",
        erp_message=_raw(body_text),
        correlation_id=correlation_id,
        http_status=status_code,
    )
