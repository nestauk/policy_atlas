# ADR 0057 — Limits as settings, a fair limiter, one retry layer and model quotas

- **Status:** Accepted — 2026-12-09 (owner, task 074 plan gate).
- **Date:** 2026-12-09
- **Task:** [074-scaling-robustness](../tasks/074-scaling-robustness/contract.md) (contract draft 3 with the plan's
  amendments, and [plan](../tasks/074-scaling-robustness/plan.md) draft 3, both approved on 2026-12-09)
- **Builds on and amends:** [ADR 0039](0039-options-scoping-longlist-option-searches-and-option-records.md) decision 4 and
  decision 10 of [ADR 0051](0051-options-scoping-assessment-reads-without-embedding.md) (widths
  as code constants) · [ADR 0043](0043-queued-ingest-document-store-sql-retrieval-step-timeouts.md)
  (three attempts; step timeouts: both stand).
- **Sister records of the same task:** ADRs 0054 (runs in a worker service), 0055 (deploys and
  scaling), 0056 (live updates across processes), 0057 (limits, retries and model quotas),
  0058 (alarms, metrics, tracing and environments).

Acronyms: ADR is an architecture decision record. API is the web server that answers the
browser. A walk is one execution of a chain of steps; a run is a walk that a user started; a
child walk is started by another walk and joined later.

## Context

- Shared pools serve first come, first served, and slots go to the task with most waiting
  threads. Five options at once took 20 to 24 minutes each; staggered, 12 to 13.
- Only two limits bound model calls across a process. About 20 fan-outs build their own pool
  for each call, so calls in flight grow with the runs.
- A model call retries three times with a fixed one-second wait, and two more layers can retry
  the same call: up to 12 requests, in step.
- One AWS account served production, staging, laptops and evaluations. Production's own runs
  were 16% of its tokens in 30 days. The account has a cap of tokens for each day across all
  models, and Bedrock holds a call's whole output cap against the quota while the call runs.

## Decisions

1. **Every limit is a setting** with a value for each environment, read once at start. The
   code default is the value before this task. Production's values come from a load test.
2. **One fair limiter.** Each model tier has one limit of calls in flight for the deployment.
   A worker's share is the larger of the limit divided by the live workers and the widest
   single call site, so one run alone is never slower than before. The settings check refuses a
   limit that the largest worker count could pass. Inside a worker, tasks take places in turn.
   A walk never holds a model slot while it waits on child walks.
3. **One retry layer.** A timeout or connection error: three attempts, as before. A throttle:
   growing waits with a random part for at least 90 seconds, because the quota window is one
   minute. Outer layers stop retrying the same error.
4. **One pacer for each search provider for each worker,** at the deployment rate divided by
   the live workers.
5. **Each environment has its own Bedrock account.** Staging and local work use the staging
   account. Each developer has a key of their own there, and evaluations have one.
6. **Output caps follow measured output.** Each call site's cap is at most twice its largest
   output over at least 30 traced calls.
7. **A guard on the day's tokens.** A scheduled function reads the account's own AWS metric
   every five minutes. Above a set share of the cap, new runs wait and runs in progress
   finish. A figure more than 20 minutes old opens the guard and fires an alarm.

## Consequences

- With many workers each share is small; the largest worker count and the limits must be set
  together.
- A throttled call can hold its slot for 90 seconds; that is the back-pressure.
- Staging keeps default quotas; a raise must be asked for each account.
- Which clock defines the cap's day is not known; the UTC day is used until AWS answers.

## Rollback

Each limit has its old value as default. The guard has a setting for its share; a share of
100% turns it off.

## Alternatives considered

- **A fixed number of workers and a static share.** Simpler; rejected because the owner
  ruled autoscaling in.
- **A limiter driven by the provider's response headers, hedged requests, paid speed tiers.**
  Rejected by the owner earlier.
- **A budget of tokens for each minute.** Deferred until the load test shows a need.
- **Our own count of tokens for the day.** It misses what other users of the account spend.
