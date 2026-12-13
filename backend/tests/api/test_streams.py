"""Event streams read on notice, the tick store, the stop, and the answers' headers.

In one process: the app runs under its lifespan with an incremental ASGI client.
Notices need a commit, so these tests write through committed connections and
remove their rows at the end. The tests across two real API processes are in
``test_api_notices.py``.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import uuid
from collections.abc import AsyncIterator, Iterator, MutableMapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import APIRouter
from sqlalchemy import event, func, select, update
from sqlalchemy.engine import Engine
from structlog.testing import capture_logs

from policy_atlas.api.app import create_app
from policy_atlas.api.dev_issuer import init, mint_token
from policy_atlas.api.routers import access
from policy_atlas.api.routers import sse as sse_module
from policy_atlas.api.settings import Settings
from policy_atlas.api.streams import (
    ACCESS_CHANNEL,
    StreamRegistry,
    chain_stop_signal,
    conninfo,
    dispatch,
)
from policy_atlas.core import events, tick_store
from policy_atlas.core.liveness import tick_hub
from policy_atlas.core.schema import capability_run, live_tick, task
from policy_atlas.core.tick_store import NOTICE_MAX_BYTES, TickWriter, notice_payloads
from policy_atlas.runtime import fencing
from tests.api.test_sse import _owned_seed, _SseStream, _StreamingAsgiTransport
from tests.helpers import delete_task_data, seed_walk


@dataclass(frozen=True)
class _Api:
    client: httpx.AsyncClient
    app: Any
    headers: dict[str, str]
    owner_id: str
    #: Log lines from the moment the app starts.
    logged: list[MutableMapping[str, Any]]

    async def open_stream(self, task_id: uuid.UUID) -> _SseStream:
        context = self.client.stream("GET", f"/api/v1/tasks/{task_id}/events", headers=self.headers)
        response = await context.__aenter__()
        assert response.status_code == 200, await response.aread()
        return _SseStream(context, response)


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    return replace(
        Settings(
            "http://dev-issuer.local",
            "streams-test",
            None,
            init(tmp_path / "issuer"),
            "http://app.example.test",
            os.environ["DATABASE_URL"],
            release=42,
        ),
        **overrides,
    )


_large = APIRouter()


@_large.get("/test-only/large")
def _large_answer() -> dict[str, list[str]]:
    return {"items": [f"item {index}" for index in range(200)]}


@asynccontextmanager
async def _api(tmp_path: Path, **overrides: Any) -> AsyncIterator[_Api]:
    settings = _settings(tmp_path, **overrides)
    owner_id = f"owner-{uuid.uuid4()}"
    token = mint_token(
        owner_id, settings.oidc_issuer, settings.oidc_client_id, 600, tmp_path / "issuer"
    )
    app = create_app(settings=settings, routers=[_large])
    try:
        with capture_logs() as logged:
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=_StreamingAsgiTransport(app), base_url="http://testserver"
                ) as client,
            ):
                yield _Api(client, app, {"Authorization": f"Bearer {token}"}, owner_id, logged)
    finally:
        events.configure(notify=False)


@contextmanager
def _task(engine: Engine, owner_id: str) -> Iterator[uuid.UUID]:
    task_id, _ = _owned_seed(engine, owner_id)
    try:
        yield task_id
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def _rename(engine: Engine, task_id: uuid.UUID, name: str) -> None:
    with engine.begin() as conn:
        events.append(
            conn, task_id=task_id, run_id=None, event_type="task.renamed", payload={"name_to": name}
        )


def _renamed(name: str) -> Any:
    return lambda item: item.event == "task.updated" and (item.data or {}).get("name") == name


def _running_walk(engine: Engine, task_id: uuid.UUID) -> uuid.UUID:
    with engine.begin() as conn:
        walk = seed_walk(conn, task_id, capability="evidence_search", status="running")
    return walk.walk_id


async def _caught_up(stream: _SseStream) -> list[Any]:
    return await stream.collect_until(lambda item: item.comment == "replay.done")


@pytest.mark.slow
def test_a_new_event_reaches_a_stream_after_its_notice_and_nothing_is_read_between(
    engine: Engine, tmp_path: Path
) -> None:
    """With notices on, the stream reads on a notice and makes no other read meanwhile."""

    async def exercise() -> None:
        async with _api(tmp_path, events_notify=True, stream_slow_seconds=600.0) as api:
            # Opened after the listener connects: its read of every stream on connecting is done.
            await _listener_connected(api.logged)
            await _new_event_read_on_its_notice_only(engine, api)

    asyncio.run(exercise())


async def _listener_connected(logged: list[MutableMapping[str, Any]]) -> None:
    async with asyncio.timeout(5.0):
        while not any(entry["event"] == "api.listener_connected" for entry in logged):
            await asyncio.sleep(0.01)


async def _new_event_read_on_its_notice_only(engine: Engine, api: _Api) -> None:
    statements: list[str] = []
    app_engine = api.app.state.engine

    def count(*args: Any) -> None:
        statements.append(args[2])

    with _task(engine, api.owner_id) as task_id:
        stream = await api.open_stream(task_id)
        await _caught_up(stream)
        event.listen(app_engine, "before_cursor_execute", count)
        try:
            await asyncio.sleep(1.0)
            assert statements == []
            _rename(engine, task_id, "After a notice")
            await stream.collect_until(_renamed("After a notice"), timeout=5.0)
            assert statements
        finally:
            event.remove(app_engine, "before_cursor_execute", count)
            await stream.aclose()


def test_a_reply_notice_asks_for_the_reply_text_only_and_a_tick_notice_for_ticks_only() -> None:
    async def exercise() -> tuple[tuple[bool, ...], tuple[bool, ...]]:
        registry = StreamRegistry()
        task_id = uuid.uuid4()
        stream = registry.open(task_id=task_id, user_id="owner-1")
        reply = {"task_id": str(task_id), "user_id": "owner-1", "turn": str(uuid.uuid4())}
        dispatch(registry, events.NOTIFY_CHANNEL, json.dumps(reply))
        after_reply = stream.take()
        tick = {"tick": [[str(task_id), str(uuid.uuid4())]]}
        dispatch(registry, events.NOTIFY_CHANNEL, json.dumps(tick))
        return after_reply, stream.take()

    # (events, ticks, turns, access)
    assert asyncio.run(exercise()) == (
        (False, False, True, False),
        (False, True, False, False),
    )


def test_an_event_whose_notice_was_lost_arrives_within_the_slow_timer(
    engine: Engine, tmp_path: Path
) -> None:
    """The slow timer is the net: an event written with no notice still arrives."""

    async def exercise() -> None:
        async with _api(tmp_path, events_notify=True, stream_slow_seconds=0.5) as api:
            with _task(engine, api.owner_id) as task_id:
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                events.configure(notify=False)  # this event sends no notice
                _rename(engine, task_id, "No notice")
                await stream.collect_until(_renamed("No notice"), timeout=3.0)
                await stream.aclose()

    asyncio.run(exercise())


def test_with_notices_off_a_stream_reads_on_its_short_timer(engine: Engine, tmp_path: Path) -> None:
    """``EVENTS_NOTIFY=0``: no listener, and every event still arrives on the short timer."""

    async def exercise() -> None:
        async with _api(tmp_path, sse_poll_interval_seconds=0.1) as api:
            with _task(engine, api.owner_id) as task_id:
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                _rename(engine, task_id, "First")
                _rename(engine, task_id, "Second")
                items = await stream.collect_until(_renamed("Second"), timeout=3.0)
                await stream.aclose()
                assert [
                    (item.data or {})["name"] for item in items if item.event == "task.updated"
                ] == [
                    "First",
                    "Second",
                ]

    asyncio.run(exercise())


def test_the_backlog_ends_with_one_replay_done_comment(engine: Engine, tmp_path: Path) -> None:
    """``: replay.done`` follows the replayed events, once for the connection."""

    async def exercise() -> None:
        async with _api(tmp_path, sse_heartbeat_seconds=0.05) as api:
            with _task(engine, api.owner_id) as task_id:
                _rename(engine, task_id, "Replayed")
                stream = await api.open_stream(task_id)
                backlog = await _caught_up(stream)
                later = await stream.collect_until(lambda item: item.comment == "keep-alive")
                later += await stream.collect_until(lambda item: item.comment == "keep-alive")
                await stream.aclose()
                assert [item.event for item in backlog[:-1]] == ["task.updated"]
                assert all(item.comment != "replay.done" for item in later)

    asyncio.run(exercise())


def test_a_stream_ends_normally_when_the_process_stops(engine: Engine, tmp_path: Path) -> None:
    """The stop ends an open stream's response at once, with no error."""

    async def exercise() -> None:
        async with _api(tmp_path) as api:
            with _task(engine, api.owner_id) as task_id:
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                api.app.state.streams.stop()
                closed, items = await stream.drain_until_closed(timeout=2.0)
                await stream.aclose()
                assert closed
                assert [item for item in items if item.event is not None] == []

    asyncio.run(exercise())


