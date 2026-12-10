"""The shared model calls on a real SDK client, against the Responses endpoint.

The client's network layer is an ``httpx.MockTransport``: nothing leaves the machine,
and each test sees the exact request body the SDK sent, with its timeout.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Generator, Iterator
from typing import Any, cast

import httpx
import openai
import pytest
from openai.types.responses.response import IncompleteDetails
from posthog.ai.stream import _StreamWrapper
from pydantic import BaseModel
from structlog.testing import capture_logs

from policy_atlas.core import tracing
from policy_atlas.core.openai_client import (
    AnswerCutOff,
    ModelRefusal,
    ModelTurn,
    TextStream,
    ToolCall,
    parse_structured,
    send_turn,
    stream_turn,
)
from policy_atlas.core.usage import TokenUsage
from tests.helpers import (
    cut_off_response,
    refusal_response,
    refusal_stream_events,
    response_usage,
    structured_response,
    text_response,
    text_stream_events,
    tool_call_response,
)

_USAGE = response_usage(input_tokens=11, output_tokens=7, cached=4, cache_write=2, reasoning=3)
_TOKENS = TokenUsage(prompt=11, completion=7, total=18, cached=4, cache_write=2, reasoning=3)
_PARAMETERS = {"type": "object", "properties": {"q": {"type": "string"}}}
_TOOLS = [
    {
        "type": "function",
        "name": "lookup",
        "description": "Look a thing up.",
        "parameters": _PARAMETERS,
        "strict": False,
    }
]


class _Wire(httpx.SyncByteStream):
    """Server-sent events that stop arriving once the response is closed."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        self._events = events
        self._closed = False

    def __iter__(self) -> Iterator[bytes]:
        for event in self._events:
            if self._closed:
                return
            yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()

    def close(self) -> None:
        self._closed = True


def _client(
    respond: Callable[[], httpx.Response],
) -> tuple[openai.OpenAI, list[dict[str, Any]]]:
    sent: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(
            {
                "path": request.url.path,
                **json.loads(request.content),
                "timeout": request.extensions["timeout"],
            }
        )
        return respond()

    client = openai.OpenAI(
        api_key="throwaway",
        base_url="http://model.test/v1",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handle)),
    )
    return client, sent


def _streaming(events: list[Any]) -> Callable[[], httpx.Response]:
    wire = [event if isinstance(event, dict) else event.to_dict() for event in events]
    return lambda: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, stream=_Wire(wire)
    )


def _stream(events: list[Any]) -> Any:
    client, _sent = _client(_streaming(events))
    return stream_turn(client, label="test stream", model="gpt-test", input=[])


def test_send_turn_sends_the_request_and_reads_text_tool_calls_and_usage() -> None:
    answer = tool_call_response(("lookup", {"q": "x"}), text="thinking aloud", usage=_USAGE)
    client, sent = _client(lambda: httpx.Response(200, json=answer.to_dict()))

    turn = send_turn(
        client,
        label="test turn",
        model="gpt-test",
        input=[
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": "find x"},
        ],
        reasoning={"effort": "low"},
        timeout=30,
        extra_body={"prompt_cache_options": {"mode": "explicit"}},
        tools=_TOOLS,
        tool_choice="required",
        parallel_tool_calls=True,
        max_output_tokens=500,
    )

    assert turn == ModelTurn(
        text="thinking aloud",
        tool_calls=(ToolCall(name="lookup", arguments='{"q": "x"}', call_id="call_0"),),
        usage=_TOKENS,
        carried=turn.carried,
    )
    assert sent == [
        {
            "path": "/v1/responses",
            "model": "gpt-test",
            "input": [
                {"role": "system", "content": "be brief"},
                {"role": "user", "content": "find x"},
            ],
            "reasoning": {"effort": "low"},
            "tools": [
                {
                    "type": "function",
                    "name": "lookup",
                    "description": "Look a thing up.",
                    "parameters": _PARAMETERS,
                    "strict": False,
                }
            ],
            "tool_choice": "required",
            "parallel_tool_calls": True,
            "max_output_tokens": 500,
            "include": ["reasoning.encrypted_content"],
            "store": False,
            "prompt_cache_options": {"mode": "explicit"},
            "timeout": {"connect": 30, "read": 30, "write": 30, "pool": 30},
        }
    ]


class _Answer(BaseModel):
    text: str


