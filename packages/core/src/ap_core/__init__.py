"""ap_core: the ERP-neutral core of AP Assistant.

Every other package depends on this one, and it depends on nothing else from the system
(import-linter contracts in pyproject.toml).

What lives here:
- ``model``   the CanonicalAPInvoice contract, ``invoice_type()`` and ``check_supported()``
- ``erp``     ERP-neutral lookup and import types that every ERP adapter speaks
- ``jobs``    the job record
- ``audit``   audit event types
- ``money``   Decimal-only money rules
- ``ports``   Protocols the orchestrator wires together (ErpAdapter, JobStore, AuditLog, Clock)
- ``errors``  the error taxonomy
- ``schema``  JSON Schema export of the contract (``ap-schema``)
"""

__version__ = "0.1.0"

#: Version of the CanonicalAPInvoice JSON contract. A breaking change needs a major bump,
#: an ADR and a heads-up to the AP Invoice Extractor team (R-GIT-11).
CANONICAL_SCHEMA_VERSION = "1.0"