def test_the_stop_signal_ends_streams_before_the_servers_own_handler_runs() -> None:
    """A handler in front of the server's: it stops the streams, then calls the server's."""
    order: list[str] = []
    previous = signal.getsignal(signal.SIGTERM)

    def server_handler(number: int, frame: Any) -> None:
        order.append("server")

    async def exercise() -> None:
        signal.signal(signal.SIGTERM, server_handler)
        put_back = chain_stop_signal(lambda: order.append("streams"))
        try:
            handler = signal.getsignal(signal.SIGTERM)
            assert callable(handler)
            handler(signal.SIGTERM, None)
            await asyncio.sleep(0)
        finally:
            put_back()
        assert signal.getsignal(signal.SIGTERM) is server_handler

    try:
        asyncio.run(exercise())
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert sorted(order) == ["server", "streams"]


def test_a_late_stream_gets_the_latest_tick_of_each_kind_and_the_lists_so_far(
    engine: Engine, tmp_path: Path
) -> None:
    """From the tick store: one tick for each stage (the latest), every query and note."""

    async def exercise() -> None:
        async with _api(tmp_path) as api:
            with _task(engine, api.owner_id) as task_id:
                walk = _running_walk(engine, task_id)
                tick_hub.begin_run(task_id, walk)
                tick_hub.publish_tick(task_id, stage="acquire", activity="Old")
                tick_hub.publish_tick(task_id, stage="screen", activity="Screening")
                tick_store.flush()
                tick_hub.publish_tick(task_id, stage="acquire", activity="Latest")
                for query in ("q1", "q2"):
                    tick_hub.publish_search_query(
                        task_id, backend="openalex", query=query, kind="topic", results=3
                    )
                for source in ("s1", "s2"):
                    tick_hub.publish_source_note(task_id, source_id=source, title="T", note="N")
                tick_hub.publish_delta(task_id, index=1, text="Half a ", mode="replace")
                tick_hub.publish_delta(task_id, index=1, text="section")
                tick_store.flush()
                stream = await api.open_stream(task_id)
                items = [item for item in await _caught_up(stream) if item.event is not None]
                await stream.aclose()
                ticks = [item.data["activity"] for item in items if item.event == "tick"]
                assert sorted(ticks) == ["Latest", "Screening"]
                assert [item.data["query"] for item in items if item.event == "search.query"] == [
                    "q1",
                    "q2",
                ]
                notes = [
                    item.data["source_id"] for item in items if item.event == "artefact.source_note"
                ]
                assert notes == ["s1", "s2"]
                (delta,) = [item.data for item in items if item.event == "artefact.section_delta"]
                assert (delta["mode"], delta["start"], delta["text"]) == (
                    "replace",
                    0,
                    "Half a section",
                )
                tick_hub.end_run(task_id, walk)

    asyncio.run(exercise())


