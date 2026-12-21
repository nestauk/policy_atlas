"""Contract coverage for the parked-walk continuation protocol."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api import continuation, model_jobs
from policy_atlas.api.continuation import (
    AlreadyAnsweredError,
    InvalidResponseError,
    answer_check_in,
    compile_free_text,
    confirm_free_text,
    record_claim,
)
from policy_atlas.core import events
from policy_atlas.core.schema import (
    capability_run,
    characterisation_result,
    event_log,
    model_job,
)
from policy_atlas.runtime.agent_backend import StubAgentBackend
from policy_atlas.runtime.agent_prompt import RouterCompileWire, RouterFragmentWire
from policy_atlas.runtime.runner import NullIO, WalkParked, run_plan
from policy_atlas.runtime.steering import SteeringAdjustmentError
from tests.helpers import run_queued, take_over_lost_runs
from tests.runtime.test_runner import _base_plan, _cleanup, _runner_backends, _seed_task
from tests.runtime.test_steering import _insert_plan_row


class _ParkOnceIO:
    """Park the first after-component pause and continue any later pause."""

    def __init__(self) -> None:
        self.parked = False

    def check_in(self, component: str, payload: dict[str, Any]) -> None:
        """Accept deterministic check-ins while driving the scripted pause."""
        del component, payload

    def pause(self, point: dict[str, Any], render: str) -> Any:
        """Park the first after-component presentation after it is durable."""
        del render
        if not self.parked and point["boundary"] == "after_component":
            self.parked = True
            raise WalkParked()
        from policy_atlas.runtime.steering import Continue

        return Continue()


class _ParkAtIO:
    """Park one exact boundary while allowing the scripted walk to reach it."""

    def check_in(self, component: str, payload: dict[str, Any]) -> None:
        """Accept intermediate check-ins before the target boundary."""
        del component, payload

    def pause(self, point: dict[str, Any], render: str) -> Any:
        """Park exactly before synthesis, whose durable affordance forbids re-entry."""
        del render
        if point["boundary"] == "before_component" and point["component"] == "synthesise":
            raise WalkParked()
        from policy_atlas.runtime.steering import Continue

        return Continue()


class _ParkAtP2IO:
    """Park the P2 evidence-search check-in after its theme map has been written."""

    def check_in(self, component: str, payload: dict[str, Any]) -> None:
        del component, payload

    def pause(self, point: dict[str, Any], render: str) -> Any:
        del render
        if point.get("steer_point") == "evidence_search_coverage":
            raise WalkParked()
        from policy_atlas.runtime.steering import Continue

        return Continue()


def _park_walk(engine: Engine) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    """Seed and park one scripted walk, returning task/scope/run/check-in ids."""
    task_id, scope_id = _seed_task(engine)
    plan = _base_plan(steering_mode="frequent", search_effort="standard")
    plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
    outcome = run_plan(
        engine,
        task_id=task_id,
        evidence_scope_id=scope_id,
        plan=plan,
        plan_id=plan_id,
        plan_version=1,
        plan_row_id=plan_id,
        backends=_runner_backends(),
        io=_ParkOnceIO(),
    )
    assert outcome.status == "paused"
    assert outcome.capability_run_id is not None
    with engine.connect() as conn:
        pause = next(
            entry
            for entry in reversed(events.read(conn, task_id))
            if entry["event_type"] == "steering.pause"
        )
    return task_id, scope_id, outcome.capability_run_id, pause["event_id"]


def _continue_response() -> dict[str, Any]:
    """Return the canonical response offered by every scripted park."""
    return {"kind": "option", "option_id": "continue"}


@pytest.fixture(autouse=True)
def _continue_every_later_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """A worker walks on with the IO that continues every later pause, as these tests did."""
    from policy_atlas.api import run_io

    monkeypatch.setattr(run_io, "ParkIO", NullIO)


def _status(engine: Engine, capability_run_id: uuid.UUID) -> str:
    with engine.connect() as conn:
        return str(
            conn.execute(
                select(capability_run.c.status).where(
                    capability_run.c.capability_run_id == capability_run_id
                )
            ).scalar_one()
        )


def _worker(engine: Engine) -> Any:
    from policy_atlas.runtime.worker import Worker, WorkerConfig

    made = Worker(
        engine, WorkerConfig(cap=2, ceiling=100), execute=lambda _w, _c: None,
        heartbeat_engine=engine,
    )
    made.register()
    return made


@pytest.mark.slow
def test_steering_round_trip_through_real_continuation_seam(engine: Engine) -> None:
    """An answer queues the paused walk again; a worker's claim continues it to its end."""
    task_id: uuid.UUID | None = None
    worker = _worker(engine)
    try:
        task_id, _scope_id, capability_run_id, check_in_id = _park_walk(engine)
        answer = answer_check_in(
            engine,
            task_id=task_id,
            check_in_id=check_in_id,
            response=_continue_response(),
            actor="user-1",
        )
        assert answer.continuation_requested is True
        assert _status(engine, capability_run_id) == "queued"
        run_queued(worker, task_id, backends=_runner_backends())
        with engine.connect() as conn:
            log = events.read(conn, task_id)
        decision = next(entry for entry in log if entry["event_id"] == answer.decision_event_id)
        assert decision["event_type"] == "steering.decision"
        assert decision["run_id"] == next(
            entry["run_id"] for entry in log if entry["event_id"] == check_in_id
        )
        assert [entry["event_type"] for entry in log].count("continuation.requested") == 1
        assert [entry["event_type"] for entry in log].count("continuation.claimed") == 1
        assert _status(engine, capability_run_id) == "succeeded"
    finally:
        worker.stop()
        _cleanup(engine, task_id)


