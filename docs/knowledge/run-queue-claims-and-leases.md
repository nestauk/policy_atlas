---
type: Pitfall
title: The run queue's claim statement and the worker's lease, and the traps each one hides
description: "A worker's lease is its own heartbeat row, not the run, so a run a live worker abandons never times out: give it back by clearing claimed_by. The claim locks the run FOR NO KEY UPDATE (FOR UPDATE waits behind a child insert's foreign-key lock) and checks the worker table with NOT EXISTS (a locked join would lock worker rows and stall heartbeats). A rule about which runs may be claimed goes inside the claim statement, not in a guard before it. A timer loop must move its next-due time outside the branch it gates. A fresh worker waits its 90 s heartbeat streak before it takes a dead worker's runs. Two workers on one host share an id unless the container metadata address differs."
tags: [runtime, run-queue, worker, lease, postgres, locking, pitfall]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: backend/src/policy_atlas/runtime/worker.py
    title: "`_CLAIM`, `Worker.claim`, `may_claim_expired`, `_loop`, `_heartbeat_loop`"
  - resource: backend/src/policy_atlas/api/run_queue.py
    title: "`_hand_back`, `_interrupt_tree`"
  - resource: backend/src/policy_atlas/core/claims.py
    title: "`LIVE_WORKER`, `LIVE_RUNS_SQL`"
  - resource: backend/src/policy_atlas/worker.py
    title: "`host_worker_id`"
  - resource: backend/src/policy_atlas/api/settings.py
    title: "`worker_settings_from_env`: `LEASE_SECONDS` (60), `HEARTBEAT_SECONDS` (10), `CLAIM_SCAN_SECONDS` (15), `CLAIM_STREAK_SECONDS` (90)"
---

# How it works

The queue is the `capability_run` table. A run waits as `queued`; a worker takes it with one
statement (`runtime/worker.py`, `_CLAIM`) that sets `claimed_by` to the worker's id and adds
one to the run's `fence` (the number that makes any write by an older holder fail). The
worker's **lease** is its own row in the `worker` table: while that row's `heartbeat_at` is
younger than `LEASE_SECONDS`, no other worker touches its runs (`core/claims.py`,
`LIVE_WORKER`). One thread only writes the heartbeat; another checks drains and scans.

# Traps

- **A lease that belongs to the worker never runs out while the worker lives.** If a live
  worker gives up on a run (its end could not be written), the run stays `running` under that
  worker for as long as the worker keeps beating. So the worker gives the run back
  explicitly: `api/run_queue.py`, `_hand_back`, clears `claimed_by` (only while this claim
  still holds the run, by fence). The next claim then sees a running run with no live worker,
  and ends or resumes it by the usual rules. Each such claim counts one crash resume, and a run
  past `CRASH_RESUME_LIMIT` is not given back again, so an end write that fails every time is not
  tried in a loop; that run is taken over when the process stops.
- **`FOR UPDATE` on a parent row waits behind a child insert.** Inserting a row with a foreign
  key takes a `FOR KEY SHARE` lock on the row it points at. `FOR UPDATE` conflicts with that
  lock, so a claim using it waits while any child row of the run is being written.
  `FOR NO KEY UPDATE` does not conflict with `FOR KEY SHARE`, and still conflicts with
  `FOR SHARE` and with other updates. The claim uses `FOR NO KEY UPDATE OF r SKIP LOCKED`.
- **A join locked with the run locks the joined rows too.** A claim that joined `worker` and
  locked the result would lock worker rows, and their heartbeats would wait. The claim checks
  "no live worker holds this run" with a `NOT EXISTS` subquery instead, which locks nothing.
- **A guard before the claim statement holds back every kind of claim.** The day's token
  guard must stop only new starts. A check before the statement ("guard shut, claim nothing")
  would also stop runs going on after a check-in, runs handed back by a deploy and runs of a
  dead worker. The rule lives inside the statement instead: with `new_starts_ok` false, a
  `queued` run is still taken if it was claimed before or carries a `continuation`.
- **A timer loop must move its next-due time outside the branch it gates.** In the worker's
  `_loop`, the scan runs only when the heartbeat is good and the process runs walks, but
  `next_scan` is moved forward whenever it is due, branch taken or not. Moved only inside the
  branch, a process with the branch off (an API process in `service` mode, or a failing
  heartbeat) would find the scan always due and loop without waiting.
- **A fresh worker cannot take over at once.** A worker may take a run whose worker's lease
  ran out only after its own heartbeats have succeeded without a gap for
  `CLAIM_STREAK_SECONDS` (default 90; `may_claim_expired`). It is judged again just before the
  claim commits. So a worker started to replace a dead one takes the dead one's runs 90 s
  after its start at the earliest, plus up to one scan interval (15 s), not after the 60 s
  lease.
- **Two workers on one host share a worker id.** `host_worker_id` (`worker.py`) derives the id
  from `ECS_CONTAINER_METADATA_URI_V4`, set per container by ECS (Amazon's container service),
  else from the host name. Two worker processes on one laptop get the same id and so share one
  `worker` row, unless each gets its own value of that variable.

Related: [run-executor-capacity-counts-database-rows](run-executor-capacity-counts-database-rows.md),
[db-row-is-the-single-flight-authority](db-row-is-the-single-flight-authority.md),
[tenancy-predicates-in-sql](tenancy-predicates-in-sql.md) (a locked join locks every joined row).
