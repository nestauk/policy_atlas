"""The one module that sends model requests to the provider, and the guards around them.

Every live backend sends its model requests through this module: a structured
answer (:func:`parse_structured`), a tool turn (:func:`send_turn`) and a streamed
answer (:func:`stream_turn`). The requests go to the OpenAI Responses endpoint
(``client.responses``) on the route's address (Amazon Bedrock's OpenAI-compatible
host on the Bedrock routes).

In plain terms, call sites write their requests in the Responses vocabulary
(``input`` items, ``reasoning``, ``text.format``, flat ``tools``,
``max_output_tokens``). This module checks each request, adds the settings
every request shares, and reads the Responses answer back into the small result
types below. Every request says ``store=False``: the provider keeps no copy of
the input or the answer.

It also holds client construction from an explicit, stored or role-made API key,
the request keyword arguments shared across call sites, and the stream decoders
that read one field of a streamed JSON answer.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Literal

import openai
from openai import OpenAI
from openai.lib._parsing._responses import type_to_text_format_param
from posthog.ai.openai import OpenAI as PostHogOpenAI
from pydantic import BaseModel

from policy_atlas.core.bedrock_key import role_key_provider
from policy_atlas.core.model_routes import key_from_role, live_api_key, route
from policy_atlas.core.posthog_ai import call_kwargs, configured_client
from policy_atlas.core.usage import (
    TokenUsage,
    UsageResult,
    log_usage,
    token_usage_from_provider,
    usage_details,
    usage_metadata,
)

#: How a call site uses the provider's prompt cache.
#:
#: In plain terms, the provider can store the start (the "prefix") of a prompt and
#: bill it far more cheaply when a later call starts with the same text:
#:
#: - ``"auto"``: the provider's default. On every call over 1,024 tokens whose
#:   prefix is not already stored, it stores the prefix at 1.25 times the normal
#:   input price; when the prefix repeats, it reads it back at 5 to 10% of the price.
#: - ``"off"``: no storing and no reading. For one-shot prompts that never repeat,
#:   this saves the 25% storing surcharge. Measured caveat (GPT-6 re-test,
#:   2026-11-02): on OpenAI direct this is a true off; on Bedrock it stops the
#:   store (the cache write) being reported, but identical requests can still
#:   read a stored prefix.
#: - ``"breakpoint"``: store and read only the stable prefix (the system message).
#:   For sites whose system prompt repeats across calls but whose user message
#:   never does. It sends the same request body as ``"off"`` (explicit mode, so the
#:   provider stores nothing on its own) plus one breakpoint on the system message
#:   (the one place it may store). Without explicit mode the provider would still
#:   store every whole request at 1.25x, which is what the per-site measurement
#:   (``experiments/cache-modes-per-site-2026-11-02``) was careful not to send.
#:
#: The per-step table is ``evidence_search.synthesis.cache_modes.CACHE_MODES``,
#: which re-exports this type (it lives here so ``core`` never imports
#: ``evidence_search`` when it loads).
PromptCache = Literal["auto", "off", "breakpoint"]


class AnswerCutOff(RuntimeError):
    """The answer stopped at the output-token limit before it was finished.

    Raised by :func:`parse_structured`, :func:`send_turn` and :class:`TextStream`.
    It is not tried again (the same request would stop at the same limit).

    Attributes:
        label: The call's human-readable label.
        usage: Token counts the provider sent for the cut-off answer (they are
            billed all the same), or ``None`` when it sent none.
        turn: From :func:`send_turn` only, what the cut-off answer held so far
            (its tool calls may have unfinished arguments); ``None`` otherwise.
    """

    def __init__(self, label: str, usage: TokenUsage | None = None) -> None:
        super().__init__(f"OpenAI {label} answer was cut off at the output-token limit.")
        self.label = label
        self.usage = usage
        self.turn: ModelTurn | None = None


class ModelRefusal(RuntimeError):
    """The model declined to answer (a refusal), or the provider's content filter stopped it.

    Raised by :func:`parse_structured`, :func:`send_turn` and :class:`TextStream`.
    It is not tried again.

    Attributes:
        label: The call's human-readable label.
        usage: Token counts the provider sent, or ``None`` when it sent none.
    """

    def __init__(
        self, label: str, usage: TokenUsage | None = None, *, why: str = "refused"
    ) -> None:
        super().__init__(f"OpenAI {label} answer was {why}.")
        self.label = label
        self.usage = usage


def _counted_usage(response: Any) -> TokenUsage | None:
    """The answer's token counts, also counted in ``WeightedTokens`` by tier."""
    from policy_atlas.core import tracing  # tracing imports this module

    usage = token_usage_from_provider(getattr(response, "usage", None))
    tracing.note_usage(model=str(getattr(response, "model", "") or ""), usage=usage)
    return usage


def _check_finished(response: Any, *, label: str, usage: TokenUsage | None) -> None:
    """Raise the named error for a refused or unfinished answer; do nothing otherwise.

    A refusal content part, or an answer the provider stopped for any reason other
    than the output-token limit (``content_filter`` today), is a
    :class:`ModelRefusal`; an answer stopped at the output-token limit is an
    :class:`AnswerCutOff`; a failed answer is an :class:`openai.APIError` carrying
    the provider's error message (not tried again, as for a failed stream).
    """
    if getattr(response, "status", None) == "failed":
        error = getattr(response, "error", None)
        raise _provider_error(f"{label} answer", getattr(error, "message", None), error, None)
    if _has_refusal(response):
        raise ModelRefusal(label, usage)
    if getattr(response, "status", None) != "incomplete":
        return
    reason = getattr(getattr(response, "incomplete_details", None), "reason", None)
    if reason == "max_output_tokens":
        from policy_atlas.core import tracing  # tracing imports this module

        tracing.note_answer_at_cap(
            model=str(getattr(response, "model", "") or ""),
            cap=getattr(response, "max_output_tokens", None),
        )
        raise AnswerCutOff(label, usage)
    raise ModelRefusal(label, usage, why=f"stopped by the provider ({reason or 'no reason given'})")


