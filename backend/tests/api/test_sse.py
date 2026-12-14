"""End-to-end SSE replay, tail, ownership, heartbeat, and tick coverage."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import httpx
import pytest
from pydantic import TypeAdapter
from sqlalchemy import false, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.schema import Table
from structlog.testing import capture_logs

from policy_atlas.api import continuation
from policy_atlas.api.app import create_app
from policy_atlas.api.contract import SseFrame
from policy_atlas.api.contract.sse import (
    ArtefactSectionCardFrame,
    ArtefactSectionClaimFrame,
    ArtefactSectionDeltaFrame,
    ArtefactSectionRevisingFrame,
    ArtefactSectionSourcesFrame,
    ArtefactSourceNoteFrame,
    CharacteriseThemesFrame,
    SearchQueryFrame,
)
from policy_atlas.api.dev_issuer import init, mint_token
from policy_atlas.api.routers import access, sse
from policy_atlas.api.routers.sse import _encode_ephemeral, _read, _summary
from policy_atlas.api.settings import Settings
from policy_atlas.api.stage_vocabulary import stage_for_payload
from policy_atlas.core import events, tick_store
from policy_atlas.core.liveness import Tick, tick_hub
from policy_atlas.core.schema import (
    app_user,
    event_log,
    project,
    project_membership,
    task,
)
from policy_atlas.ops import commands as ops_commands
from policy_atlas.runtime import runner as runner_module
from policy_atlas.runtime.runner import NullIO, WalkParked, run_plan
from tests.api.org_support import (
    make_org,
    make_project,
    make_task,
    ops_enrol,
    ops_set_admin,
    seeded,
    unique_email,
)
from tests.helpers import continue_answered, delete_task_data, seed_walk
from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
from tests.runtime.test_steering import _insert_plan_row


class _QueueStream(httpx.AsyncByteStream):
    """Response stream backed by an ASGI body's incremental byte queue."""

    def __init__(
        self,
        queue: asyncio.Queue[bytes | BaseException | None],
        task: asyncio.Task[None],
    ):
        self._queue = queue
        self._task = task

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item

    async def aclose(self) -> None:
        """Cancel the endpoint task when the test stops consuming an infinite stream."""
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task


class _StreamingAsgiTransport(httpx.AsyncBaseTransport):
    """ASGI transport that exposes body chunks before an infinite response completes.

    httpx's built-in ``ASGITransport`` buffers all body chunks.  SSE never
    completes, so the test-only transport mirrors its request handling while
    queueing response chunks as they are emitted.
    """

    def __init__(self, app: Any) -> None:
        self._app = app

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Run one ASGI request until headers are ready, then stream its body queue."""
        assert isinstance(request.stream, httpx.AsyncByteStream)
        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": request.method,
            "headers": [(key.lower(), value) for key, value in request.headers.raw],
            "scheme": request.url.scheme,
            "path": request.url.path,
            "raw_path": request.url.raw_path.split(b"?")[0],
            "query_string": request.url.query,
            "server": (request.url.host, request.url.port),
            "client": ("127.0.0.1", 123),
            "root_path": "",
        }
        request_chunks = request.stream.__aiter__()
        request_complete = False
        response_started = asyncio.Event()
        response_complete = asyncio.Event()
        body_queue: asyncio.Queue[bytes | BaseException | None] = asyncio.Queue()
        status_code: int | None = None
        response_headers: list[tuple[bytes, bytes]] | None = None

        async def receive() -> dict[str, Any]:
            nonlocal request_complete
            if request_complete:
                await response_complete.wait()
                return {"type": "http.disconnect"}
            try:
                body = await anext(request_chunks)
            except StopAsyncIteration:
                request_complete = True
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.request", "body": body, "more_body": True}

        async def send(message: dict[str, Any]) -> None:
            nonlocal status_code, response_headers
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                response_headers = list(message.get("headers", []))
                response_started.set()
                return
            if message["type"] == "http.response.body":
                body = message.get("body", b"")
                if body and request.method != "HEAD":
                    await body_queue.put(body)
                if not message.get("more_body", False):
                    response_complete.set()
                    await body_queue.put(None)

        async def run_app() -> None:
            nonlocal response_headers, status_code
            try:
                await self._app(scope, receive, send)
            except asyncio.CancelledError:
                raise
            except BaseException as exc:
                if not response_started.is_set():
                    status_code = 500
                    response_headers = []
                    response_started.set()
                await body_queue.put(exc)
                response_complete.set()
                await body_queue.put(None)

        task = asyncio.create_task(run_app())
        await response_started.wait()
        assert status_code is not None
        assert response_headers is not None
        return httpx.Response(
            status_code,
            headers=response_headers,
            stream=_QueueStream(body_queue, task),
            request=request,
        )


@dataclass(frozen=True)
class _SseItem:
    """One parsed SSE frame or comment line."""

    event: str | None
    data: dict[str, Any] | None
    sequence: int | None
    comment: str | None = None


class _SseStream:
    """Incremental SSE parser with bounded collection and deterministic closure."""

    def __init__(self, response_context: Any, response: httpx.Response) -> None:
        self._response_context = response_context
        self._response = response
        self._lines = response.aiter_lines()

    async def next(self, *, timeout: float = 3.0) -> _SseItem:
        """Read the next complete frame or keep-alive comment within ``timeout`` seconds."""
        fields: dict[str, str] = {}
        while True:
            line = await asyncio.wait_for(anext(self._lines), timeout=timeout)
            if line.startswith(":"):
                return _SseItem(event=None, data=None, sequence=None, comment=line[1:].strip())
            if not line:
                if not fields:
                    continue
                data = json.loads(fields["data"])
                sequence = int(fields["id"]) if "id" in fields else None
                return _SseItem(event=fields.get("event"), data=data, sequence=sequence)
            key, _, value = line.partition(":")
            fields[key] = value.lstrip()

    async def collect_until(
        self,
        predicate: Callable[[_SseItem], bool],
        *,
        timeout: float = 5.0,
    ) -> list[_SseItem]:
        """Collect frames through the first item satisfying ``predicate``."""
        items: list[_SseItem] = []
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError("SSE predicate was not reached")
            item = await self.next(timeout=remaining)
            items.append(item)
            if predicate(item):
                return items

    async def drain_until_closed(
        self, *, timeout: float = 5.0
    ) -> tuple[bool, list[_SseItem]]:
        """Consume whatever remains, reporting closure **and what arrived**.

        The revocation cases' assertion, in two halves. A closed stream is the
        *absence* of further output plus a completed HTTP body, so this drains
        until the body ends (``StopAsyncIteration``) and calls a stream that is
        merely quiet a failure rather than a pass.

        It returns the drained items rather than discarding them because
        "closes eventually" is the weaker half of the property. A stream that
        emits one more frame about the task and *then* closes passes
        "closed" and still disclosed the frame — which is exactly what the
        pre-fix loop did with a tick, having yielded it before the tail
        re-authorised. The caller asserts on the list.
        """
        items: list[_SseItem] = []
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return False, items
            try:
                items.append(await self.next(timeout=remaining))
            except StopAsyncIteration:
                return True, items
            except TimeoutError:
                return False, items

    async def closed(self, *, timeout: float = 5.0) -> bool:
        """Report whether the response ends in time, ignoring what it carried."""
        closed, _ = await self.drain_until_closed(timeout=timeout)
        return closed

    async def aclose(self) -> None:
        """Stop consumption and cancel the app-side generator."""
        await self._response_context.__aexit__(None, None, None)


@dataclass(frozen=True)
class _ApiSession:
    """Lifespan-managed app and authenticated clients for an SSE scenario."""

    client: httpx.AsyncClient
    owner_headers: dict[str, str]
    other_headers: dict[str, str]
    owner_id: str
    other_id: str

    async def open_stream(
        self,
        task_id: uuid.UUID,
        *,
        cursor: int = 0,
        headers: dict[str, str] | None = None,
    ) -> _SseStream:
        """Open an authenticated SSE response and return its incremental parser.

        Defaults to the owner. The phase-6 revocation cases pass
        ``other_headers`` to hold a *colleague's* stream open, which is the
        only stream any of the four revocation events can close.
        """
        context = self.client.stream(
            "GET",
            f"/api/v1/tasks/{task_id}/events?cursor={cursor}",
            headers=headers if headers is not None else self.owner_headers,
        )
        response = await context.__aenter__()
        assert response.status_code == 200, await response.aread()
        return _SseStream(context, response)


@asynccontextmanager
async def _api_session(
    tmp_path: Path,
    *,
    heartbeat_seconds: float = 15.0,
    poll_seconds: float = 0.01,
    overrides: dict[Callable[..., object], Callable[..., object]] | None = None,
    features_on: frozenset[str] | None = None,
) -> AsyncIterator[_ApiSession]:
    """Create a dev-issuer app under its lifespan with an incremental ASGI client."""
    key_dir = tmp_path / "issuer"
    owner_id = f"owner-{uuid.uuid4()}"
    settings = Settings(
        "http://dev-issuer.local",
        "sse-test",
        None,
        init(key_dir),
        "http://app.example.test",
        os.environ["DATABASE_URL"],
        sse_poll_interval_seconds=poll_seconds,
        sse_heartbeat_seconds=heartbeat_seconds,
        **cast(Any, {} if features_on is None else {"features_on": features_on}),
    )
    other_id = f"other-{uuid.uuid4()}"
    # Ten minutes, not one: the replay test outlived a 60 s token under a loaded
    # eight-worker suite and read a 401 as its failure (task 056 review).
    owner = mint_token(owner_id, settings.oidc_issuer, settings.oidc_client_id, 600, key_dir)
    other = mint_token(other_id, settings.oidc_issuer, settings.oidc_client_id, 600, key_dir)
    app = create_app(settings=settings)
    app.dependency_overrides.update(overrides or {})
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=_StreamingAsgiTransport(app), base_url="http://testserver"
    ) as client:
        yield _ApiSession(
            client=client,
            owner_headers={"Authorization": f"Bearer {owner}"},
            other_headers={"Authorization": f"Bearer {other}"},
            owner_id=owner_id,
            other_id=other_id,
        )


def _owned_seed(engine: Engine, owner_id: str) -> tuple[uuid.UUID, uuid.UUID]:
    """Create the fixture corpus task and attach it to the API-session owner."""
    task_id, scope_id = _seed_task(engine)
    with engine.begin() as conn:
        conn.execute(
            update(task)
            .where(task.c.task_id == task_id)
            .values(owner_user_id=owner_id)
        )
    return task_id, scope_id


def _plan_walk(
    engine: Engine,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    *,
    steering: str,
) -> tuple[Any, uuid.UUID]:
    """Build a small approved fixture plan and persist its plan row."""
    plan = _base_plan(
        analysis_depth="landscape",
        components=["characterise"],
        grouping_facets=None,
        steering_mode=steering,
    )
    plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
    return plan, plan_id


def _run_walk(
    engine: Engine,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    plan: Any,
    plan_id: uuid.UUID,
    *,
    io: Any = None,
) -> Any:
    """Run one fixture walk through the real runner seam."""
    return run_plan(
        engine,
        task_id=task_id,
        evidence_scope_id=scope_id,
        plan=plan,
        plan_id=plan_id,
        plan_version=1,
        plan_row_id=plan_id,
        backends=_runner_backends(),
        io=io,
    )


def _cleanup(engine: Engine, task_id: uuid.UUID | None) -> None:
    """Delete committed fixture data after a streaming test."""
    if task_id is not None:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def _persisted(items: list[_SseItem]) -> list[_SseItem]:
    """Return durable frames while excluding comments and ephemeral ticks."""
    return [item for item in items if item.sequence is not None]


def _sequence(item: _SseItem) -> int:
    """Return a persisted item's non-null cursor sequence."""
    assert item.sequence is not None
    return item.sequence


