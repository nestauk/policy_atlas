"""OpenTelemetry traces: a run's span tree, model-call spans, and where text may go."""

from __future__ import annotations

import os
import signal
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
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
    call = named["chat m-1"]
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


def test_the_model_call_span_carries_the_callers_opaque_user_id(
    spans: InMemorySpanExporter,
) -> None:
    with tracing.trace_scope(user_id="sub-opaque-1"):
        _model_call(_FakeLangfuse())

    attributes = _by_name(spans)["chat m-1"].attributes
    assert attributes is not None and attributes["user.id"] == "sub-opaque-1"


def test_with_model_io_on_the_text_is_on_the_model_call_span_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRACE_MODEL_IO", "1")
    monkeypatch.setattr(otel, "_tracing", None)
    exporter = InMemorySpanExporter()
    otel.configure(SimpleSpanProcessor(exporter))

    _model_call(_FakeLangfuse())

    named = _by_name(exporter)
    call_texts = " ".join(_texts(named["chat m-1"]))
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
    assert otel._tracing is None  # no tracer, no meter, no span-metrics processor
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


def test_a_request_yields_request_error_and_duration_metrics_from_its_span(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI, Response
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    monkeypatch.setattr(otel, "_tracing", None)
    reader = InMemoryMetricReader()
    assert otel.configure(SimpleSpanProcessor(InMemorySpanExporter()), metric_reader=reader)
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
        with otel._child("HTTP POST /start", {}) as request, engine.begin() as conn:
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

    named = _by_name(spans)
    assert request is not None
    assert named["HTTP POST /start"].attributes == {
        "policy_atlas.queued_run_trace_id": otel.run_trace_id(run_id)
    }
    (link,) = named["run"].links
    assert link.context.trace_id == request.get_span_context().trace_id
    assert link.context.span_id == request.get_span_context().span_id
    assert named["run"].attributes is not None
    assert named["run"].attributes["session.id"] == str(task_id)


def test_a_model_call_span_carries_the_generative_ai_convention(
    spans: InMemorySpanExporter,
) -> None:
    _model_call(_FakeLangfuse())

    (call,) = [span for span in spans.get_finished_spans() if span.kind.name == "CLIENT"]
    assert call.name == "chat m-1"
    assert call.attributes is not None
    assert call.attributes["gen_ai.operation.name"] == "chat"
    assert call.attributes["gen_ai.provider.name"] in {"aws.bedrock", "openai"}
    assert call.attributes["gen_ai.request.model"] == "m-1"
    assert call.attributes["gen_ai.usage.output_tokens"] == 3
    assert not any(PROMPT in text or ANSWER in text for text in _texts(call))


def test_a_failed_model_call_span_names_the_error_type_only(
    spans: InMemorySpanExporter,
) -> None:
    def fail() -> str:
        raise ValueError(PROMPT)

    with pytest.raises(ValueError):
        tracing.traced_attempts(
            cast(Any, _FakeLangfuse()), name="screen:call", step="screen", call=fail
        )

    (call,) = spans.get_finished_spans()
    assert call.attributes is not None and call.attributes["error.type"] == "ValueError"
    assert not any(PROMPT in text for text in _texts(call))


def test_a_log_line_inside_a_span_carries_its_span_id(spans: InMemorySpanExporter) -> None:
    configure_logging()
    with capture_logs(processors=[otel.add_trace_id]) as logs, otel._child("work", {}) as span:
        tracing.log.info("inside")

    (line,) = logs
    assert span is not None
    assert line["span_id"] == format(span.get_span_context().span_id, "016x")
    assert len(line["trace_id"]) == 32


@pytest.fixture
def batched(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[InMemorySpanExporter, list[float]]]:
    """Tracing whose spans leave only on a flush, and a record of each shutdown call."""
    monkeypatch.setattr(otel, "_tracing", None)
    exporter = InMemorySpanExporter()
    assert otel.configure(BatchSpanProcessor(exporter, schedule_delay_millis=600_000))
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

    assert calls == [otel.SHUTDOWN_FLUSH_S]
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
            posthog_environment="local",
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

    assert calls == [otel.SHUTDOWN_FLUSH_S]
    assert [span.name for span in exporter.get_finished_spans()] == ["run"]
