"""OpenTelemetry traces of runs, steps, model calls and API requests (staging and production).

In plain terms: a trace is a tree of timed boxes ("spans") for one piece of
work. A run is one trace: a root span from the worker's claim to the run's end,
a child span for each step, and a child of the step for each model call. Each
API request is its own trace; the request that queues a run and the run's
root span point at each other (an attribute on the request, a span link on the
run). The spans go to the CloudWatch agent beside the container
(``OTEL_EXPORTER_OTLP_ENDPOINT``), which sends them to CloudWatch Transaction
Search. AWS's span-metrics processor (``cloudwatch-plugin-otel``) also counts
every finished span (calls, errors, duration) and sends those figures as
OpenTelemetry metrics to the same agent: CloudWatch Omni's service views are
drawn from them. Without that variable nothing here records anything.

The trace id of a run is the run's id (both are 128-bit numbers), so the
queue carries no trace id: whichever worker claims the run, and every later
claim of it (a resume), writes into the same trace. Log lines carry the same
id as ``trace_id`` (and the current span's id as ``span_id``).

Langfuse is left exactly as it is. These spans live in their own tracer and
their own context variable, never in OpenTelemetry's process-wide provider or
current-span context, which Langfuse owns. Prompt and answer text go on a
model-call span only, and only when ``TRACE_MODEL_IO`` is on; no other span
and no attribute anywhere else carries text.
"""

from __future__ import annotations

import contextvars
import json
import os
import uuid
from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import Link, SpanContext, SpanKind, Status, StatusCode, TraceFlags
from plugins.opentelemetry.cloudwatch import (  # type: ignore[import-untyped]
    SpanMetricsConnector,
)

#: The longest prompt or answer text kept on one span, in characters. A span is
#: stored as one CloudWatch log event, which holds at most 256 KB.
TEXT_LIMIT = 60_000


#: The span attribute for each Langfuse token count.
_TOKEN_ATTRIBUTES = {
    "prompt_tokens": "gen_ai.usage.input_tokens",
    "completion_tokens": "gen_ai.usage.output_tokens",
    "total_tokens": "policy_atlas.usage.total_tokens",
}


#: The key in a run's queue payload that holds the ids of the span that queued it.
LINK_KEY = "trace_link"


@dataclass(frozen=True)
class _Tracing:
    provider: TracerProvider
    meters: MeterProvider | None
    tracer: trace.Tracer
    model_io: bool


_tracing: _Tracing | None = None
#: The span the code is inside now (run, step), for this thread of work.
_span: contextvars.ContextVar[trace.Span | None] = contextvars.ContextVar(
    "policy_atlas_otel_span", default=None
)
#: The trace id the next root span takes (a run's id), when one is set.
_next_trace_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "policy_atlas_otel_trace_id", default=None
)
#: The opaque id of the person the work is for, put on model-call spans.
_user_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "policy_atlas_otel_user_id", default=None
)


class _RunTraceIds(RandomIdGenerator):
    """Random ids, except that a run's root span takes the run's id as its trace id."""

    def generate_trace_id(self) -> int:
        return _next_trace_id.get() or super().generate_trace_id()


def configure(
    processor: SpanProcessor | None = None, metric_reader: MetricReader | None = None
) -> bool:
    """Turn tracing on for this process when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set.

    Call once at process start. The service name and the resource attributes
    come from ``OTEL_SERVICE_NAME`` and ``OTEL_RESOURCE_ATTRIBUTES``. Spans go
    to ``<endpoint>/v1/traces``; the span metrics to ``<endpoint>/v1/metrics``
    once a minute. Both providers are this module's own, never the global ones.

    Args:
        processor: Where spans go instead of the OTLP exporter (tests pass an
            in-memory one); given, tracing is on whatever the environment says.
        metric_reader: Where span metrics go instead of the OTLP exporter
            (tests pass an in-memory reader); with ``processor`` given and no
            reader, no span metrics are made.

    Returns:
        Whether tracing is on.
    """
    global _tracing
    if processor is None:
        if _tracing is not None:
            return True
        if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
            return False
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter: SpanExporter = OTLPSpanExporter()
        processor = BatchSpanProcessor(exporter)
        metric_reader = PeriodicExportingMetricReader(OTLPMetricExporter())
    resource = Resource.create()
    # The default sampler keeps every span, so the plugin's always-record
    # sampler (which turns a dropped span into a counted one) is not needed.
    provider = TracerProvider(resource=resource, id_generator=_RunTraceIds())
    meters = None
    if metric_reader is not None:
        meters = MeterProvider(metric_readers=[metric_reader], resource=resource)
        # Reads only names, kinds, status and a fixed list of low-cardinality
        # attributes (never gen_ai.input/output.messages); its errors are swallowed.
        provider.add_span_processor(SpanMetricsConnector(meter_provider=meters))
    provider.add_span_processor(processor)
    _tracing = _Tracing(
        provider=provider,
        meters=meters,
        tracer=provider.get_tracer("policy_atlas"),
        model_io=os.environ.get("TRACE_MODEL_IO") == "1",
    )
    return True