def _provider_error(subject: str, message: Any, body: Any, request: Any) -> openai.APIError:
    """The error for an answer the provider failed, with its message when it sent one."""
    text = message if isinstance(message, str) and message else "the provider failed the answer"
    details = body.to_dict() if hasattr(body, "to_dict") else None
    return openai.APIError(f"OpenAI {subject} failed: {text}", request, body=details)


def _has_refusal(response: Any) -> bool:
    return any(
        getattr(part, "type", None) == "refusal"
        for item in getattr(response, "output", None) or ()
        if getattr(item, "type", None) == "message"
        for part in getattr(item, "content", None) or ()
    )


def _note_request_id(request_id: str | None) -> None:
    # Local import: tracing imports this module (through core.embeddings).
    from policy_atlas.core import tracing

    tracing.note_request_id(request_id)


def _header_request_id(http_response: Any) -> str | None:
    """The provider's request id from raw response headers (``None`` when absent).

    Bedrock sends the same value as ``x-request-id`` and ``x-amzn-requestid``; it is
    the ``requestID`` of AWS's audit log (CloudTrail).
    """
    headers = getattr(http_response, "headers", None)
    if headers is None:
        return None
    found = headers.get("x-request-id") or headers.get("x-amzn-requestid")
    return found if isinstance(found, str) else None


def _create(client: Any, **kwargs: Any) -> Any:
    """Send one request to ``client.responses.create``, noting the provider's request id.

    The id goes into the current :func:`policy_atlas.core.tracing.request_id_scope`
    (if one is open): from the answer (the SDK's ``_request_id``), from a stream's
    response headers, or from an HTTP error status.

    A request sent outside :func:`~policy_atlas.core.tracing.traced_attempts`
    or a streamed call's place takes a place of its model's tier here, so no
    model request passes the shared limit.
    """
    from policy_atlas.core import tracing  # tracing imports this module

    try:
        with tracing.model_place_for_model(str(kwargs.get("model", ""))):
            response = client.responses.create(**kwargs)
    except openai.APIStatusError as exc:
        _note_request_id(exc.request_id or _header_request_id(exc.response))
        raise
    _note_request_id(
        getattr(response, "_request_id", None)
        or _header_request_id(getattr(response, "response", None))
    )
    return response


@dataclass
class CallBudget:
    """Pre-run call ceiling; every call (initial or retry) reserves one slot.

    Shared bool-reserve call-budget counter for backend seams (extract,
    screen, select); the raise-on-exceed variant used by the clustering
    engine and characterise stays separate (different failure posture).
    """

    maximum: int
    used: int = 0

    def reserve(self) -> bool:
        if self.used >= self.maximum:
            return False
        self.used += 1
        return True


def resolve_openai_client(api_key: str | None, *, backend_name: str) -> OpenAI:
    """Resolve the OpenAI API key and construct a client, failing loudly.

    Shared by every live backend so key-resolution policy lives in one place.
    The base address always comes from the selected route, so ``OPENAI_BASE_URL``
    in the environment is never consulted.

    The client never retries on its own (``max_retries=0``) and carries no
    timeout of its own. Each request sends its step's timeout
    (``openai_kwargs(..., timeout_s=route().timeout_for(step))``), and the retries
    a model call gets (up to ``MODEL_CALL_ATTEMPTS`` attempts, three today) are
    made by :func:`policy_atlas.core.tracing.traced_attempts`, so every attempt
    is its own Langfuse generation; the SDK's own retries would be silent and
    untraced.

    When the key comes from the role (``POLICY_ATLAS_BEDROCK_KEY_SOURCE=role``),
    the client is given the key provider instead of a key: the SDK asks it for
    the current key before every request, so a renewed key is used without
    building the client again.

    Args:
        api_key: Explicit key, or ``None`` to read the variable the route names
            (``OPENAI_API_KEY`` on ``openai-direct``, ``AWS_BEARER_TOKEN_BEDROCK``
            on the Bedrock routes).
        backend_name: Backend class name for the error message.

    Raises:
        RuntimeError: If no API key is provided or configured.
    """
    resolved_key: str | Callable[[], str] | None
    if api_key is None and key_from_role():
        resolved_key = role_key_provider()
    else:
        resolved_key = api_key or live_api_key()
    if not resolved_key:
        raise RuntimeError(f"{backend_name} requires {route().api_key_env} or an explicit api_key.")
    posthog_client = configured_client()
    if posthog_client is None:
        return OpenAI(api_key=resolved_key, base_url=route().openai_base_url, max_retries=0)
    # The PostHog wrapper is the same client plus usage events: analytics that
    # is not configured must leave the plain client and its requests unchanged.
    return PostHogOpenAI(
        api_key=resolved_key,
        base_url=route().openai_base_url,
        max_retries=0,
        posthog_client=posthog_client,
    )


def openai_kwargs(
    model: str, *, effort: str, prompt_cache: PromptCache, timeout_s: float
) -> dict[str, Any]:
    """Request keyword arguments shared by every model call site.

    Every call site states its reasoning effort and its timeout:
    both come from the route file (``route().effort_for(step)``
    and ``route().timeout_for(step)``), never from a literal in code.
    ``"none"`` is sent as the string the provider expects.

    Args:
        model: The model id for this call site's route step.
        effort: One of the route file's effort values, sent as
            ``reasoning.effort``.
        prompt_cache: The step's prompt-cache mode (:data:`PromptCache`).
            ``"off"`` and ``"breakpoint"`` add the request body that turns
            automatic storing off (``"breakpoint"`` then stores only at the
            breakpoint set on the input, see :func:`with_system_breakpoint`);
            ``"auto"`` adds nothing.
        timeout_s: Seconds this one request may take before the SDK gives up
            on it (sent as the SDK's per-request ``timeout`` option).

    Returns:
        Request keyword arguments for :func:`send_turn` / :func:`stream_turn`.
    """
    kwargs: dict[str, Any] = {
        "model": model,
        "reasoning": {"effort": effort},
        "timeout": timeout_s,
    }
    if prompt_cache in ("off", "breakpoint"):
        kwargs["extra_body"] = {"prompt_cache_options": {"mode": "explicit"}}
    ai_kwargs = call_kwargs()
    if route().name == "bedrock-claude":
        properties = ai_kwargs.get("posthog_properties")
        if isinstance(properties, dict):
            properties["$ai_provider"] = "aws-bedrock"
    kwargs.update(ai_kwargs)
    return kwargs


