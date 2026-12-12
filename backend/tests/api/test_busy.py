"""The "busy" answer: 503 in the error envelope, code ``busy``, with ``Retry-After``."""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.engine import Engine

from policy_atlas.api import app as app_module
from policy_atlas.api.app import create_app
from policy_atlas.api.dev_issuer import init, mint_token
from policy_atlas.api.locks import task_lock
from policy_atlas.api.settings import Settings
from tests.api.test_sse import _owned_seed
from tests.helpers import delete_task_data


def _call(tmp_path: Path, request: Any, *, prepare: Any = None, **overrides: Any) -> httpx.Response:
    settings = replace(
        Settings(
            "http://dev-issuer.local",
            "busy-test",
            None,
            init(tmp_path / "issuer"),
            "http://app.example.test",
            os.environ["DATABASE_URL"],
        ),
        **overrides,
    )
    owner = f"owner-{uuid.uuid4()}"
    token = mint_token(
        owner, settings.oidc_issuer, settings.oidc_client_id, 600, tmp_path / "issuer"
    )
    app = create_app(settings=settings)

    async def exercise() -> httpx.Response:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client,
        ):
            held = prepare(app) if prepare is not None else None
            try:
                answer: httpx.Response = await request(
                    client, {"Authorization": f"Bearer {token}"}, owner
                )
                return answer
            finally:
                if held is not None:
                    held.close()

    return asyncio.run(exercise())


def _assert_busy(answer: httpx.Response) -> None:
    assert answer.status_code == 503
    assert answer.json() == {
        "error": {"code": "busy", "message": "the service is busy; try again shortly"}
    }
    assert answer.headers["Retry-After"] == "5"


def test_a_request_that_gets_no_database_connection_in_time_answers_busy(
    tmp_path: Path,
) -> None:
    def hold_the_only_connection(app: Any) -> Any:
        app.state.engine.pool._timeout = 0.2
        return app.state.engine.connect()

    async def request(client: httpx.AsyncClient, headers: dict[str, str], _owner: str) -> Any:
        return await client.get("/api/v1/tasks", headers=headers)

    _assert_busy(
        _call(
            tmp_path,
            request,
            prepare=hold_the_only_connection,
            db_pool_size=1,
            db_max_overflow=0,
        )
    )


def test_a_request_that_waits_too_long_for_a_tasks_lock_answers_busy(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another open transaction holds the task lock; the rename gives up waiting for it."""
    monkeypatch.setattr(app_module, "REQUEST_LOCK_WAIT_SECONDS", 0.3)
    task_ids: list[uuid.UUID] = []

    async def request(client: httpx.AsyncClient, headers: dict[str, str], owner: str) -> Any:
        task_id, _ = _owned_seed(engine, owner)
        task_ids.append(task_id)
        with engine.begin() as holder:
            task_lock(holder, task_id)
            # The holder's transaction is still open while the request renames.
            return await client.patch(
                f"/api/v1/tasks/{task_id}", headers=headers, json={"name": "Renamed"}
            )

    try:
        _assert_busy(_call(tmp_path, request))
    finally:
        with engine.begin() as conn:
            for task_id in task_ids:
                delete_task_data(conn, task_id)
