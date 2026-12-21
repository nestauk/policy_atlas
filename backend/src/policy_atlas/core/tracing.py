"""Langfuse telemetry wrappers for live model traffic.

Telemetry is a runtime egress destination: user-operated
Langfuse instances. Traces carry full I/O payloads for eval-ready
spans, while keys remain env-only. Without both Langfuse keys this module is a
no-op, keeping the suite deterministic and egress-free and avoiding SDK auto-init.
"""

from __future__ import annotations

import contextvars
import json
import os
import random
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import Executor, Future
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from typing import Any, Literal, cast

import botocore.exceptions
import openai
import structlog
from langfuse import Langfuse, propagate_attributes

from policy_atlas.core import embeddings, limits, liveness, metrics, otel, token_day
from policy_atlas.core.embeddings import EmbeddingBackend
from policy_atlas.core.posthog_ai import context as posthog_ai_context
from policy_atlas.core.usage import TokenUsage, UsageResult, usage_details, usage_metadata
from policy_atlas.evidence_search.corpus import theme_grouping
from policy_atlas.evidence_search.corpus.theme_grouping import (
    GroupingDoc,
    Theme,
    ThemeGroupingBackend,
)
from policy_atlas.evidence_search.extract.icf_records import PROFILE_ID as ICF_PROFILE_ID
from policy_atlas.evidence_search.extract.iof_records import PROFILE_ID as IOF_PROFILE_ID

_ObservationType = Literal["embedding", "generation", "span", "tool"]

log = structlog.get_logger()

#: Requests the call layer sends for one call that times out, loses its
#: connection or meets a server error: the call and two retries (one retry is
#: too few: two consecutive stalls on one step can lose a whole run, and stalls
#: measured 4 to 6% per call on Bedrock). The OpenAI clients never retry on
#: their own (``max_retries=0``). The runner runs a failed step once more, so one
#: call may be sent up to twice this number of times in all.
MODEL_CALL_ATTEMPTS = 3
#: The ceiling of the first random wait after a timeout or a dropped connection;
#: each later ceiling doubles.
TRANSIENT_WAIT_S = 1.0
#: Seconds of waiting a throttled call is given in total before it fails with
#: :class:`Throttled`: the provider's quota window is one minute, so the waits
#: span more than one window.
THROTTLE_BUDGET_S = 90.0
#: The same budget for a call a person is waiting for (chat, a Task Agent turn).
WAITING_BUDGET_S = 20.0
#: The ceiling of the first random wait after a throttle; each later ceiling
#: doubles, up to :data:`THROTTLE_WAIT_CAP_S`.
THROTTLE_WAIT_S = 2.0
#: The highest ceiling of one random wait after a throttle.
THROTTLE_WAIT_CAP_S = 30.0
#: How often a call held by :func:`set_model_call_gate` asks the gate again.
GATE_POLL_S = 1.0

#: Each answers "may this process start a new model call now?". A worker that
#: has lost touch with the database for longer than its lease says no, so a
#: worker cut off from the database stops spending; calls already sent finish.
_model_call_gates: dict[object, Callable[[], bool]] = {}
_gate_sleep = time.sleep


def set_model_call_gate(owner: object, gate: Callable[[], bool] | None) -> None:
    """Add (or with ``None`` remove) a gate every new model call waits on.

    Args:
        owner: Who owns the gate (a worker); one gate for each owner.
        gate: Returns ``True`` when new calls may start.
    """
    if gate is None:
        _model_call_gates.pop(owner, None)
    else:
        _model_call_gates[owner] = gate


def _await_model_call_gates(step: str) -> None:
    """Hold a new model call until every gate opens."""
    logged = False
    while not all(gate() for gate in list(_model_call_gates.values())):
        if not logged:
            log.warning("model_call.held_no_database", step=step)
            logged = True
        _gate_sleep(GATE_POLL_S)


#: The route step of the model call this thread is making, for what is
#: recorded about the call's answer (see :func:`note_answer_at_cap`).
_call_step: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "policy_atlas_call_step", default=None
)


@contextmanager
def model_place(step: str, tier: limits.Tier | None = None) -> Iterator[None]:
    """Hold one place of the step's tier limit for one model call, all its attempts included.

    In plain terms: the process may have only so many calls of a tier in flight
    (``core/limits.py``); a call waits here for a place, in its task's turn. A
    call keeps its place while it waits out a throttle, so throttled calls slow
    new ones. The caller holds no database connection while it waits.

    Args:
        step: The model route step; its tier is read from the route file.
        tier: The tier itself, for a call with no route step (embeddings).

    Yields:
        Nothing; the place is held for the block.
    """
    token = _call_step.set(step)
    try:
        if not limits.any_model_limit():
            yield
            return
        if tier is None:
            # Imported here: the route module reads files at first use.
            from policy_atlas.core.model_routes import route

            tier = cast("limits.Tier | None", route().tier_for(step))
        with limits.model_place(tier, liveness.current_task_id()):
            yield
    finally:
        _call_step.reset(token)


def model_place_for_model(model: str) -> AbstractContextManager[None]:
    """Hold a place for one request named only by its model id (a call made outside a step).

    The tier is the route's tier whose model is ``model``; a model that is no
    tier's takes no place. Inside a call that already holds a place it does
    nothing.

    Args:
        model: The model id the request sends.

    Returns:
        A context manager that holds the place for its block.
    """
    if not limits.any_model_limit():
        return nullcontext()
    tier = _tier_of_model(model)
    return limits.model_place(cast("limits.Tier | None", tier), liveness.current_task_id())


def _tier_of_model(model: str) -> str | None:
    """The route's tier whose model id is ``model``, or ``None``."""
    from policy_atlas.core.model_routes import route

    return next((name for name, model_id in route().tiers.items() if model_id == model), None)


def _call_tier(model: str) -> str | None:
    """The tier of the model call this thread is making: its step's, else its model's."""
    from policy_atlas.core.model_routes import route

    step = _call_step.get()
    return route().tier_for(step) if step else _tier_of_model(model)


def note_usage(*, model: str, usage: TokenUsage | None) -> None:
    """Count one model answer's tokens in ``WeightedTokens``, by tier, as the daily cap weighs them.

    Args:
        model: The model id the request sent.
        usage: The answer's token counts; ``None`` (none sent) counts nothing.
    """
    if usage is None or not metrics.enabled():
        return
    weighted = token_day.weighted_tokens(
        prompt=usage.input or 0,
        cached=usage.cached or 0,
        cache_write=usage.cache_write or 0,
        completion=usage.output or 0,
    )
    metrics.count("WeightedTokens", weighted, tier=_call_tier(model))


def note_answer_at_cap(*, model: str, cap: int | None) -> None:
    """Log and count one answer the provider stopped at the call's output cap.

    Called where such an answer is found, just before it fails as a cut
    answer. The log line names the step, the tier and the cap, never the text.

    Args:
        model: The model id the request sent.
        cap: The call's output cap (``max_output_tokens``), when known.
    """
    step, tier = _call_step.get(), _call_tier(model)
    log.warning("model_call.at_cap", step=step, tier=tier, cap=cap)
    metrics.count("model.calls_at_cap", step=step, tier=tier)