def _finished(item: _SseItem) -> bool:
    """Identify the terminal public run-status frame."""
    return item.event == "run.status" and item.data is not None and item.data["status"] in {
        "succeeded",
        "degraded",
        "failed",
        "aborted",
    }


def _live_run(engine: Engine, task_id: uuid.UUID) -> uuid.UUID:
    """Give the task a running walk and begin the hub's memory for it, as the runner does.

    Live progress is stored under the task's current run, so a tick needs one.
    """
    with engine.begin() as conn:
        walk = seed_walk(conn, task_id, capability="evidence_search", status="running")
    tick_hub.begin_run(task_id, walk.walk_id)
    return walk.walk_id


def _written() -> None:
    """Write the hub's changes to the tick store now, as the tick writer does every 0.5 s."""
    tick_store.flush()


async def _caught_up(stream: _SseStream) -> None:
    """Wait for the end of the stream's backlog (the ``: replay.done`` comment)."""
    await stream.collect_until(lambda item: item.comment == "replay.done")


def test_reading_the_documents_counts_reads_done_while_collecting() -> None:
    """Documents read during collection count on the reading row."""
    frames = sse._frames_for_row(
        cast(Connection, None),
        task_id=uuid.uuid4(),
        row={
            "event_type": "component.completed",
            "run_id": uuid.uuid4(),
            "sequence": 4,
            "occurred_at": datetime.now(UTC),
            "payload": {
                "component": "first_read",
                "registry_component": "first_read",
                "documents": 341,
                "read": 0,
                "already_read": 341,
                "failed": 0,
                "wall_clock_s": 0.12,
            },
        },
        all_events=[],
    )
    assert len(frames) == 1
    assert frames[0]["counts"] == [{"value": 341, "noun": "read"}]
    assert frames[0]["seconds"] == 0.12


def test_stage_completed_summary_flattens_nested_round_index() -> None:
    """Search-loop round_index is nested; the public summary must surface it."""
    summary = _summary(
        {
            "component": "acquire",
            "registry_component": "acquire",
            "search": {"round_index": 2, "queries_run": 4},
        }
    )
    assert summary["round_index"] == 2
    assert "search" not in summary
    assert "component" not in summary


def _tick_data(encoded: str) -> dict[str, Any]:
    lines = encoded.strip().split("\n")
    assert lines[0] == "event: tick"
    assert not any(line.startswith("id:") for line in lines)
    data: dict[str, Any] = json.loads(lines[1].removeprefix("data: "))
    return data


def test_tick_with_counts_serialises_them() -> None:
    """A counted tick carries its activity, count, unit and liveness fields."""
    tick = Tick(
        stage="ingest",
        activity="Reading full texts",
        occurred_at=datetime.now(UTC),
        done=3,
        total=10,
        unit="documents",
        heartbeat=True,
    )
    data = _tick_data(_encode_ephemeral(tick))
    assert data["stage"] == "ingest"
    assert (data["done"], data["total"], data["unit"]) == (3, 10, "documents")
    assert data["activity"] == "Reading full texts"
    assert data["heartbeat"] is True


def test_tick_without_counts_sends_them_as_null() -> None:
    """A tick with no honest count keeps its nullable fields on the wire."""
    tick = Tick(
        stage="acquire",
        activity="Searching a source database",
        occurred_at=datetime.now(UTC),
    )
    data = _tick_data(_encode_ephemeral(tick))
    assert set(data) == {
        "type",
        "ephemeral",
        "stage",
        "activity",
        "done",
        "total",
        "unit",
        "section",
        "heartbeat",
        "capability_run_id",
        "occurred_at",
    }
    assert (data["done"], data["total"], data["unit"]) == (None, None, None)
    assert data["section"] is None
    assert data["capability_run_id"] is None
    assert data["heartbeat"] is False
    stageless = _tick_data(
        _encode_ephemeral(
            Tick(stage=None, activity="Working", occurred_at=datetime.now(UTC))
        )
    )
    assert stageless["stage"] is None


def test_a_tick_names_its_walk() -> None:
    """Round 11: an option search's tick carries its own walk, so the page can drop it."""
    walk = uuid.uuid4()
    tick = Tick(stage="acquire", activity="Searching", occurred_at=datetime.now(UTC), run_id=walk)
    assert _tick_data(_encode_ephemeral(tick))["capability_run_id"] == str(walk)


