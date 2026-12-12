"""The baseline walk's own steps: no connection held while slow, and safe to run again.

Each step runs in a baseline walk as the runner runs it, on the stub backends,
after the steps before it. A cut (a killed worker) stops it at a named point;
the step's slot then runs again, and the task's rows and the stub's calls are
compared with a run that was never cut.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

from policy_atlas.api.run_queue import cancel_run
from policy_atlas.core import events
from policy_atlas.core.embeddings import NO_EMBEDDING_KEY
from policy_atlas.core.schema import evidence_scope, runs, task_source_snapshot
from policy_atlas.options_scoping.assess.first_read import landed_reader
from policy_atlas.options_scoping.baseline import analysts as analysts_module
from policy_atlas.options_scoping.baseline import ledger as ledger_module
from policy_atlas.options_scoping.baseline.ledger_prompt import MeasuresLedgerWire
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads import first_read as first_read_module
from policy_atlas.options_scoping.reads.reads_backend import (
    StubReadsBackend,
    _stub_first_read,
)
from policy_atlas.runtime import step_io
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.runtime.scoping_plan import BASELINE_CHAIN
from tests.helpers import seed_walk
from tests.options_scoping.test_baseline import _row
from tests.options_scoping.test_longlist_steps_rerun import Watched
from tests.runtime.step_checks import (
    Cut,
    HeldConnections,
    cut_at,
    held_connections,
    run_slot,
    slow_but,
    task_rows,
)
from tests.runtime.test_baseline_gate import (
    insert_scoping_plan_row,
    scoping_plan,
    seed_scoping_task,
)
from tests.runtime.test_runner import _cleanup

__all__ = ["held_connections"]

#: The baseline's own steps (the shared Evidence search steps are tested beside them).
_STEPS = [
    "baseline_search_plan",
    "first_read",
    "measures_ledger",
    "baseline_analysts",
    "baseline_write",
]

#: The steps that save each finished item before their end: a stop between
#: those saves and the end costs no second call on the rerun.
_SAVED_BEFORE_THE_END = ("first_read", "measures_ledger", "baseline_analysts")


def _measures_read(messages: list[Any]) -> Any:
    """The stub's first read, its note about the measures in force (so the ledger has notes)."""
    read = _stub_first_read(messages)
    return read.model_copy(
        update={"notes": [note.model_copy(update={"topic": "measures"}) for note in read.notes]}
    )


def _cut_every_call() -> None:
    raise Cut("call cut")


def _backends(hook: Callable[[], None] = lambda: None) -> tuple[Watched, RunnerBackends]:
    backend = Watched(StubReadsBackend(), hook)
    return backend, RunnerBackends(search_backends=[], reads=backend)


class Walk:
    """One scoping task and its running baseline walk, run up to the step under test."""

    def __init__(self, engine: Engine, component: str) -> None:
        self.engine = engine
        self.plan = scoping_plan()
        self.task_id, self.scope_id = seed_scoping_task(engine)
        plan_id = insert_scoping_plan_row(
            engine, task_id=self.task_id, scope_id=self.scope_id, plan=self.plan
        )
        with engine.begin() as conn:
            self.walk_id = seed_walk(
                conn, self.task_id, scope_id=self.scope_id, plan_id=plan_id, status="running"
            ).walk_id
        reads = RunnerBackends(search_backends=[], reads=StubReadsBackend(_measures_read))
        for step in BASELINE_CHAIN[: BASELINE_CHAIN.index(component)]:
            assert self.slot(step, reads).status == "succeeded", step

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
    made: list[uuid.UUID] = []

    def make(component: str) -> Walk:
        walk = Walk(engine, component)
        made.append(walk.task_id)
        return walk

    yield make
    for task_id in made:
        _cleanup(engine, task_id)


_never_cut: dict[str, tuple[dict[str, int], int]] = {}


def _clean(walks: Callable[[str], Walk], component: str) -> tuple[dict[str, int], int]:
    if component not in _never_cut:
        walk = walks(component)
        backend, backends = _backends()
        assert walk.slot(component, backends).status == "succeeded"
        _never_cut[component] = (walk.rows(), sum(backend.calls.values()))
    return _never_cut[component]


