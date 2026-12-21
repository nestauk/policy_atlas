"""The load metrics: their EMF lines, and each one a real queued run publishes."""

from __future__ import annotations

import json
from typing import Any, cast

import pytest
from sqlalchemy import update
from sqlalchemy.engine import Engine

from policy_atlas.api.run_queue import execute_claim, publish_load, queue_run
from policy_atlas.core import metrics
from policy_atlas.core.schema import capability_run, deploy_state, worker
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.helpers import delete_task_data, now, run_queued, seed_walk
from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
from tests.runtime.test_steering import _insert_plan_row


@pytest.fixture
def emf_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("METRICS_NAMESPACE", "PolicyAtlas")
    monkeypatch.setenv("METRICS_ENVIRONMENT", "staging")


def _lines(out: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in out.splitlines() if line.startswith('{"_aws"')]


def _directive(line: dict[str, Any]) -> dict[str, Any]:
    directive: dict[str, Any] = line["_aws"]["CloudWatchMetrics"][0]
    return directive


@pytest.mark.usefixtures("emf_on")
def test_a_count_is_one_emf_line_with_its_dimensions(capsys: pytest.CaptureFixture[str]) -> None:
    metrics.count("RunsFinished", outcome="failed")

    (line,) = _lines(capsys.readouterr().out)
    assert _directive(line) == {
        "Namespace": "PolicyAtlas",
        "Dimensions": [["Environment", "Outcome"]],
        "Metrics": [{"Name": "RunsFinished", "Unit": "Count"}],
    }
    assert (line["Environment"], line["Outcome"]) == ("staging", "failed")
    assert line["RunsFinished"] == 1.0
    assert isinstance(line["_aws"]["Timestamp"], int)


@pytest.mark.usefixtures("emf_on")
def test_a_gauge_is_one_emf_line_with_the_environment_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    metrics.gauge("RunsWaiting", 3)

    (line,) = _lines(capsys.readouterr().out)
    assert _directive(line) == {
        "Namespace": "PolicyAtlas",
        "Dimensions": [["Environment"]],
        "Metrics": [{"Name": "RunsWaiting", "Unit": "Count"}],
    }
    assert line["RunsWaiting"] == 3


@pytest.mark.usefixtures("emf_on")
def test_a_timing_is_one_emf_line_in_seconds(capsys: pytest.CaptureFixture[str]) -> None:
    metrics.timing("model_limit.wait_seconds", 2.5, tier="fast")

    (line,) = _lines(capsys.readouterr().out)
    assert _directive(line) == {
        "Namespace": "PolicyAtlas",
        "Dimensions": [["Environment", "Tier"]],
        "Metrics": [{"Name": "model_limit.wait_seconds", "Unit": "Seconds"}],
    }
    assert (line["Tier"], line["model_limit.wait_seconds"]) == ("fast", 2.5)