def test_parse_structured_sends_the_class_schema_and_parses_the_answer_text() -> None:
    client, sent = _client(
        lambda: httpx.Response(200, json=structured_response(_Answer(text="hi")).to_dict())
    )

    parsed, usage = parse_structured(
        client,
        input=[{"role": "user", "content": "say hi"}],
        text_format=_Answer,
        usage_event="test.usage",
        label="test parse",
        model="gpt-test",
        effort="none",
        prompt_cache="auto",
        timeout_s=20,
        max_output_tokens=100,
    )

    assert parsed == _Answer(text="hi")
    assert usage == TokenUsage(prompt=10, completion=5, total=15, cached=0, reasoning=0)
    text_format = sent[0]["text"]["format"]
    assert (text_format["type"], text_format["name"], text_format["strict"]) == (
        "json_schema",
        "_Answer",
        True,
    )
    assert text_format["schema"]["properties"] == {"text": {"title": "Text", "type": "string"}}
    assert sent[0]["store"] is False


def test_parse_structured_with_no_answer_text_is_not_parsed() -> None:
    client, _sent = _client(lambda: httpx.Response(200, json=text_response("").to_dict()))

    with pytest.raises(RuntimeError, match="test parse response was not parsed"):
        parse_structured(
            client,
            input=[{"role": "user", "content": "say hi"}],
            text_format=_Answer,
            usage_event="test.usage",
            label="test parse",
            model="gpt-test",
            effort="none",
            prompt_cache="auto",
            timeout_s=20,
        )


def test_a_completed_stream_yields_text_pieces_in_order_and_usage_after_the_loop() -> None:
    client, sent = _client(_streaming(text_stream_events(["Hel", "", "lo"], usage=_USAGE)))

    stream = stream_turn(
        client,
        label="test stream",
        model="gpt-test",
        input=[{"role": "user", "content": "hi"}],
        reasoning={"effort": "low"},
        timeout=30,
    )

    assert list(stream) == ["Hel", "lo"]
    assert stream.usage == _TOKENS
    assert stream.carried is not None
    assert sent[0]["stream"] is True
    assert sent[0]["store"] is False
    assert "stream_options" not in sent[0]


def test_a_stream_cut_off_hands_out_its_text_then_raises_answer_cut_off() -> None:
    stream = _stream(text_stream_events(["cut ", "off"], ending="incomplete", usage=_USAGE))
    pieces: list[str] = []

    with pytest.raises(AnswerCutOff) as caught:
        pieces.extend(stream)
    assert pieces == ["cut ", "off"]
    assert stream.usage == _TOKENS
    assert (caught.value.label, caught.value.usage) == ("test stream", _TOKENS)
    assert tracing.failure_kind(caught.value) is None


def test_a_refused_stream_raises_model_refusal_when_the_loop_ends() -> None:
    stream = _stream(refusal_stream_events())

    with pytest.raises(ModelRefusal) as caught:
        list(stream)
    assert caught.value.label == "test stream"
    assert tracing.failure_kind(caught.value) is None


def _parse(client: openai.OpenAI) -> Any:
    return parse_structured(
        client,
        input=[{"role": "user", "content": "say hi"}],
        text_format=_Answer,
        usage_event="test.usage",
        label="test parse",
        model="gpt-test",
        effort="none",
        prompt_cache="auto",
        timeout_s=20,
    )


def test_parse_structured_cut_off_raises_answer_cut_off_and_logs_usage() -> None:
    client, _sent = _client(
        lambda: httpx.Response(200, json=cut_off_response('{"text": "h', usage=_USAGE).to_dict())
    )

    with capture_logs() as logs, pytest.raises(AnswerCutOff) as caught:
        _parse(client)
    assert (caught.value.label, caught.value.usage) == ("test parse", _TOKENS)
    assert [entry["event"] for entry in logs] == ["test.usage", "model_call.at_cap"]
    assert tracing.failure_kind(caught.value) is None


def test_parse_structured_refusal_raises_model_refusal() -> None:
    client, _sent = _client(lambda: httpx.Response(200, json=refusal_response().to_dict()))

    with pytest.raises(ModelRefusal) as caught:
        _parse(client)
    assert caught.value.label == "test parse"


def _parse_streamed(client: openai.OpenAI) -> Any:
    return parse_structured(
        client,
        input=[{"role": "user", "content": "say hi"}],
        text_format=_Answer,
        usage_event="test.usage",
        label="test parse",
        model="gpt-test",
        effort="none",
        prompt_cache="auto",
        timeout_s=20,
        stream=True,
        max_output_tokens=100,
    )


