"""The outside front door: every registry operation as an MCP tool, over stateless Streamable HTTP.

Run:  MCP_DEV_TOKENS="dev-secret=u-amira:claude.ai" uv run --no-project --with mcp==2.4.0 python mcp_server.py --port 8765
Then point an MCP client at http://127.0.0.1:8765/mcp with header "Authorization: Bearer dev-secret".
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import mcp_types as types
import uvicorn
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.lowlevel import Server

import operations as ops


class DevTokens:
    """Stub token check: MCP_DEV_TOKENS="token=user:client,token2=user2:client2".

    # ponytail: production uses Cognito OAuth: the server publishes protected resource metadata,
    # accepts only Cognito-issued tokens whose audience is this MCP URL, never passes a user's
    # token on to other services, and binds run ids to the token's user. That is an auth change,
    # a hard gate under AGENTS.md: it needs owner approval before any of it is built.
    """

    def __init__(self, spec: str, resource: str):
        self.resource, self.tokens = resource, {}
        for pair in filter(None, spec.split(",")):
            token, who = pair.split("=", 1)
            user, client = who.split(":", 1)
            self.tokens[token] = (user, client)

    async def verify_token(self, token: str) -> AccessToken | None:
        if token not in self.tokens:
            return None
        user, client = self.tokens[token]
        return AccessToken(token=token, client_id=client, scopes=["runs"], subject=user,
                           resource=self.resource)  # Cognito: the token's audience claim


def _actor() -> dict:
    tok = get_access_token()
    if tok is None:  # the auth middleware already refused the request; this is belt and braces
        raise ops.OpError("Not signed in.")
    return {"type": "external_agent", "id": tok.client_id, "client": tok.client_id, "user": tok.subject}


def _tool(o: ops.Operation) -> types.Tool:
    return types.Tool(
        name=o.name, description=o.description, input_schema=o.input_schema,
        annotations=types.ToolAnnotations(
            read_only_hint=not o.writes,
            destructive_hint=o.destructive if o.writes else None,
            idempotent_hint=True if not o.writes else None,
            # Budget-spending runs reach outside services (search APIs, model providers).
            open_world_hint=o.cost == "spends_budget",
        ),
    )


async def list_tools(ctx, params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=[_tool(o) for o in ops.REGISTRY.values()])  # stable order


async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    try:
        result = ops.call(params.name, params.arguments or {}, _actor())
    except ops.OpError as exc:
        return types.CallToolResult(content=[types.TextContent(text=str(exc))], is_error=True)
    summary = result.get("summary") or ""
    if "run_id" in result:
        summary = f"Run {result['run_id']} is {result['status']} ({result['progress']:.0%}). {summary}".strip()
    summary = summary or f"{params.name}: {result.get('status', 'ok')}"
    content: list = [types.TextContent(text=summary), types.TextContent(text=json.dumps(result))]
    if result.get("url", "").startswith(ops.WEB):
        content.append(types.ResourceLink(uri=result["url"], name=f"Open {result.get('run_id', 'result')} in Policy Atlas",
                                          mime_type="text/html"))
    return types.CallToolResult(content=content, structured_content=result)


server = Server("policy-atlas", version="0.0.1",
                instructions="Policy Atlas research runs. start_* returns a run_id at once; poll get_run.",
                on_list_tools=list_tools, on_call_tool=call_tool)
# MCP Tasks extension (io.modelcontextprotocol/tasks) is skipped: mcp 2.4.0 ships only its types, not
# a server implementation. When it lands, taskId = our run_id and tasks/get = get_run.


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    port = parser.parse_args().port
    spec = os.environ.get("MCP_DEV_TOKENS")
    if not spec:
        sys.exit('Set MCP_DEV_TOKENS, e.g. MCP_DEV_TOKENS="dev-secret=u-amira:claude.ai"')
    base = f"http://127.0.0.1:{port}"
    app = server.streamable_http_app(
        stateless_http=True,  # no sessions: any request can land on any server instance
        json_response=True,
        token_verifier=DevTokens(spec, f"{base}/mcp"),
        auth=AuthSettings(issuer_url="https://auth.policy-atlas.example", resource_server_url=f"{base}/mcp",
                          required_scopes=["runs"], validate_token_resource=True),
    )
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
