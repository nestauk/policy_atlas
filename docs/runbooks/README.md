# Alarm runbooks

One page for each alarm. Each page says what the alarm means, the first thing to check,
what to do, and who to ask. Read this page once; read the alarm's own page when its email
arrives.

## Words used on every page

- **AWS** (Amazon Web Services): the cloud that runs Policy Atlas.
- **CloudWatch**: the AWS service that keeps our metrics, logs, alarms and the dashboard.
- **Alarm**: CloudWatch watches one figure. When the figure stays past a line (the
  threshold) for a set time, the alarm goes to the state `ALARM` and sends an email.
- **ECS** (Elastic Container Service): the AWS service that runs our containers. Each
  running copy of a service is an ECS **task**. In these pages we say "process", so that
  "task" keeps its product meaning.
- **API** (Application Programming Interface): the web server that the browser talks to.
- **Worker**: a process that takes runs from the queue and does them.
- **Queue of runs**: runs that wait for a worker, kept as rows in the database.
- **CLI** (Command Line Interface): the `aws` command in a terminal.

## Where the thresholds come from

Each threshold is in the `alarms` and `token_day` blocks of `infra/pa_config.json`. The
alarm table in `infra/DEPLOYMENT.md` gives the measurement behind each one (most come from
the load test on a production-sized copy) and marks the ones that are still a first guess.
When an alarm fires often and nothing is wrong, the threshold may be too tight: tell the
DevOps engineer. A change is a config edit plus a deploy; the owner decides.

## Who gets the email

Production emails every alarm. Staging emails only `ingest-dlq-depth` and a failed
deploy; its other alarms change state on the CloudWatch Alarms page but send nothing.

## The commands

Every command on these pages only reads. Each one names the production profile:
`--profile pa-prod --region eu-west-2`. For staging, write `pa-staging` in place of
`pa-prod`. Sign in first (`aws sso login --profile pa-prod`).

To see when an alarm changed state, and why:

```bash
aws cloudwatch describe-alarm-history --alarm-name policy-atlas-v3-<slug> \
  --history-item-type StateUpdate --max-items 5 --profile pa-prod --region eu-west-2
```

## All alarms

**Act now**: users feel it. **Act this week**: a cause or a limit is getting close.

| Slug | Kind | What it means | Page |
|---|---|---|---|
| `api-5xx-rate` | act now | Many API requests end in a server error | [api-5xx-rate.md](api-5xx-rate.md) |
| `runs-failed-rate` | act now | Many runs failed or were interrupted in the last hour | [runs-failed-rate.md](runs-failed-rate.md) |
| `runs-waiting` | act now | Many runs wait in the queue | [runs-waiting.md](runs-waiting.md) |
| `queue-wait-p95` | act now | Runs wait too long before a worker takes them | [queue-wait-p95.md](queue-wait-p95.md) |
| `first-event-p95` | act now | Runs take too long to show their first progress | [first-event-p95.md](first-event-p95.md) |
| `api-no-tasks` | act now | No API process runs | [api-no-tasks.md](api-no-tasks.md) |
| `worker-no-tasks` | act now | No worker process runs | [worker-no-tasks.md](worker-no-tasks.md) |
| `ingest-dlq-depth` | act now | A document could not be read, twice | [ingest-dlq-depth.md](ingest-dlq-depth.md) |
| `container-out-of-memory` (EventBridge rule, not an alarm) | act now | A process was killed for memory, or killed outright | [container-out-of-memory.md](container-out-of-memory.md) |
| `deploy-failed-ecs`, `deploy-failed-stack` | act now | A deploy failed or was rolled back | [deploy-failed.md](deploy-failed.md) |
| `db-free-memory` | act this week | The database is short of memory | [db-free-memory.md](db-free-memory.md) |
| `db-swap` | act this week | The database uses disk as memory | [db-swap.md](db-swap.md) |
| `db-connections` | act this week | The database holds many connections | [db-connections.md](db-connections.md) |
| `db-cpu` | act this week | The database processor is busy | [db-cpu.md](db-cpu.md) |
| `db-writer-surplus-credits` | act this week | AWS billed the database for extra processor time (cost, not speed) | [db-writer-surplus-credits.md](db-writer-surplus-credits.md) |
| `api-memory` | act this week | An API process is near its memory limit | [api-memory.md](api-memory.md) |
| `worker-memory` | act this week | A worker process is near its memory limit | [worker-memory.md](worker-memory.md) |
| `at-worker-limit` | act this week | The workers are at their largest count and runs still wait | [at-worker-limit.md](at-worker-limit.md) |
| `provider-throttles` | act this week | Model or search services refuse calls for their rate limit | [provider-throttles.md](provider-throttles.md) |
| `calls-at-cap` | act this week | A model answer was cut at its output cap | [calls-at-cap.md](calls-at-cap.md) |
| `ingest-queue-age` | act this week | Documents wait long to be read | [ingest-queue-age.md](ingest-queue-age.md) |
| `ingest-function-errors` | act this week | The document reader fails often | [ingest-function-errors.md](ingest-function-errors.md) |
| `ingest-function-throttles` | act this week | AWS holds back the document reader | [ingest-function-throttles.md](ingest-function-throttles.md) |
| `scheduled-function-errors` | act this week | The token count job fails | [scheduled-function-errors.md](scheduled-function-errors.md) |
| `nat-network-out` | act this week | Outbound internet traffic is near its limit | [nat-network-out.md](nat-network-out.md) |
| `token-day-share` | act this week | Today's model tokens passed 85% of the daily cap; new runs wait | [token-day-share.md](token-day-share.md) |
| `token-day-stale` | act this week | The token count is old, so the token guard is open | [token-day-stale.md](token-day-stale.md) |