def with_system_breakpoint(input: list[Any]) -> list[Any]:
    """Return the input items with a cache breakpoint on the first system message.

    The breakpoint tells the provider to store and read only the prompt up to the
    end of the system message (the ``"breakpoint"`` mode). The first system
    message is rewritten into the content-part shape carrying the breakpoint;
    every other item is passed through untouched. The caller's list and item
    objects are never changed: a new list is returned.

    Args:
        input: Input items; the first ``system`` message must hold its text as a
            plain string.

    Returns:
        A new list with the first system message rewritten (or an unchanged copy
        when there is no system message).
    """
    rewritten = list(input)
    for index, message in enumerate(rewritten):
        if isinstance(message, Mapping) and message.get("role") == "system":
            if not isinstance(message.get("content"), str):
                raise TypeError(
                    "with_system_breakpoint: the first system message must hold its text "
                    f"as a plain string, not {type(message.get('content')).__name__}"
                )
            rewritten[index] = {
                "role": "system",
                "content": [
                    {
                        "type": "input_text",
                        "text": message["content"],
                        "prompt_cache_breakpoint": {"mode": "explicit"},
                    }
                ],
            }
            break
    return rewritten


def parse_structured[T: BaseModel](
    client: Any,
    *,
    input: list[Any],
    text_format: type[T],
    usage_event: str,
    label: str,
    model: str,
    effort: str,
    prompt_cache: PromptCache,
    timeout_s: float,
    stream: bool = False,
    **parse_kwargs: Any,
) -> UsageResult[T]:
    """Ask for one answer that fits a Pydantic class, and parse it.

    Shared by every live backend that asks for a structured answer: the
    request, usage logging and the no-answer / not-parsed raises are identical
    across call sites; only the model, extra request keyword arguments, answer
    schema and error label vary. The answer schema sent (``text.format``) is the
    strict JSON schema the OpenAI SDK derives from ``text_format`` (same name,
    same body, strict).

    Args:
        client: The OpenAI client.
        input: Input items for the call.
        text_format: The pydantic wire type to parse into.
        usage_event: structlog event name for usage logging.
        label: Human-readable call label used in guard error messages.
        model: The model id for this call site's route step.
        effort: The step's effort (``route().effort_for(step)``).
        prompt_cache: The step's prompt-cache mode (:data:`PromptCache`);
            ``"breakpoint"`` sends the input through
            :func:`with_system_breakpoint`.
        timeout_s: The step's request timeout (``route().timeout_for(step)``).
            On a streamed call it bounds the wait between two pieces of the
            stream, not the whole answer.
        stream: Send the request as a stream and gather the answer's text
            (``route().streams(step)``). In plain terms: a long answer then
            keeps the connection busy while it is written, and a request that
            goes silent is given up after ``timeout_s`` instead of holding the
            call for the whole answer's time. The request is otherwise the same.
        **parse_kwargs: Additional request keyword arguments
            (``max_output_tokens``, ...).

    Returns:
        The parsed structured output plus provider-neutral token usage.

    Raises:
        AnswerCutOff: If the answer stopped at the output-token limit (usage is
            still logged).
        ModelRefusal: If the model refused, or the provider stopped the answer
            for another reason.
        openai.APIError: If the provider failed the answer.
        openai.APIConnectionError: On a streamed call, if the stream stopped
            before its final event.
        httpx.TimeoutException: On a streamed call, if no piece arrived within
            ``timeout_s`` after the answer began (the SDK passes it through
            unwrapped, so :func:`~policy_atlas.core.tracing.traced_attempts`
            does not send the call again; the call site's own retry decides).
        RuntimeError: If the response holds no output at all, or no answer
            text to parse.
        pydantic.ValidationError: If the answer text does not fit the class.
    """
    request = _provider_request(
        input=with_system_breakpoint(input) if prompt_cache == "breakpoint" else input,
        text={"format": type_to_text_format_param(text_format)},
        **openai_kwargs(
            model,
            effort=effort,
            prompt_cache=prompt_cache,
            timeout_s=timeout_s,
        ),
        **parse_kwargs,
    )
    if stream:
        text, usage = _streamed_text(client, request, usage_event=usage_event, label=label)
        if not text:
            raise RuntimeError(f"OpenAI {label} response was not parsed.")
        return text_format.model_validate_json(text), usage
    response = _create(client, **request)
    usage = _counted_usage(response)
    log_usage(usage_event, usage)
    _check_finished(response, label=label, usage=usage)
    if not getattr(response, "output", None):
        raise RuntimeError(f"OpenAI {label} response had no choices.")
    text = _output_text(response)
    if not text:
        raise RuntimeError(f"OpenAI {label} response was not parsed.")
    return text_format.model_validate_json(text), usage


def _streamed_text(
    client: Any, request: dict[str, Any], *, usage_event: str, label: str
) -> tuple[str, TokenUsage | None]:
    """Send ``request`` as a stream and return the answer's whole text and usage.

    The stream's end is read as :class:`TextStream` reads it (a cut-off answer
    raises :class:`AnswerCutOff`, a refusal :class:`ModelRefusal`, a stream
    with no final event :class:`openai.APIConnectionError`), and usage is logged
    whenever the provider sent it.
    """
    stream = TextStream(_create(client, stream=True, **request), label=label)
    try:
        text = "".join(stream)
    except (AnswerCutOff, ModelRefusal):
        log_usage(usage_event, stream.usage)
        raise
    log_usage(usage_event, stream.usage)
    return text, stream.usage


