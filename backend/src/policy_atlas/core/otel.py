"""One set of OpenTelemetry spans, sent to Langfuse and to CloudWatch.

In plain terms: a trace is a tree of timed boxes ("spans") for one piece of
work. This module owns the process's one tracer provider (the object that
makes spans and hands them to exporters). Langfuse's client is given the same
provider (``core.tracing.get_langfuse``), so a model call that Langfuse records
(a "generation") sits in the same tree as the run and step spans made here, with
the same ids in both tools.

The shape:

- A run is one trace: ``run:<capability>``, whose trace id is the run's own id,
  so every claim of the run (a resume on another worker too) writes into it.
  Under it, ``component:<component>`` for each try of a step, whose span id is
  made from the step's ``runs.run_id`` (scores find it from the stored row).
  Under that, Langfuse's generations, one for each attempt of a model call.
- A child walk (an option search, an assessment, a theory-of-change item) is
  a trace of its own, ``run:<capability>`` with the child walk's id, linked to
  the parent's step. Every span carries ``policy_atlas.top_run_id``, the run at
  the top, so a whole piece of work can be summed.
- A chat turn (``run:chat``) and a Task Agent turn (``turn:task_agent``) are
  each one trace, opened in the thread that runs the turn.
- A web request is one trace of its own (``HTTP <method> <route>``); the request
  that queues a run and the run point at each other.

Where spans go:

- **Langfuse** gets its own spans and the run, step and turn spans, never the
  web request spans (health checks and polling would flood it). Langfuse's
  copy is never changed here.
- **CloudWatch** (the agent beside the container, ``OTEL_EXPORTER_OTLP_ENDPOINT``)
  gets every span as a copy rewritten by :class:`CloudWatchCopy`: Langfuse's
  attributes become OpenTelemetry's generative-AI convention, which CloudWatch
  Omni reads, and prompt, answer and trace text is dropped unless
  ``TRACE_MODEL_IO=1``. AWS's span-metrics package counts the copies (calls,
  errors, duration by span name) for Omni's service views.

Each destination has its own batch queue, so one that is down neither slows
nor drops the other, and nothing here raises into a request, a walk or a model
call. With neither Langfuse keys nor the endpoint set (tests, stub mode)
nothing is installed and every function here does nothing.
"""

from __future__ import annotations

import contextvars
import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import Link, SpanContext, SpanKind, Status, StatusCode, TraceFlags
from plugins.opentelemetry.cloudwatch import (  # type: ignore[import-untyped]
    SpanMetricsConnector,
)

#: The longest prompt or answer text kept on one CloudWatch span, in characters.
#: A span is stored as one CloudWatch log event, which holds at most 256 KB.
TEXT_LIMIT = 60_000
#: The key in a run's queue payload that holds the ids of the span that queued it.
LINK_KEY = "trace_link"
#: The tracer of the spans Langfuse also gets (runs, steps, turns).
TRACER_NAME = "policy_atlas"
#: The tracer of web request spans (CloudWatch only).
REQUEST_TRACER_NAME = "policy_atlas.http"
#: Seconds CloudWatch's exporter waits for the agent on one send.
EXPORT_TIMEOUT_S = 5
#: The flush's share of the stop time. The container has 120 s from the stop
#: signal. The worker waits at most 90 s for its step ends, so it is done by
#: 95 s. The API's server closes within 100 s and its step-end wait ends 90 s
#: after the signal, so it is done by 105 s. The flush, then Langfuse's own
#: shutdown and the provider's stop (``STOP_S`` each), end within 9 s.
SHUTDOWN_FLUSH_S = 5.0
#: The wait for each of the two steps after the flush, whose queues are then empty.
STOP_S = 2.0


@dataclass(frozen=True)
class _Tracing:
    provider: TracerProvider
    meters: MeterProvider | None
    tracer: trace.Tracer
    request_tracer: trace.Tracer
    cloudwatch: SpanProcessor | None