def test_sse_replay_idempotence_and_cursor_suffix(engine: Engine, tmp_path: Path) -> None:
    """Replay rebuilds the same durable narrative and cursors select its exact suffix."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, scope_id = _owned_seed(engine, api.owner_id)
                plan, plan_id = _plan_walk(engine, task_id, scope_id, steering="unattended")
                outcome = await asyncio.to_thread(
                    _run_walk, engine, task_id, scope_id, plan, plan_id
                )
                assert outcome.status == "succeeded"

                first_stream = await api.open_stream(task_id)
                first = _persisted(await first_stream.collect_until(_finished))
                await first_stream.aclose()
                second_stream = await api.open_stream(task_id)
                second = _persisted(await second_stream.collect_until(_finished))
                await second_stream.aclose()

                assert [(item.sequence, item.event, item.data) for item in second] == [
                    (item.sequence, item.event, item.data) for item in first
                ]
                assert [_sequence(item) for item in first] == sorted(
                    _sequence(item) for item in first
                )
                assert first[0].data is not None and first[0].data["status"] == "running"
                assert first[-1].data is not None and first[-1].data["status"] == "succeeded"
                with engine.connect() as conn:
                    started = sum(
                        event["event_type"] == "run.started"
                        and isinstance(event["payload"], dict)
                        and stage_for_payload(event["payload"]) is not None
                        for event in events.read(conn, task_id)
                    )
                # screen_full still writes run.started but is not a public
                # stage, so the counts match the mapped subset (ingest_full_text
                # maps to ``ingest`` since task 056).
                assert sum(item.event == "stage.started" for item in first) == started

                cursor = first[len(first) // 2].sequence
                assert cursor is not None
                suffix_stream = await api.open_stream(task_id, cursor=cursor)
                suffix = _persisted(await suffix_stream.collect_until(_finished))
                await suffix_stream.aclose()
                assert [(item.sequence, item.event, item.data) for item in suffix] == [
                    (item.sequence, item.event, item.data)
                    for item in first
                    if _sequence(item) > cursor
                ]
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


@pytest.mark.slow
def test_sse_backlog_to_tail_has_no_duplicate_or_missing_mapped_sequences(
    engine: Engine, tmp_path: Path, monkeypatch: Any
) -> None:
    """A stream crossing its snapshot cutoff observes every mapped durable event once."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        walk: asyncio.Task[Any] | None = None
        original = runner_module._run_step_attempt
        entered = threading.Event()

        def slow_attempt(*args: Any, **kwargs: Any) -> Any:
            entered.set()
            threading.Event().wait(0.15)
            return original(*args, **kwargs)

        monkeypatch.setattr(runner_module, "_run_step_attempt", slow_attempt)
        try:
            async with _api_session(tmp_path) as api:
                task_id, scope_id = _owned_seed(engine, api.owner_id)
                plan, plan_id = _plan_walk(engine, task_id, scope_id, steering="unattended")
                walk = asyncio.create_task(
                    asyncio.to_thread(_run_walk, engine, task_id, scope_id, plan, plan_id)
                )
                assert await asyncio.to_thread(entered.wait, 2.0)
                stream = await api.open_stream(task_id)
                observed = _persisted(await stream.collect_until(_finished, timeout=10.0))
                await stream.aclose()
                assert (await walk).status == "succeeded"

                with engine.connect() as conn:
                    rows = events.read(conn, task_id)
                    from policy_atlas.api.routers import sse

                    expected = [
                        frame["sequence"]
                        for frame in sse._map_rows(
                            conn, task_id=task_id, rows=rows, through=None
                        )
                    ]
                observed_ids = [_sequence(item) for item in observed]
                assert observed_ids == sorted(observed_ids)
                assert len(observed_ids) == len(set(observed_ids))
                assert set(observed_ids) == set(expected)
        finally:
            # A walk still running holds its step's transaction; removing its
            # rows under it would wait on that transaction for ever.
            if walk is not None:
                with suppress(BaseException):
                    await walk
            _cleanup(engine, task_id)

    asyncio.run(exercise())


class _ParkOnceIO:
    """Park the first after-component pause of a real fixture walk."""

    def check_in(self, component: str, payload: dict[str, Any]) -> None:
        """Discard deterministic check-in chatter before the parked boundary."""
        del component, payload

    def pause(self, point: dict[str, Any], render: str) -> Any:
        """Park at the first after-component decision point."""
        del render
        if point["boundary"] == "after_component":
            raise WalkParked()
        from policy_atlas.runtime.steering import Continue

        return Continue()


def test_sse_parked_pending_then_resolved_history(engine: Engine, tmp_path: Path) -> None:
    """A parked replay ends pending; after continuation it replays pending then resolved."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, scope_id = _owned_seed(engine, api.owner_id)
                plan, plan_id = _plan_walk(engine, task_id, scope_id, steering="frequent")
                parked = await asyncio.to_thread(
                    _run_walk, engine, task_id, scope_id, plan, plan_id, io=_ParkOnceIO()
                )
                assert parked.status == "paused"
                assert parked.capability_run_id is not None

                stream = await api.open_stream(task_id)
                before = _persisted(
                    await stream.collect_until(
                        lambda item: item.event == "run.status"
                        and item.data is not None
                        and item.data["status"] == "paused"
                    )
                )
                await stream.aclose()
                pending = [item for item in before if item.event == "checkin.pending"]
                assert len(pending) == 1
                assert not [item for item in before if item.event == "checkin.resolved"]
                assert pending[0].data is not None
                check_in_id = uuid.UUID(pending[0].data["check_in"]["check_in_id"])

                answer = await asyncio.to_thread(
                    continuation.answer_check_in,
                    engine,
                    task_id=task_id,
                    check_in_id=check_in_id,
                    response={"kind": "option", "option_id": "continue"},
                    actor=api.owner_id,
                )
                assert (
                    await asyncio.to_thread(
                        continue_answered,
                        engine,
                        task_id=task_id,
                        capability_run_id=answer.capability_run_id,
                        backends=_runner_backends(),
                        io=NullIO(),
                    )
                ).status == "succeeded"

                history_stream = await api.open_stream(task_id)
                history = _persisted(await history_stream.collect_until(_finished, timeout=10.0))
                await history_stream.aclose()
                pending_index = next(
                    index
                    for index, item in enumerate(history)
                    if item.event == "checkin.pending"
                    and item.data is not None
                    and item.data["check_in"]["check_in_id"] == str(check_in_id)
                )
                resolved_index = next(
                    index
                    for index, item in enumerate(history)
                    if item.event == "checkin.resolved"
                    and item.data is not None
                    and item.data["check_in_id"] == str(check_in_id)
                )
                assert pending_index < resolved_index
                response = await api.client.get(
                    f"/api/v1/tasks/{task_id}/check-ins", headers=api.owner_headers
                )
                assert response.status_code == 200
                assert response.json()["data"] == []
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_sse_idle_stream_emits_a_heartbeat(engine: Engine, tmp_path: Path) -> None:
    """The injectable heartbeat interval produces an SSE comment for an idle task."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                item = await stream.next(timeout=1.0)
                await stream.aclose()
                assert item.comment == "keep-alive"
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_sse_requires_authentication_and_owner_scope(engine: Engine, tmp_path: Path) -> None:
    """The stream rejects missing credentials and hides another owner's task."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                unauthenticated = await api.client.get(f"/api/v1/tasks/{task_id}/events")
                cross_owner = await api.client.get(
                    f"/api/v1/tasks/{task_id}/events", headers=api.other_headers
                )
                assert unauthenticated.status_code == 401
                assert cross_owner.status_code == 404
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_sse_tick_is_ephemeral_and_has_no_cursor_id(engine: Engine, tmp_path: Path) -> None:
    """A liveness tick reaches a live stream without adding an event-log row."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                with engine.connect() as conn:
                    before = conn.execute(
                        select(event_log.c.event_id).where(event_log.c.task_id == task_id)
                    ).all()
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                tick_hub.publish_tick(
                    task_id, stage="acquire", activity="Test tick"
                )
                _written()
                item = await stream.next(timeout=1.0)
                await stream.aclose()
                with engine.connect() as conn:
                    after = conn.execute(
                        select(event_log.c.event_id).where(event_log.c.task_id == task_id)
                    ).all()
                assert item.event == "tick"
                assert item.sequence is None
                assert item.data is not None and item.data["activity"] == "Test tick"
                assert after == before
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_sse_snapshot_sends_last_ticks_then_the_draft_after_the_replay(
    engine: Engine, tmp_path: Path
) -> None:
    """A reconnect receives replay, stage snapshots, then the whole current draft."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                with engine.begin() as conn:
                    events.append(
                        conn,
                        task_id=task_id,
                        run_id=None,
                        event_type="task.renamed",
                        payload={"name_to": "Replay before snapshot"},
                    )
                _live_run(engine, task_id)
                tick_hub.publish_tick(
                    task_id, stage="acquire", activity="Searching"
                )
                tick_hub.publish_tick(
                    task_id, stage="screen", activity="Screening"
                )
                tick_hub.publish_delta(
                    task_id, index=2, text="Draft", mode="replace"
                )
                tick_hub.publish_delta(task_id, index=2, text=" continues")
                _written()

                stream = await api.open_stream(task_id)
                items = await stream.collect_until(
                    lambda item: item.event == "artefact.section_delta"
                )
                await stream.aclose()

                assert [item.event for item in items] == [
                    "task.updated",
                    "tick",
                    "tick",
                    "artefact.section_delta",
                ]
                assert [item.sequence is not None for item in items] == [
                    True,
                    False,
                    False,
                    False,
                ]
                assert [
                    item.data["activity"]
                    for item in items[1:3]
                    if item.data is not None
                ] == ["Searching", "Screening"]
                assert items[-1].data is not None
                assert items[-1].data["mode"] == "replace"
                assert items[-1].data["text"] == "Draft continues"
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_sse_delta_and_revising_frames_have_no_id_line(
    engine: Engine, tmp_path: Path
) -> None:
    """Published writer messages arrive as validated cursor-free frames."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                tick_hub.publish_delta(
                    task_id, index=1, text="A draft sentence.", mode="replace"
                )
                tick_hub.publish_revising(task_id, index=1, spans=[(2, 7), (9, 12)])
                _written()
                items = await stream.collect_until(
                    lambda item: item.event == "artefact.section_revising"
                )
                await stream.aclose()

                frames = _frames(items)
                assert [item.event for item in frames] == [
                    "artefact.section_delta",
                    "artefact.section_revising",
                ]
                assert all(item.sequence is None for item in frames)
                adapter: TypeAdapter[SseFrame] = TypeAdapter(SseFrame)
                validated = [adapter.validate_python(item.data) for item in frames]
                assert isinstance(validated[0], ArtefactSectionDeltaFrame)
                assert isinstance(validated[1], ArtefactSectionRevisingFrame)
                assert [(span.start, span.end) for span in validated[1].spans] == [
                    (2, 7),
                    (9, 12),
                ]
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_sse_sources_and_claim_frames_have_no_id_line(
    engine: Engine, tmp_path: Path
) -> None:
    """The sources read and the citations bound arrive as validated cursor-free frames."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                tick_hub.publish_sources(
                    task_id, index=1, sources=[("tss-1", "Smith 2023"), ("tss-2", "DfE 2022")]
                )
                tick_hub.publish_delta(
                    task_id, index=1, text="A draft sentence.", mode="replace"
                )
                tick_hub.publish_claim(
                    task_id, index=1, start=2, end=17, sources=[("tss-2", "DfE 2022")]
                )
                _written()
                items = await stream.collect_until(
                    lambda item: item.event == "artefact.section_claim"
                )
                await stream.aclose()

                # One write of the draft: its text first, then what is bound to it.
                frames = _frames(items)
                assert [item.event for item in frames] == [
                    "artefact.section_delta",
                    "artefact.section_sources",
                    "artefact.section_claim",
                ]
                assert all(item.sequence is None for item in frames)
                adapter: TypeAdapter[SseFrame] = TypeAdapter(SseFrame)
                validated = [adapter.validate_python(item.data) for item in frames]
                assert isinstance(validated[1], ArtefactSectionSourcesFrame)
                assert [(s.source_id, s.title) for s in validated[1].sources] == [
                    ("tss-1", "Smith 2023"),
                    ("tss-2", "DfE 2022"),
                ]
                assert isinstance(validated[2], ArtefactSectionClaimFrame)
                assert (validated[2].index, validated[2].start, validated[2].end) == (1, 2, 17)
                assert [s.title for s in validated[2].sources] == ["DfE 2022"]
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_sse_snapshot_sends_the_sources_and_claims_after_the_draft(
    engine: Engine, tmp_path: Path
) -> None:
    """A reconnect mid-section gets the draft, then the sources read, then each citation."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                tick_hub.publish_sources(task_id, index=2, sources=[("tss-1", "Smith 2023")])
                tick_hub.publish_delta(task_id, index=2, text="Draft text.", mode="replace")
                tick_hub.publish_claim(
                    task_id, index=2, start=0, end=5, sources=[("tss-1", "Smith 2023")]
                )
                _written()

                stream = await api.open_stream(task_id)
                items = await stream.collect_until(
                    lambda item: item.event == "artefact.section_claim"
                )
                await stream.aclose()

                frames = _frames(items)
                assert [item.event for item in frames] == [
                    "artefact.section_delta",
                    "artefact.section_sources",
                    "artefact.section_claim",
                ]
                assert frames[0].data is not None and frames[0].data["text"] == "Draft text."
                assert frames[1].data is not None
                assert frames[1].data["sources"] == [
                    {"source_id": "tss-1", "title": "Smith 2023"}
                ]
                assert frames[2].data is not None
                assert (frames[2].data["start"], frames[2].data["end"]) == (0, 5)
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_encode_ephemeral_names_the_sources_and_claim_frames() -> None:
    """The hub's two new messages become the two new frames, with no id line."""
    from datetime import UTC, datetime

    from policy_atlas.core.liveness import SectionClaim, SectionSources

    now = datetime.now(UTC)
    sources = _encode_ephemeral(
        SectionSources(index=3, sources=(("tss-1", "Smith 2023"),), occurred_at=now)
    )
    claim = _encode_ephemeral(
        SectionClaim(index=3, start=1, end=9, sources=(("tss-1", "Smith 2023"),), occurred_at=now)
    )
    assert sources.startswith("event: artefact.section_sources\ndata: ")
    assert claim.startswith("event: artefact.section_claim\ndata: ")
    assert "id:" not in sources and "id:" not in claim
    assert '"sources":[{"source_id":"tss-1","title":"Smith 2023"}]' in sources
    assert '"start":1,"end":9' in claim


