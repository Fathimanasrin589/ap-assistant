"""Setting up the Epicor connection (``GET`` / ``PUT /erp/connection``).

Owner: Person A. Task #21 (feat/21-dev-api).

``PUT`` keeps the new connection only when it works:
1. Save it (the adapter reads the connection store for every call, so it uses the new one).
2. Test it: the ERP must answer ``list_companies`` and list the requested company.
3. Passed: save it again with ``last_tested_at``.
   Failed: put the **previous** connection back, so a typing mistake never replaces a working
   one, and raise the error. With no previous connection the new one stays saved, untested
   (``last_tested_at`` None), so it can be corrected.

The secrets go to the store (Windows Credential Manager) and never come back out.
"""

from __future__ import annotations

import logging

from ap_core.enums import TargetErp
from ap_core.errors import ErpConfigurationError
from ap_core.ports import Clock
from ap_epicor.connection import ConnectionStore, ErpConnection, StoredConnection
from ap_orchestrator.adapters import ErpAdapterRegistry
from ap_orchestrator.api import ErpConnectionRequest, ErpConnectionStatus

log = logging.getLogger(__name__)


def connection_status(
    connections: ConnectionStore, companies: list[str] | None = None
) -> ErpConnectionStatus:
    """The stored connection without its secrets."""
    stored = connections.load()
    if stored is None:
        return ErpConnectionStatus(configured=False)
    conn = stored.connection
    return ErpConnectionStatus(
        configured=True,
        base_url=conn.base_url,
        company=conn.company,
        plant=conn.plant,
        username=conn.username,
        verify_tls=conn.verify_tls,
        last_tested_at=stored.last_tested_at,
        companies=companies or [],
    )


async def configure_connection(
    request: ErpConnectionRequest,
    *,
    connections: ConnectionStore,
    registry: ErpAdapterRegistry,
    clock: Clock,
) -> ErpConnectionStatus:
    """Test the connection and keep it only when it works (see the module docstring)."""
    erp = registry.get(TargetErp.EPICOR)  # before anything is saved
    new = ErpConnection(
        base_url=request.base_url.strip().rstrip("/"),
        company=request.company.strip(),
        plant=request.plant.strip(),
        username=request.username.strip(),
        api_key=request.api_key,
        password=request.password,
        verify_tls=request.verify_tls,
    )
    previous = connections.load()
    connections.save(StoredConnection(connection=new))
    try:
        companies = sorted(c.company for c in await erp.list_companies())
        if new.company not in companies:
            seen = ", ".join(companies) or "none"
            raise ErpConfigurationError(
                f"company {new.company} not visible to this login",
                user_message=f"Epicor answered, but company {new.company} is not one this login "
                f"can use (it sees: {seen}). Check the company.",
            )
    except Exception:
        if previous is not None:
            connections.save(previous)
            log.warning("connection test failed: the previous connection was put back")
        raise
    connections.save(StoredConnection(connection=new, last_tested_at=clock.now()))
    return connection_status(connections, companies)


__all__ = ["configure_connection", "connection_status"]