def test_double_answer_barrier_allows_exactly_one_decision(engine: Engine) -> None:
    """Task-row locking turns two simultaneous answers into one answer and one 409."""
    task_id: uuid.UUID | None = None
    try:
        task_id, _scope_id, _capability_run_id, check_in_id = _park_walk(engine)
        barrier = threading.Barrier(2)

        def answer() -> str:
            """Synchronise two POST-equivalent answer attempts."""
            barrier.wait()
            try:
                answer_check_in(
                    engine,
                    task_id=task_id,
                    check_in_id=check_in_id,
                    response=_continue_response(),
                    actor="user-1",
                )
            except AlreadyAnsweredError:
                return "already_answered"
            return "accepted"

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(answer), pool.submit(answer)]
            outcomes = sorted(future.result() for future in futures)
        assert outcomes == ["accepted", "already_answered"]
        with engine.connect() as conn:
            log = events.read(conn, task_id)
        assert [entry["event_type"] for entry in log].count("steering.decision") == 1
        assert [entry["event_type"] for entry in log].count("continuation.requested") == 1
    finally:
        _cleanup(engine, task_id)


@pytest.mark.slow
def test_an_answer_committed_before_a_crash_stays_queued_and_resumes(engine: Engine) -> None:
    """The queued row is the request: no process start is needed to find it."""
    task_id: uuid.UUID | None = None
    worker = _worker(engine)
    try:
        task_id, _scope_id, capability_run_id, check_in_id = _park_walk(engine)
        answer_check_in(
            engine,
            task_id=task_id,
            check_in_id=check_in_id,
            response=_continue_response(),
            actor="user-1",
        )
        assert _status(engine, capability_run_id) == "queued"
        run_queued(worker, task_id, backends=_runner_backends())
        assert _status(engine, capability_run_id) == "succeeded"
    finally:
        worker.stop()
        _cleanup(engine, task_id)


def _claimed_then_lost(engine: Engine) -> tuple[uuid.UUID, uuid.UUID]:
    """A continued walk claimed by a worker that then died before walking on."""
    task_id, _scope_id, capability_run_id, check_in_id = _park_walk(engine)
    answer_check_in(
        engine,
        task_id=task_id,
        check_in_id=check_in_id,
        response=_continue_response(),
        actor="user-1",
    )
    dead = _worker(engine)
    claim = dead.claim()
    assert claim is not None and claim.capability_run_id == capability_run_id
    pointer = claim.queue_payload["continuation"]
    with engine.begin() as conn:
        record_claim(
            conn,
            task_id=task_id,
            capability_run_id=capability_run_id,
            requested_event_id=uuid.UUID(pointer["requested_event_id"]),
            decision_event_id=uuid.UUID(pointer["decision_event_id"]),
        )
    dead.stop(remove=True)
    return task_id, capability_run_id