def test_sse_card_frames_have_no_id_line_and_a_snapshot_sends_them_after_the_draft(
    engine: Engine, tmp_path: Path
) -> None:
    """Task 058, round 7: each case-study card arrives as a validated cursor-free
    frame, and a reconnect gets the cards remembered so far."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                tick_hub.publish_card(task_id, index=1, title="Leeds", prose="Breakfast.")
                tick_hub.publish_card(task_id, index=1, title="Bristol", prose="Walking buses.")
                _written()
                items = await stream.collect_until(
                    lambda item: item.event == "artefact.section_card"
                    and item.data is not None
                    and item.data.get("title") == "Bristol"
                )
                await stream.aclose()
                # The draft's first sight is its (empty) text, then its cards.
                frames = [item for item in _frames(items) if item.event == "artefact.section_card"]
                assert [item.event for item in frames] == [
                    "artefact.section_card",
                    "artefact.section_card",
                ]
                assert all(item.sequence is None for item in frames)
                adapter: TypeAdapter[SseFrame] = TypeAdapter(SseFrame)
                validated = [adapter.validate_python(item.data) for item in frames]
                assert all(isinstance(frame, ArtefactSectionCardFrame) for frame in validated)
                assert [
                    (frame.index, frame.title, frame.prose)
                    for frame in validated
                    if isinstance(frame, ArtefactSectionCardFrame)
                ] == [(1, "Leeds", "Breakfast."), (1, "Bristol", "Walking buses.")]

                # A reconnect: an empty replace (the client drops the cards it
                # held), then the cards so far, in order.
                stream = await api.open_stream(task_id)
                items = await stream.collect_until(
                    lambda item: item.event == "artefact.section_card"
                    and item.data is not None
                    and item.data.get("title") == "Bristol"
                )
                await stream.aclose()
                reconnect = _frames(items)
                assert [item.event for item in reconnect] == [
                    "artefact.section_delta",
                    "artefact.section_card",
                    "artefact.section_card",
                ]
                assert reconnect[0].data is not None
                assert (reconnect[0].data["mode"], reconnect[0].data["text"]) == ("replace", "")
                assert [item.data["title"] for item in reconnect[1:] if item.data] == [
                    "Leeds",
                    "Bristol",
                ]
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_encode_ephemeral_names_the_card_frame() -> None:
    """The hub's card message becomes `artefact.section_card`, with no id line."""
    from datetime import UTC, datetime

    from policy_atlas.core.liveness import SectionCard

    encoded = _encode_ephemeral(
        SectionCard(index=1, title="Leeds", prose="Breakfast.", occurred_at=datetime.now(UTC))
    )
    assert encoded.startswith("event: artefact.section_card\ndata: ")
    assert "id:" not in encoded
    assert '"index":1,"title":"Leeds","prose":"Breakfast."' in encoded


@pytest.mark.slow
def test_sse_sends_every_tick_one_read_finds(engine: Engine, tmp_path: Path) -> None:
    """One authorised read sends every live row it finds, then the next read ends the stream."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path, poll_seconds=1.0) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                real_read = sse._read
                reads = 0

                def allow_one_read(*args: Any, **kwargs: Any) -> Any:
                    nonlocal reads
                    reads += 1
                    if reads == 1:
                        return real_read(*args, **kwargs)
                    return None

                stages = ("acquire", "screen", "classify", "appraise", "ingest")
                for stage in stages:
                    tick_hub.publish_tick(task_id, stage=stage, activity=f"Tick {stage}")
                _written()
                with patch.object(sse, "_read", side_effect=allow_one_read):
                    stream = await api.open_stream(task_id)
                    closed, items = await stream.drain_until_closed(timeout=3.0)
                    await stream.aclose()

                assert closed
                frames = _frames(items)
                assert [item.data["stage"] for item in frames if item.data is not None] == list(
                    stages
                )
                assert reads == 2
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_sse_ticks_written_while_the_stream_connects_are_each_sent_once(
    engine: Engine, tmp_path: Path
) -> None:
    """Ticks written during the connect appear once each, in the first read or a later one."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                stages = ("acquire", "screen", "classify", "appraise", "ingest")
                activities = [f"Race tick {index}" for index in range(len(stages))]
                connecting = threading.Event()
                original = sse._snapshot

                def racing_snapshot(*args: Any, **kwargs: Any) -> Any:
                    connecting.set()
                    return original(*args, **kwargs)

                def publish_during_connect() -> None:
                    assert connecting.wait(timeout=2.0)
                    for stage, activity in zip(stages, activities, strict=True):
                        tick_hub.publish_tick(task_id, stage=stage, activity=activity)
                        _written()

                publisher = threading.Thread(target=publish_during_connect)
                publisher.start()
                with patch.object(sse, "_snapshot", racing_snapshot):
                    stream = await api.open_stream(task_id)
                    await asyncio.to_thread(publisher.join, 2.0)
                    assert not publisher.is_alive()
                    items = await stream.collect_until(
                        lambda item: item.event == "tick"
                        and item.data is not None
                        and item.data["activity"] == activities[-1]
                    )
                    items.extend(
                        await stream.collect_until(
                            lambda item: item.comment == "keep-alive"
                        )
                    )
                    await stream.aclose()

                observed = [
                    item.data["activity"]
                    for item in items
                    if item.event == "tick" and item.data is not None
                ]
                assert sorted(observed) == sorted(activities)
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


