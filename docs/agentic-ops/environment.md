# Environment

How to start a working local environment, and the problems that are known to occur. This file
describes the repository as it is now. When the setup changes, change this file in the same pull
request (PR). It is not a change log: the history is in git and in each task's `verification.md`.

## Prerequisites

- **uv** (the Python package and virtual-environment manager) and **Python 3.12**.
- **Docker** (it runs the local Postgres database).
- **Node.js** 20 or later (continuous integration (CI) uses Node 24) and **pnpm** (the frontend
  package manager). `frontend/package.json` (`packageManager`) pins the pnpm version. Install pnpm
  as a standalone tool: Corepack is not in Node 25. CI installs pnpm the same way, from the
  `packageManager` field in `frontend/package.json`, so a standalone pnpm matches CI.
- **direnv** is optional. `.envrc` only runs `source .venv/bin/activate`, so run `make setup` first.

## Setup commands

```
cp backend/.env.example backend/.env   # the template; it gives DATABASE_URL
make setup                             # starts Postgres, waits for it, creates policy_atlas_test,
                                       # then runs `uv sync` and `alembic upgrade head` in backend/
make frontend-install                  # installs the frontend packages from the lockfile
make verify                            # the full check (see harness.md § Verification layer)
make dev                               # API on :8000 and web app on :5173, signed in as dev-user
make dev-seed                          # optional: adds "Dev Org" and two more users to the dev database
```

`make setup` is safe to run again. `make verify` stops with a clear error if Postgres is not
running. `make verify` needs `frontend/node_modules`, so run `make frontend-install` first.

`make test-fast` (and so `make verify-fast`) leaves out the backend tests marked `slow`
(`@pytest.mark.slow`, declared in `backend/pyproject.toml`): tests that are slow by nature, such
as older migration round-trips, steps run again and some full-text ingest tests. `make test` and
`make verify` run every test.

After you pull a change:

- If it adds a database migration, run `uv run alembic upgrade head` in `backend/`. This updates
  the **dev** database. Only the test database is migrated by the tests.
- If it adds frontend packages, run `make frontend-install`.
- If the Postgres image changed, run `docker compose pull db`, then `make setup`.

## Required services

- **Postgres 17 with pgvector** (a vector-search extension) through Docker Compose: service `db`,
  image `pgvector/pgvector:pg17`. It matches the cloud database engine (Amazon Aurora), and the
  chunk-retrieval query uses the `vector` type.
- It listens on **127.0.0.1:5432** only.
- User and password are `policy_atlas`. These are local values, not secrets.
- Databases on the one container:
  - `policy_atlas`: the dev database (`make dev`, `make dev-seed`).
    Stopping the API server (Ctrl-C, or a code reload under `make dev`) stops each of its runs
    at the end of the step it is in. With `RUN_RESUME` off (the default) the run then ends
    interrupted; with `RUN_RESUME=1` the next server goes on from the last finished step.
  - `policy_atlas_test`: the test base. `make test` and `make test-fast` drop and recreate it at
    the start of each run, then each test worker makes its own copy (`backend/tests/conftest.py`).
  - `policy_atlas_smoke`: a disposable database for `make fe-api-smoke`.

## Seed data

- `make dev-seed` adds the organisation "Dev Org" with `dev-user` (owner), `dev-colleague` and
  `dev-admin` to the local dev database. The script refuses any host other than localhost and any
  `*_test` database.
- Test fixtures live under `backend/tests/data/` (provider records, full-text documents and
  replay data) and `backend/tests/provider_fixtures.py`. A run with no keys uses this data.

## Test accounts

- Local: `make dev` starts a local sign-in issuer (`backend/.dev-issuer`, gitignored), creates a
  token for `dev-user` and gives it to the web app. A token lives 4 hours.
- Cloud (staging and production): accounts live in Amazon Cognito (the cloud sign-in service).
  Manage them with the `make user-*`, `org-*`, `rows-assign`, `admin-*` and `ops-*` targets. The root
  `Makefile` comments explain the arguments.

## Local env vars

`backend/.env.example` is the template for a local run and gives each of its variables a
comment. The full list of server settings is `backend/src/policy_atlas/api/settings.py`. The
groups:

- **Database.** `DATABASE_URL` (required). `TEST_DATABASE_URL` defaults to `policy_atlas_test`;
  `make test` passes it to the tests as `DATABASE_URL`, so tests never touch the dev database.
- **Web API.** `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_JWKS_PATH` (or `OIDC_JWKS_URL`) and
  `APP_ORIGIN`.
- **Backend mode.** `PA_BACKEND_MODE=live|stub|auto`. `auto` goes live when the route's key is
  set. `live` fails at start if the route's key is missing. `stub` uses fake model and search
  backends that answer at once. For a load test, `STUB_PROFILE` (a path) makes each stub call
  wait and report tokens as a real call of its step does; `scripts/load/README.md` lists it and
  the other `STUB_*` switches.
