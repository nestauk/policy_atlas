"""PostHog AI Observability context shared by live model backends.

The application already centralises OpenAI client construction in
:mod:`policy_atlas.core.openai_client` and opens user/session scopes in
:mod:`policy_atlas.core.tracing`. This module joins those two seams so every
wrapped OpenAI call and local tool execution shares the same AI session, trace,
and authenticated subject without changing model request semantics.

Each process builds its PostHog client once at start and hands it here with
:func:`install`: the API in its application factory, a worker process in its
``main``. With no client installed, every function here does nothing.
"""

from __future__ import annotations

import contextvars
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import structlog
from posthog import Posthog

from policy_atlas.core.posthog_logs import POSTHOG_FLUSH_TIMEOUT_MS

log = structlog.get_logger()


@dataclass(frozen=True)
class AIContext:
    """The identifiers that group one product operation in AI Observability."""

    session_id: str
    trace_id: str
    distinct_id: str | None


_context: contextvars.ContextVar[AIContext | None] = contextvars.ContextVar(
    "posthog_ai_context", default=None
)
_client: Posthog | None = None
_bedrock_instrumented = False
_bedrock_provider: Any | None = None


def posthog_environment() -> str:
    """Name the deployment that sends an event, so one PostHog project can tell them apart.

    Each PostHog client adds the name to every event as the property
    ``environment``. The browser sends the same property
    (``frontend/src/lib/analytics.ts``).

    Returns:
        ``staging`` or ``prod`` on a deployed service, and ``local`` when the
        process names no deployment.
    """
    # ponytail: the stack already gives each service its name in the variable
    # that Langfuse reads; add a variable of our own if the two must differ.
    return os.environ.get("LANGFUSE_TRACING_ENVIRONMENT") or "local"


def build_client(project_token: str | None, host: str | None) -> Posthog | None:
    """Build the PostHog client of a process that serves no request (a worker).

    Args:
        project_token: The PostHog project token, or ``None``.
        host: The PostHog host address, or ``None``.

    Returns:
        The client in privacy mode, or ``None`` when the token or the host is
        not set.
    """
    if not project_token or not host:
        return None
    # Privacy mode, as in the API's client (``_configure_posthog`` in api/app.py).
    return Posthog(
        project_token,
        host=host,
        privacy_mode=True,
        super_properties={"environment": posthog_environment()},
    )


def install(client: Posthog | None) -> None:
    """Hand this process its PostHog client, built once at start.

    Args:
        client: The client, or ``None`` when PostHog is not configured.
    """
    global _client
    _client = client


def configured_client() -> Posthog | None:
    """Return the client that the process installed at start.

    Returns:
        The client, or ``None`` when none is installed.
    """
    return _client


def flush() -> None:
    """Send the buffered events and Bedrock spans, on the process's shutdown path.

    Waits up to :data:`POSTHOG_FLUSH_TIMEOUT_MS` for the spans. Never raises.
    """
    if _client is not None:
        try:
            _client.flush()
        except Exception:
            log.warning("posthog.flush_failed")
    if _bedrock_provider is None:
        return
    try:
        _bedrock_provider.force_flush(timeout_millis=POSTHOG_FLUSH_TIMEOUT_MS)
    except Exception:
        log.warning("posthog.bedrock_flush_failed")


def _default_context() -> AIContext:
    """Return a process-scoped session for work without a product conversation.

    Returns:
        The current context, or a new one (then kept as the current context)
        whose session is named after the process.
    """
    context = _context.get()
    if context is not None:
        return context
    context = AIContext(
        session_id=f"process-{os.getpid()}",
        trace_id=str(uuid.uuid4()),
        distinct_id=None,
    )
    _context.set(context)
    return context


