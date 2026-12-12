"""The shared Evidence search steps: no connection held while slow, and safe to run again.

Each step runs in a walk as the runner runs it. A cut (a killed worker) stops
it at a named point; the step's slot then runs again, and the task's rows and
the stubs' calls are compared with a run that was never cut.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api.run_queue import cancel_run
from policy_atlas.core import events
from policy_atlas.core.embeddings import StubEmbeddingBackend, embed_pending_chunks
from policy_atlas.core.schema import (
    runs,
    source_classification_result,
    source_extraction_record,
    source_screening_result,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.evidence_search.assess import classify as classify_module
from policy_atlas.evidence_search.assess import screen as screen_module
from policy_atlas.evidence_search.assess.classification_backend import (
    StubClassificationBackend,
)
from policy_atlas.evidence_search.assess.screen import ScreenContext, screen_in
from policy_atlas.evidence_search.assess.screening_backend import StubScreeningBackend
from policy_atlas.evidence_search.extract import extract as extract_module
from policy_atlas.evidence_search.extract.extraction_backend import StubExtractionBackend
from policy_atlas.evidence_search.sourcing import acquire as acquire_module
from policy_atlas.evidence_search.sourcing import ingest_full_text as ingest_module
from policy_atlas.evidence_search.sourcing.acquire import BackendCaps
from policy_atlas.evidence_search.sourcing.ingest_queue import SendResult
from policy_atlas.evidence_search.sourcing.search_generation import (
    StubSearchGenerationBackend,
)
from policy_atlas.runtime import harness as harness_module
from policy_atlas.runtime import step_io
from policy_atlas.runtime.runner import RunnerBackends
from tests.helpers import oa_record, seed_run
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
from tests.runtime.test_runner import _base_plan, _cleanup, _seed_task

__all__ = ["held_connections"]

#: The graph's steps this file tests (``screen`` covers the abstract, full-text and
#: screen-in passes; ``appraise`` makes no slow call, so it has a cut test only).
_STEPS = ["acquire", "screen", "classify", "appraise", "ingest_full_text", "extract"]

_ABSTRACT = "Inclusionary zoning raised the supply of affordable homes in the city."


class FixedRecords:
    """An OpenAlex-shaped backend returning the same three records on every call."""

    name = "openalex"
    trust_class = "academic_aggregator"
    mode = "scripted"
    caps = BackendCaps(has_snowball=False, has_title_lookup=False)

    def __init__(self, on_search: Callable[[], None] = lambda: None) -> None:
        self.on_search = on_search
        self.calls = 0

    def search(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls += 1
        self.on_search()
        return [
            oa_record(f"W90{i}", title=f"Zoning study {i}", abstract=_ABSTRACT) for i in range(3)
        ]

    def search_semantic(self, text: str, **kwargs: Any) -> list[dict[str, Any]]:
        return self.search(text)

    def fetch_citations(self, record_id: str, **kwargs: Any) -> list[Any]:
        raise NotImplementedError

    def fetch_references(self, record_id: str, **kwargs: Any) -> list[Any]:
        raise NotImplementedError


class Counted:
    """Wraps a stub backend: counts each call by a key and runs a hook inside it."""

    def __init__(self, inner: Any, key: Callable[..., str], hook: Callable[[], None]) -> None:
        self.inner, self.key, self.hook = inner, key, hook
        self.calls: Counter[str] = Counter()

    def wrap(self, name: str) -> Callable[..., Any]:
        method = getattr(self.inner, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            self.calls[self.key(*args, **kwargs)] += 1
            self.hook()
            return method(*args, **kwargs)

        return call


def _backends(**kwargs: Any) -> RunnerBackends:
    return RunnerBackends(search_backends=kwargs.pop("search_backends", []), **kwargs)


def _slot(engine: Engine, task: tuple[uuid.UUID, uuid.UUID, uuid.UUID], component: str,
          backends: RunnerBackends, **kwargs: Any) -> Any:
    task_id, scope_id, walk_id = task
    return run_slot(
        engine,
        task_id=task_id,
        scope_id=scope_id,
        walk_id=walk_id,
        component=component,
        plan=_base_plan(),
        backends=backends,
        **kwargs,
    )


def _new_task(engine: Engine) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    task_id, scope_id = _seed_task(engine)
    return task_id, scope_id, open_walk(engine, task_id=task_id, scope_id=scope_id)


@pytest.fixture
def tasks(engine: Engine) -> Any:
    made: list[uuid.UUID] = []

    def make() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        task = _new_task(engine)
        made.append(task[0])
        return task

    yield make
    for task_id in made:
        _cleanup(engine, task_id)


# --- acquire -----------------------------------------------------------------


def test_acquire_holds_no_connection_while_it_searches_and_embeds(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    stub = StubEmbeddingBackend()
    original = stub.embed_texts

    def embed_texts(*args: Any, **kwargs: Any) -> Any:
        held_connections.sample()
        return original(*args, **kwargs)

    stub.embed_texts = embed_texts  # type: ignore[method-assign]
    task = tasks()
    outcome = _slot(
        held_connections.engine,
        task,
        "acquire",
        _backends(
            search_backends=[FixedRecords(on_search=held_connections.sample)], embedding=stub
        ),
    )
    assert outcome.status == "succeeded"


def _acquire(engine: Engine, task: Any, search: FixedRecords, generation: Any) -> Any:
    return _slot(
        engine,
        task,
        "acquire",
        _backends(search_backends=[search], search_generation=generation),
    )


class _Generation(StubSearchGenerationBackend):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def generate_queries(self, payload: Any) -> Any:
        self.calls += 1
        return super().generate_queries(payload)


#: Where acquire is cut, and whether the rerun searches again.
_ACQUIRE_CUTS = [
    ((acquire_module, "acquire_sources"), True),  # after the search, nothing saved
    ((acquire_module, "embed_acquired"), False),  # after the write block
    ((acquire_module, "embed_pending_chunks"), False),  # in the embedding
]


# Fast: the cut before anything is saved; the classify cut below keeps a step that saves
# each item before its end fast.
@pytest.mark.parametrize(
    ("cut_point", "searched_again"),
    slow_but(_ACQUIRE_CUTS, _ACQUIRE_CUTS[0]),
    ids=["after_search", "after_write", "in_embedding"],
)
def test_acquire_cut_and_run_again_matches_a_run_never_cut(
    engine: Engine, tasks: Any, cut_point: tuple[Any, str], searched_again: bool
) -> None:
    clean, cut = tasks(), tasks()
    clean_search, clean_generation = FixedRecords(), _Generation()
    assert _acquire(engine, clean, clean_search, clean_generation).status == "succeeded"

    search, generation = FixedRecords(), _Generation()
    with cut_at(*cut_point), pytest.raises(Cut):
        _acquire(engine, cut, search, generation)
    assert _acquire(engine, cut, search, generation).status == "succeeded"

    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])
    expected = 2 if searched_again else 1
    assert generation.calls == expected * clean_generation.calls
    assert search.calls == expected * clean_search.calls


def test_two_acquires_on_one_task_store_each_document_once(engine: Engine, tasks: Any) -> None:
    task_id, scope_id, walk_id = tasks()
    # A second walk of the task (a child: one parentless walk at a time).
    other_walk = open_walk(engine, task_id=task_id, scope_id=scope_id, parent=walk_id)
    both_searched = threading.Barrier(2, timeout=30)
    outcomes: list[Any] = []

    def run(walk: uuid.UUID) -> None:
        search = FixedRecords(on_search=lambda: None if both_searched.wait() else None)
        outcomes.append(
            _slot(engine, (task_id, scope_id, walk), "acquire", _backends(search_backends=[search]))
        )

    threads = [threading.Thread(target=run, args=(walk,)) for walk in (walk_id, other_walk)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert [outcome.status for outcome in outcomes] == ["succeeded", "succeeded"]
    with engine.connect() as conn:
        links = conn.execute(
            select(task_source_snapshot.c.source_snapshot_id)
            .where(task_source_snapshot.c.task_id == task_id)
            .where(task_source_snapshot.c.origin == "acquired")
        ).scalars().all()
    assert len(links) == 3 and len(set(links)) == 3


# --- screen ------------------------------------------------------------------


def _screening(hook: Callable[[], None] = lambda: None) -> tuple[Any, Counter[str]]:
    stub = StubScreeningBackend()
    counted = Counted(stub, lambda payload, **kwargs: f"{payload.tss_id}:{kwargs.get('rep_index')}",
                      hook)
    stub.screen_envelope = counted.wrap("screen_envelope")  # type: ignore[method-assign]
    return stub, counted.calls


def test_screen_holds_no_connection_during_its_calls(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    backend, _ = _screening(held_connections.sample)
    outcome = _slot(
        held_connections.engine, tasks(), "screen_abstract", _backends(screening=backend)
    )
    assert outcome.status == "succeeded"


def test_screen_cut_after_a_documents_verdict_matches_a_run_never_cut(
    engine: Engine, tasks: Any
) -> None:
    clean, cut = tasks(), tasks()
    clean_backend, clean_calls = _screening()
    assert _slot(engine, clean, "screen_abstract", _backends(screening=clean_backend)).status == (
        "succeeded"
    )
    backend, calls = _screening()
    with cut_at(screen_module, "_append_screened_event", after=1), pytest.raises(Cut):
        _slot(engine, cut, "screen_abstract", _backends(screening=backend))
    at_cut = Counter(calls)
    [saved] = _screened_documents(engine, cut[0])
    assert _slot(engine, cut, "screen_abstract", _backends(screening=backend)).status == (
        "succeeded"
    )
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])
    # The document saved before the cut was not screened again; every other
    # document was asked for as often as in the run never cut.
    rerun = calls - at_cut
    saved_calls = sum(n for key, n in at_cut.items() if key.startswith(f"{saved}:"))
    assert saved_calls > 0 and not any(key.startswith(f"{saved}:") for key in rerun)
    assert sum(rerun.values()) == sum(clean_calls.values()) - saved_calls


def _screened_documents(engine: Engine, task_id: uuid.UUID, stage: int = 1) -> list[uuid.UUID]:
    """The documents with a verdict that is not ``failed`` at ``stage``."""
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(source_screening_result.c.task_source_snapshot_id)
                .where(source_screening_result.c.task_id == task_id)
                .where(source_screening_result.c.screen_stage == stage)
                .where(source_screening_result.c.status != "failed")
            ).scalars()
        )


def _full_screening(hook: Callable[[], None] = lambda: None) -> tuple[Any, Counter[str]]:
    stub = StubScreeningBackend()
    counted = Counted(stub, lambda payload: str(payload.tss_id), hook)
    stub.screen_fulltext = counted.wrap("screen_fulltext")  # type: ignore[method-assign]
    return stub, counted.calls


def _screen_full(engine: Engine, task: Any, backend: Any) -> Any:
    return _slot(engine, task, "screen_full", _backends(screening=backend),
                 directive_delta={"screening": {"stage": 2}})


def test_full_text_screen_holds_no_connection_during_its_calls(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    task = tasks()
    _screened(engine, task)
    backend, _ = _full_screening(held_connections.sample)
    assert _screen_full(held_connections.engine, task, backend).status == "succeeded"


@pytest.mark.slow
def test_full_text_screen_cut_after_a_documents_verdict_matches_a_run_never_cut(
    engine: Engine, tasks: Any
) -> None:
    clean, cut = tasks(), tasks()
    for task in (clean, cut):
        _screened(engine, task)
    clean_backend, clean_calls = _full_screening()
    assert _screen_full(engine, clean, clean_backend).status == "succeeded"
    assert sum(clean_calls.values()) > 1
    backend, calls = _full_screening()
    with cut_at(screen_module, "_append_screened_event", after=1), pytest.raises(Cut):
        _screen_full(engine, cut, backend)
    at_cut = Counter(calls)
    [saved] = _screened_documents(engine, cut[0], stage=2)
    assert _screen_full(engine, cut, backend).status == "succeeded"
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])
    # One call per document: the rerun asks for every document but the one saved.
    rerun = calls - at_cut
    assert str(saved) not in rerun
    assert sum(rerun.values()) == sum(clean_calls.values()) - 1


@pytest.mark.slow
def test_full_text_screen_cut_before_its_end_asks_for_nothing_again(
    engine: Engine, tasks: Any
) -> None:
    clean, cut = tasks(), tasks()
    for task in (clean, cut):
        _screened(engine, task)
    clean_backend, clean_calls = _full_screening()
    assert _screen_full(engine, clean, clean_backend).status == "succeeded"
    backend, calls = _full_screening()
    # Every verdict saved; the cut comes as the step's end is stored.
    with cut_at(step_io, "store_step_end"), pytest.raises(Cut):
        _screen_full(engine, cut, backend)
    at_cut = Counter(calls)
    assert sum(at_cut.values()) == sum(clean_calls.values())
    assert _screen_full(engine, cut, backend).status == "succeeded"
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])
    assert calls == at_cut


def _screen_in(engine: Engine, task: Any) -> None:
    task_id, scope_id, walk_id = task
    with engine.connect() as conn:
        documents = set(
            conn.execute(
                select(task_source_snapshot.c.task_source_snapshot_id)
                .where(task_source_snapshot.c.task_id == task_id)
            ).scalars()
        )
    with engine.begin() as conn:
        screen_in(
            conn,
            task_id=task_id,
            run_id=seed_run(conn, task_id, capability_run_id=walk_id),
            context=ScreenContext(scope_id=scope_id, intent="Zoning", context={}),
            tss_ids=documents,
            status="relevant",
            reason="picked",
        )


@pytest.mark.slow
def test_screen_in_cut_after_its_first_document_writes_nothing_and_runs_again_whole(
    engine: Engine, tasks: Any
) -> None:
    clean, cut = tasks(), tasks()
    _screen_in(engine, clean)
    before = task_rows(engine, cut[0])
    # On the caller's connection: a cut after one document leaves nothing at all.
    with cut_at(screen_module, "_append_screened_event", after=1), pytest.raises(Cut):
        _screen_in(engine, cut)
    assert task_rows(engine, cut[0]) == before
    _screen_in(engine, cut)
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])
    # Run again after it ended, it screens no document twice.
    _screen_in(engine, cut)
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])


# --- appraise ----------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.parametrize(
    "cut_point",
    [(harness_module, "appraise_sources"), (step_io, "store_step_end")],
    ids=["in_its_write", "before_the_end"],
)
def test_appraise_cut_and_run_again_matches_a_run_never_cut(
    engine: Engine, tasks: Any, cut_point: tuple[Any, str]
) -> None:
    clean, cut = tasks(), tasks()
    for task in (clean, cut):
        _screened(engine, task)
    assert _slot(engine, clean, "appraise", _backends()).status == "succeeded"
    with cut_at(*cut_point), pytest.raises(Cut):
        _slot(engine, cut, "appraise", _backends())
    assert _slot(engine, cut, "appraise", _backends()).status == "succeeded"
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])


def test_a_rescreen_run_again_after_a_cut_finishes_its_own_generation(
    engine: Engine, tasks: Any
) -> None:
    task = tasks()
    backend, _ = _screening()
    rescreen = {"screening": {"rescreen": True}}
    assert _slot(engine, task, "screen_abstract", _backends(screening=backend)).status == (
        "succeeded"
    )
    with cut_at(screen_module, "_append_screened_event", after=1), pytest.raises(Cut):
        _slot(engine, task, "screen_abstract", _backends(screening=backend),
              directive_delta=rescreen)
    assert _slot(engine, task, "screen_abstract", _backends(screening=backend),
                 directive_delta=rescreen).status == "succeeded"
    with engine.connect() as conn:
        generations = Counter(
            conn.execute(
                select(source_screening_result.c.screen_generation).where(
                    source_screening_result.c.task_id == task[0]
                )
            ).scalars()
        )
    assert generations == {0: 2, 1: 2}


def _until_released(started: threading.Event, release: threading.Event) -> Callable[[], None]:
    def hook() -> None:
        started.set()
        assert release.wait(timeout=30)

    return hook


@pytest.mark.parametrize("component", ["screen_abstract", "acquire"])
def test_a_stop_during_a_slow_step_is_not_held_up_by_it(
    engine: Engine, tasks: Any, component: str
) -> None:
    task_id, scope_id, walk_id = tasks()
    started, release = threading.Event(), threading.Event()
    hook = _until_released(started, release)
    if component == "acquire":
        backends = _backends(search_backends=[FixedRecords(on_search=hook)])
    else:
        backends = _backends(screening=_screening(hook)[0])
    worker = threading.Thread(
        target=lambda: _slot(engine, (task_id, scope_id, walk_id), component, backends)
    )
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


# --- classify ----------------------------------------------------------------


def _classifying(hook: Callable[[], None] = lambda: None) -> tuple[Any, Counter[str]]:
    stub = StubClassificationBackend()
    counted = Counted(stub, lambda payload: str(payload.tss_id), hook)
    stub.classify = counted.wrap("classify")  # type: ignore[method-assign]
    return stub, counted.calls


def _screened(engine: Engine, task: Any) -> None:
    assert _slot(engine, task, "screen_abstract", _backends()).status == "succeeded"


def test_classify_holds_no_connection_during_its_calls(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    task = tasks()
    _screened(engine, task)
    backend, _ = _classifying(held_connections.sample)
    outcome = _slot(held_connections.engine, task, "classify", _backends(classification=backend))
    assert outcome.status == "succeeded"


def test_classify_cut_after_a_saved_document_matches_a_run_never_cut(
    engine: Engine, tasks: Any
) -> None:
    clean, cut = tasks(), tasks()
    for task in (clean, cut):
        _screened(engine, task)
    clean_backend, _ = _classifying()
    assert _slot(engine, clean, "classify", _backends(classification=clean_backend)).status == (
        "succeeded"
    )
    backend, calls = _classifying()
    with cut_at(classify_module, "insert_source_tags", after=1), pytest.raises(Cut):
        _slot(engine, cut, "classify", _backends(classification=backend))
    with engine.connect() as conn:
        saved = set(
            conn.execute(
                select(source_classification_result.c.task_source_snapshot_id)
                .where(source_classification_result.c.task_id == cut[0])
            ).scalars()
        )
    assert len(saved) == 1
    assert _slot(engine, cut, "classify", _backends(classification=backend)).status == "succeeded"
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])
    assert calls[str(next(iter(saved)))] == 1


# --- extract -----------------------------------------------------------------


def _selected(engine: Engine, task: Any) -> uuid.UUID:
    for component in ("screen_abstract", "classify", "appraise", "characterise"):
        assert _slot(engine, task, component, _backends()).status == "succeeded"
    with engine.connect() as conn:
        characterised = conn.execute(
            select(runs.c.run_id)
            .where(runs.c.capability_run_id == task[2])
            .where(runs.c.component == "characterise")
        ).scalar_one()
    select_attempt = _slot(
        engine,
        task,
        "select",
        _backends(),
        reference_kwargs={"characterisation_run_id": characterised},
    )
    assert select_attempt.status == "succeeded"
    selection: uuid.UUID = select_attempt.run_id
    return selection


def _extraction(hook: Callable[[], None] = lambda: None) -> tuple[Any, Counter[str]]:
    stub = StubExtractionBackend()
    counted = Counted(stub, lambda payload: payload.tss_id, hook)
    stub.extract = counted.wrap("extract")  # type: ignore[method-assign]
    return stub, counted.calls


def _extract(engine: Engine, task: Any, selection: uuid.UUID, backend: Any) -> Any:
    return _slot(
        engine,
        task,
        "extract",
        _backends(extraction=backend),
        reference_kwargs={"selection_run_id": selection},
    )


def test_extract_holds_no_connection_during_its_calls(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    task = tasks()
    selection = _selected(engine, task)
    backend, _ = _extraction(held_connections.sample)
    assert _extract(held_connections.engine, task, selection, backend).status == "succeeded"


# Slow: the classify cut keeps a step that saves each item before its end fast.
@pytest.mark.slow
@pytest.mark.parametrize(
    "cut_point",
    [(extract_module, "_write_doc", 1), (extract_module, "_write_rollup", 0)],
    ids=["after_first_document", "before_the_roll_up"],
)
def test_extract_cut_and_run_again_matches_a_run_never_cut(
    engine: Engine, tasks: Any, cut_point: tuple[Any, str, int]
) -> None:
    clean, cut = tasks(), tasks()
    clean_backend, clean_calls = _extraction()
    assert _extract(engine, clean, _selected(engine, clean), clean_backend).status == "succeeded"
    selection = _selected(engine, cut)
    backend, calls = _extraction()
    owner, name, after = cut_point
    with cut_at(owner, name, after=after), pytest.raises(Cut):
        _extract(engine, cut, selection, backend)
    at_cut = Counter(calls)
    with engine.connect() as conn:
        saved = set(
            _by_document(
                engine,
                Counter(
                    str(tss_id)
                    for tss_id in conn.execute(
                        select(source_extraction_record.c.task_source_snapshot_id)
                        .where(source_extraction_record.c.task_id == cut[0])
                    ).scalars()
                ),
            )
        )
    assert len(saved) == (1 if name == "_write_doc" else len(_by_document(engine, clean_calls)))
    assert _extract(engine, cut, selection, backend).status == "succeeded"
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])
    # Every document written before the cut is reused, never extracted again;
    # every other one is asked for as often as in the run never cut.
    expected = {
        document: n
        for document, n in _by_document(engine, clean_calls).items()
        if document not in saved
    }
    assert _by_document(engine, calls - at_cut) == expected


def _by_document(engine: Engine, calls: Counter[str]) -> dict[str, int]:
    """Calls keyed by a task's document link, re-keyed by the document's locator.

    Each task seeds its own copies of the same documents: the locator names
    one document across tasks.
    """
    with engine.connect() as conn:
        documents: dict[uuid.UUID, str] = dict(
            conn.execute(
                select(
                    task_source_snapshot.c.task_source_snapshot_id,
                    source_snapshot.c.source_locator,
                )
                .join(
                    source_snapshot,
                    source_snapshot.c.source_snapshot_id
                    == task_source_snapshot.c.source_snapshot_id,
                )
                .where(
                    task_source_snapshot.c.task_source_snapshot_id.in_(
                        [uuid.UUID(str(key)) for key in calls]
                    )
                )
            ).tuples().all()
        )
    return {documents[uuid.UUID(str(key))]: n for key, n in calls.items() if n}


# --- ingest ------------------------------------------------------------------


class FakeCloudQueue:
    """A queue whose messages leave the process: the test lands their documents."""

    stage_deadline_s = 60.0

    def __init__(self, engine: Engine, *, land: int | None = None,
                 hook: Callable[[], None] = lambda: None) -> None:
        self.engine, self.land, self.hook = engine, land, hook
        self.sent: list[uuid.UUID] = []

    def send(self, messages: list[Any], *, group_id: str | None = None) -> SendResult:
        self.hook()
        for index, message in enumerate(messages):
            tss_id = uuid.UUID(str(message["link_row_id"]))
            self.sent.append(tss_id)
            if self.land is None or index < self.land:
                land_document(self.engine, tss_id, uuid.UUID(str(message["run_id"])))
        return SendResult(sent=[str(m["link_row_id"]) for m in messages])


def land_document(engine: Engine, tss_id: uuid.UUID, run_id: uuid.UUID) -> None:
    """What the cloud function writes for a document it could not fetch (guarded on its run)."""
    with engine.begin() as conn:
        conn.execute(
            update(task_source_snapshot)
            .where(task_source_snapshot.c.task_source_snapshot_id == tss_id)
            .where(task_source_snapshot.c.full_text_status == "queued")
            .where(task_source_snapshot.c.ingested_by_run_id == run_id)
            .values(full_text_status="fetch_failed", full_text_error="http_404")
        )


def _acquired_and_screened(engine: Engine, task: Any) -> None:
    assert _acquire(engine, task, FixedRecords(), _Generation()).status == "succeeded"
    _screened(engine, task)


def _ingest(engine: Engine, task: Any, queue: Any) -> Any:
    return _slot(engine, task, "ingest_full_text", _backends(queue=queue, connect=engine.begin))


def test_ingest_holds_no_connection_while_it_waits_for_fetches(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    task = tasks()
    _acquired_and_screened(engine, task)
    queue = FakeCloudQueue(engine, hook=held_connections.sample)
    assert _ingest(held_connections.engine, task, queue).status == "succeeded"
    assert queue.sent


@pytest.mark.parametrize(
    "cut_point", slow_but(["after_the_claim", "after_the_first_document"], "after_the_claim")
)
def test_ingest_cut_and_run_again_sends_no_second_message(
    engine: Engine, tasks: Any, cut_point: str
) -> None:
    clean, cut = tasks(), tasks()
    for task in (clean, cut):
        _acquired_and_screened(engine, task)
    clean_queue = FakeCloudQueue(engine)
    assert _ingest(engine, clean, clean_queue).status == "succeeded"

    queue = FakeCloudQueue(engine, land=0 if cut_point == "after_the_claim" else 1)
    with cut_at(ingest_module, "_status_counts"), pytest.raises(Cut):
        _ingest(engine, cut, queue)
    # Meanwhile the messages already sent are handled.
    with engine.connect() as conn:
        in_flight = conn.execute(
            select(task_source_snapshot.c.task_source_snapshot_id,
                   task_source_snapshot.c.ingested_by_run_id)
            .where(task_source_snapshot.c.task_id == cut[0])
            .where(task_source_snapshot.c.full_text_status == "queued")
        ).all()
    for tss_id, run_id in in_flight:
        land_document(engine, tss_id, run_id)
    assert _ingest(engine, cut, queue).status == "succeeded"

    # One message for each document, as in the run never cut.
    assert sorted(Counter(queue.sent).values()) == [1] * len(clean_queue.sent)
    assert task_rows(engine, cut[0]) == task_rows(engine, clean[0])


# --- embeddings --------------------------------------------------------------


def test_embedding_holds_no_connection_across_a_provider_call(
    engine: Engine, held_connections: HeldConnections, tasks: Any
) -> None:
    task_id, _scope, _walk = tasks()
    stub = StubEmbeddingBackend()
    original = stub.embed_texts

    def embed_texts(*args: Any, **kwargs: Any) -> Any:
        held_connections.sample()
        return original(*args, **kwargs)

    stub.embed_texts = embed_texts  # type: ignore[method-assign]
    _clear_vectors(engine, task_id)
    counts = embed_pending_chunks(
        None,
        connect=held_connections.engine.begin,
        embedder=stub,
        task_id=task_id,
        run_id=uuid.uuid4(),
    )
    assert counts["embedded"] > 0


def _clear_vectors(engine: Engine, task_id: uuid.UUID) -> None:
    from policy_atlas.core.schema import chunk, chunk_embedding

    documents = select(task_source_snapshot.c.source_snapshot_id).where(
        task_source_snapshot.c.task_id == task_id
    )
    with engine.begin() as conn:
        conn.execute(
            chunk_embedding.delete().where(
                chunk_embedding.c.chunk_id.in_(
                    select(chunk.c.chunk_id).where(chunk.c.source_snapshot_id.in_(documents))
                )
            )
        )
