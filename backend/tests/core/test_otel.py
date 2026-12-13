"""One set of spans for Langfuse and CloudWatch: the tree, the ids, what each tool gets."""

from __future__ import annotations

import os
import signal
import threading
import time
import uuid
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from langfuse import Langfuse
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import select, update
from sqlalchemy.engine import Engine
from structlog.testing import capture_logs

from policy_atlas.api import dev_issuer
from policy_atlas.api.app import create_app
from policy_atlas.api.run_queue import execute_claim, queue_run
from policy_atlas.api.settings import Settings
from policy_atlas.core import otel, tracing
from policy_atlas.core.logging import configure_logging
from policy_atlas.core.schema import capability_run, deploy_state, worker
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.helpers import delete_task_data, now, run_queued
from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
from tests.runtime.test_steering import _insert_plan_row

PROMPT = "a question only the person asked"
ANSWER = "an answer only the model wrote"


class _Both:
    """Tracing on with both destinations, each an in-memory exporter, and a real Langfuse client."""

    def __init__(
        self, cloudwatch: SpanExporter | None = None, *, sync: bool = True, **langfuse: Any
    ) -> None:
        self.cloudwatch = InMemorySpanExporter()
        assert otel.configure(cloudwatch or self.cloudwatch, langfuse=True, sync=sync)
        self.to_langfuse = InMemorySpanExporter()
        self.client = Langfuse(**{
            "public_key": f"pk-test-{uuid.uuid4()}",
            "secret_key": "sk-test",
            "host": "http://localhost:9",
            "mask": tracing.hide_files,
            "tracer_provider": otel.provider(),
            "should_export_span": otel.to_langfuse,
            "span_exporter": self.to_langfuse,
            "flush_at": 1,
            "flush_interval": 0.05,
            **langfuse,
        })

    def langfuse_spans(self) -> tuple[ReadableSpan, ...]:
        """Langfuse's copies, after a flush of its queue."""
        self.client.flush()
        return self.to_langfuse.get_finished_spans()


@pytest.fixture
def both(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Both]:
    monkeypatch.setattr(otel, "_tracing", None)
    yield _Both()
    otel.shutdown(1.0)


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    """CloudWatch tracing only (no Langfuse keys): the load-test copy's mode."""
    monkeypatch.setattr(otel, "_tracing", None)
    exporter = InMemorySpanExporter()
    assert otel.configure(exporter, langfuse=False, sync=True)
    yield exporter
    otel.shutdown(1.0)


def _model_call(client: Any) -> str:
    def before(span: Any) -> None:
        span.update(input={"messages": [{"role": "user", "content": PROMPT}]}, model="m-1")

    def after_call(span: Any, result: str) -> None:
        span.update(
            output=result,
            usage_details={
                "prompt_tokens": 7,
                "completion_tokens": 3,
                "prompt_tokens_details": {"cached_tokens": 4},
                "completion_tokens_details": {"reasoning_tokens": 2},
            },
            metadata={"prompt_version": "v2"},
        )

    return tracing.traced_attempts(
        client, name="screen:call", step="screen", call=lambda: ANSWER,
        before=before, update=after_call,
    )


def _run_with_a_call(client: Any, run_id: uuid.UUID) -> uuid.UUID:
    step_run = uuid.uuid4()
    with (
        otel.run_span(
            capability_run_id=run_id, task_id=uuid.uuid4(), capability="evidence_search",
            start_surface="start",
        ),
        otel.step_span(step="screen", walk_id=run_id, run_id=step_run, attempt=1),
    ):
        _model_call(client)
    return step_run


def _texts(span: ReadableSpan) -> list[str]:
    return [str(value) for value in (span.attributes or {}).values()]


def _by_name(found: Sequence[ReadableSpan]) -> dict[str, ReadableSpan]:
    return {span.name: span for span in found}


def _ids(span: ReadableSpan) -> tuple[int, int, int | None]:
    return span.context.trace_id, span.context.span_id, span.parent.span_id if span.parent else None