def test_a_streamed_structured_call_gathers_its_pieces_into_the_same_answer() -> None:
    whole = _Answer(text="hi there").model_dump_json()
    pieces = [whole[:5], whole[5:11], whole[11:]]
    client, sent = _client(_streaming(text_stream_events(pieces, usage=_USAGE)))
    plain_client, plain_sent = _client(
        lambda: httpx.Response(200, json=structured_response(_Answer(text="hi there")).to_dict())
    )

    with capture_logs() as logs:
        parsed, usage = _parse_streamed(client)

    plain, _usage = parse_structured(
        plain_client,
        input=[{"role": "user", "content": "say hi"}],
        text_format=_Answer,
        usage_event="test.usage",
        label="test parse",
        model="gpt-test",
        effort="none",
        prompt_cache="auto",
        timeout_s=20,
        max_output_tokens=100,
    )
    assert parsed == plain == _Answer(text="hi there")
    assert usage == _TOKENS
    assert [entry["event"] for entry in logs] == ["test.usage"]
    assert sent[0].pop("stream") is True
    assert sent == plain_sent


def test_a_streamed_structured_call_cut_off_raises_answer_cut_off_and_logs_usage() -> None:
    client, _sent = _client(
        _streaming(text_stream_events(['{"text": ', '"h'], ending="incomplete", usage=_USAGE))
    )

    with capture_logs() as logs, pytest.raises(AnswerCutOff) as caught:
        _parse_streamed(client)
    assert (caught.value.label, caught.value.usage) == ("test parse", _TOKENS)
    assert sorted(entry["event"] for entry in logs) == ["model_call.at_cap", "test.usage"]
    assert tracing.failure_kind(caught.value) is None


