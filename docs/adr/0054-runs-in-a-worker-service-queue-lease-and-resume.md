# ADR 0054 — Runs execute in a worker service: the run's row as the queue, a lease, fencing and automatic resume

- **Status:** Accepted — 2026-12-09 (owner, task 074 plan gate).
- **Date:** 2026-12-09
- **Task:** [074-scaling-robustness](../tasks/074-scaling-robustness/contract.md) (contract draft 3 with the plan's
  amendments, and [plan](../tasks/074-scaling-robustness/plan.md) draft 3, both approved on 2026-12-09)
- **Builds on and amends:** [ADR 0025](0025-parked-pauses-boundary-continuation.md) decisions 3, 4 and 5 (the continuation
  request as an event; no resume without the user; context parity) ·
  [ADR 0024](0024-web-app-architecture.md) decision 6 and
  [ADR 0039](0039-options-scoping-longlist-option-searches-and-option-records.md) decision 13
  (one API process) · [ADR 0043](0043-queued-ingest-document-store-sql-retrieval-step-timeouts.md)
  (the step end as checkpoint; no workflow engine: both stand) ·
  [ADR 0045](0045-per-user-run-cap-task-quota-offboarding.md) decision 1 (stands).
- **Supersedes:** the one-writer-per-task assumption of [ADR 0001](0001-walking-skeleton-foundations.md)
  § 6, already retired for Options scoping by ADR 0039 decision 13, and that decision's "one
  backend process per environment" (see the as-built amendment).
- **Sister records of the same task:** ADRs 0054 (runs in a worker service), 0055 (deploys and
  scaling), 0056 (live updates across processes), 0057 (limits, retries and model quotas),
  0058 (alarms, metrics, tracing and environments).

Acronyms: ADR is an architecture decision record. API is the web server that answers the
browser. A walk is one execution of a chain of steps; a run is a walk that a user started; a
child walk is started by another walk and joined later.

## Context

About 40 people use production today; about 300 get access on 14 December 2026, and about
1,000 may next year. Studies of staging and production in December 2026 showed:

- A run executes in threads of the one API process. Every deploy and restart ends every run
  in progress, and an ended run cannot continue. Only a run paused at a check-in resumes.
- A new process marks every running walk as interrupted when it starts, with no check of who
  owns it. On 3 December this ended a five-option assessment on staging.
- The 11th run at once is refused. Eleven places in the code assume one process.
- A run carries about 30 values in memory from step to step. A step's work and its
  "completed" event commit in two transactions, so a death between them leaves finished work
  with no record.
- Every step holds one database connection, with an open transaction, through its model calls.

## Decisions

1. **Runs execute in workers, not in the API.** A worker is the same code and image as the
   API, started with another command. It serves no web request. A setting keeps the old shape
   (the worker loop inside the API process) for local work, tests and as a way back.
2. **The run's own row is the queue.** A start stores a run with the new status `queued`; a
   worker claims it. There is no second table and no message queue between the API and the
   workers. A unique rule allows one active run for each task. Every way a walk starts goes
   through this queue, follow-ons and continued runs included; the continuation request kept
   as an event, with its pass at start, is replaced (this amends ADR 0025 decision 3). A start
   that waits behind a run (a Theory of change check) is stored on that run and becomes a
   queued row when the run ends.
3. **The lease is the worker's heartbeat.** A worker renews its own row every few seconds on
   the database's clock. A run's lease is live while the worker that claimed it has a fresh
   heartbeat. Nothing updates a run's row between its claim and its end. A run and all its
   child walks share one lease.
4. **Fencing.** A run has a number that rises at every claim. The last statement of every
   write for the run checks that the writer still holds it with that number; if not, the write
   is refused and that worker stops the run. This is the only case in which a worker stops its
   own run. A worker that cannot reach the database stops nothing and starts no new model call.
5. **One transaction ends a step.** It writes the step's results, the attempt's status, the
   "completed" event and the run's stored state. That commit is the checkpoint of ADR 0043.
6. **State is stored at every step end.** The values that cannot be found again from rows are
   stored on the run's row, with a version. A resumed run has the same context as one that was
   never stopped, proven by a test at every step boundary of every capability (this extends
   ADR 0025 decision 5 from pauses to every boundary).
7. **A run that lost its worker resumes by itself** from its last finished step, at most three
   times; then it is marked interrupted as before. The resume is an event that the user sees.
   This amends ADR 0025 decision 4, which ruled out a resume without the user: the reason then
   was that a silent resume could go on with a context nobody had checked; decisions 5 and 6
   answer it. A pause, a check-in answer and a deploy stop do not count toward the three.
8. **Each step is safe to run again.** Its work is keyed by walk, step and slot, where a slot
   is the walk's n-th planned execution of that step; a rerun that a user asks for gets a new
   slot. An attempt that a resume closes has the status `cut`.
9. **One stop flag** with a reason (cancel or deploy) replaces the two special stops that
   existed. A run checks it between steps, at a join and before a claim. A user can cancel a run.
10. **No step holds a database connection while it waits** on a model, a search provider or
    the fetch queue: read short, work with no connection, write short.

## Consequences

- A deploy, a crash or a scale-down ends no run once resume is on. Until then a deploy still
  interrupts runs, as before.
- The schema gains columns on the run and step-attempt rows and a table of workers. It goes
  forward only: the release before this one cannot read a `queued` run.
- Event numbers stay "highest so far plus one" for each task. A database sequence was not
  taken, because it would let a higher number commit before a lower one, and the event stream
  depends on that order.
- A resumed step repeats its model calls, which costs money. Steps that save item by item
  repeat only the unsaved items.
- The per-person limit counts a person's waiting and running runs. A run that continues after
  a check-in is never refused by it (ADR 0045 decision 1 stands).