def test_a_stream_sends_only_the_new_part_of_the_section_text(
    engine: Engine, tmp_path: Path
) -> None:
    """After the whole draft, each write sends the text past what was sent, with its offset."""

    async def exercise() -> None:
        async with _api(tmp_path) as api:
            with _task(engine, api.owner_id) as task_id:
                walk = _running_walk(engine, task_id)
                tick_hub.begin_run(task_id, walk)
                tick_hub.publish_delta(task_id, index=0, text="One. ", mode="replace")
                tick_store.flush()
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                tick_hub.publish_delta(task_id, index=0, text="Two.")
                tick_store.flush()
                (item,) = [
                    each
                    for each in await stream.collect_until(
                        lambda each: each.event == "artefact.section_delta"
                    )
                    if each.event == "artefact.section_delta"
                ]
                tick_hub.publish_delta(task_id, index=0, text="Again.", mode="replace")
                tick_store.flush()
                restart = (
                    await stream.collect_until(lambda each: each.event == "artefact.section_delta")
                )[-1]
                await stream.aclose()
                assert item.data is not None and restart.data is not None
                assert (item.data["mode"], item.data["start"], item.data["text"]) == (
                    "append",
                    5,
                    "Two.",
                )
                assert (restart.data["mode"], restart.data["start"], restart.data["text"]) == (
                    "replace",
                    0,
                    "Again.",
                )
                assert restart.data["attempt"] > item.data["attempt"]
                tick_hub.end_run(task_id, walk)

    asyncio.run(exercise())