def _one_at_a_time(monkeypatch: pytest.MonkeyPatch, component: str) -> None:
    """Run a step's calls one after another.

    Each finished item is saved on a short transaction of its own while the
    other workers' calls may still run; the pool count would see that save.
    One at a time, a sample sees only what is held across the call itself.
    """
    if component == "first_read":
        monkeypatch.setattr(first_read_module, "FIRST_READ_WIDTH", 1)
    if component == "baseline_analysts":
        monkeypatch.setattr(
            analysts_module,
            "ThreadPoolExecutor",
            lambda max_workers, **kwargs: ThreadPoolExecutor(max_workers=1, **kwargs),
        )


@pytest.mark.parametrize("component", _STEPS)
def test_a_baseline_step_holds_no_connection_during_its_calls(
    held_connections: HeldConnections,
    walks: Callable[[str], Walk],
    monkeypatch: pytest.MonkeyPatch,
    component: str,
) -> None:
    walk = walks(component)
    _one_at_a_time(monkeypatch, component)
    _, backends = _backends(held_connections.sample)
    assert walk.slot(component, backends, engine=held_connections.engine).status == "succeeded"


@pytest.mark.parametrize("component", ["measures_ledger", "baseline_write"])
def test_a_stop_during_a_baseline_step_s_call_is_not_held_up_by_it(
    walks: Callable[[str], Walk], component: str
) -> None:
    walk = walks(component)
    started, release = threading.Event(), threading.Event()

    def hook() -> None:
        started.set()
        assert release.wait(timeout=60)

    _, backends = _backends(hook)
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


@pytest.mark.parametrize("component", slow_but(_STEPS, "baseline_search_plan"))
def test_a_baseline_step_cut_in_its_calls_runs_again_to_the_rows_of_a_run_never_cut(
    walks: Callable[[str], Walk], component: str
) -> None:
    rows, _ = _clean(walks, component)
    walk = walks(component)
    _, cutting = _backends(_cut_every_call)
    with pytest.raises(Cut):
        walk.slot(component, cutting)
    assert walk.slot(component).status == "succeeded"
    assert walk.rows() == rows


# Fast: the search plan writes at its end, the first read saves each read before its end.
@pytest.mark.parametrize("component", slow_but(_STEPS, "baseline_search_plan", "first_read"))
def test_a_baseline_step_cut_before_its_end_runs_again_to_the_rows_of_a_run_never_cut(
    walks: Callable[[str], Walk], component: str
) -> None:
    rows, calls = _clean(walks, component)
    walk = walks(component)
    backend, backends = _backends()
    with cut_at(step_io, "store_step_end"), pytest.raises(Cut):
        walk.slot(component, backends)
    assert walk.slot(component, backends).status == "succeeded"
    assert walk.rows() == rows
    # Work saved before the cut is not asked for again.
    expected = calls if component in _SAVED_BEFORE_THE_END else 2 * calls
    assert sum(backend.calls.values()) == expected


#: Where each step saves one finished item: cut at the second save, so the
#: first item is saved and the others are not.
_ITEM_SAVES: dict[str, tuple[Any, str]] = {
    "first_read": (first_read_module, "_settle"),
    "measures_ledger": (ledger_module, "_store_part"),
    "baseline_analysts": (analysts_module, "store_paper"),
}


@pytest.mark.slow
@pytest.mark.parametrize("component", list(_ITEM_SAVES))
def test_a_baseline_step_cut_after_its_first_item_was_saved_asks_only_for_the_others_again(
    walks: Callable[[str], Walk], monkeypatch: pytest.MonkeyPatch, component: str
) -> None:
    # One document per ledger part, so the ledger has several parts.
    monkeypatch.setattr(ledger_module, "LEDGER_BATCH_DOCUMENTS", 1)
    clean_walk = walks(component)
    clean, clean_backends = _backends()
    assert clean_walk.slot(component, clean_backends).status == "succeeded"
    walk = walks(component)
    cutting, cutting_backends = _backends()
    owner, name = _ITEM_SAVES[component]
    with cut_at(owner, name, after=1), pytest.raises(Cut):
        walk.slot(component, cutting_backends)
    rerun, backends = _backends()
    assert walk.slot(component, backends).status == "succeeded"
    assert walk.rows() == clean_walk.rows()
    # Each item is one call: the rerun asks for every item but the one saved.
    clean_calls = sum(clean.calls.values())
    assert clean_calls > 1
    assert sum(rerun.calls.values()) == clean_calls - 1