def with_model_place[**P, R](step: str, fn: Callable[P, R]) -> Callable[P, R]:
    """Return ``fn`` made to hold a place of ``step``'s tier while it runs (a streamed call).

    Args:
        step: The model route step.
        fn: The function that sends the request and reads its stream to the end.

    Returns:
        The wrapped function.
    """

    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        with model_place(step):
            return fn(*args, **kwargs)

    return run


def submit_with_context[T](
    executor: Executor, fn: Callable[..., T], *args: Any, **kwargs: Any
) -> Future[T]:
    """Submit a worker under the caller's current contextvars context.

    Capturing at submit time carries both the active Langfuse/OTel observation
    context and structlog's bound contextvars into executor workers.

    Args:
        executor: Executor receiving the work item.
        fn: Callable to run inside the captured context.
        *args: Positional arguments for ``fn``.
        **kwargs: Keyword arguments for ``fn``.

    Returns:
        Future for the submitted call.
    """
    ctx = contextvars.copy_context()
    return executor.submit(ctx.run, fn, *args, **kwargs)


def get_langfuse() -> Langfuse | None:
    """Create a Langfuse client only when env credentials are present.

    Returns:
        ``Langfuse`` when both ``LANGFUSE_PUBLIC_KEY`` and
        ``LANGFUSE_SECRET_KEY`` are non-empty; otherwise ``None``.

    Raises:
        RuntimeError: When the Langfuse configuration is partial — exactly one
            key set, or both keys set without a host. Without an explicit host
            the SDK silently defaults to Langfuse's SaaS cloud, which would
            send full-I/O traces outside the user-operated boundary.
    """
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    if not public_key and not secret_key:
        return None
    if not public_key or not secret_key:
        raise RuntimeError(
            "Langfuse partially configured: exactly one of LANGFUSE_PUBLIC_KEY / "
            "LANGFUSE_SECRET_KEY is set. Set both (plus LANGFUSE_HOST) or neither."
        )
    host = os.environ.get("LANGFUSE_BASE_URL") or os.environ.get("LANGFUSE_HOST")
    if not host:
        raise RuntimeError(
            "LANGFUSE_PUBLIC_KEY/SECRET_KEY are set but no LANGFUSE_HOST (or "
            "LANGFUSE_BASE_URL): refusing to fall back to the SDK's SaaS cloud "
            "default for full-I/O traces. Set the user-operated instance host."
        )
    # Traces carry full prompt I/O (acquired third-party text): never over
    # plaintext HTTP except to the local machine.
    if not host.startswith("https://") and not host.startswith(
        ("http://localhost", "http://127.0.0.1")
    ):
        raise RuntimeError(
            f"Langfuse host must be https:// (or http://localhost): got {host!r}. "
            "Full-I/O traces must not travel over plaintext HTTP."
        )
    # The process's one tracer provider (core/otel.py): Langfuse's spans and
    # ours are one tree, sent to Langfuse and to CloudWatch.
    return Langfuse(
        host=host,
        mask=hide_files,
        tracer_provider=otel.provider(),
        should_export_span=otel.to_langfuse,
    )


#: What a trace shows in place of a file sent to a model (a user's uploaded diagram).
FILE_LEFT_OUT = "[file left out of the trace]"


def hide_files(*, data: Any, **_: Any) -> Any:
    """Replace files embedded in a model call (``data:`` URLs) before they reach Langfuse.

    A user's uploaded diagram goes to the model as a ``data:image/...`` URL.
    Langfuse would try to copy it to its own file storage, which our server
    does not have (it answers 500), and the copy would put the user's file in
    a second place. The trace keeps everything else.
    """
    if isinstance(data, str):
        return FILE_LEFT_OUT if data.startswith("data:") and ";base64," in data[:100] else data
    if isinstance(data, dict):
        return {key: hide_files(data=value) for key, value in data.items()}
    if isinstance(data, list | tuple):
        return [hide_files(data=value) for value in data]
    return data


@contextmanager
def _observation(client: Langfuse, *, name: str, as_type: _ObservationType) -> Iterator[Any]:
    try:
        manager: Any = client.start_as_current_observation(name=name, as_type=as_type)
        span: Any = manager.__enter__()
    except Exception:
        if as_type != "embedding":
            raise
        manager = client.start_as_current_observation(name=name, as_type="span")
        span = manager.__enter__()

    try:
        yield span
    except BaseException as exc:
        suppressed = bool(manager.__exit__(type(exc), exc, exc.__traceback__))
        if not suppressed:
            raise
    else:
        manager.__exit__(None, None, None)


def traced_call[T](
    client: Langfuse | None,
    *,
    name: str,
    as_type: _ObservationType,
    call: Callable[[], T],
    session_id: uuid.UUID | None = None,
    update: Callable[[Any, T], None] | None = None,
    after: Callable[[Any, T], None] | None = None,
) -> T:
    """Run a provider call under an optional Langfuse observation.

    Args:
        client: Langfuse client, or ``None`` for the no-tracing fast path.
        name: Observation name. Callers may compute this before invocation.
        as_type: Langfuse observation type.
        call: Zero-argument function that performs the provider call and returns
            the parsed site-specific result.
        session_id: Optional Langfuse session id to attach to the current trace.
        update: Optional callback that records input/output/model/metadata on
            the open observation.
        after: Optional callback for extra work that must run before the
            observation closes, such as trace scoring derived from the result.

    Returns:
        The value returned by ``call``.
    """
    if client is None:
        with _session_scope(session_id):
            return call()

    with _session_scope(session_id), _observation(client, name=name, as_type=as_type) as span:
        result = call()
        if update is not None:
            update(span, result)
        if after is not None:
            after(span, result)
        return result


_THROTTLE_BOTOCORE_CODES = frozenset({"ThrottlingException", "TooManyRequestsException"})
_PASSING_BOTOCORE_CODES = frozenset({"ServiceUnavailableException", "ModelNotReadyException"})
#: Words in a provider's error code or type that mean "rate limited".
_RATE_LIMIT_WORDS = ("rate_limit", "ratelimit", "throttl", "too_many_requests")

#: How a failed request is retried: ``throttle`` (the provider's rate limit) or
#: ``transient`` (a timeout, a dropped connection, a server error).
FailureKind = Literal["throttle", "transient"]


class Throttled(Exception):  # noqa: N818 - named for what the provider said
    """A call the provider kept refusing for its rate limit, after every wait it was given.

    A fan-out fails the one item, as an item fails for any other error; the
    runner does not run a step again for it (``reason`` names it).

    Args:
        name: The call's name.
        waited_s: The seconds the call waited in total before giving up.
    """

    reason = "throttled"

    def __init__(self, *, name: str, waited_s: float) -> None:
        super().__init__(f"{name}: still throttled after waiting {waited_s:.0f} s")
        self.name = name
        self.waited_s = waited_s


