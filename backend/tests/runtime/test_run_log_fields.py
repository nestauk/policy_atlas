"""Log lines written while a run is worked on carry its ids; lines after it carry none."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
import structlog
from sqlalchemy import update
from sqlalchemy.engine import Engine
from structlog.testing import capture_logs

from policy_atlas.api.run_queue import execute_claim, queue_run
from policy_atlas.core import tracing
from policy_atlas.core.schema import capability_run, deploy_state, worker
from policy_atlas.runtime import fencing
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.helpers import delete_task_data, now
from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
from tests.runtime.test_steering import _insert_plan_row

_IDS = ("capability_run_id", "task_id", "walk_id", "step")


@pytest.mark.slow
def test_a_runs_step_lines_carry_its_ids_and_a_line_after_it_carries_none(
    engine: Engine,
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
    walker = Worker(engine, WorkerConfig(cap=1, ceiling=2), execute=lambda *_: None,
                    heartbeat_engine=engine)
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
        claim = walker.claim()
        assert claim is not None
        with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
            with fencing.holding(claim.held):
                execute_claim(walker, claim, backends=_runner_backends(), run_resume=False)
            structlog.get_logger().info("after.the_run")
    finally:
        walker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)

    step_lines = [line for line in logs if line["event"] == "component.started"]
    assert step_lines
    for line in step_lines:
        assert line["capability_run_id"] == str(run_id)
        assert line["task_id"] == str(task_id)
        assert line["walk_id"] == str(run_id)
        assert line["step"] == line["component"]
    assert not set(_IDS) & set(logs[-1])


def test_a_pool_threads_line_carries_the_ids_bound_where_its_work_was_submitted() -> None:
    def work() -> None:
        structlog.get_logger().info("in.the_pool")

    with (
        capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        with structlog.contextvars.bound_contextvars(capability_run_id="r", walk_id="w", step="s"):
            tracing.submit_with_context(pool, work).result()
        pool.submit(work).result()

    bound = logs[0]
    assert (bound["capability_run_id"], bound["walk_id"], bound["step"]) == ("r", "w", "s")
    assert "capability_run_id" not in logs[1]


@pytest.mark.parametrize("name", ["RELEASE", "METRICS_ENVIRONMENT", "OTEL_SERVICE_NAME"])
def test_every_line_names_the_release_environment_and_service(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    from policy_atlas.core.logging import configure_logging

    monkeypatch.setenv("LOG_FORMAT", "json")
    monkeypatch.setenv(name, "x-7")
    configure_logging()
    try:
        structlog.get_logger().info("a.line")
    finally:
        monkeypatch.delenv("LOG_FORMAT")
        configure_logging()

    field = {"RELEASE": "release", "METRICS_ENVIRONMENT": "environment",
             "OTEL_SERVICE_NAME": "service"}[name]
    assert f'"{field}": "x-7"' in capsys.readouterr().out


@pytest.mark.slow
def test_the_lines_that_start_and_end_a_run_name_the_run_task_user_capability_and_entry_point(
    engine: Engine,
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
    walker = Worker(engine, WorkerConfig(cap=1, ceiling=2), execute=lambda *_: None,
                    heartbeat_engine=engine)
    walker.register()
    try:
        with engine.begin() as conn:
            run_id = queue_run(
                conn,
                task_id=task_id,
                evidence_scope_id=scope_id,
                plan_row={"plan_id": plan_id, "version": 1},
                started_by="sub-7f3a",
                start_surface="start",
            )
        with capture_logs() as logs:
            claim = walker.claim()
            assert claim is not None
            with fencing.holding(claim.held):
                execute_claim(walker, claim, backends=_runner_backends(), run_resume=False)
    finally:
        walker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)

    (started,) = [line for line in logs if line["event"] == "run.claimed"]
    (ended,) = [line for line in logs if line["event"] == "run.ended"]
    for line in (started, ended):
        assert line["capability_run_id"] == str(run_id)
        assert line["task_id"] == str(task_id)
        assert line["user_id"] == "sub-7f3a"
        assert line["capability"] == "evidence_search"
        assert line["entry_point"] == "start"
    assert ended["outcome"] in ("succeeded", "degraded")
