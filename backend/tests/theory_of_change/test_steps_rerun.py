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
from sqlalchemy import func, select, update
from sqlalchemy.engine import Engine

from policy_atlas.api.run_queue import cancel_run, execute_claim, queue_run
from policy_atlas.api.toc_start import start_scope
from policy_atlas.core import events
from policy_atlas.core.embeddings import EMBEDDING_DIMENSIONS, StubEmbeddingBackend
from policy_atlas.core.schema import (
    capability_run,
    event_log,
    source_snapshot,
    task_source_snapshot,
    toc_item_evidence,
)
from policy_atlas.evidence_search.sourcing import acquire as acquire_module
from policy_atlas.runtime import harness, step_io
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.runtime.worker import Worker, WorkerConfig
from policy_atlas.theory_of_change import store
from policy_atlas.theory_of_change.backend import StubTocBackend
from policy_atlas.theory_of_change.check import judge as judge_module
from policy_atlas.theory_of_change.check import selecting as selecting_module
from tests.helpers import delete_task_data, now, run_queued
from tests.runtime.step_checks import (
    Cut,
    HeldConnections,
    cut_at,
    held_connections,
    run_slot,
    slow_but,
    task_rows,
)
from tests.theory_of_change.test_check_steps import (
    _Conditions,
    _Discovers,
    _summary,
    _Unverifiable,
)
from tests.theory_of_change.test_seminal import _Citing
from tests.theory_of_change.test_walks import Records, seed_toc, toc_plan

__all__ = ["held_connections"]

Walk = tuple[uuid.UUID, uuid.UUID, uuid.UUID]


def hooked(base: type[StubTocBackend], hook: Callable[[str], None]) -> Any:
    """A stub of class ``base`` that runs ``hook(call name)`` at the start of every model call."""

    class Hooked(base):  # type: ignore[valid-type, misc]
        def _next(self, name: str, inputs: dict[str, Any]) -> Any:
            hook(name)
            return super()._next(name, inputs)

    return Hooked()


def _stopped_walks(
    engine: Engine, made: list[uuid.UUID], step: str, *backends: RunnerBackends
) -> list[Walk]:
    """Walks run side by side by one worker, each stopped just before ``step``.

    One walk per ``backends``, each on its own: a stub that counts its calls
    counts only its own walk's. Each task is started as the Start button does
    (its draft, then the check that follows it) and added to ``made`` as it is
    seeded. A walk's thread has ended once this returns (the cut ends it).
    """
    seeded = [seed_toc(engine) for _ in backends]
    made.extend(task_id for task_id, _ in seeded)
    with engine.begin() as conn:
        for task_id, plan_row in seeded:
            queue_run(
                conn,
                task_id=task_id,
                evidence_scope_id=start_scope(conn, task_id=task_id, plan_row=plan_row),
                plan_row=plan_row,
                started_by="test-user",
                start_surface="start",
            )
    original = harness._TOC_STEPS[step]

    def stopped(*args: Any, **kwargs: Any) -> Any:
        raise Cut(f"stopped before {step}")

    harness._TOC_STEPS[step] = stopped
    by_task = {task_id: own for (task_id, _), own in zip(seeded, backends, strict=True)}
    worker = Worker(
        engine,
        WorkerConfig(cap=len(backends), ceiling=100),
        execute=lambda w, claim: execute_claim(
            w, claim, backends=by_task[claim.task_id], run_resume=False
        ),
        heartbeat_engine=engine,
    )
    worker.register()
    try:
        run_queued(worker, *by_task)
    finally:
        worker.stop()
        harness._TOC_STEPS[step] = original
    walks: list[Walk] = []
    with engine.connect() as conn:
        for task_id, _ in seeded:
            walk = conn.execute(
                select(capability_run.c.capability_run_id, capability_run.c.evidence_scope_id)
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.parent_capability_run_id.is_(None))
                .where(capability_run.c.status == "running")
            ).one()
            walks.append((task_id, walk.evidence_scope_id, walk.capability_run_id))
    return walks


def _remove(engine: Engine, task_ids: list[uuid.UUID]) -> None:
    """Mark the tasks' walks ended and delete the tasks."""
    for task_id in task_ids:
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.status.in_(("running", "queued")))
                .values(status="interrupted", ended_at=now())
            )
            delete_task_data(conn, task_id)


class Walks:
    """``walks(step, *backends)``: walks stopped before one step, removed with the owner.

    Attributes:
        made: The tasks made, removed when the fixture that owns them ends.
    """

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.made: list[uuid.UUID] = []

    def __call__(self, step: str, *backends: RunnerBackends) -> list[Walk]:
        return _stopped_walks(self.engine, self.made, step, *backends)