@pytest.mark.slow
def test_with_resume_on_a_claimed_continuation_whose_worker_died_walks_on(
    engine: Engine,
) -> None:
    """The pause snapshot and the claimed decision are durable: the walk carries on."""
    task_id: uuid.UUID | None = None
    try:
        task_id, capability_run_id = _claimed_then_lost(engine)
        take_over_lost_runs(engine, task_id, backends=_runner_backends(), resume=True)
        with engine.connect() as conn:
            log = events.read(conn, task_id)
        assert [entry["event_type"] for entry in log].count("run.interrupted") == 0
        assert _status(engine, capability_run_id) == "succeeded"
    finally:
        _cleanup(engine, task_id)


def test_with_resume_off_a_run_whose_worker_died_is_interrupted_once(engine: Engine) -> None:
    """The claim that follows the lost lease ends it; a second scan adds nothing."""
    task_id: uuid.UUID | None = None
    try:
        task_id, capability_run_id = _claimed_then_lost(engine)
        take_over_lost_runs(engine, task_id)
        assert _status(engine, capability_run_id) == "interrupted"
        with engine.connect() as conn:
            first_count = len(events.read(conn, task_id))
        take_over_lost_runs(engine, task_id)
        with engine.connect() as conn:
            log = events.read(conn, task_id)
        assert len(log) == first_count
        assert [entry["event_type"] for entry in log].count("run.interrupted") == 1
    finally:
        _cleanup(engine, task_id)


def test_parked_answers_reject_replays_and_invalid_options(engine: Engine) -> None:
    """A parked pause accepts its first answer and fail-closes invalid/replayed input."""
    task_id: uuid.UUID | None = None
    try:
        task_id, _scope_id, _capability_run_id, check_in_id = _park_walk(engine)
        with pytest.raises(InvalidResponseError):
            answer_check_in(
                engine,
                task_id=task_id,
                check_in_id=check_in_id,
                response={"kind": "option", "option_id": "not-offered"},
                actor="user-1",
            )
        answer_check_in(
            engine,
            task_id=task_id,
            check_in_id=check_in_id,
            response=_continue_response(),
            actor="user-1",
        )
        with pytest.raises(AlreadyAnsweredError):
            answer_check_in(
                engine,
                task_id=task_id,
                check_in_id=check_in_id,
                response=_continue_response(),
                actor="user-1",
            )
    finally:
        _cleanup(engine, task_id)


def test_tampered_authored_option_is_refused_before_a_decision(engine: Engine) -> None:
    """Apply-time validation refuses a corrupted durable authored delta loudly."""
    task_id: uuid.UUID | None = None
    try:
        task_id, _scope_id, _capability_run_id, check_in_id = _park_walk(engine)
        with engine.begin() as conn:
            payload = conn.execute(
                select(event_log.c.payload).where(event_log.c.event_id == check_in_id)
            ).scalar_one()
            payload["options"].append(
                {
                    "id": "suggested_tampered",
                    "label": "Tampered suggestion",
                    "delta": {"select": {"selection": {"budget": "not-an-integer"}}},
                    "authored": True,
                    "suggested": True,
                }
            )
            conn.execute(
                update(event_log)
                .where(event_log.c.event_id == check_in_id)
                .values(payload=payload)
            )
        with pytest.raises(InvalidResponseError, match="authored option refused") as exc_info:
            answer_check_in(
                engine,
                task_id=task_id,
                check_in_id=check_in_id,
                response={"kind": "option", "option_id": "suggested_tampered"},
                actor="user-1",
            )
        assert "budget" in str(exc_info.value)
        with engine.connect() as conn:
            decisions = [
                row
                for row in events.read(conn, task_id)
                if row["event_type"] == "steering.decision"
            ]
        assert decisions == []
    finally:
        _cleanup(engine, task_id)


