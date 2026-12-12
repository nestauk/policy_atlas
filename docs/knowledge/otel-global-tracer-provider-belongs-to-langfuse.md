---
type: Integration quirk
title: Langfuse takes OpenTelemetry's process-wide tracer provider; any other exporter needs a provider of its own
description: "The Langfuse client registers OpenTelemetry's global tracer provider when none is set, and joins one that is. A span processor added to the global provider later receives Langfuse's spans, prompt and answer text included, and a second set_tracer_provider is refused. So the CloudWatch tracing (core/otel.py) and the PostHog Bedrock instrumentation (core/posthog_ai.py) each build their own TracerProvider and never touch the global one or its current-span context."
tags: [tracing, opentelemetry, langfuse, privacy, observability]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: backend/src/policy_atlas/core/otel.py
    title: "module docstring; `configure` builds a private `TracerProvider` and its own context variable"
  - resource: backend/src/policy_atlas/core/posthog_ai.py
    title: "the Bedrock instrumentation gets its provider passed directly"
  - resource: backend/src/policy_atlas/core/tracing.py
    title: "`get_langfuse` (the Langfuse client, built at start-up)"
  - resource: "https://github.com/langfuse/langfuse-python/blob/main/langfuse/_client/resource_manager.py"
    title: "Langfuse 4.x `_init_tracer_provider`: `set_tracer_provider` when the global one is still the proxy"
---

# Rule

OpenTelemetry (OTel, the tracing standard) keeps one **global tracer provider** per process:
the object that hands out tracers and sends their spans to the processors attached to it.
The Langfuse client (4.x in this repo) checks it on start: if none has been set, it creates
one and registers it globally; if one is set, it uses that one.

So in this process the global provider is Langfuse's. Consequences:

- A span processor (an exporter) added to the global provider receives every Langfuse span,
  with the prompt and answer text Langfuse records.
- `trace.set_tracer_provider` a second time is refused (OTel logs "Overriding of current
  TracerProvider is not allowed"), and spans from code that uses the global tracer go to
  Langfuse.
- OTel's "current span" context is Langfuse's too.

Any other tracing therefore builds its own `TracerProvider` and passes it explicitly:

- `core/otel.py` (traces to CloudWatch): its own provider, its own tracer, its own context
  variable for the current span. Prompt and answer text go only on a model-call span, and only
  when `TRACE_MODEL_IO=1`.
- `core/posthog_ai.py` (Bedrock calls to PostHog): `BotocoreInstrumentor().instrument(
  tracer_provider=provider)` with a provider of its own.

# Watch out

- An OTel instrumentation library uses the global provider unless a `tracer_provider` is
  passed in, so its spans go to Langfuse by default.
- Initialising another provider globally *before* Langfuse starts would make Langfuse join it,
  and that provider's exporters would then receive Langfuse's spans.
