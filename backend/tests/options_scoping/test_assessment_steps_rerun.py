"""An assessment's own steps: no connection held while slow, and safe to run again.

Each option step runs in an option's walk (a child of an assessment run) as the
runner runs it, on the stub backends, after the steps before it; the report
runs in the assessment run once two options are assessed. A cut (a killed
worker) stops a step at a named point; the step's slot then runs again, and
the task's rows and the stub's calls are compared with a run that was never cut.
That run never cut also checks that no call holds a connection and, for the
page, that a stop asked during a call is not held up by the step.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.engine import Engine

from policy_atlas.core.schema import capability_run, option, option_assessment
from policy_atlas.options_scoping.assess import analysts as analysts_module
from policy_atlas.options_scoping.assess import options as options_module
from policy_atlas.options_scoping.assess import screen as screen_module
from policy_atlas.options_scoping.assess.store import (
    OPTION_ASSESSMENT_IDS_KEY,
    OPTION_ASSESSMENT_KEY,
)
from policy_atlas.options_scoping.reads.reads_backend import StubReadsBackend
from policy_atlas.runtime import assessment as assessment_module
from policy_atlas.runtime import step_io
from policy_atlas.runtime.capability_registry import OPTIONS_SCOPING
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.runtime.scoping_plan import (
    ASSESS_OPTION_CHAIN,
    ASSESSMENT_PURPOSE,
    scoping_scope_context,
)
from tests.evidence_search.test_shared_steps_rerun import FixedRecords
from tests.helpers import seed_scope, seed_walk
from tests.options_scoping.test_longlist_steps_rerun import Walk as LonglistWalk
from tests.options_scoping.test_longlist_steps_rerun import Watched
from tests.runtime.step_checks import (
    Cut,
    StopCheck,
    cut_at,
    run_slot,
    slow_but,
    task_rows,
    watched_engine,
)
from tests.runtime.test_child_joins import _finish
from tests.runtime.test_option_search import (
    _no_progress_poll_outlives_its_test,
    _open_row,
    _seed_option,
    child_run_plan,
)
from tests.runtime.test_runner import _cleanup

pytestmark = pytest.mark.slow

__all__ = ["_no_progress_poll_outlives_its_test", "child_run_plan"]

#: The option walk's own steps that call a model. Its first read is the
#: baseline's step (tested there): here every document was read by the baseline.
_STEPS = [
    "option_search_plan",
    "option_screen",
    "scheme_ledger",
    "option_map",
    "option_analysts",
    "option_claims",
    "page_write",
    "option_preferences",
]

#: The steps that save each finished item before their end.
_SAVED_BEFORE_THE_END = ("option_analysts",)


def _cut_every_call() -> None:
    raise Cut("call cut")


def _backends(hook: Callable[[], None] = lambda: None) -> tuple[Watched, RunnerBackends]:
    backend = Watched(StubReadsBackend(), hook)
    return backend, RunnerBackends(search_backends=[], reads=backend)


class Assessment:
    """A task with a baseline and an assessment run over the given options.

    Each option has its assessment row and its own walk (a child of the run).
    """

    def __init__(self, engine: Engine, names: tuple[str, ...]) -> None:
        self.engine = engine
        base = LonglistWalk(engine, "add")
        self.task_id, self.plan, plan_id = base.task_id, base.plan, base.plan_id
        self.plan_id = plan_id
        rows = [uuid.uuid4() for _ in names]
        options = [_seed_option(engine, self.task_id, name, "suggested") for name in names]
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == base.walk_id)
                .values(status="succeeded", ended_at=datetime.now(UTC))
            )
            conn.execute(
                update(option)
                .where(option.c.option_id.in_(options))
                .values(shortlist_state="proposed")
            )
            self.scope_id = seed_scope(
                conn,
                self.task_id,
                scoping_scope_context(
                    {
                        "capability": OPTIONS_SCOPING,
                        OPTION_ASSESSMENT_IDS_KEY: [str(r) for r in rows],
                    }
                ),
                purpose=ASSESSMENT_PURPOSE,
                plan_id=plan_id,
            )
            self.walk_id = seed_walk(
                conn, self.task_id, scope_id=self.scope_id, plan_id=plan_id, status="running"
            ).walk_id
            self.options: list[tuple[uuid.UUID, uuid.UUID]] = []
            for row_id, option_id in zip(rows, options, strict=True):
                scope = seed_scope(
                    conn,
                    self.task_id,
                    scoping_scope_context(
                        {
                            "capability": OPTIONS_SCOPING,
                            "option_id": str(option_id),
                            OPTION_ASSESSMENT_KEY: str(row_id),
                        }
                    ),
                    purpose=ASSESSMENT_PURPOSE,
                    plan_id=plan_id,
                )
                child = seed_walk(
                    conn,
                    self.task_id,
                    scope_id=scope,
                    plan_id=plan_id,
                    parent=self.walk_id,
                    status="running",
                ).walk_id
                conn.execute(
                    option_assessment.insert().values(
                        option_assessment_id=row_id,
                        task_id=self.task_id,
                        option_id=option_id,
                        design_version=1,
                        generation=1,
                        state="queued",
                        plan_version=1,
                        capability_run_id=child,
                        evidence_scope_id=scope,
                        created_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                )
                self.options.append((scope, child))

    def slot(
        self,
        component: str,
        backends: RunnerBackends | None = None,
        engine: Engine | None = None,
        *,
        option_index: int | None = 0,
    ) -> Any:
        """Run the next slot of ``component`` in an option's walk (``None``: in the run)."""
        scope, walk = (
            (self.scope_id, self.walk_id) if option_index is None else self.options[option_index]
        )
        return run_slot(
            engine or self.engine,
            task_id=self.task_id,
            scope_id=scope,
            walk_id=walk,
            component=component,
            plan=self.plan,
            backends=backends or RunnerBackends(search_backends=[]),
        )

    def up_to(self, component: str, option_index: int = 0) -> None:
        """Run the option walk's chain before ``component`` (all of it when not in it).

        The option's search finds three documents, so the option's screen has some.
        """
        chain = list(ASSESS_OPTION_CHAIN)
        search: list[Any] = [FixedRecords()]
        found = RunnerBackends(search_backends=search)
        for step in chain[: chain.index(component)] if component in chain else chain:
            backends = found if step == "acquire" else None
            outcome = self.slot(step, backends, option_index=option_index)
            assert outcome.status == "succeeded", step

    def rows(self) -> dict[str, int]:
        return task_rows(self.engine, self.task_id)