class _SilentAfter(httpx.SyncByteStream):
    """Server-sent events, then a wait past the read timeout."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        self._events = events

    def __iter__(self) -> Iterator[bytes]:
        for event in self._events:
            yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
        raise httpx.ReadTimeout("no piece within the timeout")


def test_a_streamed_structured_call_that_goes_silent_mid_answer_is_a_passing_failure(
) -> None:
    events = [event.to_dict() for event in text_stream_events(['{"text": '], usage=_USAGE)[:-1]]
    client, _sent = _client(
        lambda: httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=_SilentAfter(events)
        )
    )

    with pytest.raises(httpx.ReadTimeout) as caught:
        _parse_streamed(client)
    # The one retry layer sends it again; no text of a structured call reached anyone.
    assert tracing.failure_kind(caught.value) == "transient"


def test_send_turn_cut_off_raises_answer_cut_off() -> None:
    client, _sent = _client(
        lambda: httpx.Response(200, json=cut_off_response("half", usage=_USAGE).to_dict())
    )

    with pytest.raises(AnswerCutOff) as caught:
        send_turn(client, label="test turn", model="gpt-test", input=[])
    assert (caught.value.label, caught.value.usage) == ("test turn", _TOKENS)


def test_send_turn_refusal_raises_model_refusal() -> None:
    client, _sent = _client(lambda: httpx.Response(200, json=refusal_response().to_dict()))

    with pytest.raises(ModelRefusal) as caught:
        send_turn(client, label="test turn", model="gpt-test", input=[])
    assert caught.value.label == "test turn"


@pytest.mark.parametrize(
    "final",
    [
        text_stream_events([], ending="failed")[-1],
        {"type": "error", "code": "server_error", "message": "boom", "sequence_number": 1},
    ],
    ids=["failed", "error"],
)
def test_a_failed_stream_raises_a_provider_error_that_is_not_tried_again(final: Any) -> None:
    stream = _stream([*text_stream_events(["Hel"])[:-1], final])
    pieces = iter(stream)

    assert next(pieces) == "Hel"
    with pytest.raises(openai.APIError) as caught:
        next(pieces)
    assert not isinstance(caught.value, openai.APIConnectionError)
    assert tracing.failure_kind(caught.value) is None


def test_a_stream_with_no_final_event_raises_a_connection_error() -> None:
    stream = _stream(text_stream_events(["Hel", "lo"])[:-1])

    with pytest.raises(openai.APIConnectionError) as caught:
        list(stream)
    assert tracing.failure_kind(caught.value) == "transient"


@pytest.mark.parametrize("call", [send_turn, stream_turn])
def test_an_unknown_request_key_raises_type_error(call: Callable[..., Any]) -> None:
    client, sent = _client(lambda: httpx.Response(500))

    with pytest.raises(TypeError, match="temperature"):
        call(client, label="test", model="gpt-test", input=[], temperature=0)
    assert sent == []


def test_close_stops_a_stream_quietly() -> None:
    stream = _stream(text_stream_events(list("abcdef")))
    pieces = iter(stream)

    assert next(pieces) == "a"
    stream.close()
    assert list(pieces) == []


def test_close_from_another_thread_ends_a_posthog_wrapped_stream() -> None:
    """With PostHog on, the stream is PostHog's generator wrapper; cancel must still work.

    The reader is inside the generator when ``close`` comes from this thread.
    Python refuses to close a running generator (ValueError); the SDK stream
    must be closed all the same, and ``close`` must not raise.
    """
    reading = threading.Event()
    closed = threading.Event()

    class _SdkStream:
        def __iter__(self) -> Iterator[Any]:
            reading.set()
            closed.wait(timeout=5)
            return iter(())

        def close(self) -> None:
            closed.set()

    sdk_stream = _SdkStream()

    def tracked() -> Generator[Any, None, None]:
        yield from sdk_stream

    stream = TextStream(_StreamWrapper(tracked(), stream=sdk_stream), label="test")
    pieces: list[str] = []
    reader = threading.Thread(target=lambda: pieces.extend(stream))
    reader.start()
    assert reading.wait(timeout=5)

    stream.close()
    reader.join(timeout=5)

    assert closed.is_set()
    assert not reader.is_alive()
    assert pieces == []


def test_a_failed_answer_raises_a_provider_error_with_its_message() -> None:
    failed = cast(Any, text_stream_events([], ending="failed")[-1]).response
    client, _sent = _client(lambda: httpx.Response(200, json=failed.to_dict()))

    with pytest.raises(openai.APIError, match="The model failed") as caught:
        send_turn(client, label="test turn", model="gpt-test", input=[])
    assert tracing.failure_kind(caught.value) is None


def test_an_answer_stopped_by_the_content_filter_raises_model_refusal() -> None:
    answer = cut_off_response("half").model_copy(
        update={"incomplete_details": IncompleteDetails(reason="content_filter")}
    )
    client, _sent = _client(lambda: httpx.Response(200, json=answer.to_dict()))

    with pytest.raises(ModelRefusal, match="content_filter"):
        send_turn(client, label="test turn", model="gpt-test", input=[])


def test_extra_body_keys_other_than_the_prompt_cache_options_raise_type_error() -> None:
    client, sent = _client(lambda: httpx.Response(500))

    with pytest.raises(TypeError, match="store"):
        send_turn(client, label="test", model="gpt-test", input=[], extra_body={"store": True})
    assert sent == []


def test_a_tool_that_does_not_state_strict_raises_type_error() -> None:
    client, sent = _client(lambda: httpx.Response(500))
    tool = {key: value for key, value in _TOOLS[0].items() if key != "strict"}

    with pytest.raises(TypeError, match="strict"):
        send_turn(client, label="test", model="gpt-test", input=[], tools=[tool])
    assert sent == []


def _metric_names(out: str) -> list[str]:
    return [
        json.loads(line)["_aws"]["CloudWatchMetrics"][0]["Metrics"][0]["Name"]
        for line in out.splitlines()
        if line.startswith('{"_aws"')
    ]


def _screen_call(body: dict[str, Any]) -> Any:
    client, _sent = _client(lambda: httpx.Response(200, json=body))
    return tracing.traced_attempts(
        None, name="screen:call", step="screen_abstract", call=lambda: _parse(client)
    )


def test_an_answer_that_ends_at_its_cap_fails_as_a_cut_answer_logged_and_counted_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from policy_atlas.core.model_routes import route

    monkeypatch.setenv("METRICS_NAMESPACE", "PolicyAtlas")
    body = {**cut_off_response('{"text": "h', usage=_USAGE).to_dict(), "max_output_tokens": 200}

    with capture_logs() as logs, pytest.raises(AnswerCutOff):
        _screen_call(body)

    at_cap = [entry for entry in logs if entry["event"] == "model_call.at_cap"]
    assert at_cap == [
        {
            "event": "model_call.at_cap",
            "log_level": "warning",
            "step": "screen_abstract",
            "tier": route().tier_for("screen_abstract"),
            "cap": 200,
        }
    ]
    assert at_cap[0]["tier"] is not None
    names = _metric_names(capsys.readouterr().out)
    assert names.count("model.calls_at_cap") == 1


def test_an_answer_that_ends_normally_is_neither_logged_nor_counted_at_its_cap(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("METRICS_NAMESPACE", "PolicyAtlas")
    body = structured_response(_Answer(text="hi")).to_dict()

    with capture_logs() as logs:
        _screen_call(body)

    assert "model_call.at_cap" not in [entry["event"] for entry in logs]
    assert "model.calls_at_cap" not in _metric_names(capsys.readouterr().out)


def test_each_answer_counts_its_weighted_tokens_by_tier(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from policy_atlas.core.model_routes import route

    monkeypatch.setenv("METRICS_NAMESPACE", "PolicyAtlas")
    body = structured_response(_Answer(text="hi"), usage=_USAGE).to_dict()

    _screen_call(body)

    (line,) = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if '"WeightedTokens"' in line
    ]
    # 11 prompt tokens: 4 read from the cache (not counted), 2 written to it, 5 plain;
    # 7 output tokens at a weight of 10.
    assert line["WeightedTokens"] == 5 + 2 + 70
    assert line["Tier"] == route().tier_for("screen_abstract")