def failure_kind(exc: BaseException) -> FailureKind | None:
    """Whether a failed model request is worth sending again, and by which rule.

    A throttle: "too many requests" (429), a Bedrock throttling code, or a rate
    limit reported inside a streamed answer (a plain ``openai.APIError`` whose
    code or type says so, including a failed response). Transient: a timeout,
    a dropped connection (also part-way through a stream) and a server error
    (5xx), and Bedrock's not-ready codes. Anything else (a bad request, a
    refused key, an answer that does not parse) would fail the same way again.

    Args:
        exc: The error the request raised.

    Returns:
        ``throttle``, ``transient``, or ``None`` when it is not worth retrying.
    """
    # The bedrock-claude backend runs botocore with max_attempts=1, so its
    # passing failures are retried here.
    if isinstance(exc, botocore.exceptions.ClientError):
        code = exc.response.get("Error", {}).get("Code")
        if code in _THROTTLE_BOTOCORE_CODES:
            return "throttle"
        return "transient" if code in _PASSING_BOTOCORE_CODES else None
    if isinstance(
        exc,
        botocore.exceptions.ReadTimeoutError
        | botocore.exceptions.ConnectTimeoutError
        | botocore.exceptions.EndpointConnectionError,
    ):
        return "transient"
    if isinstance(exc, openai.APIConnectionError) or _is_httpx_transport_error(exc):
        return "transient"
    if isinstance(exc, openai.APIStatusError):
        if exc.status_code == 429:
            return "throttle"
        return "transient" if exc.status_code >= 500 else None
    if isinstance(exc, openai.APIError):
        said = f"{exc.code or ''} {exc.type or ''}".lower()
        return "throttle" if any(word in said for word in _RATE_LIMIT_WORDS) else None
    return None


def _is_httpx_transport_error(exc: BaseException) -> bool:
    # A streamed answer that drops or goes silent part-way raises the HTTP
    # library's own error. Matched by name: only the live transports import an
    # HTTP client (the egress guard).
    return any(
        cls.__name__ == "TransportError" and cls.__module__.startswith("httpx")
        for cls in type(exc).__mro__
    )


def is_transport_failure(exc: BaseException) -> bool:
    """Whether the one retry layer has already retried this failure.

    A caller with its own second try (a per-item retry, ``call_with_retry``)
    asks this and does not send the request again: the layer here already
    did, as often as the rule allows.

    Args:
        exc: The error a call raised.

    Returns:
        True for a throttle, a timeout, a dropped connection or a server error,
        and for :class:`Throttled`.
    """
    return isinstance(exc, Throttled) or failure_kind(exc) is not None


def throttled_in(exc: BaseException) -> bool:
    """Whether :class:`Throttled` is the error or among the errors that caused it.

    Args:
        exc: The error a step ended with.

    Returns:
        True when the step failed because a call stayed throttled.
    """
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, Throttled):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def retry_after_s(exc: BaseException) -> float | None:
    """The wait a provider's ``Retry-After`` header asks for, at most 30 s.

    Read by the one ``Retry-After`` parser
    (``fetch_live.retry_after_seconds``): whole seconds or an HTTP date.

    Args:
        exc: An error that may carry the provider's response.

    Returns:
        Seconds, or ``None`` when the error has no usable header.
    """
    from policy_atlas.evidence_search.sourcing.fetch_live import retry_after_seconds

    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    return retry_after_seconds(headers.get("retry-after"), now=datetime.now(UTC))


_PERSON_WAITING: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "person_waiting", default=False
)


@contextmanager
def person_waiting() -> Iterator[None]:
    """Mark the calls made inside the block as made for a person who is waiting.

    Such calls give a throttle :data:`WAITING_BUDGET_S` of waiting, not
    :data:`THROTTLE_BUDGET_S`. The API marks every request this way; walks run
    on their own threads and are not marked.
    """
    token = _PERSON_WAITING.set(True)
    try:
        yield
    finally:
        _PERSON_WAITING.reset(token)


def throttle_budget_s() -> float:
    """Seconds of waiting a throttled call is given in total.

    :data:`THROTTLE_BUDGET_S`, or :data:`WAITING_BUDGET_S` when a person is
    waiting. A route step's ``timeout_s`` bounds one request, not the step, so
    it does not shorten the budget.

    Returns:
        The budget in seconds.
    """
    return WAITING_BUDGET_S if _PERSON_WAITING.get() else THROTTLE_BUDGET_S


class Retries:
    """The one retry rule, applied failure by failure to one logical call.

    In plain terms: after a timeout, a dropped connection or a server error the
    call is sent again after a short random wait, up to
    :data:`MODEL_CALL_ATTEMPTS` attempts. After a throttle it is sent again
    after a random wait whose ceiling doubles each time ("full jitter", so
    calls throttled together do not all come back together), until the waits
    add up to the throttle budget; a ``Retry-After`` header (up to 30 s) is
    obeyed instead of the random wait. A throttle that outlasts the budget
    raises :class:`Throttled`.

    Args:
        name: The call's name, for :class:`Throttled` and the log.
        step: The model route's step, for the metrics.
        budget_s: The throttle budget: a caller with a real deadline for the
            whole step or walk passes what is left of it. ``None`` takes
            :func:`throttle_budget_s`.
        classify: Sorts a failure into a :data:`FailureKind`, or ``None``.
        retry_after: The wait a failure asks for, or ``None``.
        rand: A number in [0, 1); tests pass a fixed one.
        provider: Who answers the call, for the metrics.
    """

    def __init__(
        self,
        *,
        name: str,
        step: str | None = None,
        budget_s: float | None = None,
        classify: Callable[[BaseException], FailureKind | None] = failure_kind,
        retry_after: Callable[[BaseException], float | None] = retry_after_s,
        rand: Callable[[], float] = random.random,
        provider: metrics.Provider = "model",
    ) -> None:
        self._name = name
        self._step = step
        self._budget_s = throttle_budget_s() if budget_s is None else budget_s
        self._classify = classify
        self._retry_after = retry_after
        self._rand = rand
        self._provider = provider
        self._transient_failures = 0
        self._throttles = 0
        self.waited_s = 0.0

    def wait_after(self, exc: BaseException) -> float | None:
        """Seconds to wait before sending the call again, or ``None`` to give up.

        Args:
            exc: The error the last attempt raised.

        Returns:
            The wait, or ``None`` when the caller should raise ``exc``.

        Raises:
            Throttled: The call was throttled again after its whole budget.
        """
        kind = self._classify(exc)
        if kind == "transient":
            self._transient_failures += 1
            if self._transient_failures >= MODEL_CALL_ATTEMPTS:
                return None
            ceiling = TRANSIENT_WAIT_S * 2 ** (self._transient_failures - 1)
            return self._retry(ceiling * self._rand())
        if kind == "throttle":
            metrics.count("provider.throttles", provider=self._provider, step=self._step)
            left = self._budget_s - self.waited_s
            if left <= 0:
                raise Throttled(name=self._name, waited_s=self.waited_s) from exc
            self._throttles += 1
            asked = self._retry_after(exc)
            if asked is None:
                ceiling = min(THROTTLE_WAIT_S * 2 ** (self._throttles - 1), THROTTLE_WAIT_CAP_S)
                asked = ceiling * self._rand()
            wait_s = min(asked, left)
            self.waited_s += wait_s
            return self._retry(wait_s)
        return None

    def _retry(self, wait_s: float) -> float:
        metrics.count("provider.retries", provider=self._provider, step=self._step)
        return wait_s