@pytest.fixture
def assessments(engine: Engine) -> Iterator[Callable[..., Assessment]]:
    made: list[uuid.UUID] = []

    def make(component: str) -> Assessment:
        if component in ("assess_options", "scoping_report"):
            built = Assessment(engine, ("Youth guarantee", "Wage subsidy"))
            for index in range(2):
                built.up_to("", option_index=index)
        else:
            built = Assessment(engine, ("Youth guarantee",))
            built.up_to(component)
        made.append(built.task_id)
        return built

    yield make
    for task_id in made:
        _cleanup(engine, task_id)


def _run(built: Assessment, component: str, backends: RunnerBackends | None = None,
         engine: Engine | None = None) -> Any:
    index = None if component in ("assess_options", "scoping_report") else 0
    return built.slot(component, backends, engine, option_index=index)


_never_cut: dict[str, tuple[dict[str, int], int]] = {}

#: The steps whose run never cut is also stopped during a call (the stop is the
#: assessment run's, the parent of the option's walk).
_STOPPED_IN = ("page_write",)


def _clean(assessments: Callable[..., Assessment], component: str) -> tuple[dict[str, int], int]:
    """The step's run never cut: its rows and its calls, made once per process.

    For a step that calls a model, it checks on the way that no call holds a
    connection (the calls run one at a time) and, for the steps in
    ``_STOPPED_IN``, that a stop asked during a call is not held up by the step
    (the stop is rolled back).
    """
    if component not in _never_cut and component not in _STEPS + ["scoping_report"]:
        # The run's own step that calls no model (``assess_options``): nothing to watch.
        built = assessments(component)
        backend, backends = _backends()
        assert _run(built, component, backends).status == "succeeded"
        _never_cut[component] = (built.rows(), sum(backend.calls.values()))
    if component not in _never_cut:
        built = assessments(component)
        stop = (
            StopCheck(built.engine, task_id=built.task_id, run_id=built.walk_id)
            if component in _STOPPED_IN
            else None
        )
        with pytest.MonkeyPatch.context() as patch, watched_engine(built.engine) as watch:
            _one_at_a_time(patch, component)

            def hook() -> None:
                watch.sample()
                if stop is not None:
                    stop.hold()

            backend, backends = _backends(hook)

            def slot() -> Any:
                return _run(built, component, backends, watch.engine)

            assert (slot() if stop is None else stop.run(slot)).status == "succeeded"
        _never_cut[component] = (built.rows(), sum(backend.calls.values()))
    return _never_cut[component]


def _one_at_a_time(monkeypatch: pytest.MonkeyPatch, component: str) -> None:
    """Run a step's calls one after another.

    Each finished item is saved on a short transaction of its own while the
    other workers' calls may still run; the pool count would see that save.
    One at a time, a sample sees only what is held across the call itself.
    """
    if component == "option_screen":
        monkeypatch.setattr(screen_module, "FIRST_READ_WIDTH", 1)
    if component == "option_analysts":
        monkeypatch.setattr(
            analysts_module,
            "ThreadPoolExecutor",
            lambda max_workers, **kwargs: ThreadPoolExecutor(max_workers=1, **kwargs),
        )