def test_a_run_reaches_both_tools_as_one_tree_with_the_same_ids(both: _Both) -> None:
    run_id = uuid.uuid4()
    step_run = _run_with_a_call(both.client, run_id)

    cloudwatch = _by_name(both.cloudwatch.get_finished_spans())
    langfuse = _by_name(both.langfuse_spans())
    names = ["run:evidence_search", "component:screen", "screen:call"]
    assert set(names) <= set(cloudwatch) and set(names) <= set(langfuse)
    for name in names:
        assert _ids(cloudwatch[name]) == _ids(langfuse[name])
    run, step, call = (cloudwatch[name] for name in names)
    assert run.context.trace_id == run_id.int and run.parent is None
    assert step.parent is not None and step.parent.span_id == run.context.span_id
    assert format(step.context.span_id, "016x") == otel.step_span_id(step_run)
    assert call.parent is not None and call.parent.span_id == step.context.span_id
    assert all(
        (span.attributes or {}).get("policy_atlas.top_run_id") == str(run_id)
        for span in (run, step, call)
    )


def test_cloudwatch_gets_the_convention_and_no_text_while_langfuse_keeps_its_text(
    both: _Both,
) -> None:
    _run_with_a_call(both.client, uuid.uuid4())

    call = _by_name(both.cloudwatch.get_finished_spans())["screen:call"]
    assert call.kind.name == "CLIENT"
    attributes = call.attributes or {}
    assert attributes["gen_ai.operation.name"] == "chat"
    assert attributes["gen_ai.provider.name"] in {"aws.bedrock", "openai"}
    assert attributes["gen_ai.request.model"] == "m-1"
    assert attributes["gen_ai.usage.input_tokens"] == 7
    assert attributes["gen_ai.usage.output_tokens"] == 3
    assert attributes["gen_ai.usage.cache_read.input_tokens"] == 4
    assert attributes["gen_ai.usage.reasoning.output_tokens"] == 2
    assert attributes["policy_atlas.prompt_version"] == "v2"
    assert attributes["policy_atlas.step"] == "screen"
    assert len(str(attributes["policy_atlas.logical_call_id"])) == 12
    assert not any(
        PROMPT in text or ANSWER in text
        for span in both.cloudwatch.get_finished_spans()
        for text in _texts(span)
    )
    langfuse_call = _by_name(both.langfuse_spans())["screen:call"]
    assert PROMPT in " ".join(_texts(langfuse_call)) and ANSWER in " ".join(_texts(langfuse_call))


def test_with_model_io_on_cloudwatch_gets_the_text_on_the_model_call_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRACE_MODEL_IO", "1")
    monkeypatch.setattr(otel, "_tracing", None)
    tools = _Both()
    try:
        _run_with_a_call(tools.client, uuid.uuid4())
    finally:
        otel.shutdown(1.0)

    named = _by_name(tools.cloudwatch.get_finished_spans())
    call_texts = " ".join(_texts(named["screen:call"]))
    assert PROMPT in call_texts and ANSWER in call_texts
    for name in ("run:evidence_search", "component:screen"):
        assert not any(PROMPT in text or ANSWER in text for text in _texts(named[name]))


def test_a_failed_model_call_keeps_its_error_class_and_no_message_on_cloudwatch(
    both: _Both,
) -> None:
    def fail() -> str:
        raise ValueError(PROMPT)

    with pytest.raises(ValueError):
        tracing.traced_attempts(both.client, name="screen:call", step="screen", call=fail)

    (call,) = both.cloudwatch.get_finished_spans()
    assert call.status.status_code.name == "ERROR"
    assert call.attributes is not None and call.attributes["error.type"] == "ValueError"
    assert not call.events
    assert not any(PROMPT in text for text in [*_texts(call), str(call.status.description)])


def test_one_call_id_is_shared_by_the_attempts_of_a_call(both: _Both) -> None:
    from tests.core.test_traced_attempts import _timeout

    errors = [_timeout()]

    def call() -> str:
        if errors:
            raise errors.pop()
        return ANSWER

    tracing.traced_attempts(
        both.client, name="screen:call", step="screen", call=call, sleep=lambda _s: None
    )

    first, second = both.cloudwatch.get_finished_spans()
    assert first.attributes is not None and second.attributes is not None
    assert first.attributes["policy_atlas.attempt"] == 1
    assert second.attributes["policy_atlas.attempt"] == 2
    assert first.attributes["policy_atlas.logical_call_id"] == (
        second.attributes["policy_atlas.logical_call_id"]
    )