_tracing: _Tracing | None = None
#: Set by :func:`shutdown`: a later :func:`configure` from the environment (a
#: thread asking for Langfuse after the stop) makes no new provider.
_stopped = False
#: The trace id the next root span takes (a run's or a child walk's id).
_next_trace_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "policy_atlas_otel_trace_id", default=None
)
#: The span id the next span takes (a step try's, from its ``runs.run_id``).
_next_span_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "policy_atlas_otel_span_id", default=None
)
#: The run at the top of the work in this context (``policy_atlas.top_run_id``).
_top_run: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "policy_atlas_otel_top_run", default=None
)
#: The step try's span the code is inside, for scores and its input and output.
_step: contextvars.ContextVar[trace.Span | None] = contextvars.ContextVar(
    "policy_atlas_otel_step", default=None
)
#: The opaque id of the person the work is for (``user.id`` on every new span).
_user_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "policy_atlas_otel_user_id", default=None
)
#: The session the work is in (``session.id`` on every new span), as Langfuse's.
_session_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "policy_atlas_otel_session_id", default=None
)
#: The root span of the trace the code is in (a run, a child walk, a turn), for
#: the trace's input and output.
_root: contextvars.ContextVar[trace.Span | None] = contextvars.ContextVar(
    "policy_atlas_otel_root", default=None
)

_SPAN_ID_MASK = (1 << 64) - 1


class _ChosenIds(RandomIdGenerator):
    """Random ids, except a run's root takes the run's id and a step try its row's id."""

    def generate_trace_id(self) -> int:
        return _next_trace_id.get() or super().generate_trace_id()

    def generate_span_id(self) -> int:
        return _next_span_id.get() or super().generate_span_id()


class _Context(SpanProcessor):
    """Put the top run, the session and the user of the context on every span it starts."""

    def on_start(self, span: Any, parent_context: Any = None) -> None:
        with suppress(Exception):  # an attribute never fails the work
            for name, value in (
                ("policy_atlas.top_run_id", _top_run.get()),
                ("session.id", _session_id.get()),
                ("user.id", _user_id.get()),
            ):
                if value is not None:
                    span.set_attribute(name, value)


def _resource() -> Resource:
    """The provider's resource: OpenTelemetry's, plus the environment and release.

    Langfuse's own provider put ``langfuse.environment`` and ``langfuse.release``
    on its resource from ``LANGFUSE_TRACING_ENVIRONMENT`` and ``LANGFUSE_RELEASE``
    (or a CI's commit variable), so they are put here from the same settings.
    CloudWatch gets ``deployment.environment.name`` (when ``OTEL_RESOURCE_ATTRIBUTES``
    does not set it) and ``service.version`` = the image's ``RELEASE``.
    """
    from langfuse._utils.environment import get_common_release_envs

    environment = os.environ.get("LANGFUSE_TRACING_ENVIRONMENT")
    attributes = {
        "langfuse.environment": environment,
        "langfuse.release": os.environ.get("LANGFUSE_RELEASE") or get_common_release_envs(),
        "service.version": os.environ.get("RELEASE"),
    }
    if "deployment.environment.name" not in os.environ.get("OTEL_RESOURCE_ATTRIBUTES", ""):
        attributes["deployment.environment.name"] = environment
    return Resource.create({key: value for key, value in attributes.items() if value})


def is_on() -> bool:
    """Whether tracing is on in this process (a provider exists)."""
    return _tracing is not None


def sends_to_cloudwatch() -> bool:
    """Whether spans go to CloudWatch (web request spans are made only then)."""
    return _tracing is not None and _tracing.cloudwatch is not None


