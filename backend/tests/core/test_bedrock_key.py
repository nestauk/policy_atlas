"""The short-term Bedrock key made from the role, and how the model client uses it."""

from __future__ import annotations

import base64
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from botocore.credentials import ReadOnlyCredentials
from structlog.testing import capture_logs

from policy_atlas.core import bedrock_key, model_routes, openai_client
from policy_atlas.core.bedrock_key import (
    KEY_LIFETIME,
    RENEW_MARGIN,
    BedrockKeyError,
    RoleKeyProvider,
)
from policy_atlas.core.model_routes import ROUTE_FILE, load_route

START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


class _Clock:
    def __init__(self) -> None:
        self.at = START

    def __call__(self) -> datetime:
        return self.at


class _RoleCredentials:
    """Stands in for botocore's refreshable role credentials."""

    def __init__(self, *, ends: datetime | None = None, fail: bool = False) -> None:
        self._expiry_time = ends
        self.fail = fail
        self.frozen_calls = 0

    def get_frozen_credentials(self) -> ReadOnlyCredentials:
        self.frozen_calls += 1
        if self.fail:
            raise ConnectionError("credentials endpoint unreachable")
        number = self.frozen_calls
        return ReadOnlyCredentials(f"ASIAFAKE{number:04d}", "fake-secret", f"fake-session-{number}")


def _provider(credentials: _RoleCredentials, clock: _Clock) -> RoleKeyProvider:
    return RoleKeyProvider("eu-west-2", credentials=lambda: credentials, now=clock)


def _signed_query(key: str) -> tuple[str, dict[str, str]]:
    """The signed request address inside a key: host and path, and its query."""
    assert key.startswith("bedrock-api-key-")
    address = base64.b64decode(key.removeprefix("bedrock-api-key-")).decode("utf-8")
    parts = urlsplit("https://" + address)
    query = {name: values[0] for name, values in parse_qs(parts.query).items()}
    return parts.netloc + parts.path, query


def test_key_is_the_signed_bedrock_request_with_the_role_credentials() -> None:
    clock = _Clock()
    key = _provider(_RoleCredentials(), clock).current()
    address, query = _signed_query(key)
    assert address == "bedrock.amazonaws.com/"
    assert query["Action"] == "CallWithBearerToken"
    assert query["Version"] == "1"
    assert query["X-Amz-Algorithm"] == "AWS4-HMAC-SHA256"
    access_key, _date, region, service, terminator = query["X-Amz-Credential"].split("/")
    assert (access_key, region, service, terminator) == (
        "ASIAFAKE0001", "eu-west-2", "bedrock", "aws4_request"
    )
    assert query["X-Amz-Security-Token"] == "fake-session-1"
    assert query["X-Amz-Expires"] == str(int(KEY_LIFETIME.total_seconds()))
    assert len(query["X-Amz-Signature"]) == 64


def test_key_never_outlives_the_role_credentials() -> None:
    clock = _Clock()
    credentials = _RoleCredentials(ends=START + timedelta(hours=3))
    _address, query = _signed_query(_provider(credentials, clock).current())
    assert query["X-Amz-Expires"] == str(3 * 3600)


def test_key_is_kept_and_renewed_only_near_its_end() -> None:
    clock = _Clock()
    credentials = _RoleCredentials(ends=START + timedelta(hours=1))
    provider = _provider(credentials, clock)
    first = provider.current()
    clock.at = START + timedelta(hours=1) - RENEW_MARGIN - timedelta(seconds=1)
    assert provider.current() == first
    assert credentials.frozen_calls == 1

    credentials._expiry_time = START + timedelta(hours=7)
    clock.at = START + timedelta(hours=1) - RENEW_MARGIN
    second = provider.current()
    assert second != first
    assert _signed_query(second)[1]["X-Amz-Credential"].startswith("ASIAFAKE0002/")
    assert credentials.frozen_calls == 2


