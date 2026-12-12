"""The longlist walk's own steps: no connection held while slow, and safe to run again.

Each step runs in a walk as the runner runs it, on the stub backends. A cut (a
killed worker) stops it at a named point; the step's slot then runs again, and
the task's rows and the stubs' calls are compared with a run that was never cut.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api.longlist_actions import _mark_added_status
from policy_atlas.api.run_queue import cancel_run
from policy_atlas.core import events
from policy_atlas.core.schema import (
    capability_run,
    option,
    source_snapshot,
    task_plan,
    task_source_snapshot,
)
from policy_atlas.evidence_search.extract import extract as extract_module
from policy_atlas.evidence_search.extract.extraction_backend import StubInterventionsBackend
from policy_atlas.options_scoping.reads.reads_backend import StubReadsBackend
from policy_atlas.options_scoping.scoping_backend import StubLonglistBackend
from policy_atlas.options_scoping.status import status as status_module
from policy_atlas.runtime import harness, step_io
from policy_atlas.runtime.agent_backend import StubAgentBackend
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.runtime.scoping_plan import BASELINE_CHAIN, LONGLIST_CHAIN
from tests.helpers import seed_scope, seed_walk
from tests.runtime.step_checks import (
    Cut,
    HeldConnections,
    cut_at,
    held_connections,
    open_walk,
    run_slot,
    slow_but,
    task_rows,
)
from tests.runtime.test_baseline_gate import scoping_plan
from tests.runtime.test_inherit_documents import _Source, _target
from tests.runtime.test_option_search import _longlist_plan, _seed_longlist
from tests.runtime.test_runner import _cleanup

__all__ = ["held_connections"]

#: The steps of the chain that run before the one under test (the option
#: searches' fan-out and ``acquire`` are left out: no search backend).
_CHAIN = [step for step, _ in LONGLIST_CHAIN if step != "acquire"]

#: Each step under test: the backend field it calls, and its stub.
_BACKENDS: dict[str, tuple[str, Callable[[], Any]]] = {
    "suggest": ("suggest", StubAgentBackend),
    "longlist": ("longlist", StubLonglistBackend),
    "longlist_status": ("reads", StubReadsBackend),
    "option_profile": ("longlist", StubLonglistBackend),
    "constrain": ("longlist", StubLonglistBackend),
    "theme": ("longlist", StubLonglistBackend),
    "shortlist": ("longlist", StubLonglistBackend),
}
_STEPS = list(_BACKENDS)

#: The steps that save their work before their end: a stop between that save
#: and the end costs no second call on the rerun.
_SAVED_BEFORE_THE_END = ("longlist", "longlist_status", "constrain", "shortlist")


class Watched:
    """A stub backend whose every method call is counted and runs a hook first."""

    def __init__(self, inner: Any, hook: Callable[[], None] = lambda: None) -> None:
        self._inner, self._hook = inner, hook
        self.calls: Counter[str] = Counter()

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._inner, name)
        if name.startswith("_") or not callable(value):
            return value

        def call(*args: Any, **kwargs: Any) -> Any:
            self.calls[name] += 1
            self._hook()
            return value(*args, **kwargs)

        return call


def _watched(component: str, hook: Callable[[], None] = lambda: None) -> tuple[Watched, Any]:
    field, stub = _BACKENDS[component]
    backend = Watched(stub(), hook)
    bundle: dict[str, Any] = {field: backend}
    return backend, RunnerBackends(search_backends=[], **bundle)


def _cut_every_call() -> None:
    raise Cut("call cut")


class Walk:
    """One longlist task and its running walk, run up to the step under test.

    The status step reads the baseline, so for it the baseline walk is built
    first, on the stubs.
    """

    def __init__(self, engine: Engine, component: str) -> None:
        self.engine = engine
        self.plan = _longlist_plan("Youth guarantee", "Wage subsidy")
        self.task_id, self.scope_id, plan_id = _seed_longlist(engine, self.plan)
        self.plan_id = plan_id
        self._profile_interventions()
        if component in ("longlist_status", "add"):
            self._baseline(plan_id)
        with engine.begin() as conn:
            self.walk_id = seed_walk(
                conn, self.task_id, scope_id=self.scope_id, plan_id=plan_id, status="running"
            ).walk_id
        if component in _CHAIN:
            for step in _CHAIN[: _CHAIN.index(component)]:
                assert self.slot(step).status == "succeeded", step

    def _profile_interventions(self) -> None:
        """Have the stub profile one intervention in each document, so the longlist clusters."""
        documents = select(task_source_snapshot.c.source_snapshot_id).where(
            task_source_snapshot.c.task_id == self.task_id
        )
        with self.engine.begin() as conn:
            for snapshot_id, metadata in conn.execute(
                select(source_snapshot.c.source_snapshot_id, source_snapshot.c.metadata).where(
                    source_snapshot.c.source_snapshot_id.in_(documents)
                )
            ).all():
                abstract = str((metadata or {}).get("abstract") or "")
                record = {"intervention": "Mentoring", "role": "evaluated", "quote": abstract[:40]}
                conn.execute(
                    update(source_snapshot)
                    .where(source_snapshot.c.source_snapshot_id == snapshot_id)
                    .values(metadata={**(metadata or {}), "_stub_interventions": [record]})
                )

    def _baseline(self, plan_id: uuid.UUID) -> None:
        with self.engine.connect() as conn:
            scope = conn.execute(
                select(task_plan.c.evidence_scope_id).where(task_plan.c.plan_id == plan_id)
            ).scalar_one()
        with self.engine.begin() as conn:
            walk = seed_walk(
                conn, self.task_id, scope_id=scope, plan_id=plan_id, status="running"
            ).walk_id
        for step in BASELINE_CHAIN:
            outcome = run_slot(
                self.engine,
                task_id=self.task_id,
                scope_id=scope,
                walk_id=walk,
                component=step,
                plan=self.plan,
                backends=RunnerBackends(search_backends=[]),
            )
            assert outcome.status == "succeeded", step
        with self.engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == walk)
                .values(status="succeeded", ended_at=datetime.now(UTC))
            )

    def slot(self, component: str, backends: RunnerBackends | None = None,
             engine: Engine | None = None) -> Any:
        """Run the walk's next slot of ``component``; returns its last try."""
        return run_slot(
            engine or self.engine,
            task_id=self.task_id,
            scope_id=self.scope_id,
            walk_id=self.walk_id,
            component=component,
            plan=self.plan,
            backends=backends or RunnerBackends(search_backends=[]),
        )

    def rows(self) -> dict[str, int]:
        return task_rows(self.engine, self.task_id)


