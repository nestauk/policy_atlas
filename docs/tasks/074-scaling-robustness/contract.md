# Task contract: 074-scaling-robustness

One system-level task. Boundaries are in [AGENTS.md](../../../AGENTS.md); specs in
[docs/specs/](../../specs/index.md).

> **Status:** draft 3 with the plan's amendments, 2026-12-09. **Contract approved (before
> planning): 2026-12-09 · the owner. Plan approved (before implementation): 2026-12-09 · the
> owner**, with the 21 contract changes of [plan.md](plan.md) § 4 and its soak and date rule;
> they are applied in this text (§ Amendments from the plan). History: the owner approved
> draft 2; the contract-stage adversarial review returned 33 findings, six of them blockers;
> draft 3 folded them in (§ Contract review) and was approved. The plan had two reviews
> (plan § 14). All reviews were by fresh Claude readers on the lead's model: Codex stopped at
> its workspace spend cap (owner's ruling). ADRs:
> [0054](../../adr/0054-runs-in-a-worker-service-queue-lease-and-resume.md) to
> [0058](../../adr/0058-alarms-metrics-tracing-and-environments.md) · Branch:
> `task/074-scaling-robustness` (on `dev` 04a2cc9d, which holds task 073). **Design phase
> closed; the build opens in a fresh conversation with task-cycle-build on plan Phase 0.**

## Goal

About 40 people use production today, with Evidence search only. On 14 December 2026 about
300 people get access, with Options scoping and Theory of change turned on. About 30 are
expected to use the tool regularly. Next year about 1,000 people may have access.

Today the tool is safe for a small test group only:

- a deploy ends every running run, and an ended run cannot continue;
- the 11th run at once is refused;
- one task can hold the shared limits and make another task wait for minutes;
- the database is short of memory at about 32 connections;
- staging, laptops and evaluations spend 84% of the production model quota;
- no alarm tells anyone that something is wrong.

This task makes the tool robust for the wider access, makes it scale by adding processes, and
proves the limits with a load test on staging.

## Deliverable

One build of the whole task. Production changes go out in order of risk (OD12). Shipped means:

1. Runs execute in a **worker service**, apart from the API. A deploy, a crash or a
   scale-down ends no run: the run continues, or it resumes by itself from its last finished
   step (group A).
2. The API and the workers each scale by adding and removing processes, by rule (group B).
3. A run over the cap waits in a queue. Tasks share the limits fairly (group C).
4. The database is sized for the target, and no step holds a connection while it waits on
   slow work (group D).
5. Provider throttles are retried with random waits in one layer. Each environment and each
   developer has its own Bedrock identity. Token caps are measured and alarmed (group E).
6. Each environment has its own limits, set from measurements (group P).
7. Alarms notify a person. The application publishes its own load metrics. Staging has
   tracing and CloudWatch Omni (group G).
8. A load test exists, was run on staging, and its results set the limits (group H).
9. The V2 stack and QuickSight are removed from the staging account (group I).
10. Slow request paths no longer hold request threads (group J). The browser asks the server
    for far less (group L).
11. The specs and ADRs say what is now true (§ Spec items).

## Terms

| Term | Meaning |
|---|---|
| **Run** | One execution started by a user: an Evidence search, a baseline, a longlist, an assessment, a Theory of change check. In code it is a parentless walk (a row of `capability_run`). The code's `runs` table and `run_id` mean one attempt of one step; this contract calls that a **step attempt**. |
| **Walk** | The code row for one execution of a plan. A run is a walk with no parent. A **child walk** belongs to a run (one option search, one option assessment, one Theory of change item search). |
| **Step** | One component of a walk (search, classify, screen, extract, …). The end of a step is the checkpoint (ADR 0043). |
| **API process** | One copy of the web server. On AWS it is one ECS Fargate task of the API service. This contract avoids "task" for it, so that "task" keeps its product meaning. |
| **Worker** | One process of the new worker service. It claims runs from the queue and executes them. It serves no web requests. It is the same backend code and the same container image as the API, started with another command; it is not a new code base. |
| **Process** | An API process or a worker. |
| **Queue** | The stored list of runs that wait for a worker. It is rows in the database, not a message queue. The SQS queue that feeds the document fetch function is a different thing and stays as it is. |
| **Claim** | A worker takes one waiting run from the queue. Two workers cannot claim the same run. |
| **Lease** | The record that a worker owns its runs: the worker's own heartbeat, renewed every few seconds on the database's clock. A run's lease is live while the worker that claimed it has a fresh heartbeat. When the worker dies, the heartbeat stops and the lease runs out. |
| **Fencing number** | A number on a run that rises by one at every claim. Each write for the run carries the number its worker claimed; a write with an old number is refused. |
| **Crash-resume count** | How many times a run was claimed again because its lease ran out. Pauses and deploys do not raise it. |
| **Live worker** | A worker whose own heartbeat row is fresh. A worker that drains still counts. |
| **Drain** | The time a worker that was asked to stop may go on with the runs it holds. |
| **Rolling deploy** | New processes start and pass their health check while old ones still run. |
| **Full-stop deploy** | Every run is told to stop, every process stops, the migration runs, new processes start, the runs resume. |
| **Follow-on** | A walk that starts because another ended: the longlist after a baseline, the assessment after a longlist, the Theory of change check after its draft. |
| **Start surface** | A way a walk begins: the Start button, a confirm card, a chat turn, a follow-on, an answer to a check-in, a queued Theory of change check. |
| **Live tick** | A progress hint that is not saved in the event log: streamed report text, sources read, a sketch. A lost tick loses nothing durable. |
| **Steady** | A load step is steady when, over its last 10 minutes, the 95th percentile of queue wait and of time to first event are within 20% of the step before, and under 1% of runs fail for a reason of load. |
| **Resume** | A worker continues a run that lost its worker, from the run's last finished step. The user does nothing. |
| **Worker cap** | The runs one worker holds at once. |
| **Deployment ceiling** | The runs at once that the database and the provider quota allow, whatever the number of workers. |
| **Shared limit** | A pool or slot count that every task in one process shares (option-search pool, assessment pool, Theory of change item pool, `READ_SLOTS`, `CLASSIFY_SLOTS`, `INGEST_SLOTS`). |
| **Fan-out** | One step that sends many model calls at once. The **width** is how many. |
| **Task protection** | An ECS feature. A process tells AWS "do not stop me yet", for up to 48 hours. It covers deploys and scale-downs. |
| **Stop flag** | A stored mark that a run checks between steps. A run that sees it stops cleanly. |
| **Slow work** | A wait on a model call, a search provider, an embedding call or the ingest queue. |
| **Weighted tokens** | Tokens as Bedrock counts them against a quota: input + cache writes + 10 × output (for our models). |
| **Stub** | A stand-in for a model or search provider that returns a fixed answer. |
| **Load step** | One level of the load test: N runs at once, held until the measurements are steady. |
| **Stop rule** | A measured value at which a load step ends early (§ H). |
| **EMF** | Embedded Metric Format: a log line that CloudWatch turns into a metric. |
| **Jitter** | A random part added to a retry wait, so that parallel calls do not retry together. |
| **V2 stack** | The stack from before v3 in the staging account. It never had real users. |
| **SR** | The security review (`docs/tasks/064-security-hardening/original_review.md`). |
| **OD n / N n** | Owner decision n; found item n (§ Rulings on found items). |

## Facts we rely on

Sources are in `research/` (gitignored). "Measured" is read from AWS; "code" is read from the
code before task 073 merged, so the plan checks each one again on today's `dev`.

| # | Fact | Kind | Source |
|---|---|---|---|
| F1 | The deploy script scales the API service to 0 and back to 1. The old process stays alive for a 300 s drain plus 10 s. The migration and the new process start inside that time, so two processes run together for about 3 minutes on every deploy. | Measured | `probe-deploy-overlap.md` |
| F2 | When a process starts, `startup_sweep` marks every running walk as interrupted, with no check of who owns it. This ended a five-option assessment on staging on 3 December. A walk whose process dies later stays `running` for ever. | Measured + code | `infra-measure.md`, `ground-process-lifecycle.md` |
| F3 | An interrupted walk cannot resume. Only a walk paused at a check-in resumes (ADR 0025). | Code | `ground-process-lifecycle.md` |
| F4 | Fargate gives a process at most 120 s after the stop signal. An assessment may take 90 minutes. Task protection lasts up to 48 hours and covers deploys. A protected process blocks a deploy when the service has more protected processes than its wanted count (AWS page; not tested). | Web | `web-ecs-scaling.md`, `probes-2.md` |
| F5 | Eleven places assume one process: the sweep, the start fence, the run reservations, live progress ticks, chat cancel, the plan-compile cache, turn locks, every shared limit, every provider pacer, the database pool. | Code | `ground-process-lifecycle.md`, `ground-limits.md` |
| F6 | The runner opens one transaction around each step, so every step holds a connection through its slow work. Steps that save each item use a second connection. One process can run 33 walk threads against a pool of 25. A full pool gives the user a server error after 30 s. | Code | `ground-database.md` |
| F7 | The writer (`db.t3.medium`, 4 GiB) fell to 128 MiB free memory at 32 connections on staging, and to 141 MiB at 31 in production. Each connection costs about 11 to 16 MiB. | Measured | `infra-measure.md`, `probes-prod.md` |
| F8 | Estimated connections needed at 10, 20 and 30 runs at once: 19, 36, 53 (Evidence search only) and 52, 69, 86 (mixed, child pools full). | Inferred from code | `ground-database.md` |
| F9 | Event numbers are `max + 1` for each task, with 32 retries. This guarantees that a higher number never commits before a lower one; the event stream and the browser depend on it. A database sequence breaks that. The retries have run out under bursts, and some failed lifecycle appends escape the step's error handling. (A walk is opened by the event `run.opened`.) | Code; 073 `verification.md` | `ground-database.md` |
| F10 | Four components append an event and then do slow work in the same transaction (the abstract screen, search, `toc_select`, `toc_search_again`). Other writers to that task's event log wait until the step ends. | Code | `ground-database.md` |
| F11 | Shared pools serve first come, first served; slots go to the task with most waiting threads; no limit is for each task. Five options at once took 20 to 24 minutes each; staggered, 12 to 13. The abstract screen (48) and extraction have no shared limit: calls in flight grow with the runs. | Code + measured | `ground-limits.md`, `probes-2.md` |
| F12 | At the run cap the user gets HTTP 409 `capacity`. The assessment that follows a longlist is refused at the cap and only logged. Child searches that wait in a pool for more than 1,800 s count as failed. | Code | `ground-limits.md` |
| F13 | A model call retries 3 times with a fixed 1 s wait; two more layers can retry the same call (up to 12 requests). Search retries have no jitter. Four `Retry-After` parsers exist. Overton and OpenAlex pacers are built for each request, except OpenAlex semantic search (073). | Code | `ground-limits.md` |
| F14 | One AWS account (production's) serves every Bedrock call. Production's own runs were 16% of its tokens in 30 days. Five keys exist; one made 74% of a day's calls. Luna and Terra passed their 4M-a-minute quota at peak. | Measured | `probes-prod.md` |
| F15 | Bedrock takes input + `max_tokens` off the quota when a call starts and counts output 10 times. Some call sites set `max_tokens` to 32,768. | AWS pages (Terra page not read) | `probes-2.md` |
| F16 | Production's account has a cap of 310M weighted tokens a day across all models, marked not adjustable; staging has 600M. The highest day was 320M and no call was refused, so how the cap is counted is not settled. One Evidence search uses about 3.4M. Production allows 400 function copies at once; staging 1,000. | Measured | `probes-prod.md` |
| F17 | Three alarms exist; none notifies anyone. Production's dead-letter alarm has been in the alarm state since about 1 December. No budget exists. | Measured | `probes-prod.md` |
| F18 | Production is configured like staging for every capacity setting. | Measured | `probes-prod.md` |
| F19 | Production use in 31 days: 68 run starts, at most 10 in one hour, at most 3 to 5 runs at once. An Evidence search takes 10.7 minutes (median) and 25.1 (90th percentile). No log line of a run start carries a user id. | Measured | `probes-prod.md` |
| F20 | One process reached about one processor core in single minutes with 1 to 4 runs. A fitted line puts one core at 5 to 8 runs, from very few minutes of data. | Measured, weak | `probes-2.md` |
| F21 | The firewall blocks a source address above 6,000 requests in 5 minutes. Users in one office share one address. The estimate for 30 active users behind one address is 91% to 146% of that (inferred). | Measured rule + inferred use | `probes-2.md` |
| F22 | The ingest queue and function follow AWS guidance. The fetch cap of 20 was chosen because of database connections. | Measured | `audit-aws-best-practice.md` |
| F23 | No load-test tooling exists. Stubs answer at once, so they cannot show slot, thread or connection limits. | Code | `ground-docs.md` |
| F24 | The scaling rules were removed from the infrastructure code earlier; two tests assert that none exists. The deploy script owns the process count. The pinned `aws-cdk-lib` 2.261.0 does not expose the deferred clean-up of old processes on a rolling deploy. | Code | `probes-2.md` |
| F25 | The V2 stack is three CDK stacks from the repository `discovery_policy_atlas`, plus parts made by hand. v3 shares nothing that those stacks would delete. Production has no older stack. QuickSight was set up in September 2026 against the v3 staging database and has no datasets or dashboards. | Measured | `old-stack-inventory.md` |
| F27 | Read from the frontend code (not measured): one user who watches a run sends about 100 requests in 5 minutes on the Agent tab, about 350 on the Sources tab during ingest, and 300 to 455 for a Theory of change check. Thirty such users behind one address send 3,000 to 10,600 against the firewall's 6,000. The causes are timers that poll beside the event stream, a refetch of every task query on each stage, and library defaults. A firewall block answers 403, which the stream client reads as "access ended": it stops for ever, with no message. | Code | `webperf-quick.md` |
| F26 | Task 073 merged on 9 December. Its wider widths landed at the new values. It left to this task: the event-number allocation, limits for each task and environment, jitter on model-call retries, pacing across tasks. | 073 `verification.md` | — |

## Capacity target

Workers are added by rule as demand grows (B7), so no number limits the workers themselves.
A target is still needed, for three things that do not grow when a worker is added:

- **the database:** one writer, with a fixed memory and connection count, which every process
  shares;
- **the provider quotas:** tokens a minute and a day for the whole account;
- **cost:** the largest worker count is a spending limit.

So the target is not a cap on users. It is the load for which those three are sized, and the
load that the test must prove. Above it, runs wait in the queue; they are not refused.

Peak runs at once = runs started in the busiest hour × average run length.

- **Target (OD1):** production holds **25 runs at once** with no failure caused by load. The
  load test proves **30** on staging.
- **How firm it is:** not firm. 30 regular users, one start each in the busiest hour, give 10
  runs at once at 20 minutes a run and 22.5 at 45 (computed). A run's summed step time has a
  median of 9 to 13 minutes; a full Options scoping task is several runs in a row and took 53
  to 68 minutes. Users for each day cannot be counted from logs (F19). 25 is the upper end on
  purpose.
- **Production today:** at most 3 to 5 runs at once, Evidence search only (F19).
- **The daily token cap may be the first limit** (F16, E9), before runs at once. Options
  scoping uses several times the tokens of an Evidence search. The plan measures weighted
  tokens for one task of each capability before H3.
- **Beyond the target:** workers are added by rule (B7), up to the deployment ceiling. H3
  reports that ceiling and what would raise it.

## Read first

- [web-api.md](../../specs/system/web-api.md): 409 `capacity`, the stream cursor, "one API
  instance" and the deploy rule.
- [execution-orchestration.md](../../specs/system/execution-orchestration.md): interruption,
  resume, "single active writer".
- [data-flow-queued-ingest.md](../../specs/system/data-flow-queued-ingest.md).
- [prompting.md](../../specs/system/prompting.md): three attempts.
- ADRs 0024 (decision 6), 0025 (resume only from a check-in; no silent resume), 0026
  (decision 3), 0038 (decision 5), 0039 (decisions 4 and 13), 0043 (queued ingest; the step
  end as checkpoint; no workflow engine), 0045, 0051 (decision 10), 0053.
- `infra/DEPLOYMENT.md`, `scripts/deploy.sh`, `infra/pa_config.json`, `infra/db_config.json`.
- Task 073's `verification.md` § deferred items.
- Precedent for shape: [057-queued-ingest](../057-queued-ingest/contract.md).

## Numbered needs

One numbering for the goal, the scope, the plan and the rubric. Each need has one invariant.

### A. Runs survive deploys, crashes and scale-down

| Id | Defect today | Invariant when done |
|---|---|---|
| A1 | Runs execute inside the API process, so every API deploy and restart touches them (F1; SR H-13). | Every walk executes in a worker. The API starts no walk. |
| A2 | Nothing records which process owns a run. The sweep marks runs of a live process (F2). | A worker claims a run and holds a lease on it. No process acts on a run whose lease is live and not its own. |
| A3 | A worker that stalls and loses its lease would go on writing. | Every write path for a run is fenced (§ S6): state rows, event appends, live ticks, the saves of steps that save item by item, messages to the fetch queue, and the write that ends the run. A worker stops a run, child walks included, only when a fence check shows that another worker holds it. |
| A4 | A database restart longer than the lease would make every run look dead at once. | No lease runs out while the database could not be reached. A writer restart of up to 10 minutes causes no resume. The heartbeat has its own connection and does not wait on the pool. A worker that cannot reach the database stops no run; it starts no new model call until contact returns. |
| A5 | A run whose worker dies stays `running` for ever (F2, F3). | A run whose lease ran out is claimed again within 2 minutes when two or more workers run, and within 4 minutes with one, and goes on from its last finished step. The work of finished steps is not repeated. A child walk does the same; finished children are kept. |
| A6 | A run's working state lives in the worker's memory between steps. Only a paused run stores it (ADR 0025). | The state a run needs to go on is stored at every step end, or rebuilt in a way that is proven. A resumed run has the same context as one that was never stopped; a test proves it at every step boundary (ADR 0025 decision 5). |
| A7 | The hand-over to a follow-on is in memory. A worker that dies between the two walks leaves nothing to resume. | Every follow-on is stored as a `queued` entry in the same transaction that ends the walk before it. |
| A8 | A step that was cut leaves its step attempt open, so its stage shows "started" for ever. | A resume closes the open step attempt with a terminal event before the step runs again. |
| A9 | A step that ran halfway may have saved part of its work. Two acquires on one task can insert one document twice (`deferred.md`). | Each step is safe to run again after a stop at any of its named cut points: no duplicate row, no lost row, no second charge for an item already saved, no second message for a document already fetched. The plan lists each step, its cut points and its proof. A step gets this proof only after D3 is done for it. |
| A10 | A run that keeps failing would resume for ever. | A run is resumed after a lost worker at most 3 times (the crash-resume count). Then it is marked interrupted, as today, and the user is told. A pause, a check-in answer and a deploy stop do not count. |
| A11 | The user cannot tell that a run was resumed. | The run shows that it resumed and which step runs again (event `run.resumed`). A step attempt that a resume closes gets the status `cut`; the stream sends `stage.restarted`, so the browser drops that stage's partial output. The stream sends each event once; a step that runs again does not show its earlier partial output twice. |
| A12 | A deploy ends running runs (F1, F4). | A deploy ends no run. A worker that holds runs gets a drain under task protection (a setting; OD16). A run still going at the end of the drain is told to stop, stops at its step end or is stopped with the process, and resumes on a new worker. A join is a point where a run can stop. At most two releases run side by side. |
| A13 | The migration runs while old code still runs; the spec promises the opposite (F1). Two deploys can migrate at once. | A migration that the release before it can run against goes out with a rolling deploy. Any other uses the full-stop deploy. One migration runs at a time (a lease). The order covers all three services (API, workers, ops) and is written in `infra/DEPLOYMENT.md`. |
| A14 | The first deploy of this task cannot be a rolling one: the release before it rejects the `queued` status. | The first deploy is a full-stop deploy, announced to users. Runs in progress at that moment end as they do today; deploys go on ending runs until resume is turned on in production. The procedure is plan § 9. The schema goes forward only. The way back is A18's settings, never an older image; automatic rollback is off for that one deploy. |
| A15 | A run cannot be told to stop, except by two special cases (the Theory of change stop and the assessment cut-off). | One stop flag exists, with a reason (cancel or deploy). A run checks it between steps, at a join and before a claim. The two existing stops are built on it. |
| A16 | A failed deploy leaves the service down; no automatic rollback (SR H-05). | A new API process or worker that fails its health check is rolled back without a person, when the release before it can run on the schema (A13). A worker's health check is its own heartbeat. |
| A17 | On the stop signal a process has 10 s. The trace flush does not run while a walk is open. | The stop time is 120 s. A process with no runs stops cleanly and flushes its traces. |
| A18 | The new shape has no way back short of an older image, which A14 rules out. | Three settings, each with a stated effect. **Worker mode** `in_process`: the worker loop runs inside the API process, with the queue, the lease and fencing still on; the API is then pinned at one process with no scale-in. **Resume** off: a run that lost its worker is marked interrupted, as today. **Notify** off: streams read the table on a short timer, as today. `make verify` runs the in-process mode; the lease, claim and fencing tests run two workers on one database. |

### B. Scaling by adding processes (SR M-28)

| Id | Defect today (F5) | Invariant when done |
|---|---|---|
| B1 | The fence that stops two starts on one task is in memory. | Two start requests for one task, sent to two API processes, create one run (§ S1). |
| B2 | Each event stream reads the database every 0.4 s for each watcher (SR M-25). | A new event sends a notice that carries ids only (§ S7). A stream reads the event table when a notice comes, and on a slow timer as a net. It makes no other repeated read. |
| B3 | Live ticks are in the memory of the process that runs the walk. With walks in workers, their content has no path to the API. | A tick's content is written to a short-lived tick store and a notice carries its id (§ S7). A browser that connects late gets the latest tick of each kind. A browser sees the same progress whichever API process it reaches, also one that started after the run. |
| B4 | A stream checks the user's access at every 0.4 s read. With notices, that check would become rare. | A stream checks access before every frame it sends, ticks included. A change of a user's access sends a notice, so open streams check again within 2 s; the slow timer is the net. |
| B5 | Chat cancel and the plan-compile cache are in memory. | A cancel or a confirm that reaches another API process works. |
| B6 | Every shared limit and pacer is for each process. | The limit for the whole deployment is one setting. Each live process takes ⌊limit ÷ live processes⌋, and at least the widest call site of its tier, so that one step never waits on itself (owner rulings A9 and R5, 11 and 12 December). Processes refresh their share on a set interval. The limit holds when it is at least that floor times the number of processes; below that the shares add up to more, and `infra/DEPLOYMENT.md` states the rule for setting a limit. |
| B7 | The number of processes is fixed at 1; no scaling rule exists (F24). | Autoscaling is on for the API and the workers. Each environment sets a smallest and a largest count for each. Workers are added when runs wait or workers are near the worker cap. API processes follow processor load (scaling on request count cannot be built against the load balancer as it is imported). The deploy script no longer sets counts by hand against the rules. |
| B8 | Nothing makes it safe to remove a worker. | A worker that is asked to stop claims no new run. AWS does not stop a worker that holds runs inside its drain (task protection). If it is stopped anyway, A5 holds. |
| B9 | The run cap is one number that does not grow with processes; reservations are in memory. | A worker claims runs up to its worker cap. The total never passes the deployment ceiling; the claim checks the ceiling under a lock, so two workers that claim at the same moment cannot pass it together. |
| B10 | The database pool is for each process. | Pool sizes × process counts, with draining workers and the other clients counted, stay under the writer's safe connection count at the largest counts. The plan states that count from D1's class. |

Do not change: a run and its child walks execute in one worker (the join handles are in
memory). Turn locks stay in memory (the cost is a wasted model call, not wrong data).

### C. Admission and fairness

| Id | Defect today | Invariant when done |
|---|---|---|
| C1 | The run over the cap is refused with 409 `capacity` (F12). | Every start surface (§ S1, table) stores a `queued` run. A worker claims runs oldest first; a run that continues after a check-in is claimed before new starts. The user sees that the run waits and can cancel it. A waiting run survives a deploy. The reason for any refusal is logged. |
| C2 | The assessment that follows a longlist is refused at the cap and only logged (F12). A paused run that continues is started outside the cap. The limit of runs for each person counts running runs and in-memory reservations only. | A follow-on and a continued run both go through the queue, so the worker cap and the ceiling hold for them. The limit for each person counts that person's `queued` and `running` runs, and is checked in the transaction that stores the run. A run that continues after a check-in is never refused by that limit (ADR 0045 decision 1 stands). |
| C3 | A start can return a server error while the walk still starts later; `create_run` frees its reservation too early. | A start request returns "waiting" or "started", and the stored state agrees with the answer. |
| C4 | Time spent waiting in a pool counts toward a child's deadline (F12). | A child's deadline counts from when the child starts. (Already true for the assessment's limit for each option; open for the option-search join, the Theory of change join and the assessment's ceiling.) |
| C5 | One task can hold a shared limit while another waits (F11). | Inside one worker: when k tasks have work waiting on a limit of N and k ≤ N, each gets at least ⌊N ÷ k⌋ places. When k > N, the tasks take turns, and none waits behind two turns of another. |
| C6 | One run's documents wait behind another run's backlog in the ingest queue (peak backlog 785; oldest message 675 s). | Each message carries the id of its run (the parentless walk) as the group id (SQS fair queues). |
| C7 | The firewall limit for each address may block an office (F21, F27). | A measured browser session on staging (N25) gives the requests for each tab in 5 minutes, permission requests included. From it, 30 active users behind one address stay under 50% of the limit on every tab; if not, the owner rules on the limit (OD14). |

### D. Database

| Id | Defect today | Invariant when done |
|---|---|---|
| D1 | The writer is short of memory (F7). | The production writer is an 8 GiB class or larger (OD3). At the 30-run load step free memory stays above 1 GiB. |
| D2 | The pool can block itself (F6). | Each service's pool is a setting for each environment. Its size is set after D3, from the peak measured in H3, not raised to hide a holder of connections. A pool timeout on a request returns "busy, try again" (HTTP 503), not a server error. |
| D3 | Every step holds a connection through its slow work (F6; SR M-19, H-16). | No step holds a database connection while it waits on slow work: read in a short transaction, do the slow work with no connection, write in a short transaction. This covers every step, including synthesise, extract and the ingest wait. |
| D4 | Three components append an event and then do slow work (F10). | An event is appended in the same short transaction as the write it describes. A request that appends to a task's event log waits at most 5 s; after that it answers 503 `busy` (§ S3). |
| D5 | Nothing retries on a deadlock. | A short write transaction that loses a deadlock is tried up to 3 times in all (2 retries) with a random wait (owner ruling, 12 December). |
| D6 | Event-number allocation runs out of retries, and a failed append escapes the step's error handling (F9). | Allocation stays `max + 1`. Retries wait a random time. A failed append fails the step in the normal way. At the 30-run load step no allocation fails. |
| D7 | The engine sets no connect, lock or idle-in-transaction timeout. | Each is set for each session. The database closes a connection that is idle in a transaction for more than 10 minutes; this one is turned on only after D3 holds for every step. |
| D10 | The runner relies on one transaction for a step in two places: the cut-off rolls the step back, and a failed model step runs once more onto a clean slate. | After D3: a failed or cut step leaves whole items or nothing, and a cut-off leaves no partial write that a reader can see as finished work. (Today a failed step's partial writes commit.) |
| D11 | Three entries of `deferred.md` name database faults under load: the chat pending cap for each user, a deadlock in the archive route, and a transaction held when an option is added. | Each is fixed, with a test. |
| D8 | Lock waits cannot be seen. | Lock waits longer than 1 s are logged, through a parameter group of our own. The writer restarts for this in the same quiet hour as D1. |
| D9 | Evidence and findings pages load the whole task and cut one page. The task list runs 150 to 200 queries a page. Tables filtered by `task_id` lack an index that starts with it (SR M-26, M-27). | Each page filters, sorts and pages in SQL. The task list reads a page in a fixed number of queries. An index is added only where the query plan before and after shows that it is used. |

### E. Providers and tokens

| Id | Defect today | Invariant when done |
|---|---|---|
| E1 | Model-call retries wait a fixed 1 s; layers stack (F13). The fan-out and retry code is copied in several steps. | One layer retries a model call. A timeout or a connection error: 3 attempts, as today. A throttle: waits that grow, with full jitter, for at least 90 s in total before the call fails, because the quota window is one minute; `Retry-After` is obeyed up to 30 s, as today. The runner's second try of a step does not run for a throttle. One helper holds the fan-out and retry logic, and one parser reads `Retry-After`. |
| E2 | Search retries have no jitter and skip connection errors (SR M-22). | Same rule as E1 for Overton and OpenAlex. |
| E3 | Overton and OpenAlex pacers are for each request (F13). | One pacer for each provider for each worker, at the deployment rate ÷ live workers. |
| E4 | Staging, laptops and evaluations spend the production quota (F14). | Staging and local development call Bedrock through the staging account. Before the switch: one test call for each model from that account, and the organisation's data retention setting is read. |
| E5 | `max_tokens` holds quota that the call never uses (F15). | Output caps are loose safety limits and are not tuned to observed output (owner's final ruling, 12 December, which replaces the 2× rule first written here): no call site's cap is below its earlier value, and the sites with no cap today (synthesis, ranking, the grounding judge, theme grouping) get 16,384. A call that ends at its cap fails in the way a cut answer fails today, and is logged and counted. The real runs of H3 show no call that ended at its cap. |
| E6 | Some fan-outs have no shared limit (F11). | Every model fan-out draws from a shared limit for its model tier. Calls in flight for a tier stay within the deployment setting for any number of runs, under the rule of B6. C5 shares the limit between tasks. |
| E7 | Development and evaluation calls cannot be told apart from the staging deployment's. | In the staging account: one Bedrock identity for the staging deployment (the route's models only; its own role with no stored key, if a test call shows that the path accepts it), one long-term key for each developer and one for evaluations (any Bedrock model, no other AWS right). Calls and spend can be read for each identity. No person's name is in the repository. Keys have an end date. |
| E8 | Production's limits are lower than staging's (F16). | The owner, with the DevOps engineer, asks AWS to raise production's daily token cap and function-copy limit to at least staging's values. The answers are recorded. |
| E10 | A day that reaches the token cap fails runs in the middle, for every user at once. | A guard reads the day's weighted tokens (E9). Above a set share of the cap, new runs wait in the queue with a message that says why; runs in progress finish. The share is a setting. A figure more than 20 minutes old opens the guard and fires an alarm. (Owner, 9 December: in.) |
| E9 | Nothing measures use against the daily token cap (F16). | The day's weighted tokens come from the account's own AWS metric, read every 5 minutes, because the cap is for the whole account. A metric and an alarm show them against the cap. The deployment ceiling and the H4 results state the runs a day that the cap allows, for each capability. |

### P. Limits as settings

| Id | Defect today | Invariant when done |
|---|---|---|
| P1 | The shared limits, the fetch cap, the worker cap, the lease times and the join deadlines are constants in code. Staging and production share one set of values (F18). | Each is a setting with a value for each environment in `infra/pa_config.json`, on the path `run_executor_max` uses. The code default equals today's value. |
| P2 | The values were never measured. | Production values come from the load test (H4). The fetch cap stays 20 in this task: the load test cannot prove 40 against the NAT, because test documents come through the S3 endpoint. Production's busiest NAT instance already reached 21.7 of its 32 Mbit/s at a cap of 20, so a cap of 40 comes with the next NAT instance size (a config value, a few USD a month). H4 also reports the measured times that would size the step and fetch timeouts, and the peak database connections against the writer's limit at the largest worker count. The owner rules later on timeouts and on a connection proxy from those numbers; this task changes neither. |

### G. Alarms, metrics and tracing (SR H-05)

Every signal in this group answers one of these questions, which the person on call will ask:

1. Are users' runs starting, progressing and finishing? If not, which step do they stop at?
2. How long does a run wait before it starts, and before its first event?
3. Is a provider (Bedrock, OpenAlex, Overton, document fetch) slow, failing or throttling us?
4. How close are we to a limit: database memory and connections, the token caps, the worker cap?
5. What did one given run do, from the start request to its end?


| Id | Defect today (F17) | Invariant when done |
|---|---|---|
| G1 | No alarm notifies anyone. | One notification topic for each environment sends email to the owner's address (OD9). The address is kept in Parameter Store, not in the repository. A test alarm reaches it. |
| G2 | The alarms that matter do not exist. | Two kinds of alarm only. **Act now** (what users feel): API error rate, runs that fail or are interrupted above a rate, runs waiting too long, time to first event too long, either service at 0 processes, the dead-letter queue, a failed deploy. **Act this week** (causes and limits): database free memory, swap, connections and CPU; queue oldest-message age; function errors and throttles; NAT traffic; the daily token cap (E9). Each alarm has a threshold and a duration taken from measured data, and a short runbook in `docs/runbooks/`: what it means, the first thing to check, who to ask. Staging notifies for a failed deploy and the dead-letter queue only. |
| G3 | The application publishes no load metrics. | EMF metrics. For each provider: calls, errors, throttles and call time. For each shared limit, pool and queue: how full, how long the wait, errors. For runs: running, waiting, started, finished by outcome, resumed, time to first event. For tokens: weighted tokens a minute and a day by model tier, calls that end at their cap. Also event-number retries. Times are recorded so that the 95th and 99th percentile can be read, never as an average. Metric dimensions come from small fixed sets (capability, step, provider, model tier, outcome); a user, task, run or worker id is never a dimension. One dashboard shows them with the AWS metrics. |
| G4 | No cost guard. | AWS Budgets alerts at 50%, 80% and 100%, cost anomaly detection, a retention period on every log group. |
| G5 | Log lines cannot be joined to a run or a trace. | Log lines carry the run id, the trace id and one service and environment name. The line that starts a run and the line that ends it carry the run id, the task id, an opaque user id, the capability and the entry point (a start request, a chat turn, the follow-on after a longlist, a resume, a check-in). The fetch function writes JSON platform logs. No log line or metric carries a secret, a question or document text. |
| G6 | No traces. | Staging: OpenTelemetry tracing on the API, the workers and the fetch function; Transaction Search on; one CloudWatch Omni space (the one the owner began by hand in November is adopted). Tracing goes into the fetch function's image, which is a container image. The trace id travels with the run's row to the worker and with each queue message to the fetch function, so one trace covers a run from end to end. Model-call spans carry prompt and answer text, tokens, the model and the user id, as Langfuse traces do; no other span or log carries that text. The load test is read through it. Production: off until the owner rules (OD7). Langfuse stays the record. |
| G7 | Nobody knows if Omni could replace Langfuse. | A parity record: each Langfuse feature we use, whether Omni does it, what is missing, the measured monthly cost with prompt text on. No move is made in this task. |
| G8 | The CDK app sets no `Team` or `Project` tag. | Every resource carries both, set once at the app root. |
| G9 | No service target exists (`deferred.md` 1659–1660). | After H3: a target for availability, for time from start to first event, and for wait in the queue, each with an alarm. The owner sets the numbers from the H3 results. |

### H. Load test

| Id | Need | Done when |
|---|---|---|
| H0 | AWS behaviours that the design depends on are not tested: task protection on a worker during a deploy and a scale-down, also with one worker; automatic rollback together with the deferred clean-up of old processes (F24; a CDK upgrade or a raw override); a deploy that outlasts CloudFormation's 3 hours; what replaces the pinned process count of 0 in the template. | Each is proven by a probe before group A is built on it. A "no" reopens OD2 and OD16. |
| H1 | Stubs answer at once (F23). | Stub model and search calls wait for a time drawn from recorded real runs and return token counts and answers of real size. Switches add throttles, timeouts and slow answers. Documents for the fetch come from our own bucket, never from other sites. Stub runs write no vectors or documents into a store that real tasks share (ADR 0051). |
| H2 | No load script, and no users to run it as. | One script starts N runs of a named mix from one address: mostly Evidence search, with a few Options scoping and Theory of change runs (owner, 9 December; about 80%, 10%, 10%). It holds the event streams open and writes one row for each run: wait in queue, time to first event, wall time, outcome. It runs as test users made for it, with the limit for each person lifted for them only; the plan says how they sign in. |
| H3 | No measured limit. | In the environment of OD17, sized as production, with deploys from `dev` frozen for the window: one worker, steps of 5, 10, 15, 20 and 30 runs, each held until steady or until a stop rule trips; the last steady step is the worker cap. Then 30 runs with autoscaling on. Then, at 20 runs: a rolling deploy, a full-stop deploy, a killed worker, a scale-down, a database restart, and a run with faults on. One short case runs two five-option assessments at once (C5). Every step records each run's wall time beside the same run alone. |
| H4 | Limits are guesses. | The production settings come from the last steady step. The results file is in the task folder, read back before any number is written. It also gives the times that would size the timeouts, and peak database connections against the writer's limit. |
| H5 | The test leaves data and size behind. | One named script removes the test environment or its data; the plan says which, and it deletes no row of a real task. |
| H6 | A stubbed test cannot show provider throttles and quotas at load, the fetch cap against the NAT, the processor cost of real answers, the spend of a step that runs twice, or any change in the quality of answers. | Real runs cover these: two or three Evidence searches and one each of the other two (OD10), with one resume forced in each capability. They give weighted tokens for each capability, the stub's timings, and a read of the reports against the same questions before this task. `verification.md` lists what stays unproven. |

**Stop rules for a load step:** database free memory under 500 MiB for 3 minutes; swap over
500 MiB; database CPU over 80% for 5 minutes, or its CPU credit balance falling for 15
minutes; any NAT over 25 Mbit/s for 5 minutes; a pool timeout; any function error or
dead-letter message; oldest queue message over 540 s; a process restart that the test did not
cause; a worker's CPU over 90% of one core for 5 minutes; time to first event over 3× its value
at the 5-run step; a firewall block of the test's address.

### I. The V2 stack (staging account)

The owner decided on 9 December to remove it. Inventory: `research/old-stack-inventory.md`.
The saving is about 576 USD a month before tax (V2 about 236 at list price, QuickSight about
339); the container and server lines sit under an organisation Savings Plan, so their real
saving depends on that plan.

| Id | Need | Done when |
|---|---|---|
| I1 | The V2 repository's workflow still deploys to the account on every push. | The workflow is turned off first. |
| I2 | The V2 stack costs money and nobody uses it. | The removal follows the steps of the inventory: the server made by hand, then the three stacks deleted in CloudFormation in order (`cdk destroy` from the V2 repository is expected to fail on its network lookup). The parts left behind are a closed list: the 19 old database snapshots and the final one, the old image repository, the hand-made sign-in pool (after its deletion protection is turned off), the retained log groups, two parameters. The final database snapshot is kept 30 days, then deleted. Not touched: the GitHub deploy role, the CDK toolkit resources, the DNS zones, anything of the organisation. |
| I3 | QuickSight costs about 339 USD a month and nobody uses it. | Owner, 9 December: remove it. Its data source and its two network connections inside v3's network go first, then its termination protection, then the subscription. |
| I4 | A bucket holds a 356 MB export from the earlier host. | Owner, 9 December: delete it. No V2 data moves to v3. The file may hold the earlier host's real user data; deleting data that has no further use is the step that data protection favours, and the record says so. |
| I5 | The bucket `policy-atlas-public` holds two HTML mock-ups, readable by anyone. No v3 code or service refers to it. | Owner, 9 December: delete it. |
| I6 | Six V2 secrets remain. v3 reads none of them. | They are deleted with the default recovery window, not at once. The owner first confirms that no key in them is stored nowhere else, and cancels at the provider any key that only V2 used. |

No agent deletes, stops or changes a resource of group I. **A person runs each step.** An agent
may prepare the exact command and read the result. `verification.md` records each step, its
date, and the daily cost of the account before and after, read from Cost Explorer.

### J. Request paths

| Id | Defect today | Invariant when done |
|---|---|---|
| J1 | Some routes wait for a model inside the request, for minutes (plan patch, agent turn, gate turns). They hold request threads and can pass the load balancer's 120 s (SR H-16, M-21). | Such a route answers at once and sends its result, or its failure, on the stream (§ S4). No request waits on a model call for more than 30 s. A job that is lost when a process stops is reported to the user; the browser never waits for ever. |
| J2 | The server closed idle connections before the load balancer did (SR M-21). | **Done before this task:** keep-alive is 125 s against the load balancer's 120 s, and forwarded headers are trusted (`backend/Dockerfile`). No work here. |
| J3 | Chat streams share a pool of about 6 threads (SR M-29). | A chat stream holds no thread while it waits. |

### L. What the browser asks of the server

| Id | Defect today (F27) | Invariant when done |
|---|---|---|
| L1 | Timers poll for data that the event stream already announces: two 5 s timers on the Sources views, 3 to 5 s polls for Theory of change, 15 s polls for the task, the check-in badge and finish alerts. Some run in hidden tabs. | The stream is the one signal for a task's changes; a timer runs only while the stream is not connected. A hidden tab sends no timed request. Theory of change progress arrives as stream frames. One user who watches a run sends at most 60 requests in 5 minutes on any tab, permission requests included, measured in L11's browser session. |
| L2 | Each stage frame refetches every task query, and a first connect replays the task's history and does it again. | A frame refetches only the data its stage changes. Opening a task fetches each query once. |
| L3 | Reads use the data library's defaults: stale at once, refetched on focus and mount, retried 3 times in step on any error, `Retry-After` never read. | One policy for all reads: no retry on a 4xx answer, except 429, which is retried after its `Retry-After`; at most 2 on a 5xx or network error, with jitter; `Retry-After` is obeyed; a timer slows down while its query fails. Data fed by the stream is not refetched on focus. |
| L4 | The stream client loses its place when a read throws, so it replays all history. It resets its wait after any accepted connection. All clients reconnect within one second of a process stop. | The place is kept after any failure. The wait resets only after a connection has lived 30 s. First reconnects spread over several seconds. This matters more now: processes stop in normal operation (A12, B8), and J1 makes the stream the only carrier of some results. |
| L5 | A firewall block answers 403 with no cross-origin headers. What the browser then does was read from code, not tested: the stream may stop for ever, or retry into the block. | A test on staging first shows what happens today. Then: the block answers 429 with `Retry-After` and the cross-origin headers that let the browser read it. The client tells "blocked" and "access ended" apart, shows the state, backs off and recovers by itself, A blocked permission request cannot be read by a browser at all; the client treats it as a network failure and backs off. |
| L6 | Each cross-origin request is preceded by a permission request that the browser caches for 10 minutes only. | The permission is cached for 2 hours. |
| L7 | A stream stays open on a hidden tab and on a finished task. | A stream closes after the tab was hidden for some minutes with no run in progress, and reopens at its place when the tab shows again. |
| L8 | API answers are not compressed. | JSON answers are compressed. The streams are not. |
| L9 | The new states and codes have no words or place on the page: a run that waits, a run that resumed, a cancelled run, a lost job, `busy`, blocked, the day's token limit reached. | The lead writes a short design annex before these are built: each state, where it shows and its copy, in the product voice. This contract pins the behaviours; looks and copy live in the annex. Each state has a frontend test. |
| L10 | Heavy screens load with the first page; an unused package (`recharts`) is a dependency; fonts are `.otf` with no preload (N21, N22). | The Theory of change canvas, image export and legal pages load when opened. `recharts` is removed. Fonts are `woff2` with a preload, and production serves them. |
| L12 | The agent pane reads the error code from the wrong shape, so its conflict messages never show. | The messages show. |
| L13 | A browser tab that stays open keeps old code. Today's code crashes on a run status it does not know. | The client shows an unknown run status as "in progress". A tab reloads itself when it sees a newer release. |
| L11 | Nothing about page speed or request counts is measured (N25). | One recorded browser session on staging for each main tab (idle, watching a run): requests in 5 minutes with permission requests counted, and a Lighthouse report. C7 and L1 are checked against it. |

### K. Small infrastructure items

| Id | Need | Done when |
|---|---|---|
| K1 | Snapshot pruning runs by hand (`deferred.md` 1724–1725). The daily-cap figure needs a daily job. | Both run on a schedule as a Lambda function, defined in CDK. |
| K2 | S3 traffic goes through the NAT instances. | An S3 gateway endpoint exists (it is free). |
| K3 | The database engine pin in CDK is behind the live version. | The pin matches. (A lifecycle rule for the image repository was dropped on 9 December: the repository is CDK's shared one.) |

## Interfaces this task defines

The plan may choose names and columns. It may not change these shapes without the owner.
Today's shapes were read from the code on `dev` 04a2cc9d.

### S1. Starting a run (public)

- Each start route keeps the path, the code and the body it has today; none changes shape
  between cases. (Only `POST /runs` answers 201 with `RunOut`.)
- `RunStatus` gains one value, `queued`. A new run is `queued` until a worker claims it, then
  `running`. No other value is added or renamed. `interrupted` keeps its meaning: the run ended
  and will not continue. (The words "queued" in the ingest link state and in the assessment
  state are other things and do not change.)
- `started_at` stays required and stays the time the start was accepted. A new field gives the
  time a worker first claimed the run; it is empty while the run is `queued`.
- The run's row gains: who started it and the start surface. The trace id is derived from the
  run's id.
- The 409 code `capacity` is removed from every start route. The other 409 codes stay.
  `user_capacity` now counts `queued` and `running` runs (C2).
- **A repeated start is safe.** The database allows one parentless walk that is `queued`,
  `running` or `paused` for each task, by a unique rule. A second start gets the existing 409
  `run_active`. The migration checks first for tasks that break the rule today, and ends all but the
  newest of their active runs as `interrupted`.

**Every start surface enters the same queue.** The plan fills in the answer code of each from
the code; none keeps a path of its own.

| Start surface | Today | After |
|---|---|---|
| Start button; confirm-baseline card; shortlist and rewrite | A thread in the API process, behind the cap check | A `queued` run |
| A chat turn that starts work, and the chat verb *add* (a parentless walk on the option-search pool, outside the cap today) | A thread or a pool in the API process | A `queued` run; *add* counts under the cap like any run |
| Follow-on longlist; follow-on assessment; Theory of change draft then check | Run inline by the thread of the walk before | A `queued` entry stored with the end of the walk before (A7) |
| A queued Theory of change check; "Update the report" | Its own queue, kept as events | The one queue. The events stay as history; they are no longer the queue. |
| An answer to a check-in (a paused run continues) | A continuation request, kept as an event, with a drainer at start | The paused run goes back to `queued` and is claimed first (C1). The drainer goes. |
| Runs found at process start | The startup sweep and its re-dispatch | Nothing: the queue and the leases cover it |

### S2. Cancelling a run (public, new)

The owner accepted on 9 December that a cancelled run ends as `aborted`, and that one stop flag
serves a cancel and a deploy.

- `POST /tasks/{task_id}/runs/{run_id}/cancel` answers 202 with the run. The id is a run's
  (a parentless walk's); a child walk's id answers 404.
- A `queued` or `paused` run ends at once as `aborted`. A `running` run gets the flag and ends
  as `aborted` at its step end; a join ends at once. The cancel reaches the run's child walks.
- A cancelled run starts no follow-on. For a walk that can pause, its plan goes to the state
  that a check-in abort gives today; for a walk that never pauses the plan stays approved
  and the person can start again (owner ruling A5, 11 December).
- A repeated cancel, or a cancel of a run that has ended, answers 202 with the run as it is.
- **The flag holds its reason, and cancel wins.** If a cancel and a deploy stop are both set,
  the run ends as `aborted`. A claim reads the flag first, so a cancelled run whose worker died
  is ended, not run again. A deploy stop is cleared when the run is claimed after the deploy.
- A deploy stop waits for a step end only as long as the drain (A12); then the process stops
  and the run resumes from its last finished step.

### S3. Errors (public)

- "Busy" is HTTP 503 in the existing error envelope, code `busy`, with a `Retry-After` header.
  It is used when the server cannot get a database connection in time (D2), and when a write
  to a task's event log waits more than 5 s (D4).
- A firewall block answers 429 with `Retry-After`, and carries the cross-origin headers that
  let the browser read it (L5).
- No new error shape. No message text changes for existing codes.

### S4. Routes that waited on a model (public, J1)

- Each route under J1 changes once, to 202, and answers 202 whenever the request needs a
  model call. The plan patch answers 200 with the plan when the edit needs none (owner ruling
  A7); the missing-paper route answers 201 with the record and a job id (owner ruling R3).
  The plan lists the routes.
- The job is stored before the 202 is sent. Its result arrives on the task's event stream as
  a frame; most are new frame types, listed with their fields in plan § 2. A failure arrives
  as a frame too. One result is for the caller alone (the free-text check-in compile): its
  frame carries ids only, and an owner-only request returns the result.
- The job runs in the API process. A process that is asked to stop finishes its jobs inside
  the stop time; a job it cannot finish, and a job of a process that died, is marked failed by
  a sweep, and the stream says so. The browser also stops waiting after a set time and shows
  the same message.

### S5. The event streams (public)

- The task stream's `cursor` parameter and its rule (events with a number above the cursor,
  in order) do not change.
- New event types are additions: `run.queued`, `run.resumed`, and the Theory of change
  progress frames that replace its polls (L1; OD21).
- **A user stream (N26):** one new route gives a signed-in user the status changes of the
  runs they started. It carries ids, the capability and statuses only. It has no cursor: on connect it sends
  the user's active runs as they are, then changes. Access to each task is checked before each
  frame, as on the task stream.
- A user may hold 10 streams at once on one API process; a tab over the number gets 429 and
  falls back to a slow timer.
- **Versions.** At most two releases run side by side (A12). So a shape may gain a field or a
  value in a release, and the release before must ignore what it does not know. A change that
  cannot follow this rule takes the full-stop deploy. The first deploy of this task is one (A14).

### S6. API to worker (internal)

- **One authority:** the run's own row is the queue entry. The other queues that exist today
  (Theory of change checks and continuation requests, both kept as events) are replaced by it
  (§ S1, table). There is no message queue between the API and the workers.
- **Claim:** one statement picks the next run that is `queued`, or whose worker's lease ran
  out, and writes the owner and the new fencing number. The deployment ceiling is checked under a
  lock in the same transaction (B9).
- **Two numbers, two jobs.** The fencing number rises at every claim. The crash-resume count
  rises only when the claim follows a lease that ran out (A10).
- **Fencing:** every write path of A3 carries the fencing number its worker claimed, and is
  refused when the run's number has moved on.
- **The lease** is the worker's heartbeat, read on the database's clock (plan Decision 2).
  No worker updates a run's row between its claim and its end, except the walk's own
  `run_state`; a waiting check may be added to its payload (owner ruling A4, 11 December).
  The lease length and the
  heartbeat interval are settings. A lease cannot run out while the database could not be
  reached (A4).
- **Workers have a heartbeat row of their own.** It defines a live worker (B6) and is the
  worker's health check (A16).
- **A step can end in three ways:** done, failed, or not known (the worker died). "Not known"
  is resolved by running the step again (A9).
- **Task protection is best effort:** a failed protection call is logged and counted; it never
  fails a run.

### S7. Notices and live ticks (internal)

- A notice carries ids only: the task, and the event number, the tick id or "access changed".
  It is never the data.
- **Events** stay in the event table; a stream reads them from there.
- **Live ticks** are written to a tick store that is not the event log. A tick is small and
  short-lived: the store keeps the latest tick of each kind for a run, and the growing lists that
  a late browser gets today (search queries, citations, source notes); it removes them when
  the run ends. A stream reads a tick by its id, after the access check.
- A lost notice loses nothing durable: each stream also reads the event table on a slow timer
  (60 s, owner ruling of 11 December on item 31). A lost tick is replaced by the next one.
- Each API process holds one connection that listens, apart from the pool.

### S8. Settings (internal)

- Every P1 setting is read once at start, at the edge, and checked there. A missing setting
  takes the code default; a value that is not valid stops the process at start with a clear
  message. Code inside the process trusts the values.

## Amendments from the plan (owner, 9 December)

The plan's grounding in today's code and its two reviews changed 21 points of this contract.
The owner approved them with the plan; each is applied in the text above. In short:

- **Removed or done:** J2 (already done); the image repository's lifecycle rule (K3); the
  fetch cap of 40 (P2).
- **Lease:** the lease is the worker's heartbeat; a worker stops a run only on a failed fence
  check (A3, A4, § S6). A5's bound is 2 minutes with two or more workers and 4 with one.
- **Shapes:** each start route keeps its own shape (S1); new frames and routes are fixed in
  plan § 2 (S4, S5); `stage.restarted` and the status `cut` (A11); the user stream carries the
  capability and has a cap of 10.
- **Schema:** the full list is plan § 3.
- **Tokens:** the day's figure comes from AWS's account metric (E9); a stale figure opens the
  guard (E10); the five uncapped call sites get a cap (E5).
- **Other:** the API scales on processor load (B7); 429 is retried (L3, L5); two new needs
  (L12, L13); the staging deployment may use a role with no stored key (E7); the existing Omni
  space is adopted (G6); more named actions by hand; the early pull request and the soak and
  date rule (OD12); D10's text.

## Contract review: findings and what was done

A fresh reader with no context reviewed draft 2 on 9 December (33 findings; the record is in
`research/`, not committed). "Taken" means draft 3 changed as the finding asked.

| # | Finding | Done |
|---|---|---|
| 1 | Live ticks carry content, so "ids only" and ticks across processes could not both hold | Taken: B3, § S7, a tick store (OD19) |
| 2 | One attempt number did two jobs; check-ins and deploys would end healthy runs | Taken: fencing number and crash-resume count (A10, § S6) |
| 3 | Resume had no stored state, no stored hand-over to follow-ons, and left step attempts open | Taken: A6, A7, A8; ADR 0025 decisions 3 and 5 named |
| 4 | Nothing said what happens at the daily token cap; three attempts make a throttle fatal | Taken: E10 (already ruled in), E1's 90 s for throttles, a stop condition for E8 |
| 5 | "One setting away" was not a way back from most of the change | Taken: A14, A18 |
| 6 | Rolling deploys with long-lived workers put many releases side by side | Taken: A12, A13, § S5 "Versions"; OD16 |
| 7 | Lease rules missed a database outage, a starved renewal and a worker that keeps working | Taken: A3, A4, § S6 |
| 8 | Start surfaces, existing queues and the limit for each person were not mapped | Taken: § S1 table, C1, C2; ADR 0045 decision 1 stands |
| 9 | Cancel left states and races open | Taken: § S2, A15 |
| 10 | The share of a limit by worker count was not defined and could pass the limit | Taken: B6, B9. The simpler choice (a fixed worker count) was not taken: the owner ruled autoscaling in. |
| 11 | Short transactions remove the atomic step that resume and the cut-off rely on | Taken: A9's order after D3, D7's order, D10 |
| 12 | Stream access checks, B2 and S7 disagreed; the user stream was not defined | Taken: B2, B4, § S5, § S7; OD20; SC8 |
| 13 | The API is not free to stop once J1's work runs in it | Taken: § S4, J1 |
| 14 | Staging is not test data only | Taken: OD17, OD18 |
| 15 | The load test could not measure several things it was the named check for | Taken: H0 to H6, "steady" defined, L11 for browser counts |
| 16 | A firewall block has no cross-origin headers, so the browser hides it | Taken: L5, § S3 |
| 17 | Lower `max_tokens` can cut answers | Taken: E5, H6 |
| 18 | Spec and ADR conflicts not listed | Taken: SC7 to SC10, the ADR 0054 paragraph |
| 19 | Hard gates touched but not listed | Taken: the gate table |
| 20 | Open cases in the deploy order | Taken: A13, A14, A16, H0 |
| 21 | The contract broke its own numbering and wording rules | Partly taken: need group F is now P; terms added; A and B split to one invariant each; N21, N22, N25 have needs (L10, L11). Some needs in D, E and G still hold several clauses; the rubric checks each clause. |
| 22 | Group I wording allowed steps that cannot be undone | Taken: a person runs each step; closed list; recovery windows |
| 23 | Several tabs with two streams each | Taken: § S5, a number of streams for each user |
| 24–33 | Ten minor findings | Taken in place: A11, C5, C6, D4, E1, § S1's migration check, provisional alarm thresholds (below), OD21, A18's test shape. F1's label is corrected below. |

Two corrections to facts: F1's overlap is measured, but the old process's exact stop time was
inferred. F27's claim that a blocked stream "stops for ever" is read from code and not tested
(L5 tests it). Alarm thresholds for the queue and the workers are provisional until H3 (G2, G9).

## Rulings on found items

The lead left these out of draft 1 on its own judgement. The owner ruled on 9 December.

| # | Item | Ruling | Now |
|---|---|---|---|
| N1 | A worker service | In | A1–A4, B7–B9 |
| N2 | Automatic resume | In | A5–A11 |
| N3 | The database tells the event stream of new events | In | B2–B4 |
| N4 | A stop flag | In | A15 |
| N5 | Long model routes answer at once | In | J1 |
| N6 | Server keep-alive | In | J2 |
| N7 | Pages and task list in SQL; indexes | In | D9 |
| N8 | Chat streams leave the thread pool | In | J3 |
| N9 | A shared budget of tokens a minute | Later; decide from H3 | `deferred.md` |
| N10 | First service targets | In | G9 |
| N11 | Scheduled jobs as a Lambda | In | K1 |
| N12 | A lease on migrations | In | A13 |
| N13 | A limit for each site shared across fetch copies | Only if 429s rise at a fetch cap of 40 | P2 |
| N14 | A cap check when a paused run resumes | In | C2 |
| N15 | One fan-out and retry helper | In | E1 |
| N16 | ARM processors | Later | `deferred.md` |
| N17 | S3 gateway endpoint | In | K2 |
| N18 | JSON platform logs, engine pin, image clean-up | In | G5, K3 |
| N19 | Database reader; connection proxy; database savings plan | Not now (owner, 9 December) | OD3 |
| N20 | Bedrock batch mode | Not now | — |
| N21 | Load heavy screens only when opened (the Theory of change canvas, image export, legal pages); drop the unused `recharts` package | In (owner, 9 December) | L10 |
| N22 | Fonts as `woff2` with a preload; check that production serves them | In (owner, 9 December) | L10 |
| N23 | Each stream frame re-renders every part of the page that reads the stream | Measure with a trace first; in only if the trace shows it (owner, 9 December) | — |
| N24 | Long lists render every row | Later (owner, 9 December) | — |
| N25 | A measured audit of page speed on staging (Lighthouse, request logs for each tab) | In (owner, 9 December) | L11 |
| N26 | One stream for each signed-in user that carries the status changes of all their runs. It replaces the 15 s polls for finish alerts and for task lists, which no task stream can cover. A new public route | In (owner, 9 December) | L1, S5 |
| N27 | One stream shared by all of a user's browser tabs; a managed service that holds the connections (AWS AppSync Events or API Gateway WebSockets) | Later (owner, 9 December) | — |

## Production and staging

Rule 1: both run the same code paths; only sizes and counts differ. Rule 2: staging grows only
for a test window.

| Item | Production | Staging |
|---|---|---|
| Writer class | 8 GiB class (OD3) | Same class during H3, then the small class |
| Database reader | OD3 | None |
| Workers | Autoscaled, 1 to the H3 figure (OD6) | Autoscaled, 1 to 2 |
| API processes | Autoscaled, 1 to 2 (OD6) | 1 to 2 |
| Task protection, rolling deploy, rollback | Yes | Yes |
| Worker cap, pools, shared limits, fetch cap | From H4 | Lower values, chosen in the plan |
| Alarms that notify | All of G2 | Failed deploy and dead-letter queue |
| EMF metrics, dashboard, lock-wait log | Yes | Yes |
| Tracing and CloudWatch Omni | On, with prompt text (OD7, ruled 11 December) | On, with prompt text |
| Bedrock account | Its own | The staging account, with developer keys |
| Load test | Never | Yes, with stubs |

## Found in production, for the owner now

These do not wait for the build:

0. Ask AWS to raise production's daily token cap and its function-copy limit (E8). An answer
   can take days.
1. One message sits in production's dead-letter queue since about 1 December. One document
   failed its fetch twice; someone should read why.
2. The account has no budget, and model spend for 1 to 8 December (259 USD, all environments)
   passed all of November (236 USD). A budget alert takes minutes to set by hand; G4 replaces
   it in code.

## Owner decisions

The owner decided every row on 9 December. Where a row lists options, the first (in bold) is the one taken, except OD18.

| Id | Decision | State | Options and effect |
|---|---|---|---|
| OD1 | Capacity target | Decided 9 December: as recommended | **25 runs at once in production, 30 proven on staging** · another number. |
| OD2 | How a deploy spares a run | Decided 9 December: as recommended | **Workers finish their runs under task protection; resume is the net for a crash, a forced stop and a full-stop deploy (A5, A12).** Draft 3 adds a limit to the drain; see OD16. · Stop and resume on every deploy: simpler deploys, but each deploy repeats the step in progress of every run, with its model calls. |
| OD3 | Database | Decided 9 December: as recommended | **Production writer `db.t4g.large` (8 GiB, +52 USD a month); no reader, no proxy, no savings plan now.** Risk noted at the plan gate: that class may hold about 58 to 70 connections before free memory passes its floor (inferred), so 30 runs may not fit; H4 measures it and the owner rules. · `db.r7g.large` (16 GiB, not burstable, +168). · A reader is a standby copy: if the writer fails, service is back in about a minute, not several; it about doubles the instance cost. · A connection proxy (RDS Proxy, +25) lets many clients share few connections; the owner chose a larger database first. · A savings plan is a discount for a one-year commitment; sensible after the class is settled. |
| OD4 | Staging and local Bedrock calls move to the staging account (E4) | Decided 9 December: as recommended | **Yes.** A runtime egress change. Staging keeps default quotas. |
| OD5 | Live progress across processes | Decided 9 December (N3 in) | The database's notify channel. |
| OD6 | Process counts in production | Decided 9 December: as recommended | **Workers: smallest 1, largest from H3. API: smallest 1, largest 2.** · smallest 2 for either, so that one failed process does not stop that service. A worker of today's size costs about 98 USD a month for the hours it runs; the API process can be smaller once it runs no walks, and the plan sizes both. |
| OD7 | Tracing and CloudWatch Omni | Decided 9 December: staging in this task, with prompt text. Production ruled 11 December: on, with prompt and answer text, after the hand actions in the production account listed in `verification.md` | Before production with prompt text: users' questions and document text would be stored in CloudWatch, and Omni's AI features may process them in other EU regions. That needs a ruling on retention and on who can read it, and a check against the privacy notice and the data protection record. |
| OD8 | Short transactions for synthesise, extract and the ingest wait | Decided 9 December: as recommended | **In, built last in group D.** |
| OD9 | Where alarms go | Decided 9 December | Email to the owner; no Slack channel for now. |
| OD10 | Spend and window for the load test | Decided 9 December: as recommended | **Up to 100 USD of real model calls (two or three real runs of each capability); staging at production size for up to 2 days.** |
| OD11 | Order against task 073 | Closed | 073 merged on 9 December. |
| OD12 | Order of production changes | Decided 9 December: as recommended | **One build before 14 December. Production changes go out in order of risk:** account and config changes first (E4, E7, E8, D1, D2, D8, G), then the code with worker mode `in_process` and resume off (A18), then resume on, then the worker service, each after its part of H3 passes. The first code deploy is the full-stop deploy of A14. Added at the plan gate: the account and config changes are reviewed and merged as their own pull request, ahead of the rest. **Soak and date rule:** staging runs the new code with its real users for at least 48 hours before production's first code deploy; that deploy does not go out in the 48 hours before 14 December or on the day; if it is not ready, production runs today's code on 14 December with the config changes and its own Bedrock quota. The order is about risk, not build time. The waits that the build cannot shorten: the owner's gates, AWS's answers (E8), the load test (about half a day), a quiet hour for the database. |
| OD13 | Schema changes | Decided 9 December: as recommended | **Approve in principle:** the queue, owner, lease and resume count for a run; the stop flag; indexes (D9). The plan names the exact tables and columns. |
| OD14 | Firewall limit for each address (C7) | Decided 9 December: as recommended | **Measure in the browser session (L11); raise the limit only if group L does not bring use under 50%.** |
| OD16 | A limit on the drain (A12). OD2 said workers finish their runs. A run can last 90 minutes, and an assessment waits on its children for up to 12 hours; with no limit, several releases run side by side after a few pushes. | Decided 9 December: as recommended | **A drain of 30 minutes in production and 5 on staging; a run still going then stops at its step end and resumes.** Staging then exercises resume on most deploys, which tests it every day. · no limit, and every migration must work with every release that still holds a run. |
| OD17 | Where the load test runs (H3). Staging has 44 signed-up users and self sign-up is on. Stub mode is for a whole process, and stub runs must not write into stores that real tasks share. | Decided 9 December: as recommended | **A temporary copy of the stack in the staging account, built from the same CDK code, sized as production, removed after.** No staging user is touched. If the CDK code cannot make a second copy in one account without large changes, the plan says so and this reopens. · staging itself in stub mode for a set window, with its users told. |
| OD18 | Prompt text in staging traces (G6). Staging is not test data only: 44 people have signed up. | Decided 9 December: prompt and answer text is traced for all staging runs, real users' included | The lead had recommended text for test users only. Staging users' questions and document text are then stored in CloudWatch in the staging account, and Omni's AI features may process them in other EU regions. Production: see OD7 (ruled 11 December). |
| OD19 | The tick store (B3) and the columns on the run's row (S1, S6): schema changes beyond OD13's list. | Decided 9 December: as recommended | **Approve in principle:** a tick store, a worker heartbeat, who started a run, its start surface, its trace id, its first claim time, the fencing number and the crash-resume count, a guard against a double acquire. |
| OD20 | Access checks on streams (B4). Today a stream checks access every 0.4 s. | Decided 9 December: as recommended | **Check before every frame, and at once when access changes (a notice); the slow timer is the net.** The worst case for a removed user is the slow timer (60 s since the owner's ruling of 11 December on item 31) if a notice is lost. |
| OD21 | Theory of change is a colleague's capability. L1 replaces its 3 to 5 s polls with stream frames, and S1 moves its own queue of checks into the one queue. | Decided 9 December: the owner discussed it with the colleague; go ahead | Theory of change progress moves to stream frames and its checks move into the one queue. |
| OD15 | Developer keys | Decided 9 December: a long-term key for each developer, with an end date of 90 days | — |

## Spec items

SC1 to SC10 were accepted by the owner on 9 December. Each is applied in the build, in the same commit as the
code that makes it true, with a line in `docs/specs/log.md`. Until then the specs describe
the system as it runs.

| Id | Spec | Change |
|---|---|---|
| SC1 | `web-api.md`, "one API instance" and the deploy rule | The API is one or more processes and runs no walk. The worker service is named. The deploy rule becomes A7. |
| SC2 | `web-api.md`, 409 `capacity` | A start is accepted and waits (C1). 503 "busy" is added (D2). Long model routes answer at once (J1). |
| SC3 | `execution-orchestration.md`, interruption and resume | A run whose worker is lost resumes by itself from its last finished step, at most 3 times, and the resume is an event the user can see (A5, A10, A11). "Single active writer" is replaced by the ordering rule of F9. The stop flag is added (A8). |
| SC4 | `execution-orchestration.md`, new section | The capacity target, the worker cap, the deployment ceiling and the limits as settings for each environment. |
| SC5 | `prompting.md`, three attempts | The wait rule of E1 is added. |
| SC6 | `data-flow-queued-ingest.md` | Group id for each run (C6); the fetch cap is a setting. |
| SC7 | `web-api.md`, the run status list and the stream's frame table | `queued`; the claim time; `run.queued`, `run.resumed`; the Theory of change progress frames; the user stream (S5). |
| SC8 | `web-api.md`, stream re-authorisation (task 033) | The check runs before every frame and when access changes, not on a 0.4 s read (B4, OD20). |
| SC9 | `web-api.md`, deployment posture | Three services and their deploy order; the continuation drainer and the startup sweep are gone (A13, S1). |
| SC10 | `data-flow-queued-ingest.md` (an input to the data protection record) | The message carries a trace id and a group id; an S3 gateway endpoint and a test bucket exist; log lines carry an opaque user id; pruning runs on a schedule. |

Five ADRs record the decisions (owner, 9 December: more than one, because the task changes
much infrastructure): 0054 (runs in a worker service: the queue, the lease, resume), 0055
(deploys, autoscaling, the first deploy), 0056 (live updates across processes), 0057 (limits,
retries, model quotas) and 0058 (alarms, metrics, tracing, environments). Together they amend ADR 0025: decision 3 (the continuation request as an event, with a
drainer, is replaced by the queue), decision 4 (a resume without the user is now allowed when
it is shown as an event) and decision 5 (context parity is extended to a resume at every step
boundary, A6). It amends 0024 (decision 6), 0026 (decision 3), 0039 (decisions 4 and 13, and
with 13 the retired § 6 of ADR 0001), 0043 (it stays without a workflow engine: the queue is
rows in our database) and decision 10 of the ADR 0051 on assessment reads. ADR 0045 decision 1
stands (C2). It says how it stands to 0038 (decision 5 relies on the 10 s stop time) and to
0053 decision 1 (the overlapping longlist that 073 left to this task rests on D6).

## Scope / Out of scope

- **In:** the worker service and its entry point; `backend/src/policy_atlas/api/` (start and
  stop, `continuation.py`, the start routes, `settings.py`, stream, chat and long model
  routes); `runtime/` (runner, pools, joins, resume); the steps under A9, D3 and D4; `core/`
  (`events.py`, `tracing.py`, engine set-up, liveness); search pacing and retries; read models
  for the pages under D9; `ops/ingest_queue.py`; stubs; `infra/` (both services, target group,
  database, autoscaling, alarms, tracing, endpoints, scheduled function, config files);
  `scripts/deploy.sh` and the deploy workflows; a load script under `scripts/`; the frontend's
  data fetching, stream client, new states and loading (group L); `docs/runbooks/`;
  `infra/DEPLOYMENT.md`; one migration; specs and ADR as accepted.
- **Out:**
  - A connection proxy (decided again from H4's connection figures); a database sequence for event numbers (F9); a limiter driven by
    provider response headers, hedged requests, a streaming watchdog, paid speed tiers (all
    rejected by the owner earlier); a workflow engine or Step Functions (ADR 0043).
  - Timeout values (owner, 8 December). C4 changes where a deadline starts, not its length.
  - Lambda tuning, interface VPC endpoints, a NAT change, Aurora I/O-Optimized: the audit
    found no gain at this size. NAT is rechecked only if H3 trips its stop rule.
  - Model calls, search calls and embeddings as Lambda functions: they only wait on a
    provider, and Lambda bills the wait.
  - Prompts and model routes.
  - N9, N13, N16, N20 as ruled.

## Research and deferred-log coverage

- **Taken in from `docs/deferred.md`** (line numbers from before 073's merge; the plan finds
  each again): pacers for each run; pool and `ASSESS_WIDTH` connections; the transaction held
  when an option is added; the startup sweep; the event-number allocation; `Retry-After`
  parsers; duplicate fan-out and retry code; the chat pending cap; state that blocks a second
  process; live-channel load; `create_run`'s reservation; the deadlock in the archive route;
  the cooperative cancel flag; the cap check on resume; the gap between `component.started`
  and the step transaction; the migration lease; snapshot pruning; no service targets; the
  fetch cap; alarms with no topic. Also every entry that 073 marked "the scaling task".
- **Left on purpose:** assessment time limits (no timeout changes); paging by offset; two
  option walks that each pay for one first read; NAT count.
- **Security review:** H-05, H-13, H-16, M-19, M-21, M-22, M-25, M-26, M-27, M-28, M-29.
- **Verified facts used** (`docs/knowledge/`): `run-executor-capacity-counts-database-rows`,
  `db-row-is-the-single-flight-authority`, `event-log-sequence`,
  `run-status-transitions-emit-run-events`,
  `periodic-job-advisory-lock-own-autocommit-connection`, `mutation-never-fails-after-its-commit`.

## Constraints & approval gates

This task touches these hard gates. Approval of this contract approves each in principle; the
plan names the exact change, and the owner confirms it at the plan gate.

| Gate | What changes |
|---|---|
| Schema | On the run's row: the `queued` status, who holds it, fencing number, crash-resume count, stop flag with its reason, who started it, start surface, first claim time, the stored state, a queue payload. A unique rule for one active parentless walk for each task. On step attempts: the step and its slot, the status `cut`, an index by walk. New tables: workers with their heartbeat, a tick store, jobs for the J1 routes, the day's tokens, the deploy state. Two columns on the Task Agent's transcript. Two triggers for access notices. Indexes that a query plan justifies (D9). The schema goes forward only (A14). The full list is plan § 3. (OD13, OD19) |
| Public interface | § Interfaces S1 to S5 and plan § 2 (the new frames with their fields): the `queued` status and the claim time; no 409 `capacity` on start; `user_capacity` counts queued runs; a cancel route; 503 `busy`; 429 on a firewall block; `run.queued`, `run.resumed` and Theory of change progress frames; the user stream; the J1 routes answer 202. `make openapi-sync` regenerates the client types. |
| Production config | A worker service beside the API and ops services; a small stack for the migration task; autoscaling for API and workers; writer class and parameter group; pools; stop, drain and lease times; deploy configuration; every P1 setting; alarms, budgets, an S3 endpoint, a scheduled function; the firewall's block answer; the NAT instance size with the fetch cap; cross-origin cache time. |
| CI | `scripts/deploy.sh` and the deploy workflows: three services, the rolling deploy, the full-stop deploy (which writes the stop flag to the database), the migration lease. |
| Runtime egress | Staging's Bedrock calls move to the staging account (OD4). On staging, prompt and answer text of all runs go to CloudWatch in the staging account (G6, OD18); on production, to CloudWatch in the production account (OD7, ruled 11 December). No new provider. |
| Dependencies | OpenTelemetry packages and the CloudWatch agent as a sidecar container (G6). A newer `aws-cdk-lib`, if the plan picks the upgrade for H0. `recharts` is removed and font files change format (L10). Nothing else: the queue is rows in our database, and the load script uses what is installed. |
| Auth and secrets | The user stream and its access rule (S5). Stream access checks change (B4, OD20). Test users for the load test, with a lifted limit (H2). IAM identities with long-term Bedrock keys in the staging account (E7, OD15), and the staging Bedrock key in the app secret (replaced on 11 December by the owner's rulings: in both environments the app makes a short-term key from its task role, and no key is stored). IAM permissions for task protection and the scheduled function. |

Nesta AWS rules that bind this task (skill `nesta-aws-infrastructure`):

- All infrastructure changes are CDK in Python. Nothing is set by hand in the console, so
  staging can be rebuilt from the templates. The exceptions are named: the budget alert the
  owner may set by hand before G4 lands; the removals of group I; Bedrock keys for developers;
  the Parameter Store value with the alarm address; a test firewall rule for the L5 probe; new
  rights on the GitHub deploy role; turning on cost tags; single sign-on for Omni.
- Settings for each environment go in the config files beside `infra/app.py`, never in the CDK
  context. A new stack reads another stack's values from Parameter Store.
- Secrets stay in Secrets Manager. GitHub Actions keeps its OIDC sign-in. Production deploys
  stay started by a person, after the release is checked on staging.
- Staging is sized for the lowest cost. Production is sized for low cost only as far as users
  do not feel it.
- The DevOps engineer is asked before: the CDK upgrade, any change at the AWS Organization
  level (a link between accounts, single sign-on for Omni), and each removal step of group I.

Other constraints:

- No handling of old stored data beyond the one migration. Frontend and backend deploy together.
- A change that adds structure to save seconds or cents is not taken; it is listed as found.
- Limits are set from staging measurements, never from a laptop.
- Each change made for speed or load has a number before and after, measured the same way. A
  change that does not move its number is reverted, and `verification.md` lists it with the
  kept ones, so that nobody tries it again.
- The load script and the stubs stay in the repository as a check that can run again before a
  large release.
- The risk of this task is that it changes how every run executes, days before the wider
  access. The answer is A18's three settings, with their stated limits, the order of OD12
  and the load test, not a smaller scope.

## Public / private boundary

Public: code, config without account ids or email addresses, the contract, plan, rubric, ADR
and a results summary with no account ids, addresses or user data. Private (gitignored
`research/`): raw CloudWatch exports, probe output, load-test raw files, anything that names
an account, a key, a person or an email address.

## Model route

No route change and no change to the text a model sees. Staging's Bedrock identity changes
account (OD4). Stubs stand in for models in the load test. 60 prompt files were re-pinned:
the owner added the rename of the model call sites to the Responses vocabulary (9 December),
and the E5 caps are constants in hash-pinned files. `verification.md` (Review handoff) holds
the proof that no provider request changed.

## Disciplines binding this slice

- Don't flatten status. Model only what behaves: a setting that no environment sets
  differently is not added.
- Honest absence: a limit that was not measured is written as not measured.
- Leave deferred seams in [docs/deferred.md](../../deferred.md), each with its measured number.
- One change, one cause: a load-test failure is traced to a need above before code changes.

## Stop conditions

- H0 answers "no" for a behaviour that OD2 or OD16 depends on.
- AWS answers "no" to a higher daily token cap (E8). The owner then rules on what the cap
  allows on 14 December, before the other capabilities are turned on in production.
- A step cannot be made safe to run again (A9), a run's state cannot be stored or rebuilt
  with proven parity (A6), or a step cannot keep its behaviour with short
  transactions (D3).
- A load step trips a stop rule that no need above explains.
- The 30-run step cannot pass on the OD3 database class.
- Any change to a gate that the table above does not list.

## Acceptance checks

- `make verify` green. Full verify at the build-open baseline, after each schema or runner
  phase, and at the exit.
- Deterministic tests, one for each clause of each invariant that code can prove. Where an
  invariant has more than one clause, the rubric gives each clause its own check.
- No AI evaluation is added. E5 and D3 could change answers, so H6 reads real reports against
  the same questions before this task.
- **Live check (scope pinned):** the H3 load test on staging is the live check for groups A
  and B, for C6, D1, P2, G and the capacity target. It includes a deploy, a killed worker
  and a scale-down under load. Wall time about half a day. Before it, one real run of each
  capability on staging proves the changed code end to end, with a resume forced in one of
  them. No live check runs on production; production gets the rollout below.
- **Production rollout (the owner runs or approves each step):** in the order of OD12. Each
  step has a named way back in the plan (Tier 4 rollback plan); the way back from the worker
  service is A18's settings. An older image is never the way back (A14).

## Verification evidence expected

In [verification.md](verification.md): the H0 probe answers; `make verify` output; the test
names for each invariant; the A4 list of steps with their proofs; the load-test results table
for each step with the stop rules and their peak values, read back from the saved file; the
deploy, killed-worker and scale-down records (runs before, runs after, time to resume, steps
repeated); weighted tokens for one task of each capability and the runs a day the cap allows;
the settings chosen and the step they came from; `cdk diff` for staging and production; a
received test alarm; the Omni parity record; AWS's answers (E8); each removal step of group I;
known gaps; what went to `deferred.md`.

## Risk tier & review focus

**Tier 4**: schema, production config, public interface, CI and the deploy path. Contract-stage
and plan-stage adversarial reviews, a security lane, human-approved plan, ADR, rollback plan.

Focus: a run lost, run twice or resumed into wrong data; two processes that disagree; a write
lost when a transaction is split; the queue's stored state against what the user is told;
limits that are settings in name only; a load test that proves less than it claims.