## Rollback

Three settings: worker mode `in_process` (the loop runs inside the API, with the queue and the
lease still on), resume off (a lost run is marked interrupted, as before), and notify off
(ADR 0056). An older image is never the way back after the first deploy.

## Alternatives considered

- **Protect the API process during a deploy and keep runs in it.** It needs every "one
  process" assumption fixed anyway, and still cannot outlast a 90-minute run in 120 seconds.
- **A message queue (SQS) between API and workers.** A start and its row could then disagree,
  and long runs need extra care with visibility timeouts. Rejected.
- **A workflow engine or AWS Step Functions.** The runner already is one, with checkpoints;
  it would be a rewrite. Rejected, as in ADR 0043.
- **A lease on each run's row.** A long step's own writes would block its renewal. Rejected
  at the plan review.
- **Rebuild state from rows and events.** The existing rebuild misses several values and fails
  for one capability. Storing is simpler to prove.

## Amendment, 2026-12-10: as built

Recorded at the end of the build, from [the build record](../tasks/074-scaling-robustness/verification.md) (flagged deviations and the
owner's rulings). The decisions above stand except where a point below says otherwise.

- **Where runs are walked today (decision 1).** Both environments still walk runs inside the
  API process (worker mode `in_process`); the worker service is held at zero until
  production's rollout turns it on.
- **The claim and the lease (decision 3).** The claim locks the run's row with `FOR NO KEY
  UPDATE ... SKIP LOCKED`, because a child row being written holds a key lock on its run that
  `FOR UPDATE` would wait for. Its lease test is a `NOT EXISTS` subquery on the workers'
  table: a join locked with the run would lock worker rows and stall their heartbeats. A
  worker takes a run whose lease ran out only after its own heartbeats have run unbroken for
  90 s, and it judges that rule again just before the claim commits, so a claim in flight
  when a database outage starts cannot land just after it (a hole the outage proof found). A
  cancel takes the task's row before the run's row. "Nothing updates a run's row between its
  claim and its end" holds for everyone but the walk itself: its step ends write the stored
  state on that row (decision 6), and a Theory of change check that waits behind a run is
  added to that run's queue payload (owner ruling). The deployment ceiling counts the runs
  whose worker has a live heartbeat, not the walks that are in fact running: while a
  worker's heartbeat has lapsed but its walks still work, others can start runs above the
  ceiling until that worker is judged lost (owner ruling; fencing still stops two writers).
- **Retries after a lost deadlock (decision 5).** A step's end write is tried again on a
  deadlock or a serialisation conflict (3 tries). Of the item-by-item writes, one (the Theory
  of change figures save) is tried again (3 tries); the other 21 are not, because their form
  cannot repeat its body, and the step-opening write has no retry. A lost deadlock there
  fails the step, and the step's own rerun repeats it (owner ruling; the rest is deferred).
  A parent that ends its tree and a child that ends a step at the same moment can deadlock
  for about a second; Postgres breaks it, the child's write loses and is tried again, and no
  run fails (owner ruling; a weaker lock mode on the task lock is deferred).
- **The stored state (decision 6).** Version 1 holds `slots`, `retries`, `outcomes`,
  `flags`, `completed`, `follow_on`, `agent`, `unattended`, `plan`, `joins`, `boundary` and
  `parked`. `boundary` is the after-step boundary still to run: a run taken over with one
  runs it first. The plan's id and version are stored because the run's own plan column is
  written once and an amendment mints a new plan; a paused walk goes on with the task's latest
  approved plan, because an answer can amend it. The child lists of a fan-out are read from
  that fan-out's record. The largest state measured was under 5 KB.
- **The resume limit and the setting (decision 7).** A run taken over more than three times
  ends `interrupted` with the reason `resume_limit`, shown to the person as
  `end_reason: resumes_exhausted`. Resume is a setting that is off in staging and production
  (the first deploy refuses otherwise) until the rollout turns it on. A run a deploy stops at
  its step end goes back to the queue whole and does not count toward the three; a run still
  inside a step when its worker must stop is given up with the process, and the next worker
  takes it as a lost run, so that step repeats and it **does** count.
- **Cancel (decision 9).** A cancel abandons the task's plan only for a walk that can pause.
  For a walk that never pauses (a longlist, a shortlist, an assessment, any Theory of change
  walk) the plan stays approved and the person can start again (owner ruling).
- **Session time limits** (not in the decisions): on Postgres connections, a connect limit of
  10 s, a lock wait of 60 s outside requests and 5 s inside a request (then the request
  answers 503 `busy`), and 10 minutes for a session idle inside a transaction.
- **Not tested:** a crash during a boundary's own writes (its steering events can then appear
  twice); a kill inside a step for steps other than acquire and screen. A child walk taken
  again gets a fresh start time, so its time limit starts over.
- **What this record supersedes and what it leaves (added at the build's end).** It
  supersedes [ADR 0001](0001-walking-skeleton-foundations.md) § 6's single writer for each
  task's event numbers, which [ADR 0039](0039-options-scoping-longlist-option-searches-and-option-records.md)
  decision 13 had already retired for Options scoping with a 32-try append retry and "one
  backend process per environment". Now many processes walk runs, and an event gets its
  number when its transaction commits: the commit takes the task's own lock last, numbers its
  events "highest so far plus one" and writes them. Two writers can no longer pick the same
  number, so the retry on a collision is gone. It does not supersede
  [ADR 0053](0053-options-scoping-overlapping-work-shared-cache-start-flags-without-pauses.md)
  decision 1 (the longlist that works while its searches run): that decision stays unbuilt.
  Its own amendment named the append race as what stopped it; that race is gone, so the
  decision can be reopened with a measurement on staging.
