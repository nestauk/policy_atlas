"""Prompt-cache modes on the shared OpenAI request helpers (task 056, contract D3)."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from posthog import Posthog
from posthog.ai.openai import OpenAI as PostHogOpenAI
from pydantic import BaseModel

from policy_atlas.core.openai_client import (
    chat_style,
    openai_kwargs,
    parse_structured,
    resolve_openai_client,
    send_turn,
    with_system_breakpoint,
)
from policy_atlas.evidence_search.synthesis.cache_modes import CACHE_MODES, cache_mode_for
from tests.helpers import FakeResponsesClient, structured_response, text_response

_OFF_BODY = {"prompt_cache_options": {"mode": "explicit"}}
_MESSAGES = [
    {"role": "user", "content": "before"},
    {"role": "system", "content": "stable system prompt"},
    {"role": "user", "content": "the question"},
    {"role": "system", "content": "a second system message"},
]


class _Answer(BaseModel):
    text: str


#: ``_MESSAGES`` as Responses input items, untouched (no breakpoint).
_INPUT = [{"role": message["role"], "content": message["content"]} for message in _MESSAGES]


def _parse(prompt_cache: Any) -> dict[str, Any]:
    """Run ``parse_structured`` against a fake client; return the Responses request it sent."""
    client = FakeResponsesClient(structured_response(_Answer(text="ok")))
    parsed, _usage = parse_structured(
        client,
        input=_MESSAGES,
        text_format=_Answer,
        usage_event="test_usage",
        label="test",
        model="gpt-test",
        effort="low",
        prompt_cache=prompt_cache,
        timeout_s=45,
    )
    assert parsed == _Answer(text="ok")
    [request] = client.calls
    assert request["model"] == "gpt-test"
    assert request["reasoning"] == {"effort": "low"}
    assert request["store"] is False
    assert request["text"]["format"]["type"] == "json_schema"
    assert request["text"]["format"]["name"] == "_Answer"
    assert request["text"]["format"]["strict"] is True
    return request


def test_openai_kwargs_off_adds_the_extra_body() -> None:
    assert openai_kwargs("m", effort="low", prompt_cache="off", timeout_s=60) == {
        "model": "m",
        "reasoning": {"effort": "low"},
        "timeout": 60,
        "extra_body": _OFF_BODY,
    }


def test_openai_kwargs_breakpoint_adds_the_extra_body_too() -> None:
    """A breakpoint only limits what the provider stores if its own storing is off."""
    assert openai_kwargs("m", effort="low", prompt_cache="breakpoint", timeout_s=60) == {
        "model": "m",
        "reasoning": {"effort": "low"},
        "timeout": 60,
        "extra_body": _OFF_BODY,
    }


def test_openai_kwargs_auto_adds_nothing() -> None:
    assert openai_kwargs("m", effort="low", prompt_cache="auto", timeout_s=60) == {
        "model": "m",
        "reasoning": {"effort": "low"},
        "timeout": 60,
    }


def test_openai_kwargs_auto_sends_no_extra_body() -> None:
    kwargs = openai_kwargs("m", effort="low", prompt_cache="auto", timeout_s=60)
    assert "extra_body" not in kwargs


def test_with_system_breakpoint_rewrites_only_the_first_system_message() -> None:
    before = copy.deepcopy(_MESSAGES)
    rewritten = with_system_breakpoint(_MESSAGES)
    assert before == _MESSAGES
    assert rewritten is not _MESSAGES
    assert rewritten[1] == {
        "role": "system",
        "content": [
            {
                "type": "input_text",
                "text": "stable system prompt",
                "prompt_cache_breakpoint": {"mode": "explicit"},
            }
        ],
    }
    assert rewritten[0] is _MESSAGES[0]
    assert rewritten[2] is _MESSAGES[2]
    assert rewritten[3] is _MESSAGES[3]


def test_with_system_breakpoint_without_a_system_message_is_a_copy() -> None:
    messages = [{"role": "user", "content": "hi"}]
    rewritten = with_system_breakpoint(messages)
    assert rewritten == messages
    assert rewritten is not messages


def test_with_system_breakpoint_refuses_a_content_part_system_message() -> None:
    """A parts-list system message would be nested inside a text part and the
    provider would reject the request; fail here instead (review of task 056)."""
    messages = [{"role": "system", "content": [{"type": "input_text", "text": "parts"}]}]
    with pytest.raises(TypeError, match="plain string"):
        with_system_breakpoint(messages)


def test_parse_structured_breakpoint_sends_the_rewritten_messages() -> None:
    kwargs = _parse("breakpoint")
    # The first system message (index 1) carries the breakpoint; the rest go out unchanged.
    assert kwargs["input"] == [
        _INPUT[0],
        {
            "role": "system",
            "content": [
                {
                    "type": "input_text",
                    "text": "stable system prompt",
                    "prompt_cache_breakpoint": {"mode": "explicit"},
                }
            ],
        },
        *_INPUT[2:],
    ]
    assert kwargs["extra_body"] == _OFF_BODY
    assert _MESSAGES[1] == {"role": "system", "content": "stable system prompt"}


def test_parse_structured_off_sends_the_extra_body() -> None:
    kwargs = _parse("off")
    assert kwargs["extra_body"] == _OFF_BODY
    assert kwargs["input"] == _INPUT


def test_parse_structured_auto_sends_messages_unchanged() -> None:
    kwargs = _parse("auto")
    assert kwargs["input"] == _INPUT
    assert "extra_body" not in kwargs


def test_parse_structured_sends_the_step_timeout_per_request() -> None:
    """The timeout rides on the request, not the client (task 057, D12)."""
    assert _parse("auto")["timeout"] == 45


def test_cache_mode_for_known_and_unknown_steps() -> None:
    step = next(iter(CACHE_MODES))
    assert cache_mode_for(step) == CACHE_MODES[step]
    with pytest.raises(RuntimeError, match="no_such_step"):
        cache_mode_for("no_such_step")


def test_resolve_openai_client_keeps_zero_retries_under_the_posthog_wrapper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With PostHog configured the wrapper is built, still with no retries of its own."""
    posthog_client = Posthog("phc_test", host="http://127.0.0.1", disabled=True)
    monkeypatch.setattr(
        "policy_atlas.core.openai_client.configured_client", lambda: posthog_client
    )

    client = resolve_openai_client("test-key", backend_name="Test")

    assert isinstance(client, PostHogOpenAI)
    assert client.max_retries == 0


