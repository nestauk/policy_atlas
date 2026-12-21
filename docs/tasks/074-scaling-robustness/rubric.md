# Rubric: 074-scaling-robustness

The task is **done only if every box holds**. Ids and terms are those of
[contract.md](contract.md) § Numbered needs and § Terms. "Test" means a committed test at a
public boundary. "Load test" means the H3 run on staging, with the number read back from the
saved results file. "Staging" means a check on the staging account, recorded in
[verification.md](verification.md).

## Core

1. [ ] Implementation satisfies [contract.md](contract.md).
2. [ ] `make verify` passes; the declared live check (H3) passed.
3. [ ] No approval-gated change beyond the contract's gate table.
4. [ ] No generated file or secret edited by hand (`make drift-check` green after `make openapi-sync`).
5. [ ] No test deleted, skipped or weakened unless its behaviour stays covered and the review confirmed it.
6. [ ] Verification evidence recorded in [verification.md](verification.md).
7. [ ] Known gaps and deferred seams listed in [docs/deferred.md](../../deferred.md), each with its measured number.
8. [ ] Review stack for Tier 4 ran, or a skip is justified in writing.

## A. Runs survive deploys, crashes and scale-down

- [ ] **A1** Test: with worker mode `service`, a start creates a `queued` run and the API process executes no walk; a worker executes it.
- [ ] **A2** Test: two workers on one database claim different runs; neither acts on a run whose live lease is the other's. A process that starts marks no live run interrupted.
- [ ] **A3** One test for each write path (state rows, event append, live tick, an item-by-item save, a fetch-queue message, the write that ends the run): a worker whose lease was taken over is refused. Test: a worker stops a run, a child walk included, when a fence check fails, and in no other case; a worker that cannot reach the database starts no new model call.
- [ ] **A4** Test: the database is unreachable for longer than the lease; no run is resumed when it returns. Load test: a writer restart caused 0 resumes.
- [ ] **A5** Test: a run whose lease ran out is claimed again and goes on from its last finished step; no finished step runs again. The same for a child walk, with finished children kept. Load test: time from a killed worker to the new claim is under 2 minutes with two or more workers, and under 4 with one.
- [ ] **A6** Test, for each capability and each step boundary: a run stopped there and resumed gives the step the same context as a run that was never stopped.
- [ ] **A7** Test, for each follow-on: a worker killed just after the first walk ends leaves a `queued` follow-on, and a worker runs it.
- [ ] **A8** Test: after a resume no step attempt is left open, and the run's stages show none as started for ever.
- [ ] **A9** `verification.md` lists every step with its cut points. Test for each cut point: the step is stopped there and run again; no duplicate row, no lost row, no second model call for a saved item, no second message for a fetched document. Test: two acquires on one task store one document once.
- [ ] **A10** Test: a run that paused four times, and a run stopped by four deploys, both finish. Test: the fourth claim after a lost worker marks the run interrupted and tells the user.
- [ ] **A11** Test: a resumed run emits `run.resumed`; a stream that reconnects with its cursor gets every event once; the partial output of the cut step does not appear twice. A cut attempt has status `cut` and sends `stage.restarted`. Frontend test: the resumed state shows.
- [ ] **A12** Load test: a rolling deploy at the 20-run step ended 0 runs. Test: a run still going at the end of the drain stops at its step end and resumes; a run in a join stops at once. Staging: after two deploys in a row, no worker of the oldest release is alive past its drain.
- [ ] **A13** `infra/DEPLOYMENT.md` and the spec state the order for the three services. Test: a second migration cannot start while one holds the lease. Staging: the full-stop deploy ran once and every run resumed.
- [ ] **A14** The first deploy was a full-stop deploy with an announcement; `verification.md` records it. No step of the rollout plan names an older image.
- [ ] **A15** Test: a run that sees the stop flag stops at its step end, at a join, and before a claim. The Theory of change stop and the assessment cut-off use the flag.
- [ ] **A16** Staging: an image that fails its health check rolled back with no person involved, for the API and for the workers, with the deferred clean-up on.
- [ ] **A17** Staging: a process with no runs stopped inside 120 s and its traces arrived.
- [ ] **A18** Test, for each of the three settings: the stated effect holds. Staging: production's way back was rehearsed once (worker mode `in_process`, resume off, notify off) and a run passed.

