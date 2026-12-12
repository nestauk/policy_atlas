"""The report steps (characterise, select, group, synthesise): no connection held
while slow, a stop is not held up by them, and safe to run again.

Each step runs in a walk as the runner runs it. A cut (a killed worker) stops it
at a named point; the step's slot then runs again, and the task's rows and the
stubs' calls are compared with a run that was never cut.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from policy_atlas.api.run_queue import cancel_run
from policy_atlas.core import events
from policy_atlas.core.schema import artefact, block, runs, synthesis_result
from policy_atlas.evidence_search.corpus.ranking import StubRankingBackend
from policy_atlas.evidence_search.corpus.theme_grouping import StubThemeGroupingBackend
from policy_atlas.evidence_search.group.group import StubGroupClusteringBackend
from policy_atlas.evidence_search.synthesis.synthesis_backend import StubSynthesisBackend
from policy_atlas.runtime import step_io
from tests.evidence_search.test_shared_steps_rerun import (
    _backends,
    _extract,
    _extraction,
    _selected,
    _slot,
    tasks,
)
from tests.runtime.step_checks import (
    Cut,
    HeldConnections,
    cut_at,
    held_connections,
    slow_but,
    task_rows,
)

__all__ = ["held_connections", "tasks"]

#: The graph's steps this file tests.
_STEPS = ["characterise", "select", "group", "synthesise"]

# --- stubs that count their calls and run a hook inside each ---------------------------


def _hooked(
    stub: Any,
    names: tuple[str, ...],
    hook: Callable[[], None],
    calls: Counter[str] | None = None,
) -> Counter[str]:
    """Wrap ``stub``'s methods ``names``: each call is counted and runs ``hook`` first."""
    calls = Counter() if calls is None else calls
    for name in names:
        method = getattr(stub, name)

        def call(*args: Any, _name: str = name, _method: Any = method, **kwargs: Any) -> Any:
            calls[_name] += 1
            hook()
            return _method(*args, **kwargs)

        setattr(stub, name, call)
    return calls


def _themes(hook: Callable[[], None] = lambda: None) -> tuple[Any, Counter[str]]:
    stub = StubThemeGroupingBackend()
    return stub, _hooked(stub, ("discover", "assign"), hook)


class _OneTheme(StubThemeGroupingBackend):
    """Every document in one theme, so select has a theme with more documents than places."""

    def discover(self, docs: list[Any], **kwargs: Any) -> Any:
        return [{"name": "housing", "description": "All the documents."}], None

    def assign(self, batch: list[Any], *, themes: list[Any]) -> Any:
        return {doc["id"]: "housing" for doc in batch}, None


def _ranking(hook: Callable[[], None] = lambda: None) -> tuple[Any, Counter[str]]:
    stub = StubRankingBackend()
    return stub, _hooked(stub, ("rank",), hook)


class _Grouping(StubGroupClusteringBackend):
    """The group stub, with a hook inside each discovery and assignment call."""

    def __init__(self, hook: Callable[[], None] = lambda: None) -> None:
        super().__init__()
        self.hook = hook
        self.counted: Counter[str] = Counter()

    def for_facet(self, **kwargs: Any) -> Any:
        facet = super().for_facet(**kwargs)
        _hooked(facet, ("discover", "assign"), self.hook, self.counted)
        return facet


def _synthesis(hook: Callable[[], None] = lambda: None) -> tuple[Any, Counter[str]]:
    stub = StubSynthesisBackend()
    calls = _hooked(
        stub, ("propose_sections", "section_turn", "write_block_summary", "judge_summary"), hook
    )
    return stub, calls


# --- the walk up to each step --------------------------------------------------------


def _attempt(engine: Engine, walk: uuid.UUID, component: str) -> uuid.UUID:
    with engine.connect() as conn:
        found: uuid.UUID = conn.execute(
            select(runs.c.run_id)
            .where(runs.c.capability_run_id == walk)
            .where(runs.c.component == component)
            .where(runs.c.status == "succeeded")
            .order_by(runs.c.started_at.desc())
            .limit(1)
        ).scalar_one()
    return found


def _screened(engine: Engine, task: Any) -> None:
    for component in ("screen_abstract", "classify", "appraise"):
        assert _slot(engine, task, component, _backends()).status == "succeeded"


def _characterise(engine: Engine, task: Any, backend: Any) -> Any:
    return _slot(engine, task, "characterise", _backends(theme_grouping=backend))


def _select(engine: Engine, task: Any, backend: Any) -> Any:
    return _slot(
        engine,
        task,
        "select",
        _backends(ranking=backend),
        reference_kwargs={"characterisation_run_id": _attempt(engine, task[2], "characterise")},
        # Fewer places than documents, so the reranker is asked to order them.
        directive_delta={"selection": {"budget": 1}},
    )


def _extracted(engine: Engine, task: Any) -> None:
    selection = _selected(engine, task)
    assert _extract(engine, task, selection, _extraction()[0]).status == "succeeded"