def traced_parse[T: BaseModel](
    client: Any,
    langfuse_client: Any,
    *,
    input: list[Any],
    text_format: type[T],
    model: str,
    step: str,
    effort: str,
    timeout_s: float,
    max_output_tokens: int,
    usage_event: str,
    label: str,
    name: str,
    prompt_version: str,
    session_id: uuid.UUID | None = None,
    metadata: Mapping[str, Any] | None = None,
    clean: Callable[[T], T] | None = None,
    prompt_cache: PromptCache,
    stream: bool = False,
) -> UsageResult[T]:
    """Run :func:`parse_structured` under Langfuse generations, one per attempt.

    The call runs under :func:`policy_atlas.core.tracing.traced_attempts`: a
    timeout or a passing provider failure is tried again, up to
    ``MODEL_CALL_ATTEMPTS`` attempts (three today),
    and each attempt is its own generation carrying the step, the attempt number and a shared
    call id. The successful attempt's span records the input messages, the parsed
    output, the model, the prompt version, any extra metadata and the token
    usage (``usage_details``, so Langfuse can price the call).

    Args:
        client: The OpenAI client.
        langfuse_client: Langfuse client, or ``None`` for no tracing.
        input: Input items for the call.
        text_format: The pydantic wire type to parse into.
        model: Model id.
        step: The route step name (recorded on every attempt's generation).
        effort: The step's effort (``route().effort_for(step)``).
        timeout_s: The step's request timeout (``route().timeout_for(step)``).
        max_output_tokens: Output token cap.
        usage_event: structlog event name for usage logging.
        label: Call label used in guard error messages.
        name: Static Langfuse observation name.
        prompt_version: Recorded in the span metadata.
        session_id: Optional Langfuse session id.
        metadata: Extra span metadata, after the prompt version.
        clean: Optional step applied to the parsed output before it is
            traced and returned (for example a NUL scrub).
        prompt_cache: The step's prompt-cache mode (:data:`PromptCache`),
            forwarded to :func:`parse_structured` and recorded in the span
            metadata.
        stream: Send each attempt streamed (see :func:`parse_structured`);
            recorded in the span metadata. A stream that stops before its end
            is tried again here; one that goes silent after the answer began
            is not (the call site's own retry decides), so a half-written
            answer is not paid for up to three times over.

    Returns:
        The parsed (and cleaned) output plus token usage.

    Raises:
        RuntimeError: If the response has no choices or was not parsed.
    """
    # Local import: tracing imports this module (through core.embeddings).
    from policy_atlas.core import tracing

    def _call() -> UsageResult[T]:
        parsed, usage = parse_structured(
            client,
            input=input,
            text_format=text_format,
            usage_event=usage_event,
            label=label,
            model=model,
            effort=effort,
            prompt_cache=prompt_cache,
            timeout_s=timeout_s,
            stream=stream,
            max_output_tokens=max_output_tokens,
        )
        return (clean(parsed) if clean is not None else parsed), usage

    def _update(span: Any, result: UsageResult[T]) -> None:
        parsed, usage = result
        span.update(
            usage_details=usage_details(usage),
            output=parsed.model_dump(),
            metadata={
                "prompt_version": prompt_version,
                "reasoning_effort": effort,
                "prompt_cache": prompt_cache,
                **({"streamed": True} if stream else {}),
                **(metadata or {}),
                **usage_metadata(usage),
            },
        )

    return tracing.traced_attempts(
        langfuse_client,
        name=name,
        step=step,
        call=_call,
        session_id=session_id,
        before=lambda span: span.update(input={"messages": chat_style(input)}, model=model),
        update=_update,
    )


#: The request keys a call site may pass to :func:`send_turn` and :func:`stream_turn`.
_REQUEST_KEYS = frozenset(
    {
        "model",
        "input",
        "reasoning",
        "timeout",
        "extra_body",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "text",
        "max_output_tokens",
        # Added by :func:`openai_kwargs` only when PostHog is configured, and read
        # (then removed) by the PostHog client wrapper; the provider never sees them.
        "posthog_distinct_id",
        "posthog_trace_id",
        "posthog_properties",
    }
)


def _check_request(request: Mapping[str, Any]) -> None:
    unknown = sorted(set(request) - _REQUEST_KEYS)
    if unknown:
        raise TypeError(f"Unknown model request key(s): {', '.join(unknown)}")
    # The SDK merges ``extra_body`` over the body, so any other key could undo
    # ``store=False``; only the prompt-cache options :func:`openai_kwargs` adds pass.
    unknown_extra = sorted(set(request.get("extra_body") or {}) - {"prompt_cache_options"})
    if unknown_extra:
        raise TypeError(f"Unknown model request extra_body key(s): {', '.join(unknown_extra)}")
    for tool in request.get("tools") or ():
        # The endpoint reads a missing ``strict`` as true, so every tool states it.
        if "strict" not in tool:
            raise TypeError(f"Model request tool {tool.get('name')!r} does not state strict")


