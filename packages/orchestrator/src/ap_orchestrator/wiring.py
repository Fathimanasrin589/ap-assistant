"""The composition root: the one place that builds the real parts and plugs them together.

Owner: shared. ``build_app`` is task #21 (Person A); ``build_registry`` is task #22 (Person B),
which registers ``EpicorAdapter``. Until #22 is merged the registry is **empty**: the app
starts and ``/health`` answers, but the connection, lookup and import routes answer 422 "No
EPICOR adapter is set up in this app". Only the tests use the fake adapter.

One ``KeyringConnectionStore`` (``AP_CONFIG_DIR``) is shared by the ``/erp/connection``
routes and the adapter, so a connection saved with ``PUT`` is used by the next call.
"""

from __future__ import annotations

from fastapi import FastAPI

from ap_epicor.connection import ConnectionStore, KeyringConnectionStore
from ap_orchestrator.adapters import ErpAdapterRegistry
from ap_orchestrator.app import create_app
from ap_orchestrator.memory import MemoryAuditLog, MemoryJobStore, SystemClock
from ap_orchestrator.settings import AppSettings


def build_registry(connections: ConnectionStore) -> ErpAdapterRegistry:
    """The real ERP adapters.

    Task #22 registers ``EpicorAdapter(connections, EpicorSettings())`` here.
    """
    return ErpAdapterRegistry()


def build_app(settings: AppSettings | None = None) -> FastAPI:
    """The app with the real parts (jobs and audit in memory until the SQL store exists)."""
    settings = settings or AppSettings()
    connections = KeyringConnectionStore(settings.config_dir)
    clock = SystemClock()
    audit = MemoryAuditLog(clock)
    return create_app(
        settings,
        registry=build_registry(connections),
        connections=connections,
        jobs=MemoryJobStore(audit),
        audit=audit,
        clock=clock,
    )


__all__ = ["build_app", "build_registry"]
