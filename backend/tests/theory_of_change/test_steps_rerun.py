"""The theory-of-change steps: no connection held while slow, and safe to run again.

A walk runs as the worker runs it up to the step under test, where a cut (a
killed worker) stops it before the step does anything. The step's slot then
runs again as a resumed walk would: on one task straight through, and on a
second task first cut at a named point and then run again. The two tasks'
rows and events and the model calls are compared.
"""

from __future__ import annotations

import contextlib
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api.run_queue import cancel_run
from policy_atlas.core import events
from policy_atlas.core.embeddings import EMBEDDING_DIMENSIONS, StubEmbeddingBackend
from policy_atlas.core.schema import capability_run, event_log, toc_item_evidence
from policy_atlas.evidence_search.sourcing import acquire as acquire_module
from policy_atlas.runtime import harness, step_io
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.theory_of_change import store
from policy_atlas.theory_of_change.backend import StubTocBackend
from policy_atlas.theory_of_change.check import judge as judge_module
from tests.helpers import delete_task_data, now
from tests.runtime.step_checks import (
    Cut,
    HeldConnections,
    cut_at,
    held_connections,
    run_slot,
    task_rows,
)
from tests.theory_of_change.test_check_steps import _Conditions, _Discovers, _Unverifiable
from tests.theory_of_change.test_seminal import _Citing
from tests.theory_of_change.test_walks import Records, _start, seed_toc, toc_plan

__all__ = ["held_connections"]

Walk = tuple[uuid.UUID, uuid.UUID, uuid.UUID]


def hooked(base: type[StubTocBackend], hook: Callable[[str], None]) -> Any:
    """A stub of class ``base`` that runs ``hook(call name)`` at the start of every model call."""

    class Hooked(base):  # type: ignore[valid-type, misc]
        def _next(self, name: str, inputs: dict[str, Any]) -> Any:
            hook(name)
            return super()._next(name, inputs)

    return Hooked()


@pytest.fixture
def walks(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Walk]]:
    """Walks stopped just before one step; each task is removed after the test.

    The walk's worker thread has ended once ``_start`` returns (the cut ends
    it), so its rows are marked ended and deleted with no walk still live.
    """
    made: list[uuid.UUID] = []

    def make(step: str, backends: RunnerBackends) -> Walk:
        task_id, plan_row = seed_toc(engine)
        made.append(task_id)
        original = harness._TOC_STEPS[step]

        def stopped(*args: Any, **kwargs: Any) -> Any:
            raise Cut(f"stopped before {step}")

        monkeypatch.setitem(harness._TOC_STEPS, step, stopped)
        try:
            _start(engine, task_id, plan_row, backends)
        finally:
            monkeypatch.setitem(harness._TOC_STEPS, step, original)
        with engine.connect() as conn:
            walk = conn.execute(
                select(capability_run.c.capability_run_id, capability_run.c.evidence_scope_id)
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.parent_capability_run_id.is_(None))
                .where(capability_run.c.status == "running")
            ).one()
        return task_id, walk.evidence_scope_id, walk.capability_run_id

    yield make
    for task_id in made:
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.status.in_(("running", "queued")))
                .values(status="interrupted", ended_at=now())
            )
            delete_task_data(conn, task_id)


class _OneVector(StubEmbeddingBackend):
    """Every text gets one vector, so the nearest documents keep the walk's own order.

    The stub search gives each document a random title, and the hash stub
    embeds that title: two tasks would rank their shared pools differently,
    pick different documents and screen a different number.
    """

    def embed_texts(self, texts: list[str], *, kind: Any = "document") -> list[list[float]]:
        return [[1.0] * EMBEDDING_DIMENSIONS for _ in texts]


def _backends(toc: Any, search: Any = None) -> RunnerBackends:
    return RunnerBackends(search_backends=[search or Records()], toc=toc, embedding=_OneVector())


def _slot(engine: Engine, walk: Walk, step: str, toc: Any, search: Any = None) -> Any:
    task_id, scope_id, walk_id = walk
    return run_slot(
        engine,
        task_id=task_id,
        scope_id=scope_id,
        walk_id=walk_id,
        component=step,
        plan=toc_plan(),
        backends=_backends(toc, search),
    )