## The five on-call questions and what answers them

1. **"Are users' runs starting, progressing and finishing? If not, which step do they stop
   at?"** Alarms `runs-failed-rate`, `api-5xx-rate`, `api-no-tasks`, `worker-no-tasks`,
   `deploy-failed`, `container-out-of-memory`, `calls-at-cap`. Metric `RunsFinished` (by outcome). Dashboard widgets "Runs finished,
   by outcome", "API requests and server errors", "Running tasks, by service". The step:
   the error lines in the application logs.
2. **"How long does a run wait before it starts, and before its first event?"** Alarms
   `runs-waiting`, `queue-wait-p95`, `first-event-p95`. Metrics `RunsWaiting`,
   `QueueWaitSeconds`, `TimeToFirstEventSeconds`. Widgets "Runs waiting, and runs per live
   worker", "Queue wait (seconds)", "Time to first event (seconds)".
3. **"Is a provider (Bedrock, OpenAlex, Overton, document fetch) slow, failing or
   throttling us?"** Alarms `first-event-p95` (a slow provider shows here first),
   `provider-throttles`, `ingest-dlq-depth`, `ingest-queue-age`, `ingest-function-errors`,
   `ingest-function-throttles`. Widgets "Ingest queue" and "Functions: errors and
   throttles". The app also publishes calls, errors and throttles for each provider.
4. **"How close are we to a limit: database memory and connections, the token caps, the
   worker cap?"** Alarms `db-free-memory`, `db-swap`, `db-connections`, `db-cpu`,
   `db-writer-surplus-credits`, `api-memory`, `worker-memory`, `at-worker-limit`,
   `nat-network-out`, `token-day-share`, `token-day-stale`,
   `scheduled-function-errors`. Metrics `RunsPerLiveWorker`, `WeightedTokensDay`,
   `TokenDayAgeSeconds`. Widgets for the database, "Weighted tokens today (UTC)", "Token
   figure age (seconds)".
5. **"What did one given run do, from the start request to its end?"** No alarm. Search
   the application log group `/policy_atlas_v3/application` for the run id in CloudWatch
   Logs Insights: `fields @timestamp, @message | filter @message like "<run id>" | sort
   @timestamp asc`. The run's trace (its id is the run id without dashes) shows each
   step and model call, the same in CloudWatch (Transaction Search, Omni) and in Langfuse.

## Every signal, and the question it answers

A **metric** is a number CloudWatch keeps over time; the app writes each one as a JSON line
in its log (Embedded Metric Format, EMF) in namespace `PolicyAtlas`, broken down by
`Environment`. A **log field** is a name on every JSON log line in
`/policy_atlas_v3/application`. A **trace** is the tree of timed steps of one run or one
request (staging only, in CloudWatch Transaction Search). The numbers in the last column
are the five questions above.