#: The flush's share of the stop time. The container has 120 s from the stop
#: signal. The worker waits at most 90 s for its step ends, so it is done by
#: 95 s. The API's server closes within 100 s and its step-end wait ends 90 s
#: after the signal, so it is done by 105 s, which leaves room for Langfuse's
#: own flush before 120 s.
SHUTDOWN_FLUSH_S = 5.0


def shutdown(timeout_s: float) -> None:
    """Send the spans still waiting, within ``timeout_s`` seconds, then stop tracing.

    Call it once on the way out, after the runs and requests have ended.

    Args:
        timeout_s: The longest wait for the spans to be sent.
    """
    global _tracing
    current, _tracing = _tracing, None
    if current is not None:
        current.provider.force_flush(timeout_millis=int(timeout_s * 1000))
        current.provider.shutdown()
        if current.meters is not None:
            # The last figures, sent within the same budget.
            current.meters.shutdown(timeout_millis=int(timeout_s * 1000))


def trace_id() -> str | None:
    """The current trace id as 32 hexadecimal characters, or ``None`` outside a span."""
    span = _span.get()
    if span is None:
        return None
    return format(span.get_span_context().trace_id, "032x")


def add_trace_id(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """A log processor: add ``trace_id`` and ``span_id`` to a line written inside a span.

    They are written as OpenTelemetry writes them (32 and 16 lower-case hex
    digits), the form CloudWatch Omni matches to open a trace's log lines.

    Args:
        _logger: Unused (the structlog processor signature).
        _method: Unused.
        event_dict: The line's fields.

    Returns:
        The fields, with ``trace_id`` and ``span_id`` when tracing is on and a
        span is open.
    """
    span = _span.get()
    if span is not None:
        context = span.get_span_context()
        event_dict.setdefault("trace_id", format(context.trace_id, "032x"))
        event_dict.setdefault("span_id", format(context.span_id, "016x"))
    return event_dict


def set_user(user_id: str | None) -> contextvars.Token[str | None]:
    """Name the person the work in this context is for (an opaque id), for model-call spans.

    Returns:
        The token that puts the earlier value back (``reset_user``).
    """
    return _user_id.set(user_id)


def reset_user(token: contextvars.Token[str | None]) -> None:
    """Put back the user id that :func:`set_user` replaced."""
    _user_id.reset(token)


@contextmanager
def _child(
    name: str,
    attributes: Mapping[str, Any],
    *,
    kind: SpanKind = SpanKind.INTERNAL,
    root_trace_id: int | None = None,
    current: bool = True,
    links: list[Link] | None = None,
) -> Iterator[trace.Span | None]:
    """A span under the current one (a root when there is none); ``None`` when tracing is off."""
    tracing = _tracing
    if tracing is None:
        yield None
        return
    parent = _span.get()
    trace_token = _next_trace_id.set(root_trace_id)
    try:
        span = tracing.tracer.start_span(
            name,
            context=trace.set_span_in_context(parent) if parent is not None else None,
            kind=kind,
            attributes={key: value for key, value in attributes.items() if value is not None},
            links=links,
        )
    finally:
        _next_trace_id.reset(trace_token)
    token = _span.set(span) if current else None
    try:
        yield span
    except BaseException as exc:
        # The error's class only: a message can quote user text.
        span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
        span.set_attribute("error.type", type(exc).__name__)
        raise
    finally:
        if token is not None:
            _span.reset(token)
        span.end()


def run_trace_id(capability_run_id: uuid.UUID) -> str:
    """The trace id of a run, as traces and log lines write it: the run's own id.

    Args:
        capability_run_id: The run.

    Returns:
        32 lower-case hex digits.
    """
    return format(capability_run_id.int, "032x")


def link_to_current(capability_run_id: uuid.UUID) -> dict[str, str] | None:
    """Note a queued run on the current span, and return that span's ids for the run's link.

    The current span (the request that starts the run, or the step that queues
    a follow-on) gains ``policy_atlas.queued_run_trace_id``, the run's trace id,
    so a person can go from it to the run. The ids returned go in the run's
    queue payload under :data:`LINK_KEY`, for :func:`run_span`'s link back.

    Args:
        capability_run_id: The run being queued.

    Returns:
        ``{"trace_id", "span_id"}`` in hex, or ``None`` outside a span.
    """
    span = _span.get()
    if span is None:
        return None
    span.set_attribute("policy_atlas.queued_run_trace_id", run_trace_id(capability_run_id))
    context = span.get_span_context()
    return {
        "trace_id": format(context.trace_id, "032x"),
        "span_id": format(context.span_id, "016x"),
    }


def _link(ids: Any) -> list[Link] | None:
    """A span link from :func:`link_to_current`'s ids; ``None`` for anything else."""
    try:
        context = SpanContext(
            int(ids["trace_id"], 16),
            int(ids["span_id"], 16),
            is_remote=True,
            trace_flags=TraceFlags(TraceFlags.SAMPLED),
        )
    except (KeyError, TypeError, ValueError):
        return None
    return [Link(context)] if context.is_valid else None


@contextmanager
def run_span(
    *,
    capability_run_id: uuid.UUID,
    task_id: uuid.UUID,
    capability: str,
    start_surface: str | None,
    link: Any = None,
) -> Iterator[None]:
    """The root span of a run, from its claim to its end; its trace id is the run's id.

    Args:
        capability_run_id: The run.
        task_id: Its task (also ``session.id``, which groups a task's runs as
            one session in CloudWatch Omni).
        capability: Its capability.
        start_surface: Where it was started.
        link: The ids of the span that queued the run (its queue payload's
            :data:`LINK_KEY`), linked from this span; anything else is ignored.
    """
    with _child(
        "run",
        {
            "policy_atlas.run_id": str(capability_run_id),
            "policy_atlas.task_id": str(task_id),
            "policy_atlas.capability": capability,
            "policy_atlas.start_surface": start_surface,
            "session.id": str(task_id),
        },
        kind=SpanKind.CONSUMER,
        root_trace_id=capability_run_id.int,
        links=_link(link) if link is not None else None,
    ):
        yield


@contextmanager
def step_span(*, step: str, walk_id: uuid.UUID) -> Iterator[None]:
    """A span for one try of one step of a walk.

    Args:
        step: The step (component) name.
        walk_id: The walk the step belongs to.
    """
    with _child(f"step {step}", {"policy_atlas.step": step, "policy_atlas.walk_id": str(walk_id)}):
        yield


@contextmanager
def model_call_span(*, step: str, name: str, attempt: int) -> Iterator[trace.Span | None]:
    """A span for one attempt of one model call; ``None`` when tracing is off.

    It follows OpenTelemetry's generative-AI convention (a client span named
    ``chat <model>``, with ``gen_ai.operation.name`` and the provider), which
    CloudWatch Omni's AI views and its cost estimate read.

    Args:
        step: The model route step.
        name: The call's name (as Langfuse shows it).
        attempt: The attempt number, from 1.

    Yields:
        The span, for :func:`record_model_call`.
    """
    provider = _provider() if _tracing is not None else None
    with _child(
        "chat",
        {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": provider,
            # The older name of the same attribute; Omni's cost view groups by it.
            "gen_ai.system": provider,
            "policy_atlas.step": step,
            "policy_atlas.call": name,
            "policy_atlas.attempt": attempt,
            "user.id": _user_id.get(),
        },
        kind=SpanKind.CLIENT,
        current=False,
    ) as span:
        yield span


def _provider() -> str | None:
    """The convention's provider name for this process's model route, or ``None``."""
    from policy_atlas.core import model_routes

    try:
        bedrock = model_routes.route().api_key_env == model_routes.BEDROCK_KEY_ENV
    except Exception:  # noqa: BLE001 - a span attribute never fails a model call
        return None
    return "aws.bedrock" if bedrock else "openai"


def record_model_call(
    span: trace.Span,
    *,
    input: Any = None,
    output: Any = None,
    model: str | None = None,
    usage_details: Mapping[str, Any] | None = None,
    prompt_version: str | None = None,
) -> None:
    """Put a model call's model, tokens and prompt version on its span; text only with model I/O on.

    Args:
        span: The model-call span.
        input: The prompt (messages), already stripped of files.
        output: The answer.
        model: The model id.
        usage_details: Token counts as Langfuse takes them (``prompt_tokens``,
            ``completion_tokens``, ``total_tokens``).
        prompt_version: The version of the prompt file the call used.
    """
    if model is not None:
        span.set_attribute("gen_ai.request.model", model)
        span.update_name(f"chat {model}")
    if prompt_version is not None:
        span.set_attribute("policy_atlas.prompt_version", prompt_version)
    for kind, count in (usage_details or {}).items():
        if isinstance(count, int):
            span.set_attribute(_TOKEN_ATTRIBUTES.get(kind, f"policy_atlas.usage.{kind}"), count)
    tracing = _tracing
    if tracing is None or not tracing.model_io:
        return
    for key, value in (("gen_ai.input.messages", input), ("gen_ai.output.messages", output)):
        if value is not None:
            text = value if isinstance(value, str) else json.dumps(value, default=str)
            span.set_attribute(key, text[:TEXT_LIMIT])


class RequestSpans:
    """ASGI middleware: one server span for each HTTP request, named by its route.

    The span keeps the method, the route template and the status code; never
    the query string (it can hold an unsubscribe token) or a body.

    Args:
        app: The ASGI application it wraps.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        with _child(
            f"HTTP {scope['method']}",
            {"http.request.method": scope["method"]},
            kind=SpanKind.SERVER,
        ) as span:
            if span is None:  # tracing off, or stopped while the process shuts down
                await self.app(scope, receive, send)
                return

            async def send_status(message: Any) -> None:
                if message["type"] == "http.response.start":
                    status = int(message["status"])
                    span.set_attribute("http.response.status_code", status)
                    if status >= 500:
                        span.set_status(Status(StatusCode.ERROR))
                        span.set_attribute("error.type", str(status))
                await send(message)

            try:
                await self.app(scope, receive, send_status)
            finally:
                route = getattr(scope.get("route"), "path", None)
                if route:
                    span.set_attribute("http.route", route)
                    span.update_name(f"HTTP {scope['method']} {route}")