#: Each step, the stub that makes it call a model, and the search backend its walk needs.
_STEPS: dict[str, tuple[type[StubTocBackend], Callable[[], Any]]] = {
    "toc_draft": (StubTocBackend, Records),
    "toc_select": (StubTocBackend, _Citing),
    "toc_search_new": (_Discovers, Records),
    "toc_discover": (StubTocBackend, Records),
    "toc_merge": (StubTocBackend, Records),
    "toc_judge": (StubTocBackend, Records),
    "toc_search_again": (_Unverifiable, Records),
    "toc_figures": (StubTocBackend, Records),
    "toc_choose": (_Conditions, Records),
    "toc_summarise": (StubTocBackend, Records),
    "toc_report": (StubTocBackend, Records),
}


@contextlib.contextmanager
def _writes_apart(sample: Callable[[], None]) -> Iterator[Callable[[], None]]:
    """``sample`` that never runs while the step saves an item.

    A step may save one finished item (a judged link, a figure check) while
    other calls are still in flight; that short write is the step's, not the
    call's. Samples and those writes take turns.
    """
    lock = threading.Lock()
    link_write = judge_module._LinkWriter.write
    item_write = step_io.StepIO.write

    def locked_link_write(self: Any, *args: Any, **kwargs: Any) -> None:
        with lock:
            link_write(self, *args, **kwargs)

    @contextlib.contextmanager
    def locked_item_write(self: Any) -> Iterator[Any]:
        with lock, item_write(self) as conn:
            yield conn

    def locked_sample() -> None:
        with lock:
            sample()

    judge_module._LinkWriter.write = locked_link_write  # type: ignore[method-assign]
    step_io.StepIO.write = locked_item_write  # type: ignore[method-assign]
    try:
        yield locked_sample
    finally:
        judge_module._LinkWriter.write = link_write  # type: ignore[method-assign]
        step_io.StepIO.write = item_write  # type: ignore[method-assign]


# --- no connection held while slow ---------------------------------------------


@pytest.mark.parametrize("step", list(_STEPS))
def test_a_step_holds_no_connection_during_its_slow_calls(
    engine: Engine,
    held_connections: HeldConnections,
    walks: Callable[..., Walk],
    step: str,
) -> None:
    base, search = _STEPS[step]
    walk = walks(step, _backends(base(), search()))
    seen: list[str] = []
    with _writes_apart(held_connections.sample) as sample:

        def hook(name: str) -> None:
            seen.append(name)
            sample()

        lookups = search()
        if step == "toc_select":
            # The seminal works lookup is slow too.
            original = lookups.lookup_ids

            def lookup_ids(*args: Any, **kwargs: Any) -> Any:
                hook("lookup_ids")
                return original(*args, **kwargs)

            lookups.lookup_ids = lookup_ids
        outcome = _slot(held_connections.engine, walk, step, hooked(base, hook), lookups)
    assert outcome.status == "succeeded"
    assert seen, f"{step} made no slow call"


# --- a stop during a slow step --------------------------------------------------


@pytest.mark.parametrize("step", ["toc_select", "toc_judge", "toc_report"])
def test_a_stop_during_a_slow_step_is_not_held_up_by_it(
    engine: Engine, walks: Callable[..., Walk], step: str
) -> None:
    base, search = _STEPS[step]
    task_id, scope_id, walk_id = walk = walks(step, _backends(base(), search()))
    started, release = threading.Event(), threading.Event()

    def hold(_name: str) -> None:
        started.set()
        assert release.wait(timeout=30)

    worker = threading.Thread(
        target=lambda: _slot(engine, walk, step, hooked(base, hold), search())
    )
    worker.start()
    try:
        assert started.wait(timeout=60)
        began = time.monotonic()
        with engine.begin() as conn:
            cancel_run(engine, conn, task_id=task_id, run_id=walk_id, actor="test")
            events.append(
                conn, task_id=task_id, run_id=None, event_type="test.stop_asked", payload={}
            )
        assert time.monotonic() - began < 5
    finally:
        release.set()
        worker.join(timeout=60)
    assert not worker.is_alive()