# --- Phase 6: the tail re-authorises, and revocation closes the stream -------
#
# Contract § 5. The stream used to authorise once in `_snapshot` and then loop
# indefinitely, so none of this slice's four revocation events reached an open
# stream. Three of them are exercised here for real: de-enrolment, a
# visibility flip, and the i.4 project cascade (simulated by the direct
# `task.visibility` update, and again through the real PATCH lever).
#
# The fourth — admin revoke — was pinned only structurally while the admin
# read leg did not exist. Phase 8 shipped the leg, so it is now exercised for
# real too, under the "--- Phase 8" heading at the end of this file, along
# with the SSE half of the admin trace grain. The structural case is kept:
# it is the one that fails if the tail ever grows a tenancy predicate of its
# own instead of resolving through `_read_legs`.


def _org_seed(
    engine: Engine,
    *,
    owner_id: str,
    colleague_id: str,
    in_project: bool = False,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]:
    """Seed one organisation, two enrolled members, and an org-visible task.

    Deliberately not `_owned_seed`: a revocation case needs no evidence
    fixtures and no walk, only a task row a colleague can read and a tail
    loop running over it. Nothing is cleaned up afterwards, for the reason
    `org_support` documents — every subject and organisation name here is
    UUID-unique, so leftover rows are unreachable from any other test.

    Args:
        engine: The session engine; writes here commit, because the
            application reads through its own connection.
        owner_id: The task owner's subject.
        colleague_id: A second subject enrolled in the same organisation.
        in_project: Whether to put the task in a project, which the
            i.4 cascade case needs and the others do not.

    Returns:
        The organisation, the task, and the project if one was made.
    """
    with seeded(engine) as conn:
        org_id = make_org(conn)
        ops_enrol(conn, user_id=owner_id, org_id=org_id, display_name="Owner")
        ops_enrol(conn, user_id=colleague_id, org_id=org_id, display_name="Colleague")
        project_id = (
            make_project(conn, owner_user_id=owner_id, org_id=org_id, visibility="org")
            if in_project
            else None
        )
        task_id = make_task(
            conn,
            owner_user_id=owner_id,
            org_id=org_id,
            visibility="org",
            project_id=project_id,
        )
    return org_id, task_id, project_id


async def _live(stream: _SseStream) -> None:
    """Require one keep-alive, proving the tail loop is running.

    Asserting only that the response opened would let a stream that never
    reached its loop pass the "closed after revocation" cases vacuously.
    """
    item = await stream.next(timeout=2.0)
    if item.comment == "replay.done":
        item = await stream.next(timeout=2.0)
    assert item.comment == "keep-alive"


def _frames(items: list[_SseItem]) -> list[_SseItem]:
    """Every item that is a frame — durable or tick — and not a keep-alive.

    A keep-alive is the literal comment `: keep-alive` and says nothing about
    the task; a frame is content. So "no further frames" is the disclosure
    property, and it does not become flaky because a heartbeat happened to fire
    in the same millisecond as a revocation.
    """
    return [item for item in items if item.event is not None]


async def _colleague_stream_closes_when(
    api: _ApiSession,
    engine: Engine,
    task_id: uuid.UUID,
    revoke: Callable[[], Awaitable[None]],
) -> None:
    """Hold a colleague's stream open, revoke, require closure **and silence**.

    The revocation is an awaitable rather than a statement, so a case can
    revoke by writing the database *or* by calling the real route that does
    it — which is what phase 7's cascade case does now that the lever exists.

    **A tick is published immediately after the revocation commits**, and no
    frame may follow it. That is what turns every revocation case into a
    disclosure assertion rather than only a liveness one: the loop used to
    yield `_encode_ephemeral(tick)` — the task's current stage and activity
    line — *before* the tail re-authorised, so a revoked caller received one
    more frame about the task on their way out. Draining and discarding, as
    these cases did before, cannot see that: the stream still closes.

    The tick is the deterministic probe for it. Ticks are written to the tick
    store and read on the stream's next pass, so a tick written after the
    revocation reaches the read that also discovers the revocation, which
    asks the grade before anything is read.
    """
    _live_run(engine, task_id)
    stream = await api.open_stream(task_id, headers=api.other_headers)
    try:
        await _live(stream)
        await revoke()
        tick_hub.publish_tick(
            task_id, stage="acquire", activity="After the revocation"
        )
        # The draft prose and its revising marks are task content too
        # (task 058, N7): they wait for the same re-authorisation.
        tick_hub.publish_delta(
            task_id, index=0, text="Draft after the revocation", mode="replace"
        )
        tick_hub.publish_revising(task_id, index=0, spans=[(0, 5)])
        _written()
        closed, drained = await stream.drain_until_closed(timeout=5.0)
        assert closed
        assert _frames(drained) == []
    finally:
        await stream.aclose()


async def _colleague_stream_closes_on(
    api: _ApiSession,
    engine: Engine,
    task_id: uuid.UUID,
    revoke: Callable[[Connection], None],
) -> None:
    """:func:`_colleague_stream_closes_when` for the direct-write revocations."""

    async def apply() -> None:
        with seeded(engine) as conn:
            revoke(conn)

    await _colleague_stream_closes_when(api, engine, task_id, apply)


def test_sse_stream_closes_when_the_colleague_is_de_enrolled(
    engine: Engine, tmp_path: Path
) -> None:
    """Revocation 1: ops clears `app_user.org_id` while the stream is open."""

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            _, task_id, _ = _org_seed(
                engine, owner_id=api.owner_id, colleague_id=api.other_id
            )

            def revoke(conn: Connection) -> None:
                conn.execute(
                    update(app_user)
                    .where(app_user.c.user_id == api.other_id)
                    .values(org_id=None)
                )

            await _colleague_stream_closes_on(api, engine, task_id, revoke)

    asyncio.run(exercise())


def test_sse_stream_closes_when_the_real_ops_cli_de_enrols_the_colleague(
    engine: Engine, tmp_path: Path
) -> None:
    """Revocation 1, driven by the actual operator command instead of a write.

    The case above writes ``app_user.org_id = NULL`` itself, because in phase 6
    that was the only lever there was. Phase 9b ships the real one, so this runs
    it: ``policy_atlas.ops.commands.de_enrol_user`` against the test database,
    while a colleague holds a stream open on an org-visible task.

    Two things this catches that the simulated version cannot. The stream reacts
    to whatever the **real** command writes, so a de-enrolment that ever stopped
    clearing ``org_id`` — or started clearing something else instead — fails
    here while the simulation keeps passing. And it pins that the two halves of
    the slice agree about the same column: SSE re-authorisation reads the org
    leg, the CLI writes it, and nothing in between translates.

    No Cognito client appears, which is not an omission: ``de-enrol`` resolves
    its subject by the stored address in the database and makes no AWS call at
    all (contract § 9's operator IAM is ``ListUsers`` and ``AdminCreateUser``
    only, and this command needs neither).
    """

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            _, task_id, _ = _org_seed(
                engine, owner_id=api.owner_id, colleague_id=api.other_id
            )
            # `_org_seed` enrols without an address; the CLI resolves by one.
            email = unique_email("colleague")
            with seeded(engine) as conn:
                conn.execute(
                    update(app_user)
                    .where(app_user.c.user_id == api.other_id)
                    .values(email=email)
                )

            async def de_enrol() -> None:
                with seeded(engine) as conn:
                    result = ops_commands.de_enrol_user(conn, email=email)
                assert result.user_id == api.other_id

            await _colleague_stream_closes_when(api, engine, task_id, de_enrol)

    asyncio.run(exercise())