def test_the_tick_store_holds_no_tick_of_a_run_that_ended(engine: Engine) -> None:
    """A walk's rows are deleted when its memory ends."""
    task_id, _ = _owned_seed(engine, f"owner-{uuid.uuid4()}")
    writer = TickWriter(engine, notify=False)
    try:
        walk = _running_walk(engine, task_id)
        tick_hub.begin_run(task_id, walk)
        tick_hub.publish_tick(task_id, stage="acquire", activity="Working")
        tick_hub.publish_source_note(task_id, source_id="s1", title="T", note="N")
        writer.flush()
        assert _stored(engine, walk) == 2
        tick_hub.end_run(task_id, walk)
        writer.flush()
        assert _stored(engine, walk) == 0
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def _stored(engine: Engine, walk: uuid.UUID) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                select(func.count())
                .select_from(live_tick)
                .where(live_tick.c.capability_run_id == walk)
            ).scalar_one()
        )


def test_a_worker_whose_lease_was_taken_over_is_refused_a_tick_write(engine: Engine) -> None:
    """The tick write checks the walk's fence; a lost fence drops the tick and raises nothing."""
    task_id, _ = _owned_seed(engine, f"owner-{uuid.uuid4()}")
    writer = TickWriter(engine, notify=False)
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    try:
        walk = _running_walk(engine, task_id)
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == walk)
                .values(claimed_by=mine, fence=1)
            )
        tick_hub.fence_hook = fencing.current
        with fencing.holding(fencing.Fence(walk, mine, 1)):
            tick_hub.begin_run(task_id, walk)
        tick_hub.publish_tick(task_id, stage="acquire", activity="Mine")
        writer.flush()
        assert _stored(engine, walk) == 1
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == walk)
                .values(claimed_by=theirs, fence=2)
            )
        tick_hub.publish_tick(task_id, stage="screen", activity="After the takeover")
        writer.flush()
        with engine.connect() as conn:
            keys = (
                conn.execute(select(live_tick.c.key).where(live_tick.c.capability_run_id == walk))
                .scalars()
                .all()
            )
        assert keys == ["acquire|"]
        tick_hub.end_run(task_id, walk)
        writer.flush()
        assert _stored(engine, walk) == 1, "a lost fence deletes nothing either"
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