def test_a_child_walk_is_its_own_trace_linked_to_its_parent_with_the_top_run_id(
    both: _Both,
) -> None:
    parent, child = uuid.uuid4(), uuid.uuid4()
    task_id = uuid.uuid4()

    def run_child() -> None:
        with otel.child_walk_span(
            capability_run_id=child, parent_capability_run_id=parent, task_id=task_id,
            capability="evidence_search",
        ), otel.step_span(step="acquire", walk_id=child, run_id=uuid.uuid4()):
            pass

    with (
        otel.run_span(
            capability_run_id=parent, task_id=task_id, capability="options_scoping",
            start_surface="start",
        ),
        otel.step_span(step="option_search", walk_id=parent, run_id=uuid.uuid4()),
        ThreadPoolExecutor(1) as pool,
    ):
        tracing.submit_with_context(pool, run_child).result()

    found = both.cloudwatch.get_finished_spans()
    child_root = next(
        s for s in found if s.parent is None and s.context.trace_id == child.int
    )
    parent_step = _by_name(found)["component:option_search"]
    assert child_root.name == "run:evidence_search"
    (link,) = child_root.links
    assert link.context.span_id == parent_step.context.span_id
    assert link.context.trace_id == parent.int
    child_step = _by_name(found)["component:acquire"]
    assert child_step.context.trace_id == child.int
    assert {
        (span.attributes or {}).get("policy_atlas.top_run_id") for span in found
    } == {str(parent)}
    assert {s.name for s in both.langfuse_spans()} >= {"run:evidence_search", "component:acquire"}


def test_a_resumed_run_on_a_second_worker_continues_the_same_trace(both: _Both) -> None:
    run_id = uuid.uuid4()
    for _claim in range(2):  # the first worker's claim, then another worker's resume
        _run_with_a_call(both.client, run_id)

    roots = [s for s in both.cloudwatch.get_finished_spans() if s.parent is None]
    assert len(roots) == 2
    assert {s.context.trace_id for s in both.cloudwatch.get_finished_spans()} == {run_id.int}
    assert {s.context.trace_id for s in both.langfuse_spans()} == {run_id.int}


@pytest.mark.slow
def test_a_queued_run_is_one_trace_whose_root_is_the_run_and_whose_children_are_its_steps(
    engine: Engine, spans: InMemorySpanExporter
) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.status.in_(("queued", "running")))
            .values(status="interrupted", ended_at=now())
        )
        conn.execute(worker.delete())
        conn.execute(deploy_state.delete())
    task_id, scope_id = _seed_task(engine)
    plan_id = _insert_plan_row(
        engine,
        task_id=task_id,
        scope_id=scope_id,
        plan=_base_plan(steering_mode="unattended", steer_point_defaults=[]),
    )
    walker = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=2),
        execute=lambda w, c: execute_claim(w, c, backends=_runner_backends(), run_resume=False),
        heartbeat_engine=engine,
    )
    walker.register()
    try:
        with engine.begin() as conn:
            run_id = queue_run(
                conn,
                task_id=task_id,
                evidence_scope_id=scope_id,
                plan_row={"plan_id": plan_id, "version": 1},
                started_by="user-1",
                start_surface="start",
            )
        run_queued(walker, task_id)
    finally:
        walker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)

    finished = spans.get_finished_spans()
    (root,) = [span for span in finished if span.parent is None]
    assert root.name == "run:evidence_search"
    assert root.context.trace_id == run_id.int
    assert root.attributes is not None
    assert root.attributes["session.id"] == str(task_id)
    assert root.attributes["user.id"] == "user-1"
    steps = [span for span in finished if span.name.startswith("component:")]
    assert len(steps) >= 2
    assert all(step.parent is not None and step.parent.span_id == root.context.span_id
               for step in steps)
    assert {span.context.trace_id for span in finished} == {run_id.int}


