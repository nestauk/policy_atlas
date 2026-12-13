"""The privacy notice's promise in code: no content of a person's work goes to PostHog.

The notice (``frontend/src/views/legal/PrivacyView.tsx``, section 3) says that the
text of queries, uploaded files and generated results is never sent. These tests
fail if a PostHog client or the Bedrock span processor is built without privacy
mode, if a tool span carries what a tool read or returned, if an exception event
carries its message, or if an API event or a model-call span carries the person's
IP address.
"""

from __future__ import annotations

import contextlib
import threading
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from posthog import Posthog
from posthog.integrations.asgi import PosthogASGIMiddleware

from policy_atlas.api import app as app_module
from policy_atlas.api.settings import Settings, load_worker_settings
from policy_atlas.core import posthog_ai


class _RecordingClient:
    """Stands in for the PostHog client and keeps what it was given."""

    api_key = "phc_test"
    host = "http://127.0.0.1"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.init_kwargs = kwargs
        self.captured: list[dict[str, Any]] = []

    def capture(self, **kwargs: Any) -> None:
        """Keep one captured event."""
        self.captured.append(kwargs)

    def shutdown(self) -> None:
        """Do nothing: there is no queue to flush."""


def test_a_tool_span_carries_no_tool_input_or_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tool span says which tool ran and for how long, and nothing it read or wrote."""
    client = _RecordingClient()
    monkeypatch.setattr(posthog_ai, "_client", client)

    posthog_ai.capture_tool_span("search_corpus", 0.25)

    (event,) = client.captured
    assert event["event"] == "$ai_span"
    assert event["properties"]["$ai_span_name"] == "search_corpus"
    assert event["properties"]["$ai_latency"] == 0.25
    assert "$ai_input_state" not in event["properties"]
    assert "$ai_output_state" not in event["properties"]


def test_the_worker_client_runs_in_privacy_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """The client a worker process builds at start redacts model prompts and answers."""
    monkeypatch.setattr(posthog_ai, "Posthog", _RecordingClient)

    client = cast(
        _RecordingClient, posthog_ai.build_client("phc_test", "http://127.0.0.1", "local")
    )

    assert client.init_kwargs["privacy_mode"] is True


def test_the_api_client_runs_in_privacy_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """The client the API builds at start-up redacts model prompts and answers."""
    monkeypatch.setattr(posthog_ai, "_client", None)
    monkeypatch.setattr(app_module, "Posthog", _RecordingClient)
    monkeypatch.setattr(app_module, "configure_posthog_log_exporter", lambda token, host: True)
    monkeypatch.setattr("atexit.register", lambda function: function)
    settings = cast(
        Settings,
        SimpleNamespace(
            posthog_project_token="phc_test", posthog_host="http://127.0.0.1",
            posthog_environment="local",
        ),
    )

    client = cast(_RecordingClient, app_module._configure_posthog(FastAPI(), settings))

    assert client.init_kwargs["privacy_mode"] is True


def test_each_client_names_its_deployment_in_every_event(monkeypatch: pytest.MonkeyPatch) -> None:
    """The API's client and the worker's client both add the property ``environment``."""
    monkeypatch.setenv("LANGFUSE_TRACING_ENVIRONMENT", "staging")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/db")
    monkeypatch.setattr(posthog_ai, "_client", None)
    monkeypatch.setattr(posthog_ai, "Posthog", _RecordingClient)
    monkeypatch.setattr(app_module, "Posthog", _RecordingClient)
    monkeypatch.setattr(app_module, "configure_posthog_log_exporter", lambda token, host: True)
    monkeypatch.setattr("atexit.register", lambda function: function)
    settings = replace(
        load_worker_settings(), posthog_project_token="phc_test", posthog_host="http://127.0.0.1"
    )

    worker_client = cast(
        _RecordingClient,
        posthog_ai.build_client(
            settings.posthog_project_token, settings.posthog_host, settings.posthog_environment
        ),
    )
    api_client = cast(_RecordingClient, app_module._configure_posthog(FastAPI(), settings))

    assert worker_client.init_kwargs["super_properties"] == {"environment": "staging"}
    assert api_client.init_kwargs["super_properties"] == {"environment": "staging"}


def test_a_process_that_names_no_deployment_says_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGFUSE_TRACING_ENVIRONMENT", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/db")

    assert load_worker_settings().posthog_environment == "local"


def _api_before_send(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The hook that the API gives its PostHog client at start-up."""
    monkeypatch.setattr(posthog_ai, "_client", None)
    monkeypatch.setattr(app_module, "Posthog", _RecordingClient)
    monkeypatch.setattr(app_module, "configure_posthog_log_exporter", lambda token, host: True)
    monkeypatch.setattr("atexit.register", lambda function: function)
    settings = cast(
        Settings,
        SimpleNamespace(
            posthog_project_token="phc_test", posthog_host="http://127.0.0.1",
            posthog_environment="local",
        ),
    )
    api_client = cast(_RecordingClient, app_module._configure_posthog(FastAPI(), settings))
    return api_client.init_kwargs["before_send"]