- **Runs and workers.** A run is stored as a `queued` row in the `capability_run` table (the run
  queue). A worker claims it and walks it. Each worker writes a heartbeat to the `worker` table
  every `HEARTBEAT_SECONDS` (10); its runs stay its own while that heartbeat is younger than the
  lease, `LEASE_SECONDS` (60).
  - `WORKER_MODE`: `in_process` (the default; `make dev` runs this way) makes the API process
    the worker. `service` makes the API walk no run; separate worker processes do. Start one
    from `backend/` with `uv run --env-file .env python -m policy_atlas.worker`.
  - `RUN_RESUME`: what happens to a run whose worker stopped or died. `0` (the default) ends it
    interrupted. `1` lets another worker go on from its last finished step. A worker takes a
    dead worker's run only after its own heartbeats have run unbroken for
    `CLAIM_STREAK_SECONDS` (90).
  - `RUN_EXECUTOR_MAX` (default 2) is how many runs one worker process walks at once.
    `RUN_CEILING` (default: the same number) is the most runs the whole deployment holds at once.
  - The cloud sets these from `infra/pa_config.json` (`worker_mode`, `run_resume`). Both
    environments use `in_process` with resume off. The other worker settings, with their
    defaults, are in `worker_settings_from_env` in `backend/src/policy_atlas/api/settings.py`.
- **Event streams.** The web app gets live updates over two event streams (Server-Sent Events,
  SSE: one long HTTP response the server keeps writing to): one for each task
  (`GET /api/v1/tasks/{task_id}/events`) and one for each user, with the status of the runs of
  every task they own (`GET /api/v1/me/events`). `EVENTS_NOTIFY=1` makes each new event also
  send a Postgres notice (`NOTIFY`); a stream then reads the database when a notice arrives, and
  at least every `STREAM_SLOW_SECONDS` (60). Off (the default, and in both cloud environments,
  `events_notify` in `infra/pa_config.json`), a stream reads the database every
  `SSE_POLL_INTERVAL_SECONDS` (0.4).
- **Model route.** `POLICY_ATLAS_MODEL_ROUTE` picks the route; unset means `openai-direct`. The
  deployed environments use `bedrock` (`infra/pa_config.json`). Each route names its key:
  `OPENAI_API_KEY` for `openai-direct`, `AWS_BEARER_TOKEN_BEDROCK` for the Bedrock routes. Models,
  reasoning effort and cache mode per step come from `backend/src/policy_atlas/model_routes.toml`.
  The old `POLICY_ATLAS_*_MODEL` variables are ignored, with one warning.
- **Search.** `OPENALEX_API_KEY` and `OVERTON_API_KEY` turn on live search. Set both or neither.
- **Evaluation only.** `SEMANTIC_SCHOLAR_API_KEY` (free) and `CONSENSUS_API_KEY` (paid per call).
  Only `scripts/evals/search/` reads them, never the product.
- **Tracing.** `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_HOST` (all three)
  send traces to Langfuse. Separately, `OTEL_EXPORTER_OTLP_ENDPOINT` turns on OpenTelemetry
  traces (an open standard for timed records of work): one trace for each run, with a span (one
  timed box) for each step and each model call, and one trace for each API request. Unset, as it
  is locally, nothing is recorded. In the cloud the deploy sets it, and a CloudWatch agent beside
  each container sends the spans to CloudWatch. `TRACE_MODEL_IO=1` also puts the prompt and the
  answer on each model-call span. The code is `backend/src/policy_atlas/core/otel.py`.
- **Features.** A feature is a Capability a person may start (Evidence search, Options scoping,
  Theory of change). An operator turns features on or off on the ops pages, for everyone or for
  one person, cohort or organisation. `POLICY_ATLAS_FEATURES_ON` gives the starting defaults
  before any operator change: feature keys separated by commas, read from `features_on` in
  `infra/pa_config.json` in the cloud. Unset, only Evidence search is on. The web app has no
  build value for features: it reads them from the API (`GET /api/v1/me`). `make dev` turns all
  three on. `VITE_MOCK=1` runs the web app against mock data, with no API.
- **Limits.** `RUNS_PER_USER` (default 3) is the number of runs one user can have at the same
  time. `TASK_QUOTA_PER_YEAR` (default 50) is the number of tasks one user can create in 365
  days; administrators are exempt. `make dev` sets the quota to 100000, so the local user is
  never refused. The limits that runs share are one variable each, listed with their defaults in
  `limits_from_env` in `settings.py`: pool widths and waits, the model calls in flight for each
  model tier across the deployment (`MODEL_CALLS_*`, no limit when unset), and a daily token
  guard (`TOKEN_DAY_CAP`, none when unset) above whose share (`TOKEN_DAY_SHARE`, 0.85) new runs
  wait.