def _provider_request(**request: Any) -> dict[str, Any]:
    """Check one request and add what every ``client.responses.create`` call sends.

    ``store=False`` is always added, so the provider keeps no copy. A
    :class:`CarriedTurn` in ``input`` (from :meth:`CarriedTurn.with_results`)
    becomes its items in place: an earlier turn's own output items followed by
    one ``function_call_output`` per tool call. A request with tools and an
    effort above ``"none"`` also asks for the model's reasoning back
    (``include=["reasoning.encrypted_content"]``), so a later turn can carry it.
    Every other key goes out as the call site wrote it.

    Raises:
        TypeError: If the request holds an unknown key (in ``extra_body``, any
            key but ``prompt_cache_options``), or a tool that does not state
            ``strict``.
        ValueError: If a carried turn in ``input`` has a tool call with no
            result (it did not go through :meth:`CarriedTurn.with_results`).
    """
    _check_request(request)
    out: dict[str, Any] = {**request, "store": False}
    if "input" in request:
        out["input"] = [
            item
            for entry in request["input"]
            for item in (_answered_items(entry) if isinstance(entry, CarriedTurn) else (entry,))
        ]
    effort = (request.get("reasoning") or {}).get("effort")
    if request.get("tools") and effort not in (None, "none"):
        # The provider hands back the model's reasoning (encrypted) only when
        # asked, and with ``store=False`` it is the only way to carry it on.
        out["include"] = ["reasoning.encrypted_content"]
    return out


def _answered_items(turn: CarriedTurn) -> tuple[dict[str, Any], ...]:
    """A carried turn's items, once every tool call in it has its result."""
    answered = {
        item["call_id"] for item in turn.items if item.get("type") == "function_call_output"
    }
    unanswered = [call_id for call_id in turn.call_ids if call_id not in answered]
    if unanswered:
        raise ValueError(f"carried turn sent with unanswered tool calls: {unanswered}")
    return turn.items


def chat_style(input: list[Any]) -> list[Any]:
    """Input items as the chat-style messages Langfuse traces have always recorded.

    In plain terms: requests are written in the Responses vocabulary, but a
    trace's ``messages`` keep their older shape so traces stay comparable over
    time. A ``function_call`` item becomes an assistant message holding that one
    tool call, a ``function_call_output`` item becomes a ``tool`` message, an
    ``input_text`` / ``output_text`` content part becomes a ``text`` part (its
    other keys kept) and an ``input_image`` part an ``image_url`` part. Every
    other item is passed through unchanged.

    Args:
        input: Input items as sent (never carried turns: traces record the
            rebuilt copy).

    Returns:
        A new list of chat-style messages.
    """
    messages: list[Any] = []
    for item in input:
        kind = item.get("type") if isinstance(item, Mapping) else None
        if kind == "function_call":
            messages.append(
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": item["call_id"],
                            "type": "function",
                            "function": {"name": item["name"], "arguments": item["arguments"]},
                        }
                    ],
                }
            )
        elif kind == "function_call_output":
            messages.append(
                {"role": "tool", "tool_call_id": item["call_id"], "content": item["output"]}
            )
        elif isinstance(item, Mapping) and isinstance(item.get("content"), list):
            messages.append(
                {
                    **item,
                    "content": [_chat_style_part(part) for part in item["content"]],
                }
            )
        else:
            messages.append(item)
    return messages


def _chat_style_part(part: Mapping[str, Any]) -> Any:
    kind = part.get("type")
    if kind in ("input_text", "output_text"):
        return {**part, "type": "text"}
    if kind == "input_image":
        # A chat-style part that named no detail was sent as "auto".
        detail = {} if part.get("detail") == "auto" else {"detail": part.get("detail")}
        return {"type": "image_url", "image_url": {"url": part["image_url"], **detail}}
    return part


def _output_text(response: Any) -> str:
    """The answer's text: every ``output_text`` part of the output messages, joined."""
    return "".join(
        part.text
        for item in getattr(response, "output", None) or ()
        if getattr(item, "type", None) == "message"
        for part in getattr(item, "content", None) or ()
        if getattr(part, "type", None) == "output_text"
    )


@dataclass(frozen=True)
class ToolCall:
    """One tool (function) the model asked to run.

    Attributes:
        name: The tool's name.
        arguments: The tool's arguments as the model wrote them: JSON text, not
            yet checked.
        call_id: The id that pairs this call with its result in a later turn.
    """

    name: str
    arguments: str
    call_id: str


@dataclass(frozen=True, repr=False)
class CarriedTurn:
    """What one answer hands on to the next request of the same tool loop.

    In plain terms: when the model reasons before calling a tool, the provider
    returns that reasoning as an encrypted block the app cannot read. Sending the
    turn's own output items back on the next request (instead of a rebuilt copy
    of its tool calls) lets the model keep its reasoning. The items are kept as
    the provider sent them, with the ``status`` field removed from every item
    that is not a message (the form the provider accepts back). A call site
    never reads inside them, and they are never stored, logged or traced: the
    repr shows only the item count.

    Attributes:
        items: The provider's output items for the turn.
    """

    items: tuple[dict[str, Any], ...]

    def __repr__(self) -> str:
        return f"CarriedTurn({len(self.items)} items)"

    @property
    def call_ids(self) -> tuple[str, ...]:
        """The ids of the turn's tool calls, in order."""
        return tuple(
            item["call_id"] for item in self.items if item.get("type") == "function_call"
        )

    def with_results(self, results: Mapping[str, str]) -> CarriedTurn:
        """Pair the turn with one result text for each of its tool calls.

        Args:
            results: The result text for each call, by call id.

        Returns:
            The turn's items followed by one ``function_call_output`` per call,
            to put in a later request's ``input`` list where the rebuilt
            items of this turn would have gone. A turn whose calls have no
            results cannot be sent.

        Raises:
            ValueError: If a call has no result, or a result names a call the
                turn did not make.
        """
        call_ids = self.call_ids
        missing = [call_id for call_id in call_ids if call_id not in results]
        unknown = sorted(set(results) - set(call_ids))
        if missing or unknown:
            raise ValueError(
                f"carried turn results do not match its calls: missing {missing}, "
                f"unknown {unknown}"
            )
        outputs = tuple(
            {"type": "function_call_output", "call_id": call_id, "output": results[call_id]}
            for call_id in call_ids
        )
        return CarriedTurn(items=self.items + outputs)