def _group(engine: Engine, task: Any, backend: Any) -> Any:
    return _slot(
        engine,
        task,
        "group",
        _backends(group_clustering=backend),
        reference_kwargs={"extraction_run_id": _attempt(engine, task[2], "extract")},
    )


def _grouped(engine: Engine, task: Any) -> None:
    _extracted(engine, task)
    assert _group(engine, task, _Grouping()).status == "succeeded"


def _synthesise(engine: Engine, task: Any, backend: Any) -> Any:
    walk = task[2]
    return _slot(
        engine,
        task,
        "synthesise",
        _backends(synthesis=backend),
        reference_kwargs={
            "characterisation_run_id": _attempt(engine, walk, "characterise"),
            "selection_run_id": _attempt(engine, walk, "select"),
            "extraction_run_id": _attempt(engine, walk, "extract"),
            "grouping_run_id": _attempt(engine, walk, "group"),
        },
    )


#: The live report's frames: an attempt that was cut keeps its own under its
#: attempt id (the page drops them when the stage restarts), so a cut and rerun
#: has more of them than a run never cut.
_LIVE_FRAMES = ("event:artefact.",)


def _rows(engine: Engine, task_id: uuid.UUID) -> dict[str, int]:
    return {
        key: count
        for key, count in task_rows(engine, task_id).items()
        if not key.startswith(_LIVE_FRAMES)
    }


# --- no connection held while slow ---------------------------------------------------


def test_characterise_holds_no_connection_during_its_calls(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    task = tasks()
    _screened(engine, task)
    backend, _ = _themes(held_connections.sample)
    assert _characterise(held_connections.engine, task, backend).status == "succeeded"


def test_select_holds_no_connection_during_its_rerank_calls(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    task = tasks()
    _screened(engine, task)
    assert _characterise(engine, task, _OneTheme()).status == "succeeded"
    backend, _ = _ranking(held_connections.sample)
    assert _select(held_connections.engine, task, backend).status == "succeeded"


def test_group_holds_no_connection_during_its_calls(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    task = tasks()
    _extracted(engine, task)
    assert _group(held_connections.engine, task, _Grouping(held_connections.sample)).status == (
        "succeeded"
    )


def test_synthesise_holds_no_connection_during_its_calls(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    task = tasks()
    _grouped(engine, task)
    backend, calls = _synthesis(held_connections.sample)
    assert _synthesise(held_connections.engine, task, backend).status == "succeeded"
    # The summary calls were sampled too.
    assert calls["write_block_summary"] > 0


# --- a stop is not held up by a slow step ---------------------------------------------


def _until_released(started: threading.Event, release: threading.Event) -> Callable[[], None]:
    def hook() -> None:
        started.set()
        assert release.wait(timeout=30)

    return hook


@pytest.mark.parametrize("component", _STEPS)
def test_a_stop_during_a_slow_report_step_is_not_held_up_by_it(
    engine: Engine, tasks: Any, component: str
) -> None:
    task = tasks()
    task_id, _scope, walk_id = task
    if component in ("characterise", "select"):
        _screened(engine, task)
    if component == "select":
        assert _characterise(engine, task, _OneTheme()).status == "succeeded"
    if component == "group":
        _extracted(engine, task)
    if component == "synthesise":
        _grouped(engine, task)
    started, release = threading.Event(), threading.Event()
    hook = _until_released(started, release)
    run: Callable[[], Any] = {
        "characterise": lambda: _characterise(engine, task, _themes(hook)[0]),
        "select": lambda: _select(engine, task, _ranking(hook)[0]),
        "group": lambda: _group(engine, task, _Grouping(hook)),
        "synthesise": lambda: _synthesise(engine, task, _synthesis(hook)[0]),
    }[component]
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert started.wait(timeout=30)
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


# --- cut and run again: characterise, select, group -----------------------------------


@pytest.mark.parametrize("cut_point", ["in_a_call", "in_the_end_write"])
def test_characterise_cut_and_run_again_matches_a_run_never_cut(
    engine: Engine, tasks: Any, cut_point: str
) -> None:
    clean, cut = tasks(), tasks()
    for task in (clean, cut):
        _screened(engine, task)
    assert _characterise(engine, clean, _themes()[0]).status == "succeeded"
    backend, _ = _themes()
    owner, name = (backend, "assign") if cut_point == "in_a_call" else (step_io, "store_step_end")
    with cut_at(owner, name), pytest.raises(Cut):
        _characterise(engine, cut, backend)
    assert _characterise(engine, cut, _themes()[0]).status == "succeeded"
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])


# Slow: the characterise cuts keep this kind of step (it writes at its end) fast.
@pytest.mark.slow
@pytest.mark.parametrize("cut_point", ["in_a_call", "in_the_end_write"])
def test_select_cut_and_run_again_matches_a_run_never_cut(
    engine: Engine, tasks: Any, cut_point: str
) -> None:
    clean, cut = tasks(), tasks()
    for task in (clean, cut):
        _screened(engine, task)
        assert _characterise(engine, task, _OneTheme()).status == "succeeded"
    assert _select(engine, clean, _ranking()[0]).status == "succeeded"
    backend, _ = _ranking()
    owner, name = (backend, "rank") if cut_point == "in_a_call" else (step_io, "store_step_end")
    with cut_at(owner, name), pytest.raises(Cut):
        _select(engine, cut, backend)
    assert _select(engine, cut, _ranking()[0]).status == "succeeded"
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])