@pytest.mark.slow
def test_no_notice_carries_content(engine: Engine) -> None:
    """Event and tick notices name ids only: no event payload, no tick text."""
    task_id, _ = _owned_seed(engine, f"owner-{uuid.uuid4()}")
    writer = TickWriter(engine, notify=True)
    secret = "words a person wrote"

    walk = _running_walk(engine, task_id)

    async def exercise() -> list[str]:
        async with await psycopg.AsyncConnection.connect(
            conninfo(os.environ["DATABASE_URL"]), autocommit=True
        ) as conn:
            await conn.execute(f"LISTEN {events.NOTIFY_CHANNEL}")
            await conn.execute(f"LISTEN {ACCESS_CHANNEL}")
            events.configure(notify=True)
            try:
                _rename(engine, task_id, secret)
                with engine.begin() as write:
                    events.append(
                        write,
                        task_id=task_id,
                        run_id=None,
                        event_type="run.queued",
                        payload={"capability_run_id": str(uuid.uuid4()), "note": secret},
                    )
            finally:
                events.configure(notify=False)
            tick_hub.begin_run(task_id, walk)
            tick_hub.publish_tick(task_id, stage="acquire", activity=secret)
            await asyncio.to_thread(writer.flush)
            with engine.begin() as write:
                write.execute(
                    update(task).where(task.c.task_id == task_id).values(visibility="org")
                )
            return [notice.payload async for notice in conn.notifies(timeout=2.0)]

    try:
        payloads = asyncio.run(exercise())
        tick_hub.end_run(task_id, walk)
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
    assert len(payloads) >= 4
    for payload in payloads:
        assert secret not in payload
        assert set(json.loads(payload)) <= {"task_id", "sequence", "user_id", "wake", "tick"}


def test_tick_notices_are_split_under_the_size_limit() -> None:
    """Many changed walks go out in several notices, each under 7,000 bytes."""
    changed = [(uuid.uuid4(), uuid.uuid4()) for _ in range(400)]
    payloads = notice_payloads(changed)
    assert len(payloads) > 1
    assert all(len(payload.encode()) <= NOTICE_MAX_BYTES for payload in payloads)
    sent = [tuple(pair) for payload in payloads for pair in json.loads(payload)["tick"]]
    assert sent == [(str(task_id), str(run_id)) for task_id, run_id in changed]


def test_every_answer_names_the_release(tmp_path: Path) -> None:
    """``X-Release`` on a JSON answer and on an error, and the browser may read it."""

    async def exercise() -> None:
        async with _api(tmp_path) as api:
            ok = await api.client.get("/healthz")
            missing = await api.client.get("/api/v1/tasks/not-a-uuid", headers=api.headers)
            preflight = await api.client.options(
                "/api/v1/tasks",
                headers={
                    "Origin": "http://app.example.test",
                    "Access-Control-Request-Method": "GET",
                },
            )
            simple = await api.client.get("/healthz", headers={"Origin": "http://app.example.test"})
        assert ok.headers["X-Release"] == "42"
        assert missing.headers["X-Release"] == "42"
        assert preflight.headers["Access-Control-Max-Age"] == "7200"
        exposed = {
            name.strip().lower()
            for name in simple.headers["Access-Control-Expose-Headers"].split(",")
        }
        assert {"retry-after", "x-release"} <= exposed

    asyncio.run(exercise())


def test_json_answers_are_compressed_and_streams_are_not(engine: Engine, tmp_path: Path) -> None:
    """gzip for a JSON answer the browser accepts it for; never for an event stream."""

    async def exercise() -> None:
        async with _api(tmp_path) as api:
            with _task(engine, api.owner_id) as task_id:
                headers = {**api.headers, "Accept-Encoding": "gzip"}
                listed = await api.client.get("/test-only/large", headers=headers)
                context = api.client.stream(
                    "GET", f"/api/v1/tasks/{task_id}/events", headers=headers
                )
                streamed = await context.__aenter__()
                encoding = streamed.headers.get("Content-Encoding")
                await context.__aexit__(None, None, None)
        assert listed.status_code == 200
        assert listed.headers.get("Content-Encoding") == "gzip"
        assert encoding is None

    asyncio.run(exercise())