def test_the_api_client_sends_no_exception_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """An exception event keeps its types and loses its messages, chained ones included."""
    before_send = _api_before_send(monkeypatch)
    events: list[dict[str, Any]] = []

    def keep_and_drop(event: dict[str, Any]) -> None:
        """Keep what the hook returns, and drop the event so that nothing is sent."""
        events.append(before_send(event))

    # A real client, so that the event has the shape the installed SDK gives it.
    real_client = Posthog("phc_test", host="http://127.0.0.1", before_send=keep_and_drop)
    try:
        try:
            int("what a person typed")
        except ValueError as cause:
            raise RuntimeError("could not save: what a person typed") from cause
    except RuntimeError as error:
        real_client.capture_exception(error)
    real_client.shutdown()

    (event,) = events
    exceptions = event["properties"]["$exception_list"]
    assert [exception["type"] for exception in exceptions] == ["RuntimeError", "ValueError"]
    assert all("what a person typed" not in exception["value"] for exception in exceptions)


def test_an_api_event_carries_no_client_ip_address(monkeypatch: pytest.MonkeyPatch) -> None:
    """PostHog's request middleware adds the caller's address; the API's hook removes it."""
    before_send = _api_before_send(monkeypatch)
    events: list[dict[str, Any]] = []

    def keep_and_drop(event: dict[str, Any]) -> None:
        """Keep what the hook returns, and drop the event so that nothing is sent."""
        events.append(before_send(event))

    # A real client and the real middleware, so that the event is the one a request gives.
    real_client = Posthog("phc_test", host="http://127.0.0.1", before_send=keep_and_drop)
    app = FastAPI()
    app.add_middleware(PosthogASGIMiddleware, client=real_client)

    @app.get("/probe")
    async def probe() -> None:
        real_client.capture("probe")

    TestClient(app).get("/probe", headers={"X-Forwarded-For": "203.0.113.9"})
    real_client.shutdown()

    (event,) = events
    # The middleware's request details did reach the event; the address did not stay.
    assert event["properties"]["$request_path"] == "/probe"
    assert "203.0.113.9" not in str(event)


def test_a_model_call_span_started_in_a_request_carries_no_client_ip_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A span copies what PostHog knows about the request; the caller's address is not there."""
    import posthog.ai.otel.processor as otel_processor
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    # Keep the spans here in place of the network call to PostHog.
    exporter = InMemorySpanExporter()
    monkeypatch.setattr(otel_processor, "OTLPSpanExporter", lambda **kwargs: exporter)
    provider = TracerProvider()
    provider.add_span_processor(
        otel_processor.PostHogSpanProcessor(api_key="phc_test", host="http://127.0.0.1")
    )
    real_client = Posthog("phc_test", host="http://127.0.0.1", before_send=lambda event: None)
    app = FastAPI()
    app_module._add_posthog_middleware(app, real_client)

    @app.get("/probe")
    async def probe() -> None:
        # The name marks the span as a model call, as a Bedrock span is.
        with provider.get_tracer("probe").start_as_current_span("gen_ai.probe"):
            pass

    TestClient(app).get("/probe", headers={"X-Forwarded-For": "203.0.113.9"})
    provider.shutdown()
    real_client.shutdown()

    (span,) = exporter.get_finished_spans()
    attributes = dict(span.attributes or {})
    # The request details did reach the span; the address did not.
    assert attributes["$request_path"] == "/probe"
    assert "$ip" not in attributes
    assert "203.0.113.9" not in str(attributes)


