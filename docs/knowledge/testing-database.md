---
type: Testing convention
title: Tests run against a dedicated test database, each test in a rolled-back transaction
description: Tests use a separate policy_atlas_test database on the same local container; the conn fixture also rolls back each test. conftest refuses to run against the dev DB.
tags: [testing, database, pitfall]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: "../../tests/conftest.py"
    title: "[tests/conftest.py](../../tests/conftest.py)"
  - resource: "The repo `Makefile` \u2014 `setup` (creates the test DB) and `test` (`TEST_DATABASE_URL`) targets."
    title: "The repo `Makefile` \u2014 `setup` (creates the test DB) and `test` (`TEST_DATABASE_URL`) targets."
  - resource: "../agentic-ops/environment.md"
    title: "[environment.md](../agentic-ops/environment.md)"
---

# Rule

The test suite needs a live Postgres. It runs against a **dedicated `policy_atlas_test` database** on
the *same* local container as the dev `policy_atlas` DB (one container, two databases) — `make setup`
creates it, and `make test` / `make verify` point `DATABASE_URL` at it via the `TEST_DATABASE_URL`
Makefile variable. Within a run, the `conn` fixture still opens a transaction per test and rolls it
back; the migration is applied once per session (idempotent). `conftest._db_url()` **refuses to run
against the dev `policy_atlas` database** (fail-closed) so the split holds however pytest is launched.

# Why

Some tests now **commit** (e.g. `test_fail_annotation_survives_commit`, which proves flag-don't-drop
survives a real commit). A shared dev DB would let a failed teardown pollute dev data, so test data
lives in its own disposable database. Rollback-per-test still gives cheap isolation *within* a run;
the separate DB isolates the suite from dev. This flipped the task-001 convention (no separate DB).

# Watch out

Run tests via `make test` / `make verify`, not bare `uv run pytest` against a `.env` `DATABASE_URL`
that points at the dev DB — `conftest` will fail loudly with a hint if you do. The test database is
disposable: drop and let `make setup` recreate it if it gets into a bad state. Aurora/prod is never a
test target — it's a separate `DATABASE_URL` with secrets-manager credentials.

**The make targets read `TEST_DATABASE_URL`, not `DATABASE_URL`.** `make test` and
`make test-fast` run pytest with `DATABASE_URL="$(TEST_DATABASE_URL)"` (`backend/Makefile`), and
`make reset-test-db` drops and recreates the database `TEST_DATABASE_URL` names. A
`DATABASE_URL` set in the shell is overwritten, so with only `DATABASE_URL` set to a private
`*_test` database these targets still act on the default `policy_atlas_test`. To point them at
another database, set `TEST_DATABASE_URL`.

**The test DB is a shared resource — parallel-lane file fences must include it** (023, twice).
Concurrent DB-backed pytest runs contaminate each other: an interrupted migration roundtrip leaves
committed rows that break downgrades across *sessions* (conftest migrates but never wipes), and any
ad-hoc run that commits (e.g. the manual agent smoke) re-contaminates it. Symptoms:
`CheckViolation` on downgrade in an apparently-clean session. Fix is `dropdb`+`createdb` (seconds);
prevention is one-DB-user-at-a-time — a build lane's "fence" covers done-check resources, not just
files. Each pytest-xdist worker in one suite now gets its own database copy
(`backend/tests/conftest.py`).
Confirmed again at 033's build-open: a delegated agent ran pytest while the main suite was mid-run
and the baseline showed 45 scattered failures. And again at 037's review phase: a background
`make verify` raced a review lane's own pytest session — 72 failures, all
`UndefinedTable: relation "project" does not exist` (the other session's conftest mid-recreate).
Review lanes count as DB users too: sequence the verify run after the lanes, or fence it. **The delegation brief must state the fence
explicitly** — "do not run pytest while another suite runs" — because the collision presents as
dozens of unreproducible failures, not as an obvious lock error.

Corollary (026): any harness that *persists* real rows (the FE↔API smoke, manual poking) must own a
disposable per-harness DB (`policy_atlas_smoke`, recreated per run, dropped at teardown) — reusing
`policy_atlas_test` broke 4 migration round-trip tests and looked like a schema bug.

**Cross-checkout variant (039 review stack): other checkouts of this repo are DB users too.** A
second working copy (e.g. `policy_atlas-frontend-opt`) shares the same localhost Postgres and the
same default `policy_atlas_test` name — its `make test` `dropdb`s the DB mid-flight through yours
(039: 86 failures in untouched steering tests, each passing in isolation). Remedy when another
checkout may be active: run the gate against a private DB via the environment override —
`TEST_DATABASE_URL=postgresql+psycopg://policy_atlas:policy_atlas@localhost:5432/policy_atlas_<slice>_test make verify`
— `reset-test-db` creates any `*_test` name it's given (and refuses names that don't end in
`_test`).

**A killed concurrent run can leave an `idle in transaction` backend holding locks (044 phase
5.2).** The next suite on the shared test DB then hangs on that lock — for hours, with no error
(5.2 lost 2 h 16 min). Check `pg_stat_activity` for `idle in transaction` backends on the test
database and terminate them before blaming the code.

**A downgrade refusal turns migration round-trips red behind an unrelated test (044).** The 044
slice revision's downgrade refuses while any `task` or `capability_run` row carries
`options_scoping`; a test that commits a scoping task and leaves it makes every later migration
round-trip in the session fail. Shared-Postgres suites clean up the scoping fixtures in the test
that made them (`tests/api/test_task_links.py` has the autouse pattern).

A pytest run outside `make test` (a single file, a delegated agent's check) must set
`DATABASE_URL` to the `*_test` database itself — locally
`postgresql+psycopg://policy_atlas:policy_atlas@localhost:5432/policy_atlas_test` — or
conftest refuses to start; every delegated agent on 064a hit this once (AGENTS.md
§ Landmines carries the line).
