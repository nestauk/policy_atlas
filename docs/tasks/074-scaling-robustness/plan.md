# Plan: 074-scaling-robustness

> **Status:** draft 3, 2026-12-09. **Plan approved (before implementation): 2026-12-09 · the
> owner**, with the 21 contract changes of § 4 and the soak and date rule. It plans the build of
> [contract.md](contract.md) draft 3 (approved 9 December). The plan-stage adversarial review
> of draft 1 (a fresh Claude reader on the lead's model; Codex is at its spend cap) returned
> 31 findings, five of them blockers; draft 2 folded them in. A closing check of draft 2 found
> no blocker left and seven major defects in the new text; draft 3 fixes them (§ 14). The contract changes are applied in [contract.md](contract.md).

Ids (A1, B2, S6, OD16, …) and terms are the contract's. Two committed annexes belong to this
plan: [plan-annex-steps.md](plan-annex-steps.md) (every step, its cut points and keys; the
shared-file map; every place that starts a walk; the reuse table; the status sites, the
count queries, the call-site caps and the V2 removal steps) and the interface annex in
§ 2 below. Study reports in `research/` are background only; a builder does not need them.

## 1. Decisions fixed here (lead seam design)

A builder implements these and does not redesign them. A conflict with the code is a stop and
a message to the lead.

### Decision 1: the run's row is the queue (A1, A2, S1, S6)

`capability_run` gains, in the one migration (§ 3):

| Column | Use |
|---|---|
| status value `queued` | A walk that waits |
| `started_by`, `start_surface` | Who caused the start, and how (annex § 7) |
| `queue_payload` (JSON, with a version number) | What a claim needs and the row lacks: whether the watch agent is on; the pointer to a check-in decision; the walk's own `plan_id`; pending follow-ons (below) |
| `first_claimed_at` | Empty while `queued` |
| `claimed_by`, `fence` | Which worker holds the run, and the fencing number (Decision 2). Used on a run's row only |
| `crash_resumes` | Rises only when a claim follows a lease that ran out |
| `stop_reason` | Empty, `cancel` or `deploy` |
| `run_state` (JSON, with a version number) | Decision 4 |

- **One active run for each task:** a partial unique index over parentless walks in `queued`,
  `running` or `paused`.
- **A start that waits behind a run** exists in one case today: a Theory of change check
  (annex § 7). It is stored in the active run's `queue_payload` as a pending follow-on, with
  today's merge rule and each entry's user. The transaction that ends that run, in any way but
  a cancel, writes it as a `queued` row (the A7 pattern). The canvas's "Queued" state reads the
  payload. So no second parentless row ever exists.
- **Follow-ons** (A7) are written the same way: as a `queued` row in the transaction that ends
  the walk before. A follow-on is never refused by the limit for each person.
- **`queued` joins the active set** in the 16 places that list it by hand (the migration
  commit changes all of them; the list is annex § 11).
- A walk is built from its own `plan_id`, never from "the latest approved plan".
- The limit for each person counts the task owner's `queued` and `running` runs, as today's
  rule does for `running`. It is checked in the inserting transaction under a lock for that
  user (`pg_advisory_xact_lock`, the pattern of `api/chat_turns.py:226`).

### Decision 2: the lease is the worker's heartbeat; one fence for a run and its whole tree

**The lease lives on the worker's row, not on the run's.** Table `worker`: id, kind (`api`,
`worker`), `runs_walks` (true for a process that runs the worker loop in the current mode),
release number, `heartbeat_at`, `draining`. A worker updates its own `heartbeat_at` with the
database's `now()` every 10 s, on its own connection. A run's lease is live while the worker
named in its `claimed_by` has a heartbeat younger than the lease length (60 s; a setting).
No worker updates a run's row between its claim and its end, except the walk's own
`run_state` (owner ruling A4), so no writer ever waits behind a renewal.

**The tree.** A run and all its child walks share the run's `claimed_by` and `fence`. A child
row is written `queued`, with its parent's id, in the transaction that records the parent's
children, before any child is submitted. A child is started only by the worker that holds the
run, counts toward no cap, and checks the fence on the run's row (the root), never on its own.
A resumed run takes each child as it finds it: a terminal child is kept; any other child,
`queued` or left `running` by the dead worker, is restarted: option and item searches from
the start (they are one step), an option walk from its own last finished step. A child's
deadline counts from its stored start (C4). The in-memory `_abandoned` set becomes the stop
flag on the child's row.

**Claim.** One statement: `UPDATE capability_run SET claimed_by = :me, fence = fence + 1, … WHERE
id = (SELECT id … WHERE parent is null AND (status = 'queued' OR (status = 'running' AND its
worker's heartbeat is older than the lease)) ORDER BY continued first, then oldest FOR UPDATE
SKIP LOCKED LIMIT 1)`. Only parentless rows are claimed and only they count toward the
ceiling. Before the statement, the same transaction takes one fixed `pg_advisory_xact_lock`
and checks the deployment ceiling and the token guard (Decision 13).

**Lock order, everywhere:** the ceiling lock, then the task row, then the run row. Today's
code already takes the task row before run rows (`_finish_run`, `_open_capability_run`,
`claim_continuation`); this plan keeps that.

**Fencing.** The **last** statement of every write transaction of a walk, just before the
commit, is `SELECT 1 FROM capability_run WHERE id = :root AND claimed_by = :me AND fence = :f
FOR SHARE`. No row: the transaction rolls back and the worker stops that run. The lock is held
for milliseconds. A claim skips a row that is locked this way and takes it on its next scan.
`core/events.append` for a walk's events is always inside such a transaction. A worker runs
the same check before it sends fetch messages. For a step that runs again while fetches of the
first try are in flight, the fix is the annex's option without a new column (annex § 1,
ingest row): the rerun waits for or adopts the links already claimed, and sends no second
message.

**What a worker does when it cannot reach the database.** It stops nothing. A step-end write
waits and tries again for up to 15 minutes (a setting), then fails the step in the normal way.
A worker whose heartbeat has failed for longer than one lease starts no new model call until a
heartbeat succeeds (so a cut-off worker does not go on spending); calls in flight finish. When
the database answers again, the heartbeat is the first statement the worker sends.

**When a worker stops its own run.** In one case only: a fence check found no row.

**Who may claim a run whose lease ended.** A worker whose own heartbeat has succeeded every
10 s for the last 90 s without a miss, by its own monotonic clock. After an outage every owner
therefore renews first. A worker that has just started waits its first 90 s the same way.

**Timing against A5.** With a second live worker a lost run is claimed within about 75 s.
With one worker the replacement must start (about 60 to 90 s on Fargate) and wait 90 s: about
3 minutes. § 4 asks the owner to set A5's bound to 2 minutes with two or more workers and 4
minutes with one.

**Scans** for claimable runs every 15 s, and at once on a `run.queued` notice.

### Decision 3: one transaction ends a step (A8, D3, D6)

- One short transaction writes the step's results, the attempt's status, `component.completed`,
  `run_state` and the fence check. That commit is the checkpoint.