- **Uploads.** Uploaded files go to `POLICY_ATLAS_UPLOAD_BUCKET` in the cloud, or to
  `POLICY_ATLAS_UPLOAD_DIR` locally (default `backend/.uploads`, gitignored).
- **Ingest.** `POLICY_ATLAS_INGEST_MODE` is `in_process` (the default) or `queued`. `queued` also
  needs `POLICY_ATLAS_INGEST_QUEUE_URL`. Only the cloud uses `queued`.
- **Announcement email (ops server only).** The ops server sends email only when all four of
  `ANNOUNCEMENT_FROM_ADDRESS`, `ANNOUNCEMENT_REPLY_TO`, `PUBLIC_SITE_URL` and `PUBLIC_API_URL` are
  set. The ops server needs `PUBLIC_SITE_URL` to start in any case, because invite links are
  built from it. `ANNOUNCEMENT_IMAGE_BUCKET` names the picture bucket; without it, a local server keeps
  pictures in the upload folder. In the cloud the deploy sets these from the `email` block of
  `infra/pa_config.json`, which has three switches: `enabled` (the SES (Simple Email Service)
  sender that Cognito uses, and the DMARC record), `pictures` (picture hosting) and
  `announcements` (sending). `pictures` and `announcements` are `true` in both environments.
  A local ops server has no mailer: the routes that need SES (recipient preview, test, send,
  retry) answer 503, and the Emails pages are tried against the mock (§ Browser verification).

Where the variables are read:

- `make dev` and `make -C backend dev` load `backend/.env` through `uv run --env-file`. The
  application settings read only the process environment. `--env-file` does not replace a
  variable that is already set in the shell.
- The tests load `backend/.env` (for `DATABASE_URL`), then remove the model, search and Langfuse
  keys (`backend/tests/conftest.py`). So a key in your `.env` never turns a test live.

## Secret policy

- `.env` is gitignored, and `.claude/settings.json` denies agents read and write access to it.
  Only `.env.example` (a template with no secrets) is committed.
- Real credentials go in `.env` (local) or a secret manager (deployed). Never commit them. Never
  paste them into prompts, traces or logs.

## Network policy

- **Runtime egress** means the running product sends data to an outside service. The product
  calls:
  - the model provider of the selected route (OpenAI or Amazon Bedrock). Uploaded files are sent
    to it for reading;
  - the search services (OpenAlex and Overton) when their keys are set;
  - document hosts, to fetch full text, including the open copies of a work that OpenAlex lists
    (Europe PMC at `www.ebi.ac.uk` receives only a PubMed Central id);
  - Langfuse, when its keys are set;
  - Amazon CloudWatch, through the agent beside each container, when
    `OTEL_EXPORTER_OTLP_ENDPOINT` is set: the OpenTelemetry spans, with the prompt and the answer
    of each model call when `TRACE_MODEL_IO=1`;
  - Amazon SES, from the ops server only, when `email.announcements` is on: each recipient's
    address and the operator's message.
- Each search request writes a log line (`search.http_request`: host, status, time) and each
  refusal by a document host writes one (`fetch_live.refused`: status, host, header names). Neither
  holds query text, a header value or a key.
- A slice that adds runtime egress needs approval (the hard gates in the `task-cycle` skill).
- The tests make no network calls. `pytest-socket` blocks every socket except loopback.
- Agent and developer network use is not gated: package installs, image pulls, documentation
  fetches, Model Context Protocol (MCP) servers.

## Browser verification

- `make dev`, then open `http://localhost:5173`. For screenshots, use Playwright against the live
  dev app (see `docs/knowledge/` for the method).
- `make fe-api-smoke`: a short browser test of the built web app against the real local API and
  the `policy_atlas_smoke` database.
- `cd frontend && pnpm e2e`: the mock-data browser journey (`VITE_MOCK=1`, no backend).
- `make dev-ops`, then open `http://localhost:5175`: the ops pages against the real local ops
  server (port 8001), signed in as `dev-user` with the ops role. Run `make dev-seed` once first.
  It can run beside `make dev`. The local ops server uses the database owner's login, not
  `pa_ops`, and cannot send email.
- The ops pages against mock data, with no backend:
  `cd frontend && VITE_MOCK=1 pnpm exec vite --config vite.ops.config.ts --port 5288 --strictPort`,
  then open `http://localhost:5288/announcements`.

## Load tests

`scripts/load/` holds the load-test kit: a stub profile and the scripts that make test documents
and test users, seed a database, run the load, and remove the copy. They run against a temporary
copy of the cloud stack whose resource names carry a prefix, never against staging or
production; every script that writes or deletes refuses a name without the prefix. There is no
make target. `scripts/load/README.md` gives the steps and the commands.

