---
type: Runbook
title: Delegated-executor practices — Codex sandbox has no localhost DB; shared worktrees need ownership lists; killed workers resume by message
description: Codex jobs cannot reach localhost Postgres, so delegated backend phases say "tests run lead-side" in the brief and the lead actually runs them before the gate; two codex jobs plus the lead can share one worktree when every brief carries an explicit file-ownership list; a fast-worker killed by a transient API stall resumes losslessly via SendMessage to the same agent id.
tags: [codex, delegation, worktree, subagents, testing]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
---

# Rules

- **Codex jobs cannot reach localhost Postgres** (sandbox network). A delegated
  backend phase whose gate includes DB-backed tests must say **"tests run
  lead-side"** in the brief, and the lead must actually run them before
  declaring the gate — a green Codex report cannot include them (027 phases
  A–C). It cannot reach Docker either (065): give database-backed tests to an agent that can run them.
- **One worktree, several executors** works when every brief carries an
  explicit **file-ownership list**; the only overlap in 027 (E.5 extending the
  lead's minutes-old dossier wiring) was intentional and clean. No list → merge
  archaeology.
- **A fast-worker killed mid-task** (transient API stall) resumes losslessly
  via `SendMessage` to the same agent id — its transcript survives; don't
  re-brief from scratch (027 build).
- **Codex-authored tests are the dominant delegated-defect surface** —
  confirmed a third time in 028: the build's 15-test fallout plus one
  invalid fixture were all test bugs (product code survived adjudication
  unchanged), and the review stack's one shipped MAJOR (dead
  finding-groups regroup) was masked by a Codex-authored matrix that
  asserted ids/compilation instead of answering the pause (see
  [tested-in-isolation-is-not-wired](tested-in-isolation-is-not-wired.md)).
  Weight review budget toward delegated tests, not delegated product code.
  Confirmed a fourth time in 046: Codex's `measure/baseline_recall.py` survived four review
  lanes with only edge-case findings, while its tests missed three of the
  contract's listed self-checks.
- **A background `make verify-fast` shares the test database** with anything
  else that runs pytest. A brief delegated while a gate is in flight must say
  "do not run the gate / pytest"; the lead runs the gate once both land (046
  build; see [testing-database](testing-database.md)).
- **Committing one phase's slice of a shared file** while a sibling phase has
  already edited it: snapshot the file at gate time and stage the snapshot blob
  with `git update-index --cacheinfo`, so the commit carries what the gate saw
  and the sibling's edits stay in the working tree (046 build, `tests/test_measure.py`).
- **Codex cannot start `uv` either** (its cache sits outside the sandbox), so a
  Codex brief that needs any Python test run says "tests run lead-side"; and **Codex
  runs `ruff format` over the whole tree unless told the exact files** (051: one round
  reformatted about 170 unrelated files, reverted by path; 053 Phase B: four files
  reformatted again because the brief allowed `ruff format src tests`). Name the files
  in the brief, allow only `ruff format --check` and `ruff check --fix`, and say "no
  formatter" for a read-only pass. The lint gate here is `ruff check`, so existing files
  are not formatter-clean and any bare `ruff format` on them is churn the lead must
  revert by hand before the diff is reviewable.
- **Fixture doubles return the same objects on every call** (`functools.cache`), so
  any bookkeeping by `id(record)` must copy what a backend returns (051 Phase 3a).
- **Two families editing one working tree concurrently** is safe when the
  briefs carry disjoint file lists AND each names the sibling's files;
  string-anchored edits on one SHARED file from two agents also merged
  cleanly in 028 — but a mid-flight `pnpm typecheck` sees the union and
  cross-fires (one agent's regenerated types transiently broke the
  other's check). Gate on typecheck only after both land.
- **A worker that starts its gate in the background can stop before it reports.** The brief
  says "wait for the gate; the final message is the report" (046 base build).
- **Many agents on one laptop: worktrees, the database and the machine.**
  - An agent worktree starts from `dev`, not from the task branch. A lane resets to the task
    tip before it edits anything.
  - In a worktree the Makefile's Postgres check needs `COMPOSE_PROJECT_NAME=policy_atlas`.
  - Several lanes that run the full suite at once exhaust the machine and Postgres's 100
    connections, and unrelated tests then fail (see
    [several-suites-on-one-postgres-exhaust-connections](several-suites-on-one-postgres-exhaust-connections.md)).
    Lanes run only the test files they touched; the lead runs the gate.
  - Restoring several database copies side by side with parallel jobs (`pg_restore -j`)
    restarted the shared Postgres server and broke every run on it. Restore one copy at a time.
  - A script that starts the app has a `__main__` guard. Without it, the full-text parser's
    worker processes import the script again and boot a second app, which starts its own worker
    and can take runs from the shared queue.
  - A sleeping laptop breaks long live runs (and an option walk's 90-minute limit);
    `caffeinate` tied to a server process did not keep the laptop awake.
  - Timings, retries and load results measured on a laptop do not reflect staging or
    production. Label them as laptop figures and let a staging measurement decide.
- **Check delegated output for invented attributions.** A worker wrote a code comment
  attributing a rule to the owner with a date; no such statement existed. Grep delegated
  diffs for "owner", "ruled", "decided" before gating (046 base build).

# Why

All three were paid for once in the 027 build: a Codex phase gate that silently
skipped DB tests until the lead re-ran them, and a worker stall that would have
cost a full re-run without the resume.
