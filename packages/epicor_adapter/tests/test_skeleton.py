"""The ap_epicor skeleton (task #3): every module names its owner, every stub its task."""

from __future__ import annotations

import ast
import asyncio
import importlib
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "ap_epicor"
OWNER_RE = re.compile(r"Owner: Person (?P<person>[AB])\.")
STUB_RE = re.compile(r"^#\d+ \(Person (?P<person>[AB])\): \S")

#: Every module the design lists, with its owner.
EXPECTED_OWNERS = {
    "adapter.py": "B",
    "client.py": "B",
    "config.py": "B",
    "connection.py": "B",
    "currency.py": "A",
    "errors.py": "B",
    "lookups.py": "A",
    "tableset.py": "B",
    "writer/attach.py": "A",
    "writer/batch.py": "B",
    "writer/header.py": "B",
    "writer/lines_misc.py": "B",
    "writer/lines_receipt.py": "A",
    "writer/tax.py": "B",
    "writer/verify.py": "B",
}


def _modules() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py") if p.name != "__init__.py")


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _stub_messages(tree: ast.Module) -> list[str]:
    """The message of every ``raise NotImplementedError("...")`` in a module."""
    messages = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            func = node.exc.func
            if isinstance(func, ast.Name) and func.id == "NotImplementedError":
                arg = node.exc.args[0] if node.exc.args else None
                assert isinstance(arg, ast.Constant), "a stub names its task as a string"
                messages.append(str(arg.value))
    return messages


def test_every_designed_module_exists() -> None:
    found = {p.relative_to(PACKAGE).as_posix() for p in _modules()}
    assert found == set(EXPECTED_OWNERS)


@pytest.mark.parametrize("relative", sorted(EXPECTED_OWNERS))
def test_module_names_its_owner(relative: str) -> None:
    docstring = ast.get_docstring(_tree(PACKAGE / relative)) or ""
    match = OWNER_RE.search(docstring)
    assert match, f"{relative}: docstring has no 'Owner: Person A.' or 'Owner: Person B.'"
    assert match["person"] == EXPECTED_OWNERS[relative]


@pytest.mark.parametrize("relative", sorted(EXPECTED_OWNERS))
def test_stubs_name_their_task_and_the_module_owner(relative: str) -> None:
    for message in _stub_messages(_tree(PACKAGE / relative)):
        match = STUB_RE.match(message)
        assert match, f"{relative}: stub message {message!r} must start '#<task> (Person X): '"
        assert match["person"] == EXPECTED_OWNERS[relative], f"{relative}: {message!r}"


@pytest.mark.parametrize(
    ("module", "function", "args", "task"),
    [
        ("ap_epicor.tableset", "rows", ({}, "APInvHed"), "#9"),
        ("ap_epicor.tableset", "first", ({}, "APInvHed"), "#9"),
        ("ap_epicor.errors", "epicor_error_message", (None,), "#6"),
    ],
)
def test_stub_raises_not_implemented_with_its_task(
    module: str, function: str, args: tuple[Any, ...], task: str
) -> None:
    stub = getattr(importlib.import_module(module), function)
    with pytest.raises(NotImplementedError, match=f"^{task} "):
        stub(*args)


@pytest.mark.parametrize(
    ("function", "args", "task"),
    [
        ("list_tax_codes", (None, "LB"), "#8"),
        ("find_duplicate_invoice", (None, "LB", "1", "INV-1"), "#13"),
    ],
)
def test_lookup_stub_raises_not_implemented_with_its_task(
    function: str, args: tuple[Any, ...], task: str
) -> None:
    stub = getattr(importlib.import_module("ap_epicor.lookups"), function)
    with pytest.raises(NotImplementedError, match=f"^{task} "):
        asyncio.run(stub(*args))


@pytest.mark.parametrize(
    ("module", "function", "args", "task"),
    [
        ("ap_epicor.writer.batch", "create_or_open_batch", (None, "LB", "G1", date.today()), "#10"),
        ("ap_epicor.writer.batch", "release_batch", (None, "LB", "G1"), "#10"),
        ("ap_epicor.writer.verify", "verify_invoice", (None, "LB", 1, "INV-1"), "#18"),
    ],
)
def test_writer_stub_raises_not_implemented_with_its_task(
    module: str, function: str, args: tuple[Any, ...], task: str
) -> None:
    stub = getattr(importlib.import_module(module), function)
    with pytest.raises(NotImplementedError, match=f"^{task} "):
        asyncio.run(stub(*args, correlation_id="test"))