def test_the_request_that_queues_a_run_and_the_run_point_at_each_other(
    engine: Engine, spans: InMemorySpanExporter
) -> None:
    task_id, scope_id = _seed_task(engine)
    plan_id = _insert_plan_row(
        engine,
        task_id=task_id,
        scope_id=scope_id,
        plan=_base_plan(steering_mode="unattended", steer_point_defaults=[]),
    )
    try:
        with (
            otel._open("HTTP POST /start", {}, request=True, root=True) as request,
            engine.begin() as conn,
        ):
            run_id = queue_run(
                conn,
                task_id=task_id,
                evidence_scope_id=scope_id,
                plan_row={"plan_id": plan_id, "version": 1},
                started_by="user-1",
                start_surface="start",
            )
        with engine.connect() as conn:
            payload = conn.execute(
                select(capability_run.c.queue_payload).where(
                    capability_run.c.capability_run_id == run_id
                )
            ).scalar_one()
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
    with otel.run_span(
        capability_run_id=run_id,
        task_id=task_id,
        capability="evidence_search",
        start_surface="start",
        link=payload.get(otel.LINK_KEY),
    ):
        pass

    named = _by_name(spans.get_finished_spans())
    assert request is not None
    assert named["HTTP POST /start"].attributes == {
        "policy_atlas.queued_run_trace_id": otel.run_trace_id(run_id)
    }
    (link,) = named["run:evidence_search"].links
    assert link.context.trace_id == request.get_span_context().trace_id
    assert link.context.span_id == request.get_span_context().span_id


def test_a_request_span_reaches_cloudwatch_and_not_langfuse(both: _Both) -> None:
    from fastapi import FastAPI

    app = FastAPI()

    @app.get("/things/{thing_id}")
    def thing(thing_id: str) -> dict[str, str]:
        _model_call(both.client)
        return {"id": thing_id}

    app.add_middleware(otel.RequestSpans)
    assert TestClient(app).get("/things/7?token=secret").status_code == 200

    cloudwatch = _by_name(both.cloudwatch.get_finished_spans())
    request = cloudwatch["HTTP GET /things/{thing_id}"]
    assert request.attributes is not None
    assert request.attributes["http.response.status_code"] == 200
    assert not any("secret" in text for text in _texts(request))
    assert [span.name for span in both.langfuse_spans()] == ["screen:call"]


def test_a_task_agent_turn_and_a_chat_turn_are_each_one_trace(both: _Both) -> None:
    task_id = uuid.uuid4()

    def task_agent_turn() -> None:
        with otel.turn_span("turn:task_agent", {"policy_atlas.task_id": str(task_id)}):
            _model_call(both.client)
            # The streamed turn opens its generation directly.
            with tracing._observation(
                both.client, name="task_agent:turn", as_type="generation"
            ) as generation:
                generation.update(model="m-1")

    def chat_turn() -> None:
        with tracing.component_span(
            both.client, run_id=uuid.uuid4(), task_id=task_id, component="chat",
            session_id=uuid.uuid4(),
        ) as root:
            assert root is not None
            _model_call(both.client)

    for turn in (task_agent_turn, chat_turn):
        thread = threading.Thread(target=turn)  # a fresh context, as the job threads have
        thread.start()
        thread.join()

    found = both.langfuse_spans()
    for root_name, calls in (
        ("turn:task_agent", {"screen:call", "task_agent:turn"}),
        ("run:chat", {"screen:call"}),
    ):
        (root,) = [span for span in found if span.name == root_name]
        assert root.parent is None
        under = {
            span.name
            for span in found
            if span.context.trace_id == root.context.trace_id and span is not root
        }
        assert under == calls