@pytest.fixture
def walks(engine: Engine) -> Iterator[Callable[[str], Walk]]:
    made: list[Walk] = []

    def make(component: str) -> Walk:
        walk = Walk(engine, component)
        made.append(walk)
        return walk

    yield make
    for walk in made:
        _cleanup(engine, walk.task_id)


#: A run never cut, per step: its rows and its calls (the same for every test of the step).
_never_cut: dict[str, tuple[dict[str, int], int]] = {}


def _clean(walks: Callable[[str], Walk], component: str) -> tuple[dict[str, int], int]:
    if component not in _never_cut:
        walk = walks(component)
        backend, backends = _watched(component)
        assert walk.slot(component, backends).status == "succeeded"
        _never_cut[component] = (walk.rows(), sum(backend.calls.values()))
    return _never_cut[component]


@pytest.mark.parametrize("component", _STEPS)
def test_a_longlist_step_holds_no_connection_during_its_calls(
    held_connections: HeldConnections, walks: Callable[[str], Walk], component: str
) -> None:
    walk = walks(component)
    _, backends = _watched(component, held_connections.sample)
    assert walk.slot(component, backends, engine=held_connections.engine).status == "succeeded"


@pytest.mark.parametrize("component", _STEPS)
def test_a_stop_during_a_longlist_step_s_call_is_not_held_up_by_it(
    walks: Callable[[str], Walk], component: str
) -> None:
    walk = walks(component)
    started, release = threading.Event(), threading.Event()

    def hook() -> None:
        started.set()
        assert release.wait(timeout=60)

    _, backends = _watched(component, hook)
    worker = threading.Thread(target=lambda: walk.slot(component, backends))
    worker.start()
    try:
        assert started.wait(timeout=120)
        began = time.monotonic()
        with walk.engine.begin() as conn:
            cancel_run(walk.engine, conn, task_id=walk.task_id, run_id=walk.walk_id, actor="test")
            events.append(
                conn, task_id=walk.task_id, run_id=None, event_type="test.stop_asked", payload={}
            )
        assert time.monotonic() - began < 5
    finally:
        release.set()
        worker.join(timeout=120)


@pytest.mark.parametrize("component", slow_but(_STEPS, "suggest"))
def test_a_longlist_step_cut_in_its_calls_runs_again_to_the_rows_of_a_run_never_cut(
    walks: Callable[[str], Walk], component: str
) -> None:
    rows, _ = _clean(walks, component)
    walk = walks(component)
    _, cutting = _watched(component, _cut_every_call)
    with pytest.raises(Cut):
        walk.slot(component, cutting)
    _, backends = _watched(component)
    assert walk.slot(component, backends).status == "succeeded"
    assert walk.rows() == rows


