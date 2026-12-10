"""OpenTelemetry traces: a run's span tree, model-call spans, and where text may go."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import update
from sqlalchemy.engine import Engine
from structlog.testing import capture_logs

from policy_atlas.api.run_queue import execute_claim, queue_run
from policy_atlas.core import otel, tracing
from policy_atlas.core.logging import configure_logging
from policy_atlas.core.schema import capability_run, deploy_state, worker
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.core.test_traced_attempts import _FakeLangfuse
from tests.helpers import delete_task_data, now, run_queued
from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
from tests.runtime.test_steering import _insert_plan_row

PROMPT = "a question only the person asked"
ANSWER = "an answer only the model wrote"


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    monkeypatch.setattr(otel, "_tracing", None)
    exporter = InMemorySpanExporter()
    assert otel.configure(SimpleSpanProcessor(exporter))
    yield exporter


def _model_call(client: Any) -> str:
    def before(span: Any) -> None:
        span.update(input={"messages": [{"role": "user", "content": PROMPT}]}, model="m-1")

    def after_call(span: Any, result: str) -> None:
        span.update(
            output=result,
            usage_details={"prompt_tokens": 7, "completion_tokens": 3},
            metadata={"prompt_version": "v2"},
        )

    run_id = uuid.uuid4()
    with (
        otel.run_span(
            capability_run_id=run_id, task_id=uuid.uuid4(), capability="x", start_surface="start"
        ),
        otel.step_span(step="screen", walk_id=run_id),
    ):
        return tracing.traced_attempts(
            client, name="screen:call", step="screen", call=lambda: ANSWER,
            before=before, update=after_call,
        )


def _texts(span: ReadableSpan) -> list[str]:
    return [str(value) for value in (span.attributes or {}).values()]


def _by_name(exporter: InMemorySpanExporter) -> dict[str, ReadableSpan]:
    return {span.name: span for span in exporter.get_finished_spans()}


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
    assert root.name == "run"
    assert root.context.trace_id == run_id.int
    steps = [span for span in finished if span.name.startswith("step ")]
    assert len(steps) >= 2
    assert all(step.parent is not None and step.parent.span_id == root.context.span_id
               for step in steps)
    assert {span.context.trace_id for span in finished} == {run_id.int}


def test_a_model_call_is_a_span_under_its_step_with_tokens_but_no_text_when_model_io_is_off(
    spans: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _FakeLangfuse()

    assert _model_call(client) == ANSWER

    named = _by_name(spans)
    call = named["model.call"]
    assert call.parent is not None and call.parent.span_id == named["step screen"].context.span_id
    assert call.attributes is not None
    assert call.attributes["gen_ai.usage.input_tokens"] == 7
    assert call.attributes["gen_ai.request.model"] == "m-1"
    assert call.attributes["policy_atlas.prompt_version"] == "v2"
    assert not any(PROMPT in text or ANSWER in text for span in named.values()
                   for text in _texts(span))
    # Langfuse's generation still got the prompt and the answer.
    (generation,) = client.spans
    assert generation.field("output") == ANSWER
    assert PROMPT in str(generation.field("input"))


def test_with_model_io_on_the_text_is_on_the_model_call_span_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRACE_MODEL_IO", "1")
    monkeypatch.setattr(otel, "_tracing", None)
    exporter = InMemorySpanExporter()
    otel.configure(SimpleSpanProcessor(exporter))

    _model_call(_FakeLangfuse())

    named = _by_name(exporter)
    call_texts = " ".join(_texts(named["model.call"]))
    assert PROMPT in call_texts and ANSWER in call_texts
    for name in ("run", "step screen"):
        assert not any(PROMPT in text or ANSWER in text for text in _texts(named[name]))


def test_with_tracing_off_no_span_is_made_and_langfuse_still_gets_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(otel, "_tracing", None)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    client = _FakeLangfuse()

    assert not otel.configure()
    assert _model_call(client) == ANSWER

    (generation,) = client.spans
    assert generation.field("output") == ANSWER
    assert otel.trace_id() is None


def test_a_log_line_inside_a_span_carries_its_trace_id(spans: InMemorySpanExporter) -> None:
    configure_logging()
    run_id = uuid.uuid4()
    with capture_logs(processors=[otel.add_trace_id]) as logs:
        with otel.run_span(
            capability_run_id=run_id, task_id=uuid.uuid4(), capability="x", start_surface=None
        ):
            tracing.log.info("inside")
        tracing.log.info("outside")

    inside, outside = logs
    assert inside["trace_id"] == run_id.hex
    assert "trace_id" not in outside


def test_an_api_request_is_a_server_span_named_by_its_route_without_its_query(
    spans: InMemorySpanExporter,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()

    @app.get("/things/{thing_id}")
    def thing(thing_id: str) -> dict[str, str]:
        return {"id": thing_id}

    app.add_middleware(otel.RequestSpans)
    assert TestClient(app).get("/things/7?token=secret").status_code == 200

    (span,) = spans.get_finished_spans()
    assert span.name == "HTTP GET /things/{thing_id}"
    assert span.attributes is not None
    assert span.attributes["http.response.status_code"] == 200
    assert not any("secret" in text for text in _texts(span))
