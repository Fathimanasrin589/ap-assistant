"""EpicorAdapter satisfies the ErpAdapter port and hands each lookup to lookups.py (task #3).

Needs the ap_core contracts from task #2; skipped until they are merged.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

pytest.importorskip("ap_core.ports", reason="needs the ap_core contracts from task #2")
pytest.importorskip("ap_core.enums", reason="needs the ap_core contracts from task #2")

from ap_core.enums import TargetErp
from ap_core.ports import ErpAdapter
from ap_epicor import adapter as adapter_module
from ap_epicor.adapter import EpicorAdapter


def _adapter() -> EpicorAdapter:
    return EpicorAdapter(connections=None, settings=None)  # type: ignore[arg-type]


def test_satisfies_the_erp_adapter_port() -> None:
    assert isinstance(_adapter(), ErpAdapter)
    assert _adapter().target_erp is TargetErp.EPICOR


def test_lookup_is_a_hand_off_to_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    client = object()
    calls: list[tuple[Any, ...]] = []

    async def fake_search_vendors(*args: Any, **kwargs: Any) -> list[str]:
        calls.append((args, kwargs))
        return ["vendor"]

    adapter = _adapter()
    monkeypatch.setattr(adapter, "_client_for", lambda company: client)
    monkeypatch.setattr(adapter_module.lookups, "search_vendors", fake_search_vendors)

    result = asyncio.run(adapter.search_vendors("LB", tax_id="100000000000003"))

    assert result == ["vendor"]
    assert calls == [
        (
            (client, "LB"),
            {"tax_id": "100000000000003", "name_query": None, "code": None, "limit": 25},
        )
    ]


def test_import_ap_invoice_is_task_19() -> None:
    with pytest.raises(NotImplementedError, match=r"^#19 \(Person B\)"):
        asyncio.run(_adapter().import_ap_invoice(None, correlation_id="t"))  # type: ignore[arg-type]