def _carried(response: Any) -> CarriedTurn | None:
    """The response's output items as a :class:`CarriedTurn` (``None`` when there are none).

    A reasoning item without its encrypted content is left out: with
    ``store=False`` the provider cannot look it up by its id on the next turn.
    """
    items: list[dict[str, Any]] = []
    for item in getattr(response, "output", None) or ():
        plain = item.model_dump(exclude_none=True)
        if plain.get("type") == "reasoning" and not plain.get("encrypted_content"):
            continue
        if plain.get("type") != "message":
            plain.pop("status", None)
        items.append(plain)
    return CarriedTurn(items=tuple(items)) if items else None


@dataclass(frozen=True)
class ModelTurn:
    """The answer to one non-streamed model request.

    Attributes:
        text: The answer's text (``""`` when the model only called tools).
        tool_calls: The tool calls the model made, in order (empty when none).
        usage: Token counts for the request (``None`` when the provider sent
            none).
        carried: The answer's output items, for a later request of the same
            tool loop to send back (see :class:`CarriedTurn`).
    """

    text: str
    tool_calls: tuple[ToolCall, ...]
    usage: TokenUsage | None
    carried: CarriedTurn | None = None


class TextStream:
    """A streamed model answer, read piece by piece.

    In plain terms: loop over it to get the answer's text in the order it
    arrives (only text pieces are handed out, never the provider's progress
    events, so the first piece is the first content). Once the loop ends (or
    stops early with an error), :attr:`usage` holds the token counts the
    provider sent, or ``None`` when it sent none. :meth:`close` cuts the stream
    off and may be called from another thread, for example a watchdog that gives
    up waiting; the loop then ends quietly.

    How a stream ends:

    - ``response.completed``: the loop ends normally, with usage.
    - ``response.incomplete`` at the output-token limit: usage is recorded and,
      once the loop ends, :class:`AnswerCutOff` is raised (the text pieces already
      handed out stay handed out). Stopped for another reason (the content filter):
      :class:`ModelRefusal` instead.
    - a refusal (refusal events, or a refusal part in the final answer): usage is
      recorded and :class:`ModelRefusal` is raised once the loop ends.
    - ``response.failed`` or an ``error`` event: raises :class:`openai.APIError`
      (a provider error that is not tried again, as a mid-stream error is not).
    - no final event before the stream stops: raises
      :class:`openai.APIConnectionError` (a dropped connection, which may be
      tried again).

    Attributes:
        label: Human-readable call label.
        usage: Token counts read so far.
        carried: The answer's output items (see :class:`CarriedTurn`), read
            from the final ``response.completed`` event; ``None`` until then.
    """

    def __init__(self, stream: Any, *, label: str) -> None:
        self._stream = stream
        self._closed = False
        self.label = label
        self.usage: TokenUsage | None = None
        self.carried: CarriedTurn | None = None

    def __iter__(self) -> Iterator[str]:
        ended = False
        refused = False
        final: Any = None
        subject = f"{self.label} stream"
        for event in self._stream:
            kind = getattr(event, "type", None)
            if kind == "response.output_text.delta":
                if event.delta:
                    yield event.delta
            elif kind in ("response.refusal.delta", "response.refusal.done"):
                refused = True
            elif kind in ("response.completed", "response.incomplete"):
                final = event.response
                self.usage = _counted_usage(final)
                ended = True
            elif kind == "response.failed":
                error = getattr(event.response, "error", None)
                self.usage = _counted_usage(event.response)
                raise _provider_error(
                    subject, getattr(error, "message", None), error, self._request()
                )
            elif kind == "error":
                raise _provider_error(
                    subject, getattr(event, "message", None), event, self._request()
                )
        if not ended:
            if self._closed:
                return
            raise openai.APIConnectionError(
                message=f"OpenAI {self.label} stream stopped before its final event.",
                request=self._request(),
            )
        if refused:
            raise ModelRefusal(self.label, self.usage)
        if final is not None:
            _check_finished(final, label=self.label, usage=self.usage)
            self.carried = _carried(final)

    def _request(self) -> Any:
        # The SDK stream's HTTP request; ``None`` for a test double with no response.
        return getattr(getattr(self._stream, "response", None), "request", None)

    def close(self) -> None:
        """Cancel the underlying stream (safe from another thread)."""
        self._closed = True
        # With PostHog on, the stream is PostHog's wrapper: a generator around the
        # SDK stream. A generator that another thread is reading refuses ``close``
        # with ValueError, but the wrapper closes the SDK stream all the same, and
        # that is what ends the read.
        with suppress(ValueError):
            self._stream.close()


def send_turn(client: Any, *, label: str, **request: Any) -> ModelTurn:
    """Send one model request and read its text, tool calls and token usage.

    The request goes out as the call site built it, plus ``store=False`` and
    the other settings :func:`_provider_request` adds; the site applies any
    prompt-cache breakpoint itself.

    Args:
        client: The OpenAI client.
        label: Human-readable call label.
        **request: The Responses keyword arguments the site builds
            (``model``, ``input``, ``reasoning``, ``timeout``, ``extra_body``,
            and where used ``tools``, ``tool_choice``, ``parallel_tool_calls``,
            ``text``, ``max_output_tokens``).

    Returns:
        The answer's text, tool calls and token usage.

    Raises:
        TypeError: If the request holds a key outside the list above.
        AnswerCutOff: If the answer stopped at the output-token limit (its
            ``turn`` holds what the answer held so far).
        ModelRefusal: If the model refused, or the provider stopped the answer
            for another reason.
        openai.APIError: If the provider failed the answer.
        RuntimeError: If the response holds no output at all.
    """
    response = _create(client, **_provider_request(**request))
    usage = _counted_usage(response)
    output = getattr(response, "output", None) or ()
    turn = ModelTurn(
        text=_output_text(response),
        tool_calls=tuple(
            ToolCall(name=item.name, arguments=item.arguments, call_id=item.call_id)
            for item in output
            if getattr(item, "type", None) == "function_call"
        ),
        usage=usage,
        carried=_carried(response),
    )
    try:
        _check_finished(response, label=label, usage=usage)
    except AnswerCutOff as exc:
        exc.turn = turn
        raise
    if not output:
        raise RuntimeError(f"OpenAI {label} response had no choices.")
    return turn