def configure(
    cloudwatch: SpanExporter | None = None,
    metric_reader: MetricReader | None = None,
    *,
    langfuse: bool | None = None,
    sync: bool = False,
) -> bool:
    """Make the process's tracer provider when Langfuse or CloudWatch tracing is configured.

    Call once at process start; later calls return what the first decided.
    CloudWatch tracing is on when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set (spans
    to ``<endpoint>/v1/traces``, span metrics to ``<endpoint>/v1/metrics`` once
    a minute; service name and resource attributes from ``OTEL_SERVICE_NAME``
    and ``OTEL_RESOURCE_ATTRIBUTES``). Langfuse is on when its keys are set;
    its client joins this provider (``core.tracing.get_langfuse``).

    Args:
        cloudwatch: Where the CloudWatch copies go instead of the OTLP exporter
            (tests pass an in-memory one); given, CloudWatch tracing is on.
        metric_reader: Where span metrics go instead of the OTLP exporter
            (tests pass an in-memory reader).
        langfuse: Whether Langfuse is on; ``None`` reads its keys from the
            environment.
        sync: Export each span as it ends (tests), not in a background batch.

    Returns:
        Whether tracing is on.
    """
    global _tracing, _stopped
    if cloudwatch is None and langfuse is None:
        if _tracing is not None:
            return True
        if _stopped:
            return False
    _stopped = False
    if langfuse is None:
        langfuse = bool(os.environ.get("LANGFUSE_PUBLIC_KEY"))
    if cloudwatch is None and os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        cloudwatch = OTLPSpanExporter(timeout=EXPORT_TIMEOUT_S)
        metric_reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(timeout=EXPORT_TIMEOUT_S)
        )
    if cloudwatch is None and not langfuse:
        return False
    resource = _resource()
    # The default sampler keeps every span, so the plugin's always-record
    # sampler (which turns a dropped span into a counted one) is not needed.
    provider = TracerProvider(resource=resource, id_generator=_ChosenIds())
    provider.add_span_processor(_Context())
    meters = None
    cloudwatch_processor: SpanProcessor | None = None
    if cloudwatch is not None:
        connector = None
        if metric_reader is not None:
            meters = MeterProvider(metric_readers=[metric_reader], resource=resource)
            connector = SpanMetricsConnector(meter_provider=meters)
        copy = CloudWatchCopy(
            cloudwatch, model_io=os.environ.get("TRACE_MODEL_IO") == "1", count=connector
        )
        cloudwatch_processor = SimpleSpanProcessor(copy) if sync else BatchSpanProcessor(copy)
        provider.add_span_processor(cloudwatch_processor)
    _tracing = _Tracing(
        provider=provider,
        meters=meters,
        tracer=provider.get_tracer(TRACER_NAME),
        request_tracer=provider.get_tracer(REQUEST_TRACER_NAME),
        cloudwatch=cloudwatch_processor,
    )
    return True


def provider() -> TracerProvider | None:
    """The process's tracer provider (made now if Langfuse's keys are set), for Langfuse."""
    configure()
    return _tracing.provider if _tracing is not None else None


def to_langfuse(span: ReadableSpan) -> bool:
    """Langfuse's export rule: its own spans and ours (runs, steps, turns), not web requests.

    Args:
        span: A finished span.

    Returns:
        Whether Langfuse gets the span.
    """
    from langfuse.span_filter import is_default_export_span

    scope = span.instrumentation_scope.name if span.instrumentation_scope else None
    return scope == TRACER_NAME or bool(is_default_export_span(span))


def _parallel(works: Sequence[Callable[[], object]], timeout_s: float) -> None:
    """Run each of ``works`` on its own daemon thread and wait at most ``timeout_s`` for all."""
    deadline = time.monotonic() + timeout_s
    threads = []
    for work in works:

        def run(work: Callable[[], object] = work) -> None:
            with suppress(Exception):  # a flush never fails the stop
                work()

        thread = threading.Thread(target=run, name="policy-atlas-trace-flush", daemon=True)
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))


def _processors(provider: TracerProvider) -> list[Any]:
    """The span processors on the provider (Langfuse's included), each flushed on its own."""
    # The SDK keeps them on its multi-processor; the provider's own flush calls
    # them one after another, so one that hangs would hold the rest.
    found = list(getattr(getattr(provider, "_active_span_processor", None), "_span_processors", ()))
    return found or [provider]


def _flushes(provider: TracerProvider, timeout_ms: int) -> list[Callable[[], object]]:
    """One flush call for each span processor on the provider."""
    return [partial(processor.force_flush, timeout_ms) for processor in _processors(provider)]


def flush(timeout_s: float) -> None:
    """Send the spans waiting for both destinations, waiting at most ``timeout_s`` seconds.

    Each processor (Langfuse's, CloudWatch's) flushes on its own thread, so a
    destination that is slow or down never sits in front of the other.

    Args:
        timeout_s: The longest wait.
    """
    current = _tracing
    if current is not None:
        _parallel(_flushes(current.provider, int(timeout_s * 1000)), timeout_s)