def test_theme_renames_are_p2_only_and_roll_back_with_a_failed_intent(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2 rename validation is unique and its write shares the answer transaction."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(steering_mode="frequent", search_effort="standard")
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=_ParkAtP2IO(),
        )
        assert outcome.status == "paused"
        theme_id = str(uuid.uuid4())
        with engine.begin() as conn:
            pause = next(
                row
                for row in reversed(events.read(conn, task_id))
                if row["event_type"] == "steering.pause"
            )
            characterisation_id = conn.execute(
                select(characterisation_result.c.characterisation_id)
                .where(characterisation_result.c.task_id == task_id)
                .order_by(characterisation_result.c.created_at.desc())
                .limit(1)
            ).scalar_one()
            conn.execute(
                update(characterisation_result)
                .where(characterisation_result.c.characterisation_id == characterisation_id)
                .values(themes={"themes": [{"theme_id": theme_id, "name": "Before"}]})
            )

        def _failed_intent(*args: object, **kwargs: object) -> Any:
            raise SteeringAdjustmentError("intent persistence sentinel")

        monkeypatch.setattr(continuation, "_persist_intent", _failed_intent)
        with pytest.raises(InvalidResponseError, match="intent persistence sentinel"):
            answer_check_in(
                engine,
                task_id=task_id,
                check_in_id=pause["event_id"],
                response={
                    "kind": "option",
                    "option_id": "continue",
                    "params": {"renames": [{"theme_id": theme_id, "name": "After"}]},
                },
                actor="user-1",
            )
        with engine.connect() as conn:
            themes = conn.execute(
                select(characterisation_result.c.themes).where(
                    characterisation_result.c.characterisation_id == characterisation_id
                )
            ).scalar_one()
        assert themes == {"themes": [{"theme_id": theme_id, "name": "Before"}]}

        with pytest.raises(InvalidResponseError, match="only available"):
            continuation._theme_renames(
                {"renames": [{"theme_id": theme_id, "name": "After"}]},
                {"steer_point": "deepening_selection"},
            )
        with pytest.raises(InvalidResponseError, match="renamed once"):
            continuation._theme_renames(
                {
                    "renames": [
                        {"theme_id": theme_id, "name": "After"},
                        {"theme_id": theme_id, "name": "Again"},
                    ]
                },
                {"steer_point": "evidence_search_coverage"},
            )
        with pytest.raises(InvalidResponseError, match="bounded plain text"):
            continuation._theme_renames(
                {"renames": [{"theme_id": theme_id, "name": "x" * 201}]},
                {"steer_point": "evidence_search_coverage"},
            )
        with pytest.raises(InvalidResponseError, match="bounded plain text"):
            continuation._theme_renames(
                {"renames": [{"theme_id": theme_id, "name": "After\x00"}]},
                {"steer_point": "evidence_search_coverage"},
            )
        assert continuation._theme_renames(
            {"renames": [{"theme_id": theme_id, "name": "x" * 200}]},
            {"steer_point": "evidence_search_coverage"},
        ) == [(theme_id, "x" * 200)]
    finally:
        _cleanup(engine, task_id)