def test_sse_stream_closes_when_the_task_flips_org_to_private(
    engine: Engine, tmp_path: Path
) -> None:
    """Revocation 2: the owner unshares the task while a colleague watches."""

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            _, task_id, _ = _org_seed(
                engine, owner_id=api.owner_id, colleague_id=api.other_id
            )

            def revoke(conn: Connection) -> None:
                conn.execute(
                    update(task)
                    .where(task.c.task_id == task_id)
                    .values(visibility="private")
                )

            await _colleague_stream_closes_on(api, engine, task_id, revoke)

    asyncio.run(exercise())


def test_sse_stream_closes_when_a_project_cascade_privatises_the_member(
    engine: Engine, tmp_path: Path
) -> None:
    """Revocation 3: the i.4 cascade — the project flips and its member follows.

    Written before the cascade existed, so it writes exactly what the cascade
    writes: the project's `visibility`, and the member task's with it.
    Kept alongside the real-lever case below rather than replaced by it,
    because the two answer different questions — this one pins the *effect* a
    stream must react to, whatever produces it, so a future revocation path
    that reaches the same row state is covered without a new SSE case.

    Kept as its own case rather than folded into the flip above because the
    contract's acceptance list names it separately: it is the revocation whose
    trigger is on a *different row* from the one the caller is streaming, and
    a re-auth that watched only the task it was handed would still be
    correct here only by accident.
    """

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            _, task_id, project_id = _org_seed(
                engine,
                owner_id=api.owner_id,
                colleague_id=api.other_id,
                in_project=True,
            )

            def revoke(conn: Connection) -> None:
                conn.execute(
                    update(project)
                    .where(project.c.project_id == project_id)
                    .values(visibility="private")
                )
                conn.execute(
                    update(task)
                    .where(
                        task.c.task_id.in_(
                            select(project_membership.c.task_id).where(
                                project_membership.c.project_id == project_id
                            )
                        )
                    )
                    .values(visibility="private")
                )

            await _colleague_stream_closes_on(api, engine, task_id, revoke)

    asyncio.run(exercise())


def test_sse_stream_closes_when_the_real_project_cascade_runs(
    engine: Engine, tmp_path: Path
) -> None:
    """Revocation 3, driven by the actual route instead of a simulated write.

    Phase 6 could only write what it believed the cascade would write. Phase 7
    shipped the lever, so this runs it: the owner sends `PATCH
    /api/v1/projects/{id} {"visibility": "private"}` while a colleague
    watches a member task's stream, and the colleague's stream ends.

    This is the case that fails if the cascade ever stops carrying its
    members — the simulated version above would keep passing, because it
    writes both rows itself.
    """

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            _, task_id, project_id = _org_seed(
                engine,
                owner_id=api.owner_id,
                colleague_id=api.other_id,
                in_project=True,
            )

            async def cascade() -> None:
                response = await api.client.patch(
                    f"/api/v1/projects/{project_id}",
                    headers=api.owner_headers,
                    json={"visibility": "private"},
                )
                assert response.status_code == 200, response.text
                assert response.json()["visibility"] == "private"

            await _colleague_stream_closes_when(api, engine, task_id, cascade)

    asyncio.run(exercise())


def test_a_batch_read_after_the_grade_check_discloses_nothing_once_access_is_gone(
    engine: Engine, monkeypatch: Any
) -> None:
    """The tail's batch select carries the grade, not just the check before it.

    `_read` asks `may_read_task` in one statement and reads the event batch
    in another, so a revocation committing *between* the two was still worth
    one batch of frames: the check had already answered "yes". The window is
    small and unhittable on purpose in a test, so it is simulated exactly —
    `may_read_task` is forced to answer "yes" while the row itself has been
    privatised — and the assertion is that the batch comes back empty anyway,
    because the select that reads the events applies the same read legs in the
    same statement.

    The two are not redundant. This gate makes the batch empty; the check is
    what ends the response. Forced true here, the stream would poll for ever
    and disclose nothing, which is the failure mode worth having.
    """
    owner_id = f"owner-{uuid.uuid4()}"
    colleague_id = f"colleague-{uuid.uuid4()}"
    _, task_id, _ = _org_seed(engine, owner_id=owner_id, colleague_id=colleague_id)
    with seeded(engine) as conn:
        events.append(
            conn,
            task_id=task_id,
            run_id=None,
            event_type="task.renamed",
            payload={"name_to": "A name the colleague may still read"},
        )

    def read() -> Any:
        return _read(
            engine,
            task_id=task_id,
            user_id=colleague_id,
            access=True,
            events_after=0,
            ticks_since=None,
            ticks=True,
            turns=True,
        )

    readable = read()
    assert readable is not None
    assert [frame["type"] for frame in readable.frames] == ["task.updated"]

    monkeypatch.setattr(
        sse,
        "may_read_task",
        lambda *_args, **_kwargs: access.ReadCheck(allowed=True, via_admin=False),
    )
    with seeded(engine) as conn:
        conn.execute(
            update(task)
            .where(task.c.task_id == task_id)
            .values(visibility="private")
        )

    revoked = read()
    assert revoked is not None
    assert revoked.frames == []


def test_sse_owner_stream_survives_every_revocation_event(
    engine: Engine, tmp_path: Path
) -> None:
    """The owner leg never revokes: all three levers at once, stream still open.

    De-enrolling the *owner*, privatising the task, and running the
    project cascade over it are each enough to close a colleague's stream,
    and not one of them touches `owner_user_id`. The owner keeps watching
    their own run throughout — the colleague's stream closing in the same
    breath is what makes that a statement about the legs rather than about
    nothing having happened.
    """

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            _, task_id, project_id = _org_seed(
                engine,
                owner_id=api.owner_id,
                colleague_id=api.other_id,
                in_project=True,
            )
            owner_stream = await api.open_stream(task_id)
            colleague_stream = await api.open_stream(task_id, headers=api.other_headers)
            try:
                await _live(owner_stream)
                await _live(colleague_stream)
                with seeded(engine) as conn:
                    conn.execute(
                        update(app_user)
                        .where(app_user.c.user_id == api.owner_id)
                        .values(org_id=None)
                    )
                    conn.execute(
                        update(project)
                        .where(project.c.project_id == project_id)
                        .values(visibility="private")
                    )
                    conn.execute(
                        update(task)
                        .where(task.c.task_id == task_id)
                        .values(visibility="private")
                    )
                assert await colleague_stream.closed(timeout=5.0)
                await _live(owner_stream)
            finally:
                await owner_stream.aclose()
                await colleague_stream.aclose()

    asyncio.run(exercise())


def test_sse_reauthorisation_resolves_through_the_same_legs_as_the_snapshot(
    engine: Engine, tmp_path: Path, monkeypatch: Any
) -> None:
    """The tail asks the same question the snapshot did, whatever the legs are.

    The admin read leg is a third disjunct inside `access._read_legs` — the
    single function `_snapshot`'s `accessible_task` resolves through. This
    pins that the **tail** resolves through that same function and honours
    whatever it returns, which is why phase 8 widened the live stream at the
    same line it widened the snapshot and needed no edit to `sse.py`'s grade.
    A second tenancy predicate written out in the tail — the drifted copy the
    closed-helper design exists to prevent — fails here.

    Kept alongside the real admin-revoke case below rather than replaced by
    it: that one proves the behaviour for today's legs, this one proves the
    *mechanism* for whatever legs come next.

    Two things are asserted: that the tail asks `_read_legs` the same question
    the snapshot did (same table, same subject, at least once per batch), and
    that flipping only that function's verdict is enough to end the stream.
    """
    calls: list[tuple[str, str]] = []
    real = access._read_legs
    state = {"revoked": False}

    def recording(table: Table, user_id: str) -> ColumnElement[bool]:
        calls.append((table.name, user_id))
        return false() if state["revoked"] else real(table, user_id)

    monkeypatch.setattr(access, "_read_legs", recording)

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            _, task_id, _ = _org_seed(
                engine, owner_id=api.owner_id, colleague_id=api.other_id
            )
            stream = await api.open_stream(task_id, headers=api.other_headers)
            try:
                await _live(stream)
                # One call authorised the snapshot; the rest are the tail
                # re-authorising per batch. All of them ask about the same row
                # for the same subject.
                assert len(calls) >= 2
                assert set(calls) == {("task", api.other_id)}
                state["revoked"] = True
                assert await stream.closed(timeout=5.0)
            finally:
                await stream.aclose()

    asyncio.run(exercise())


# --- Phase 8: the admin leg on an open stream, and its trace grain -----------
#
# Contract § 3a's SSE clause, in two halves. The **subscribe** is an ordinary
# graded row read — `_snapshot` calls `accessible_task` — so it emits one
# `admin_read` line and nothing special happens here. The **tail** owes one
# `admin_stream_read` line per re-authorisation batch, which is the grain that
# keeps an unbounded stream from becoming an unbounded log: a line per event
# frame would be neither.
#
# Revocation 4 lands here too. `is_admin` is cleared by the row write the
# phase-9b `admin revoke` command performs, exactly as the de-enrolment case
# above writes `app_user.org_id` directly.