## B. Scaling by adding processes

- [ ] **B1** Test: two starts for one task against two API instances on one database create one run.
- [ ] **B2** Test: a new event reaches a stream on each of two API instances after its notice; with notices off it arrives within the slow timer; between events a stream makes no read other than the slow timer.
- [ ] **B3** Test: a streamed section delta from a worker reaches a browser on an API instance that started after the run; a browser that connects mid-section gets the latest tick of each kind. The tick store holds no tick of a finished run.
- [ ] **B4** Test: a user whose access is removed gets no further frame, tick or event, within 2 s with the notice and within the slow timer without it.
- [ ] **B5** Test: a chat cancel and a plan confirm sent to the other API instance work.
- [ ] **B6** Test, with limits of 5, 4 and 12 and 1, 2, 3 and 5 live workers: each worker's share follows the rule; after a worker joins or dies, calls in flight return within the rule inside one refresh interval. A process's smallest share is the widest call site of its tier (owner rulings A9 and R5), so the limit holds only when it is at least that floor times the number of processes; `infra/DEPLOYMENT.md` states the rule.
- [ ] **B7** Load test: a rise from 10 to 30 runs added workers and the waiting runs started on them; after the runs ended the count fell to the smallest. `cdk diff` shows smallest, largest and rule for both services in each environment. A deploy did not undo a rule's count.
- [ ] **B8** Test: a worker that was asked to stop claims no run and reports itself protected while it holds one inside its drain. Load test: a scale-down under load lost 0 runs.
- [ ] **B9** Test: a worker claims no run over its worker cap. Test: many workers that claim at the same moment never pass the deployment ceiling (100 tries).
- [ ] **B10** Load test: peak database connections at 30 runs, with the largest process counts and a draining worker, stayed under the safe count stated in the plan.

## C. Admission and fairness

- [ ] **C1** Test, for each start surface of the contract's table: it stores a `queued` run. Test: runs are claimed oldest first, and a run that continues after a check-in before new starts; a `queued` run is still `queued` after a restart. A refusal logs its reason. The frontend test shows the waiting state.
- [ ] **C2** Test: the assessment after a longlist and a run that continues after a check-in both go through the queue. Test: a person at their limit with `queued` runs is refused a new start, in the same transaction as the insert; a run that continues after a check-in is not refused.
- [ ] **C3** Test: the start answer and the stored state agree.
- [ ] **C4** Test: a child that waited longer than its deadline in the pool, then ran inside it, is not failed.
- [ ] **C5** Test, with 2 and 3 tasks on a limit of 5, and 6 tasks on a limit of 4: each holds its share, and with more tasks than places none waits behind two turns of another.
- [ ] **C6** Test: each queue message carries its run id as group id.
- [ ] **C7** From L11's browser session: 30 active users behind one address stay under 50% of the firewall limit on every tab (computed from the measured counts), or the owner's ruling is recorded.

## D. Database