def test_disallowed_segment_reentry_fails_closed_at_confirmation(engine: Engine) -> None:
    """An additive free-text fragment is refused where the pause did not offer re-entry."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(steering_mode="frequent", search_effort="standard")
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=_ParkAtIO(),
        )
        assert outcome.status == "paused"
        with engine.connect() as conn:
            pause = next(
                entry
                for entry in reversed(events.read(conn, task_id))
                if entry["event_type"] == "steering.pause"
            )
        assert pause["payload"]["segment_reentry_allowed"] is False
        agent = StubAgentBackend(
            route_responses=RouterCompileWire(
                fragments=[
                    RouterFragmentWire(
                        fragment_text="search again",
                        compiles=True,
                        component="acquire",
                        delta={"search": {"depth": "deep"}},
                        rerun_mode="additive",
                    )
                ],
                summary="Add another search pass.",
            )
        )
        job_id = model_jobs.create(
            engine,
            task_id=task_id,
            kind="compile",
            caller="user-1",
            owner_process=uuid.uuid4(),
            subject_id=pause["event_id"],
        )
        model_jobs.run(
            engine,
            job_id,
            lambda: compile_free_text(
                engine,
                agent,
                task_id=task_id,
                check_in_id=pause["event_id"],
                text="search again",
            ).stored,
        )
        with engine.connect() as conn:
            stored = conn.execute(
                select(model_job.c.result).where(model_job.c.job_id == job_id)
            ).scalar_one()
        with pytest.raises(InvalidResponseError):
            confirm_free_text(
                engine,
                task_id=task_id,
                check_in_id=pause["event_id"],
                confirm_token=stored["confirm_token"],
                apply=True,
                actor="user-1",
            )
    finally:
        _cleanup(engine, task_id)


def test_a_lost_run_with_no_attachment_is_interrupted(engine: Engine) -> None:
    """Death between run.opened and the first component: interrupted with a null attachment."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        orphan_id = uuid.uuid4()
        with engine.begin() as conn:
            from datetime import UTC, datetime

            conn.execute(
                capability_run.insert().values(
                    capability_run_id=orphan_id,
                    task_id=task_id,
                    evidence_scope_id=scope_id,
                    capability="evidence_search",
                    plan_id=uuid.uuid4(),
                    plan_version=1,
                    status="running",
                    started_at=datetime.now(UTC),
                )
            )
            events.append(
                conn,
                task_id=task_id,
                run_id=None,
                event_type="run.opened",
                payload={"capability_run_id": str(orphan_id)},
            )
        take_over_lost_runs(engine, task_id)
        with engine.connect() as conn:
            status = conn.execute(
                select(capability_run.c.status).where(
                    capability_run.c.capability_run_id == orphan_id
                )
            ).scalar_one()
            log_rows = events.read(conn, task_id)
        assert status == "interrupted"
        interruptions = [row for row in log_rows if row["event_type"] == "run.interrupted"]
        assert len(interruptions) == 1
        assert interruptions[0]["run_id"] is None
    finally:
        _cleanup(engine, task_id)


def test_abort_emits_terminal_event_and_abandons_plan(engine: Engine) -> None:
    """API abort mirrors the runner path: run.finished(aborted) + plan abandoned."""
    from policy_atlas.core.schema import task_plan

    task_id: uuid.UUID | None = None
    try:
        task_id, _scope_id, capability_run_id, check_in_id = _park_walk(engine)
        answer = answer_check_in(
            engine,
            task_id=task_id,
            check_in_id=check_in_id,
            response={"kind": "option", "option_id": "abort"},
            actor="user-1",
        )
        with engine.connect() as conn:
            status = conn.execute(
                select(capability_run.c.status).where(
                    capability_run.c.capability_run_id == capability_run_id
                )
            ).scalar_one()
            log_rows = events.read(conn, task_id)
            plan_statuses = [
                row[0]
                for row in conn.execute(
                    select(task_plan.c.status).where(
                        task_plan.c.task_id == task_id
                    )
                )
            ]
        assert status == "aborted"
        finished = [
            row
            for row in log_rows
            if row["event_type"] == "run.finished"
            and row["payload"].get("capability_run_id") == str(capability_run_id)
        ]
        assert len(finished) == 1
        assert finished[0]["payload"]["status"] == "aborted"
        # Task 058 review: the abort chosen from the card's option names it, so
        # History can quote the card's words.
        [decision] = [
            row for row in log_rows if row["event_id"] == answer.decision_event_id
        ]
        assert decision["payload"]["option_id"] == "abort"
        # SSE replay derives run.status frames from run.* events, so the store
        # sees the terminal transition (review findings adv-M5/codex-5).
        assert "abandoned" in plan_statuses
    finally:
        _cleanup(engine, task_id)


def test_event_sequence_allocation_survives_concurrent_writers(engine: Engine) -> None:
    """Two unserialized writers appending concurrently never lose an event.

    The max+1 allocator collides under concurrency; the SAVEPOINT retry turns
    the collision into a re-read instead of a failed transaction (review
    findings backend-M2/codex-6, 2026-07-21).
    """
    task_id: uuid.UUID | None = None
    try:
        task_id, _scope_id = _seed_task(engine)
        barrier = threading.Barrier(2)
        errors: list[Exception] = []

        def _writer(tag: str) -> None:
            try:
                for index in range(20):
                    with engine.begin() as conn:
                        barrier.wait(timeout=10)
                        events.append(
                            conn,
                            task_id=task_id,
                            run_id=None,
                            event_type="task.renamed",
                            payload={"tag": tag, "index": index},
                        )
            except Exception as exc:  # pragma: no cover - failure reporting
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(_writer, tag) for tag in ("a", "b")]
            for future in futures:
                future.result(timeout=60)
        assert errors == []
        with engine.connect() as conn:
            rows = events.read(conn, task_id)
        sequences = [row["sequence"] for row in rows]
        assert len(rows) == 40
        assert sequences == sorted(sequences)
        assert len(set(sequences)) == 40
    finally:
        _cleanup(engine, task_id)