def test_a_request_built_with_posthog_configured_reaches_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The PostHog wrapper's arguments pass the request check and reach ``responses.create``."""
    posthog_args = {
        "posthog_trace_id": "trace-1",
        "posthog_properties": {"$ai_session_id": "session-1"},
        "posthog_distinct_id": "person-1",
    }
    monkeypatch.setattr("policy_atlas.core.openai_client.call_kwargs", lambda: dict(posthog_args))
    client = FakeResponsesClient(text_response("ok"))

    send_turn(
        client,
        label="test turn",
        input=[{"role": "user", "content": "hello"}],
        **openai_kwargs("m", effort="low", prompt_cache="auto", timeout_s=60),
    )

    sent = client.calls[0]
    assert {key: sent[key] for key in posthog_args} == posthog_args


_EXPLICIT = {"mode": "explicit"}


def test_chat_style_gives_traces_the_chat_shape_of_the_input() -> None:
    items = [
        {"role": "system", "content": "rules"},
        {
            "role": "user",
            "content": [
                {"type": "input_text", "text": "look", "prompt_cache_breakpoint": _EXPLICIT},
                {"type": "input_image", "image_url": "data:image/png;base64,AA", "detail": "auto"},
            ],
        },
        {"type": "function_call", "call_id": "call_0", "name": "lookup", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "call_0", "output": "[]"},
    ]

    assert chat_style(items) == [
        {"role": "system", "content": "rules"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "look", "prompt_cache_breakpoint": _EXPLICIT},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
            ],
        },
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "call_0",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_0", "content": "[]"},
    ]