# Fast: suggest writes at its end, longlist saves its work before its end.
@pytest.mark.parametrize("component", slow_but(_STEPS, "suggest", "longlist"))
def test_a_longlist_step_cut_before_its_end_runs_again_to_the_rows_of_a_run_never_cut(
    walks: Callable[[str], Walk], component: str
) -> None:
    rows, calls = _clean(walks, component)
    walk = walks(component)
    backend, backends = _watched(component)
    with cut_at(step_io, "store_step_end"), pytest.raises(Cut):
        walk.slot(component, backends)
    assert walk.slot(component, backends).status == "succeeded"
    assert walk.rows() == rows
    # Work saved before the cut is not asked for again.
    expected = calls if component in _SAVED_BEFORE_THE_END else 2 * calls
    assert sum(backend.calls.values()) == expected


@pytest.mark.slow
def test_shortlist_cut_after_its_lost_picks_were_cleared_runs_again_to_the_rows_of_a_run_never_cut(
    walks: Callable[[str], Walk],
) -> None:
    rows, calls = _clean(walks, "shortlist")
    walk = walks("shortlist")
    _, cutting = _watched("shortlist")
    # Its first save clears the lost picks; the second, cut here, saves the picks.
    with cut_at(step_io.StepIO, "write_item", after=1), pytest.raises(Cut):
        walk.slot("shortlist", cutting)
    rerun, backends = _watched("shortlist")
    assert walk.slot("shortlist", backends).status == "succeeded"
    assert walk.rows() == rows
    # No pick was saved, so the rerun asks for them once, as the clean run did.
    assert sum(rerun.calls.values()) == calls


def test_suggest_keeps_the_user_s_own_options_when_its_call_is_cut(
    walks: Callable[[str], Walk],
) -> None:
    walk = walks("suggest")
    _, cutting = _watched("suggest", _cut_every_call)
    with pytest.raises(Cut):
        walk.slot("suggest", cutting)
    with walk.engine.connect() as conn:
        names = sorted(
            conn.execute(select(option.c.name).where(option.c.task_id == walk.task_id)).scalars()
        )
    assert names == ["Wage subsidy", "Youth guarantee"]


# --- the verb add ------------------------------------------------------------


def test_an_added_option_s_status_call_holds_no_connection(
    held_connections: HeldConnections, walks: Callable[[str], Walk]
) -> None:
    walk = walks("add")
    option_id = uuid.uuid4()
    with walk.engine.begin() as conn:
        conn.execute(
            option.insert().values(
                option_id=option_id,
                task_id=walk.task_id,
                name="A youth guarantee",
                description="A job or training for every young person.",
                design={},
                outcomes=[],
                origin="added_by_you",
                state="included",
                secondary_lever_types=[],
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
    backend = Watched(StubReadsBackend(), held_connections.sample)
    _mark_added_status(
        held_connections.engine,
        task_id=walk.task_id,
        option_id=option_id,
        plan_row={"payload": walk.plan.model_dump(mode="json")},
        backends=RunnerBackends(search_backends=[], reads=backend),
    )
    with walk.engine.connect() as conn:
        status = conn.execute(
            select(option.c.status).where(option.c.option_id == option_id)
        ).scalar_one()
    assert status is not None


# --- the intervention profile ------------------------------------------------


def _interventions() -> tuple[Watched, RunnerBackends]:
    backend = Watched(StubInterventionsBackend())
    return backend, RunnerBackends(search_backends=[], interventions=backend)


#: Where the intervention profile is cut: after its first document's record,
#: before its roll-up (every record saved), and as its end is stored.
_PROFILE_CUTS = [
    (extract_module, "_write_doc", 1),
    (extract_module, "_write_rollup", 0),
    (step_io, "store_step_end", 0),
]


def test_the_intervention_profile_holds_no_connection_during_its_calls(
    held_connections: HeldConnections, walks: Callable[[str], Walk]
) -> None:
    walk = walks("extract_interventions")
    backend = Watched(StubInterventionsBackend(), held_connections.sample)
    backends = RunnerBackends(search_backends=[], interventions=backend)
    outcome = walk.slot("extract_interventions", backends, engine=held_connections.engine)
    assert outcome.status == "succeeded"
    assert sum(backend.calls.values()) > 0


@pytest.mark.slow
@pytest.mark.parametrize(
    "cut_point", _PROFILE_CUTS, ids=["after_first_document", "before_the_roll_up", "before_the_end"]
)
def test_the_intervention_profile_cut_and_run_again_matches_a_run_never_cut(
    walks: Callable[[str], Walk], cut_point: tuple[Any, str, int]
) -> None:
    clean_walk = walks("extract_interventions")
    clean, clean_backends = _interventions()
    assert clean_walk.slot("extract_interventions", clean_backends).status == "succeeded"
    walk = walks("extract_interventions")
    cutting, cutting_backends = _interventions()
    owner, name, after = cut_point
    with cut_at(owner, name, after=after), pytest.raises(Cut):
        walk.slot("extract_interventions", cutting_backends)
    rerun, backends = _interventions()
    assert walk.slot("extract_interventions", backends).status == "succeeded"
    assert walk.rows() == clean_walk.rows()
    # One call per document: the documents saved before the cut are not asked again.
    clean_calls = sum(clean.calls.values())
    saved = 1 if name == "_write_doc" else clean_calls
    assert clean_calls > 1
    assert sum(rerun.calls.values()) == clean_calls - saved


# --- inherit -----------------------------------------------------------------


def _inheriting(
    engine: Engine, made: list[uuid.UUID]
) -> list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]]:
    """Two scoping tasks, each linked to one finished Evidence search with two documents."""
    tasks = []
    with engine.begin() as conn:
        source = _Source(conn)
        made.append(source.task_id)
        source.document(conn)
        source.document(conn)
        for _ in range(2):
            target_id, _run = _target(conn)
            made.append(target_id)
            scope_id = seed_scope(conn, target_id)
            source.link_to(conn, target_id)
            tasks.append((target_id, scope_id))
    return [
        (task_id, scope_id, open_walk(engine, task_id=task_id, scope_id=scope_id))
        for task_id, scope_id in tasks
    ]