# Slow: the characterise cuts keep this kind of step (it writes at its end) fast.
@pytest.mark.slow
@pytest.mark.parametrize("cut_point", ["in_a_call", "in_the_end_write"])
def test_group_cut_and_run_again_matches_a_run_never_cut(
    engine: Engine, tasks: Any, cut_point: str
) -> None:
    clean, cut = tasks(), tasks()
    for task in (clean, cut):
        _extracted(engine, task)
    assert _group(engine, clean, _Grouping()).status == "succeeded"
    if cut_point == "in_a_call":
        def killed() -> None:
            raise Cut("group call cut")

        cutting = _Grouping(killed)
        with pytest.raises(Cut):
            _group(engine, cut, cutting)
    else:
        with cut_at(step_io, "store_step_end"), pytest.raises(Cut):
            _group(engine, cut, _Grouping())
    assert _group(engine, cut, _Grouping()).status == "succeeded"
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])


# --- cut and run again: synthesise ----------------------------------------------------


def _artefacts(engine: Engine, task_id: uuid.UUID) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                select(func.count()).select_from(artefact).where(artefact.c.task_id == task_id)
            ).scalar_one()
        )


def _summaries(engine: Engine, task_id: uuid.UUID) -> Counter[str | None]:
    with engine.connect() as conn:
        return Counter(
            conn.execute(
                select(block.c.summary_status)
                .join(artefact, artefact.c.artefact_id == block.c.artefact_id)
                .where(artefact.c.task_id == task_id)
            ).scalars()
        )


#: Where synthesise is cut, and whether its report is saved by then.
_SYNTHESISE_CUTS = [
    (("section_turn", 1), False),  # after the first section's call: nothing saved
    (("write_block_summary", 1), True),  # in the summary pass: the report is saved
    ("store_step_end", True),  # in the end transaction: the summaries roll back
]


# Fast: the cut after the report was saved (the characterise cuts keep a step that
# writes at its end fast).
@pytest.mark.parametrize(
    ("cut_point", "report_saved"),
    slow_but(_SYNTHESISE_CUTS, _SYNTHESISE_CUTS[1]),
    ids=["in_a_section", "in_the_summaries", "in_the_end_write"],
)
def test_synthesise_cut_and_run_again_matches_a_run_never_cut(
    engine: Engine, tasks: Any, cut_point: Any, report_saved: bool
) -> None:
    clean, cut = tasks(), tasks()
    for task in (clean, cut):
        _grouped(engine, task)
    clean_backend, clean_calls = _synthesis()
    assert _synthesise(engine, clean, clean_backend).status == "succeeded"

    backend, calls = _synthesis()
    if cut_point == "store_step_end":
        cutting = cut_at(step_io, "store_step_end")
    else:
        name, after = cut_point
        cutting = cut_at(backend, name, after=after)
    with cutting, pytest.raises(Cut):
        _synthesise(engine, cut, backend)
    assert _artefacts(engine, cut[0]) == (1 if report_saved else 0)
    before_rerun = Counter(calls)
    assert _synthesise(engine, cut, backend).status == "succeeded"

    assert _rows(engine, cut[0]) == _rows(engine, clean[0])
    assert _artefacts(engine, cut[0]) == 1
    assert _summaries(engine, cut[0]) == _summaries(engine, clean[0])
    rerun = calls - before_rerun
    if report_saved:
        # The saved report is used again: no section is written a second time.
        assert rerun["section_turn"] == 0 and rerun["propose_sections"] == 0
        assert rerun["write_block_summary"] == clean_calls["write_block_summary"]
    else:
        assert rerun["section_turn"] == clean_calls["section_turn"]


def test_a_synthesise_failure_leaves_no_part_of_the_report(engine: Engine, tasks: Any) -> None:
    task = tasks()
    _grouped(engine, task)
    backend, _ = _synthesis()
    original = backend.section_turn
    turns = [0]

    def failing(*args: Any, **kwargs: Any) -> Any:
        turns[0] += 1
        if turns[0] > 1:
            raise RuntimeError("provider down")
        return original(*args, **kwargs)

    backend.section_turn = failing
    outcome = _synthesise(engine, task, backend)
    assert outcome.status == "failed"
    with engine.connect() as conn:
        assert conn.execute(
            select(func.count()).select_from(synthesis_result).where(
                synthesis_result.c.task_id == task[0]
            )
        ).scalar_one() == 0
    assert _artefacts(engine, task[0]) == 0
    with engine.connect() as conn:
        failed = conn.execute(
            select(runs.c.status).where(runs.c.run_id == outcome.run_id)
        ).scalar_one()
    assert failed == "failed"
