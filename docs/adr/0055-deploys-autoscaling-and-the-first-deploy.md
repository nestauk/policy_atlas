# ADR 0055 — Deploys, autoscaling and the first deploy

- **Status:** Accepted — 2026-12-09 (owner, task 074 plan gate).
- **Date:** 2026-12-09
- **Task:** [074-scaling-robustness](../tasks/074-scaling-robustness/contract.md) (contract draft 3 with the plan's
  amendments, and [plan](../tasks/074-scaling-robustness/plan.md) draft 3, both approved on 2026-12-09)
- **Builds on and amends:** [ADR 0026](0026-deployment-architecture.md) decision 3 (one API instance; stop, migrate,
  start) · [ADR 0038](0038-langfuse-observability-boundaries.md) decision 5 (it relied on a
  10-second stop time) · [ADR 0039](0039-options-scoping-longlist-option-searches-and-option-records.md)
  decision 13.
- **Sister records of the same task:** ADRs 0054 (runs in a worker service), 0055 (deploys and
  scaling), 0056 (live updates across processes), 0057 (limits, retries and model quotas),
  0058 (alarms, metrics, tracing and environments).

Acronyms: ADR is an architecture decision record. API is the web server that answers the
browser. A walk is one execution of a chain of steps; a run is a walk that a user started; a
child walk is started by another walk and joined later.

## Context

- The deploy script scales the API to 0 and back to 1. The load balancer keeps the old process
  alive for 300 seconds, and the script does not wait for it. So the migration and the new
  process start while old code still runs: about 3 minutes of overlap on every deploy read.
  ADR 0026 decision 3 promised that this could not happen.
- The process gets 10 seconds to stop. With an event stream open the server never reaches its
  shutdown code, so traces are not flushed.
- The number of processes is fixed at 1. No scaling rule exists.
- On 24 November 2026 production was down for about 3.5 hours while a data migration ran.

## Decisions

1. **Two services scale by rule.** Workers scale on runs for each live worker; the API scales
   on processor load. Each environment sets a smallest and a largest count. The template no
   longer pins a count, and the deploy script no longer sets one against the rules.
2. **A rolling deploy is the normal path.** New processes start while old ones run. A worker
   learns to drain from the table of workers: when a live, not-draining worker of a higher
   release exists, it stops claiming. It keeps its runs under ECS task protection for the drain
   time (30 minutes in production, 5 on staging); a run still going then stops at its step end
   and resumes on a new worker (ADR 0054). So at most two releases run side by side.
3. **A migration says if the release before it can run against it.** Only then does the
   deploy roll. Any other migration takes the full-stop deploy: no claims, every run told to
   stop, both services to zero, the frontend published, the migration under a lock so that one
   runs at a time, then start.
4. **The first deploy of this task is a full stop,** announced to users, with the frontend
   published before the API starts and a one-off command that takes over the old data (paused
   runs, waiting checks, unanswered check-ins). The schema goes forward only. Automatic
   rollback is off for that one deploy.
5. **Automatic rollback** of a failed deploy is on for both services after that. A worker's
   health check is its heartbeat.
6. **Shutdown has time.** The stop time is 120 seconds; the server's graceful limit is 100.
   The load balancer's drain is 60 seconds.
7. **A soak and a date rule.** Staging runs a new shape with its real users for at least 48
   hours before production's first code deploy of it. That deploy did not go out in the 48
   hours before the wider access of 14 December 2026.

## Consequences

- Deploys become longer when runs are in progress (up to the drain time), and stop ending runs.
- A migration author must state compatibility; the default is the slower, safe path.
- A full-stop deploy with a long migration can pass the deploy workflow's time limit and is
  then run by hand.
- The GitHub deploy role needs more rights (autoscaling, task protection reads, a one-off task).
- With the worker loop inside the API (the fallback of ADR 0054) the API is pinned at one
  process and deploys stop-then-start, as before.

## Rollback

Autoscaling ranges are config values; setting smallest and largest to the same number fixes
the count. The rolling path falls back to the full-stop path by one flag. The first deploy has
no older image to return to; its guard is the rehearsal on a copy and the soak on staging.

## Alternatives considered

- **Workers finish their runs with no limit on the drain.** After a few pushes several
  releases would run side by side, and every migration would have to work with all of them.
- **Stop and resume on every deploy, with no drain.** Simpler, but every deploy repeats the
  step in progress of every run, with its model calls.
- **A separate environment switch (blue and green).** More infrastructure for the same
  result at this size.

## Amendment, 2026-12-10: as built

Recorded at the end of the build, from [the build record](../tasks/074-scaling-robustness/verification.md) (flagged deviations and the
owner's rulings). The decisions above stand except where a point below says otherwise.

- **Drain detection (decision 2).** Every 10 s a worker looks in the workers' table for a
  live (heartbeat under 30 s old), not-draining worker of a higher release. When it finds one
  it stops claiming, marks its own row draining and keeps its task protection until the
  drain time ends; then it flags its runs for the deploy, each goes back to the queue at its
  step end, and protection lapses. If no newer release has been seen for 60 s (a rollback),
  it claims again. This was in the decision but built only at the end of the build.
- **Every deploy rolls every service, workers included** (owner ruling), because each image
  carries its release number. The plan's sentence that a deploy changing only the API drains
  no worker cannot hold.
- **The stop signal (decision 6).** A worker takes no new run, flags its runs, keeps its
  heartbeat and waits up to 90 s (the container is killed at 120 s) for each walk to reach
  its step end. A walk that does goes back to the queue whole (with resume off it ends
  `interrupted`). A run still inside a step after 90 s is given up: the worker removes its
  own row, another worker takes the run at once as a lost run, and that step and its model
  calls repeat (this counts toward ADR 0054's three resumes). Trace export gets 5 s more. Event
  streams end at once on a process-wide shutdown event; the server's graceful limit stays as
  the backstop.
- **The migration lock (decision 3)** is a session-level advisory lock taken in Alembic's
  set-up, not a transaction lock: each revision commits on its own, which would release a
  transaction lock between revisions. Which path a deploy takes is decided by a check run in
  a one-off task before anything changes: rolling, full stop, or first deploy (a database
  without the deploy state). The first deploy is refused unless worker mode is `in_process`,
  resume is off and automatic rollback is off.
- **Waiting for a deploy.** The script waits on each service's deployment and reads each
  task's own status, not ECS's "services stable", which never reports steady while an old
  worker drains.
