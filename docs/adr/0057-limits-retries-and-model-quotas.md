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

## Amendment, 2026-12-10: as built

Recorded at the end of the build, from [the build record](../tasks/074-scaling-robustness/verification.md) (flagged deviations and the
owner's rulings). The decisions above stand except where a point below says otherwise.

- **The limiter (decision 2)** lives in the core package (which cannot import the runtime)
  and gates at the shared call seams (each model call attempt, the streamed answers, the
  embedding requests), not through one fan-out helper. A call keeps its place across its
  attempts and throttle waits; the chat and Task Agent streams hold one for each attempt. A
  process's share is the limit divided by the live processes, API and workers both counted,
  never below the widest single call site of the tier, from a hand-kept table. Contract B6
  said the floor was 1; the owner accepted the decision's rule, so with many processes the
  shares can add up to more than the limit (the provider's throttle and the retry layer
  bound the rest). The start check against the largest worker count is not built: there is
  no setting for that count. Inside a process the task that holds the fewest places is
  served first, then turn order (turn order alone failed the fairness figures). The tiers are `fast`, `standard`,
  `frontier` and `embed`. The model-call limits have no value in any environment until the
  load test sets them, so the limiter is off until then.
- **One retry layer (decision 3).** The call layer sends a call at most three times after a
  timeout. The runner's second try of a whole step does not run after a throttle, but still
  runs after a timeout, so a step can send up to six requests (owner ruling: that second try
  saves a run from one bad minute at a provider). The 90 s throttle budget is not shortened
  by a step's request time limit. A call a person is waiting on inside a request gets 20 s.
  A throttle that arrives in the middle of a streamed answer is classed as a throttle and
  retried when no text has reached a person.
- **Output caps (decision 6)** are loose safety limits, not tuned to observed output (owner's
  final ruling, 12 December, which replaces the rule of "at most twice the largest output"):
  no call site's cap is below its earlier value, and the four sites that had no cap
  (synthesis, ranking, the grounding judge, theme grouping) have 16,384. A call that ends at
  its cap is logged and counted. A cap is lowered only with measured quota evidence.
- **The token guard (decision 7)** opens when there is no cap, no row for today, or a figure
  more than 20 minutes old; otherwise new runs wait while the day's weighted tokens are above
  the set share of the cap. The cap is set in both environments' config from the first deploy
  (staging's figure is larger than production's; the owner confirmed both on 11 December). The
  stale-figure alarm also fires when no figure arrives at all.
- **Added at the build's end.**
  - **The floor table (decision 2).** Each tier's figure equals its widest single fan-out
    (a test checks it both ways): `fast` 48, `standard` 16, `embed` the route's embedding pool
    width, and `frontier` 1, because every frontier step sends one call at a time.
  - **Fair turns on the three walk pools (decision 2).** The option-search, Theory of change
    item-search and assessment pools admit child walks through the same fair limiter, keyed
    by task (owner ruling). Each submitted child walk has a thread of its own, which waits for
    its place (it holds no place, no database connection and no model call) and ends with
    the walk: a known deviation from the plan's "a fan-out holds threads only for calls that
    hold a slot".
    Fairness is within one process.
  - **The Bedrock key comes from the task role in both environments (decision 5; owner, 11
    December).** The app makes its own short-term Bedrock key from the service's task role
    and renews it; the stored key is no longer injected. A switch back is one setting
    (`bedrock_key_source` back to `stored` in the environment's `infra/pa_config.json`) and a
    deploy. Production is deployed only
    after a key renewal (a second `bedrock_key.renewed` log line) has been seen on staging.
    Developers and evaluations keep their own keys in the staging account.