| Signal | Kind | What it is | Question |
|---|---|---|---|
| `RunsFinished` (by `Outcome`: succeeded, degraded, failed, interrupted, aborted) | metric | A run that ended, counted once, by how it ended | 1 |
| `RunsWaiting` | metric | Runs waiting in the queue now (published every 10 s, 0 when none) | 2 |
| `QueueWaitSeconds` | metric | How long a run waited before a worker first took it | 2 |
| `TimeToFirstEventSeconds` | metric | Seconds from the start request to the run's first step on screen | 2 |
| `RunsPerLiveWorker` | metric | Runs waiting or running, divided by the live workers; the workers scale on it. At the workers' largest count with runs waiting: [at-worker-limit.md](at-worker-limit.md) | 4 |
| `provider.calls`, `provider.errors`, `provider.throttles`, `provider.retries` (by `Provider`, `Step`) | metric | Calls to a model or search service, the failed ones, the ones refused for a rate limit, the ones sent again. Alarm on the throttles: [provider-throttles.md](provider-throttles.md) | 3 |
| `model_limit.wait_seconds`, `model_limit.held` (by `Tier`) | metric | How long a model call waited for a place under the shared limit, and how many places are taken | 3, 4 |
| `WeightedTokensDay`, `TokenDayAgeSeconds` | metric | Today's model tokens for the account, and how old that figure is | 4 |
| `RunsStarted` (by `Capability`) | metric | A run the queue accepted. Bad: it falls to 0 at a busy hour while people are signed in (starts are refused or failing); see [api-5xx-rate.md](api-5xx-rate.md) | 1 |
| `RunsRunning` | metric | Runs running now across the deployment (published every 10 s). Bad: it stays at the run ceiling while `RunsWaiting` grows; see [runs-waiting.md](runs-waiting.md) | 2, 4 |
| `RunsResumed` (by `Capability`) | metric | A run taken again from its last finished step after its worker was lost or a deploy stopped it. Bad: many outside a deploy, which means workers are dying; see [worker-no-tasks.md](worker-no-tasks.md) | 1 |
| `provider.call_seconds` (by `Step`, `Outcome`) | metric | How long one model request took (read the 95th percentile). Bad: it climbs for one step, or `Outcome` `timeout` appears often; see [first-event-p95.md](first-event-p95.md) | 3 |
| `model.calls_at_cap` (by `Step`, `Tier`) | metric | A model answer stopped at its output cap; the step fails as a cut answer. Bad: anything above a few a day for one step; see [calls-at-cap.md](calls-at-cap.md) | 1, 3 |
| `WeightedTokens` (by `Tier`) | metric | Model tokens as the daily cap counts them, per call (sum a minute for the rate). Bad: a rate that would pass the daily cap before the day ends; see [token-day-share.md](token-day-share.md) | 4 |
| `pool.wait_seconds` (by `Step`: `read`, `classify`, `ingest`, `option-search`, `toc-item`, `assess`) | metric | How long a piece of work waited for a place in a shared pool inside one process. Bad: waits of minutes, which slow runs without any error; see [queue-wait-p95.md](queue-wait-p95.md) | 2, 4 |
| `pool.held` (by `Step`, as above) | metric | Places of that pool in use now. Bad: it sits at the pool's width for long stretches, so the pool is the bottleneck; see [queue-wait-p95.md](queue-wait-p95.md) | 4 |
| `capability_run_id`, `task_id` | log field | The run and its task, on every line written while the run is worked on | 5 |
| `walk_id`, `step` | log field | The walk (a run, or a search under it) and the step, on every line written inside a step | 1, 5 |
| `trace_id` | log field | The run's trace (staging); the same as the run's id without dashes | 5 |
| `release`, `environment`, `service` | log field | Which deploy, which environment, which service wrote the line | 1, 5 |
| run trace: span `run:<capability>`, then `component:<step>`, then each model call by its Langfuse name | trace | One run from its claim to its end, each step and each model call with its time; the same tree in Langfuse and in CloudWatch. A child walk is its own trace, linked to its parent | 1, 3, 5 |
| request trace: span `HTTP <method> <route>` | trace | One API request, its route and status | 1 |

To find a run's trace on staging: in CloudWatch, Transaction Search, search for the trace
id, which is the run's id with the dashes taken out.

## How to read the dashboard

Open CloudWatch, then Dashboards, then `policy-atlas-v3`. It shows the last 24 hours. Read
it from the top left. The first row is what users feel: API requests and server errors,
runs finished by outcome, and runs waiting. The second row is how long runs wait (the 95th
and 99th percentile: the wait that 95 or 99 runs in 100 stay under) and how many processes
each service runs. Lower rows show causes: each service's processor and memory, the
database, the document queue and functions, and the day's tokens against the cap.

When an alarm fires, find its figure on the dashboard and look at the hour before. Then
look along the rows for a change at the same time: a drop in running processes, a jump in
database connections, a rise in tokens. Two lines that move together often point to the
cause. A deploy shows as a short gap in "Running tasks, by service". An app figure that
shows no line has no data yet: the app publishes it only when it has something to count.