@contextmanager
def context(*, session_id: uuid.UUID | str | None, user_id: str | None) -> Iterator[None]:
    """Set a stable AI session and one trace for the enclosing product operation.

    The PostHog context does not capture the exceptions that pass through it:
    a model call that fails and is tried again, or a refusal that the caller
    handles, is not an error to report. An exception that nothing handles still
    reaches the request's own PostHog context.

    Args:
        session_id: The AI session, or ``None`` to keep the enclosing one.
        user_id: The authenticated subject, or ``None`` to keep the enclosing one.

    Yields:
        Nothing. The context is set while the block runs.
    """
    parent = _context.get()
    resolved_session = str(session_id) if session_id is not None else (
        parent.session_id if parent is not None else f"process-{os.getpid()}"
    )
    resolved_user = user_id if user_id is not None else (parent.distinct_id if parent else None)
    state = AIContext(
        session_id=resolved_session,
        trace_id=parent.trace_id if parent is not None else str(uuid.uuid4()),
        distinct_id=resolved_user,
    )
    token = _context.set(state)
    client = configured_client()
    try:
        if client is None:
            yield
        else:
            with client.new_context(capture_exceptions=False):
                if state.distinct_id is not None:
                    client.identify_context(state.distinct_id)
                client.tag("$ai_session_id", state.session_id)
                yield
    finally:
        _context.reset(token)


def call_kwargs() -> dict[str, Any]:
    """Return wrapper-only arguments for the current AI operation.

    Returns:
        The ``posthog_*`` keyword arguments that the PostHog client wrapper
        reads and removes, or an empty dict when PostHog is not configured.
    """
    if configured_client() is None:
        return {}
    state = _default_context()
    result: dict[str, Any] = {
        "posthog_trace_id": state.trace_id,
        "posthog_properties": {"$ai_session_id": state.session_id},
    }
    if state.distinct_id is not None:
        result["posthog_distinct_id"] = state.distinct_id
    return result


def capture_tool_span(name: str, latency_s: float) -> None:
    """Record a local read-tool execution as a child span without affecting work.

    The span says which tool ran and for how long. It leaves out the tool's
    arguments and its result: they hold search queries and source text, and the
    privacy notice says that no content of a person's work goes to PostHog. The
    client's ``privacy_mode`` does not cover an event that is built by hand, as
    this one is.

    Args:
        name: The tool's name.
        latency_s: How long the tool took, in seconds.
    """
    client = configured_client()
    if client is None:
        return
    state = _default_context()
    try:
        client.capture(
            distinct_id=state.distinct_id or state.session_id,
            event="$ai_span",
            properties={
                "$ai_trace_id": state.trace_id,
                "$ai_session_id": state.session_id,
                "$ai_span_id": str(uuid.uuid4()),
                "$ai_span_name": name,
                "$ai_latency": latency_s,
            },
        )
    except Exception:
        log.warning("posthog.ai_tool_span_failed", tool_name=name)


def configure_bedrock_observability() -> None:
    """Instrument Bedrock before its boto3 client is constructed when available.

    Does nothing when no PostHog client is installed, when the instrumentation
    is already on, or when the OpenTelemetry packages are not installed. The
    span processor sends to the project and host of the installed client.
    """
    global _bedrock_instrumented, _bedrock_provider
    client = configured_client()
    if _bedrock_instrumented or client is None:
        return
    token = client.api_key
    host = client.host
    try:
        from opentelemetry.instrumentation.botocore import BotocoreInstrumentor
        from opentelemetry.sdk.resources import SERVICE_NAME, Resource
        from opentelemetry.sdk.trace import TracerProvider
        from posthog.ai.otel import PostHogSpanProcessor

        provider = TracerProvider(resource=Resource.create({SERVICE_NAME: "policy-atlas"}))
        # Privacy mode, as on the two PostHog clients: this processor does not
        # take it from them.
        provider.add_span_processor(
            PostHogSpanProcessor(api_key=token, host=host, privacy_mode=True)
        )
        # The provider goes to the instrumentor directly. A process has one global
        # provider, and Langfuse takes it first when the API starts: a second
        # ``set_tracer_provider`` is refused, and the spans would go to Langfuse.
        BotocoreInstrumentor().instrument(  # type: ignore[no-untyped-call]
            tracer_provider=provider
        )
        _bedrock_provider = provider
        _bedrock_instrumented = True
    except ImportError:
        log.warning("posthog.bedrock_instrumentation_unavailable")