def test_a_score_inside_a_step_goes_on_the_step_in_both_tools(both: _Both) -> None:
    sent: list[dict[str, Any]] = []
    client = SimpleNamespace(create_score=lambda **score: sent.append(score))
    step_run = uuid.uuid4()
    run_id = uuid.uuid4()
    with (
        otel.run_span(
            capability_run_id=run_id, task_id=uuid.uuid4(), capability="evidence_search",
            start_surface=None,
        ),
        otel.step_span(step="screen", walk_id=run_id, run_id=step_run),
    ):
        tracing.score_trace(cast(Any, client), name="screen_rep_valid", value=1.0,
                            data_type="NUMERIC")

    assert sent == [{
        "trace_id": otel.run_trace_id(run_id),
        "observation_id": otel.step_span_id(step_run),
        "name": "screen_rep_valid",
        "value": 1.0,
        "data_type": "NUMERIC",
    }]
    step = _by_name(both.cloudwatch.get_finished_spans())["component:screen"]
    (event,) = step.events
    assert event.name == "gen_ai.evaluation.result"
    assert event.attributes == {
        "gen_ai.evaluation.name": "screen_rep_valid",
        "gen_ai.evaluation.score.value": 1.0,
    }


def test_the_langfuse_session_and_user_are_on_the_current_span(spans: InMemorySpanExporter) -> None:
    conversation = uuid.uuid4()
    with (
        otel.turn_span("run:chat"),
        tracing.trace_scope(session_id=conversation, user_id="sub-opaque-2"),
    ):
        pass

    (span,) = spans.get_finished_spans()
    assert span.attributes is not None
    assert span.attributes["session.id"] == str(conversation)
    assert span.attributes["user.id"] == "sub-opaque-2"


def test_with_cloudwatch_only_a_model_call_is_still_a_client_span(
    spans: InMemorySpanExporter,
) -> None:
    with tracing.trace_scope(user_id="sub-opaque-1"):
        assert _model_call(None) == ANSWER

    (call,) = spans.get_finished_spans()
    assert call.name == "screen:call" and call.kind.name == "CLIENT"
    assert call.attributes is not None
    assert call.attributes["gen_ai.operation.name"] == "chat"
    assert call.attributes["user.id"] == "sub-opaque-1"


def test_with_langfuse_only_nothing_goes_to_cloudwatch_and_no_request_span_is_made(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(otel, "_tracing", None)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert otel.configure(langfuse=True)
    try:
        assert otel.provider() is not None
        assert not otel.sends_to_cloudwatch()
    finally:
        otel.shutdown(1.0)


def test_with_both_off_nothing_is_installed_and_the_call_runs_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(otel, "_tracing", None)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)

    assert not otel.configure()
    assert otel.provider() is None
    assert _model_call(None) == ANSWER
    with otel.turn_span("run:chat") as span:
        assert span is None
        assert otel.trace_id() is None


class _Raising(SpanExporter):
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        raise RuntimeError("the agent is down")

    def shutdown(self) -> None:
        pass


class _Hanging(SpanExporter):
    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        time.sleep(self.seconds)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass


@pytest.mark.slow
def test_a_cloudwatch_agent_that_hangs_at_the_stop_costs_langfuse_no_span_and_no_score(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(otel, "_tracing", None)
    # Spans leave only at the stop; Langfuse's score queue keeps its own 1 s cycle.
    monkeypatch.setenv("OTEL_BSP_SCHEDULE_DELAY", "600000")
    monkeypatch.setenv("LANGFUSE_FLUSH_INTERVAL", "600")
    sent: list[str] = []

    def ingest(request: httpx.Request) -> httpx.Response:
        body = request.read()
        if request.headers.get("content-encoding") == "gzip":
            body = __import__("gzip").decompress(body)
        sent.append(body.decode(errors="replace"))
        return httpx.Response(207, json={"successes": [], "errors": []})

    tools = _Both(
        _Hanging(30.0), sync=False, flush_at=1_000, flush_interval=None,
        httpx_client=httpx.Client(transport=httpx.MockTransport(ingest)),
    )
    run_id = uuid.uuid4()
    with otel.run_span(
        capability_run_id=run_id, task_id=uuid.uuid4(), capability="evidence_search",
        start_surface=None,
    ):
        for _ in range(20):
            _model_call(tools.client)
    tools.client.create_score(
        trace_id=otel.run_trace_id(run_id), name="final_score", value=1.0, data_type="NUMERIC"
    )

    started = time.monotonic()
    otel.stop(tools.client.shutdown)

    assert time.monotonic() - started < otel.SHUTDOWN_FLUSH_S + 3 * otel.STOP_S + 1
    names = [span.name for span in tools.to_langfuse.get_finished_spans()]
    assert names.count("screen:call") == 20 and "run:evidence_search" in names
    assert any("final_score" in body for body in sent)


def test_a_cloudwatch_exporter_that_raises_fails_no_model_call_and_langfuse_still_gets_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(otel, "_tracing", None)
    tools = _Both(cloudwatch=_Raising())
    try:
        assert _model_call(tools.client) == ANSWER
        assert [span.name for span in tools.langfuse_spans()] == ["screen:call"]
    finally:
        otel.shutdown(1.0)


def test_a_hanging_exporter_slows_no_model_call_and_the_stop_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(otel, "_tracing", None)
    assert otel.configure(_Hanging(30.0), langfuse=False)  # batched, as deployed
    started = time.monotonic()
    for _ in range(3):
        assert _model_call(None) == ANSWER
    assert time.monotonic() - started < 1.0

    started = time.monotonic()
    otel.flush(0.3)
    otel.shutdown(0.3)
    assert time.monotonic() - started < 1.5


def test_both_tools_get_the_environment_and_the_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGFUSE_TRACING_ENVIRONMENT", "staging")
    monkeypatch.setenv("LANGFUSE_RELEASE", "lf-7")
    monkeypatch.setenv("RELEASE", "41")
    monkeypatch.delenv("OTEL_RESOURCE_ATTRIBUTES", raising=False)
    monkeypatch.setattr(otel, "_tracing", None)
    tools = _Both()
    try:
        _run_with_a_call(tools.client, uuid.uuid4())
        spans = [*tools.cloudwatch.get_finished_spans(), *tools.langfuse_spans()]
    finally:
        otel.shutdown(1.0)

    for span in spans:
        attributes = span.resource.attributes
        assert attributes["langfuse.environment"] == "staging"
        assert attributes["langfuse.release"] == "lf-7"
        assert attributes["deployment.environment.name"] == "staging"
        assert attributes["service.version"] == "41"


def test_nothing_is_written_on_an_ended_span_and_the_ids_reach_the_live_one(
    spans: InMemorySpanExporter, caplog: pytest.LogCaptureFixture
) -> None:
    with otel._open("HTTP POST /jobs", {}, request=True, root=True):
        context = __import__("contextvars").copy_context()  # a job's copy of the request

    task_id = uuid.uuid4()

    def job() -> dict[str, str] | None:
        with tracing.trace_scope(session_id=task_id, user_id="sub-9"):
            link = otel.link_to_current(uuid.uuid4())
            otel.record_score("late", 1.0)
            with otel.turn_span("turn:task_agent"):
                pass
            return link

    assert context.run(job) is None
    assert "ended span" not in caplog.text
    request, turn = sorted(spans.get_finished_spans(), key=lambda span: span.name)
    assert "session.id" not in (request.attributes or {})
    assert (turn.attributes or {})["session.id"] == str(task_id)
    assert (turn.attributes or {})["user.id"] == "sub-9"
    assert turn.parent is None


def test_a_root_span_carries_the_trace_input_and_output(both: _Both) -> None:
    run_id = uuid.uuid4()
    with (
        otel.run_span(
            capability_run_id=run_id, task_id=uuid.uuid4(), capability="evidence_search",
            start_surface=None,
        ),
        otel.step_span(step="classify", walk_id=run_id, run_id=uuid.uuid4()),
        tracing.component_span(
            None, run_id=uuid.uuid4(), task_id=uuid.uuid4(), component="classify"
        ) as step,
    ):
        assert step is not None
        tracing.classification_score_summary(
            cast(Any, SimpleNamespace(score_current_trace=lambda **_: None,
                                      create_score=lambda **_: None)),
            {"classified": 2, "unknown_share": 0.0, "tags_rejected": 0},
            root_span=step,
        )
    with tracing.component_span(None, run_id=uuid.uuid4(), task_id=uuid.uuid4(),
                                component="chat") as chat:
        assert chat is not None
        chat.update(input={"question": PROMPT}, output={"answer": ANSWER})

    named = _by_name(both.langfuse_spans())
    run_attributes = named["run:evidence_search"].attributes or {}
    assert "classified" in str(run_attributes["langfuse.trace.output"])
    chat_attributes = named["run:chat"].attributes or {}
    assert PROMPT in str(chat_attributes["langfuse.trace.input"])
    assert ANSWER in str(chat_attributes["langfuse.trace.output"])
    cloudwatch_chat = _by_name(both.cloudwatch.get_finished_spans())["run:chat"]
    assert not any(PROMPT in text or ANSWER in text for text in _texts(cloudwatch_chat))


def test_configure_after_the_stop_makes_no_new_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(otel, "_tracing", None)
    monkeypatch.setattr(otel, "_stopped", False)  # a fresh process
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-late")
    assert otel.configure()
    otel.shutdown(0.5)

    assert not otel.configure()  # a detached thread asking for Langfuse after the stop
    assert otel.provider() is None


def test_a_child_walk_does_not_inherit_its_parents_step(both: _Both) -> None:
    sent: list[dict[str, Any]] = []
    client = SimpleNamespace(
        create_score=lambda **score: sent.append(score),
        score_current_trace=lambda **score: sent.append({"trace_level": True, **score}),
    )
    parent, child = uuid.uuid4(), uuid.uuid4()
    with (
        otel.run_span(capability_run_id=parent, task_id=uuid.uuid4(), capability="x",
                      start_surface=None),
        otel.step_span(step="option_search", walk_id=parent, run_id=uuid.uuid4()),
        otel.child_walk_span(capability_run_id=child, parent_capability_run_id=parent,
                             task_id=uuid.uuid4(), capability="evidence_search"),
    ):
        assert otel.current_step() is None
        tracing.score_trace(cast(Any, client), name="early", value=1.0, data_type="NUMERIC")

    assert sent == [{"trace_level": True, "name": "early", "value": 1.0, "data_type": "NUMERIC"}]


def test_a_resumed_claim_marks_its_root(spans: InMemorySpanExporter) -> None:
    run_id = uuid.uuid4()
    for fence, resumed in ((1, False), (2, True)):
        with otel.run_span(capability_run_id=run_id, task_id=uuid.uuid4(), capability="x",
                           start_surface=None, fence=fence, resumed=resumed):
            pass

    first, second = spans.get_finished_spans()
    assert (first.attributes or {})["policy_atlas.resumed"] is False
    assert (second.attributes or {})["policy_atlas.resumed"] is True
    assert (second.attributes or {})["policy_atlas.fence"] == 2


def test_one_span_that_cannot_be_copied_costs_cloudwatch_only_that_span() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    made = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(made))
    tracer = provider.get_tracer("t")
    with tracer.start_as_current_span("bad") as bad:
        bad.set_attribute("langfuse.observation.usage_details", "{not json")
    with tracer.start_as_current_span("good") as good:
        good.set_attribute("gen_ai.prompt", PROMPT)  # a text attribute outside the allow-list
        good.set_attribute("gen_ai.system_instructions", PROMPT)

    copy = otel.CloudWatchCopy(exporter, model_io=False)
    assert copy.export(made.get_finished_spans()) == SpanExportResult.SUCCESS

    (kept,) = exporter.get_finished_spans()
    assert kept.name == "good"
    assert not any(PROMPT in text for text in _texts(kept))


