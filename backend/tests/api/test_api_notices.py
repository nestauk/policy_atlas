"""Notices across processes: two real API processes on this worker's test database.

Each process listens for notices on its own connection. The slow timer is set
to five minutes, so a frame that arrives within a few seconds was carried by a
notice. The processes start once for the module; this test process writes the
events and ticks, as another process (a worker) would.
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init, mint_token
from policy_atlas.core import events
from policy_atlas.core.liveness import tick_hub
from policy_atlas.core.schema import task
from policy_atlas.core.tick_store import TickWriter
from tests.api.org_support import seeded
from tests.api.test_sse import _org_seed, _SseStream
from tests.helpers import delete_task_data, seed_walk

_ISSUER = "http://dev-issuer.local"
_CLIENT = "api-notices"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def apis(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[list[int], Path]]:
    """Two API processes with notices on and a five-minute slow timer."""
    key_dir = tmp_path_factory.mktemp("issuer")
    env = {
        **os.environ,
        "OIDC_ISSUER": _ISSUER,
        "OIDC_CLIENT_ID": _CLIENT,
        "OIDC_JWKS_PATH": str(init(key_dir)),
        "APP_ORIGIN": "http://app.example.test",
        "WORKER_MODE": "service",
        "EVENTS_NOTIFY": "1",
        "STREAM_SLOW_SECONDS": "300",
    }
    env.pop("OIDC_JWKS_URL", None)
    ports = [_free_port(), _free_port()]
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "policy_atlas.api.app:create_app",
                "--factory",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            env=env,
        )
        for port in ports
    ]
    try:
        deadline = time.monotonic() + 60
        for port in ports:
            while True:
                try:
                    if httpx.get(f"http://127.0.0.1:{port}/healthz").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                assert time.monotonic() < deadline, "an API process did not start"
                time.sleep(0.2)
        yield ports, key_dir
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait(timeout=30)


@asynccontextmanager
async def _stream(port: int, task_id: uuid.UUID, token: str) -> AsyncIterator[_SseStream]:
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=None)) as client:
        context = client.stream(
            "GET",
            f"http://127.0.0.1:{port}/api/v1/tasks/{task_id}/events",
            headers={"Authorization": f"Bearer {token}"},
        )
        response = await context.__aenter__()
        assert response.status_code == 200, await response.aread()
        stream = _SseStream(context, response)
        try:
            await stream.collect_until(lambda item: item.comment == "replay.done", timeout=10.0)
            # The listener of a process that just answered may still be connecting.
            await asyncio.sleep(0.5)
            yield stream
        finally:
            await stream.aclose()


def _people(key_dir: Path) -> tuple[str, str, str, str]:
    owner, colleague = f"owner-{uuid.uuid4()}", f"colleague-{uuid.uuid4()}"
    return (
        owner,
        colleague,
        mint_token(owner, _ISSUER, _CLIENT, 600, key_dir),
        mint_token(colleague, _ISSUER, _CLIENT, 600, key_dir),
    )


def _cleanup(engine: Engine, task_id: uuid.UUID) -> None:
    with engine.begin() as conn:
        delete_task_data(conn, task_id)


@pytest.mark.slow
def test_a_new_event_reaches_a_stream_on_each_of_two_api_processes(
    engine: Engine, apis: tuple[list[int], Path]
) -> None:
    ports, key_dir = apis
    owner, colleague, owner_token, _ = _people(key_dir)
    _, task_id, _ = _org_seed(engine, owner_id=owner, colleague_id=colleague)

    async def exercise() -> list[Any]:
        async with (
            _stream(ports[0], task_id, owner_token) as first,
            _stream(ports[1], task_id, owner_token) as second,
        ):
            events.configure(notify=True)
            try:
                with engine.begin() as conn:
                    events.append(
                        conn,
                        task_id=task_id,
                        run_id=None,
                        event_type="task.renamed",
                        payload={"name_to": "Seen everywhere"},
                    )
            finally:
                events.configure(notify=False)
            return [
                (
                    await stream.collect_until(
                        lambda item: item.event == "task.updated", timeout=5.0
                    )
                )[-1]
                for stream in (first, second)
            ]

    try:
        frames = asyncio.run(exercise())
    finally:
        _cleanup(engine, task_id)
    assert [frame.data["name"] for frame in frames] == ["Seen everywhere"] * 2


def test_section_text_written_by_another_process_reaches_an_api_process_that_never_ran_the_walk(
    engine: Engine, apis: tuple[list[int], Path]
) -> None:
    """The draft so far on connect, then the next part after a tick notice."""
    ports, key_dir = apis
    owner, colleague, owner_token, _ = _people(key_dir)
    _, task_id, _ = _org_seed(engine, owner_id=owner, colleague_id=colleague)
    with engine.begin() as conn:
        walk = seed_walk(conn, task_id, capability="evidence_search", status="running").walk_id
    writer = TickWriter(engine, notify=True)
    tick_hub.begin_run(task_id, walk)
    tick_hub.publish_delta(task_id, index=2, text="Written before ", mode="replace")
    writer.flush()

    async def exercise() -> list[Any]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=None)) as client:
            context = client.stream(
                "GET",
                f"http://127.0.0.1:{ports[1]}/api/v1/tasks/{task_id}/events",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            stream = _SseStream(context, await context.__aenter__())
            try:
                backlog = await stream.collect_until(
                    lambda item: item.comment == "replay.done", timeout=10.0
                )
                await asyncio.sleep(0.5)
                tick_hub.publish_delta(task_id, index=2, text="the stream connected.")
                await asyncio.to_thread(writer.flush)
                live = await stream.collect_until(
                    lambda item: item.event == "artefact.section_delta", timeout=5.0
                )
            finally:
                await stream.aclose()
        return [item.data for item in [*backlog, *live] if item.event == "artefact.section_delta"]

    try:
        deltas = asyncio.run(exercise())
    finally:
        tick_hub.end_run(task_id, walk)
        writer.flush()
        _cleanup(engine, task_id)
    assert [(d["mode"], d["start"], d["text"]) for d in deltas] == [
        ("replace", 0, "Written before "),
        ("append", len("Written before "), "the stream connected."),
    ]


def test_a_colleague_whose_access_is_removed_gets_no_frame_after_the_access_notice(
    engine: Engine, apis: tuple[list[int], Path]
) -> None:
    """The access notice closes the stream within 2 s; the slow timer is five minutes."""
    ports, key_dir = apis
    owner, colleague, _, colleague_token = _people(key_dir)
    _, task_id, _ = _org_seed(engine, owner_id=owner, colleague_id=colleague)

    async def exercise() -> tuple[bool, list[Any], float]:
        async with _stream(ports[0], task_id, colleague_token) as stream:
            with seeded(engine) as conn:
                conn.execute(
                    update(task).where(task.c.task_id == task_id).values(visibility="private")
                )
            started = time.monotonic()
            closed, items = await stream.drain_until_closed(timeout=5.0)
            return closed, items, time.monotonic() - started

    try:
        closed, items, waited = asyncio.run(exercise())
    finally:
        _cleanup(engine, task_id)
    assert closed
    assert [item for item in items if item.event is not None] == []
    assert waited < 2.0