# --- cut, then run again ------------------------------------------------------


class _Calls:
    """Counts the model calls by name; ``cut`` makes the named call raise :class:`Cut`."""

    def __init__(self, cut: str | None = None, after: int = 0) -> None:
        self.cut, self.after = cut, after
        self.counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def __call__(self, name: str) -> None:
        with self._lock:
            if name == self.cut and self.counts.get(name, 0) >= self.after:
                raise Cut(f"{name} cut")
            self.counts[name] = self.counts.get(name, 0) + 1

    def disarm(self) -> None:
        self.cut = None


def _frames_left_out(rows: dict[str, int]) -> dict[str, int]:
    """The report's live frames: a cut attempt's frames stay under its own run id."""
    return {k: v for k, v in rows.items() if not k.startswith("event:artefact.")}


def _cut_and_run_again(
    engine: Engine,
    walks: Callable[..., Walk],
    step: str,
    cut: Callable[[_Calls], contextlib.AbstractContextManager[Any]],
) -> tuple[_Calls, _Calls, Walk, Walk]:
    """Run ``step`` on a clean walk, and on a second walk cut by ``cut`` then run again."""
    base, search = _STEPS[step]
    clean, other = (
        walks(step, _backends(base(), search())),
        walks(step, _backends(base(), search())),
    )
    clean_calls = _Calls()
    assert _slot(engine, clean, step, hooked(base, clean_calls), search()).status == "succeeded"
    calls = _Calls()
    backend = hooked(base, calls)
    with cut(calls), pytest.raises(Cut):
        _slot(engine, other, step, backend, search())
    calls.disarm()
    assert _slot(engine, other, step, backend, search()).status == "succeeded"
    assert _frames_left_out(task_rows(engine, other[0])) == _frames_left_out(
        task_rows(engine, clean[0])
    )
    return clean_calls, calls, clean, other


def _during(name: str, after: int = 0) -> Callable[[_Calls], Any]:
    """Cut at the ``after + 1``-th model call ``name``."""

    @contextlib.contextmanager
    def cut(calls: _Calls) -> Iterator[None]:
        calls.cut, calls.after = name, after
        yield

    return cut


def _at(owner: Any, attribute: str, after: int = 0) -> Callable[[_Calls], Any]:
    """Cut when ``owner.attribute`` is called the ``after + 1``-th time."""
    return lambda _calls: cut_at(owner, attribute, after=after)


#: Cut after the step's own writes committed, before its end transaction.
_BEFORE_THE_END = _at(step_io.StepIO, "end")