def _deny_access(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every access check from now on says no (a revocation the stream was not told of)."""
    monkeypatch.setattr(
        sse_module, "may_read_task", lambda *_a, **_k: access.ReadCheck(False, False)
    )


async def _open_user_stream(api: _Api, headers: dict[str, str] | None = None) -> _SseStream:
    context = api.client.stream("GET", "/api/v1/me/events", headers=headers or api.headers)
    response = await context.__aenter__()
    assert response.status_code == 200, await response.aread()
    return _SseStream(context, response)


def _queue(
    engine: Engine, task_id: uuid.UUID, walk: uuid.UUID, event_type: str, **extra: Any
) -> None:
    with engine.begin() as conn:
        events.append(
            conn,
            task_id=task_id,
            run_id=None,
            event_type=event_type,
            payload={"capability_run_id": str(walk), **extra},
        )


def test_the_user_stream_sends_active_runs_on_connect_then_their_changes(
    engine: Engine, tmp_path: Path
) -> None:
    """Active parentless runs of the user's tasks on connect, with the capability; then changes."""

    async def exercise() -> None:
        async with _api(tmp_path, sse_poll_interval_seconds=0.1, sse_heartbeat_seconds=0.3) as api:
            with _task(engine, api.owner_id) as task_id:
                walk = _running_walk(engine, task_id)
                with engine.begin() as conn:
                    seed_walk(
                        conn, task_id, capability="evidence_search", status="running", parent=walk
                    )
                    seed_walk(conn, task_id, capability="evidence_search", status="succeeded")
                stream = await _open_user_stream(api)
                first = await stream.collect_until(lambda item: item.event == "run.status")
                _queue(engine, task_id, walk, "run.finished", status="succeeded")
                change = await stream.collect_until(
                    lambda item: (
                        item.event == "run.status"
                        and (item.data or {}).get("status") == "succeeded"
                    ),
                    timeout=3.0,
                )
                more = await stream.collect_until(lambda item: item.comment == "keep-alive")
                await stream.aclose()
                assert [item.data for item in first if item.event] == [
                    {
                        "type": "run.status",
                        "task_id": str(task_id),
                        "capability_run_id": str(walk),
                        "capability": "evidence_search",
                        "status": "running",
                        "occurred_at": (first[-1].data or {})["occurred_at"],
                    }
                ]
                assert change[-1].data is not None
                assert change[-1].data["capability_run_id"] == str(walk)
                assert [item for item in more if item.event] == []

    asyncio.run(exercise())


def test_the_user_stream_sends_running_when_a_run_handed_back_by_a_deploy_resumes(
    engine: Engine, tmp_path: Path
) -> None:
    """The hand-back says ``queued``; the resume's notice brings ``running`` with no timer."""

    def status_is(wanted: str) -> Any:
        return lambda item: (
            item.event == "run.status" and (item.data or {}).get("status") == wanted
        )

    async def exercise() -> None:
        async with _api(tmp_path, events_notify=True, stream_slow_seconds=600.0) as api:
            await _listener_connected(api.logged)
            with _task(engine, api.owner_id) as task_id:
                walk = _running_walk(engine, task_id)
                stream = await _open_user_stream(api)
                await stream.collect_until(status_is("running"))
                _queue(engine, task_id, walk, "run.queued", status="queued")
                await stream.collect_until(status_is("queued"), timeout=3.0)
                _queue(engine, task_id, walk, "run.resumed", stage="screen")
                resumed = await stream.collect_until(status_is("running"), timeout=3.0)
                await stream.aclose()
                assert resumed[-1].data is not None
                assert resumed[-1].data["capability_run_id"] == str(walk)

    asyncio.run(exercise())


def test_a_cancel_of_a_running_run_reaches_another_stream_of_the_task_and_not_history(
    engine: Engine, tmp_path: Path
) -> None:
    """The run still runs to its step end; the other view is told to re-read the task now."""

    async def exercise() -> None:
        async with _api(tmp_path, sse_poll_interval_seconds=0.1) as api:
            with _task(engine, api.owner_id) as task_id:
                walk = _running_walk(engine, task_id)
                other_tab = await api.open_stream(task_id)
                await _caught_up(other_tab)
                history = f"/api/v1/tasks/{task_id}/decisions"
                before = (await api.client.get(history, headers=api.headers)).json()
                cancelled = await api.client.post(
                    f"/api/v1/tasks/{task_id}/runs/{walk}/cancel", headers=api.headers
                )
                assert cancelled.status_code == 202
                assert cancelled.json()["status"] == "running"
                await other_tab.collect_until(
                    lambda item: item.event == "task.updated", timeout=3.0
                )
                await other_tab.aclose()
                after = (await api.client.get(history, headers=api.headers)).json()
                assert after["data"] == before["data"]

    asyncio.run(exercise())


def test_the_user_stream_sends_nothing_of_a_task_the_user_may_not_read(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An owned task the user can no longer read (deactivated) sends no frame."""

    async def exercise() -> None:
        async with _api(tmp_path, sse_poll_interval_seconds=0.1, sse_heartbeat_seconds=0.2) as api:
            with _task(engine, api.owner_id) as task_id:
                walk = _running_walk(engine, task_id)
                _deny_access(monkeypatch)
                stream = await _open_user_stream(api)
                _queue(engine, task_id, walk, "run.parked")
                items = await stream.collect_until(lambda item: item.comment == "keep-alive")
                items += await stream.collect_until(lambda item: item.comment == "keep-alive")
                await stream.aclose()
                assert [item for item in items if item.event] == []

    asyncio.run(exercise())


def test_the_eleventh_stream_of_a_user_on_one_process_gets_429(
    engine: Engine, tmp_path: Path
) -> None:
    """Task streams and user streams count together; the next one is refused with Retry-After."""

    async def exercise() -> None:
        async with _api(tmp_path) as api:
            with _task(engine, api.owner_id) as task_id:
                streams = [await api.open_stream(task_id) for _ in range(5)]
                streams += [await _open_user_stream(api) for _ in range(5)]
                refused = await api.client.get(
                    f"/api/v1/tasks/{task_id}/events", headers=api.headers
                )
                refused_user = await api.client.get("/api/v1/me/events", headers=api.headers)
                for stream in streams:
                    await stream.aclose()
                await asyncio.sleep(0.05)
                again = await api.open_stream(task_id)
                await again.aclose()
        for answer in (refused, refused_user):
            assert answer.status_code == 429
            assert answer.json()["error"]["code"] == "stream_limit"
            assert answer.headers["Retry-After"] == "60"

    asyncio.run(exercise())


def test_a_resumed_run_and_a_cut_step_map_to_their_frames(engine: Engine, tmp_path: Path) -> None:
    """A resumed run and a cut step become ``run.resumed`` and ``stage.restarted`` frames."""

    async def exercise() -> None:
        async with _api(tmp_path) as api:
            with _task(engine, api.owner_id) as task_id:
                walk = _running_walk(engine, task_id)
                _queue(engine, task_id, walk, "run.resumed", stage="screen")
                _queue(engine, task_id, walk, "component.cut", component="screen")
                _queue(engine, task_id, walk, "run.queued")
                stream = await api.open_stream(task_id)
                items = [item for item in await _caught_up(stream) if item.event]
                await stream.aclose()
        data = [item.data or {} for item in items]
        assert [
            (item.event, each["capability_run_id"]) for item, each in zip(items, data, strict=True)
        ] == [
            ("run.resumed", str(walk)),
            ("stage.restarted", str(walk)),
            ("run.status", str(walk)),
        ]
        assert (data[0]["stage"], data[1]["stage"], data[2]["status"]) == (
            "screen",
            "screen",
            "queued",
        )

    asyncio.run(exercise())


def test_a_lost_access_notice_still_closes_the_stream_within_the_slow_timer(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Notices on, but the access notice never reaches the stream: the slow timer closes it."""

    async def exercise() -> None:
        async with _api(tmp_path, events_notify=True, stream_slow_seconds=0.5) as api:
            with _task(engine, api.owner_id) as task_id:
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                _deny_access(monkeypatch)
                closed, items = await stream.drain_until_closed(timeout=3.0)
                await stream.aclose()
                assert closed
                assert [item for item in items if item.event] == []

    asyncio.run(exercise())
