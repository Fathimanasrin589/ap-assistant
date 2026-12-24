"""The ERP adapters the app can use, one per ERP (``ErpAdapterRegistry``).

Owner: Person A. Task #21 (feat/21-dev-api). Copied from recon-assistant's ``adapters``.

``wiring.py`` registers the real adapters (Epicor: task #22); tests register fakes. A new ERP
means a new adapter package registered here: nothing else in the orchestrator changes.
"""

from __future__ import annotations

from ap_core.enums import TargetErp
from ap_core.errors import ErpConfigurationError
from ap_core.ports import ErpAdapter


class ErpAdapterRegistry:
    """Adapters by ``TargetErp``."""

    def __init__(self) -> None:
        self._adapters: dict[TargetErp, ErpAdapter] = {}

    def register(self, adapter: ErpAdapter) -> None:
        """Add the adapter for its ``target_erp``. Registering one ERP twice is a mistake."""
        if adapter.target_erp in self._adapters:
            raise ValueError(f"an adapter for {adapter.target_erp.value} is already registered")
        self._adapters[adapter.target_erp] = adapter

    def get(self, target: TargetErp) -> ErpAdapter:
        """The adapter for ``target``; ErpConfigurationError when none is registered."""
        try:
            return self._adapters[target]
        except KeyError:
            raise ErpConfigurationError(
                f"no adapter registered for {target.value}",
                user_message=f"No {target.value} adapter is set up in this app.",
            ) from None

    def __contains__(self, target: object) -> bool:
        return target in self._adapters


__all__ = ["ErpAdapterRegistry"]