def stream_turn(client: Any, *, label: str, **request: Any) -> TextStream:
    """Send one model request as a stream.

    The request is completed as in :func:`send_turn`, plus ``stream=True``.

    Args:
        client: The OpenAI client.
        label: Human-readable call label.
        **request: The same keyword arguments :func:`send_turn` takes.

    Returns:
        The stream: loop over it for the text pieces.

    Raises:
        TypeError: If the request holds an unknown key (``stream`` included).
    """
    return TextStream(_create(client, stream=True, **_provider_request(**request)), label=label)


_SIMPLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


class JsonStringFieldDecoder:
    """Follow one top-level string field of a JSON object as it streams in.

    In plain terms: a streamed structured answer arrives as JSON text in small
    pieces, and one field of it (the planner's ``reply``, say) is the part the
    user should read while the rest is still being written. Feed each piece to
    :meth:`feed`; it returns the newly readable characters of that one field,
    already decoded (``\\n`` becomes a line break, ``\\u00e9`` becomes ``é``).
    Only a key of the outermost object counts, so the same name nested deeper,
    or written inside another string, is ignored. An escape split across two
    pieces is held until it is complete, and a ``\\uXXXX`` surrogate pair
    becomes one character. Once the field's closing quote arrives, every later
    piece returns ``""``.

    Args:
        field_name: The top-level key whose string value to follow.
    """

    def __init__(self, field_name: str) -> None:
        self._field_name = field_name
        self._depth = 0
        self._in_string = False
        self._string_is_key = False
        self._string_is_target = False
        self._raw_key: list[str] = []
        self._expect_key = False
        self._last_key: str | None = None
        self._value_pending = False
        self._escape = ""
        self._high_surrogate: int | None = None
        self.done = False

    def feed(self, fragment: str) -> str:
        """Consume one piece of the JSON text.

        Args:
            fragment: The next piece of the streamed JSON text.

        Returns:
            The field's newly decoded characters, or ``""`` when this piece
            holds none of them.
        """
        out: list[str] = []
        for char in fragment:
            if self.done:
                break
            if self._in_string:
                self._string_char(char, out)
            else:
                self._structural_char(char)
        return "".join(out)

    def _structural_char(self, char: str) -> None:
        if char == '"':
            self._in_string = True
            self._string_is_key = self._depth == 1 and self._expect_key
            self._string_is_target = (
                self._depth == 1
                and self._value_pending
                and self._last_key == self._field_name
            )
            self._raw_key = []
            if self._depth == 1:
                self._value_pending = False
            return
        if char in "{[":
            self._depth += 1
            self._expect_key = self._depth == 1 and char == "{"
            if self._depth == 2:
                self._value_pending = False
        elif char in "}]":
            self._depth -= 1
        elif char == "," and self._depth == 1:
            self._expect_key = True
        elif char == ":" and self._depth == 1:
            self._value_pending = True
        elif self._depth == 1 and not char.isspace():
            # A number, true, false or null value: not a string, so not ours.
            self._value_pending = False

    def _string_char(self, char: str, out: list[str]) -> None:
        if self._escape:
            self._escape += char
            if self._escape.startswith("\\u") and len(self._escape) < 6:
                return
            self._emit_escape(self._escape, out)
            self._escape = ""
            return
        if char == "\\":
            self._escape = "\\"
            return
        if char == '"':
            self._flush_surrogate(out)
            self._in_string = False
            if self._string_is_key:
                self._last_key = "".join(self._raw_key)
                self._expect_key = False
            elif self._string_is_target:
                self.done = True
            return
        self._flush_surrogate(out)
        self._keep(char, out)

    def _keep(self, text: str, out: list[str]) -> None:
        if self._string_is_target:
            out.append(text)
        elif self._string_is_key:
            self._raw_key.append(text)

    def _emit_escape(self, escape: str, out: list[str]) -> None:
        if not escape.startswith("\\u"):
            self._flush_surrogate(out)
            self._keep(_SIMPLE_ESCAPES.get(escape[1], escape[1]), out)
            return
        codepoint = int(escape[2:], 16)
        if 0xDC00 <= codepoint <= 0xDFFF and self._high_surrogate is not None:
            high = self._high_surrogate
            self._high_surrogate = None
            self._keep(chr(0x10000 + ((high - 0xD800) << 10) + (codepoint - 0xDC00)), out)
            return
        self._flush_surrogate(out)
        if 0xD800 <= codepoint <= 0xDBFF:
            self._high_surrogate = codepoint
            return
        self._keep(chr(codepoint), out)

    def _flush_surrogate(self, out: list[str]) -> None:
        """Pass a high surrogate that no low surrogate followed, as ``json`` does."""
        if self._high_surrogate is not None:
            self._keep(chr(self._high_surrogate), out)
            self._high_surrogate = None


