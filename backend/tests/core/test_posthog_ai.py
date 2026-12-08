"""The privacy notice's promise in code: no content of a person's work goes to PostHog.

The notice (``frontend/src/views/legal/PrivacyView.tsx``, section 3) says that the
text of queries, uploaded files and generated results is never sent. These tests
fail if a PostHog client is built without privacy mode, or if a tool span carries
what a tool read or returned.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI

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
