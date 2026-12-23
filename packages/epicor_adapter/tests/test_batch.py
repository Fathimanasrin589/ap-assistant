"""The AP group writer (task #10), on the step 0 recordings. Never calls Epicor."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from ap_core.errors import ErpAmbiguousError, ErpError, ErpRejectedError
from ap_epicor.client import EpicorClient
from ap_epicor.config import EpicorSettings
from ap_epicor.connection import ErpConnection
from ap_epicor.writer.batch import create_or_open_batch, release_batch, unlock_stale_groups

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "epicor" / "non_po"
GROUP = "AGTEST02"
DAY = date(2026, 12, 23)
NO_GROUP: dict[str, Any] = {"value": []}


def recorded(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data


def answer(name: str, **changes: Any) -> dict[str, Any]:
    """A recorded answer, with some fields of its group row changed."""
    response: dict[str, Any] = recorded(name)["response"]
    response["parameters"]["ds"]["APInvGrp"][0].update(changes)
    return response


def listed(**changes: Any) -> dict[str, Any]:
    """The group list holding AGTEST02, free unless changed."""
    row = {
        "GroupID": GROUP,
        "FiscalYear": 2026,
        "FiscalPeriod": 12,
        "ActiveUserID": "",
        "PostInProcess": False,
        "ApplyDate": "2026-12-23T00:00:00Z",
    }
    return {"value": [row | changes]}


class Replay:
    """Gives the answers in order and keeps the requests. An exception is raised instead."""

    def __init__(self, *answers: Any) -> None:
        self._answers: Iterator[Any] = iter(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = next(self._answers)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, int):
            return httpx.Response(item, json={"ErrorMessage": "refused"})
        return httpx.Response(200, json=item)

    @property
    def methods(self) -> list[str]:
        return [r.url.path.rsplit("/", 1)[1] for r in self.requests]

    def body(self, index: int) -> Any:
        return json.loads(self.requests[index].content)


def client_for(replay: Replay) -> EpicorClient:
    connection = ErpConnection(
        base_url="https://epicor.example/server",
        company="LB",
        plant="MfgSys",
        username="testuser",
        api_key=SecretStr("k"),
        password=SecretStr("p"),
    )
    return EpicorClient(connection, EpicorSettings(), transport=httpx.MockTransport(replay))


async def open_group(replay: Replay, day: date = DAY) -> Any:
    return await create_or_open_batch(client_for(replay), "LB", GROUP, day, correlation_id="t")


async def release(replay: Replay) -> None:
    await release_batch(client_for(replay), "LB", GROUP, correlation_id="t")


# ------------------------------------------------------------------ create
async def test_creates_a_missing_group_with_the_recorded_requests() -> None:
    names = ("01_GetNewAPInvGrp", "02_OnChangeofApplyDate", "03_Update")
    replay = Replay(NO_GROUP, *(answer(n) for n in names))

    batch = await open_group(replay)

    assert replay.methods == ["APInvGrps", "GetNewAPInvGrp", "OnChangeofApplyDate", "Update"]
    for index, name in enumerate(names, start=1):
        assert replay.body(index) == recorded(name)["request"]["body"]
    assert batch.batch_id == GROUP
    assert batch.apply_date == DAY
    assert (batch.fiscal_year, batch.fiscal_period) == (2026, 12)
    assert batch.locked_by == "testuser"


async def test_the_group_is_read_as_a_list_with_a_filter() -> None:
    replay = Replay(listed())
    await open_group(replay)
    request = replay.requests[0]
    assert request.method == "GET"
    assert request.url.params["$filter"] == "GroupID eq 'AGTEST02'"


@pytest.mark.parametrize(
    "bad",
    [
        {"DateMessage": "The date is not in an open period."},
        {"row": {"ApplyDate": None}},
        {"row": {"ApplyDate": "2026-12-24T00:00:00"}},
    ],
)
async def test_an_apply_date_epicor_does_not_accept_saves_nothing(bad: dict[str, Any]) -> None:
    changed = answer("02_OnChangeofApplyDate", **bad.get("row", {}))
    changed["parameters"]["DateMessage"] = bad.get("DateMessage", "")
    replay = Replay(NO_GROUP, answer("01_GetNewAPInvGrp"), changed)

    with pytest.raises(ErpRejectedError) as caught:
        await open_group(replay)

    assert "Update" not in replay.methods
    assert bad.get("DateMessage", "") in caught.value.user_message


@pytest.mark.parametrize("changes", [{"GroupID": "AGTEST0"}, {"ApplyDate": "2026-12-24T00:00:00"}])
async def test_a_group_saved_with_other_values_is_refused(changes: dict[str, Any]) -> None:
    replay = Replay(
        NO_GROUP,
        answer("01_GetNewAPInvGrp"),
        answer("02_OnChangeofApplyDate"),
        answer("03_Update", **changes),
    )
    with pytest.raises(ErpRejectedError, match="Epicor saved group"):
        await open_group(replay)


async def test_an_unclear_save_is_ambiguous_and_the_retry_opens_the_same_group() -> None:
    first_try = Replay(
        NO_GROUP,
        answer("01_GetNewAPInvGrp"),
        answer("02_OnChangeofApplyDate"),
        httpx.ReadTimeout("no answer"),
    )
    with pytest.raises(ErpAmbiguousError):
        await open_group(first_try)
    assert first_try.methods.count("Update") == 1

    retry = Replay(listed(ActiveUserID="testuser"))
    batch = await open_group(retry)
    assert batch.batch_id == GROUP
    assert retry.methods == ["APInvGrps"]


@pytest.mark.parametrize("failure", [500, httpx.ReadTimeout("no answer"), {"unexpected": 1}])
async def test_no_group_is_created_when_the_list_cannot_be_read(failure: Any) -> None:
    replay = Replay(failure)
    with pytest.raises(ErpRejectedError):
        await open_group(replay)
    assert replay.methods == ["APInvGrps"]


# ------------------------------------------------------------------ open
@pytest.mark.parametrize("holder", ["", "testuser", "TestUser"])
async def test_opens_an_existing_group_that_is_free_or_ours(holder: str) -> None:
    replay = Replay(listed(ActiveUserID=holder))
    batch = await open_group(replay)
    assert batch.batch_id == GROUP
    assert replay.methods == ["APInvGrps"]


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({"ActiveUserID": "clerk.one"}, "group AGTEST02 is open in clerk.one's session"),
        ({"PostInProcess": True}, "being posted"),
        ({"ApplyDate": "2026-11-30T00:00:00Z"}, "has apply date 2026-11-30"),
        ({"ApplyDate": None}, "has no apply date"),
    ],
)
async def test_refuses_an_existing_group_that_must_not_be_used(
    changes: dict[str, Any], text: str
) -> None:
    replay = Replay(listed(**changes))
    with pytest.raises(ErpRejectedError) as caught:
        await open_group(replay)
    assert text in caught.value.user_message
    assert replay.methods == ["APInvGrps"]


# ------------------------------------------------------------------ release
@pytest.mark.parametrize("holder", ["testuser", ""])
async def test_release_sends_the_recorded_unlock(holder: str) -> None:
    replay = Replay(listed(ActiveUserID=holder), {})
    await release(replay)
    assert replay.methods == ["APInvGrps", "UnlockGroup"]
    assert replay.body(1) == recorded("13_UnlockGroup")["request"]["body"]


@pytest.mark.parametrize("found", [listed(ActiveUserID="clerk.one"), NO_GROUP])
async def test_release_leaves_a_missing_group_or_another_users_group(found: Any) -> None:
    replay = Replay(found)
    await release(replay)
    assert replay.methods == ["APInvGrps"]


async def test_release_still_unlocks_when_the_group_cannot_be_read() -> None:
    replay = Replay(500, {})
    await release(replay)
    assert replay.methods == ["APInvGrps", "UnlockGroup"]


async def test_a_failed_unlock_is_raised_and_not_retried() -> None:
    replay = Replay(listed(ActiveUserID="testuser"), 400)
    with pytest.raises(ErpError):
        await release(replay)
    assert replay.methods == ["APInvGrps", "UnlockGroup"]


# ------------------------------------------------------------------ stale groups
async def unlock_stale(replay: Replay, *group_ids: str) -> None:
    await unlock_stale_groups(client_for(replay), "LB", group_ids, correlation_id="t")


@pytest.mark.parametrize(
    "found", [listed(), listed(ActiveUserID="clerk.one"), NO_GROUP], ids=["free", "other", "none"]
)
async def test_a_stale_group_we_do_not_hold_is_left_alone(found: Any) -> None:
    replay = Replay(found)
    await unlock_stale(replay, GROUP)
    assert replay.methods == ["APInvGrps"]


async def test_one_failing_stale_group_does_not_stop_the_others() -> None:
    replay = Replay(500, listed(GroupID="G2", ActiveUserID="testuser"), {})
    with pytest.raises(ErpRejectedError):
        await unlock_stale(replay, "G1", "G2")
    assert replay.methods == ["APInvGrps", "APInvGrps", "UnlockGroup"]
    assert replay.body(2) == {"InGroupID": "G2"}
