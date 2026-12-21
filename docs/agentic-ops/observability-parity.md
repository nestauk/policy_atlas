# Observability parity: Langfuse and CloudWatch Omni

Two questions this page answers for a person deciding: **can CloudWatch Omni replace Langfuse**
for what this project uses Langfuse for, and **does Omni cover our application performance
monitoring** (APM: how fast and how reliably the services answer). Langfuse is our self-hosted
tracing tool for model calls. CloudWatch Omni is AWS's observability site over CloudWatch data.
The two run side by side; Langfuse may be retired later if Omni is good enough.

Both tools get **one set of spans** (timed boxes) from the app, with the same tree, names and
ids ([infra/DEPLOYMENT.md § Tracing](../../infra/DEPLOYMENT.md#tracing) shows the shape;
[ADR 0038](../adr/0038-langfuse-observability-boundaries.md), amendment, records the decision).
So a difference below is a difference between the tools, not between two instrumentations.

"To confirm on staging" marks a cell that only AWS (or our Langfuse host) can confirm. An Omni
feature is listed only where an AWS page names it; the page is linked.

Last checked against: the app as built on branch `feat/omni-monitoring`, Langfuse Python SDK
4.15.4, and the AWS pages linked below as read in December 2026.

## Table A: the Langfuse features this project uses

| Feature | Langfuse today | CloudWatch and Omni, as built | Omni's own feature for it | Gap | How to check it on staging |
|---|---|---|---|---|---|
| One trace for each run | One trace per run, `run:<capability>`, trace id = the run id; each child walk its own trace, linked to its parent | The same spans, in `aws/spans` | Traces and Agent traces list and open traces ([application traces](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-application-traces.html), [agent traces](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-agent-traces.html)) | Rendering of a run with 1,000 to 2,000 spans in either tool: to confirm on staging. A run another worker takes over gets a second root in the same trace, marked `policy_atlas.resumed` with the claim's `policy_atlas.fence`; the root and unfinished step of the process that stopped were never sent, so their finished children show without a parent in both tools. Neither tool's pages read document a way to hang the new root under the lost one | Omni: Traces, search the run id without dashes. Langfuse: Traces, the same id |
| One trace for each chat or Task Agent turn | `run:chat`, `turn:task_agent` | The same | As above | None known | Send a chat message; find `run:chat` in both |
| Nested spans by step | `component:<step>` under the run, model calls under it | The same | Trace timeline and tree | None known | Open a run's trace in both; compare the tree |
| A generation for each model call: name | The call's name (`screen:abstract`) | The span's name | Span names; span metrics by name | None | Omni Spans: search `screen:abstract` |
| Model | Generation model | `gen_ai.request.model` | Read by Agent cost ([agent cost](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-agent-cost.html)) | None | Open a model-call span; see the attribute |
| Prompt version | Metadata `prompt_version` | `policy_atlas.prompt_version` | Any span attribute can group cost ([agent cost](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-agent-cost.html)) | No prompt registry in either (we keep prompts in code, ADR 0038 decision 3) | As above |
| Prompt and answer text | Always | Only with `TRACE_MODEL_IO=1` (on in both environments) | Agent traces show a span's input and output ([agent traces](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-agent-traces.html)) | Whether Omni reads `gen_ai.input.messages` / `gen_ai.output.messages` as its input and output: to confirm on staging | Open a model-call span in Omni Agent traces; check input and output show |
| Token counts by kind | Input, output, cached, cache write, reasoning | `gen_ai.usage.*` (input, output, cache read, cache creation, reasoning) | Token usage in Agent traces | None known | Open a model-call span; see the five counts |
| Cost | Langfuse prices tokens with its price table; `scripts/cost_per_run.py` reprices from our own table | No cost on the span; Omni estimates at list price when the span is a client span with an operation, a Bedrock model id and tokens | Agent cost ([agent cost](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-agent-cost.html)) | Whether Omni has a list price for `global.openai.gpt-6-*`: to confirm on staging | Omni: Agent cost, one day; compare with `cost_per_run.py` for one session |
| Latency | Generation start and end | Span start and end; span metrics duration | Duration on spans and service views | None | Compare one call's duration in both |
| Retries | One generation per attempt, metadata `attempt`, `logical_call_id` | `policy_atlas.attempt`, `policy_atlas.logical_call_id` | Span attributes | No grouping of attempts in either tool's view | Search spans by `policy_atlas.logical_call_id` |
| Errors | Level ERROR and status message `"<class>: <message>"` | Status ERROR and `error.type` (the class only; the message can quote user text) | Errors filter on traces and spans | The message is not in CloudWatch, by choice | Find an errored call in both |
| Embedding calls | Embedding generations (`embed:batch`) with token counts | The same span; operation `embeddings` | Agent cost counts `embeddings` operations | None known | Find `embed:batch` in both |
| Tool spans | `tool:<name>` under a step | The same; their input and output text only with `TRACE_MODEL_IO=1` | Span detail | None | Open a synthesise step; see `tool:*` spans |
| Step input and output (component summaries) | On the `component:<step>` span. The run's trace input and output (`langfuse.trace.input` / `output` on the root, which a v3 Langfuse server reads) are those of the step that wrote last, usually the run's final step; before one trace per run, each step's trace showed its own | Only with `TRACE_MODEL_IO=1` (`policy_atlas.input` / `output`, `policy_atlas.trace.input` / `output`) | Span attributes | Omni does not treat them as the run's input and output | Open a step span and the run's root |
| Sessions | Task id for runs and Task Agent turns; conversation id for chat | `session.id`, the same values | Agent sessions group traces by `session.id` ([agent sessions](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-agent-sessions.html)) | Whether a run's traces show as an agent session when they are not agent spans: to confirm on staging | Omni: Agent sessions, the task id |
| Users | `user.id` = the opaque sign-in id | `user.id` | Span attribute; no users page named in the pages read | No users view found in Omni | Search spans by `user.id` |
| Environment and release | `langfuse.environment` (`LANGFUSE_TRACING_ENVIRONMENT`) and `langfuse.release` (`LANGFUSE_RELEASE`, unset in our stacks) on the resource | `deployment.environment.name`, and `service.version` = the image's `RELEASE` | Agent views filter by environment ([send AI agent telemetry](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-send-ai-agent-telemetry.html)) | Langfuse shows no release unless `LANGFUSE_RELEASE` is set | Filter by environment in both; open a span's resource attributes |
| Scores inside a step (35 call sites: validity, confidence, summary scores) | Scores on the step's observation | A `gen_ai.evaluation.result` event on the step's span (numbers only) | Omni's own evaluators and scores ([monitor AI agents](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-monitor-ai-agents.html)) | Whether Omni reads our evaluation events as scores: to confirm on staging; no score filters on them otherwise | Open a `component:screen_abstract` span; see the events |
| User feedback and correction scores | Written later by the stored trace id and the step's observation id | Not sent: a span cannot change after it ends | None for scores written after the trace | **Gap**: feedback scores stay in Langfuse and Postgres only | Rate an output; see the score in Langfuse on the step |
| Datasets and experiments (`scripts/evals/**`) | Langfuse datasets, dataset runs, scores, trace cost | Not sent | Datasets and experiments exist for agents ([monitor AI agents](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-monitor-ai-agents.html)) | **Gap**: our eval scripts use Langfuse's dataset API; moving them is its own task | Not applicable |
| Reading data back (`cost_per_run.py`, `step_timeouts.py`, the output-size measurement, `build_stub_profile.py`) | Langfuse public API: sessions, traces, observations, metrics | Spans in `aws/spans` (queryable by SQL in Omni) | Explore and query telemetry with SQL ([agent traces](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-agent-traces.html), link to querying) | **Gap**: the scripts read Langfuse only | Not applicable |
| Masking files sent to a model | `hide_files` replaces a file with a placeholder before it is stored | The same (the text is already masked) | Not needed | None | Not applicable |
| Link to a trace from a problem report | `get_trace_url` in the alert log line | The trace id is the same in both | Not applicable | None | Not applicable |

## Table B: application performance monitoring

| What | Where it shows after this change | Gap |
|---|---|---|
| Requests, errors and time taken for each API route | Omni service view of `policy-atlas-api` from the span metrics (`traces.span.metrics.calls` / `.duration` by `span.name` = `HTTP <method> <route>`), [send application telemetry](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-send-application-telemetry.html); our dashboard's API row; the error-rate alarm | That the service view draws from these figures: to confirm on staging |
| The same for each kind of model call and each step | Span metrics by `span.name` (`screen:abstract`, `component:screen_abstract`); our EMF metrics `provider.calls`, `provider.errors`, `provider.call_seconds` by step on the dashboard | The plugin's histogram has fixed buckets up to 15 seconds, so longer calls sit in its last bucket (`cloudwatch-plugin-otel` source) |
| Run outcomes and queue wait | Our metrics `RunsFinished` by outcome, `QueueWaitSeconds`, `TimeToFirstEventSeconds` on the dashboard, with alarms (ADR 0058) | Not in Omni's service views unless queried by PromQL or a dashboard there |
| The database, the load balancer and the queue | AWS's own metrics on our dashboard and alarms (database memory and connections, dead-letter queue depth) | Omni's view of them through OpenTelemetry metrics enrichment was not checked |
| Alarms and service targets | CloudWatch alarms to the alarm email (ADR 0058) | Omni alerts and service-level objectives (SLOs) are to be set up by hand ([infra/DEPLOYMENT.md § Tracing](../../infra/DEPLOYMENT.md#tracing)); their console steps were not checked |
| Logs joined to traces | Log lines carry `trace_id` and `span_id` inside a span; Omni's "Show logs for this trace" ([application traces](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-application-traces.html)) | That the pivot finds our log group: to confirm on staging |
| A request linked to the run it starts | The request span carries `policy_atlas.queued_run_trace_id`; the run's root links back | Whether Omni shows span links: to confirm on staging |
| The document fetch function | Its log lines carry the run's trace id; Lambda's own tracing records each invocation | No span of its own inside the run's trace (`docs/deferred.md`) |
| Deploy markers | Log lines carry `release`; spans carry `service.version` (the same release) on their resource | Whether Omni's service view splits by `service.version`: to confirm on staging |
| Cost of the monitoring itself | CloudWatch usage types: span intake `Application-Signals-Bytes`, OpenTelemetry metrics, Omni queries above the allowance `Omni-DataScanned-Bytes` ([pricing](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-understand-pricing.html)) | A budget alert on `Omni-DataScanned-Bytes` is to be set up by hand |