- [ ] **D1** Load test: free memory stayed above 1 GiB at the 30-run step.
- [ ] **D2** Test: a pool timeout on a request returns 503 "busy". Load test: 0 pool timeouts at the 30-run step.
- [ ] **D3** Test, for every step: during a stubbed slow call the step holds 0 connections (checked on the pool).
- [ ] **D4** Test: a stop request during a slow step of the same task returns in under 5 s, for the screen, search and `toc_select`. Test: an append that waits past 5 s answers 503 `busy`.
- [ ] **D10** Test: a failed step and a cut step each leave whole items or nothing; a cut-off leaves no partial write that a reader sees as finished.
- [ ] **D11** One test for each of the three faults.
- [ ] **D5** Test: a forced deadlock on a short write is retried and succeeds.
- [ ] **D6** Test: an append that uses up its retries fails the step in the normal way. Load test: 0 allocation failures at the 30-run step. Allocation is still `max + 1`.
- [ ] **D7** Test: the three session timeouts are set on a new connection. The idle-in-transaction one was turned on after D3's test passed for every step.
- [ ] **D8** Staging: a forced lock wait over 1 s is in the database log.
- [ ] **Measured changes** `verification.md` lists each change made for speed or load with its number before and after, kept or reverted.
- [ ] **D9** Each new index has its query plan before and after. Test: each page under D9 runs a fixed number of queries whatever the size of the task, and the task list a fixed number for a page. The migration adds the indexes.

## E. Providers and tokens

- [ ] **E1** Test: a model call that times out is requested at most 3 times by the call layer; the runner runs a step that failed on a timeout once more (owner ruling A2, 11 December). Test: a throttled call keeps trying for at least 90 s with growing waits that differ between two parallel calls, then fails; `Retry-After` is used up to 30 s when sent; the runner does not run the step again for a throttle.
- [ ] **E2** Test: same for a search call, and a connection error is retried.
- [ ] **E3** Test: two request bundles in one worker share one pacer for each provider.
- [ ] **E4** Staging and the local default call Bedrock with an identity of the staging account. The test calls and the retention setting are recorded. A real run on staging passed after the change.
- [ ] **E5** Each call site's `max_tokens` is listed with its largest output over at least 30 traced calls, reasoning tokens included. Caps are loose safety limits and are not tuned to observed output (owner's final ruling, 12 December): no site's cap is below its earlier value, and the sites with no cap have one. Test: a call that ends at its cap fails as a cut answer does today and is counted. The real runs of H6 had 0 such calls.
- [ ] **E6** Test: with three runs in the abstract screen at once in one worker, model calls in flight stay within that worker's share of the tier's limit. `verification.md` lists every fan-out site with its shared limit.
- [ ] **E7** Staging account: the deployment, each developer and evaluations have separate identities with the rights of the contract (the deployment by role with no stored key, or by key, with the test call's result recorded). One day's calls and spend are shown split by identity. No person's name is in the repository.
- [ ] **E8** AWS's answers on production's daily token cap and function-copy limit are recorded.
- [ ] **E10** Test: with the day's tokens above the set share, a start stays `queued` with the reason shown, and a run in progress finishes. Test: a figure older than 20 minutes opens the guard.
- [ ] **E9** The daily-cap figure is read from the account's AWS metric every 5 minutes; its metric and alarm exist. `verification.md` states the runs a day the cap allows for each capability, computed from measured weighted tokens.

## P. Limits as settings

- [ ] **P1** Test: each setting changes its limit; with no setting the limit equals the old constant.
- [ ] **P2** Each production value in `infra/pa_config.json` cites the load step it came from. The fetch cap is 20.

## G. Alarms, metrics and tracing

- [ ] **G1** A test alarm reached the owner's address from each environment. The address is not in the repository.
- [ ] **G2** `cdk diff` lists every alarm of the contract, in its two kinds; staging notifies for two only. Each alarm has its runbook in `docs/runbooks/`. Each notification path was tested once on staging by setting an alarm's state by hand. Each threshold cites the measurement it came from, or is marked provisional until H3.
- [ ] **G3** Test: each EMF metric is written with its value, and no metric has a user, task, run or worker id as a dimension. The dashboard showed them during the load test, with the 95th and 99th percentile of each time. `verification.md` maps each signal to one of the five on-call questions.
- [ ] **G4** Budgets, anomaly detection and log retention exist in both environments.
- [ ] **G5** Test: a log line of a run carries the run id, the trace id, the service name and the environment name; the start and end lines carry the task id, the opaque user id, the capability and the entry point. Load test: the killed worker's runs were found and followed through logs and metrics alone, without reading code.
- [ ] **G6** Staging: one trace follows a run through a worker, its steps and a model call; the fetch function logs the run's trace id (it writes no span, and the start request's trace is not linked: owner ruling, 12 December; the fetch span is in `docs/deferred.md`). A model-call span carries prompt and answer text, tokens, the model and the user id. Production's tracing is on with prompt and answer text (owner ruling on OD7, 11 December), after the hand actions listed in `verification.md`.
- [ ] **G7** The parity record lists each Langfuse feature we use with Omni's answer, the gaps and the measured monthly cost.
- [ ] **G8** Infra test: the synthesised templates carry `Team` and `Project` tags on every taggable resource.
- [ ] **G9** The three targets have the owner's numbers and an alarm each.

