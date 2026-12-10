"""A worker asks ECS not to stop it while it holds runs, through a fake ECS agent."""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from sqlalchemy.engine import Engine
from structlog.testing import capture_logs

from policy_atlas.runtime.task_protection import TaskProtection
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.helpers import delete_task_data
from tests.runtime.resume_harness import quiet_queue
from tests.runtime.test_resume_parity import _evidence_search

__all__ = ["quiet_queue"]


class FakeAgent:
    """The ECS agent's protection endpoint: records each request, answers as told."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.answer: tuple[int, dict[str, Any]] = (200, {"protection": {}})
        agent = self

        class Handler(BaseHTTPRequestHandler):
            def do_PUT(self) -> None:  # noqa: N802 - the server's naming
                length = int(self.headers["Content-Length"])
                agent.calls.append(
                    {"path": self.path, "body": json.loads(self.rfile.read(length))}
                )
                status, body = agent.answer
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *_args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.uri = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def bodies(self) -> list[dict[str, Any]]:
        return [call["body"] for call in self.calls]


@pytest.fixture
def agent() -> Iterator[FakeAgent]:
    fake = FakeAgent()
    yield fake
    fake.server.shutdown()


@pytest.fixture
def held_worker(
    engine: Engine, agent: FakeAgent
) -> Iterator[tuple[Worker, threading.Event, list[float]]]:
    """A worker with protection whose one run waits on an event; its clock is the list."""
    task_id: uuid.UUID = _evidence_search(engine)
    gate = threading.Event()
    clock = [1000.0]
    taker = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100, drain_s=300.0),
        execute=lambda _w, _c: None if gate.wait(timeout=60) else None,
        clock=lambda: clock[0],
        heartbeat_engine=engine,
        protection=TaskProtection(agent.uri),
    )
    taker.register()
    try:
        yield taker, gate, clock
    finally:
        gate.set()
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


@pytest.mark.usefixtures("quiet_queue")
def test_protection_is_set_on_the_first_claim_renewed_and_dropped_when_idle(
    agent: FakeAgent, held_worker: tuple[Worker, threading.Event, list[float]]
) -> None:
    taker, gate, clock = held_worker
    taker.keep_protection()
    assert agent.calls == []

    assert len(taker.scan()) == 1
    taker.keep_protection()
    assert agent.calls[0]["path"] == "/v1/task-protection/v1/state"
    assert agent.bodies() == [{"ProtectionEnabled": True, "ExpiresInMinutes": 15}]

    clock[0] += 299
    taker.keep_protection()
    assert len(agent.calls) == 1
    clock[0] += 1
    taker.keep_protection()
    assert agent.bodies()[1:] == [{"ProtectionEnabled": True, "ExpiresInMinutes": 15}]

    gate.set()
    taker.wait_idle(timeout=30)
    taker.keep_protection()
    assert agent.bodies()[2:] == [{"ProtectionEnabled": False}]
    taker.keep_protection()
    assert len(agent.calls) == 3


@pytest.mark.usefixtures("quiet_queue")
def test_a_refused_or_failed_protection_call_is_logged_and_tried_again(
    agent: FakeAgent, held_worker: tuple[Worker, threading.Event, list[float]]
) -> None:
    taker, _gate, clock = held_worker
    assert len(taker.scan()) == 1
    agent.answer = (200, {"failure": {"Reason": "DEPLOYMENT_BLOCKED"}})
    with capture_logs() as logs:
        taker.keep_protection()
    assert [entry["event"] for entry in logs] == ["worker.protection_refused"]
    agent.answer = (500, {"error": {"Code": "ServerException"}})
    clock[0] += 10
    with capture_logs() as logs:
        taker.keep_protection()
    assert [entry["event"] for entry in logs] == ["worker.protection_failed"]
    agent.answer = (200, {"protection": {"ProtectionEnabled": True}})
    clock[0] += 10
    taker.keep_protection()
    assert len(agent.calls) == 3
    assert taker.held == 1


@pytest.mark.usefixtures("quiet_queue")
def test_a_draining_worker_protects_itself_no_longer_than_its_drain(
    engine: Engine, agent: FakeAgent, held_worker: tuple[Worker, threading.Event, list[float]]
) -> None:
    from sqlalchemy import insert

    from policy_atlas.core.schema import worker

    taker, _gate, clock = held_worker
    assert len(taker.scan()) == 1
    newer = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            insert(worker).values(
                worker_id=newer, kind="worker", runs_walks=True, release=taker.config.release + 1
            )
        )
    try:
        taker.check_drain()
        taker.keep_protection()
        assert agent.bodies() == [{"ProtectionEnabled": True, "ExpiresInMinutes": 5}]
        clock[0] += 300
        taker.keep_protection()
        assert agent.bodies()[1:] == [{"ProtectionEnabled": False}]
    finally:
        with engine.begin() as conn:
            conn.execute(worker.delete().where(worker.c.worker_id == newer))


def test_without_an_ecs_agent_there_is_no_protection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECS_AGENT_URI", raising=False)
    assert TaskProtection.from_environment() is None
