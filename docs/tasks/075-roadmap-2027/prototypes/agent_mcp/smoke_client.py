"""Proves an outside assistant could drive Policy Atlas: start the MCP server, call it over HTTP.

Run: uv run --no-project --with mcp==2.4.0 python smoke_client.py   (about 10 seconds)
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2
from mcp import Client

HERE = Path(__file__).parent
TOKEN = "smoke-secret"


class Bearer(httpx2.Auth):
    def __init__(self, token: str):
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_up(port: int, timeout: float = 20) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return
        except OSError:
            time.sleep(0.2)
    raise TimeoutError("server did not start")


async def drive(url: str) -> None:
    async with httpx2.AsyncClient() as raw:  # no token: expect 401 pointing at the sign-in metadata
        r = await raw.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        print(f"no token -> HTTP {r.status_code}; WWW-Authenticate: {r.headers.get('www-authenticate')}")
        assert r.status_code == 401 and "resource_metadata" in r.headers.get("www-authenticate", "")

    async with Client(url, auth=Bearer(TOKEN)) as client:
        print(f"protocol version: {client.protocol_version}")
        tools = (await client.list_tools()).tools
        for t in tools:
            a = t.annotations
            print(f"  tool {t.name:<24} readOnly={a.read_only_hint!s:<5} destructive={a.destructive_hint!s:<5} "
                  f"openWorld={a.open_world_hint}")
        assert len(tools) == 13

        started = await client.call_tool("start_evidence_search", {"question": "early language gaps at school entry"})
        handle = started.structured_content
        print(f"start_evidence_search -> {started.content[0].text}")
        link = next(c for c in started.content if c.type == "resource_link")
        print(f"  resource_link: {link.uri}")
        while True:
            got = await client.call_tool("get_run", {"run_id": handle["run_id"]})
            run = got.structured_content
            print(f"  get_run -> {run['status']} {run['progress']:.0%}")
            if run["status"] in ("done", "failed"):
                break
            await asyncio.sleep(run["poll_after_s"])
        assert run["status"] == "done"

        hits = (await client.call_tool("search", {"query": "language"})).structured_content["results"]
        print(f"search('language') -> {len(hits)} results")
        for h in hits[:3]:
            print(f"  {h['id']:<16} {h['title'][:60]:<60} {h['url']}")
        doc = (await client.call_tool("fetch", {"id": hits[1]["id"]})).structured_content
        print(f"fetch({hits[1]['id']}) -> {doc['text']} metadata={doc['metadata']}")

        bad = await client.call_tool("get_run", {"run_id": "r999"})
        print(f"get_run(r999) -> isError={bad.is_error}: {bad.content[0].text}")
        assert bad.is_error
        refused = await client.call_tool("start_value_model", {"theory_of_change_run_id": handle["run_id"],
                                                               "option_label": "x"})
        assert refused.is_error
    print("smoke ok")


def main() -> None:
    port = free_port()
    env = {**os.environ, "MCP_DEV_TOKENS": f"{TOKEN}=u-amira:claude.ai"}
    proc = subprocess.Popen([sys.executable, str(HERE / "mcp_server.py"), "--port", str(port)], env=env, cwd=HERE)
    try:
        wait_up(port)
        asyncio.run(drive(f"http://127.0.0.1:{port}/mcp"))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == "__main__":
    main()