@pytest.mark.parametrize(
    "component", slow_but([*_STEPS, "scoping_report"], "option_search_plan")
)
def test_an_assessment_step_cut_in_its_calls_runs_again_to_the_rows_of_a_run_never_cut(
    assessments: Callable[..., Assessment], component: str
) -> None:
    rows, _ = _clean(assessments, component)
    built = assessments(component)
    _, cutting = _backends(_cut_every_call)
    with pytest.raises(Cut):
        _run(built, component, cutting)
    assert _run(built, component).status == "succeeded"
    assert built.rows() == rows


# Fast: the search plan writes at its end, the analysts save each paper before their end.
@pytest.mark.parametrize(
    "component", slow_but([*_STEPS, "scoping_report"], "option_search_plan", "option_analysts")
)
def test_an_assessment_step_cut_before_its_end_runs_again_to_the_rows_of_a_run_never_cut(
    assessments: Callable[..., Assessment], component: str
) -> None:
    rows, calls = _clean(assessments, component)
    built = assessments(component)
    backend, backends = _backends()
    with cut_at(step_io, "store_step_end"), pytest.raises(Cut):
        _run(built, component, backends)
    assert _run(built, component, backends).status == "succeeded"
    assert built.rows() == rows
    # Work saved before the cut is not asked for again.
    expected = calls if component in _SAVED_BEFORE_THE_END else 2 * calls
    assert sum(backend.calls.values()) == expected


@pytest.mark.slow
def test_option_analysts_cut_after_its_first_paper_was_saved_asks_only_for_the_others_again(
    assessments: Callable[..., Assessment],
) -> None:
    rows, calls = _clean(assessments, "option_analysts")
    built = assessments("option_analysts")
    _, cutting = _backends()
    with cut_at(analysts_module, "store_paper", after=1), pytest.raises(Cut):
        _run(built, "option_analysts", cutting)
    rerun, backends = _backends()
    assert _run(built, "option_analysts", backends).status == "succeeded"
    assert built.rows() == rows
    # One call for each paper: the rerun asks for every paper but the one saved.
    assert calls > 1
    assert sum(rerun.calls.values()) == calls - 1


@pytest.mark.slow
@pytest.mark.parametrize(
    "cut_point",
    [(options_module, "listed_assessment_ids"), (step_io, "store_step_end")],
    ids=["in_its_read", "before_the_end"],
)
def test_assess_options_cut_and_run_again_matches_a_run_never_cut(
    assessments: Callable[..., Assessment], cut_point: tuple[Any, str]
) -> None:
    rows, _ = _clean(assessments, "assess_options")
    built = assessments("assess_options")
    with cut_at(*cut_point), pytest.raises(Cut):
        _run(built, "assess_options")
    assert _run(built, "assess_options").status == "succeeded"
    assert built.rows() == rows


def _assess(built: Assessment) -> Any:
    """The assessment run's fan-out and join, as the runner runs it before ``assess_options``."""
    return assessment_module.run_option_assessments(
        built.engine,
        task_id=built.task_id,
        parent_id=built.walk_id,
        evidence_scope_id=built.scope_id,
        plan_row={
            "plan_id": built.plan_id,
            "version": 1,
            "payload": built.plan.model_dump(mode="json"),
        },
        backends=RunnerBackends(search_backends=[]),
        session_id=None,
    )


@pytest.mark.slow
@pytest.mark.parametrize(
    "cut_point",
    [(assessment_module, "_fan_out"), (assessment_module, "join_option_searches")],
    ids=["before_the_fan_out", "in_the_join"],
)
def test_the_option_walks_fan_out_cut_and_run_again_starts_each_walk_once(
    engine: Engine, child_run_plan: Callable[[Any], None], cut_point: tuple[Any, str]
) -> None:
    def child(*args: Any, **kwargs: Any) -> None:
        if _open_row(engine, kwargs):
            _finish(engine, kwargs)

    child_run_plan(child)
    names = ("Youth guarantee", "Wage subsidy")
    made: list[uuid.UUID] = []
    try:
        clean = Assessment(engine, names)
        made.append(clean.task_id)
        cut = Assessment(engine, names)
        made.append(cut.task_id)
        _assess(clean)
        with cut_at(*cut_point), pytest.raises(Cut):
            _assess(cut)
        # Run again, it takes the walks the cut attempt started; it starts none twice.
        _assess(cut)
        assert cut.rows() == clean.rows()
    finally:
        for task_id in made:
            _cleanup(engine, task_id)