def stop(langfuse_shutdown: Callable[[], object] | None) -> None:
    """Stop tracing at the end of the process, in the order that loses nothing; each step bounded.

    1. Every processor flushes on its own thread (:data:`SHUTDOWN_FLUSH_S`).
    2. CloudWatch's processor stops (:data:`STOP_S`), so a CloudWatch send that
       still hangs can no longer hold the provider's flush inside step 3.
    3. Langfuse's own shutdown (:data:`STOP_S`): its spans, already sent, and
       its score queue.
    4. The provider and the span metrics stop (:func:`shutdown`, :data:`STOP_S`).

    Args:
        langfuse_shutdown: The Langfuse client's ``shutdown``, or ``None``.
    """
    flush(SHUTDOWN_FLUSH_S)
    current = _tracing
    if current is not None and current.cloudwatch is not None:
        _parallel([current.cloudwatch.shutdown], STOP_S)
    if langfuse_shutdown is not None:
        _parallel([langfuse_shutdown], STOP_S)
    shutdown(STOP_S)


def shutdown(timeout_s: float) -> None:
    """Send the spans and figures still waiting, then stop; at most ``timeout_s`` seconds.

    After it, :func:`configure` from the environment makes no new provider.

    Args:
        timeout_s: The longest wait.
    """
    global _tracing, _stopped
    current, _tracing = _tracing, None
    _stopped = True
    if current is None:
        return
    flush_ms = int(timeout_s * 1000)

    def stop_provider() -> None:
        current.provider.shutdown()
        if current.meters is not None:
            current.meters.shutdown(timeout_millis=flush_ms)

    _parallel(_flushes(current.provider, flush_ms), timeout_s / 2)
    _parallel([stop_provider], timeout_s / 2)