def test_without_a_namespace_nothing_is_written(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("METRICS_NAMESPACE", raising=False)

    metrics.count("RunsFinished", outcome="succeeded")
    metrics.gauge("RunsWaiting", 1)
    metrics.timing("QueueWaitSeconds", 1.0)

    assert capsys.readouterr().out == ""


def _one_stub_run(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Queue one stub run, let a worker run it, publish the load.

    Returns:
        The metric lines written, and the ids of the run, its task, scope, plan,
        worker and starter.
    """
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.status.in_(("queued", "running")))
            .values(status="interrupted", ended_at=now())
        )
        conn.execute(worker.delete())
        conn.execute(deploy_state.delete())
    task_id, scope_id = _seed_task(engine)
    plan = _base_plan(steering_mode="unattended", steer_point_defaults=[])
    plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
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
        publish_load(engine, lease_s=60.0)
        ids = [str(x) for x in (run_id, task_id, scope_id, plan_id, walker.worker_id)]
        return _lines(capsys.readouterr().out), [*ids, "user-1"]
    finally:
        walker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


@pytest.mark.usefixtures("emf_on")
@pytest.mark.slow
def test_a_queued_stub_run_publishes_every_run_metric(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    lines, _ids = _one_stub_run(engine, capsys)
    published = {next(iter(_directive(line)["Metrics"]))["Name"]: line for line in lines}
    assert published["RunsFinished"]["Outcome"] == "succeeded"
    assert published["QueueWaitSeconds"]["QueueWaitSeconds"] >= 0
    assert (
        published["TimeToFirstEventSeconds"]["TimeToFirstEventSeconds"]
        >= published["QueueWaitSeconds"]["QueueWaitSeconds"]
    )
    assert published["RunsStarted"]["Capability"] == "evidence_search"
    assert published["RunsWaiting"]["RunsWaiting"] == 0
    assert published["RunsRunning"]["RunsRunning"] == 0
    assert published["RunsPerLiveWorker"]["RunsPerLiveWorker"] == 0
    assert [line["Outcome"] for line in lines if "RunsFinished" in line] == ["succeeded"]


@pytest.mark.usefixtures("emf_on")
def test_no_metric_of_a_stub_run_carries_an_id_as_a_dimension(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    lines, ids = _one_stub_run(engine, capsys)
    assert lines
    for line in lines:
        names = set(_directive(line)["Dimensions"][0])
        assert names <= metrics.DIMENSIONS, names
        assert not {str(line[name]) for name in names} & set(ids), line


def test_a_dimension_outside_the_declared_ones_is_refused() -> None:
    with pytest.raises(ValueError, match="RunId"):
        metrics._emit("RunsStarted", 1.0, "Count", {"RunId": "a-run"})


@pytest.mark.usefixtures("emf_on")
def test_a_run_end_rolled_back_is_not_counted_and_a_committed_one_is(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    from policy_atlas.core import events

    task_id, _scope = _seed_task(engine)
    with engine.begin() as conn:
        walk_id = seed_walk(conn, task_id, status="failed").walk_id
    try:
        for commit in (False, True):
            with engine.connect() as conn:
                conn.begin()
                events.append(
                    conn,
                    task_id=task_id,
                    run_id=None,
                    event_type="run.finished",
                    payload={"capability_run_id": str(walk_id), "status": "failed"},
                )
                assert _lines(capsys.readouterr().out) == []
                if commit:
                    conn.commit()
                else:
                    conn.rollback()
            published = [line["Outcome"] for line in _lines(capsys.readouterr().out)]
            assert published == (["failed"] if commit else [])
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


@pytest.mark.usefixtures("emf_on")
@pytest.mark.parametrize("fails", [False, True])
def test_each_model_request_publishes_its_time_by_step_and_outcome(
    capsys: pytest.CaptureFixture[str], fails: bool
) -> None:
    from policy_atlas.core import tracing

    def call() -> str:
        if fails:
            raise ValueError("not worth another try")
        return "an answer"

    try:
        tracing.traced_attempts(None, name="screen:call", step="screen_abstract", call=call)
    except ValueError:
        assert fails

    (line,) = [line for line in _lines(capsys.readouterr().out) if "provider.call_seconds" in line]
    assert (line["Provider"], line["Step"], line["Outcome"]) == (
        "model",
        "screen_abstract",
        "error" if fails else "ok",
    )
    assert line["provider.call_seconds"] >= 0


@pytest.mark.usefixtures("emf_on")
def test_a_slot_publishes_its_wait_and_the_places_held_under_its_kind(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from policy_atlas.core import limits

    with limits.slots("classify"):
        pass

    published = {
        next(iter(_directive(line)["Metrics"]))["Name"]: line
        for line in _lines(capsys.readouterr().out)
    }
    assert published["pool.wait_seconds"]["Step"] == "classify"
    assert published["pool.wait_seconds"]["pool.wait_seconds"] >= 0
    assert (published["pool.held"]["Step"], published["pool.held"]["pool.held"]) == (
        "classify",
        1,
    )


@pytest.mark.usefixtures("emf_on")
def test_a_walk_pool_publishes_each_walks_wait_and_the_walks_running(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from policy_atlas.runtime import walk_pool

    assert walk_pool.assess_pool().submit(lambda: "done").result() == "done"

    published = {
        next(iter(_directive(line)["Metrics"]))["Name"]: line
        for line in _lines(capsys.readouterr().out)
    }
    assert published["pool.wait_seconds"]["Step"] == "assess"
    assert (published["pool.held"]["Step"], published["pool.held"]["pool.held"]) == ("assess", 1)


@pytest.mark.usefixtures("emf_on")
def test_a_throttled_then_answered_model_call_publishes_its_calls_error_throttle_and_retry(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import httpx
    import openai

    from policy_atlas.core import tracing

    request = httpx.Request("POST", "https://api.example.test/v1/responses")
    throttled = httpx.Response(429, request=request)
    answers: list[Any] = [
        openai.RateLimitError("slow down", response=throttled, body=None),
        "an answer",
    ]

    def call() -> Any:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    tracing.traced_attempts(
        None, name="screen:call", step="screen_abstract", call=call, sleep=lambda _s: None
    )

    counted: dict[str, list[tuple[str, str, float]]] = {}
    for line in _lines(capsys.readouterr().out):
        name = next(iter(_directive(line)["Metrics"]))["Name"]
        if name in ("provider.calls", "provider.errors", "provider.throttles", "provider.retries"):
            counted.setdefault(name, []).append((line["Provider"], line["Step"], line[name]))
    assert counted == {
        "provider.calls": [("model", "screen_abstract", 1.0)] * 2,
        "provider.errors": [("model", "screen_abstract", 1.0)],
        "provider.throttles": [("model", "screen_abstract", 1.0)],
        "provider.retries": [("model", "screen_abstract", 1.0)],
    }


@pytest.mark.usefixtures("emf_on")
def test_the_token_guard_publishes_the_days_weighted_tokens_and_their_age(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from policy_atlas.core import limits, token_day

    limits.install(limits.Limits(token_day_cap=1000))
    monkeypatch.setattr(token_day, "read_today", lambda _conn: (420, 35.0))
    try:
        assert token_day.guard_open(cast(Any, None))
    finally:
        limits.install(limits.Limits())

    published = {
        next(iter(_directive(line)["Metrics"]))["Name"]: line
        for line in _lines(capsys.readouterr().out)
    }
    assert published["WeightedTokensDay"]["WeightedTokensDay"] == 420
    assert published["TokenDayAgeSeconds"]["TokenDayAgeSeconds"] == 35.0