class JsonArrayObjectDecoder:
    """Hand back each object of one top-level array field as soon as it closes.

    In plain terms: the section writer's streamed answer is one JSON object,
    ``{"prose": "...", "claims": [{...}, {...}]}``, arriving in small pieces.
    Feed each piece to :meth:`feed`; whenever one object inside the named
    array (``claims``) is complete, its JSON text is returned, so it can be
    read on its own while the rest is still arriving. The scanning follows
    :class:`JsonStringFieldDecoder`: only a key of the outermost object
    counts, and braces, brackets and quotes inside strings (escaped quotes
    included) are text, not structure. The returned text is not checked; the
    caller parses it and skips what does not parse.

    Args:
        field_name: The top-level key whose array of objects to follow.
    """

    def __init__(self, field_name: str) -> None:
        self._field_name = field_name
        self._depth = 0
        self._in_string = False
        self._escape = False
        self._string_is_key = False
        self._raw_key: list[str] = []
        self._expect_key = False
        self._last_key: str | None = None
        self._value_pending = False
        self._in_array = False
        self._object: list[str] | None = None
        self.done = False

    def feed(self, fragment: str) -> list[str]:
        """Consume one piece of the JSON text.

        Args:
            fragment: The next piece of the streamed JSON text.

        Returns:
            The JSON text of each array object that closed in this piece, in
            order (often none).
        """
        closed: list[str] = []
        for char in fragment:
            if self.done:
                break
            if self._object is not None:
                self._object.append(char)
            if self._in_string:
                self._string_char(char)
            else:
                self._structural_char(char, closed)
        return closed

    def _string_char(self, char: str) -> None:
        if self._escape:
            self._escape = False
            if self._string_is_key:
                self._raw_key.append(char)
            return
        if char == "\\":
            self._escape = True
            return
        if char == '"':
            self._in_string = False
            if self._string_is_key:
                self._last_key = "".join(self._raw_key)
                self._expect_key = False
            return
        if self._string_is_key:
            self._raw_key.append(char)

    def _structural_char(self, char: str, closed: list[str]) -> None:
        if char == '"':
            self._in_string = True
            self._string_is_key = self._depth == 1 and self._expect_key
            self._raw_key = []
            if self._depth == 1:
                self._value_pending = False
            return
        if char in "{[":
            opens_array = (
                char == "["
                and self._depth == 1
                and self._value_pending
                and self._last_key == self._field_name
            )
            self._depth += 1
            if self._depth == 1:
                self._expect_key = char == "{"
            if self._depth == 2:
                self._value_pending = False
                self._in_array = opens_array
            elif self._depth == 3 and self._in_array and char == "{":
                self._object = ["{"]
            return
        if char in "}]":
            if self._depth == 3 and self._object is not None and char == "}":
                closed.append("".join(self._object))
                self._object = None
            elif self._depth == 2 and self._in_array:
                self._in_array = False
                self.done = True
            self._depth -= 1
            return
        if char == "," and self._depth == 1:
            self._expect_key = True
        elif char == ":" and self._depth == 1:
            self._value_pending = True
        elif self._depth == 1 and not char.isspace():
            self._value_pending = False


class JsonArrayStringDecoder:
    """Hand back each string of one top-level array field as soon as it closes.

    In plain terms: the same idea as :class:`JsonArrayObjectDecoder`, for an
    array of plain strings (the theory-of-change report's
    ``supporting_activities``). Feed each piece of the streamed JSON
    text to :meth:`feed`; whenever one string inside the named array is
    complete, it is returned already decoded (``\\n`` becomes a line break,
    ``\\u00e9`` becomes ``é``). Only a key of the outermost object counts, and
    quotes or brackets inside strings are text, not structure. Once the
    array closes, :attr:`done` is true and every later piece returns nothing.

    Args:
        field_name: The top-level key whose array of strings to follow.
    """

    def __init__(self, field_name: str) -> None:
        self._field_name = field_name
        self._depth = 0
        self._in_string = False
        self._escape = False
        self._string_is_key = False
        self._raw_key: list[str] = []
        self._expect_key = False
        self._last_key: str | None = None
        self._value_pending = False
        self._in_array = False
        self._item: list[str] | None = None
        self.done = False

    def feed(self, fragment: str) -> list[str]:
        """Consume one piece of the JSON text.

        Args:
            fragment: The next piece of the streamed JSON text.

        Returns:
            Each string of the array that closed in this piece, decoded, in
            order (often none).
        """
        closed: list[str] = []
        for char in fragment:
            if self.done:
                break
            if self._in_string:
                if self._item is not None:
                    self._item.append(char)
                self._string_char(char, closed)
            else:
                self._structural_char(char)
        return closed

    def _string_char(self, char: str, closed: list[str]) -> None:
        if self._escape:
            self._escape = False
            if self._string_is_key:
                self._raw_key.append(char)
            return
        if char == "\\":
            self._escape = True
            return
        if char == '"':
            self._in_string = False
            if self._string_is_key:
                self._last_key = "".join(self._raw_key)
                self._expect_key = False
            elif self._item is not None:
                closed.append(json.loads("".join(self._item)))
                self._item = None
            return
        if self._string_is_key:
            self._raw_key.append(char)

    def _structural_char(self, char: str) -> None:
        if char == '"':
            self._in_string = True
            self._string_is_key = self._depth == 1 and self._expect_key
            self._raw_key = []
            if self._depth == 1:
                self._value_pending = False
            elif self._depth == 2 and self._in_array:
                self._item = ['"']
            return
        if char in "{[":
            opens_array = (
                char == "["
                and self._depth == 1
                and self._value_pending
                and self._last_key == self._field_name
            )
            self._depth += 1
            if self._depth == 1:
                self._expect_key = char == "{"
            if self._depth == 2:
                self._value_pending = False
                self._in_array = opens_array
            return
        if char in "}]":
            if self._depth == 2 and self._in_array:
                self._in_array = False
                self.done = True
            self._depth -= 1
            return
        if char == "," and self._depth == 1:
            self._expect_key = True
        elif char == ":" and self._depth == 1:
            self._value_pending = True
        elif self._depth == 1 and not char.isspace():
            self._value_pending = False


def require_single_tool_call(turn: ModelTurn, *, label: str) -> ToolCall:
    """Return the answer's single tool call or fail loud.

    Args:
        turn: The answer from :func:`send_turn`.
        label: Human-readable call label for the error message.

    Raises:
        RuntimeError: If the answer has no tool call, or more than one.
    """
    tool_calls = turn.tool_calls
    if not tool_calls:
        raise RuntimeError(f"OpenAI {label} response had no tool call.")
    if len(tool_calls) != 1:
        raise RuntimeError(f"OpenAI {label} response had multiple tool calls.")
    return tool_calls[0]