def retry_before_first_token[T](
    attempt: Callable[[list[bool], dict[str, Any]], T],
    *,
    name: str,
    step: str,
    log_event: str,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run a streamed model call, sending it again only while no text has arrived yet.

    In plain terms: a reply reaches the person piece by piece, so a failure
    after the first piece fails the call (sending again would show the same
    words twice). A passing failure before the first piece has shown nothing,
    so the request is sent again, each time as its own traced attempt, by the
    rule every other model call retries on (:class:`Retries`).

    Args:
        attempt: Sends the request once. It gets a list that it appends to
            once the first piece of text has gone out, and the ``attempt``
            number and ``logical_call_id`` to put in its trace metadata.
        name: The call's name, for :class:`Retries`.
        step: The model call site, for :class:`Retries`.
        log_event: The log line written before each new try.
        sleep: Waits between tries (the caller's ``time.sleep``).

    Returns:
        What the attempt that succeeded returned.
    """
    logical_call_id = uuid.uuid4().hex[:12]
    retries = Retries(name=name, step=step)
    number = 0
    while True:
        number += 1
        started: list[bool] = []
        try:
            return attempt(started, {"attempt": number, "logical_call_id": logical_call_id})
        except Exception as exc:
            wait_s = None if started else retries.wait_after(exc)
            if wait_s is None:
                raise
            log.warning(
                log_event,
                step=step,
                attempt=number,
                logical_call_id=logical_call_id,
                error=type(exc).__name__,
                wait_s=wait_s,
            )
            sleep(wait_s)


@dataclass
class RequestIdHolder:
    """Where one attempt's provider request id is written.

    Attributes:
        started_at: When the attempt started (ISO 8601, in UTC).
        request_id: The provider's id for the request, once a response (or an
            HTTP error) has come back; ``None`` until then.
    """

    started_at: str
    request_id: str | None = None

    def metadata(self) -> dict[str, str]:
        """The trace metadata for the attempt: its request id, or its start time when it has none.

        An attempt cut before any response has no id; its start time lets it be
        found in AWS's audit log (CloudTrail) by time.

        Returns:
            ``{"request_id": ...}``, or ``{"started_at": ...}`` when there is no id.
        """
        if self.request_id is not None:
            return {"request_id": self.request_id}
        return {"started_at": self.started_at}


_REQUEST_ID: contextvars.ContextVar[RequestIdHolder | None] = contextvars.ContextVar(
    "model_request_id", default=None
)


@contextmanager
def request_id_scope(span: Any | None = None) -> Iterator[RequestIdHolder]:
    """Collect the provider's request id of the model request sent inside the scope.

    In plain terms: every model request made inside the ``with`` block writes the
    id the provider gave it into a fresh holder (``core.openai_client`` does the
    writing). The holder is an object, so a thread that runs under a copy of this
    context (the Theory of change stream pump) writes into the same one. Scopes
    nest; the innermost one receives the id.

    Args:
        span: Optional open observation. When given, the holder's
            :meth:`RequestIdHolder.metadata` is added to its metadata as the scope
            closes, whether the block returned or raised.

    Yields:
        The holder.
    """
    holder = RequestIdHolder(started_at=datetime.now(UTC).isoformat())
    token = _REQUEST_ID.set(holder)
    try:
        yield holder
    finally:
        _REQUEST_ID.reset(token)
        if span is not None:
            span.update(metadata=holder.metadata())


def note_request_id(request_id: str | None) -> None:
    """Write a provider request id into the current :func:`request_id_scope`, if any.

    Args:
        request_id: The id, or ``None`` (ignored) when the response carried none.
    """
    holder = _REQUEST_ID.get()
    if holder is not None and request_id:
        holder.request_id = request_id


def _verb(step: str) -> str | None:
    # The word list is a leaf module; imported here so the core package does
    # not load the API package at import time.
    from policy_atlas.api.stage_vocabulary import STEP_VERBS

    return STEP_VERBS.get(step)


def traced_attempts[T](
    client: Langfuse | None,
    *,
    name: str,
    step: str,
    call: Callable[[], T],
    session_id: uuid.UUID | None = None,
    before: Callable[[Any], None] | None = None,
    update: Callable[[Any, T], None] | None = None,
    after: Callable[[Any, T], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run one model call with traced retries, each attempt its own generation.

    In plain terms: the request is sent; if it fails for a passing reason it is
    sent again by the one retry rule (:class:`Retries`): a timeout or a dropped
    connection up to :data:`MODEL_CALL_ATTEMPTS` attempts, a throttle until its
    waits reach the throttle budget. Every attempt opens its own Langfuse
    generation and, before the request goes out, stamps it with the step name,
    the attempt number (from 1) and a call id the attempts share. A
    request that never comes back is therefore still visible and countable. A
    failed attempt's generation is marked ``ERROR`` with the error class and
    message. Each attempt runs in its own :func:`request_id_scope`, so its
    metadata gains the provider's ``request_id``, or, for an attempt that got no
    response, its ``started_at`` time (never an earlier attempt's id).

    Args:
        client: Langfuse client, or ``None`` to run the same attempts untraced.
        name: Observation name (keep it stable: saved views
            in Langfuse depend on it).
        step: The route step name.
        call: Zero-argument function that makes the provider request and
            returns the parsed site-specific result.
        session_id: Optional Langfuse session id to attach to the trace.
        before: Optional callback that records input on each attempt's open
            observation before the provider request starts.
        update: Optional callback that records input, output, model and
            metadata on the successful attempt's observation. Its metadata is
            added to the attempt's metadata, not put in its place.
        after: Optional callback for extra work on the successful attempt
            before its observation closes (trace scores, for example).
        sleep: Waits before the retry; tests pass a fake that does not wait.

    Returns:
        The value returned by ``call`` on the attempt that succeeded.

    Raises:
        Exception: Whatever the last attempt raised: a failure that is not
            worth retrying is raised at once; a timeout or a dropped connection
            after the last of the :data:`MODEL_CALL_ATTEMPTS` attempts.
        Throttled: The provider still refused the call after the throttle budget.
    """

    def timed() -> T:
        # The request alone: the place's wait and the throttle waits are not in it.
        sent_at = time.monotonic()
        outcome: metrics.Outcome = "error"
        try:
            result = call()
            outcome = "ok"
            return result
        finally:
            metrics.timing(
                "provider.call_seconds",
                time.monotonic() - sent_at,
                provider="model",
                step=step,
                outcome=outcome,
            )

    with model_place(step):
        logical_call_id = uuid.uuid4().hex[:12]
        retries = Retries(name=name, step=step)
        attempt = 0
        while True:
            attempt += 1
            _await_model_call_gates(step)
            verb = _verb(step)
            if verb is not None:
                liveness.publish_verb(verb)
            liveness.model_call_opened()
            metrics.count("provider.calls", provider="model", step=step)
            try:
                try:
                    if client is None:
                        # Langfuse's generation is the model-call span; without
                        # Langfuse, CloudWatch still gets one.
                        with (
                            otel.model_call_span(
                                step=step, name=name, attempt=attempt, call_id=logical_call_id
                            ),
                            _session_scope(session_id),
                        ):
                            return timed()
                    with (
                        _session_scope(session_id),
                        _observation(client, name=name, as_type="generation") as span,
                        request_id_scope() as request_id,
                    ):
                        span.update(
                            metadata={
                                "step": step,
                                "attempt": attempt,
                                "logical_call_id": logical_call_id,
                            }
                        )
                        if before is not None:
                            before(span)
                        try:
                            result = timed()
                        except Exception as exc:
                            span.update(
                                level="ERROR",
                                status_message=f"{type(exc).__name__}: {exc}",
                                metadata=request_id.metadata(),
                            )
                            raise
                        span.update(metadata=request_id.metadata())
                        if update is not None:
                            update(span, result)
                        if after is not None:
                            after(span, result)
                        return result
                finally:
                    liveness.model_call_closed()
            except Exception as exc:
                metrics.count("provider.errors", provider="model", step=step)
                wait_s = retries.wait_after(exc)
                if wait_s is None:
                    raise
                log.warning(
                    "model_call.retry",
                    step=step,
                    name=name,
                    attempt=attempt,
                    logical_call_id=logical_call_id,
                    error=type(exc).__name__,
                    wait_s=wait_s,
                )
                sleep(wait_s)


@contextmanager
def trace_scope(session_id: uuid.UUID | None = None, user_id: str | None = None) -> Iterator[None]:
    """Propagate session/user ids to every observation opened inside the scope.

    SDK 4.13 has no ``update_current_trace``: the v4 seam is ``propagate_attributes``, which only
    reaches observations OPENED while its context is active. Callers must
    therefore wrap the WHOLE observation-creation call in this scope, never
    update a session after the observation already opened. Scopes nest:
    ``propagate_attributes`` only sets the keys it is given, so an inner
    session-only scope preserves an outer scope's user id.

    Args:
        session_id: Conversation/session id to attach, or ``None`` to leave the
            session unset.
        user_id: Authenticated user id to attach, or ``None`` to leave the user
            unset. No-op when both ids are ``None``.
    """
    attributes: dict[str, Any] = {}
    if session_id is not None:
        attributes["session_id"] = str(session_id)
    if user_id is not None:
        attributes["user_id"] = user_id
    with (
        otel.scope(session_id, user_id),
        posthog_ai_context(session_id=session_id, user_id=user_id),
    ):
        if not attributes:
            yield
            return
        with propagate_attributes(**attributes):
            yield


def _session_scope(session_id: uuid.UUID | None) -> AbstractContextManager[None]:
    """Session-only alias for ``trace_scope``, kept for the internal callers."""
    return trace_scope(session_id=session_id)


class TracedEmbeddingBackend:
    """Langfuse tracing wrapper for a live embedding backend.

    Args:
        backend: Inner embedding backend.
        client: Langfuse client created by ``get_langfuse``.
    """

    def __init__(self, backend: EmbeddingBackend, client: Langfuse) -> None:
        self._backend = backend
        self._client = client
        self._batch_count = 0
        self._lock = Lock()

    @property
    def mode(self) -> str:
        """Return the wrapped backend mode."""
        return self._backend.mode

    def _next_batch_index(self) -> int:
        with self._lock:
            self._batch_count += 1
            return self._batch_count

    def embed_texts(
        self, texts: list[str], *, kind: Literal["document", "query"] = "document"
    ) -> list[list[float]]:
        """Embed texts and trace the batch I/O.

        Args:
            texts: Text units to embed.
            kind: Whether the texts are documents or search queries.

        Returns:
            Vectors returned by the wrapped backend.
        """
        batch_index = self._next_batch_index()
        with _observation(
            self._client,
            name="embed:batch",
            as_type="embedding",
        ) as span:
            vectors = self._backend.embed_texts(texts, kind=kind)
            prompt_tokens = embeddings.take_last_prompt_tokens()
            span.update(
                usage_details=(
                    {"input": prompt_tokens, "total": prompt_tokens}
                    if prompt_tokens is not None
                    else None
                ),
                input={"texts": texts},
                output={
                    "vector_count": len(vectors),
                    "dimensions": embeddings.EMBEDDING_DIMENSIONS,
                },
                metadata={
                    "embedding_profile": embeddings.EMBEDDING_PROFILE,
                    "unit_policy": embeddings.UNIT_POLICY,
                    "model": embeddings.EMBEDDING_MODEL,
                    "text_count": len(texts),
                    "batch_index": batch_index,
                    "input_kind": kind,
                },
                model=embeddings.EMBEDDING_MODEL,
            )
            return vectors


class TracedThemeGroupingBackend:
    """Langfuse tracing wrapper for a live theme grouping backend.

    Args:
        backend: Inner theme grouping backend.
        client: Langfuse client created by ``get_langfuse``.
    """

    def __init__(self, backend: ThemeGroupingBackend, client: Langfuse) -> None:
        self._backend = backend
        self._client = client
        self._assign_count = 0
        self._lock = Lock()

    @property
    def mode(self) -> str:
        """Return the wrapped backend mode."""
        return self._backend.mode

    def _next_assign_index(self) -> int:
        with self._lock:
            self._assign_count += 1
            return self._assign_count

    def discover(
        self,
        docs: list[GroupingDoc],
        *,
        intent: str,
        min_themes: int,
        max_themes: int,
        guidance: list[str] | None = None,
    ) -> UsageResult[list[Theme]]:
        """Discover themes and trace full generation I/O.

        Args:
            docs: Documents to group.
            intent: Evidence-scope intent.
            min_themes: Requested minimum theme count.
            max_themes: Requested maximum theme count.
            guidance: ``characterise.guidance``, forwarded to the wrapped
                backend unchanged.

        Returns:
            Themes and token usage returned by the wrapped backend.
        """
        def _update(span: Any, result: UsageResult[list[Theme]]) -> None:
            themes, usage = result
            span.update(
                usage_details=usage_details(usage),
                input={"intent": intent, "records": list(docs)},
                output={"themes": themes},
                metadata={
                    "prompt_version": theme_grouping.PROMPT_VERSION,
                    "doc_count": len(docs),
                    "min_themes": min_themes,
                    "max_themes": max_themes,
                    **usage_metadata(usage),
                },
                model=theme_grouping.DISCOVERY_MODEL,
            )

        return traced_attempts(
            self._client,
            name="characterise:discover",
            step="characterise_discover",
            call=lambda: self._backend.discover(
                docs,
                intent=intent,
                min_themes=min_themes,
                max_themes=max_themes,
                guidance=guidance,
            ),
            update=_update,
        )

    def assign(
        self, batch: list[GroupingDoc], *, themes: list[Theme]
    ) -> UsageResult[dict[str, str]]:
        """Assign documents and trace full generation I/O.

        Args:
            batch: Documents to assign.
            themes: Fixed theme list.

        Returns:
            Assignments and token usage returned by the wrapped backend.
        """
        assign_index = self._next_assign_index()

        def _update(span: Any, result: UsageResult[dict[str, str]]) -> None:
            assignments, usage = result
            span.update(
                usage_details=usage_details(usage),
                input={"themes": list(themes), "records": list(batch)},
                output={"assignments": assignments},
                metadata={
                    "prompt_version": theme_grouping.PROMPT_VERSION,
                    "batch_size": len(batch),
                    "batch_index": assign_index,
                    **usage_metadata(usage),
                },
                model=theme_grouping.ASSIGNMENT_MODEL,
            )

        return traced_attempts(
            self._client,
            name="characterise:assign",
            step="characterise_assign",
            call=lambda: self._backend.assign(batch, themes=themes),
            update=_update,
        )


class SpanHandle:
    """One of our spans as Langfuse callers use a span: its ids, and its input, output and metadata.

    Input, output and metadata are written under Langfuse's attribute names, so
    Langfuse shows them on the observation; CloudWatch's copy keeps them only
    as ``TRACE_MODEL_IO`` allows (``otel.CloudWatchCopy``).

    Args:
        span: The OpenTelemetry span.
    """

    def __init__(self, span: Any) -> None:
        self._span = span

    @property
    def trace_id(self) -> str:
        """The trace id (32 hex digits), as Langfuse and ``runs.trace_id`` hold it."""
        return otel.ids(self._span)[0]

    @property
    def id(self) -> str:
        """The span id (16 hex digits), Langfuse's observation id."""
        return otel.ids(self._span)[1]

    def update(
        self,
        *,
        input: Any = None,
        output: Any = None,
        metadata: Mapping[str, Any] | None = None,
        **_: Any,
    ) -> None:
        """Write input, output and metadata on the span, as Langfuse's SDK writes them."""
        try:
            for key, value in (("input", input), ("output", output)):
                if value is not None:
                    self._span.set_attribute(
                        f"langfuse.observation.{key}",
                        json.dumps(hide_files(data=value), default=str),
                    )
            for key, value in (metadata or {}).items():
                self._span.set_attribute(
                    f"langfuse.observation.metadata.{key}",
                    value
                    if isinstance(value, str | int | float | bool)
                    else json.dumps(value, default=str),
                )
        except Exception:  # noqa: BLE001 - a span field never fails the work
            log.warning("tracing.span_update_failed")
        if self._span is otel.root():
            self.set_trace_io(input=input, output=output)

    def set_trace_io(self, *, input: Any = None, output: Any = None) -> None:
        """Write the trace's input and output on the trace's root (a v3 Langfuse server reads them).

        For a step, the root is its run's (or child walk's) ``run:`` span, so
        the run's trace shows the input and output of the step that wrote last.
        """
        otel.set_trace_io(
            None if input is None else json.dumps(hide_files(data=input), default=str),
            None if output is None else json.dumps(hide_files(data=output), default=str),
        )


@contextmanager
def component_span(
    client: Langfuse | None,
    *,
    run_id: uuid.UUID,
    task_id: uuid.UUID,
    component: str,
    session_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> Iterator[SpanHandle | None]:
    """The span a step's work or a chat turn runs in, under the task's Langfuse session.

    Inside a step try (the runner opened ``otel.step_span``) it is that try's
    ``component:<component>`` span. Otherwise (a chat turn) it opens
    ``run:<component>``, the root of the turn's trace, or a child of the Task
    Agent turn it runs inside. Langfuse and CloudWatch get the same span.

    Args:
        client: Langfuse client, or ``None`` (the span is still made when
            CloudWatch tracing is on).
        run_id: The step try's ``runs.run_id``, or the chat turn's id.
        task_id: Current task id.
        component: Component name.
        session_id: The Langfuse session id (the task; a chat's conversation).
        conversation_id: The chat or Task Agent conversation id, kept in the
            span's metadata next to ``task_id``.

    Yields:
        The span's handle (its ``trace_id``, ``update``), or ``None`` when
        tracing is off.
    """
    del client  # the span is ours; Langfuse gets it through the shared provider
    metadata = {"task_id": str(task_id), "run_id": str(run_id)}
    if conversation_id is not None:
        metadata["conversation_id"] = str(conversation_id)
    with _session_scope(session_id):
        step = otel.current_step()
        if step is not None:
            handle = SpanHandle(step)
            handle.update(metadata=metadata)
            yield handle
            return
        with otel.turn_span(f"run:{component}", {"policy_atlas.task_id": str(task_id)}) as span:
            if span is None:
                yield None
                return
            turn = SpanHandle(span)
            turn.update(metadata=metadata)
            yield turn


def score_trace(client: Langfuse, **score: Any) -> None:
    """Score the step try the code is inside (its observation), or else the current trace.

    The score also goes on the current span as a ``gen_ai.evaluation.result``
    event, which CloudWatch gets.

    Args:
        client: Langfuse client.
        **score: ``create_score``'s arguments (``name``, ``value``, ``data_type``).
    """
    step = otel.current_step()
    if step is not None:
        trace_id, observation_id = otel.ids(step)
        client.create_score(trace_id=trace_id, observation_id=observation_id, **score)
    else:
        client.score_current_trace(**score)
    otel.record_score(score["name"], score["value"])


def _trace_root(root_span: Any, *, input: dict[str, Any], output: Any) -> None:
    """Update the root span with trace input/output, when one exists.

    Shared preamble for every ``*_score_summary`` function below; callers
    check ``client is None`` themselves first, since that check also gates
    whether the rest of the function's scoring calls run.

    Args:
        root_span: The ``run:{component}:{run_id}`` root span, or ``None``.
        input: Trace input payload.
        output: Trace output payload (the component summary).
    """
    if root_span is not None:
        root_span.update(input=input, output=output)
        # The v3 server reads trace-level I/O from separate attributes, which
        # only ``set_trace_io`` writes; v4 derives them from the root observation,
        # which the ``update`` above already covers. ``set_trace_io`` is
        # deprecated for that reason and can go once the server runs v4.
        set_trace_io = getattr(root_span, "set_trace_io", None)
        if set_trace_io is not None:
            set_trace_io(input=input, output=output)


def score_summary(
    client: Langfuse | None,
    summary: dict[str, Any],
    *,
    intent: str | None = None,
    root_span: Any = None,
) -> None:
    """Attach summary scores and trace-level I/O to the current Langfuse trace.

    Trace input/output derive from the root observation, making the run legible
    from the trace *list* view; the full per-call payloads stay on the nested
    observations.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        summary: Characterise landscape summary — becomes the trace output.
        intent: Evidence-scope intent — becomes the trace input.
        root_span: The ``run:{component}:{run_id}`` root span yielded by
            ``component_span``.
    """
    if client is None:
        return
    _trace_root(root_span, input={"component": "characterise", "intent": intent}, output=summary)
    score_trace(
        client,
        name="unclustered_share",
        value=float(summary["unclustered"]["share"]),
        data_type="NUMERIC",
    )
    score_trace(
        client,
        name="grouping_repair_taken",
        value=1.0 if "repair_path_taken" in summary.get("flags", []) else 0.0,
        data_type="NUMERIC",
    )


def extraction_score_summary(
    client: Langfuse | None,
    summary: dict[str, Any],
    *,
    root_span: Any = None,
) -> None:
    """Attach the extract run's grounding scores to the current Langfuse trace.

    Follows the ``score_summary`` pattern, so extraction quality is
    measurable from the first live run.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        summary: Extract component summary payload — becomes the trace output.
        root_span: The ``run:{component}:{run_id}`` root span yielded by
            ``component_span``.
    """
    if client is None:
        return
    _trace_root(
        root_span,
        input={"component": "extract", "selection_run_id": summary["selection_run_id"]},
        output=summary,
    )
    counts = summary["counts"]
    profiles = counts["profiles"]
    iof_counts = profiles.get(IOF_PROFILE_ID, {})
    iof_findings = iof_counts.get("findings")
    findings = iof_findings if isinstance(iof_findings, dict) else {}
    total = findings.get("total", 0)
    if total > 0:
        score_trace(
            client,
            name="quote_verified_share",
            value=1.0 - findings.get("quote_unverified", 0) / total,
            data_type="NUMERIC",
        )
    selected = counts.get("selected", 0)
    if selected > 0 and iof_counts:
        score_trace(
            client,
            name="no_findings_share",
            value=iof_counts.get("no_findings", 0) / selected,
            data_type="NUMERIC",
        )
    failure_count = sum(
        block.get("failed", 0) for block in profiles.values() if isinstance(block, dict)
    )
    score_trace(
        client,
        name="extraction_failure_count",
        value=float(failure_count),
        data_type="NUMERIC",
    )
    score_trace(
        client,
        name="dedup_collapsed_count",
        value=float(findings.get("dedup_collapsed", 0)),
        data_type="NUMERIC",
    )
    icf_block = profiles.get(ICF_PROFILE_ID)
    icf_counts = icf_block if isinstance(icf_block, dict) else {}
    icf_findings = icf_counts.get("findings")
    if isinstance(icf_findings, dict):
        score_trace(
            client,
            name="icf_findings_total",
            value=float(icf_findings.get("total", 0)),
            data_type="NUMERIC",
        )


def grouping_score_summary(
    client: Langfuse | None,
    summary: dict[str, Any],
    *,
    root_span: Any = None,
) -> None:
    """Attach the group run's partition scores to the current Langfuse trace.

    The 009 ``score_summary`` pattern, mirroring ``extraction_score_summary``.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        summary: Group component summary payload — becomes the trace output.
        root_span: The ``run:{component}:{run_id}`` root span yielded by
            ``component_span``.
    """
    if client is None:
        return
    _trace_root(
        root_span,
        input={"component": "group", "facets": summary.get("facets", [])},
        output=summary,
    )
    # Reaching component.completed means the partition validated; a failed
    # partition raises before this point, so 0.0 is unreachable here.
    score_trace(
        client,
        name="partition_valid",
        value=1.0,
        data_type="NUMERIC",
    )
    counts = summary.get("counts", {})
    if isinstance(counts, dict):
        finding_counts = [
            value
            for value in counts.values()
            if isinstance(value, dict) and "eligible_base" in value
        ]
        findings_total = sum(int(value.get("eligible_base", 0)) for value in finding_counts)
        ungrouped = sum(int(value.get("ungrouped", 0)) for value in finding_counts)
        no_value = sum(int(value.get("no_value", 0)) for value in finding_counts)
        group_count = sum(int(value.get("groups", 0)) for value in finding_counts)
    else:
        findings_total = 0
        ungrouped = 0
        no_value = 0
        group_count = 0
    if findings_total > 0:
        score_trace(
            client,
            name="ungrouped_share",
            value=ungrouped / findings_total,
            data_type="NUMERIC",
        )
        score_trace(
            client,
            name="no_value_share",
            value=no_value / findings_total,
            data_type="NUMERIC",
        )
    else:
        score_trace(
            client,
            name="ungrouped_share",
            value=0.0,
            data_type="NUMERIC",
        )
        score_trace(
            client,
            name="no_value_share",
            value=0.0,
            data_type="NUMERIC",
        )
    score_trace(
        client,
        name="group_count",
        value=float(group_count),
        data_type="NUMERIC",
    )


def synthesis_score_summary(
    client: Langfuse | None,
    summary: dict[str, Any],
    *,
    root_span: Any = None,
) -> None:
    """Attach the synthesise run's claim/citation scores to the current Langfuse trace.

    The 009 ``score_summary`` pattern, mirroring ``grouping_score_summary``.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        summary: Synthesise component summary payload — becomes the trace output.
        root_span: The ``run:{component}:{run_id}`` root span yielded by
            ``component_span``.
    """
    if client is None:
        return
    _trace_root(
        root_span,
        input={"component": "synthesise", "artefact_id": summary["artefact_id"]},
        output=summary,
    )
    counts = summary["counts"]
    claims_total = sum(counts["claims_total"].values())
    unsupported = counts["claims_by_verdict_lane"].get("unsupported_mis_cited", 0)
    if claims_total > 0:
        score_trace(
            client,
            name="claims_valid_share",
            value=(claims_total - unsupported) / claims_total,
            data_type="NUMERIC",
        )
        score_trace(
            client,
            name="unsupported_share",
            value=unsupported / claims_total,
            data_type="NUMERIC",
        )
    else:
        score_trace(
            client,
            name="claims_valid_share",
            value=0.0,
            data_type="NUMERIC",
        )
        score_trace(
            client,
            name="unsupported_share",
            value=0.0,
            data_type="NUMERIC",
        )
    # Per-anchor counts on both sides — citations_verified (citation rows)
    # and citations_unverified (flagged claims) count different units and
    # cannot form an honest ratio.
    anchors_verified = counts.get("anchors_verified", 0)
    anchors_unverified = counts.get("anchors_unverified", 0)
    anchors_seen = anchors_verified + anchors_unverified
    if anchors_seen > 0:
        score_trace(
            client,
            name="citation_verified_share",
            value=anchors_verified / anchors_seen,
            data_type="NUMERIC",
        )
    else:
        score_trace(
            client,
            name="citation_verified_share",
            value=0.0,
            data_type="NUMERIC",
        )
    chunk_claims_total = counts["claims_total"].get("chunk", 0)
    chunk_claims_rejected = counts["chunk_claims_rejected"]
    chunk_denominator = chunk_claims_total + chunk_claims_rejected
    if chunk_denominator > 0:
        score_trace(
            client,
            name="chunk_rejection_share",
            value=chunk_claims_rejected / chunk_denominator,
            data_type="NUMERIC",
        )
    else:
        score_trace(
            client,
            name="chunk_rejection_share",
            value=0.0,
            data_type="NUMERIC",
        )


def screening_score_summary(
    client: Langfuse | None,
    summary: dict[str, Any],
    *,
    root_span: Any = None,
) -> None:
    """Attach the screen run's consensus/demotion scores to the current Langfuse trace.

    The 009 ``score_summary`` pattern, mirroring ``grouping_score_summary``.
    ``summary`` may be a stage-1 (envelope) or stage-2 (full-text)
    screen component summary; the stage-specific scores are only emitted when
    the corresponding keys are present.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        summary: Screen component summary payload — becomes the trace output.
        root_span: The ``run:{component}:{run_id}`` root span yielded by
            ``component_span``.
    """
    if client is None:
        return
    _trace_root(root_span, input={"component": "screen"}, output=summary)
    score_trace(
        client,
        name="screen_failure_count",
        value=float(summary.get("failed", 0)),
        data_type="NUMERIC",
    )
    if "relevant" in summary and "not_relevant" in summary:
        decided = summary["relevant"] + summary["not_relevant"]
        if decided > 0:
            score_trace(
                client,
                name="second_call_kept_count",
                value=float(summary.get("second_call_kept", 0)),
                data_type="NUMERIC",
            )
    if "stage2_screened" in summary:
        stage2_screened = summary["stage2_screened"]
        demoted_share = summary.get("demoted", 0) / stage2_screened if stage2_screened > 0 else 0.0
        score_trace(
            client,
            name="stage2_demoted_share",
            value=demoted_share,
            data_type="NUMERIC",
        )
        score_trace(
            client,
            name="stage2_failure_count",
            value=float(summary.get("failed", 0)),
            data_type="NUMERIC",
        )


def classification_score_summary(
    client: Langfuse | None,
    summary: dict[str, Any],
    *,
    root_span: Any = None,
) -> None:
    """Attach the classify run's evidence-type scores to the current Langfuse trace.

    The 009 ``score_summary`` pattern, mirroring ``grouping_score_summary``.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        summary: Classify component summary payload — becomes the trace output.
        root_span: The ``run:{component}:{run_id}`` root span yielded by
            ``component_span``.
    """
    if client is None:
        return
    _trace_root(root_span, input={"component": "classify"}, output=summary)
    score_trace(
        client,
        name="classify_failure_count",
        value=float(summary.get("failed", 0)),
        data_type="NUMERIC",
    )
    classified = summary.get("classified", 0)
    by_type = summary.get("by_type", {})
    unknown_share = (
        by_type.get("Unknown / Insufficient information", 0) / classified if classified > 0 else 0.0
    )
    score_trace(
        client,
        name="unknown_share",
        value=unknown_share,
        data_type="NUMERIC",
    )
    score_trace(
        client,
        name="tags_rejected_count",
        value=float(summary.get("tags_rejected", 0)),
        data_type="NUMERIC",
    )


def trace_id_of(span: Any) -> str | None:
    """Return the Langfuse trace id of a span.

    Args:
        span: A span from :func:`component_span`, or ``None`` when tracing is off.

    Returns:
        The trace id, or ``None`` when there is no span.
    """
    if span is None:
        return None
    value = getattr(span, "trace_id", None)
    return str(value) if value is not None else None


def score_feedback(
    client: Langfuse | None,
    *,
    feedback_event_id: uuid.UUID,
    trace_id: str | None,
    name: str,
    value: float | str,
    comment: str | None = None,
    metadata: dict[str, Any] | None = None,
    observation_id: str | None = None,
) -> None:
    """Mirror one feedback event as a Langfuse score on a finished trace.

    Postgres is the system of record. The score is a copy for error analysis.
    The score id is the Postgres row id, so the two records reconcile, and a
    second call with the same id replaces the score. The SDK queues the write
    and logs its own failures, so this call does not block or raise.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        feedback_event_id: The ``feedback_event`` row id. Becomes the score id.
        trace_id: The trace to score, or ``None`` when the run has no stored
            trace (an old run, or a run made with tracing off). Then no score
            is written.
        name: The score name. By convention the feedback kind.
        value: A number (NUMERIC score) or a label (CATEGORICAL score).
        comment: Free text from the user, if any.
        metadata: Other fields of the event, for filters in Langfuse.
        observation_id: The step the event is about, in ``trace_id``
            (``core.feedback.step_observation``), or ``None`` for the trace.
    """
    if client is None or trace_id is None:
        return
    common: dict[str, Any] = {
        "score_id": str(feedback_event_id),
        "trace_id": trace_id,
        "name": name,
        "comment": comment,
        "metadata": {**(metadata or {}), "feedback_event_id": str(feedback_event_id)},
    }
    if observation_id is not None:
        common["observation_id"] = observation_id
    # Two calls, because the SDK types a label and a number as separate overloads.
    if isinstance(value, str):
        client.create_score(value=value, data_type="CATEGORICAL", **common)
    else:
        client.create_score(value=value, data_type="NUMERIC", **common)


def score_correction(
    client: Langfuse | None,
    *,
    score_id: uuid.UUID,
    trace_id: str | None,
    name: str,
    value: str,
    metadata: dict[str, Any],
    observation_id: str | None = None,
) -> None:
    """Write the score of one correction that a user made to a model output.

    The corrected row in Postgres is the record; the score is a copy on the
    trace of the step that wrote the corrected thing. A second call with the
    same id replaces the score. To delete it, give the same id to
    :func:`delete_feedback_score`.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        score_id: The id of the score, made from the corrected row and the name.
        trace_id: The trace to score, or ``None`` when the step has no stored
            trace. Then no score is written.
        name: The score name.
        value: The label (a CATEGORICAL score).
        metadata: Fields for filters in Langfuse. No free text.
        observation_id: The step that wrote the corrected thing, in
            ``trace_id``, or ``None`` for the trace.
    """
    if client is None or trace_id is None:
        return
    if observation_id is None:
        client.create_score(
            score_id=str(score_id),
            trace_id=trace_id,
            name=name,
            value=value,
            data_type="CATEGORICAL",
            metadata=metadata,
        )
        return
    client.create_score(
        score_id=str(score_id),
        trace_id=trace_id,
        observation_id=observation_id,
        name=name,
        value=value,
        data_type="CATEGORICAL",
        metadata=metadata,
    )


def delete_feedback_score(client: Langfuse | None, feedback_event_id: uuid.UUID) -> None:
    """Delete the mirrored score of a retracted feedback event.

    This is a direct HTTP call, not a queued write. A failure is logged and
    not raised: the retraction is already safe in Postgres.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        feedback_event_id: The ``feedback_event`` row id, which is the score id.
    """
    if client is None:
        return
    try:
        client.api.legacy.score_v1.delete(str(feedback_event_id))
    except Exception as exc:  # noqa: BLE001 - a mirror failure must not fail the request
        log.warning(
            "feedback.score_delete_failed",
            feedback_event_id=str(feedback_event_id),
            error=type(exc).__name__,
        )


def flush(client: Langfuse | None) -> None:
    """Flush pending Langfuse telemetry when tracing is enabled.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
    """
    if client is not None:
        client.flush()
