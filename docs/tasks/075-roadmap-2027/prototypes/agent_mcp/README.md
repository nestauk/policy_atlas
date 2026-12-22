# Prototype: one operation layer, two front doors

Throwaway prototype for the Policy Agent (in-app chat) and an MCP server (MCP = Model Context
Protocol, the open standard that lets outside AI assistants such as Claude, ChatGPT and Codex
call our tools). The point: every capability is declared **once**, and both the in-app agent
and outside assistants call that same code, so they cannot drift apart. Background:
`../../research/04-agent-mcp-external.md`.

## What each file shows

| File | Shows |
|---|---|
| `operations.py` | The shared layer, no MCP code. In-memory stand-ins for the Postgres tables: chats (each holds its messages and run ids), runs (status, progress, result, web URL, who started it), proposals, and an append-only audit trail of events. A registry where each operation is declared once with a description written for a model, a JSON input schema, `cost` (free or spends budget) and `writes`. The `start_*` operations return a run handle at once and do the "work" on a background thread (about 6 seconds, canned results). Refine operations (`remove_sources`, `add_sources`) create a proposal instead of editing; only a human can `accept_proposal`, which applies it and marks every run built on the changed run as stale. `search` and `fetch` have the shapes ChatGPT deep research expects. A per-user cap of 3 budget-spending runs at once. Run ids are checked against the caller's user on every call (holding an id is not proof of access). `python operations.py` runs a short self-check. |
| `agent_loop.py` | The in-app front door: a provider-neutral tool loop over the same registry. A `ScriptedModel` replays fixed tool calls instead of calling a real model (no keys needed). Every message is stored as one row: user text, assistant text, each tool call, each tool result. Deferred tools: the agent starts a run, ends its turn, and the run's "finished" event (posted into the chat by `operations.py`) wakes it for the next turn. |
| `mcp_server.py` | The outside front door. Loops over the registry and exposes each operation as an MCP tool (no hand-written tool per operation). Stateless Streamable HTTP (plain HTTP POSTs, no sessions), so any request could land on any server copy behind a load balancer. Tool hints: `readOnlyHint` for operations that do not write, `destructiveHint` only on `accept_proposal`, `openWorldHint` on budget-spending runs (they reach outside search and model services). Each result has a short text line, the full JSON as `structuredContent` (and as text for older clients), and a `resource_link` to the run's web page. Errors come back as `isError` with a message the model can act on. Sign-in is a stub (see below). |
| `demo.py` | The scenario end to end, in one process, printed as a transcript (below). |
| `smoke_client.py` | Starts `mcp_server.py` in a subprocess, checks a call without a token gets `401` pointing at the sign-in metadata, then connects with the official MCP Python client, lists tools, starts an evidence search, polls `get_run` until done, calls `search` and `fetch`, and checks two error cases. |

## How to run

From this folder. Nothing is installed into the project; `uv` builds a throwaway environment.

```bash
uv run --no-project python operations.py                          # self-check, 2 s
uv run --no-project python demo.py                                # scenario, about 20 s
uv run --no-project --with mcp==2.4.0 python smoke_client.py      # MCP round trip, about 10 s
```

Versions used (2026-12-19): Python 3.12.9, uv 0.6.1, `mcp` 2.4.0 (the official MCP Python
SDK, version 2; it brought `mcp-types` 2.4.0, `starlette` 1.11.2, `uvicorn` 0.58.0, `httpx2`
2.18.1, `pydantic` 2.14.4, `anyio` 4.16.0). Protocol version negotiated: `2026-07-28`.
FastMCP was not needed.

`demo.py` uses the real value-model engine in `../vfm/engine.py` when it and a model file
under `../vfm/models/` exist (it picks the first model file that mentions a word of the option
label). If either is missing it falls back to canned numbers and says so in the result.

## Connecting a real assistant to the local server

Start the server with a made-up token:

```bash
MCP_DEV_TOKENS="dev-secret=u-amira:claude-code" uv run --no-project --with mcp==2.4.0 python mcp_server.py --port 8765
```

- **Claude Code**: `claude mcp add --transport http policy-atlas http://127.0.0.1:8765/mcp --header "Authorization: Bearer dev-secret"`
- **Codex** (`~/.codex/config.toml`; check the key names against the Codex MCP docs, not tested here):
  ```toml
  [mcp_servers.policy-atlas]
  url = "http://127.0.0.1:8765/mcp"
  bearer_token_env_var = "POLICY_ATLAS_MCP_TOKEN"   # export POLICY_ATLAS_MCP_TOKEN=dev-secret
  ```
- **Claude Desktop**: its connector settings take a remote URL with OAuth sign-in, which this
  stub does not offer. A local bridge such as `mcp-remote` in `claude_desktop_config.json` is the
  usual workaround (not tested here):
  ```json
  {"mcpServers": {"policy-atlas": {"command": "npx",
    "args": ["mcp-remote", "http://127.0.0.1:8765/mcp", "--header", "Authorization: Bearer dev-secret"]}}}
  ```
- **claude.ai and ChatGPT** run in the vendor's cloud, so they cannot reach `127.0.0.1`. They
  need a public HTTPS address and real OAuth sign-in.

None of these were tried in this prototype; only the Python MCP client in `smoke_client.py` was.

## What is faked

- The store is Python dicts behind one lock; ids are sequential (`r2`, `p5`) for readability.
- The "work" is a thread that sleeps and fills canned results. Sources have fake DOIs
  (`10.0000/example.N`).
- The model is a script. No model provider is called.
- Sign-in: `MCP_DEV_TOKENS` maps a token to a user and a client name. The SDK still does the
  real HTTP side (`401` with a `WWW-Authenticate` header, the protected-resource metadata page,
  a required scope, and an audience check), but the audience is filled in by the stub.
- Accepting a proposal in the demo is a direct call standing in for the user clicking Accept.

## What production needs

- **Sign-in through Cognito OAuth** (Amazon's sign-in service, already used by Policy Atlas):
  publish protected-resource metadata, accept only Cognito tokens whose audience is our MCP URL,
  never pass a user's token on to another service, small default scope with a step-up scope for
  budget-spending runs. This is an auth change and a hard gate: it needs owner approval.
- **A durable worker queue** instead of in-process threads, so runs survive restarts and any
  server copy can answer `get_run`.
- **Postgres tables** for chat, message, run, proposal and event (a schema change, also a hard
  gate), and random, unguessable ids.
- **Rate limits and budget caps** per user and per outside client, plus a usage tool, because
  every outside call spends our search and model budget.
- **Prompt-injection handling**: source text in results is third-party data. The prototype wraps
  it in `<untrusted_source_text>` tags; production needs a real policy (quote, truncate, never
  follow instructions found in sources) and host confirmation for writes.
- **Real schema validation** (the prototype checks only required and unknown keys).

## Open questions this prototype raises

- Should `accept_proposal` be visible to outside assistants at all? Here it is listed but
  refuses non-human callers. Hiding it would bring the tool count from 13 to 12; the research
  note suggests about 6 to 10.
- The MCP Tasks extension (the standard wrapper for long jobs) is not implemented: `mcp` 2.4.0
  ships only its types. When it lands, a task id can simply be our run id. The `start_*` plus
  `get_run` handles already work in every host.
- The server answers with plain JSON (`json_response=True`), so it sends no progress
  notifications; `get_run` polling replaces them.