def trace_id() -> str | None:
    """The current trace id as 32 hexadecimal characters, or ``None`` outside a span."""
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None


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
        The fields, with ``trace_id`` and ``span_id`` when a span is open.
    """
    context = trace.get_current_span().get_span_context()
    if context.is_valid:
        event_dict.setdefault("trace_id", format(context.trace_id, "032x"))
        event_dict.setdefault("span_id", format(context.span_id, "016x"))
    return event_dict


def _live() -> trace.Span | None:
    """The current span, when it is still recording (not ended, not a placeholder)."""
    span = trace.get_current_span()
    return span if span.is_recording() else None


@contextmanager
def scope(session_id: uuid.UUID | str | None, user_id: str | None) -> Iterator[None]:
    """Langfuse's session and user for the work in this block, on our spans too.

    Every span started in the block gets ``session.id`` and ``user.id``; the
    current span gets them too when it is still recording (a run's root opened
    before the scope). A span that has ended (a request's, when a job runs in a
    copy of its context) is left alone.

    Args:
        session_id: The session id, or ``None`` to keep the outer one.
        user_id: The opaque user id, or ``None`` to keep the outer one.
    """
    tokens = [
        (var, var.set(str(value)))
        for var, value in ((_session_id, session_id), (_user_id, user_id))
        if value is not None
    ]
    span = _live()
    if span is not None:
        with suppress(Exception):  # an attribute never fails the work
            if session_id is not None:
                span.set_attribute("session.id", str(session_id))
            if user_id is not None:
                span.set_attribute("user.id", user_id)
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def root() -> trace.Span | None:
    """The root span of the trace the code is in (a run, a child walk, a turn), or ``None``."""
    return _root.get()


def set_trace_io(input: str | None, output: str | None) -> None:
    """Write the trace's input and output (text, as Langfuse's attributes) on the trace's root.

    A Langfuse v3 server reads a trace's input and output from these attributes
    on its root. CloudWatch's copy keeps them only with ``TRACE_MODEL_IO=1``.

    Args:
        input: The input as JSON text, or ``None``.
        output: The output as JSON text, or ``None``.
    """
    root = _root.get()
    if root is None or not root.is_recording():
        return
    with suppress(Exception):  # an attribute never fails the work
        for key, value in (("input", input), ("output", output)):
            if value is not None:
                root.set_attribute(f"langfuse.trace.{key}", value)


@contextmanager
def _open(
    name: str,
    attributes: Mapping[str, Any],
    *,
    kind: SpanKind = SpanKind.INTERNAL,
    request: bool = False,
    root: bool = False,
    trace_id: int | None = None,
    span_id: int | None = None,
    links: Sequence[Link] | None = None,
) -> Iterator[trace.Span | None]:
    """A span made current for its block; ``None`` (and nothing done) when tracing is off.

    A failure to make or end the span is swallowed; an error in the block is
    recorded by its class only (a message can quote user text) and raised on.
    """
    span: trace.Span | None = None
    tracing = _tracing
    if tracing is not None:
        trace_token = _next_trace_id.set(trace_id)
        span_token = _next_span_id.set(span_id)
        try:
            span = (tracing.request_tracer if request else tracing.tracer).start_span(
                name,
                context=otel_context.Context() if root else None,
                kind=kind,
                attributes={key: value for key, value in attributes.items() if value is not None},
                links=links,
            )
        except Exception:  # noqa: BLE001 - tracing never fails the work
            span = None
        finally:
            _next_span_id.reset(span_token)
            _next_trace_id.reset(trace_token)
    if span is None:
        yield None
        return
    token = otel_context.attach(trace.set_span_in_context(span))
    try:
        yield span
    except BaseException as exc:
        try:
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            span.set_attribute("error.type", type(exc).__name__)
        except Exception:  # noqa: BLE001, S110 - tracing never fails the work
            pass
        raise
    finally:
        otel_context.detach(token)
        with suppress(Exception):  # tracing never fails the work
            span.end()


def run_trace_id(capability_run_id: uuid.UUID) -> str:
    """The trace id of a run, as traces and log lines write it: the run's own id.

    Args:
        capability_run_id: The run (or child walk).

    Returns:
        32 lower-case hex digits.
    """
    return format(capability_run_id.int, "032x")


def step_span_id(run_id: uuid.UUID | str) -> str:
    """The span id of a step try's ``component:<component>`` span, from its ``runs.run_id``.

    Langfuse calls it the step's observation id: a score on a step names it.

    Args:
        run_id: The step try's ``runs.run_id``.

    Returns:
        16 lower-case hex digits.
    """
    value = uuid.UUID(str(run_id)).int & _SPAN_ID_MASK
    return format(value or 1, "016x")


def current_step() -> trace.Span | None:
    """The ``component:<component>`` span of the step try the code is inside, or ``None``."""
    return _step.get()


def ids(span: trace.Span) -> tuple[str, str]:
    """A span's trace id and span id, in hex (Langfuse's trace id and observation id).

    Args:
        span: The span.

    Returns:
        32 and 16 lower-case hex digits.
    """
    context = span.get_span_context()
    return format(context.trace_id, "032x"), format(context.span_id, "016x")


def link_to_current(capability_run_id: uuid.UUID) -> dict[str, str] | None:
    """Note a queued run on the current span, and return that span's ids for the run's link.

    The current span (the request that starts the run, or the step that queues
    a follow-on) gains ``policy_atlas.queued_run_trace_id``, the run's trace id,
    so a person can go from it to the run. The ids returned go in the run's
    queue payload under :data:`LINK_KEY`, for :func:`run_span`'s link back.

    Args:
        capability_run_id: The run being queued.

    Returns:
        ``{"trace_id", "span_id"}`` in hex, or ``None`` outside a live span.
    """
    span = _live()
    if span is None:  # outside a span, or in a copy of an ended request's context
        return None
    context = span.get_span_context()
    with suppress(Exception):  # an attribute never fails the work
        span.set_attribute("policy_atlas.queued_run_trace_id", run_trace_id(capability_run_id))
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
def _rooted(span: trace.Span | None) -> Iterator[None]:
    """Make ``span`` the trace's root for the block (its input and output), and no step current."""
    root_token = _root.set(span)
    step_token = _step.set(None)
    try:
        yield
    finally:
        _step.reset(step_token)
        _root.reset(root_token)


@contextmanager
def _top(run_id: str) -> Iterator[None]:
    token = _top_run.set(run_id)
    try:
        yield
    finally:
        _top_run.reset(token)