## CI parity

CI ([.github/workflows/verify.yml](../../.github/workflows/verify.yml)) runs the same Makefile
targets as a local run, so the two stay the same. Jobs on every PR and every push to `dev`:

- `backend`, `frontend` and `checks` run the parts of `make verify` side by side: the backend
  suite, split over four machines (`TEST_PART`; each test runs on exactly one), with type
  check and lint; the frontend gate; the small checks with the infrastructure
  tests. On a PR, `backend` or `frontend` is skipped when the change touches nothing that
  suite reads (`scripts/test_areas.tsv`; a path it does not list runs both). A push to `dev`
  runs everything.
- `verify` passes when those jobs passed or were skipped on purpose. This job is a required
  check for a merge to `dev`.
- `fe-api-smoke`: `make fe-api-smoke` and `make deploy-build-guard-test`.
- `mock-journey`: `pnpm e2e`.
- `audit`: `make audit` (known vulnerabilities in the locked Python packages).

`deploy-staging.yml` deploys `dev` to staging after `verify` passes on a push to `dev`.
`deploy-production.yml` runs only when started by hand. If local and CI results differ, fix the
workflow, not the Makefile.

## Known environment quirks

- **The dev database does not migrate itself.** A stale dev database fails mid-run with
  `UndefinedTable`. Run `uv run alembic upgrade head` in `backend/`.
- **Some migration downgrades refuse while their data exists.** The ADR (architecture decision
  record) § Rollback for that migration names the clean-up script, for example
  `scripts/ops_remove_toc_tasks.py` or `scripts/ops_remove_scoping_tasks.py`.
- **The tests refuse the dev database.** `conftest` stops if `DATABASE_URL` names
  `policy_atlas`, because the tests commit rows.
- **One test run per test database name.** `make test` drops its base database with
  `dropdb --force` at the start, so a second run on the same Postgres breaks the first. Give the
  second run its own `TEST_DATABASE_URL`, with a name that ends in `_test`.
- **The test targets read `TEST_DATABASE_URL`, not `DATABASE_URL`.** This holds for `make test`,
  `make test-fast`, `make verify`, `make verify-fast` and `make -C backend reset-test-db`. With
  only `DATABASE_URL` set they drop and use the default `policy_atlas_test`. A gate in a worktree
  therefore names its own test database, for example
  `COMPOSE_PROJECT_NAME=policy_atlas make verify TEST_DATABASE_URL=postgresql+psycopg://policy_atlas:policy_atlas@localhost:5432/policy_atlas_<name>_test`.
- **The frontend unit tests fail on a local Node whose built-in web storage is inert.** Tests that
  store browser settings then fail. Run them with `NODE_OPTIONS=--no-experimental-webstorage`
  (for example `NODE_OPTIONS=--no-experimental-webstorage make verify`). CI (Node 24) does not
  need it, and nothing in the repository sets it.
- **A script that runs the live chain needs an `if __name__ == "__main__":` guard.** The
  full-text parse workers are child processes that import the entry module again. Without the
  guard, each worker runs the whole live chain again and spends money. A script that starts the
  app needs the guard too: without it each parse worker boots a second app.
- **A laptop that sleeps breaks long live runs.** Model calls fail and an option walk can pass its
  time limit. `caffeinate` tied to a server process did not keep the laptop awake. Timings,
  retries and load results from a laptop do not show how staging behaves; label them as laptop
  figures.
- **Restore database copies one at a time.** Several `pg_restore -j` jobs side by side restarted
  the shared Postgres server and broke every run on it.
- **Git worktrees do not find the shared dev Postgres.** `docker compose` takes its project name
  from the directory. In a worktree, set `COMPOSE_PROJECT_NAME=policy_atlas` (for example
  `COMPOSE_PROJECT_NAME=policy_atlas make verify`).
- **Check a red baseline with an isolated rerun.** Another process on the same Postgres can leave
  rows that fail tests. Run `make test` alone before you blame the slice.
- **A dev token lives 4 hours.** To make a new one, run this from `backend/`:
  `uv run python -m policy_atlas.api.dev_issuer mint --dir .dev-issuer --sub dev-user --client-id policy-atlas-dev --ttl 14400`.
- **One vitest timeout on a busy machine is load, not a fault.** Rerun when the machine is quiet.
- **A page with an open event stream never reaches Playwright's `networkidle`.** Wait for
  `domcontentloaded` and a fixed time.
- **A new run-stage key changes the OpenAPI document** (the generated API description).
  `make drift-check` fails until you run `make openapi-sync`.
- **A session restart stops a background `make verify` and leaves no record.** If the log shows
  the earlier steps green, rerun only the step that was running.