@pytest.mark.slow
def test_a_run_and_its_check_in_answer_touch_the_task(engine: Engine) -> None:
    """Task 058, round 10: run start, a check-in answer and run end each move
    the task's modified time, so the Tasks list's newest-first is real; the
    decision records the option the person chose."""
    from datetime import UTC, datetime

    from policy_atlas.core.schema import task as task_table

    long_ago = datetime(2020, 1, 1, tzinfo=UTC)

    def backdate(task_id: uuid.UUID) -> None:
        with engine.begin() as conn:
            conn.execute(
                update(task_table)
                .where(task_table.c.task_id == task_id)
                .values(updated_at=long_ago)
            )

    def touched(task_id: uuid.UUID) -> bool:
        with engine.connect() as conn:
            stamp = conn.execute(
                select(task_table.c.updated_at).where(task_table.c.task_id == task_id)
            ).scalar_one()
        return bool(stamp > long_ago)

    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        backdate(task_id)
        plan = _base_plan(steering_mode="frequent", search_effort="standard")
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=_ParkOnceIO(),
        )
        assert outcome.status == "paused" and outcome.capability_run_id is not None
        assert touched(task_id)  # the run's start
        with engine.connect() as conn:
            check_in_id = next(
                entry["event_id"]
                for entry in reversed(events.read(conn, task_id))
                if entry["event_type"] == "steering.pause"
            )
        backdate(task_id)
        answer = answer_check_in(
            engine,
            task_id=task_id,
            check_in_id=check_in_id,
            response=_continue_response(),
            actor="user-1",
        )
        assert touched(task_id)  # the answer
        with engine.connect() as conn:
            decision = next(
                entry
                for entry in events.read(conn, task_id)
                if entry["event_id"] == answer.decision_event_id
            )
        assert decision["payload"]["option_id"] == "continue"
        backdate(task_id)
        worker = _worker(engine)
        try:
            run_queued(worker, task_id, backends=_runner_backends())
        finally:
            worker.stop()
        assert _status(engine, outcome.capability_run_id) == "succeeded"
        assert touched(task_id)  # the run's end
    finally:
        _cleanup(engine, task_id)


def test_an_interrupted_assessment_walk_fails_the_assessments_it_left_on_their_way(
    engine: Engine,
) -> None:
    from policy_atlas.core.schema import option, option_assessment
    from tests.helpers import now, seed_task_and_run, seed_walk

    task_id: uuid.UUID | None = None
    try:
        with engine.begin() as conn:
            task_id, _ = seed_task_and_run(conn)
            option_id, assessment_id = uuid.uuid4(), uuid.uuid4()
            seed_walk(
                conn,
                task_id,
                purpose="assessment",
                status="running",
                context={"option_assessment_ids": [str(assessment_id)]},
            )
            conn.execute(
                option.insert().values(
                    option_id=option_id,
                    task_id=task_id,
                    name="An option",
                    description="An option.",
                    design={"name": "x", "description": "x", "design_features": []},
                    outcomes=[],
                    origin="suggested",
                    state="included",
                    secondary_lever_types=[],
                    shortlist_state="proposed",
                    created_at=now(),
                    updated_at=now(),
                )
            )
            conn.execute(
                option_assessment.insert().values(
                    option_assessment_id=assessment_id,
                    task_id=task_id,
                    option_id=option_id,
                    design_version=1,
                    generation=1,
                    state="reading",
                    plan_version=1,
                    created_at=now(),
                    updated_at=now(),
                )
            )

        take_over_lost_runs(engine, task_id)

        with engine.connect() as conn:
            state = conn.execute(
                select(option_assessment.c.state).where(
                    option_assessment.c.option_assessment_id == assessment_id
                )
            ).scalar_one()
        assert state == "failed"
    finally:
        _cleanup(engine, task_id)