def _admin_seed(engine: Engine, *, owner_id: str, admin_id: str) -> uuid.UUID:
    """Seed a **private** task in one organisation and an admin in another.

    Private, and cross-organisation, on purpose: every other leg is closed, so
    a stream that opens at all opened on `is_admin` and nothing else.

    Args:
        engine: The session engine; writes here commit, because the
            application reads through its own connection.
        owner_id: The task owner's subject, enrolled in organisation A.
        admin_id: The administrator's subject, enrolled in organisation B.

    Returns:
        The task the administrator will stream.
    """
    with seeded(engine) as conn:
        org_a = make_org(conn, name="Owner Org")
        org_b = make_org(conn, name="Support Org")
        ops_enrol(conn, user_id=owner_id, org_id=org_a, display_name="Owner")
        ops_enrol(
            conn,
            user_id=admin_id,
            org_id=org_b,
            display_name="Support",
            is_admin=True,
        )
        return make_task(
            conn, owner_user_id=owner_id, org_id=org_a, visibility="private"
        )


def test_an_administrator_stream_on_an_ownerless_task_survives_its_polls(
    engine: Engine, tmp_path: Path
) -> None:
    """The re-check must reach the rows only the admin leg reaches (contract § 11).

    A `runtime/agent.py` task has no owner and no organisation, so an
    administrator is the only caller who can read it at all — and the own-leg
    boolean the re-check selects beside its answer is **SQL NULL** on such a
    row, because every disjunct of it compares a NULL column. Read through
    `scalar_one_or_none()` that NULL was indistinguishable from "no row", so
    this stream opened (the snapshot selects the row itself) and then closed as
    revoked on its very first re-authorisation.

    Two keep-alives is the assertion: the first proves the tail loop ran, the
    second proves it ran again with the grade intact. Nothing is revoked here.
    """

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            with seeded(engine) as conn:
                ops_enrol(
                    conn,
                    user_id=api.other_id,
                    org_id=make_org(conn, name="Support Org"),
                    display_name="Support",
                    is_admin=True,
                )
                task_id = make_task(
                    conn, owner_user_id=None, org_id=None, visibility="org"
                )
            stream = await api.open_stream(task_id, headers=api.other_headers)
            try:
                await _live(stream)
                await _live(stream)
            finally:
                await stream.aclose()

    asyncio.run(exercise())


def test_sse_administrator_stream_traces_the_subscribe_and_every_reauthorisation(
    engine: Engine, tmp_path: Path, monkeypatch: Any
) -> None:
    """One `admin_read` at subscribe, then one `admin_stream_read` per batch.

    The grain assertion is made against the re-authorisations themselves
    rather than against a wall-clock count: `may_read_task` is wrapped to
    record every call the admin leg carried, and the number of
    `admin_stream_read` lines must equal it exactly. That is "one per
    re-authorisation batch" stated as an equality — a per-frame
    implementation, or a per-connection one, fails it in opposite directions.

    The subscribe line is deliberately *not* a fourth event name: it is a
    direct row read on the graded helper like any other, so it carries the
    same `admin_read` shape and the same task id.
    """

    carried: list[str] = []
    real = access.may_read_task

    def recording(
        conn: Connection, *, task_id: uuid.UUID, user_id: str
    ) -> access.ReadCheck:
        check = real(conn, task_id=task_id, user_id=user_id)
        if check.allowed and check.via_admin:
            carried.append(user_id)
        return check

    monkeypatch.setattr(sse, "may_read_task", recording)

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            task_id = _admin_seed(
                engine, owner_id=api.owner_id, admin_id=api.other_id
            )
            with capture_logs() as captured:
                stream = await api.open_stream(task_id, headers=api.other_headers)
                try:
                    await _live(stream)
                    await _live(stream)
                finally:
                    await stream.aclose()
                batches = list(carried)
                lines = [
                    entry
                    for entry in captured
                    if entry.get("event") == "admin_stream_read"
                ]
                subscribes = [
                    entry for entry in captured if entry.get("event") == "admin_read"
                ]

            # The private, cross-organisation task opened at all, which is
            # the leg doing its job; and every re-check ran on the admin leg.
            assert batches
            assert set(batches) == {api.other_id}
            assert len(lines) == len(batches)
            assert {entry["row_id"] for entry in lines} == {str(task_id)}
            assert {entry["user_id"] for entry in lines} == {api.other_id}
            assert [(entry["kind"], entry["row_id"]) for entry in subscribes] == [
                ("task", str(task_id))
            ]

    asyncio.run(exercise())


def test_sse_stream_closes_when_the_administrators_flag_is_revoked(
    engine: Engine, tmp_path: Path
) -> None:
    """Revocation 4, for real. Clearing `is_admin` ends an open admin stream.

    The last of contract § 5's four revocation events, and the one phase 6
    could only pin structurally. The task is private and in another
    organisation, so the admin leg is the *only* thing holding the stream
    open — when the flag goes, there is nothing left to fall back to, and the
    tail's next re-authorisation ends the response.

    The owner's own stream on the same task is untouched by the same write,
    which is what makes this a statement about the leg rather than about the
    tail closing whenever anything is written.

    A tick published after the revoke must reach the owner and **not** the
    former administrator, for the reason `_colleague_stream_closes_when`
    documents: the revoked stream closing is the weaker half of the property,
    and one last frame on the way out is the half that leaks.
    """

    async def exercise() -> None:
        async with _api_session(tmp_path, heartbeat_seconds=0.05) as api:
            task_id = _admin_seed(
                engine, owner_id=api.owner_id, admin_id=api.other_id
            )
            _live_run(engine, task_id)
            owner_stream = await api.open_stream(task_id)
            admin_stream = await api.open_stream(task_id, headers=api.other_headers)
            try:
                await _live(owner_stream)
                await _live(admin_stream)
                with seeded(engine) as conn:
                    ops_set_admin(conn, user_id=api.other_id, is_admin=False)
                tick_hub.publish_tick(
                    task_id, stage="acquire", activity="After the revocation"
                )
                _written()
                closed, drained = await admin_stream.drain_until_closed(timeout=5.0)
                assert closed
                assert _frames(drained) == []
                # The owner is still watching, and receives the same tick the
                # revoked administrator did not. Collected rather than read as
                # the next item: the owner's stream has been idling through
                # both `_live` waits, so keep-alives are queued ahead of it.
                owner_items = await owner_stream.collect_until(
                    lambda item: item.event == "tick", timeout=5.0
                )
                assert _frames(owner_items)[-1].event == "tick"
            finally:
                await owner_stream.aclose()
                await admin_stream.aclose()

    asyncio.run(exercise())


