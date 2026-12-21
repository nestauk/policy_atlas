---
type: Live behaviour
title: Runs wait in the database queue; the deployment's run ceiling is counted from database rows
description: "A start stores a queued run and answers at once; no start is refused for lack of a free worker. RUN_EXECUTOR_MAX caps the runs one worker process holds; RUN_CEILING (by default the same number) caps runs held across every worker on the database, counted from rows at each claim. Two local servers on one database therefore share one queue: a run started on one can be taken and run by the other, with that server's code. A live worktree server shares the dev database and needs alembic upgrade head after a schema slice."
tags: [runtime, run-queue, worker, live-check, worktree]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: backend/src/policy_atlas/api/run_queue.py
    title: "`queue_run`, `check_user_capacity`"
  - resource: backend/src/policy_atlas/runtime/worker.py
    title: "`_CLAIM`, `Worker.claim`, `WorkerConfig.from_settings`"
  - resource: backend/src/policy_atlas/core/claims.py
    title: "`LIVE_RUNS_SQL`, `live_runs`"
  - resource: backend/src/policy_atlas/api/settings.py
    title: "`RUN_EXECUTOR_MAX` (2), `RUN_CEILING`, `RUNS_PER_USER`, `WORKER_MODE`"
  - resource: backend/src/policy_atlas/api/app.py
    title: "the lifespan builds a worker that runs walks in `in_process` mode"
---

# Behaviour

- **A start never waits for a free worker.** Every start surface stores one `queued`
  parentless run in its own transaction (`api/run_queue.py`, `queue_run`) and answers. A worker
  takes it later with one claim statement (`runtime/worker.py`, `_CLAIM`).
- **Two limits on how many runs go at once.** `RUN_EXECUTOR_MAX` (default 2) is how many runs
  one worker process holds. `RUN_CEILING` (default: that process's `RUN_EXECUTOR_MAX`) is how
  many runs all live workers on the database hold together. Each claim counts the second from
  rows: parentless `running` runs whose worker's heartbeat is younger than the lease
  (`core/claims.py`, `LIVE_RUNS_SQL`). At the ceiling a run stays `queued` until a place frees.
- **The per-person limit still refuses.** The person's run limit (`RUNS_PER_USER`, default 3,
  unless `api/routers/common.py`, `effective_limits`, gives them another) counts the person's
  `queued` and `running` parentless runs in the start's transaction; over it the start is
  refused with `user_capacity` (HTTP 409).
- **Two servers on one database share one queue.** In `in_process` mode (`WORKER_MODE`, the
  local default) each API server runs a worker. The claim statement takes any waiting run, so
  a run started through one server (say a live worktree on :8001) can be taken by the other
  (the `make dev` server on :8000) and run with that server's code. For a live check of a
  branch, stop other servers on the same database first, or give the check its own database.
- **A live worktree's server shares the dev database.** A slice that adds a migration needs
  `alembic upgrade head` on that database before its live run, or the run reaches the new
  table part-way.

# Why

Runs moved to a database queue so that several processes can share the work. The same
design makes every process on one database one pool of workers; nothing ties a run to the
process that stored it.

Related: [gate snapshots](gate-snapshots-commit-from-tree-ids.md) for the worktree pattern,
[measure a commit from a second worktree](measure-a-commit-from-a-second-worktree.md).