## H. Load test

- [ ] **H0** Each probe answer is recorded before group A was built on it.
- [ ] **H1** Test: a stub call waits for its drawn time and each fault switch gives its fault. The stub's median step times are within 25% of the real runs. A stub run wrote nothing into a store that real tasks share.
- [ ] **H2** The script ran from one command, named in `verification.md`, as the test users, with the mix of the contract.
- [ ] **H3** Every step and case of the contract ran, in the environment of OD17, with deploys frozen. Each has its results row, its "steady" figures and the peak value of each stop rule. The worker cap is recorded with what set it.
- [ ] **H4** The 30-run step was steady with no stop rule tripped, or the owner ruled on the shortfall. The results give the times that would size the timeouts and peak connections against the writer's limit.
- [ ] **H5** The named script ran; the test environment or its data is gone, and no row of a real task was deleted.
- [ ] **H6** The real runs are recorded: weighted tokens for each capability, one forced resume in each, the reports read against the same questions before this task. `verification.md` lists what stays unproven.

## Interfaces (contract § Interfaces)

- [ ] **S1** Test: each start route answers with the code and body it had before this task, whether the run is `queued` or `running`; `started_at` is set and the claim time is empty while `queued`. Test: two starts for one task at the same moment give one run and one 409 `run_active`. No start route can answer 409 `capacity`. The migration's pre-check ran on staging and production data.
- [ ] **S2** Test: cancel of a `queued` and of a `paused` run ends it as `aborted` at once; cancel of a `running` run ends it at its step end, ends a join at once, and reaches its child walks; a child walk's id answers 404; a cancelled run starts no follow-on; a second cancel answers 202. Test: with a cancel and a deploy stop both set, the run ends as `aborted`. Test: a cancelled run whose worker died is ended at the next claim, not run again.
- [ ] **S3** Test: the 503 answer uses the existing envelope with code `busy` and a `Retry-After` header.
- [ ] **S4** `verification.md` lists each J1 route. Test for each: it answers 202 whenever the request needs a model call and its job is stored first (the plan patch answers 200 when the edit needs none, owner ruling A7; the missing-paper route answers 201 with a job id, owner ruling R3); a failure arrives as a frame; a job of a stopped process is marked failed and the browser shows it.
- [ ] **S5** Test: the user stream sends a user's active runs on connect and then their changes, and nothing of a task the user may not read. It carries the capability. Test: the 11th stream of a user on one process gets 429. Test: the release before ignores a field and a value it does not know (run against the stored fixtures of that release).
- [ ] **S6** Test: two workers that claim at the same moment never get the same run (100 tries). Test: a claim after a pause raises the fencing number and not the crash-resume count. Test: lease expiry uses the database's clock when a worker's clock is wrong. Test: no worker updates a run's row between its claim and its end, except the walk's own `run_state`; a waiting check may be added to its payload (owner ruling A4, 11 December).
- [ ] **S7** Test: no notice carries content (its payload is ids). Test: a browser that connects late gets the growing lists of the run so far. Test: with notices switched off, a stream still delivers every event within the slow timer.
- [ ] **S8** Test: a setting with a value that is not valid stops the process at start with a message that names it.