@contextmanager
def run_span(
    *,
    capability_run_id: uuid.UUID,
    task_id: uuid.UUID,
    capability: str,
    start_surface: str | None,
    link: Any = None,
    fence: int | None = None,
    resumed: bool = False,
) -> Iterator[None]:
    """The root span of a parentless run, from a claim to its end; trace id = the run's id.

    A later claim of the run (a resume on any worker) opens another root in the
    same trace, marked ``policy_atlas.resumed``; the root and the unfinished
    step of the process that died were never sent, so their ended children
    show without a parent.

    Args:
        capability_run_id: The run.
        task_id: Its task (also ``session.id``, as Langfuse's session).
        capability: Its capability (the span is ``run:<capability>``).
        start_surface: Where it was started.
        link: The ids of the span that queued the run (its queue payload's
            :data:`LINK_KEY`), linked from this span; anything else is ignored.
        fence: The claim's fencing number (one more for each claim).
        resumed: Whether this is a later claim of the run, not its first.
    """
    with (
        _top(str(capability_run_id)),
        _open(
            f"run:{capability}",
            {
                "policy_atlas.run_id": str(capability_run_id),
                "policy_atlas.task_id": str(task_id),
                "policy_atlas.capability": capability,
                "policy_atlas.start_surface": start_surface,
                "policy_atlas.fence": fence,
                "policy_atlas.resumed": resumed,
                "session.id": str(task_id),
            },
            kind=SpanKind.CONSUMER,
            root=True,
            trace_id=capability_run_id.int,
            links=_link(link) if link is not None else None,
        ) as span,
        _rooted(span),
    ):
        yield


@contextmanager
def child_walk_span(
    *,
    capability_run_id: uuid.UUID,
    parent_capability_run_id: uuid.UUID,
    task_id: uuid.UUID,
    capability: str,
) -> Iterator[None]:
    """A child walk's own trace (trace id = its id), linked to the span that started it.

    Args:
        capability_run_id: The child walk.
        parent_capability_run_id: The walk that asked for it.
        task_id: Its task (``session.id``).
        capability: Its capability (the span is ``run:<capability>``).
    """
    parent = trace.get_current_span().get_span_context()
    top = _top_run.get() or str(parent_capability_run_id)
    with (
        _top(top),
        _open(
            f"run:{capability}",
            {
                "policy_atlas.run_id": str(capability_run_id),
                "policy_atlas.parent_run_id": str(parent_capability_run_id),
                "policy_atlas.task_id": str(task_id),
                "policy_atlas.capability": capability,
                "session.id": str(task_id),
            },
            root=True,
            trace_id=capability_run_id.int,
            links=[Link(parent)] if parent.is_valid else None,
        ) as span,
        _rooted(span),
    ):
        yield


@contextmanager
def step_span(
    *, step: str, walk_id: uuid.UUID, run_id: uuid.UUID, attempt: int | None = None
) -> Iterator[None]:
    """The ``component:<component>`` span of one try of one step; its id comes from ``run_id``.

    Args:
        step: The step (component) name.
        walk_id: The walk the step belongs to.
        run_id: The try's ``runs.run_id``.
        attempt: The try's number in its slot, from 1.
    """
    with _open(
        f"component:{step}",
        {
            "policy_atlas.step": step,
            "policy_atlas.walk_id": str(walk_id),
            "policy_atlas.step_run_id": str(run_id),
            "policy_atlas.attempt": attempt,
        },
        span_id=int(step_span_id(run_id), 16),
    ) as span:
        token = _step.set(span) if span is not None else None
        try:
            yield
        finally:
            if token is not None:
                _step.reset(token)


@contextmanager
def turn_span(name: str, attributes: Mapping[str, Any] | None = None) -> Iterator[Any]:
    """A turn's span (``run:chat``, ``turn:task_agent``): a trace's root, or a child inside one.

    It is a child of the current span when that is one Langfuse also gets (a
    chat answer inside a Task Agent turn); otherwise the root of its own
    trace, linked to a web request it runs inside.

    Args:
        name: The span name.
        attributes: Its attributes (ids only, no text).

    Yields:
        The span, or ``None`` when tracing is off.
    """
    current = trace.get_current_span()
    context = current.get_span_context()
    tracer_name = getattr(getattr(current, "instrumentation_scope", None), "name", None)
    root = not current.is_recording() or tracer_name == REQUEST_TRACER_NAME
    with _open(
        name,
        attributes or {},
        root=root,
        links=[Link(context)] if root and context.is_valid else None,
    ) as span:
        if root:
            with _rooted(span):
                yield span
        else:
            step_token = _step.set(None)
            try:
                yield span
            finally:
                _step.reset(step_token)