- The synthesise summary pass (the only work that runs after a step's commit today, annex § 5)
  becomes part of the step's slow work. Its results and its usage are written in the step-end
  transaction. A failure of the pass is swallowed as today and does not fail synthesise.
- `run.started`, `plan.compiled` and `component.started` move inside the step's error handling.
- **Step slots.** `runs` gains `component` and `slot`. A slot is the walk's n-th planned
  execution of one step; the counter is for each walk and step and is kept in `run_state`. It
  rises only in the step-end transaction. The slot of the step to run is the open attempt's
  slot if an attempt is open, else the stored counter plus one. So a death before the attempt
  row exists, and a death after the step-end commit but before the next attempt, both give the
  right slot. A second try after a failed attempt keeps the slot. A rerun that a user asks for
  at a check-in gets a new slot. Every skip-if-done check is keyed by walk, component and
  slot. Rows written before this task have no slot and never match a skip. No "one result for
  each walk" unique key is added.
- **A cut attempt.** A resume closes an attempt left open with status `cut` and the event
  `component.cut`. A `cut` attempt counts toward neither the retry cap nor the blocked set, and
  the state rebuild ignores it. The stream maps it to a new frame, `stage.restarted`, so the
  browser drops the stage's partial output (A11).
- The retry count of a step lives in memory today; it moves into `run_state`.

### Decision 4: which state is stored (A6)

`run_state` holds what cannot be found again from rows: the fields of today's pause snapshot,
the join flags, `follow_on`, the walk-level choices (agent on), the retry counts and the slot
counter. It holds no backend, sink, future or handle; a worker builds those at claim. The rest
is rebuilt by the existing `continuation_state.build`, which stays the one reader and now
reads `run_state` or, for a run paused before this task, the old snapshot. The first task of
Phase 6 is a table of every field carried between steps (about 30) marked stored, rebuilt from
rows, or built by the worker; the lead signs it before code.

`run_state` and `queue_payload` carry a version. A worker claims only a run whose versions it
knows. An empty version means a run paused before this task, with the old snapshot; every
worker knows it. `build` reads the plan from the row's `plan_id` for old and new runs alike.
A state version changes only with a migration marked not compatible, so that an automatic
rollback never leaves a run that no live worker can read.

The parity test compares, at every step boundary of every capability's stub chain, the state
of a run that was stopped there and claimed again with the state of a run that was not.

### Decision 5: short transactions, then rerun proofs (D3, A9)

For each step in annex § 1: first D3, then its A9 proof at its listed cut points. Rows written
before this task need no new key: a skip joins through `runs.capability_run_id` (which gets an
index) and the slot.

### Decision 6: limits (B6, C5, E6)

- **Model tiers:** `fast`, `mid`, `deep`, `embed` (the route file's tiers). Each has one
  deployment limit of calls in flight, a setting. Its code default is "no limit", which is
  today's behaviour for the about 20 fan-outs with no shared limit; production and staging
  values come from H4.
- **A worker's share** is the larger of ⌊limit ÷ live workers⌋ and the widest single call site
  of that tier. So one run alone on any worker runs at the width task 073 set. The true bound
  on calls in flight is therefore the larger of the limit and (widest call site × live
  workers). The settings check at start refuses a limit that is smaller than the widest call
  site × the largest worker count of the autoscaling rule, so in a valid configuration the
  bound is the limit, apart from one refresh interval after a worker joins.
- **Not divided by workers:** `INGEST_SLOTS` (a processor limit of one process) and the three
  walk pools (they bound one worker's threads and connections). C5's fairness applies to them
  inside a worker.
- **`FairLimiter`** lives in `runtime/walk_pool.py`: `refresh(live_workers)`, `slot(task_id)`,
  one queue for each task served in turn. `fan_out(calls, limiter)` is the one helper; it
  starts from the existing `_map_traced` (`theory_of_change/check/shared.py:381`) and
  `tracing.submit_with_context`. A fan-out holds threads only for calls that hold a slot
  (as built, a waiting child walk holds a thread of its own, which ends with the walk).
- A call keeps its slot while it waits out a throttle; that is the back-pressure.
- **A walk never holds a model slot while it waits on child walks.** A test enforces it.
- Pacers (E3): `_SharedPacer` (`search_live.py:336`) is extended to Overton and OpenAlex
  keyword search, at the deployment rate ÷ live workers; a 429 pauses the shared pacer.

### Decision 7: one retry layer (E1, E2)

`core/tracing.py` is the one layer: timeouts and connection errors, 3 attempts; throttles,
growing waits with full jitter for at least 90 s, inside the step's timeout (where a step's
timeout is shorter than 90 s the wait ends with it). A throttle that outlasts it raises
`Throttled`. In a fan-out a `Throttled` item fails that item in the way an item fails today.
The runner does not run a step again for `Throttled`. Calls made for a person who is waiting
(J1 jobs, chat) use a short budget of 20 s. `call_with_retry`, the per-item caps, and the
embedding and Crossref loops stop retrying transport errors themselves. One `Retry-After`
parser stays (`fetch_live.py:754`).

### Decision 8: notices, ticks and stream access (B2 to B4, S7)

- `core/events.append` issues `pg_notify` inside its transaction; the notice leaves at commit.
  Run-status notices also carry the task owner's user id, so the user stream needs no query.
- Each API process holds one `psycopg.AsyncConnection` outside the pool that listens. It pings
  every 10 s; on a failure it reconnects and wakes every stream to read the table once.
- **Ticks.** Each worker has one tick writer on its own connection. Every 0.5 s it writes all
  changed ticks in one upsert on `live_tick` (walk, kind, key) and sends the walks that
  changed in notices of at most 7,000 bytes each. The table keeps the growing lists a late browser gets today, and the
  section draft as one row; a stream sends only the new part of the text. A walk's rows go when
  it ends. The table is unlogged if Aurora supports that (proof P4); if not, it is a normal
  table.
- **Access.** A stream keeps the last access verdict in memory. It asks the database again
  when an "access changed" notice names its task or user, and on the slow timer (60 s as
  ruled on 11 December). Two triggers
  (on `task` and `app_user`, each `WHEN` the access columns differ) send that notice.
- The hub's timer thread for each flush becomes one scheduler.

### Decision 9: routes that waited on a model (J1, S4)

All are owner-only today. Shapes are in § 2.

- **Task Agent turn** (one route, three paths: gate, verb, planner): always 202. The record is
  the existing `task_agent_transcript` row, which gains the caller and the owning process.
- **PATCH plan** (only when a patch adds or rewords options): 202; the existing `plan.updated`
  frame carries the result.
- **Check-in free-text compile:** its result (the render and the confirm token) is for the
  caller only and lives in process memory today. It is stored; a frame carries ids only; an
  owner-only `GET` returns the render and token.
- **`POST /options`** and **the Theory of change upload:** the row is written first; a frame
  reports the design or the read.
- **The Theory of change review** leaves the walk executor and becomes a job; its two existing
  events map to one frame.
- **The shortlist note refresh** and **the missing-paper lookup** (found in the build): each
  is a job with its own frames; the note route answers 202, and the missing-paper route keeps
  201 with the record and a job id (owner rulings R1 and R3).
- **Jobs** run in the API process. A new small table, `model_job`, holds the kinds that have
  no row of their own (compile, plan patch, review): id, task, kind, status, caller, owning
  process, result, times. A process asked to stop finishes its jobs inside the stop time; a
  sweep marks as failed the jobs of a process whose heartbeat is gone, and the failure frame
  goes out. The API's scale-in waits 10 minutes after a scale-out and removes one process at a
  time.
- Chat turns already stream to the caller and stay as they are; only their thread use changes (J3).
- The Task Agent's turn lock for each task is in memory today (annex § 7); it becomes a
  transaction-level advisory lock on the task, with the compile cache and chat cancel (B5).

### Decision 10: deploys (A12 to A17)

- **Release number:** each image carries a number that only grows (the build's run number).
  Workers write it in `worker`.
- **How a worker learns to drain:** a worker stops claiming and marks itself draining when
  another row of `worker` has `runs_walks` true, a heartbeat under 30 s old, `draining` false
  and a higher release. (So a deploy that changes only the API drains no worker, and after a
  rollback the older workers claim again, because the newer ones are draining or gone.) It renews task protection while it holds runs,
  for at most the drain time (1,800 s production, 300 s staging); then it sets `stop_reason =
  deploy` on its runs, lets each end its step for up to 100 s, and exits. A run stopped this
  way goes back to `queued` with its state stored, and the flag is cleared at its next claim.
  If no higher live release is left (a rollback), a draining worker that still runs claims
  again after 60 s.
- **In worker mode `in_process`** the API process is the worker and deploys stop-then-start,
  as today. Its runs get the same stop at a step end. With resume on they are claimed again
  by the new process; with resume off they are marked interrupted, as on every deploy today.
- **Rolling deploy:** API 100% / 200%; workers with the deferred clean-up of old processes,
  set by a raw property override on `aws-cdk-lib` 2.261. A deploy that starts while workers of
  two releases are alive waits for the older to go.
- **Which path:** each migration file states `compatible_with_previous`. The script takes the
  rolling path only when every new migration says yes; the default is full stop.
- **Full stop:** a "no claims" row in a one-row table `deploy_state`; a one-off task sets
  `stop_reason = deploy` on all active runs and waits up to the drain time; both autoscaling
  ranges go to 0; the frontend is published; the migration runs under its own advisory lock
  (a blocking transaction lock with its own key); the services start; ranges are restored;
  "no claims" is cleared. The time budget (drain 30 minutes, migration, start) fits the
  workflow's 90 minutes; a longer migration is run by hand with the DevOps engineer.
- **Counts:** `desired_count` leaves the template; autoscaling owns them. Worker mode
  `in_process` is workers 0/0 and API 1/1.
- **Shutdown:** the server gets a graceful limit of 100 s, under the 120 s stop time, so the
  lifespan's shutdown code runs and traces are flushed (A17). A worker on the stop signal
  follows the drain rule above with whatever time is left.
- **Target group:** deregistration delay 60 s. Open streams on an old API process end with
  it; the client reconnects with its cursor (L4).
- A new small stack holds the migration's task definition, so it can run before the services
  change.
- The GitHub deploy role needs new rights (autoscaling, task protection reads, the one-off
  task); the DevOps engineer adds them.

### Decision 11: the load-test environment (OD17)

One config value, a name prefix, goes through the about 87 fixed names. Staging and production
templates stay byte-identical (a test). The copy has its own DNS zone, database and sign-in
pool; it shares staging's Omni space. Backend mode (`live` or `stub`) becomes a config value,
so the copy runs real runs first and is redeployed in stub mode for the steps. Its database is
seeded to production's row counts by a script before the steps. Removal deletes the whole
copy; the resources that CloudFormation retains (log groups, the database's final snapshot)
are listed in the removal script and deleted by it.

### Decision 12: scaling rules and the user stream (B7, S5)

- The API scales on CPU. Workers scale on one EMF metric, `RunsPerLiveWorker`.
- The user stream is `GET /me/events` (§ 2). An API process allows one user 10 open streams;
  the next gets 429 and the client falls back to a 60 s timer.

### Decision 13: tokens for the day (E9, E10)

The cap is for the whole AWS account, so the source is the account's own metric. The scheduled
function (K1) reads AWS's weighted-token metric every 5 minutes and writes one row, `token_day`
(day, tokens, read time). The claim reads that row under the ceiling lock: above the set share
of the cap, no new run is claimed, and a waiting run's reason says so. The day is the UTC day
until AWS says otherwise (the owner asks, with E8). The figure may be up to 10 minutes old; the
share is set with that in mind (start: 85%). **A stale figure opens the guard:** if the row is
more than 20 minutes old the guard lets runs through, `waiting_reason` is never `token_limit`,
and an alarm fires (on the function's errors and on the row's age). No row for today counts as
zero. Proof P9 also checks that the AWS metric exists and can be summed for a day. Per-call token metrics for G3 come from the
tracing wrapper, as EMF.

## 2. Interface annex (fixed before any lane starts)

**Run models.** `RunOut` and `LatestRun` gain: status `queued`; `first_claimed_at`;
`waiting_reason` (optional, computed when read: `no_worker`, `ceiling`, `token_limit`,
`deploy`). `started_at` keeps its meaning (S1).

**New or changed frames.** Names follow the existing rule (`noun.verb_past`). "Stored" frames
come from an event and carry `sequence`; "live" frames are ticks.

| Frame | Fields | Kind | From |
|---|---|---|---|
| `run.status` (exists) | status may be `queued` | stored | event `run.queued` |
| `run.resumed` | `capability_run_id`, `stage` | stored | event `run.resumed` |
| `stage.restarted` | `stage`, `capability_run_id` | stored | event `component.cut` |
| `agent_turn.completed` | `client_turn_id`, `turn_index`, `turn` | stored | a new event when the transcript row completes |
| `agent_turn.failed` | `client_turn_id`, `turn_index`, `code` | stored | same |
| `agent_turn.delta` | `client_turn_id`, `text` | live, sent only to the streams of the user who made the turn (as today, when the text goes to the caller alone) | planner text |
| `plan.patch_failed` | `job_id`, `code` | stored | `model_job` |
| `checkin.compiled` | `check_in_id`, `job_id` | stored | `model_job`; the render and token come from `GET …/check-ins/{id}/compile/{job_id}` (owner only) |
| `checkin.compile_failed` | `check_in_id`, `job_id`, `code` | stored | same |
| `option.designed` / `option.design_failed` | `option_id` (`code`) | stored | the option row |
| `toc.upload_read` / `toc.upload_failed` | `upload_id`, `answered`, `counts` (`code`) | stored | the upload row |
| `toc.review_changed` | `reviewing` | stored | the two existing review events |
| `replay.done` (an SSE comment line, not a frame) | — | — | sent once after the backlog; old clients ignore comments |

Every stored frame is visible to every reader of the task, as the same data is today through
its `GET`. The one caller-only result (the compile) is not in a frame.

**Routes.** The J1 routes of Decision 9 answer 202 with `{job_id}` (the agent turn: with its
`client_turn_id`). `POST …/runs/{run_id}/cancel` answers 202 with the run (S2). `GET
/me/events` sends, on connect, one `run.status` for each active run of the tasks the user
owns, then each change; fields `task_id`, `capability_run_id`, `capability`, `status`.

**Errors.** 503 `busy` with `Retry-After`; the API exposes `Retry-After` to the browser. 429
on a firewall block and on the stream cap.

**Generated files.** Only the lead runs `make openapi-sync`. The commit that changes a public
shape also carries the smallest frontend change that keeps the type check green; the lead
makes it, and the frontend lane builds on it.

## 3. The migration (one file, one owner: the lead lists, BACKEND writes)

All schema items land in one Alembic revision, written in Phase 2 and not edited after. A
later phase that finds a new need stops and asks the lead; an approved item goes in a second
revision.

- `capability_run`: the columns of Decision 1; status `queued` in the check rule; the partial
  unique index.
- `runs`: `component`, `slot`; status `cut` is allowed (the column has no check rule today);
  an index on `capability_run_id`.
- New tables: `worker`, `live_tick`, `model_job`, `token_day`, `deploy_state`.
- `task_agent_transcript`: caller, owning process.
- Two triggers for access notices.
- D9 indexes: the candidates are annex § 2 (20 tables). Phase 0 runs the query plans (P13);
  only those a plan justifies go in.
- **Data steps for the first deploy** (§ 9): in the same revision.

Not added: unique keys on `scoping_paper` (the fence and the slot skip cover it), a
`trace_id` column (the trace id is derived from the run's id).

## 4. What this plan asks of the owner

**Changes to the contract that need a ruling.** The lead's recommendation is "yes" to each.

| # | Contract | Change | Rubric row to change |
|---|---|---|---|
| 1 | J2 | Remove: already done (`backend/Dockerfile:63-68`) | J2 |
| 2 | Schema gate, § S6 | Add: two triggers; `runs.component`, `runs.slot`; tables `model_job`, `token_day`, `deploy_state`; two columns on `task_agent_transcript`; a new small stack for the migration task. Remove: `trace_id`, and `lease_until` on the run's row (the lease is the worker's heartbeat) | S6 |
| 3 | S1 | "Each start route keeps the code and body it has today" (only `POST /runs` answers 201 with `RunOut`) | S1 |
| 4 | S1 | The migration ends all but the newest of two active runs on one task as `interrupted` | S1 |
| 5 | S4, gate table | The new frames and routes of § 2; three J1 routes the contract did not name; the compile route's 202 changes meaning | S4 |
| 6 | S5 | The user stream also carries `capability`; cap of 10 streams for each user and process | S5 |
| 7 | A5 | Claimed again within 2 minutes with two or more workers, 4 minutes with one | A5 |
| 8 | A11, S5 | New frame `stage.restarted`; status `cut` for a step attempt | A11 |
| 9 | D10 | New text: "a failed or cut step leaves whole items or nothing" (today a failed step's partial writes commit) | D10 |
| 10 | E5 | The five call sites with no cap get one, from measured output with room; a site with fewer than 30 traced calls keeps its cap | E5 |
| 11 | E7 | The staging deployment calls Bedrock with its own role and no stored key, if proof P9 shows the path accepts it | E7 |
| 12 | E9, E10 | The day's tokens come from the account's AWS metric, read every 5 minutes | E9 |
| 13 | G6 | Adopt the Omni space that the owner began to set up on staging by hand in November (owner, 9 December); the build brings it under CDK where CloudFormation allows and records the rest as a hand action | — |
| 14 | K3 | Drop the image repository's lifecycle rule (it is CDK's shared repository) | K3 |
| 15 | B7 | The API scales on CPU | — |
| 16 | L3, L5 | 429 is the one 4xx answer that is retried, after `Retry-After`; a blocked permission request is treated as a network failure, because a browser cannot read it | L3, L5 |
| 17 | New | Fix the agent pane's error messages (`frontend/src/store/transcript.ts:214`) | new row |
| 18 | New (A14) | The client shows an unknown run status as "in progress"; a tab reloads when it sees a newer release | new row |
| 19 | OD12 | Commit group 1 (§ 10, steps 1 to 3) is reviewed and merged as its own pull request, ahead of the rest | — |
| 20 | Nesta rule | More actions by hand than the two named: Bedrock keys for developers, the alarm-address parameter, the test firewall rule of P11, the deploy role's rights, cost-tag activation, Omni sign-on | the Nesta row |
| 21 | H3, P2 | The load test cannot prove the fetch cap of 40 against the NAT (test documents come through the S3 endpoint) or provider throttles at load. The fetch cap stays 20 in this task unless a real-document test is added later | P2, H3 |

**Corrections of fact** (the lead applies them with the approval, with rubric rows B3 and S7
for the tick store): event names (`run.opened`
opens a walk); four steps append early, not three; four `Retry-After` parsers; C4 is already
met for the assessment's limit for each option; tracing goes into the fetch function's image;
the tick store keeps growing lists (S7); the table is `task_agent_transcript`; token use is
already stored for each finished step; OD3's risk note (about 58 to 70 connections on the new
class, inferred).

**A rule the owner is asked to set (soak and date).** After Phase 14, staging runs the new
shape with its real users for at least 48 hours before production's first code deploy.
Production's first code deploy does not go out in the 48 hours before 14 December or on the
day. If it is not ready by then, production runs today's code on 14 December with steps 1 to 3
of § 10 and its own Bedrock quota, and the code deploy follows.

**Approvals inside the build:** P8 (makes AWS resources in staging), P9 (test calls), the
design annex, H4's values, every AWS change, every step of group I.

## 5. Facts to prove at build open (Phase 0)

A "no" is a stop and a message to the lead. P8 to P12 need AWS sign-ins and do not hold up
Phases 1 to 9.

| # | Proof | Pass mark | Gates |
|---|---|---|---|
| P1 | The state-field table of Decision 4, and the stored size for each stub chain | Every field has a home; the state is under 256 KB | Phase 6 |
| P2 | A parent re-joins its children after it dies (raise after the fan-out of a 3-option stub assessment; join again with no handles) | No child runs twice to completion; no child is lost | Phase 5a |
| P3 | What a cut step leaves, for one step of each class | Matches the annex's cut points | Phase 5a |
| P4 | Cost of one notifying commit at 100 commits a second; `LISTEN` across a reconnect; an unlogged table | Under 5% added commit time locally; repeated on the load-test copy in Phase 14 | Phase 8 |
| P5 | The frontend accepts appended section text after a reconnect | No duplicate text | Phase 8 |
| P6 | Stream readers and the frontend with `component.completed` inside the step transaction and interleaved events | Stages render as today | Phase 1 |
| P7 | Counts in staging and production of: running, paused, child walks; queued checks; unclaimed continuation requests; assessment intents not opened; tasks with two active runs (the queries are annex § 12; a person runs them) | Numbers recorded | § 9 |
| P8 | AWS: task protection on a worker in a deploy and a scale-down, also with one worker; rollback with the deferred clean-up; a deploy past 3 hours; no pinned count. Five probes on a throwaway service with a sleep container in its own cluster | A yes or no for each | Phase 10; a "no" reopens OD16 |
| P9 | The staging account calls each model; the data retention setting; role credentials on the OpenAI-format path | Calls answer | E4, § 4 item 11 |
| P10 | The state of the Omni space that the owner began on staging (what exists, what CDK can adopt) | A list | G6 |
| P11 | What a firewall block does in a browser today (a rule set low for one test address on staging) | Behaviour recorded | L5 |
| P12 | The lease in an outage: an engine whose connections raise for 3 minutes (clock injected) | No run stops; no resume; step-end writes land after | Phase 3 |
| P20 | Fencing under load: 48 threads, each a short fenced transaction in a loop, with a claim scan and a heartbeat running | No heartbeat or claim waits more than 2 s; no deadlock; a cancel against a run that is finishing succeeds | Phase 3 |
| P13 | Query plans for the D9 pages and the candidate indexes on a copy with data of production's size | A list of justified indexes | Phase 2 |
| P14 | The migration, with § 9's data steps, on a restored copy of staging's database | Up and down run; counts match P7 | Phase 2 |
| P15 | The limiter with a parent that waits on children | No deadlock at a limit of 1 | Phase 7 |
| P16 | Server shutdown with open streams and a graceful limit | Shutdown code runs inside 120 s | Phase 10 |
| P17 | Whether Langfuse and the tracing library share one tracer | Spans go where intended | Phase 11 |
| P18 | The font files: `woff2` exists or may be made | Yes or no | L10 |
| P19 | A throttle in the middle of a streamed answer | Behaviour recorded | Decision 7 |

**Baselines, taken on today's code before any change** (for the rubric's "Measured changes"):
requests in 5 minutes for each tab on staging; peak connections and wall time of one real run
of each capability; query counts of the D9 pages.

## 6. Phases

### Phase map

```
0  baseline, proofs, baselines
1  foundations (no schema)            lead: interface annex is § 2; migration list is § 3
2  the migration
3  queue, lease, fencing (in-process worker)
4  follow-ons, stop flag, cancel
5a the common step frame and shared steps (one agent)
5b three lanes: Evidence search, Options scoping, Theory of change
6  stored state, resume, children
7  limiter, pacers, caps
        beside 4 to 7, after 3:   8  notices, ticks, streams, jobs (lane API)
        beside, after 2:          9  the browser (lane FRONTEND; design annex first)
        beside, from 0:          10  infrastructure and deploy (lane INFRA)
        beside, after 5b:        11  metrics, log lines, tracing, runbooks
        beside, after 3:         12  load-test tooling
13 join, simplify, exit gate
14 staging: rehearsal of the first deploy, load test, real runs, soak
   → review conversation → production rollout (§ 10)
Group I (the V2 removal) runs beside all of this, by a person (§ 11).
```

At most five agents work at once (5b's three lanes, plus two of the side lanes). Each has its
own worktree and test database. No more than two full `make verify` runs go at the same time.

### File ownership

| Lane | Owns |
|---|---|
| BACKEND (1 to 7) | `runtime/`, `core/events.py`, `core/tracing.py`, `core/schema.py`, the migration, capability step files (by the lane lists of annex § 3), `api/continuation.py`, start routes, `api/settings.py`, `api/deps.py`, `runtime/walk_pool.py` |
| API (8) | `api/routers/sse.py`, `conversations.py`, `task_agent.py`, `check_ins.py`, `longlist.py` and `toc.py` routes, the listener, the tick store's reader |
| FRONTEND (9) | `frontend/` except generated files |
| INFRA (10) | `infra/`, `scripts/deploy.sh`, deploy workflows, `backend/Dockerfile`, `infra/DEPLOYMENT.md`, the worker's entry point file |
| OBSERVE (11) | the metrics module (none exists), the logging set-up, `docs/runbooks/` |
| LOAD (12) | stub backends, `scripts/` load files |
| **lead** | generated OpenAPI and types, the mock layer's new frames, `api/app.py` wiring, specs, `verification.md` |

Shared files, in the order they are touched: `core/events.py` (BACKEND adds the notice call in
Phase 1, so API never edits it); `core/liveness.py` (BACKEND adds the tick writer in Phase 3;
API changes the reader side in Phase 8); `api/app.py` (each lane hands its wiring to the lead);
metric calls inside runner, limiter and tracing are added by BACKEND at the hooks that OBSERVE
defines in Phase 1 (an empty metrics interface lands first). The infra test that pins the
API's environment names is updated by INFRA from the settings list that BACKEND hands over at
the end of Phase 1.

### Phase 0: baseline, proofs, baselines. `lead`; `builder` for P1 to P6, P12 to P19

`make verify` on the branch. The proofs and baselines of § 5. **Done when** each proof that
gates a phase has its answer in `verification.md` before that phase starts.

### Phase 1: foundations with no schema change. `deep-reasoner`

- Decision 3's order of writes for the step end (without `slot` and `run_state`, which need
  Phase 2); D6 (random wait between append retries; a retry around `run.finished`; failed
  appends inside the step's handling); the notice call in `append` behind the notify setting.
- `build_runtime(settings)`, used by the API lifespan now and by the worker later; backends
  built once (reuse `runner_backends_for`, `api/deps.py:264`).
- P1: every limit read from one object built from `Settings`; defaults are today's values.
- Decision 7. An empty metrics interface.
- **Done when:** tests for D6, E1, E2, P1 and S8 pass; a test shows the stream's stages are
  unchanged for a normal run (P6). **Gate: full `make verify`.**

### Phase 2: the migration. `deep-reasoner` from § 3; `lead` runs `make openapi-sync` and makes the smallest frontend change

- **Done when:** the revision runs up and down on the restored copy (P14); the unique-rule
  test passes; `make verify` is green with the regenerated types. **Gate: full `make verify`.**

### Phase 3: queue, lease, fencing, in-process worker. `deep-reasoner`

- Every surface of annex § 7 stores a `queued` row (20 rows; the two not re-read are traced
  first). The worker loop in in-process mode (reuse `_claim_and_execute`, `api/app.py:657`,
  and `claim_continuation`, `api/continuation.py:428`, as the claim's shape). The in-memory
  fence, the reservations, the startup sweep and the continuation pass go.
- Decision 2 for a run; the `worker` table; B9; C1 to C3; the 16 status sites; A18's worker
  mode and resume settings (resume itself is Phase 6; until then a lost run is marked
  interrupted, which is "resume off").
- **Done when:** tests for A1, A2, A4, B1, B9, C1 to C3, S1, S6 and A3's paths that exist so
  far pass. **Gate: full `make verify`.**

### Phase 4: follow-ons, the stop flag, cancel. `deep-reasoner`

- A7, the waiting check of Decision 1, A15 with the two existing stops built on it, S2, C2.
- **Done when:** tests for A7, A15, S2 and C2 pass. **Gate: full `make verify`** (it changes
  the runner loop and adds a public route).

### Phase 5a: the common step frame. One `deep-reasoner`; `lead` reviews the design

- The files of annex § 3 (a), except the migration file, `core/events.py` and
  `continuation_state.py`, which this plan gives to Phases 2, 1 and 6. `model_calls.py` and
  `synthesis_tools.py` are changed here and nowhere else. In scope: the runner's step frame, `harness.py`, the shared Evidence
  search steps, the joins in `option_search.py` and `assessment.py` (C4 for the three open
  joins; children as `queued` rows; the tree rule of Decision 2), `model_calls.py`,
  `synthesis_tools.py`, the summary pass, step slots and `cut`.
- D3 and A9 for the shared steps. The D3 pool test and the cut-and-rerun test as fixtures that
  the lanes reuse.
- **Done when:** D3, A9, D10 and C4 tests pass for the shared steps and for Evidence search
  end to end. **Gate: full `make verify`.**

### Phase 5b: three lanes. Three `deep-reasoner`

- Each lane: D3, D4, then A9 for its own steps, with the file list of annex § 3 (b). No lane
  edits a file of 5a; a need there is a message to the lead.
- Also here, by the owner of the file: D5 (BACKEND, in the write helper), D9 and D11 (a fourth
  small brief: the read models, `routers/tasks.py`, the archive route, `chat_turns.py`).
- **Done when:** the D3 and A9 tests pass for every row of annex § 1. **Gate: each lane runs
  full `make verify` before it hands back; one more at the join.**

### Phase 6: stored state, resume. `lead` signs the field table; `deep-reasoner` implements

- Decision 4; A5, A6, A8, A10, A11; the resumed run restarts its children; D7's
  idle-in-transaction timeout.
- **Done when:** tests for A5, A6, A8, A10, A11 and D7 pass. **Gate: full `make verify`.**

### Phase 7: limiter, pacers, caps. `deep-reasoner`; `lead` sets the caps

- Decision 6 across the call sites; E3; E6; the nested-wait test.
- E5: a `builder` reads the largest output for each site from Langfuse, with the key in the
  main folder's backend env file, loaded by `uv run --env-file` and never printed. One Langfuse
  instance holds production, staging and development traces (owner, 9 December); the builder
  filters by environment to staging and production, and to runs made after task 073; the list of sites and today's caps is annex § 13. The lead sets each cap.
- Decision 13 (the `token_day` reader and the guard in the claim).
- A check that one stub run alone is no slower than at the Phase 0 baseline.
- **Done when:** tests for B6, C5, E3, E5, E6, E9 and E10 pass. **Gate: full `make verify`**
  (about 40 call sites and the pacers).

### Phase 8: notices, ticks, streams, jobs. `deep-reasoner` (lane API)

- Decision 8, B5 (the compile cache and chat cancel through stored rows), J3, the user stream,
  Decision 9 with § 2's frames, the end-of-replay comment, the `toc.review_changed` frame,
  compression (L8), the cross-origin cache time and exposed headers (L6), S3, A18's notify
  setting.
- **Done when:** tests for B2 to B5, J1, J3, S3 to S5, S7, L6, L8 and A3's tick path pass.
  **Gate: full `make verify`.**

### Phase 9: the browser. `lead` writes the design annex; `frontend-designer` builds

- The lead writes `design-annex.md` (16 states: where each shows and its copy). The owner sees
  it before the states are built. Polish rounds: one at the end of the build and one at the
  end of the review.
- Order: the stream client (L4, `Retry-After`); one error helper that keeps the status, then
  the read policy (L3); invalidation by stage, using the end-of-replay comment (L2); the 22
  timers (L1); the user stream; the new states with the reducer fix for `queued` and the tab
  fixes (L9, § 4 items 17 and 18); the J1 routes on the client; loading (L10); L7.
- It builds against the mock layer; the lead adds § 2's frames to the mock first, so both
  lanes work from one shape.
- **Done when:** the frontend tests of group L pass. Gate: `make frontend-verify-fast` for
  each commit; full `make verify` at the phase end.

### Phase 10: infrastructure and deploy. `deep-reasoner` (lane INFRA)

- **Commit group 1:** tags, the S3 endpoint, the engine pin, log retention, the alarm topic
  (address from Parameter Store) with the three existing alarms on it, budgets and anomaly
  detection, the writer class with its parameter group and log export, pool sizes (below),
  Bedrock identities for staging, the name prefix.
- **Commit group 2:** the worker service (the ops service's pattern; entry point
  `python -m policy_atlas.worker`) with the app side of A12 and A17 (drain timer, protection
  calls, shutdown), autoscaling, Decision 10 in the stacks and the script, G2's alarms with
  provisional thresholds, the dashboard, the scheduled function (K1, Decision 13), the
  firewall's block answer, tracing and Omni on staging.
- The infra tests that pin today's shape change with it (the ones that pick a service by
  position included).
- **Pools (D2, B10).** The safe count for the new class is taken as 60 until H4 measures it.
  Start values: API 8 + 4 for each process; worker 10 + 5; ops 3 + 2; the fetch function 20
  copies. Two API processes, two workers, ops and the fetch function: 24 + 30 + 5 + 20 = 79.
  That is over 60, so until H4 the fetch function's cap in the load-test copy is 20 and
  workers hold at most one. H4 sets production's values; if 30 runs do not fit, the owner
  rules (a larger class or a proxy).
- **Sizes (OD6):** worker 2 vCPU / 8 GiB as the API today; API 1 vCPU / 2 GiB once it runs no
  walk. Staging's limits: half of production's for each setting, never under the widest call
  site.
- **Done when:** `make verify` is green; `cdk diff` for staging is in `verification.md`
  (production's is run by a person at rollout).

### Phase 11: metrics, log lines, tracing, runbooks. `deep-reasoner`; `lead` reviews the runbooks

- G3, G5, G6 in the app (a root span for a run; prompt text on model-call spans only), G7's
  parity list, G9's metrics. One runbook for each alarm. A table that maps each signal to one
  of the five on-call questions.
- **Done when:** the G3 and G5 tests pass. **Gate: full `make verify`** (new dependencies, a
  span in the runner).

### Phase 12: load-test tooling. `deep-reasoner`

- H1 (delays and token counts drawn from real runs made in Phase 0's baselines, after task
  073), H2 (the script; test users in the copy's own sign-in pool, made by a script with the
  limit lifted through the existing per-person override), the seeding script, the removal
  script.
- **Done when:** the H1 test passes and the script runs against a local stack.
  **Gate: full `make verify`** (it changes the stub backends that runner tests use).

### Phase 13: join, simplify, exit. `lead`

- Join. `/simplify`. Check that each accepted spec item landed with its code (the lead writes
  each spec change into the commit of the phase that makes it true, and `infra/DEPLOYMENT.md`
  with Phase 10). **Gate: full `make verify`.** `docs/deferred.md` is for the review
  conversation. If the build changes a decision, the lead amends the ADR that holds it (0054
  to 0058) in the same commit.

### Phase 14: staging. `lead`, with the owner at each step that changes AWS

§ 8 and § 9. **Done when** every row of the evidence list in § 12 is in `verification.md`.

**Hand-over.** The lead keeps a progress log at the top of `verification.md`: phase, commit,
gate result, open questions. A fresh conversation can go on from it.

## 7. Gates and tests

| Boundary | Check |
|---|---|
| Build open; end of 1, 2, 3, 4, 5a, each 5b lane, join of 5b, 6, 7, 8, 9, 10, 11, 12; exit | Full `make verify` |
| Each frontend commit | `make frontend-verify-fast` |
| Commits inside a phase | `make verify-fast` |

The gate runs, its output is read, and then the commit is made, as two separate steps.

**How the hard cases run inside `make verify`:**

- **Leases are driven by hand, with no real time.** Heartbeat, scan and claim are plain calls
  with no timer thread in tests. A test ends a lease by setting the worker's `heartbeat_at` in
  the past, and moves the contact window with an injected clock. No test waits on a lease, so
  the test command does not change. Real-time behaviour is checked in Phase 14 (the killed
  worker and the database restart).
- **A dead worker** is simulated: the worker object is told to stop renewing and its threads
  are joined before the test ends; a second worker object in the same process, with its own
  engine, claims. `tests/runtime/test_concurrent_walks.py` is the model.
- **An outage** is an engine wrapper whose connections raise for a set time.
- **Notices** need a commit, so those tests use their own committed connection and clean up
  their rows, not the rolled-back fixture.
- **Real subprocesses** are used for four tests only: two API processes on one database for
  the start fence, a tick across processes, a cancel across processes, and the access notice.
  They start once for the module.
- **A kill at every step boundary** is the simulated stop, for each stub chain; one
  subprocess test with a real kill runs for Evidence search only.

## 8. Live check runbook (Phase 14)

1. Build the load-test copy from today's `dev` (the release before this task). Create a
   paused run, a waiting Theory of change check and a running run. Upgrade it with the first
   deploy of § 9. Check each against § 9's table. This is the rehearsal.
2. Seed the copy to production's row counts.
3. Real runs: two or three Evidence searches, one Options scoping task, one Theory of change
   check; force one resume in each. Record weighted tokens, wall times and the reports.
4. Redeploy the copy in stub mode. One worker at 5, 10, 15, 20 and 30 runs, each until steady
   or a stop rule. Then 30 runs with autoscaling on.
5. At 20 runs, one at a time: a rolling deploy; a full-stop deploy; a killed worker; a
   scale-down; a database restart; faults on.
6. Two five-option assessments at once.
7. Repeat P4's notice cost on the copy.
8. The browser session for each tab (L11), against staging.
9. Read the results file back; write the table; propose settings to the owner (H4).
10. Remove the copy.
11. Staging's own first deploy, then the soak with real users (§ 4).

**What this test cannot prove:** provider throttles and quotas at load (five or six real runs
do not reach them); the fetch cap of 40 against the NAT; production's 30-minute drain (the
copy uses 5); real users' timing. Memory for each connection is closer to production with the
seeded data but is still a stub load.

Spend: up to 100 USD of real model calls. Wall time: one to two days, with one repeat of the
stub steps allowed for.

## 9. The first deploy

The release before this task cannot read the new shape, so this deploy is a full stop, and it
cannot use Decision 10's flag. Order:

1. Announce it, and ask users to reload their open tabs afterwards: a tab that stays open
   keeps the old code. Stop the API and ops services (as today's script does). While the API
   is down the new frontend shows its "cannot reach the service" state (a 17th state for the
   design annex).
2. Publish the new frontend first. The old bundle crashes on a run with status `queued`
   (`frontend/src/views/lifecycle.ts:63-76`); the new one does not, and reloads itself on
   later deploys (§ 4 item 18).
3. Run the migration, then a one-off take-over command (`python -m policy_atlas.ops.takeover`).
   The command is Python, so it can use today's merge rule for waiting checks; it is safe to
   run twice. Rows it queues get a `queue_payload` from stored facts: the user is the task's
   owner, the plan is the row's `plan_id`, and the watch agent is on (as for every continued
   walk today). What each step does:

| Data in the old shape | What the migration does |
|---|---|
| Walks `running`, parents and children | Marked `interrupted` with the event, as every deploy does today. (Deploys go on doing this until resume is turned on, rollout step 5.) |
| Walks that a check-in answer moved from `paused` to `running` and that made no progress | Become `queued`, as today's start-up pass would run them again. |
| Walks `paused` | Stay `paused`. Their old snapshot stays; `continuation_state.build` reads it. When the user answers, the run becomes `queued` and is claimed. |
| Theory of change checks queued as events | Each task's waiting checks, merged by today's rule, become one `queued` row, or a pending follow-on if a run of that task is paused. |
| Check-in answers that nobody picked up | Their paused runs become `queued`. |
| Assessment intents minted and not opened | Left; the next assessment start ends them, as today. |
| Chat and agent turns in `pending` | Left; they expire in 10 minutes, as today. |
| Tasks with two active runs | All but the newest end as `interrupted` (§ 4 item 4). |

4. Start the new release with worker mode `in_process`, resume off. Automatic rollback is off
   for this deploy.
5. Check: one new run, one paused run continued, the counts of step 3 against P7's.

There is no older image to go back to after step 3. The way back is A18's settings and a fix
forward. The rehearsal (§ 8 step 1) runs this once before staging, and staging runs it before
production.

## 10. Production rollout and the way back

The owner runs or approves each step.

| # | Change | Way back |
|---|---|---|
| 1 | Tags, S3 endpoint, engine pin, log retention | Revert and deploy |
| 2 | Alarm topic, budgets, anomaly detection (the alarms email the owner from this day) | Revert |
| 3 | Writer class, parameter group, log export, in a quiet hour | The class back; another restart |
| 4 | The first code deploy (§ 9), with the frontend, the firewall's block answer and G2's alarms at provisional thresholds | **Only A18's settings (notify off; worker mode and resume are already at their safe values) and a fix forward.** A fault in the queue, the step frame, the limiter, the retry layer, the J1 routes or the frontend is fixed by a new release. The soak of § 4 is the guard. |
| 5 | Automatic rollback on; resume on | Resume off |
| 6 | The worker service and autoscaling, with H4's values | Worker mode `in_process` |
| 7 | The name prefix reaches production as a no-change (the template is byte-identical) | — |

Steps 1 to 3 are commit group 1 and, if the owner agrees (§ 4 item 19), their own pull
request. Staging's move to its own Bedrock account is a staging change; it frees production's
quota the day it lands.

## 11. Group I (the V2 removal)

A person runs the steps of annex § 14, each with its read-only check before and after, and
records each in `verification.md`.

## 12. Coverage: every need, its phase and its check

| Needs | Phase | Check |
|---|---|---|
| A1, A2, A4 | 3 | tests; A4 also in § 8 step 5 |
| A3 | 3 (run rows, events, fetch sends), 5a (children, item saves), 8 (ticks) | one test for each path |
| A5, A6, A8, A10, A11 | 6 | tests; § 8 steps 3 and 5 |
| A7, A15 | 4 | tests |
| A9 | 5a, 5b | the annex's table with a test for each cut point |
| A12, A17 | 10 (app side and stacks) | tests for the drain rule; § 8 step 5; staging |
| A13 | 10 | a test of the migration lock; staging full stop |
| A14 | § 9 | § 8 step 1; `verification.md` |
| A16 | 10 | P8; staging |
| A18 | 3 (worker mode, resume), 8 (notify) | a test for each setting; staging rehearsal |
| B1, B9 | 3 | tests (B1 with two processes) |
| B2, B3, B4, B5 | 8 | tests |
| B6 | 7 | tests |
| B7, B8 | 10 | tests for the claim-stop and protection calls; § 8 steps 4 and 5 |
| B10 | 10, 14 | § 8 step 4 |
| C1, C2, C3 | 3, 4 | tests |
| C4 | 5a | tests |
| C5 | 7 | tests; § 8 step 6 |
| C6 | 3 (the group id on the message) | test |
| C7 | 9, 14 | § 8 step 8 |
| D1, D8 | 10 | § 8; staging |
| D2 | 8 (the 503), 10 (pools) | test; § 8 |
| D3, D4, D10 | 5a, 5b | tests |
| D5, D9, D11 | 5b | tests; query plans |
| D6 | 1 | tests; § 8 |
| D7 | 6 | test |
| E1, E2 | 1 | tests |
| E3, E5, E6, E9, E10 | 7 | tests; § 8 step 3 for E5 |
| E4, E7 | 10, P9 | staging; one day's calls by identity (spend by identity needs cost tags turned on by the management account, days before) |
| E8 | the owner | the answers recorded |
| P1 | 1 | tests |
| P2 | 14 | H4 |
| G1, G2, G4, G8 | 10 | `cdk diff`; a test alarm in each environment |
| G3, G5, G7, G9 | 11 | tests; the mapping table; G9's numbers after H4 |
| G6 | 10, 11 | staging |
| H0 to H6 | 0, 12, 14 | § 5, § 8 |
| I1 to I6 | § 11 | the checklist |
| J1, J3 | 8, 9 | tests |
| K1, K2 | 10 | staging; `cdk diff` |
| L1 to L4, L7, L9, L10 | 9 | frontend tests |
| L5 | 10 (the answer), 9 (the client), P11 | staging |
| L6, L8 | 8 | tests |
| L11 | 14 | the recorded sessions |
| S1 to S8 | 2, 3, 4, 8 | the rubric's interface rows; "the release before ignores what it does not know" is tested against event and response fixtures saved from today's `dev` in Phase 0 |
| Specs SC1 to SC10 | with the phase that makes each true | the rubric's row |
| ADRs 0054 to 0058 | design step 4, written when this plan was approved | the rubric's row |

## 13. Risks

| Risk | Effect | Answer |
|---|---|---|
| Resume goes on with wrong state | Wrong results that look right | Decision 4's signed field table; parity at every boundary; resume is a setting and goes on in production after the code has run without it |
| The first deploy | No image to go back to | § 9; rehearsed on the copy, then staging, then production |
| The database holds fewer connections than 30 runs need | The 30-run step fails | D3 first; small pools; H4 measures; the owner rules |
| Task protection fails with one worker | A deploy could cut a run | P8 first; the drain's stop-and-resume covers it |
| Notices cost too much | Slower event writes | P4, then again on the copy; the notify setting |
| The limiter slows one run alone | Task 073's gains are lost | The share rule; the Phase 7 check against the baseline |
| The lead is the serial path | The build stalls | The interface annex, the migration list and the step annex are fixed here; the progress log lets a fresh conversation go on |
| AWS says no to a higher daily cap | Runs wait at the guard on a busy day | E10; the owner rules before the other capabilities go on |
| The date | The code deploy is not in production on 14 December | § 4's rule; steps 1 to 3 and staging's own Bedrock account stand alone |

## 14. Plan review: findings and what was done

A fresh reader reviewed draft 1 on 9 December (31 findings; the record is in `research/`).

| # | Finding | Done |
|---|---|---|
| 1 | The first deploy had no procedure | § 9; § 8 step 1; P7, P14 |
| 2 | The lease rules contradicted each other in an outage | Decision 2 in full; P12 |
| 3 | Public shapes were not fixed; generated files had no owner | § 2; the lead owns generated files |
| 4 | A waiting check broke the unique index | Decision 1 |
| 5 | Phase 5's lanes shared files; keys were unnamed; one migration, three editors | Phase 5a; annex §§ 1 to 3; § 3 |
| 6 | Child walks had no lease rule | Decision 2, the tree |
| 7 | The summary pass and the cut attempt | Decision 3 |
| 8 | Stored state: wrong reading of the study; no version | Decision 4 |
| 9 | E9 and E10 had no design | Decision 13 |
| 10 | Needs with no phase; owed values | § 12; Phase 10's pools and sizes; Decisions 11, 12 |
| 11 | The gate map missed mandatory classes | § 7 |
| 12 | No test design for the hard cases | § 7 |
| 13 | Decision 8 left costly parts open | Decision 8 |
| 14 | Decision 10 missed rules | Decision 10; the two precedents corrected (a transaction lock, `api/chat_turns.py:226`) |
| 15 | Decision 6 was not buildable | Decision 6; P15 |
| 16 | A new table where one exists; who sees a result | Decision 9; § 2 |
| 17 | The load test proved less than claimed | § 8; § 4 item 21 |
| 18 | The way back was thinner than shown | § 10; § 4's soak rule |
| 19 | Material changes filed as corrections | § 4 |
| 20 | The lead as serial path; file collisions | § 6 file ownership; the cap on agents; the progress log |
| 21 | Phase 0 gating and missing proofs | § 5 |
| 22 | Not a self-sufficient handoff | The step annex is committed; scratch files copied; § 2 |
| 23–31 | Nine minor findings | In place: Decision 7's cases; Decision 11; Decision 12's cap; the per-user lock; spec changes with their code; `deferred.md` at review; done-whens; the reuse table (annex § 8). Not taken from 31: the helper in place of triggers (triggers catch the ops service too; the owner rules in § 4 item 2). |

A closing check of draft 2 (a second fresh reader, 9 December) judged 15 of the 22 blockers
and majors closed and 7 partly closed, found no new blocker, and found seven major defects in
draft 2's new text. Draft 3 answers them:

| # | Defect in draft 2 | Done |
|---|---|---|
| N1, N3 | The clock rule stopped every run after an outage; the fence lock, taken first, blocked the run's own renewal for a long step | The lease moved to the worker's heartbeat; the fence check is the last statement; a worker stops a run only on a failed fence check (Decision 2); P20 |
| N2 | The task row was not in the lock order | Decision 2 |
| N4 | The drain rule was undefined for an API-only deploy, the in-process mode and a rollback | Decision 10 |
| N5 | The token guard on a stale figure | Decision 13 |
| N6, N7 | The first deploy left the payload, claimed runs with no progress, old versions and open tabs to guess | § 9; Decision 4 |
| N8 | Lease tests on real time would flake | § 7 |
| N9 | The share rule made the limit not a limit | Decision 6 |
| N10, N11 | Smaller seams; a frame name; planner text to all readers | Decisions 2, 3, 8, 9; § 2 |
| Handoff | Four lists lived only in gitignored files | Copied into the annex (§§ 11 to 14 there) |

## 15. What this plan did not read or check

- Anything live in AWS after the sign-ins expired on 9 December.
- Two start surfaces in annex § 7 are from a study, not re-read (traced in Phase 3 first).
- Whether Aurora supports an unlogged table, and the ECS early-success property (P4, P8).
- Which clock defines the token cap's day.
- Draft 3's changes to Decisions 2 and 10 have had no review of their own. Postgres lock
  behaviour is reasoned from its documented rules and proven in P20, not yet run.