@pytest.fixture
def walks(engine: Engine) -> Iterator[Walks]:
    """Walks stopped just before one step; each task is removed after the test."""
    made = Walks(engine)
    yield made
    _remove(engine, made.made)


#: A step's clean run: its model calls and its walk, after the step ran once uncut.
CleanRun = tuple["_Calls", Walk]


@pytest.fixture(scope="module")
def clean_runs(engine: Engine) -> Iterator[dict[str, CleanRun]]:
    """Each step's clean run, made once and shared by the cuts of that step.

    A clean run is only read after its step ran: the cut runs compare
    their rows and model calls with it.
    """
    runs: dict[str, CleanRun] = {}
    yield runs
    _remove(engine, [walk[0] for _, walk in runs.values()])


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
    item_write = step_io.StepIO.write_item

    def locked_link_write(self: Any, *args: Any, **kwargs: Any) -> None:
        with lock:
            link_write(self, *args, **kwargs)

    def locked_item_write(self: Any, write: Any) -> Any:
        with lock:
            return item_write(self, write)

    def locked_sample() -> None:
        with lock:
            sample()

    judge_module._LinkWriter.write = locked_link_write  # type: ignore[method-assign]
    step_io.StepIO.write_item = locked_item_write  # type: ignore[method-assign]
    try:
        yield locked_sample
    finally:
        judge_module._LinkWriter.write = link_write  # type: ignore[method-assign]
        step_io.StepIO.write_item = item_write  # type: ignore[method-assign]


# --- no connection held while slow ---------------------------------------------


@pytest.mark.parametrize("step", list(_STEPS))
def test_a_step_holds_no_connection_during_its_slow_calls(
    engine: Engine,
    held_connections: HeldConnections,
    walks: Walks,
    step: str,
) -> None:
    base, search = _STEPS[step]
    [walk] = walks(step, _backends(base(), search()))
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
    engine: Engine, walks: Walks, step: str
) -> None:
    base, search = _STEPS[step]
    [walk] = walks(step, _backends(base(), search()))
    task_id, _scope_id, walk_id = walk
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
        #: The counts when the cut was disarmed: what the cut attempt asked.
        self.at_cut: dict[str, int] = {}
        #: The link judgements the cut attempt saved.
        self.judged_at_cut = 0
        self._lock = threading.Lock()

    def __call__(self, name: str) -> None:
        with self._lock:
            if name == self.cut and self.counts.get(name, 0) >= self.after:
                raise Cut(f"{name} cut")
            self.counts[name] = self.counts.get(name, 0) + 1

    def disarm(self, *, judged: int = 0) -> None:
        self.cut = None
        self.at_cut = dict(self.counts)
        self.judged_at_cut = judged

    def rerun(self, name: str) -> int:
        """How many ``name`` calls the run after the cut made."""
        return self.counts.get(name, 0) - self.at_cut.get(name, 0)


def _frames_left_out(rows: dict[str, int]) -> dict[str, int]:
    """The report's live frames: a cut attempt's frames stay under its own run id."""
    return {k: v for k, v in rows.items() if not k.startswith("event:artefact.")}


def _cut_and_run_again(
    engine: Engine,
    walks: Walks,
    step: str,
    cut: Callable[[_Calls], contextlib.AbstractContextManager[Any]],
    clean_runs: dict[str, CleanRun] | None = None,
) -> tuple[_Calls, _Calls, Walk, Walk]:
    """Run ``step`` on a clean walk, and on a second walk cut by ``cut`` then run again.

    With ``clean_runs``, the step's clean run is made once and shared.
    """
    base, search = _STEPS[step]
    if clean_runs is not None and step in clean_runs:
        clean_calls, clean = clean_runs[step]
        [other] = walks(step, _backends(base(), search()))
    else:
        clean, other = walks(step, _backends(base(), search()), _backends(base(), search()))
        clean_calls = _Calls()
        assert _slot(engine, clean, step, hooked(base, clean_calls), search()).status == "succeeded"
        if clean_runs is not None:
            walks.made.remove(clean[0])  # the module's now, not the test's
            clean_runs[step] = (clean_calls, clean)
    calls = _Calls()
    backend = hooked(base, calls)
    judged_before = len(_judged(engine, other[0]))
    with cut(calls), pytest.raises(Cut):
        _slot(engine, other, step, backend, search())
    calls.disarm(judged=len(_judged(engine, other[0])) - judged_before)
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

    cut.during = True  # type: ignore[attr-defined]
    return cut


