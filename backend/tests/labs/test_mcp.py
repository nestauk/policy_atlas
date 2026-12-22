"""The local Model Context Protocol (MCP) endpoint: sign-in, tool list, a tool call."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.engine import Engine

from policy_atlas.api.app import create_app
from policy_atlas.api.dev_issuer import init, mint_token
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object
from tests.api.org_support import make_task, seeded, unregistered_user

_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-11-25",
}


@pytest.fixture
def mcp(tmp_path: Path) -> Iterator[tuple[TestClient, str, dict[str, str]]]:
    """A client on an app with Labs and MCP on: (client, user id, auth headers)."""
    key_dir = tmp_path / "issuer"
    settings = Settings(
        "http://dev-issuer.local",
        "labs-mcp-test",
        None,
        init(key_dir),
        "http://app.example.test",
        os.environ["DATABASE_URL"],
        labs_enabled=True,
        labs_mcp_enabled=True,
    )
    user_id = unregistered_user()
    token = mint_token(user_id, settings.oidc_issuer, settings.oidc_client_id, 600, key_dir)
    with TestClient(create_app(settings=settings), base_url="http://localhost") as client:
        yield client, user_id, {**_HEADERS, "Authorization": f"Bearer {token}"}


def _rpc(client: TestClient, headers: dict[str, str], method: str, params: Any) -> Any:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = client.post("/mcp", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_a_request_without_a_token_points_at_the_sign_in_metadata(
    mcp: tuple[TestClient, str, dict[str, str]],
) -> None:
    client, _, _ = mcp
    refused = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    metadata = client.get("/.well-known/oauth-protected-resource/mcp")

    assert refused.status_code == 401
    assert (
        'resource_metadata="http://localhost/.well-known/oauth-protected-resource/mcp"'
        in refused.headers["www-authenticate"]
    )
    assert metadata.json()["resource"] == "http://localhost/mcp"


def test_every_operation_tool_asks_for_a_task_id(
    mcp: tuple[TestClient, str, dict[str, str]],
) -> None:
    client, _, headers = mcp
    tools = {tool["name"]: tool for tool in _rpc(client, headers, "tools/list", {})["tools"]}

    assert "list_tasks" in tools
    assert "accept_proposal" not in tools
    assert not any(name.startswith("agent.") for name in tools)
    assert tools["get_object"]["annotations"]["readOnlyHint"] is True
    for name, tool in tools.items():
        if name not in ("list_tasks", "create_task", "wait_for_run"):
            assert "task_id" in tool["inputSchema"]["required"], name


def test_a_read_tool_call_runs_the_operation_as_the_signed_in_person(
    engine: Engine, mcp: tuple[TestClient, str, dict[str, str]]
) -> None:
    client, user_id, headers = mcp
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=user_id)

    found = _rpc(client, headers, "tools/call", {"name": "list_tasks", "arguments": {}})
    listed = _rpc(
        client,
        headers,
        "tools/call",
        {"name": "list_objects", "arguments": {"task_id": str(task_id)}},
    )
    other = _rpc(
        client,
        headers,
        "tools/call",
        {"name": "list_objects", "arguments": {"task_id": str(uuid.uuid4())}},
    )

    assert [t["task_id"] for t in found["structuredContent"]["tasks"]] == [str(task_id)]
    assert listed["structuredContent"] == {"objects": []}
    assert other["isError"] is True


def test_create_task_makes_a_labs_task_and_starts_its_work(
    engine: Engine, mcp: tuple[TestClient, str, dict[str, str]]
) -> None:
    client, user_id, headers = mcp
    made = _rpc(
        client,
        headers,
        "tools/call",
        {
            "name": "create_task",
            "arguments": {"kind": "value_for_money", "question": "Is tutoring worth it?"},
        },
    )
    refused = _rpc(
        client,
        headers,
        "tools/call",
        {"name": "create_task", "arguments": {"kind": "evidence_search", "question": "Q?"}},
    )

    result = made["structuredContent"]
    assert result["kind"] == "value_for_money"
    assert result["run"]["kind"] == "run"
    found = _rpc(client, headers, "tools/call", {"name": "list_tasks", "arguments": {}})
    assert result["task_id"] in [t["task_id"] for t in found["structuredContent"]["tasks"]]
    assert refused["isError"] is True
    with engine.begin() as conn:
        conn.execute(delete(labs_object).where(labs_object.c.created_by_user_id == user_id))