@pytest.mark.slow
def test_a_landed_reader_cut_after_its_first_read_leaves_the_step_only_the_others(
    walks: Callable[[str], Walk],
) -> None:
    rows, calls = _clean(walks, "first_read")
    walk = walks("first_read")
    with walk.engine.connect() as conn:
        ingest_run = conn.execute(
            select(runs.c.run_id)
            .where(runs.c.capability_run_id == walk.walk_id)
            .where(runs.c.component == "ingest_full_text")
        ).scalar_one()
        scope = conn.execute(
            select(evidence_scope.c.intent, evidence_scope.c.context).where(
                evidence_scope.c.evidence_scope_id == walk.scope_id
            )
        ).one()
        documents = set(
            conn.execute(
                select(task_source_snapshot.c.task_source_snapshot_id).where(
                    task_source_snapshot.c.task_id == walk.task_id
                )
            ).scalars()
        )
        landed, landed_backends = _backends()
        reader = landed_reader(
            conn,
            task_id=walk.task_id,
            run_id=ingest_run,
            # An Options scoping walk embeds nothing: its reader starts.
            context=ScopeContext(
                scope_id=walk.scope_id,
                intent=scope.intent,
                context={**scope.context, NO_EMBEDDING_KEY: True},
            ),
            backend=landed_backends.reads,  # type: ignore[arg-type]
            connect=walk.engine.begin,
        )
    assert reader is not None
    # The worker dies as the reader saves its second read: the first is kept.
    with cut_at(first_read_module, "_settle", after=1):
        reader.hand(documents)
        reader.finish()
    assert sum(landed.calls.values()) == calls
    rerun, backends = _backends()
    assert walk.slot("first_read", backends).status == "succeeded"
    assert walk.rows() == rows
    assert sum(rerun.calls.values()) == calls - 1


def _ledger_backends() -> tuple[Watched, RunnerBackends]:
    """Reads whose every ledger part finds one measure, so the ledger has rows to merge."""
    row = _row("Youth Guarantee", [], [])
    reads = StubReadsBackend(
        answers={"measures_ledger_part": lambda _m: MeasuresLedgerWire(measures=[row])}
    )
    backend = Watched(reads)
    return backend, RunnerBackends(search_backends=[], reads=backend)


@pytest.mark.slow
def test_a_ledger_cut_after_its_last_part_asks_only_for_the_merge_again(
    walks: Callable[[str], Walk], monkeypatch: pytest.MonkeyPatch
) -> None:
    # One document per ledger part, so the ledger has several parts.
    monkeypatch.setattr(ledger_module, "LEDGER_BATCH_DOCUMENTS", 1)
    clean_walk = walks("measures_ledger")
    clean, clean_backends = _ledger_backends()
    assert clean_walk.slot("measures_ledger", clean_backends).status == "succeeded"
    walk = walks("measures_ledger")
    cutting, cutting_backends = _ledger_backends()
    # Every part is saved; the worker dies as the merge call is written.
    with cut_at(ledger_module, "build_ledger_merge_messages"), pytest.raises(Cut):
        walk.slot("measures_ledger", cutting_backends)
    rerun, backends = _ledger_backends()
    assert walk.slot("measures_ledger", backends).status == "succeeded"
    assert walk.rows() == clean_walk.rows()
    # The cut attempt asked for every part, the rerun for the merge alone.
    parts, merges = sum(cutting.calls.values()), sum(rerun.calls.values())
    assert parts > 1 and merges > 0
    assert parts + merges == sum(clean.calls.values())
