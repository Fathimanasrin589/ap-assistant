"""Classify Epicor failures into ap_core's error classes.

Owner: Person B. Filled by task #6 (feat/6-epicor-client), copied from recon-assistant and
extended with the AP cases.

| Outcome | Class |
|---|---|
| Timeout, dropped connection after sending, 5xx, 408, 429 on a write | ErpAmbiguousError |
| 2xx without a JSON object on a write | ErpAmbiguousError |
| 401, 403, 404 | ErpConfigurationError |
| Connect failure (nothing sent) | ErpRejectedError |
| Other 4xx with ErrorMessage | ErpRejectedError, Epicor's message shown |

KNOWN_MESSAGES adds the AP texts recorded in step 0 (#5), each with the fix shown to the user:
duplicate supplier + invoice number, group locked by another user, supplier inactive or on
PayHold.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ap_core.errors import ErpError


def epicor_error_message(body_text: str | None) -> str | None:
    """Epicor's ErrorMessage from a failed answer's body, or None."""
    raise NotImplementedError("#6 (Person B): epicor_error_message")


def classify_http_failure(
    *,
    status_code: int | None,
    body_text: str | None,
    write: bool,
    sent: bool,
) -> ErpError:
    """The ap_core error for a failed call. ``sent=False`` means nothing reached Epicor."""
    raise NotImplementedError("#6 (Person B): classify_http_failure")
