# ADR 0038 — Langfuse observability boundaries: users, sessions, prompts, evals

- **Status:** Accepted — 2026-09-11 (owner, in review of PR #62)
- **Date:** 2026-09-11 (renumbered 0037 → 0038 at the 2026-09-18 merge of `dev` into `feat/options-scoping`: ADR 0037 was already taken by the options-scoping ADR accepted 2026-09-09; the two were written on separate branches)
- **Task:** none. Issue #60 (too small for a task folder).
- **Amends:** [ADR 0036](0036-one-vocabulary-across-code-schema-api-and-screen.md)
  rider V9 (which session id a chat turn carries).

## Context

We self-host Langfuse server v3.225.5 and use Python SDK 4.13. The SDK's
`propagate_attributes` only sets the keys it is given, so a nested scope that
sets only `session_id` keeps an outer scope's `user_id`. One user scope at each
API entry point therefore covers every trace opened inside it.

Task 038 (rider V9) grouped every trace of a Task under the task id as the
Langfuse session, because the owner saw the planning chat and the run split
across two sessions. PR #62 adds user tracking and puts the chat grounding
judge in a session. Reviewing it raised the question of which id a chat turn
should carry.

## Decisions

1. **User id is the raw Cognito `sub`.** It is already an opaque UUID and
   joins to the app database. It is set with `tracing.trace_scope(user_id=...)`
   inside the worker thread at each entry point: chat turns, chat enrichment,
   planning turns, run dispatch, and check-in resumes. Context variables do not
   cross a thread start, so the scope opens inside the thread, never before it.

2. **Session id depends on the surface.**
   - Planning turns and runs carry the **task id** (ADR 0036 V9 stands).
     The planning chat is the task's origin and the run follows from it.
   - Chat turns and their enrichment carry the **conversation id**. A
     conversation can open long after the task ran, so grouping it with the
     run mixes two different sittings. The task id stays reachable through the
     trace metadata key `conversation_id` and the conversation row.
   - A check-in resume traces under the responder's user id, not the run
     starter's. The continuation state does not record who started the run,
     and widening it is not worth the schema change.

3. **Code stays the source of truth for prompts.** The app never fetches a
   prompt from Langfuse at runtime, so the prompt hash guard
   (`scripts/prompt_hash_guard.py`) keeps working. Langfuse copies, if we push
   any, are a read-only view for diffing. Do not use the SDK's prompt linking
   (`prompt=` on generations), since it needs a runtime `get_prompt` fetch.

4. **Evals run as SDK experiments, not v3 UI evaluators.** Trace-level LLM
   judge evaluators in the self-hosted v3 UI are legacy and stop running on
   v4. Code evaluators through `run_experiment` work on v3 today and carry over
   unchanged.

5. **One client for the app's lifespan.** `get_langfuse()` is called once at
   startup and `shutdown()` once in the lifespan `finally`, after the executor
   drains, so queued spans flush inside the ECS 10 s stop window. A detached
   chat thread mid-turn at shutdown can still lose its tail spans. Accepted.

6. **Observation names are static and read `actor:action`.** A name identifies
   an operation, never one execution of it, so it carries no ids, indices or
   retry counters; those live in metadata (`run_id`, `tss_id`, `window_index`,
   `rep_index`, `turn_index`, `batch_index`, `round_index`, `call_index`).
   Root spans are `run:{component}` for the registry components plus
   `run:chat` (one chat turn). The synthesise run span opens before the
   component transaction and closes after the post-commit summary pass, so a
   run's sections, judgements and navigation summaries share one trace. Generations use the component that runs them as the actor
   (`screen:abstract`, `extract:iof_findings`, `synthesise:section_turn`), the
   spec tool name when several components share the call (`search:*`,
   `judge:grounding`), or the surface (`planner:turn`, `agent:route`,
   `chat:call`). Langfuse dashboards, saved views and evaluators target names,
   so a rename is a breaking change and needs a note in the PR.

## Consequences

- The Sessions tab shows one session per task for planning and runs, and one
  per conversation for chat.
- The Users tab shows Cognito subs. Operators see them as opaque ids.
- Future prompt and eval work follows decisions 3 and 4. The scoped work is in
  issues linked from #60.

## Rollback

Revert the one `session_id=` line in `chat_turns.py` to `task_id` to return to
the ADR 0036 V9 grouping. No schema or data change is involved.

## Amendment, 2026-12-13: one set of spans for Langfuse and CloudWatch (as built)

Langfuse and CloudWatch Omni now get the same spans, with the same names and ids, from one
OpenTelemetry tracer provider that `core/otel.py` owns and hands to the Langfuse client
(`tracer_provider=`). Langfuse's SDK calls stay the instrumentation of model calls, scores,
sessions, users and masking; the run, step and turn spans are ours. What a trace is changes:

- **A run is one trace**, `run:<capability>` (for example `run:evidence_search`), whose trace id
  is the run's own id. Under it, `component:<component>` for each try of a step (replacing
  the `run:{component}` → `component:{component}` pair of decision 6, which was one trace per
  step), and under that the generations, named as before. A step try's span id is made from
  its `runs.run_id`, so a score on a step names the step as its observation.
- **A child walk** (an option search, an assessment, a theory-of-change item) **is its own
  trace**, `run:<kind of walk>`, with the child walk's id, linked to the parent's step.
- **Every span carries `policy_atlas.top_run_id`**, the run at the top, so the work of one run
  and its child walks can be summed in either tool.
- **A chat turn** keeps its root name `run:chat`; **a Task Agent turn** now has one,
  `turn:task_agent`, opened in the thread that runs the turn, with its model calls under it.
- **Sessions and users are unchanged** (decisions 1 and 2): task id for runs and Task Agent
  turns, conversation id for chat.
- **Web request spans** go to CloudWatch only; Langfuse's export rule leaves them out.
- CloudWatch gets a copy of each span with the generative-AI convention's attribute names and
  without prompt, answer or trace text unless `TRACE_MODEL_IO=1`; Langfuse's copy is not changed.

Decision 6's names otherwise stand (generation names, `metadata.step`, `prompt_version`,
`usage_details`). The rename of the root spans is the breaking change decision 6 asks to note:
`scripts/cost_per_run.py` and `backend/tutorials/synthesise_explained.ipynb` read the new shape
and still read the old; saved Langfuse views that filter traces by `run:<component>` need the
`component:<component>` observation instead. Decision 5's client lifetime now ends with the
shared provider's bounded flush (`runtime/process.py`). The guide is
[infra/DEPLOYMENT.md § Tracing](../../infra/DEPLOYMENT.md#tracing) and the comparison of the two tools is
[observability-parity.md](../agentic-ops/observability-parity.md).