def test_a_log_line_inside_a_span_carries_its_trace_and_span_ids(
    spans: InMemorySpanExporter,
) -> None:
    configure_logging()
    run_id = uuid.uuid4()
    with capture_logs(processors=[otel.add_trace_id]) as logs:
        with otel.run_span(
            capability_run_id=run_id, task_id=uuid.uuid4(), capability="x", start_surface=None
        ):
            tracing.log.info("inside")
        tracing.log.info("outside")

    inside, outside = logs
    (root,) = spans.get_finished_spans()
    assert inside["trace_id"] == run_id.hex
    assert inside["span_id"] == format(root.context.span_id, "016x")
    assert "trace_id" not in outside and "span_id" not in outside


def test_a_request_yields_request_error_and_duration_metrics_from_its_span(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI, Response
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    monkeypatch.setattr(otel, "_tracing", None)
    reader = InMemoryMetricReader()
    assert otel.configure(InMemorySpanExporter(), reader, langfuse=False, sync=True)
    app = FastAPI()

    @app.get("/boom")
    def boom() -> Response:
        return Response(status_code=503)

    app.add_middleware(otel.RequestSpans)
    assert TestClient(app).get("/boom").status_code == 503

    data = reader.get_metrics_data()
    assert data is not None
    points = {
        metric.name: point
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        for point in metric.data.data_points
    }
    calls = points["traces.span.metrics.calls"].attributes
    assert calls is not None
    assert calls["span.name"] == "HTTP GET /boom"
    assert calls["span.kind"] == "SERVER"
    assert calls["status.code"] == "ERROR"
    assert calls["error.type"] == "503"
    assert "traces.span.metrics.duration" in points
    otel.shutdown(1.0)


@pytest.fixture
def batched(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[InMemorySpanExporter, list[float]]]:
    """Tracing whose spans leave only on a flush, and a record of each shutdown call."""
    monkeypatch.setattr(otel, "_tracing", None)
    monkeypatch.setenv("OTEL_BSP_SCHEDULE_DELAY", "600000")
    exporter = InMemorySpanExporter()
    assert otel.configure(exporter, langfuse=False)
    calls: list[float] = []
    real_shutdown = otel.shutdown

    def counted(timeout_s: float) -> None:
        calls.append(timeout_s)
        real_shutdown(timeout_s)

    monkeypatch.setattr(otel, "shutdown", counted)
    yield exporter, calls


def test_the_api_flushes_its_traces_once_when_it_stops(
    tmp_path: Path, engine: Engine, batched: tuple[InMemorySpanExporter, list[float]]
) -> None:
    del engine
    exporter, calls = batched
    settings = Settings(
        "http://dev-issuer.local",
        "otel-shutdown-test",
        None,
        dev_issuer.init(tmp_path / "issuer"),
        "http://localhost:5173",
        os.environ["DATABASE_URL"],
    )
    with TestClient(create_app(settings=settings)) as client:
        assert client.get("/healthz").status_code == 200
        assert exporter.get_finished_spans() == ()

    assert calls == [otel.STOP_S]
    assert [span.name for span in exporter.get_finished_spans()] == ["HTTP GET /healthz"]


def test_the_worker_flushes_its_traces_once_after_its_runs_stop(
    monkeypatch: pytest.MonkeyPatch, batched: tuple[InMemorySpanExporter, list[float]]
) -> None:
    from policy_atlas import worker as worker_main
    from policy_atlas.runtime import process

    exporter, calls = batched
    handlers: dict[int, Any] = {}

    class _Worker:
        worker_id = uuid.uuid4()

        def register(self) -> None:
            pass

        def start(self) -> None:
            handlers[signal.SIGTERM](signal.SIGTERM, None)

        def shutdown(self) -> None:
            # The last span of a run, ended as the run stops at its step end.
            with otel.run_span(
                capability_run_id=uuid.uuid4(),
                task_id=uuid.uuid4(),
                capability="evidence_search",
                start_surface="start",
            ):
                pass
            assert calls == []

    runtime = process.WalkRuntime(
        engine=cast(Any, SimpleNamespace(dispose=lambda: None)),
        backends=cast(Any, None),
        stop_refresh=threading.Event(),
    )
    monkeypatch.setattr(
        worker_main,
        "load_worker_settings",
        lambda: SimpleNamespace(
            release="r", posthog_project_token=None, posthog_host=None,
            posthog_environment="local", events_notify=False,
        ),
    )
    monkeypatch.setattr(worker_main, "configure_logging", lambda: None)
    monkeypatch.setattr(
        signal, "signal", lambda signum, handler: handlers.update({signum: handler})
    )
    monkeypatch.setattr(process, "build_runtime", lambda settings: runtime)
    monkeypatch.setattr(process, "build_worker", lambda *args, **kwargs: _Worker())
    monkeypatch.setattr(tracing, "get_langfuse", lambda: None)

    assert worker_main.main([]) == 0

    assert calls == [otel.STOP_S]
    assert [span.name for span in exporter.get_finished_spans()] == ["run:evidence_search"]