def test_one_renewal_under_many_callers() -> None:
    clock = _Clock()

    class _Slow(_RoleCredentials):
        def get_frozen_credentials(self) -> ReadOnlyCredentials:
            time.sleep(0.05)
            return super().get_frozen_credentials()

    credentials = _Slow()
    provider = _provider(credentials, clock)
    start = threading.Barrier(8)
    keys: list[str] = []

    def call() -> None:
        start.wait()
        keys.append(provider())

    threads = [threading.Thread(target=call) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert credentials.frozen_calls == 1
    assert len(set(keys)) == 1 and len(keys) == 8


def test_failed_renewal_keeps_a_valid_key_then_fails_clearly_without_the_key() -> None:
    clock = _Clock()
    credentials = _RoleCredentials(ends=START + timedelta(hours=1))
    provider = _provider(credentials, clock)
    key = provider.current()
    credentials.fail = True

    clock.at = START + timedelta(hours=1) - timedelta(minutes=1)
    with capture_logs() as logs:
        assert provider.current() == key
    [failure] = [entry for entry in logs if entry["event"] == "bedrock_key.renew_failed"]
    assert failure["error"] == "ConnectionError"
    assert key not in json.dumps(logs, default=str)

    clock.at = START + timedelta(hours=1)
    with capture_logs() as logs, pytest.raises(BedrockKeyError) as raised:
        provider.current()
    assert "ConnectionError" in str(raised.value)
    assert key not in str(raised.value)
    assert key not in json.dumps(logs, default=str)


def test_no_credentials_is_a_clear_error() -> None:
    def none() -> Any:
        raise BedrockKeyError("no AWS credentials found to make a Bedrock key from")

    provider = RoleKeyProvider("eu-west-2", credentials=none, now=_Clock())
    with pytest.raises(BedrockKeyError, match="could not make a Bedrock key"):
        provider.current()


def test_key_source_defaults_to_stored_and_rejects_other_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(bedrock_key.KEY_SOURCE_ENV, raising=False)
    assert bedrock_key.key_source() == "stored"
    monkeypatch.setenv(bedrock_key.KEY_SOURCE_ENV, "role")
    assert bedrock_key.key_source() == "role"
    monkeypatch.setenv(bedrock_key.KEY_SOURCE_ENV, "rolle")
    with pytest.raises(RuntimeError, match="must be one of"):
        bedrock_key.key_source()


def test_role_source_needs_a_bedrock_route(monkeypatch: pytest.MonkeyPatch) -> None:
    direct = load_route(ROUTE_FILE, "openai-direct", {})
    monkeypatch.setattr(model_routes, "route", lambda: direct)
    monkeypatch.setenv(bedrock_key.KEY_SOURCE_ENV, "role")
    with pytest.raises(RuntimeError, match="needs a Bedrock route"):
        model_routes.live_api_key()


def _send(client: Any) -> str:
    """Send one request through the client's real request path; return its bearer header."""
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["authorization"])
        return httpx.Response(200, json={"id": "resp", "object": "response", "output": []})

    with httpx.Client(transport=httpx.MockTransport(answer)) as http_client:
        client.with_options(http_client=http_client).responses.create(model="m", input="hi")
    [header] = seen
    return header


def test_role_source_sends_the_current_key_and_then_the_renewed_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bedrock = load_route(ROUTE_FILE, "bedrock", {})
    monkeypatch.setattr(model_routes, "route", lambda: bedrock)
    monkeypatch.setattr(openai_client, "route", lambda: bedrock)
    monkeypatch.setenv(bedrock_key.KEY_SOURCE_ENV, "role")
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "stored-key-not-used")
    clock = _Clock()
    credentials = _RoleCredentials(ends=START + timedelta(hours=1))
    provider = _provider(credentials, clock)
    monkeypatch.setattr(bedrock_key, "_provider", provider)

    client = openai_client.resolve_openai_client(None, backend_name="t")
    first = _send(client)
    assert first == f"Bearer {provider.current()}"
    assert model_routes.live_api_key() == provider.current()

    credentials._expiry_time = START + timedelta(hours=7)  # the role's credentials were renewed
    clock.at = START + timedelta(hours=1)
    second = _send(client)
    assert second != first
    assert second == f"Bearer {provider.current()}"
    assert "stored-key-not-used" not in second


def test_stored_source_sends_the_stored_key(monkeypatch: pytest.MonkeyPatch) -> None:
    bedrock = load_route(ROUTE_FILE, "bedrock", {})
    monkeypatch.setattr(model_routes, "route", lambda: bedrock)
    monkeypatch.setattr(openai_client, "route", lambda: bedrock)
    monkeypatch.delenv(bedrock_key.KEY_SOURCE_ENV, raising=False)
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "stored-key")
    monkeypatch.setattr(bedrock_key, "_provider", None)

    client = openai_client.resolve_openai_client(None, backend_name="t")
    assert _send(client) == "Bearer stored-key"
    assert bedrock_key._provider is None
