"""The privacy notice's promise in code: no content of a person's work goes to PostHog.

The notice (``frontend/src/views/legal/PrivacyView.tsx``, section 3) says that the
text of queries, uploaded files and generated results is never sent. These tests
fail if a PostHog client or the Bedrock span processor is built without privacy
mode, if a tool span carries what a tool read or returned, if an exception event
carries its message, or if an API event carries the person's IP address.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from posthog import Posthog
from posthog.integrations.asgi import PosthogASGIMiddleware

from policy_atlas.api import app as app_module
from policy_atlas.api.settings import Settings
from policy_atlas.core import posthog_ai


class _RecordingClient:
    """Stands in for the PostHog client and keeps what it was given."""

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
    """The client a CLI or worker process builds redacts model prompts and answers."""
    monkeypatch.setenv("POSTHOG_PROJECT_TOKEN", "phc_test")
    monkeypatch.setenv("POSTHOG_HOST", "http://127.0.0.1")
    monkeypatch.setattr(posthog_ai, "_client", None)
    monkeypatch.setattr(posthog_ai, "_fallback_client_created", True)
    monkeypatch.setattr(posthog_ai, "Posthog", _RecordingClient)

    client = cast(_RecordingClient, posthog_ai.configured_client())

    assert client.init_kwargs["privacy_mode"] is True


def test_the_api_client_runs_in_privacy_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """The client the API builds at start-up redacts model prompts and answers."""
    monkeypatch.setattr(posthog_ai, "_client", None)
    monkeypatch.setattr(app_module, "Posthog", _RecordingClient)
    monkeypatch.setattr(app_module, "configure_posthog_log_exporter", lambda token, host: True)
    monkeypatch.setattr("atexit.register", lambda function: function)
    settings = cast(
        Settings,
        SimpleNamespace(posthog_project_token="phc_test", posthog_host="http://127.0.0.1"),
    )

    client = cast(_RecordingClient, app_module._configure_posthog(FastAPI(), settings))

    assert client.init_kwargs["privacy_mode"] is True


def _api_before_send(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The hook that the API gives its PostHog client at start-up."""
    monkeypatch.setattr(posthog_ai, "_client", None)
    monkeypatch.setattr(app_module, "Posthog", _RecordingClient)
    monkeypatch.setattr(app_module, "configure_posthog_log_exporter", lambda token, host: True)
    monkeypatch.setattr("atexit.register", lambda function: function)
    settings = cast(
        Settings,
        SimpleNamespace(posthog_project_token="phc_test", posthog_host="http://127.0.0.1"),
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


def test_the_bedrock_span_processor_runs_in_privacy_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Model calls made with boto3 reach PostHog through a span processor of their own."""
    import posthog.ai.otel as posthog_otel
    from opentelemetry import trace
    from opentelemetry.instrumentation.botocore import BotocoreInstrumentor

    built: list[dict[str, Any]] = []
    real_processor = posthog_otel.PostHogSpanProcessor

    def recording_processor(**kwargs: Any) -> Any:
        built.append(kwargs)
        return real_processor(**kwargs)

    monkeypatch.setenv("POSTHOG_PROJECT_TOKEN", "phc_test")
    monkeypatch.setenv("POSTHOG_HOST", "http://127.0.0.1")
    monkeypatch.setattr(posthog_ai, "_client", _RecordingClient())
    monkeypatch.setattr(posthog_ai, "_bedrock_instrumented", False)
    monkeypatch.setattr(posthog_ai, "_bedrock_provider", None)
    monkeypatch.setattr(posthog_otel, "PostHogSpanProcessor", recording_processor)
    # Neither process-wide switch is under test: leave tracing and boto3 as they are.
    monkeypatch.setattr(trace, "set_tracer_provider", lambda provider: None)
    monkeypatch.setattr(BotocoreInstrumentor, "instrument", lambda self: None)

    posthog_ai.configure_bedrock_observability()
    cast(Any, posthog_ai._bedrock_provider).shutdown()

    (kwargs,) = built
    assert kwargs["privacy_mode"] is True
