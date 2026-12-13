"""Two API processes on one database: two starts for one task make one run.

The fence that stops a second start is in the database, so it holds across
processes. Real processes, started once for the module.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init, mint_token
from policy_atlas.core.schema import capability_run
from policy_atlas.runtime.agent import persist_approved_plan
from tests.api.org_support import make_task, seeded
from tests.helpers import delete_task_data
from tests.runtime.test_runner import _base_plan

pytestmark = pytest.mark.slow

_ISSUER = "http://dev-issuer.local"
_CLIENT = "two-api-processes"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def two_apis(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[list[int], Path]]:
    """Two API processes in ``service`` mode, sharing this worker's test database."""
    key_dir = tmp_path_factory.mktemp("issuer")
    env = {
        **os.environ,
        "OIDC_ISSUER": _ISSUER,
        "OIDC_CLIENT_ID": _CLIENT,
        "OIDC_JWKS_PATH": str(init(key_dir)),
        "APP_ORIGIN": "http://app.example.test",
        "WORKER_MODE": "service",
    }
    env.pop("OIDC_JWKS_URL", None)
    ports = [_free_port(), _free_port()]
    processes = [
        subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "policy_atlas.api.app:create_app",
                "--factory", "--port", str(port), "--log-level", "warning",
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


def test_two_starts_for_one_task_on_two_processes_make_one_run(
    engine: Engine, two_apis: tuple[list[int], Path]
) -> None:
    ports, key_dir = two_apis
    owner = f"owner-{uuid.uuid4()}"
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=owner)
        persist_approved_plan(conn, task_id=task_id, plan=_base_plan())
    token = mint_token(owner, _ISSUER, _CLIENT, 60, key_dir)
    barrier = threading.Barrier(2)
    answers: list[httpx.Response] = []

    def start(port: int) -> None:
        barrier.wait()
        answers.append(
            httpx.post(
                f"http://127.0.0.1:{port}/api/v1/tasks/{task_id}/runs",
                headers={"Authorization": f"Bearer {token}"},
                json={},
                timeout=30,
            )
        )

    try:
        threads = [threading.Thread(target=start, args=(port,)) for port in ports]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(answer.status_code for answer in answers) == [201, 409]
        refused = next(answer for answer in answers if answer.status_code == 409)
        assert refused.json()["error"]["code"] == "run_active"
        with engine.connect() as conn:
            stored = conn.execute(
                select(func.count())
                .select_from(capability_run)
                .where(capability_run.c.task_id == task_id)
            ).scalar_one()
        assert stored == 1
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
