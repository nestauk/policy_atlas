# Labs: the Policy Agent and the MCP endpoint, run locally

Two prototypes, both off by default and meant for your own machine only.

- **Policy Agent** — a chat on the New page and beside a task. You ask in plain words; the
  agent answers by calling the same Labs operations the page uses (list results, read one,
  start a run, change a value model). Anything it would *change* becomes a **proposal** you
  accept or dismiss on its card in the chat.
- **MCP endpoint** — MCP (Model Context Protocol) is the open standard that lets an outside AI
  assistant, such as Claude Code or Claude Desktop, call another program's tools. With it on,
  Claude Code on your laptop can call the Labs operations directly, signed in as you. Its
  changes also become proposals.

## 1. Start the app with Labs and MCP on

From the repository root:

```sh
POLICY_ATLAS_LABS=1 POLICY_ATLAS_LABS_MCP=1 make dev
```

- `POLICY_ATLAS_LABS=1` turns on the three prototype capabilities, the Policy Agent and their routes.
- `POLICY_ATLAS_LABS_MCP=1` adds the MCP endpoint at `http://localhost:8000/mcp`. It does
  nothing unless Labs is on too.
- The Policy Agent calls the model provider, so the usual model key in `backend/.env` must be
  set (the same one Evidence search uses).

The Policy Agent is on the New page ("Ask the Policy Agent") and on the Agent tab of a
critical review, stakeholder mapping or value for money task.

## 2. Make a sign-in token for Claude Code

Locally the app signs people in with a small "development issuer": a key pair kept in
`backend/.dev-issuer` that `make dev` creates on first run. A *token* is a signed note saying
"this is user X until time T"; the app checks the signature with that key. `make dev` makes one
for the web page; make another for Claude Code, for the same user (`dev-user`), valid for 4
hours (14,400 seconds):

```sh
cd backend
uv run python -m policy_atlas.api.dev_issuer mint \
  --dir .dev-issuer --sub dev-user --client-id policy-atlas-dev --ttl 14400
```

It prints one long line: that is the token. Treat it like a password until it expires.

## 3. Add the server to Claude Code

```sh
claude mcp add --transport http policy-atlas-labs http://localhost:8000/mcp \
  --header "Authorization: Bearer PASTE_THE_TOKEN_HERE"
```

Then, in Claude Code, ask for example: "List my Policy Atlas tasks, then list the Labs objects
on the first one." When the token expires, mint a new one and run
`claude mcp remove policy-atlas-labs` before adding it again.

## What the assistant sees

- `list_tasks` — your own tasks (id and name), so it can find a `task_id`.
- One tool per Labs operation, each with an extra required `task_id`. Tools that only read
  are marked read-only. Tools that change something say that they create a proposal.
- Tools that start long work (a run) answer at once with the run and a link to it in the app;
  the assistant checks progress by calling `get_object` with the run's id. (AI assistants give
  up on a tool call after one to four minutes, so the work never runs inside the call.)
- Accepting or dismissing a proposal, and the Policy Agent's own chat, are for people only:
  they are not offered as tools.

## Safety notes

- The endpoint only accepts requests addressed to `localhost`, `127.0.0.1` or `[::1]`. It is not
  for a deployed environment: a deployed version needs proper sign-in for outside assistants
  (OAuth, the standard "sign in with" flow), which is a separate, approved piece of work.
- Without a valid token the endpoint answers 401 ("not signed in") and points to
  `/.well-known/oauth-protected-resource/mcp`, a small document that says who signs people in.