@contextmanager
def model_call_span(
    *, step: str, name: str, attempt: int, call_id: str | None = None
) -> Iterator[None]:
    """A model-call span for when Langfuse is off; with Langfuse on, its generation is the span.

    Args:
        step: The model route step.
        name: The call's name (as Langfuse names its generation).
        attempt: The attempt number, from 1.
        call_id: The id the attempts of one call share (``logical_call_id``).
    """
    with _open(
        name,
        {
            "gen_ai.operation.name": "chat",
            "policy_atlas.step": step,
            "policy_atlas.attempt": attempt,
            "policy_atlas.logical_call_id": call_id,
            "user.id": _user_id.get(),
        },
        kind=SpanKind.CLIENT,
    ):
        yield


def record_score(name: str, value: Any) -> None:
    """Add a score to the current span as a ``gen_ai.evaluation.result`` event (numbers only).

    Args:
        name: The score name.
        value: The score.
    """
    span = _live()
    if span is None or isinstance(value, bool) or not isinstance(value, int | float):
        return
    with suppress(Exception):  # a score never fails the work
        span.add_event(
            "gen_ai.evaluation.result",
            {"gen_ai.evaluation.name": name, "gen_ai.evaluation.score.value": float(value)},
        )


# --- the CloudWatch copy -----------------------------------------------------

#: Attributes kept as they are on a CloudWatch copy, by prefix (ids and figures, no text).
_KEPT_PREFIXES = ("policy_atlas.", "http.", "gen_ai.usage.", "session.id", "user.id", "error.type")
#: The other ``gen_ai.`` attributes a CloudWatch copy keeps (an allow-list: a
#: text-bearing name such as ``gen_ai.prompt`` never passes).
_GEN_AI_KEPT = frozenset({"gen_ai.operation.name", "gen_ai.provider.name", "gen_ai.system",
                          "gen_ai.request.model"})
#: Langfuse's metadata keys kept on a CloudWatch copy, and their names there.
_METADATA = {
    "step": "policy_atlas.step",
    "attempt": "policy_atlas.attempt",
    "logical_call_id": "policy_atlas.logical_call_id",
    "prompt_version": "policy_atlas.prompt_version",
}
#: Langfuse's token counts (``core.usage.usage_details``) and the convention's names.
_TOKENS = {
    "prompt_tokens": "gen_ai.usage.input_tokens",
    "input": "gen_ai.usage.input_tokens",
    "completion_tokens": "gen_ai.usage.output_tokens",
    "output": "gen_ai.usage.output_tokens",
    "total_tokens": "policy_atlas.usage.total_tokens",
    "total": "policy_atlas.usage.total_tokens",
    "cached_tokens": "gen_ai.usage.cache_read.input_tokens",
    "cache_write_tokens": "gen_ai.usage.cache_creation.input_tokens",
    "reasoning_tokens": "gen_ai.usage.reasoning.output_tokens",
}
#: Langfuse's observation types that are model calls, and the convention's operation.
_OPERATIONS = {"generation": "chat", "embedding": "embeddings"}
_LF = "langfuse.observation."


def _provider() -> str | None:
    """The convention's provider name for this process's model route, or ``None``."""
    from policy_atlas.core import model_routes

    try:
        bedrock = model_routes.route().api_key_env == model_routes.BEDROCK_KEY_ENV
    except Exception:  # noqa: BLE001 - a span attribute never fails anything
        return None
    return "aws.bedrock" if bedrock else "openai"


def _error_class(message: Any) -> str:
    """The error's class from a ``"<Class>: <message>"`` status message (never the message)."""
    head = str(message).split(":", 1)[0].strip()
    return head if head.isidentifier() else "Error"


def _text(value: Any) -> str:
    return (value if isinstance(value, str) else json.dumps(value, default=str))[:TEXT_LIMIT]


