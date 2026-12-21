---
type: Integration quirk
title: Langfuse is handed our tracer provider; whatever is added to it sees Langfuse's text
description: "The Langfuse client takes OpenTelemetry's process-wide tracer provider unless it is given one. This app gives it the provider core/otel.py owns, so Langfuse's generations and our run, step and turn spans are one tree. Any processor on that provider sees Langfuse's prompt and answer text, so the CloudWatch exporter works on a rewritten copy; the PostHog Bedrock instrumentation keeps a provider of its own."
tags: [tracing, opentelemetry, langfuse, privacy, observability]
generated:
  by: claude-opus/5.5
  at: 2026-12-13
sources:
  - resource: backend/src/policy_atlas/core/otel.py
    title: "module docstring; `configure` builds the one `TracerProvider`; `CloudWatchCopy`; `to_langfuse`"
  - resource: backend/src/policy_atlas/core/tracing.py
    title: "`get_langfuse` passes `tracer_provider=otel.provider()` and `should_export_span=otel.to_langfuse`"
  - resource: backend/src/policy_atlas/core/posthog_ai.py
    title: "the Bedrock instrumentation gets its own provider passed directly"
  - resource: "https://github.com/langfuse/langfuse-python/blob/main/langfuse/_client/resource_manager.py"
    title: "Langfuse 4.x `_init_tracer_provider`: `set_tracer_provider` when the global one is still the proxy"
  - resource: docs/adr/0038-langfuse-observability-boundaries.md
    title: "amendment of 2026-12-13: one set of spans for Langfuse and CloudWatch"
---

# Rule

OpenTelemetry (OTel, the tracing standard) keeps one **global tracer provider** per process:
the object that hands out tracers and sends their spans to the processors attached to it.
The Langfuse client (4.x in this repo) takes the global one, or registers a new global one,
**unless it is given a provider** (`Langfuse(tracer_provider=...)`).

This app gives it one: `core/otel.py` owns the process's tracer provider and
`tracing.get_langfuse()` hands it to Langfuse, with an export rule (`should_export_span`) that
sends Langfuse its own spans and our run, step and turn spans, and not web request spans. The
global provider is left unset. Langfuse's generations and our spans share OTel's current-span
context, so a generation sits under the step span that is current.

Consequences:

- Every processor on that provider receives Langfuse's spans with the prompt and answer text
  Langfuse records (`langfuse.observation.input` / `output`). So the CloudWatch exporter is
  `otel.CloudWatchCopy`: it exports a **rewritten copy** of each span (the generative-AI
  convention's names, text only with `TRACE_MODEL_IO=1`) and never changes the span itself,
  which Langfuse's own exporter then sends as it was. Dropping an attribute in a span
  processor would change Langfuse's copy too: spans are shared objects.
- `core/posthog_ai.py` (Bedrock calls to PostHog) still builds a provider of its own and passes
  it to `BotocoreInstrumentor().instrument(tracer_provider=provider)`.

# Watch out

- An OTel instrumentation library uses the global provider unless a `tracer_provider` is
  passed in; with the global one unset, its spans go nowhere.
- `Langfuse.flush()` flushes the whole provider, CloudWatch's exporter too; the process stop
  bounds each flush on a thread (`otel.bounded`), because the SDK's flush waits as long as an
  exporter takes.
- Langfuse marks a span "app root" when its parent is not exported to it; a model call made
  inside a web request (whose span Langfuse does not get) shows that way.