def _configure_bedrock(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run the Bedrock set-up with PostHog on, and return what it built.

    Returns:
        The arguments of the span processor, and the arguments given to the boto3
        instrumentor. The instrumentor itself does not run: it would change boto3
        for the whole test process.
    """
    import posthog.ai.otel as posthog_otel
    from opentelemetry.instrumentation.botocore import BotocoreInstrumentor

    built: list[dict[str, Any]] = []
    instrumented: list[dict[str, Any]] = []
    real_processor = posthog_otel.PostHogSpanProcessor

    def recording_processor(**kwargs: Any) -> Any:
        built.append(kwargs)
        return real_processor(**kwargs)

    monkeypatch.setattr(posthog_ai, "_client", _RecordingClient())
    monkeypatch.setattr(posthog_ai, "_bedrock_instrumented", False)
    monkeypatch.setattr(posthog_ai, "_bedrock_provider", None)
    monkeypatch.setattr(posthog_otel, "PostHogSpanProcessor", recording_processor)
    monkeypatch.setattr(
        BotocoreInstrumentor, "instrument", lambda self, **kwargs: instrumented.append(kwargs)
    )

    posthog_ai.configure_bedrock_observability()
    cast(Any, posthog_ai._bedrock_provider).shutdown()

    (processor_kwargs,) = built
    (instrument_kwargs,) = instrumented
    return processor_kwargs, instrument_kwargs


def test_the_bedrock_span_processor_runs_in_privacy_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Model calls made with boto3 reach PostHog through a span processor of their own."""
    processor_kwargs, _ = _configure_bedrock(monkeypatch)

    assert processor_kwargs["privacy_mode"] is True


def test_bedrock_spans_go_to_posthog_when_another_tracer_is_already_global(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Langfuse takes the one global tracer provider first; PostHog must not need it."""
    from opentelemetry import trace

    global_provider = trace.get_tracer_provider()

    _, instrument_kwargs = _configure_bedrock(monkeypatch)

    assert instrument_kwargs["tracer_provider"] is posthog_ai._bedrock_provider
    assert trace.get_tracer_provider() is global_provider


def test_a_handled_error_in_an_ai_context_is_not_an_exception_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The AI context turns off exception capture: a retried model call is not an error."""
    asked: list[dict[str, Any]] = []

    class _ContextClient(_RecordingClient):
        def new_context(self, **kwargs: Any) -> Any:
            """Keep the arguments, and give a context that does nothing."""
            asked.append(kwargs)
            return contextlib.nullcontext()

        def tag(self, key: str, value: Any) -> None:
            """Do nothing: the tag is not under test."""

    monkeypatch.setattr(posthog_ai, "_client", _ContextClient())

    with posthog_ai.context(session_id="session", user_id=None):
        pass

    assert asked == [{"capture_exceptions": False}]


def test_a_process_with_no_client_installed_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """The client is built at start only: the environment alone does not start one."""
    monkeypatch.setenv("POSTHOG_PROJECT_TOKEN", "phc_test")
    monkeypatch.setenv("POSTHOG_HOST", "http://127.0.0.1")
    monkeypatch.setattr(posthog_ai, "_client", None)
    monkeypatch.setattr(posthog_ai, "Posthog", _RecordingClient)

    posthog_ai.capture_tool_span("search_corpus", 0.25)
    posthog_ai.flush()

    assert posthog_ai.configured_client() is None
    assert posthog_ai.call_kwargs() == {}


def test_the_worker_installs_its_client_at_start_and_flushes_it_at_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The worker builds the client from its settings and sends what is buffered when it stops."""
    import signal

    from policy_atlas import worker as worker_main
    from policy_atlas.core import otel, tracing
    from policy_atlas.runtime import process

    flushed: list[bool] = []

    class _FlushingClient(_RecordingClient):
        def flush(self) -> None:
            """Note the flush."""
            flushed.append(True)

    handlers: dict[int, Any] = {}
    seen_at_build: list[Any] = []

    class _Worker:
        worker_id = "w"

        def register(self) -> None:
            pass

        def start(self) -> None:
            handlers[signal.SIGTERM](signal.SIGTERM, None)

        def shutdown(self) -> None:
            assert flushed == []

    def build_runtime(settings: Any) -> Any:
        seen_at_build.append(posthog_ai.configured_client())
        return process.WalkRuntime(
            engine=cast(Any, SimpleNamespace(dispose=lambda: None)),
            backends=cast(Any, None),
            stop_refresh=threading.Event(),
        )

    monkeypatch.setattr(posthog_ai, "_client", None)
    monkeypatch.setattr(posthog_ai, "Posthog", _FlushingClient)
    monkeypatch.setattr(
        worker_main,
        "load_worker_settings",
        lambda: SimpleNamespace(
            release="r", posthog_project_token="phc_test", posthog_host="http://127.0.0.1",
            posthog_environment="local", events_notify=False,
        ),
    )
    monkeypatch.setattr(worker_main, "configure_logging", lambda: None)
    monkeypatch.setattr(otel, "configure", lambda: False)
    monkeypatch.setattr(otel, "shutdown", lambda timeout: None)
    monkeypatch.setattr(
        signal, "signal", lambda signum, handler: handlers.update({signum: handler})
    )
    monkeypatch.setattr(process, "build_runtime", build_runtime)
    monkeypatch.setattr(process, "build_worker", lambda *args, **kwargs: _Worker())
    monkeypatch.setattr(tracing, "get_langfuse", lambda: None)

    assert worker_main.main([]) == 0

    assert isinstance(seen_at_build[0], _FlushingClient)
    assert flushed == [True]