def _at(owner: Any, attribute: str, after: int = 0) -> Callable[[_Calls], Any]:
    """Cut when ``owner.attribute`` is called the ``after + 1``-th time."""
    return lambda _calls: cut_at(owner, attribute, after=after)


#: Cut after the step's own writes committed, before its end transaction.
_BEFORE_THE_END = _at(step_io.StepIO, "end")

#: The steps whose work is all saved before their end transaction: cut there,
#: the rerun asks for nothing again. The judge saves its links' judgements
#: before its end, but its programme judgements only in it.
_ALL_SAVED_BEFORE_THE_END = frozenset(
    {"toc_select", "toc_search_new", "toc_discover", "toc_merge", "toc_choose", "toc_figures"}
)


def _rerun_calls_expected(step: str, cut: Any, clean: _Calls, calls: _Calls) -> dict[str, int]:
    """What the rerun asks for: everything but what was saved before the cut."""
    if getattr(cut, "during", False):
        return dict(clean.counts)  # cut in a call: nothing was saved
    if step in _ALL_SAVED_BEFORE_THE_END:
        return {name: 0 for name in clean.counts}
    if step == "toc_judge":
        return {"judge": clean.counts["judge"] - calls.judged_at_cut}
    return dict(clean.counts)  # the step's work is in its end transaction


#: Each step cut at a model call or before its end transaction. The fast lane keeps the
#: draft (it writes all at its end); the judge's own test below keeps a step that saves
#: each item before its end. The full suite runs every case.
_CUTS = [
    ("toc_draft", _during("draft")),
    ("toc_draft", _BEFORE_THE_END),
    ("toc_select", _during("pick")),
    ("toc_select", _BEFORE_THE_END),
    ("toc_search_new", _during("pick")),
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
]