@pytest.mark.parametrize(
    ("step", "cut"),
    [
        ("toc_draft", _during("draft")),
        ("toc_draft", _BEFORE_THE_END),
        ("toc_select", _during("pick")),
        ("toc_select", _BEFORE_THE_END),
        ("toc_search_new", _BEFORE_THE_END),
        ("toc_discover", _during("discover")),
        ("toc_discover", _BEFORE_THE_END),
        ("toc_merge", _during("merge")),
        ("toc_merge", _BEFORE_THE_END),
        ("toc_judge", _BEFORE_THE_END),
        ("toc_figures", _BEFORE_THE_END),
        ("toc_choose", _during("choose")),
        ("toc_choose", _BEFORE_THE_END),
        ("toc_summarise", _during("summarise")),
        ("toc_summarise", _BEFORE_THE_END),
        ("toc_report", _during("theory_verdict")),
        ("toc_report", _during("report")),
        ("toc_report", _BEFORE_THE_END),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_a_step_cut_and_run_again_matches_a_step_never_cut(
    engine: Engine, walks: Callable[..., Walk], step: str, cut: Any
) -> None:
    _cut_and_run_again(engine, walks, step, cut)


def test_select_cut_after_the_seminal_works_were_stored_does_not_look_them_up_again(
    engine: Engine, walks: Callable[..., Walk], monkeypatch: pytest.MonkeyPatch
) -> None:
    searches: list[_Citing] = []

    def citing() -> _Citing:
        searches.append(_Citing())
        return searches[-1]

    monkeypatch.setitem(_STEPS, "toc_select", (StubTocBackend, citing))
    clean_calls, calls, _clean, _other = _cut_and_run_again(
        engine, walks, "toc_select", _at(acquire_module, "embed_acquired")
    )
    # The walks' own searches, then the clean slot, the cut slot and its rerun.
    clean_slot, cut_slot, rerun = searches[-3:]
    assert len(clean_slot.lookups) == 1
    assert len(cut_slot.lookups) == 1 and not rerun.lookups
    # The picks were not made before the cut, so they are made once, on the rerun.
    assert calls.counts.get("pick") == clean_calls.counts.get("pick")


def _judge_changes(engine: Engine, task_id: uuid.UUID, step: str) -> int:
    with engine.connect() as conn:
        return len(
            conn.execute(
                select(event_log.c.event_id)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type == store.TOC_CHANGED_EVENT)
                .where(event_log.c.payload["step"].astext == step)
            ).all()
        )


def _judged(engine: Engine, task_id: uuid.UUID) -> list[tuple[Any, Any]]:
    with engine.connect() as conn:
        return [
            (row.link_id, row.task_source_snapshot_id)
            for row in conn.execute(
                select(
                    toc_item_evidence.c.link_id, toc_item_evidence.c.task_source_snapshot_id
                ).where(toc_item_evidence.c.task_id == task_id)
            )
        ]


def test_judge_cut_after_a_link_was_saved_judges_only_the_others_again(
    engine: Engine, walks: Callable[..., Walk]
) -> None:
    clean_calls, calls, clean, other = _cut_and_run_again(
        engine, walks, "toc_judge", _at(judge_module._LinkWriter, "write", after=1)
    )
    # No link verdict twice, and one change record, as in the run never cut.
    judged = _judged(engine, other[0])
    assert len(judged) == len(set(judged)) == len(_judged(engine, clean[0]))
    assert _judge_changes(engine, other[0], "toc_judge") == 1
    # The link saved before the cut was not judged again.
    assert calls.counts["judge"] < 2 * clean_calls.counts["judge"]


def test_search_again_cut_after_its_picks_were_saved_does_not_pick_again(
    engine: Engine, walks: Callable[..., Walk]
) -> None:
    clean_calls, calls, _clean, other = _cut_and_run_again(
        engine, walks, "toc_search_again", _at(judge_module._LinkWriter, "write")
    )
    assert clean_calls.counts.get("pick", 0) > 0
    assert calls.counts.get("pick", 0) == clean_calls.counts["pick"]
    judged = _judged(engine, other[0])
    assert len(judged) == len(set(judged))


def test_search_again_cut_after_a_link_was_saved_judges_only_the_others_again(
    engine: Engine, walks: Callable[..., Walk]
) -> None:
    clean_calls, calls, _clean, other = _cut_and_run_again(
        engine, walks, "toc_search_again", _at(judge_module._LinkWriter, "write", after=1)
    )
    judged = _judged(engine, other[0])
    assert len(judged) == len(set(judged))
    assert calls.counts["judge"] < 2 * clean_calls.counts["judge"]


def test_figures_cut_after_a_judgement_was_saved_asks_only_for_the_others_again(
    engine: Engine, walks: Callable[..., Walk]
) -> None:
    clean_calls, calls, _clean, _other = _cut_and_run_again(
        engine, walks, "toc_figures", _at(step_io.StepIO, "write", after=1)
    )
    assert clean_calls.counts["figures"] > 1
    # The judgement saved before the cut is not asked about again.
    assert calls.counts["figures"] < 2 * clean_calls.counts["figures"]


# --- a caught failure -----------------------------------------------------------


def test_a_step_failing_after_its_call_leaves_no_partial_work(
    engine: Engine, walks: Callable[..., Walk], monkeypatch: pytest.MonkeyPatch
) -> None:
    failing = walks("toc_merge", _backends(StubTocBackend()))
    before = task_rows(engine, failing[0])
    original = store.record

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the change record could not be written")

    monkeypatch.setattr(store, "record", fail)
    outcome = _slot(engine, failing, "toc_merge", StubTocBackend())
    monkeypatch.setattr(store, "record", original)
    assert outcome.status == "failed"
    assert task_rows(engine, failing[0]) == before
