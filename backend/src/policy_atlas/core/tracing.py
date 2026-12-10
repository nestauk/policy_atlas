"""Langfuse telemetry wrappers for live model traffic.

Telemetry is a runtime egress destination: user-operated
Langfuse instances. Traces carry full I/O payloads for eval-ready
spans, while keys remain env-only. Without both Langfuse keys this module is a
no-op, keeping the suite deterministic and egress-free and avoiding SDK auto-init.
"""

from __future__ import annotations

import contextvars
import os
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from typing import Any, Literal

import botocore.exceptions
import openai
import structlog
from langfuse import Langfuse, propagate_attributes

from policy_atlas.core import embeddings, liveness
from policy_atlas.core.embeddings import EmbeddingBackend
from policy_atlas.core.posthog_ai import context as posthog_ai_context
from policy_atlas.core.usage import UsageResult, usage_details, usage_metadata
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

#: Attempts per model call under :func:`traced_attempts`: the call and two retries
#: (one retry is too few: two consecutive stalls on one step can lose a whole run, and
#: stalls measured 4 to 6% per call on Bedrock).
#: The OpenAI clients never retry on their own (``max_retries=0``).
MODEL_CALL_ATTEMPTS = 3
#: The longest wait before the retry that a provider's ``Retry-After`` header can ask for.
RETRY_AFTER_CAP_S = 30.0
#: The wait before the retry when the provider names none.
DEFAULT_RETRY_WAIT_S = 1.0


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
    return Langfuse(host=host, mask=hide_files)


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


_RETRYABLE_BOTOCORE_CODES = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "ServiceUnavailableException",
        "ModelNotReadyException",
    }
)


def _retryable(exc: BaseException) -> bool:
    """Whether a failed model request is worth one more try.

    The same failures the OpenAI SDK would retry on its own: a
    timeout, a dropped connection, "too many requests" (429) and a server
    error (5xx). Anything else (a bad request, a refused key, an answer that
    does not parse) would fail the same way again. On the Bedrock routes the
    botocore equivalents count too: a throttle or not-ready error code, a read
    or connect timeout and an unreachable endpoint.
    """
    # The bedrock-claude backend runs botocore
    # with max_attempts=1, so its passing failures must be retried here.
    if isinstance(exc, botocore.exceptions.ClientError):
        return exc.response.get("Error", {}).get("Code") in _RETRYABLE_BOTOCORE_CODES
    if isinstance(
        exc,
        botocore.exceptions.ReadTimeoutError
        | botocore.exceptions.ConnectTimeoutError
        | botocore.exceptions.EndpointConnectionError,
    ):
        return True
    if isinstance(exc, openai.APITimeoutError | openai.APIConnectionError | openai.RateLimitError):
        return True
    return isinstance(exc, openai.APIStatusError) and exc.status_code >= 500