def test_stage_frames_name_the_walk_their_component_run_belongs_to(engine: Engine) -> None:
    """Task 045, A3: a stage frame carries its walk, so an option search's stages
    can be kept off its parent's timeline; a component run with no walk has none."""
    from policy_atlas.core.schema import capability_run, evidence_scope, runs
    from tests.helpers import now

    task_id, scope_id, walk_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    walked, loose = uuid.uuid4(), uuid.uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(
                task.insert().values(
                    task_id=task_id,
                    name="Stage frames",
                    status="active",
                    created_at=now(),
                    updated_at=now(),
                )
            )
            conn.execute(
                evidence_scope.insert().values(
                    evidence_scope_id=scope_id,
                    task_id=task_id,
                    intent="intent",
                    context={},
                    created_at=now(),
                )
            )
            conn.execute(
                capability_run.insert().values(
                    capability_run_id=walk_id,
                    task_id=task_id,
                    evidence_scope_id=scope_id,
                    capability="evidence_search",
                    plan_id=uuid.uuid4(),
                    plan_version=1,
                    status="running",
                    started_at=now(),
                )
            )
            for run_id, walk in ((walked, walk_id), (loose, None)):
                conn.execute(
                    runs.insert().values(
                        run_id=run_id,
                        task_id=task_id,
                        status="running",
                        started_at=now(),
                        capability_run_id=walk,
                    )
                )
                events.append(
                    conn,
                    task_id=task_id,
                    run_id=run_id,
                    event_type="run.started",
                    payload={"component": "screen"},
                )
        with engine.connect() as conn:
            rows = sse._event_rows(conn, task_id=task_id, after=0, through=None)
            frames = sse._map_rows(conn, task_id=task_id, rows=rows, through=None)
        stages = [frame for frame in frames if frame["type"] == "stage.started"]
        assert [frame["capability_run_id"] for frame in stages] == [str(walk_id), None]
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_stage_completed_seconds_is_set_from_the_completed_payload_before_timing_lands(
    engine: Engine,
) -> None:
    """The terminal payload supplies seconds before component.timing is appended."""
    from policy_atlas.core.schema import runs
    from tests.helpers import now

    task_id = uuid.uuid4()
    run_id = uuid.uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(
                task.insert().values(
                    task_id=task_id,
                    name="Live terminal timing",
                    status="active",
                    created_at=now(),
                    updated_at=now(),
                )
            )
            conn.execute(
                runs.insert().values(
                    run_id=run_id,
                    task_id=task_id,
                    status="succeeded",
                    started_at=now(),
                )
            )
            events.append(
                conn,
                task_id=task_id,
                run_id=run_id,
                event_type="run.started",
                payload={"component": "acquire"},
            )
            events.append(
                conn,
                task_id=task_id,
                run_id=run_id,
                event_type="component.completed",
                payload={"component": "acquire", "wall_clock_s": 4.25},
            )

        with engine.connect() as conn:
            rows = sse._event_rows(conn, task_id=task_id, after=0, through=None)
            frames = sse._map_rows(conn, task_id=task_id, rows=rows, through=None)

        completed = next(frame for frame in frames if frame["type"] == "stage.completed")
        assert completed["seconds"] == 4.25
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_encode_ephemeral_names_the_source_note_frame() -> None:
    """Task 058, round 8: a source note becomes a cursor-free frame."""
    from datetime import UTC, datetime

    from policy_atlas.core.liveness import SourceNote

    encoded = _encode_ephemeral(
        SourceNote(
            source_id="tss-1",
            title="Breakfast clubs",
            note="A large trial.",
            occurred_at=datetime.now(UTC),
        )
    )
    assert encoded.startswith("event: artefact.source_note\ndata: ")
    assert "id:" not in encoded
    data = json.loads(encoded.split("data: ", 1)[1])
    adapter: TypeAdapter[SseFrame] = TypeAdapter(SseFrame)
    frame = adapter.validate_python(data)
    assert isinstance(frame, ArtefactSourceNoteFrame)
    assert (frame.source_id, frame.title, frame.note) == (
        "tss-1",
        "Breakfast clubs",
        "A large trial.",
    )


def test_sse_source_notes_stream_and_a_reconnect_gets_them(
    engine: Engine, tmp_path: Path
) -> None:
    """Task 058, round 8: each note arrives as it is written, and a reconnect
    gets the run's notes so far."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                tick_hub.publish_source_note(task_id, source_id="s1", title="A", note="One.")
                tick_hub.publish_source_note(task_id, source_id="s2", title="B", note="Two.")
                _written()
                items = await stream.collect_until(
                    lambda item: item.event == "artefact.source_note"
                    and item.data is not None
                    and item.data.get("source_id") == "s2"
                )
                await stream.aclose()
                frames = _frames(items)
                assert [item.event for item in frames] == ["artefact.source_note"] * 2
                assert all(item.sequence is None for item in frames)

                stream = await api.open_stream(task_id)
                items = await stream.collect_until(
                    lambda item: item.event == "artefact.source_note"
                    and item.data is not None
                    and item.data.get("source_id") == "s2"
                )
                await stream.aclose()
                assert [item.data["note"] for item in _frames(items) if item.data] == [
                    "One.",
                    "Two.",
                ]
        finally:
            if task_id is not None:
                tick_hub._tasks.pop(task_id, None)
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_encode_ephemeral_names_the_search_query_and_themes_frames() -> None:
    """Task 058, round 9: a search query and the themes found become cursor-free frames."""
    from datetime import UTC, datetime

    from policy_atlas.core.liveness import SearchQuery, ThemesFound

    adapter: TypeAdapter[SseFrame] = TypeAdapter(SseFrame)
    encoded = _encode_ephemeral(
        SearchQuery(
            backend="openalex",
            query="school breakfast attainment",
            kind="topic",
            results=None,
            occurred_at=datetime.now(UTC),
        )
    )
    assert encoded.startswith("event: search.query\ndata: ")
    assert "id:" not in encoded
    query = adapter.validate_python(json.loads(encoded.split("data: ", 1)[1]))
    assert isinstance(query, SearchQueryFrame)
    assert (query.backend, query.query, query.kind, query.results) == (
        "openalex",
        "school breakfast attainment",
        "topic",
        None,
    )

    encoded = _encode_ephemeral(
        ThemesFound(
            themes=(("Attendance", "Who comes."), ("Costs", None)),
            occurred_at=datetime.now(UTC),
        )
    )
    assert encoded.startswith("event: characterise.themes\ndata: ")
    themes = adapter.validate_python(json.loads(encoded.split("data: ", 1)[1]))
    assert isinstance(themes, CharacteriseThemesFrame)
    assert themes.stage == "characterise"
    assert [(t.label, t.description) for t in themes.themes] == [
        ("Attendance", "Who comes."),
        ("Costs", None),
    ]

    # Round 11: the longlist walk's options and themes use the same frame.
    encoded = _encode_ephemeral(
        ThemesFound(
            themes=(("Free breakfasts", None),),
            occurred_at=datetime.now(UTC),
            stage="longlist",
        )
    )
    options = adapter.validate_python(json.loads(encoded.split("data: ", 1)[1]))
    assert isinstance(options, CharacteriseThemesFrame)
    assert options.stage == "longlist"
    assert [t.label for t in options.themes] == ["Free breakfasts"]


def test_sse_search_queries_and_themes_stream_and_a_reconnect_gets_them(
    engine: Engine, tmp_path: Path
) -> None:
    """Task 058, round 9: each query arrives out then back, the themes once found,
    and a reconnect gets the queries in their latest state and the themes."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                items: list[_SseItem] = []
                # Each state is written before the next, as two writer passes do.
                for results in (None, 12):
                    tick_hub.publish_search_query(
                        task_id, backend="openalex", query="q1", kind="topic", results=results
                    )
                    _written()
                    def came(item: _SseItem, results: int | None = results) -> bool:
                        return (
                            item.event == "search.query"
                            and item.data is not None
                            and item.data["results"] == results
                        )

                    items += await stream.collect_until(came)
                tick_hub.publish_themes(task_id, themes=[("Attendance", None)])
                _written()
                items += await stream.collect_until(
                    lambda item: item.event == "characterise.themes"
                )
                await stream.aclose()
                frames = _frames(items)
                assert [item.event for item in frames] == [
                    "search.query",
                    "search.query",
                    "characterise.themes",
                ]
                assert all(item.sequence is None for item in frames)

                stream = await api.open_stream(task_id)
                items = await stream.collect_until(
                    lambda item: item.event == "characterise.themes"
                )
                await stream.aclose()
                live = ("search.query", "characterise.themes")
                again = [item for item in _frames(items) if item.event in live]
                assert [(item.event, (item.data or {}).get("results")) for item in again] == [
                    ("search.query", 12),
                    ("characterise.themes", None),
                ]
        finally:
            if task_id is not None:
                tick_hub._tasks.pop(task_id, None)
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_sse_skips_an_ephemeral_message_that_cannot_be_encoded_and_keeps_streaming(
    engine: Engine, tmp_path: Path, monkeypatch: Any
) -> None:
    """One unencodable hub message is skipped; the stream and the next message carry on."""

    real_encode = sse._encode_ephemeral
    calls = 0

    def raise_once(message: Any) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ValueError("unencodable")
        return real_encode(message)

    monkeypatch.setattr(sse, "_encode_ephemeral", raise_once)

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                tick_hub.publish_tick(task_id, stage="acquire", activity="Skipped")
                tick_hub.publish_tick(task_id, stage="screen", activity="Arrives")
                _written()
                items = await stream.collect_until(lambda item: item.event == "tick")
                await stream.aclose()
                ticks = [item.data for item in items if item.event == "tick"]
                assert [data["activity"] for data in ticks if data is not None] == ["Arrives"]
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


@pytest.mark.slow
def test_sse_writes_a_polls_durable_rows_before_its_live_messages(
    engine: Engine, tmp_path: Path
) -> None:
    """A durable row and a tick in one poll: the row first (a new run's ``run.opened``
    must reach the client before that run's first tick, or the tick is dropped as
    another walk's)."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path, poll_seconds=1.0) as api:
                task_id, _ = _owned_seed(engine, api.owner_id)
                _live_run(engine, task_id)
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                with engine.begin() as conn:
                    events.append(
                        conn,
                        task_id=task_id,
                        run_id=None,
                        event_type="task.renamed",
                        payload={"name_to": "Durable first"},
                    )
                tick_hub.publish_tick(task_id, stage="acquire", activity="Live second")
                _written()
                items = await stream.collect_until(lambda item: item.event == "tick")
                await stream.aclose()
                frames = _frames(items)
                assert [item.event for item in frames[-2:]] == ["task.updated", "tick"]
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())