def cloudwatch_attributes(
    attributes: Mapping[str, Any], *, model_io: bool
) -> tuple[dict[str, Any], bool, str | None]:
    """A span's attributes as CloudWatch gets them, from Langfuse's names to the convention's.

    Args:
        attributes: The span's attributes as made.
        model_io: Whether prompt and answer text may go (``TRACE_MODEL_IO``).

    Returns:
        The attributes, whether the span is a model call (a client span), and
        the error class when Langfuse marked the span as an error.
    """
    out: dict[str, Any] = {
        key: value
        for key, value in attributes.items()
        if (key.startswith(_KEPT_PREFIXES) or key in _GEN_AI_KEPT)
        and not key.startswith(("policy_atlas.input", "policy_atlas.output", "policy_atlas.trace."))
    }
    operation = _OPERATIONS.get(str(attributes.get(_LF + "type")))
    if operation is not None:
        out["gen_ai.operation.name"] = operation
        provider_name = _provider()
        if provider_name is not None:
            out["gen_ai.provider.name"] = provider_name
            # The older name of the same attribute; Omni's cost view groups by it.
            out["gen_ai.system"] = provider_name
    model = attributes.get(_LF + "model.name")
    if model is not None:
        out["gen_ai.request.model"] = model
    for key, name in _METADATA.items():
        value = attributes.get(_LF + "metadata." + key)
        if value is not None:
            out[name] = value
    usage = attributes.get(_LF + "usage_details")
    if usage is not None:
        counts = json.loads(usage) if isinstance(usage, str) else dict(usage)
        # The cache and reasoning counts come nested, as Langfuse takes them.
        for nested in ("prompt_tokens_details", "completion_tokens_details"):
            details = counts.pop(nested, None)
            if isinstance(details, Mapping):
                counts.update(details)
        for kind, count in counts.items():
            if isinstance(count, int) and not isinstance(count, bool) and kind in _TOKENS:
                out[_TOKENS[kind]] = count
    if model_io:  # the only way text reaches a CloudWatch copy
        for source in ("input", "output"):
            value = attributes.get(_LF + source)
            if value is not None:
                where = f"gen_ai.{source}.messages" if operation else f"policy_atlas.{source}"
                out[where] = _text(value)
            trace_value = attributes.get(f"langfuse.trace.{source}")
            if trace_value is not None:
                out[f"policy_atlas.trace.{source}"] = _text(trace_value)
    error = None
    if attributes.get(_LF + "level") == "ERROR":
        error = _error_class(attributes.get(_LF + "status_message", "Error"))
        out["error.type"] = error
    return out, operation is not None, error


class CloudWatchCopy(SpanExporter):
    """Send CloudWatch a rewritten copy of each span; the span itself is never changed.

    The copy keeps the name, the ids, the links and the times. Its attributes
    are :func:`cloudwatch_attributes`; a model call becomes a client span; an
    error keeps its class only (no message, no exception event); only score
    events are kept. The span-metrics processor counts the copies.

    Args:
        exporter: The exporter the copies go to (the OTLP exporter to the agent).
        model_io: Whether prompt and answer text may go (``TRACE_MODEL_IO``).
        count: The span-metrics processor, or ``None``.
    """

    def __init__(self, exporter: SpanExporter, *, model_io: bool, count: Any = None) -> None:
        self._exporter = exporter
        self._model_io = model_io
        self._count = count

    def _copy(self, span: ReadableSpan) -> ReadableSpan:
        attributes, model_call, error = cloudwatch_attributes(
            span.attributes or {}, model_io=self._model_io
        )
        status = span.status
        if error is not None or status.status_code is StatusCode.ERROR:
            status = Status(
                StatusCode.ERROR, error or _error_class(status.description or "Error")
            )
            attributes.setdefault("error.type", status.description)
        return ReadableSpan(
            name=span.name,
            context=span.context,
            parent=span.parent,
            resource=span.resource,
            attributes=attributes,
            events=[event for event in span.events if event.name == "gen_ai.evaluation.result"],
            links=span.links,
            kind=SpanKind.CLIENT if model_call else span.kind,
            status=status,
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        )

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        copies = []
        for span in spans:
            # One span that cannot be copied is left out, not the whole batch.
            with suppress(Exception):
                copies.append(self._copy(span))
        try:
            if self._count is not None:
                for copy in copies:
                    self._count.on_end(copy)
            return self._exporter.export(copies)
        except Exception:  # noqa: BLE001 - one destination's fault stays its own
            return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        self._exporter.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._exporter.force_flush(timeout_millis=timeout_millis)


class RequestSpans:
    """ASGI middleware: one server span for each HTTP request, named by its route (CloudWatch only).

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
        with _open(
            f"HTTP {scope['method']}",
            {"http.request.method": scope["method"]},
            kind=SpanKind.SERVER,
            request=True,
            root=True,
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