def _retry_wait_s(exc: BaseException) -> float:
    """Seconds to wait before the retry.

    A 429 that carries a ``Retry-After`` header (a number of seconds) is
    honoured up to :data:`RETRY_AFTER_CAP_S`; every other case waits
    :data:`DEFAULT_RETRY_WAIT_S`.
    """
    if isinstance(exc, openai.RateLimitError):
        header = exc.response.headers.get("retry-after")
        if header is not None:
            try:
                seconds = float(header)
            except ValueError:  # an HTTP date, not seconds: use the default
                return DEFAULT_RETRY_WAIT_S
            return min(max(seconds, 0.0), RETRY_AFTER_CAP_S)
    return DEFAULT_RETRY_WAIT_S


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

    In plain terms: the request is sent; if it times out or fails for a passing
    reason (see :func:`_retryable`) it is sent again after a short wait, up to
    :data:`MODEL_CALL_ATTEMPTS` attempts (three today). Every attempt opens
    its own Langfuse generation and, before
    the request goes out, stamps it with the step name, the attempt number
    (1 to :data:`MODEL_CALL_ATTEMPTS`) and a call id the attempts share. A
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
        sleep: Waits before the retry; tests pass a fake.

    Returns:
        The value returned by ``call`` on the attempt that succeeded.

    Raises:
        Exception: Whatever the last attempt raised: a failure that is not
            worth retrying is raised at once; a retryable one is raised after
            the last of the :data:`MODEL_CALL_ATTEMPTS` attempts also fails.
    """
    logical_call_id = uuid.uuid4().hex[:12]
    for attempt in range(1, MODEL_CALL_ATTEMPTS + 1):
        verb = _verb(step)
        if verb is not None:
            liveness.publish_verb(verb)
        liveness.model_call_opened()
        try:
            try:
                if client is None:
                    with _session_scope(session_id):
                        return call()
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
                        result = call()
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
            if attempt == MODEL_CALL_ATTEMPTS or not _retryable(exc):
                raise
            wait_s = _retry_wait_s(exc)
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
    raise AssertionError("unreachable: the last attempt returns or raises")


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
    with posthog_ai_context(session_id=session_id, user_id=user_id):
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


@contextmanager
def component_span(
    client: Langfuse | None,
    *,
    run_id: uuid.UUID,
    task_id: uuid.UUID,
    component: str,
    session_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> Iterator[Any]:
    """Open run and component spans when tracing is enabled.

    Args:
        client: Langfuse client, or ``None`` for no-op tracing.
        run_id: Current run id.
        task_id: Current task id.
        component: Component name.
        session_id: Optional Langfuse session id shared by the Task's traces
            (no longer the conversation id).
        conversation_id: Optional chat/task_agent conversation id recorded in
            trace metadata next to ``task_id``, so one chat is still
            filterable now that ``session_id`` groups by task.

    Yields:
        The root ``run:{component}:{run_id}`` span (trace-level input/output
        derive from the root observation in the OTel SDK; the component in the
        name makes the Langfuse trace list scannable without opening traces),
        or ``None`` when tracing is off.
    """
    if client is None:
        yield None
        return

    with (
        _session_scope(session_id),
        _observation(client, name=f"run:{component}", as_type="span") as run_span,
    ):
        metadata = {"task_id": str(task_id), "run_id": str(run_id)}
        if conversation_id is not None:
            metadata["conversation_id"] = str(conversation_id)
        run_span.update(metadata=metadata)
        with _observation(
            client,
            name=f"component:{component}",
            as_type="span",
        ) as component_observation:
            component_observation.update(metadata={"component": component})
            yield run_span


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
    client.score_current_trace(
        name="unclustered_share",
        value=float(summary["unclustered"]["share"]),
        data_type="NUMERIC",
    )
    client.score_current_trace(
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
        client.score_current_trace(
            name="quote_verified_share",
            value=1.0 - findings.get("quote_unverified", 0) / total,
            data_type="NUMERIC",
        )
    selected = counts.get("selected", 0)
    if selected > 0 and iof_counts:
        client.score_current_trace(
            name="no_findings_share",
            value=iof_counts.get("no_findings", 0) / selected,
            data_type="NUMERIC",
        )
    failure_count = sum(
        block.get("failed", 0) for block in profiles.values() if isinstance(block, dict)
    )
    client.score_current_trace(
        name="extraction_failure_count",
        value=float(failure_count),
        data_type="NUMERIC",
    )
    client.score_current_trace(
        name="dedup_collapsed_count",
        value=float(findings.get("dedup_collapsed", 0)),
        data_type="NUMERIC",
    )
    icf_block = profiles.get(ICF_PROFILE_ID)
    icf_counts = icf_block if isinstance(icf_block, dict) else {}
    icf_findings = icf_counts.get("findings")
    if isinstance(icf_findings, dict):
        client.score_current_trace(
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
    client.score_current_trace(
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
        client.score_current_trace(
            name="ungrouped_share",
            value=ungrouped / findings_total,
            data_type="NUMERIC",
        )
        client.score_current_trace(
            name="no_value_share",
            value=no_value / findings_total,
            data_type="NUMERIC",
        )
    else:
        client.score_current_trace(
            name="ungrouped_share",
            value=0.0,
            data_type="NUMERIC",
        )
        client.score_current_trace(
            name="no_value_share",
            value=0.0,
            data_type="NUMERIC",
        )
    client.score_current_trace(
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
        client.score_current_trace(
            name="claims_valid_share",
            value=(claims_total - unsupported) / claims_total,
            data_type="NUMERIC",
        )
        client.score_current_trace(
            name="unsupported_share",
            value=unsupported / claims_total,
            data_type="NUMERIC",
        )
    else:
        client.score_current_trace(
            name="claims_valid_share",
            value=0.0,
            data_type="NUMERIC",
        )
        client.score_current_trace(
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
        client.score_current_trace(
            name="citation_verified_share",
            value=anchors_verified / anchors_seen,
            data_type="NUMERIC",
        )
    else:
        client.score_current_trace(
            name="citation_verified_share",
            value=0.0,
            data_type="NUMERIC",
        )
    chunk_claims_total = counts["claims_total"].get("chunk", 0)
    chunk_claims_rejected = counts["chunk_claims_rejected"]
    chunk_denominator = chunk_claims_total + chunk_claims_rejected
    if chunk_denominator > 0:
        client.score_current_trace(
            name="chunk_rejection_share",
            value=chunk_claims_rejected / chunk_denominator,
            data_type="NUMERIC",
        )
    else:
        client.score_current_trace(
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
    client.score_current_trace(
        name="screen_failure_count",
        value=float(summary.get("failed", 0)),
        data_type="NUMERIC",
    )
    if "relevant" in summary and "not_relevant" in summary:
        decided = summary["relevant"] + summary["not_relevant"]
        if decided > 0:
            client.score_current_trace(
                name="second_call_kept_count",
                value=float(summary.get("second_call_kept", 0)),
                data_type="NUMERIC",
            )
    if "stage2_screened" in summary:
        stage2_screened = summary["stage2_screened"]
        demoted_share = summary.get("demoted", 0) / stage2_screened if stage2_screened > 0 else 0.0
        client.score_current_trace(
            name="stage2_demoted_share",
            value=demoted_share,
            data_type="NUMERIC",
        )
        client.score_current_trace(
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
    client.score_current_trace(
        name="classify_failure_count",
        value=float(summary.get("failed", 0)),
        data_type="NUMERIC",
    )
    classified = summary.get("classified", 0)
    by_type = summary.get("by_type", {})
    unknown_share = (
        by_type.get("Unknown / Insufficient information", 0) / classified if classified > 0 else 0.0
    )
    client.score_current_trace(
        name="unknown_share",
        value=unknown_share,
        data_type="NUMERIC",
    )
    client.score_current_trace(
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
    """
    if client is None or trace_id is None:
        return
    client.create_score(
        score_id=str(score_id),
        trace_id=trace_id,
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
