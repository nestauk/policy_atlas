# ADR 0058 — Alarms, metrics, tracing on staging, and what each environment gets

- **Status:** Accepted — 2026-12-09 (owner, task 074 plan gate).
- **Date:** 2026-12-09
- **Task:** [074-scaling-robustness](../tasks/074-scaling-robustness/contract.md) (contract draft 3 with the plan's
  amendments, and [plan](../tasks/074-scaling-robustness/plan.md) draft 3, both approved on 2026-12-09)
- **Builds on and amends:** [ADR 0038](0038-langfuse-observability-boundaries.md) (Langfuse stays the record of model
  traces) · [ADR 0026](0026-deployment-architecture.md) (sizing as an initial hypothesis).
- **Sister records of the same task:** ADRs 0054 (runs in a worker service), 0055 (deploys and
  scaling), 0056 (live updates across processes), 0057 (limits, retries and model quotas),
  0058 (alarms, metrics, tracing and environments).

Acronyms: ADR is an architecture decision record. API is the web server that answers the
browser. A walk is one execution of a chain of steps; a run is a walk that a user started; a
child walk is started by another walk and joined later.

## Context

- Three alarms existed and none notified anyone. Production's dead-letter alarm was in the
  alarm state for more than a week in December 2026 with nobody told. No budget existed.
- The application published no metric. No log line of a run's start carried a run or user id.
- Staging and production had the same capacity values, never measured.
- Amazon CloudWatch Omni needs traces to be useful; a first try on staging showed that.
- The staging account still ran the stack from before version 3, never used by real users,
  and an unused QuickSight subscription: about 576 US dollars a month.

## Decisions

1. **Two kinds of alarm only.** "Act now" is what users feel: error rate, runs that fail or
   wait too long, a slow first event, a service with no process, the dead-letter queue, a
   failed deploy. "Act this week" is causes and limits: database memory and connections, queue
   age, the token cap. Each alarm has a short runbook and a threshold from measured data.
   Alarms send email; the address is kept in Parameter Store, not in the repository.
2. **The application publishes its own metrics** as log lines that CloudWatch turns into
   metrics. Times are recorded so that percentiles can be read. A user, task, run or worker id
   is never a metric dimension.
3. **Run start and end lines** carry the run, the task, an opaque user id, the capability and
   the entry point.
4. **Tracing and Omni on staging first,** with prompt and answer text on model-call spans
   (owner's ruling). Production stays off until the owner rules on retention, on who can read,
   and on processing in other EU regions. Langfuse stays the record; a parity record compares
   the two.
5. **Environments differ in size, never in code path.** Staging is sized for the lowest cost
   and grows only for a test window. Production is sized from measurements.
6. **A load test runs in a temporary copy of the stack,** made from the same templates with a
   name prefix and removed after. Stub runs share no store with real tasks.
7. **Everything is in CDK,** apart from a named list of actions by hand. Resources carry
   `Team` and `Project` tags.
8. **The stack from before version 3 and QuickSight are removed** from the staging account. A
   person runs each step.

## Consequences

- About 6 to 10 US dollars a month for alarms and metrics; tracing on staging about 15 to 30.
- A stubbed load test cannot show provider throttles at load or the fetch function's network
  limit; a few real runs and the first weeks of real use cover those.
- The name prefix touches about 87 fixed names; a test keeps the staging and production
  templates byte-identical.

## Rollback

Alarms, metrics and tracing are additive and are removed by reverting their commits. The
removal of the old stack cannot be undone; a final database snapshot is kept for 30 days.

## Alternatives considered

- **Alarms on causes only** (processor, memory). They fire when nothing is wrong and miss
  failures nobody predicted.
- **Staging itself in stub mode for the load test.** Its real users would be affected, and
  stub data would enter shared stores.
- **Move to Omni now and drop Langfuse.** Nothing shows yet that Omni does what Langfuse is
  used for.

## Amendment, 2026-12-10: as built

Recorded at the end of the build, from [the build record](../tasks/074-scaling-robustness/verification.md) (flagged deviations and the
owner's rulings). The decisions above stand except where a point below says otherwise.

- **Alarm thresholds (decision 1)** are provisional until the load test; the owner sets them
  from its results. Some alarms can mislead as built (for example, "no process" fires during
  every full-stop deploy); each runbook says so.
- **Metrics (decision 2)** are one JSON line each on standard output, published only when the
  metrics namespace setting is set. Run ends are counted from the one event write that ends a
  run, just before its commit. The queue's waiting runs and runs for each live worker are
  published by every process from one query of the whole deployment; the alarms read the
  maximum or the average, so copies do not add up. Several new metrics are not yet on the
  dashboard or in an alarm.
- **Run lines (decision 3)** are `run.claimed` and `run.ended`; the opaque user id is the
  sign-in subject of the person who started the run.
- **Tracing (decision 4).** A run's trace id is its run id, so nothing is stored for it and a
  resumed run writes into the same trace; the start request's own trace is not linked to it.
  Prompt and answer text go on model-call spans only with their setting on and only when
  Langfuse is on, cut at 60,000 characters. The app's spans use a provider of their own, so
  Langfuse's traces are unchanged and prompt text reaches no exporter by accident. Embedding
  calls have no model-call span. The parity record lists what the traces lack against
  Langfuse: cost, scores, sessions, one call id across retries, cached and reasoning token
  counts, error messages.
- **Hand actions (decision 7).** Transaction Search and the Omni space stay hand actions on
  staging: both already exist there, made by hand, and a template would collide with them.
  The `Team` tag's value is `methods-discovery` (owner, 11 December).
- **Production traces too (decision 4; owner, 11 December).** Production traces as staging
  does, with prompt and answer text on model-call spans; the rule that production stays off
  no longer holds. With the text on, users' questions and document text are stored in
  CloudWatch. Before production's first deploy with tracing on, three actions by hand in the
  production account: turn Transaction Search on, set the retention of the spans log group
  (`aws/spans`), and check who can read it. The privacy notice and the data protection record
  are the owner's to check.