@pytest.mark.parametrize(
    ("step", "cut"),
    slow_but(_CUTS, *_CUTS[:2]),
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_a_step_cut_and_run_again_matches_a_step_never_cut(
    engine: Engine, walks: Walks, clean_runs: dict[str, CleanRun], step: str, cut: Any
) -> None:
    clean_calls, calls, _clean, _other = _cut_and_run_again(engine, walks, step, cut, clean_runs)
    # No second call for anything saved before the cut.
    assert {name: calls.rerun(name) for name in clean_calls.counts} == _rerun_calls_expected(
        step, cut, clean_calls, calls
    )


# Slow: a step that saves each item before its end; the judge's test keeps that kind fast.
@pytest.mark.slow
def test_select_cut_after_the_seminal_works_were_stored_does_not_look_them_up_again(
    engine: Engine, walks: Walks, monkeypatch: pytest.MonkeyPatch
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


class _NoAbstracts(_Citing):
    """Records as :class:`_Citing` gives them, each with a DOI and no abstract."""

    def search(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                **record,
                "abstract_inverted_index": None,
                "doi": f"10.1/{record['id'].rsplit('/', 1)[-1]}",
            }
            for record in super().search(query, **kwargs)
        ]


class _LiveToc(StubTocBackend):
    """The stub, marked live: the select step then fills missing abstracts from Crossref."""

    mode = "live"


# Slow: a step that saves each item before its end; the judge's test keeps that kind fast.
@pytest.mark.slow
def test_select_cut_after_its_crossref_abstracts_were_saved_asks_crossref_nothing_again(
    engine: Engine, walks: Walks, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[list[str]] = []

    def crossref(dois: list[str], **_kwargs: Any) -> dict[str, str]:
        asked.append(list(dois))
        return {doi: "An abstract Crossref holds." for doi in dois}

    monkeypatch.setattr(selecting_module, "crossref_abstracts", crossref)
    monkeypatch.setitem(_STEPS, "toc_select", (_LiveToc, _NoAbstracts))
    clean_calls, calls, clean, other = _cut_and_run_again(
        engine, walks, "toc_select", _during("pick")
    )
    # Asked by the clean slot, then by the cut slot before its first pick; the rerun
    # finds every abstract stored and asks Crossref for none.
    clean_asked, cut_asked, *rerun_asked = [dois for dois in asked if dois]
    assert clean_asked and len(cut_asked) == len(clean_asked)
    assert rerun_asked == []
    with engine.connect() as conn:
        stored = [
            conn.execute(
                select(func.count())
                .select_from(source_snapshot)
                .where(source_snapshot.c.metadata["abstract_source"].astext == "crossref")
                .where(
                    source_snapshot.c.source_snapshot_id.in_(
                        select(task_source_snapshot.c.source_snapshot_id).where(
                            task_source_snapshot.c.task_id == task_id
                        )
                    )
                )
            ).scalar_one()
            for task_id in (clean[0], other[0])
        ]
    assert stored[0] == stored[1] == len(clean_asked)
    # Nothing was picked before the cut: the rerun picks once, as the run never cut did.
    assert calls.rerun("pick") == clean_calls.counts["pick"]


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
    engine: Engine, walks: Walks, clean_runs: dict[str, CleanRun]
) -> None:
    clean_calls, calls, clean, other = _cut_and_run_again(
        engine, walks, "toc_judge", _at(judge_module._LinkWriter, "write", after=1), clean_runs
    )
    # No link verdict twice, and one change record, as in the run never cut.
    judged = _judged(engine, other[0])
    assert len(judged) == len(set(judged)) == len(_judged(engine, clean[0]))
    assert _judge_changes(engine, other[0], "toc_judge") == 1
    # The link saved before the cut was not judged again; everything else was, once.
    assert calls.judged_at_cut > 0
    assert calls.rerun("judge") == clean_calls.counts["judge"] - calls.judged_at_cut


# Slow: a step that saves each item before its end; the judge's test keeps that kind fast.
@pytest.mark.slow
def test_search_again_cut_after_its_picks_were_saved_does_not_pick_again(
    engine: Engine, walks: Walks, clean_runs: dict[str, CleanRun]
) -> None:
    clean_calls, calls, _clean, other = _cut_and_run_again(
        engine, walks, "toc_search_again", _at(judge_module._LinkWriter, "write"), clean_runs
    )
    assert clean_calls.counts.get("pick", 0) > 0
    assert calls.counts.get("pick", 0) == clean_calls.counts["pick"]
    judged = _judged(engine, other[0])
    assert len(judged) == len(set(judged))
    # No link was saved: the rerun judges every one, once.
    assert calls.judged_at_cut == 0
    assert calls.rerun("judge") == clean_calls.counts["judge"]


# Slow: a step that saves each item before its end; the judge's test keeps that kind fast.
@pytest.mark.slow
def test_search_again_cut_after_a_link_was_saved_judges_only_the_others_again(
    engine: Engine, walks: Walks, clean_runs: dict[str, CleanRun]
) -> None:
    clean_calls, calls, _clean, other = _cut_and_run_again(
        engine,
        walks,
        "toc_search_again",
        _at(judge_module._LinkWriter, "write", after=1),
        clean_runs,
    )
    judged = _judged(engine, other[0])
    assert len(judged) == len(set(judged))
    assert calls.judged_at_cut > 0
    assert calls.rerun("judge") == clean_calls.counts["judge"] - calls.judged_at_cut


# Slow: a step that saves each item before its end; the judge's test keeps that kind fast.
@pytest.mark.slow
def test_figures_cut_after_a_judgement_was_saved_asks_only_for_the_others_again(
    engine: Engine, walks: Walks, clean_runs: dict[str, CleanRun]
) -> None:
    clean_calls, calls, clean, other = _cut_and_run_again(
        engine, walks, "toc_figures", _at(step_io.StepIO, "write_item", after=1), clean_runs
    )
    # The clean run asked once for each on-topic judgement.
    assert clean_calls.counts["figures"] == len(_figure_stamps(engine, clean[0])) > 1
    # After the rerun every on-topic judgement carries its stamp; the one saved
    # before the cut is counted as done and not asked about again.
    stamps = _figure_stamps(engine, other[0])
    assert len(stamps) == clean_calls.counts["figures"] and None not in stamps
    assert _summary(engine, other[0], "toc_figures")["already_done"] == 1
    assert calls.rerun("figures") == clean_calls.counts["figures"] - 1


def _figure_stamps(engine: Engine, task_id: uuid.UUID) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(toc_item_evidence.c.figures_checked_at)
                .where(toc_item_evidence.c.task_id == task_id)
                .where(toc_item_evidence.c.support != "not_about")
            ).scalars()
        )


# --- a caught failure -----------------------------------------------------------


def test_a_step_failing_after_its_call_leaves_no_partial_work(
    engine: Engine, walks: Walks, monkeypatch: pytest.MonkeyPatch
) -> None:
    [failing] = walks("toc_merge", _backends(StubTocBackend()))
    before = task_rows(engine, failing[0])
    original = store.record

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the change record could not be written")

    monkeypatch.setattr(store, "record", fail)
    outcome = _slot(engine, failing, "toc_merge", StubTocBackend())
    monkeypatch.setattr(store, "record", original)
    assert outcome.status == "failed"
    assert task_rows(engine, failing[0]) == before