## I. The V2 stack

- [ ] **I1** The V2 deploy workflow is off.
- [ ] **I2** Each removal step was run by a person and has its date and its result. The parts removed after the stacks match the contract's closed list. v3 on staging passed a real run after the last step. The account's daily cost before and after is recorded from Cost Explorer.
- [ ] **I3** The QuickSight subscription is gone, its network connections first; the daily cost shows no QuickSight line.
- [ ] **I4** The export bucket is gone, and the record states the reason.
- [ ] **I5** The public bucket is gone.
- [ ] **I6** The six V2 secrets are deleted with a recovery window, after the owner's confirmation on their keys.

## J. Request paths

- [ ] **J1** Test: each route under J1 answers before its model call ends and the result arrives on the stream.
- [ ] **J2** Recorded as done before this task: both values and the Dockerfile line are in `verification.md`.
- [ ] **J3** Test: more chat streams at once than the old thread pool held all make progress.

## L. What the browser asks of the server

- [ ] **L1** Frontend test: with the stream connected, no timer sends a request; with the tab hidden, none does. L11's session: one user who watches a run sent at most 60 requests in 5 minutes on each tab, permission requests included.
- [ ] **L2** Frontend test: a stage frame refetches only the keys of its stage; opening a task fetches each query once.
- [ ] **L3** Frontend test: a 4xx read is not retried, except a 429, which is retried after its `Retry-After`; a 503 with `Retry-After` is retried after that time, at most twice; a failing timed query slows down.
- [ ] **L4** Frontend test: after a thrown read the client reconnects from its last event; a connection that closes at once does not reset the wait.
- [ ] **L5** Staging: what a block does today is recorded first. Then: a blocked address gets 429 with `Retry-After` that the browser can read. Frontend test: the stream shows the blocked state, backs off and reconnects, and treats a blocked permission request as a network failure.
- [ ] **L6** Test: the permission answer carries a cache time of 2 hours.
- [ ] **L7** Frontend test: a hidden tab with no run in progress closes its stream after the set time and reopens at its place.
- [ ] **L8** Test: a JSON answer is compressed and a stream is not.
- [ ] **L9** The design annex exists and each state in it has its frontend test.
- [ ] **L10** The build output shows the heavy screens in their own chunks; `recharts` is not a dependency; production serves the `woff2` fonts.
- [ ] **L12** Frontend test: the agent pane shows the sentence for a conflict code.
- [ ] **L13** Frontend test: an unknown run status shows as in progress, with no error; a tab reloads when the release it sees is newer than its own.
- [ ] **L11** The recorded sessions and the Lighthouse report are in the task folder, with the counts for each tab.

## K. Small infrastructure items

- [ ] **K1** Staging: the scheduled function ran once and its result is recorded.
- [ ] **K2** `cdk diff` shows the S3 gateway endpoint.
- [ ] **K3** The engine pin matches the live version.

## Nesta AWS rules

- [ ] `cdk diff` is empty on staging and production after the last deploy, and `verification.md` lists every action taken by hand (the contract's named exceptions and nothing else).
- [ ] No new setting is in the CDK context, and no new cross-stack reference exists.

## Soak and date (OD12)

- [ ] Staging ran the new code with its real users for at least 48 hours before production's first code deploy, and that deploy did not go out in the 48 hours before 14 December 2026 or on the day. The dates are recorded.

## Specs and ADR

- [ ] Each accepted spec item (SC1–SC10) is applied with a line in `docs/specs/log.md`; none other.
- [ ] ADRs 0054 to 0058 are Accepted with the sign-off date, and each names the ADR decisions it amends.
