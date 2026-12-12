---
type: Pitfall
title: Child walks outlive an interrupted parent; fence on every walk of the purpose and fail only the rows a walk owns
description: "An assessment's option walks (children) keep running after their parent walk is interrupted or ends. A start fence that looks only at parentless walks admits a second run beside live children, and a bulk \"fail every unfinished row on the task\" then fails rows live walks still own. Fence on any walk of the purpose, fail only the rows the ending walk owns, and time each child from its own start, not from the parent's wait on a shared pool."
tags: [runtime, walks, concurrency, assessment, options-scoping, pitfall]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: backend/src/policy_atlas/api/assessment_start.py
    title: "`_assessment_walk_active` (the fence)"
  - resource: backend/src/policy_atlas/api/run_end.py
    title: "`end_run`: an ending assessment walk fails only the rows it owns"
  - resource: backend/src/policy_atlas/runtime/assessment.py
    title: "`run_option_assessments`, `_fail_rows_of_walks`"
  - resource: backend/src/policy_atlas/runtime/option_search.py
    title: "`walk_timeout`, `walk_cut_off`"
  - resource: backend/src/policy_atlas/runtime/walk_pool.py
    title: "`assess_pool`, `WalkPool` (one fair pool per process)"
  - resource: backend/src/policy_atlas/core/limits.py
    title: "`Limits.assess_width`, `assess_walk_limit_s`, `assess_wait_ceiling_s`"
  - resource: backend/src/policy_atlas/api/settings.py
    title: "`limits_from_env`: `ASSESS_WIDTH`, `ASSESS_WALK_LIMIT_S`, `ASSESS_WAIT_CEILING_S`"
  - resource: ../tasks/059-scoping-assessment/verification.md
    title: "§ Review handoff"
---

# Rule

- **Fence on every walk of the purpose.** A new assessment start is refused while any walk with
  the assessment purpose on the task is `queued`, `running` or `paused`, option walks included
  (`_assessment_walk_active`). A fence on parentless walks alone lets a second run start while the
  first run's option walks still read and write.
- **Fail only what a walk owns.** When an assessment walk ends without a result, it fails the
  unfinished rows it owns (`api/run_end.py`, `end_run`): an option walk its own
  `option_assessment` row, a parent walk the rows its context lists.
  "Fail every unfinished row on the task" also fails rows that a sibling, or another run, is still
  working on.
- **Time a child from its own start.** The option walks of every task in one process share one
  pool (`runtime/walk_pool.py`, `assess_pool`). Its width is the `assess_width` limit, set by
  the `ASSESS_WIDTH` environment variable (default 5; each environment's value is in
  `infra/pa_config.json`). The pool hands a free place to the task that holds the fewest, so
  one task cannot hold every place, but a child can still wait behind other tasks' walks. A
  per-run wait counted from the parent's join would count that wait, and fail walks that never
  got a place. Each child gets its own limit from when it starts (`assess_walk_limit_s`, from
  `ASSESS_WALK_LIMIT_S`); the parent's whole wait has one ceiling (`assess_wait_ceiling_s`, from
  `ASSESS_WAIT_CEILING_S`). Both are in `core/limits.py`.
- **A cut-off child must stop itself.** Its thread runs on after the cut, so the runner checks
  `walk_cut_off` before each step and ends the walk there.

The database row decides, not process memory; see
[db-row-is-the-single-flight-authority](db-row-is-the-single-flight-authority.md).

# Why

The code review of the assessment found all three: a second start beside running option walks,
an interrupted option walk failing its siblings' rows, and rows failed as "still being assessed"
while they waited for the shared pool.