def _inherit(engine: Engine, task: tuple[uuid.UUID, uuid.UUID, uuid.UUID]) -> Any:
    task_id, scope_id, walk_id = task
    return run_slot(
        engine,
        task_id=task_id,
        scope_id=scope_id,
        walk_id=walk_id,
        component="inherit",
        plan=scoping_plan(),
        backends=RunnerBackends(search_backends=[]),
    )


@pytest.mark.slow
@pytest.mark.parametrize(
    "cut_point",
    [(harness, "inherit_documents"), (step_io, "store_step_end")],
    ids=["in_its_write", "before_the_end"],
)
def test_inherit_cut_and_run_again_matches_a_run_never_cut(
    engine: Engine, cut_point: tuple[Any, str]
) -> None:
    made: list[uuid.UUID] = []
    try:
        clean, cut = _inheriting(engine, made)
        assert _inherit(engine, clean).status == "succeeded"
        assert task_rows(engine, clean[0])["task_source_snapshot"] == 2
        with cut_at(*cut_point), pytest.raises(Cut):
            _inherit(engine, cut)
        assert _inherit(engine, cut).status == "succeeded"
        assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])
    finally:
        # The scoping tasks share their source's documents: their links to
        # them go first, so only the source's cleanup deletes the documents.
        with engine.begin() as conn:
            conn.execute(
                task_source_snapshot.delete().where(task_source_snapshot.c.task_id.in_(made[1:]))
            )
        for task_id in reversed(made):
            _cleanup(engine, task_id)


# --- the verb add's status -----------------------------------------------------


def _added(walk: Walk) -> uuid.UUID:
    option_id = uuid.uuid4()
    with walk.engine.begin() as conn:
        conn.execute(
            option.insert().values(
                option_id=option_id,
                task_id=walk.task_id,
                name="A youth guarantee",
                description="A job or training for every young person.",
                design={},
                outcomes=[],
                origin="added_by_you",
                state="included",
                secondary_lever_types=[],
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
    return option_id


def _mark(walk: Walk, option_id: uuid.UUID, backend: Any) -> None:
    _mark_added_status(
        walk.engine,
        task_id=walk.task_id,
        option_id=option_id,
        plan_row={"payload": walk.plan.model_dump(mode="json")},
        backends=RunnerBackends(search_backends=[], reads=backend),
    )


def _status(walk: Walk, option_id: uuid.UUID) -> Any:
    with walk.engine.connect() as conn:
        return conn.execute(
            select(option.c.status).where(option.c.option_id == option_id)
        ).scalar_one()


@pytest.mark.slow
@pytest.mark.parametrize("cut_point", ["in_the_call", "before_the_write"])
def test_an_added_option_s_status_cut_and_run_again_matches_one_never_cut(
    walks: Callable[[str], Walk], cut_point: str
) -> None:
    clean_walk = walks("add")
    clean = Watched(StubReadsBackend())
    _mark(clean_walk, _added(clean_walk), clean)
    walk = walks("add")
    option_id = _added(walk)
    if cut_point == "in_the_call":
        with pytest.raises(Cut):
            _mark(walk, option_id, Watched(StubReadsBackend(), _cut_every_call))
    else:
        with cut_at(status_module, "ids_of_labels"), pytest.raises(Cut):
            _mark(walk, option_id, Watched(StubReadsBackend()))
    assert _status(walk, option_id) is None
    rerun = Watched(StubReadsBackend())
    _mark(walk, option_id, rerun)
    assert _status(walk, option_id) is not None
    assert walk.rows() == clean_walk.rows()
    # Nothing was saved before the cut: the rerun asks once, as the clean add did.
    assert sum(rerun.calls.values()) == sum(clean.calls.values()) == 1
