"""The ``toc_judge`` step: one link against one document.

Per link, its own search's documents (or, for a link with none, the *K* pool
documents closest by meaning) are read with one call each; its support,
verified quote and relevance are stored. Insert-only, keyed by item hash.
"""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.api.stage_vocabulary import activity
from policy_atlas.core import events, liveness
from policy_atlas.core.embeddings import (
    ConnectFactory,
    EmbeddingBackend,
)
from policy_atlas.core.schema import (
    capability_run,
    event_log,
    evidence_scope,
    runs,
    toc_item_evidence,
    toc_link,
)
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.evidence_search.assess.screen import ScreenContext, screen_in
from policy_atlas.evidence_search.corpus.ranking import (
    RankingBackend,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import CallOutcome
from policy_atlas.runtime.step_io import (
    ItemWrite,
    StepIO,
    as_step_io,
    item_writes,
    short_transactions,
)
from policy_atlas.runtime.toc_plan import (
    TOC_CHECK_MODE_KEY,
    TOC_LINKS_KEY,
    TOC_REFORMULATE_KEY,
    TOC_STARTED_BY_KEY,
    TOC_STUDIES_KEY,
)
from policy_atlas.theory_of_change import store
from policy_atlas.theory_of_change.backend import TocBackend
from policy_atlas.theory_of_change.check.selecting import (
    JUDGE_TOP_K,
    _child_links,
    _document_vectors,
    _link_candidates,
    _user_decisions,
    _walk_picks,
    documents_per_link,
    nearest,
    rerank,
    toc_select_scope,
)
from policy_atlas.theory_of_change.check.shared import (
    PROGRAMME_EVENT,
    PROGRAMME_KEY,
    Document,
    _call,
    _link_item_text,
    _map_traced,
    _outcome_value,
    links_to_check,
    programme_item_text,
    quote_found,
    screened_documents,
    walk_of_run,
)
from policy_atlas.theory_of_change.draft import walk_toc_plan
from policy_atlas.theory_of_change.graph import (
    Graph,
    Link,
    item_hash,
)

log = structlog.get_logger()


#: The reason ``toc_judge`` records on a document no link found on topic.
NOT_ABOUT_REASON = "judged_not_about_any_step"


#: Judge calls in flight at once.
JUDGE_WORKERS = 16


@dataclass
class _JudgeJob:
    link_key: str
    document: Document
    item_text: str
    item_hash: str
    source_key: str
    target_key: str
    neighbours: str


#: Neighbouring steps shown to the judge on each side of a link.
NEIGHBOURS_PER_SIDE = 3


def neighbour_lines(graph: Graph, key: str) -> str:
    """The steps just before, after and alongside a link, for the judge (``toc_judge_v8``).

    One ``Before: <sentence>`` line per link that ends at this link's source
    box, one ``After: <sentence>`` line per link that starts at its target
    box, and one ``Alongside: <sentence>`` line per other link into the same
    target or out of the same source (the same effect by another route), at
    most :data:`NEIGHBOURS_PER_SIDE` each, in graph order.

    Args:
        graph: The current theory.
        key: The link being judged.

    Returns:
        The lines joined by newlines, or ``""`` when the link has no neighbours.
    """
    link = graph.links[key]

    def sentence(other: Link) -> str:
        return other.sentence.strip() or (
            f"{graph.boxes[other.source].text} leads to {graph.boxes[other.target].text}"
        )

    others = [other for k, other in graph.links.items() if k != key]
    before = [f"Before: {sentence(o)}" for o in others if o.target == link.source]
    after = [f"After: {sentence(o)}" for o in others if o.source == link.target]
    alongside = [
        f"Alongside: {sentence(o)}"
        for o in others
        if o.target == link.target or o.source == link.source
    ]
    return "\n".join(
        before[:NEIGHBOURS_PER_SIDE] + after[:NEIGHBOURS_PER_SIDE] + alongside[:NEIGHBOURS_PER_SIDE]
    )


@short_transactions
def toc_judge_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: TocBackend,
    ranker: RankingBackend | None = None,
    embedder: EmbeddingBackend | None = None,
    only: set[str] | None = None,
    connect: ConnectFactory | None = None,
) -> dict[str, Any]:
    """Judge each link against its top documents, both questions at once.

    Everything the step needs is read in short transactions; the reranks,
    the query embeddings and the judge calls hold no connection. Each link's
    evidence rows are written as soon as its last judge call finishes, in a
    short transaction of their own, so the canvas colours the link while the
    other links are still being judged, and a step run again after a stop
    leaves those links alone. The step's one ``toc.changed`` event, the whole
    programme's judgements and the screening of documents no link found on
    topic are written in the step's end transaction.

    Args:
        target: The step's database access (a connection works too).
        task_id: The task.
        run_id: This run.
        context: The check walk's intent record.
        backend: The ToC model seam.
        ranker: The rerank backend ``select`` uses, or ``None`` to keep order.
        embedder: The embedding backend that picks the closest pool documents
            for a link with no search of its own, or ``None``.
        only: The links the second search covers, or ``None``.
        connect: Opens one short committed transaction for a link's rows
            (``engine.begin``); ``None`` uses the step's own short writes.

    Returns:
        Link, call and judgement counts, ``unverified_dropped`` and the usage.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    named = context.context.get(TOC_LINKS_KEY)
    with io.read() as conn:
        plan = walk_toc_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
        walk_id = walk_of_run(conn, task_id=task_id, run_id=run_id)
        graph, rows = store.load_graph(conn, task_id)
        link_keys, left_out = links_to_check(graph, list(named) if named else None)
        if only is not None:
            # The second search: these links only, no programme judgements.
            link_keys, named = [key for key in link_keys if key in only], list(only)
        pool = screened_documents(conn, task_id=task_id, scope_id=context.scope_id)
        pool_by_id = {doc.tss_id: doc for doc in pool}
        # Each link reads what toc_select picked for it. When no link's search
        # found anything, a link with a search of its own judges nothing.
        own = _walk_picks(conn, task_id=task_id, walk_id=walk_id) or {
            key: set() for key in _child_links(conn, task_id=task_id, walk_id=walk_id).values()
        }
        hashes: dict[str, str] = {}
        for key in link_keys:
            link = graph.links[key]
            source_box, target_box = graph.boxes[link.source], graph.boxes[link.target]
            hashes[key] = item_hash(link, source_box.text, target_box.text)
        # A retried step leaves alone the links an earlier attempt already wrote.
        done = _written_by_this_step(
            conn, task_id=task_id, run_id=run_id, walk_id=walk_id, hashes=hashes
        )
        todo = [key for key in link_keys if key not in done]
        judged = _judged_at_wording(conn, task_id=task_id, hashes={k: hashes[k] for k in todo})
        # Added by discovery after the fan-out: those links read the closest pool documents.
        vectors = _document_vectors(conn, pool_by_id) if any(key not in own for key in todo) else {}
        found = (
            _link_candidates(conn, task_id=task_id, walk_id=walk_id, programme=True)
            if not named
            else {}
        )
        carried = _user_decisions(conn, task_id, set(todo))
    # Find more evidence reads more documents per link.
    top_k = documents_per_link(context.context)
    usage = UsageAccumulator()
    place = plan.where
    jobs: list[_JudgeJob] = []
    for key in todo:
        link = graph.links[key]
        text = _link_item_text(graph, key, plan)
        if key in own:
            candidates = [
                pool_by_id[tss]
                for tss in sorted(own[key], key=str)
                if tss in pool_by_id and tss not in judged.get(key, set())
            ]
            chosen = rerank(ranker, candidates, intent=text, usage=usage)[:top_k]
        else:
            candidates = [doc for doc in pool if doc.tss_id not in judged.get(key, set())]
            chosen = nearest(embedder, candidates, vectors, text=text, k=top_k)
        for document in chosen:
            jobs.append(
                _JudgeJob(
                    key,
                    document,
                    text,
                    hashes[key],
                    link.source,
                    link.target,
                    neighbour_lines(graph, key),
                )
            )

    # The whole programme, on a full check: its own search's documents, judged
    # in the same pool as the connections' (no extra wait).
    if not named:
        candidates = [
            pool_by_id[c.tss_id] for c in found.get(PROGRAMME_KEY, []) if c.tss_id in pool_by_id
        ]
        whole = programme_item_text(plan)
        for document in rerank(ranker, candidates, intent=whole, usage=usage)[:JUDGE_TOP_K]:
            jobs.append(_JudgeJob(PROGRAMME_KEY, document, whole, "", "", "", ""))

    def run_job(job: _JudgeJob) -> CallOutcome[Any]:
        return _call(
            "toc_judge",
            lambda: backend.judge(
                item_text=job.item_text,
                population=plan.target_population,
                place=place or "not stated",
                document_id=str(job.document.tss_id),
                title=job.document.title,
                year=job.document.year,
                text=job.document.text,
                neighbours=job.neighbours,
            ),
        )

    find_more = context.context.get(TOC_CHECK_MODE_KEY) == "find_more"
    writer = _LinkWriter(
        task_id=task_id,
        walk_id=walk_id,
        rows=rows,
        hashes=hashes,
        find_more=find_more,
        started_by=context.context.get(TOC_STARTED_BY_KEY),
        study_links=set(context.context.get(TOC_STUDIES_KEY) or {}),
        carried=carried,
        usage=usage,
        write_item=item_writes(connect) if connect is not None else io.write_item,
    )
    # A link's rows go in once its last call is back.
    waiting = Counter(job.link_key for job in jobs if job.link_key != PROGRAMME_KEY)
    answered: dict[str, list[tuple[_JudgeJob, CallOutcome[Any]]]] = {}

    # The live count: "n of M documents", one tick per finished
    # call, coalesced by the hub as every stage's ticks are.
    judged_so_far = 0

    def publish() -> None:
        liveness.publish_progress(
            activity=activity("toc_judge.progress", done=judged_so_far, total=len(jobs)),
            done=judged_so_far,
            total=len(jobs),
            unit="documents",
        )

    def on_judged(job: _JudgeJob, outcome: CallOutcome[Any]) -> None:
        # Runs on the calling thread (``_map_traced``), so the writes never
        # share a connection across the pool's threads.
        nonlocal judged_so_far
        judged_so_far += 1
        if job.link_key != PROGRAMME_KEY:
            answered.setdefault(job.link_key, []).append((job, outcome))
            waiting[job.link_key] -= 1
            if waiting[job.link_key] == 0:
                writer.write(job.link_key, answered.pop(job.link_key))
        publish()

    if jobs:
        publish()
    outcomes = _map_traced(run_job, jobs, JUDGE_WORKERS, on_done=on_judged)

    programme: list[dict[str, Any]] = []
    for job, outcome in zip(jobs, outcomes, strict=True):
        if job.link_key != PROGRAMME_KEY:
            continue
        response = _outcome_value(outcome, usage)
        if response is None:
            writer.failed += 1
            continue
        support, quote = response.support, response.quote
        # A quote not in the text drops the answer to not_about (counted).
        if support != "not_about" and not quote_found(job.document.text, quote):
            writer.unverified += 1
            support = "not_about"
        about = support != "not_about"
        programme.append(
            {
                "tss": str(job.document.tss_id),
                "support": support,
                "quote": quote if about else None,
                "relevance": response.relevance if about else 0,
                "relevance_reason": response.relevance_reason if about else None,
                "robust_model": response.robust_model,
            }
        )

    # Classify and appraise run after the judge, on what it found on topic:
    # every other document is screened out at the end. The links' rows are
    # committed by now, so this read sees them.
    with io.read() as conn:
        on_topic = set(
            conn.execute(
                select(toc_item_evidence.c.task_source_snapshot_id)
                .where(toc_item_evidence.c.task_id == task_id)
                .where(toc_item_evidence.c.task_source_snapshot_id.in_(list(pool_by_id)))
                .where(toc_item_evidence.c.support != "not_about")
            ).scalars()
        )
    # Kept for classify and appraise, which weigh them like any document.
    on_topic |= {uuid.UUID(j["tss"]) for j in programme if j["support"] != "not_about"}
    # Only the documents this call read can be screened out: a judge on named
    # links or on the second search does not read the whole programme's
    # documents, whose on-topic judgements live in the programme event, not in
    # the evidence rows, and must stay in for classify and appraise. A retried
    # step also counts what its earlier attempt read.
    read = {job.document.tss_id for job in jobs} | {
        tss for written in done.values() for tss, _ in written
    }
    off_topic = read - on_topic

    def write(conn: Connection) -> None:
        # Every covered link now counts the judgements of its current wording;
        # a link with no call to make is moved here, the others moved with their
        # rows. Find more evidence leaves that alone: what it found waits as pending.
        log_ = writer.log
        for key in link_keys if not find_more else []:
            if key in writer.written or key in done:
                continue
            row = rows.links[key]
            store.update(
                conn,
                log_,
                toc_link,
                row.link_id,
                observed_revision=row.revision,
                values={"counted_hash": hashes[key], "kept_hash": None, "kept_by": None},
            )
        # One change record for the whole step, whatever the links committed.
        store.record(conn, task_id=task_id, run_id=run_id, step="toc_judge", log=log_)
        if programme:
            events.append(
                conn,
                task_id=task_id,
                run_id=run_id,
                event_type=PROGRAMME_EVENT,
                payload={"walk_id": str(walk_id), "judgements": programme},
            )
        if off_topic:
            screen_in(
                conn,
                task_id=task_id,
                run_id=run_id,
                context=ScreenContext(
                    scope_id=context.scope_id, intent=context.intent, context=context.context
                ),
                tss_ids=off_topic,
                status="not_relevant",
                reason=NOT_ABOUT_REASON,
                rescreen=True,
            )

    io.at_end(write)
    earlier = [support for written in done.values() for _, support in written]
    summary = {
        "links": len(link_keys),
        "screened_out_not_about": len(off_topic),
        "links_left_out": left_out,
        "calls": len(jobs),
        "failed_calls": writer.failed,
        "judgements": writer.stored + len(earlier),
        # The done row's "test them": judgements about the step.
        "test_them": writer.test_them + sum(support != "not_about" for support in earlier),
        "programme_judgements": len(programme),
        "unverified_dropped": writer.unverified,
        "links_already_written": len(done),
        "backend_mode": backend.mode,
        "usage_totals": usage.payload(),
    }
    log.info("toc_judge.done", **{k: v for k, v in summary.items() if k != "usage_totals"})
    return summary


def _judged_at_wording(
    conn: Connection, *, task_id: uuid.UUID, hashes: dict[str, str]
) -> dict[str, set[uuid.UUID]]:
    """Link → the documents already judged for it at its current wording (any walk)."""
    out: dict[str, set[uuid.UUID]] = {}
    if not hashes:
        return out
    for link_id, item, tss_id in conn.execute(
        select(
            toc_item_evidence.c.link_id,
            toc_item_evidence.c.item_hash,
            toc_item_evidence.c.task_source_snapshot_id,
        )
        .where(toc_item_evidence.c.task_id == task_id)
        .where(toc_item_evidence.c.link_id.in_([uuid.UUID(key) for key in hashes]))
    ):
        if hashes.get(str(link_id)) == item:
            out.setdefault(str(link_id), set()).add(tss_id)
    return out


@dataclass
class _LinkWriter:
    """Writes one link's judgements in a short transaction of its own.

    The insert of its ``toc_item_evidence`` rows and, outside Find more
    evidence, the move of its ``counted_hash`` to the current wording commit
    together, so a graph read sees the link's verdict as soon as it is judged.
    """

    task_id: uuid.UUID
    walk_id: uuid.UUID
    rows: store.GraphRows
    hashes: dict[str, str]
    find_more: bool
    started_by: Any
    study_links: set[str]
    carried: dict[tuple[str, uuid.UUID], dict[str, Any]]
    usage: UsageAccumulator
    write_item: ItemWrite
    #: The step's change log: the links' before-states, recorded once at the end.
    log: store.ChangeLog = field(default_factory=store.ChangeLog)
    written: set[str] = field(default_factory=set)
    stored: int = 0
    failed: int = 0
    unverified: int = 0
    test_them: int = 0

    def write(self, key: str, answered: list[tuple[_JudgeJob, CallOutcome[Any]]]) -> None:
        """Commit one link's rows and its counted hash.

        Args:
            key: The link.
            answered: Each of its jobs with the call's outcome.
        """
        values: list[dict[str, Any]] = []
        for job, outcome in answered:
            response = _outcome_value(outcome, self.usage)
            if response is None:
                self.failed += 1
                continue
            row = self._row(job, response)
            values.append(row)
            self.test_them += int(row["support"] != "not_about")
        def save(conn: Connection) -> store.ChangeLog:
            # A log of this try's own: a second try does not record the link twice.
            link_log = store.ChangeLog()
            for row in values:
                store.insert(conn, store.ChangeLog(), toc_item_evidence, row)
            if not self.find_more:
                link_row = self.rows.links[key]
                store.update(
                    conn,
                    link_log,
                    toc_link,
                    link_row.link_id,
                    observed_revision=link_row.revision,
                    values={"counted_hash": self.hashes[key], "kept_hash": None, "kept_by": None},
                )
            return link_log

        link_log = self.write_item(save)
        self.log.before.extend(link_log.before)
        self.log.skipped.extend(link_log.skipped)
        self.stored += len(values)
        self.written.add(key)

    def _row(self, job: _JudgeJob, response: Any) -> dict[str, Any]:
        text = job.document.text
        support, quote = response.support, response.quote
        # A quote not in the text drops the answer to not_about (counted).
        if support != "not_about" and not quote_found(text, quote):
            self.unverified += 1
            support = "not_about"
        about = support != "not_about"
        # A case study only from a document about the step, with a quote in its text.
        case = response.case_study if about else None
        if case is not None and not quote_found(text, case.quote):
            case = None
        indicator = response.indicator
        # One box per judgement row: the case study's box wins; an indicator
        # naming the other end of the link is dropped.
        if case is not None and indicator is not None and indicator.box != case.box:
            indicator = None
        box_end = case.box if case is not None else (indicator.box if indicator else None)
        supports = support in ("strong", "weak")
        return {
            "evidence_id": uuid.uuid4(),
            "task_id": self.task_id,
            "link_id": uuid.UUID(job.link_key),
            "case_box_id": (
                uuid.UUID(job.source_key if box_end == "source" else job.target_key)
                if box_end
                else None
            ),
            "task_source_snapshot_id": job.document.tss_id,
            "capability_run_id": self.walk_id,
            "support": support,
            "quote": quote if about else None,
            "relevance": response.relevance if about else 0,
            "relevance_reason": response.relevance_reason if about else None,
            "condition": response.condition if supports else None,
            "case_study": (
                {
                    "programme": case.programme,
                    "place": case.place,
                    "note": case.note,
                    "quote": case.quote,
                }
                if case is not None
                else None
            ),
            "indicator": indicator.text if indicator is not None else None,
            # Stored as the judge said it; it counts only when classify,
            # which now runs after the judge, also calls it a modelling study.
            "robust_model": response.robust_model,
            "item_hash": job.item_hash,
            # A study the user added and their earlier decisions on this
            # document for this link, carried to the new wording.
            "added_by": self.started_by if job.link_key in self.study_links else None,
            # What Find more evidence found waits for the user's Accept; a
            # document not about the step changes nothing, so it does not wait.
            "status": "pending" if self.find_more and about else "counted",
            **self.carried.get((job.link_key, job.document.tss_id), {}),
        }


def _written_by_this_step(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    walk_id: uuid.UUID,
    hashes: dict[str, str],
) -> dict[str, list[tuple[uuid.UUID, str]]]:
    """The links an earlier attempt of this step already wrote, at their current wording.

    A link's rows commit as it is judged, so a component retry finds the
    rows the failed attempt wrote. They are this walk's rows at the link's
    current hash, written since this step's first attempt started: rows the
    walk's first judge wrote before the second search are older, so the
    second search still judges its links.

    Args:
        conn: Open connection.
        task_id: The task.
        run_id: This attempt's run.
        walk_id: The walk.
        hashes: Link → its current item hash.

    Returns:
        Link → ``(document, support)`` of each row already written.
    """
    if not hashes:
        return {}
    component = conn.execute(
        select(event_log.c.payload["component"].astext)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.run_id == run_id)
        .where(event_log.c.event_type == "run.started")
    ).scalar_one_or_none()
    if component is None:
        return {}
    first_start = conn.execute(
        select(runs.c.started_at)
        .join(event_log, (event_log.c.run_id == runs.c.run_id) & (event_log.c.task_id == task_id))
        .where(runs.c.task_id == task_id)
        .where(runs.c.capability_run_id == walk_id)
        .where(event_log.c.event_type == "run.started")
        .where(event_log.c.payload["component"].astext == component)
        .order_by(runs.c.started_at)
        .limit(1)
    ).scalar_one_or_none()
    if first_start is None:
        return {}
    out: dict[str, list[tuple[uuid.UUID, str]]] = {}
    for row in conn.execute(
        select(
            toc_item_evidence.c.link_id,
            toc_item_evidence.c.item_hash,
            toc_item_evidence.c.task_source_snapshot_id,
            toc_item_evidence.c.support,
        )
        .where(toc_item_evidence.c.task_id == task_id)
        .where(toc_item_evidence.c.capability_run_id == walk_id)
        .where(toc_item_evidence.c.link_id.in_([uuid.UUID(key) for key in hashes]))
        .where(toc_item_evidence.c.created_at >= first_start)
    ):
        key = str(row.link_id)
        if hashes.get(key) == row.item_hash:
            out.setdefault(key, []).append((row.task_source_snapshot_id, row.support))
    return out


@short_transactions
def toc_search_again_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: TocBackend,
    ranker: RankingBackend | None = None,
    embedder: EmbeddingBackend | None = None,
    connect: ConnectFactory | None = None,
) -> dict[str, Any]:
    """One more search for the links the judge left thin, then judge what it found.

    The runner has already dispatched and joined one reformulated item search
    per link whose verdict was *Not enough evidence* after the judge (stage
    ``toc_retry_searches``): the same five calls, in the words of the research
    that would test the step, with the link's earlier queries ruled out. This
    step picks each such link's new documents, leaving out those already
    judged, and judges them; their judgements count like the first round's.
    The picks are saved before the judge starts, so a step run again after a
    stop does not pick again, and the judge leaves alone the links it wrote.

    Args:
        target: The step's database access (a connection works too).
        task_id: The task.
        run_id: This run.
        context: The check walk's intent record.
        backend: The ToC model seam.
        ranker: The rerank backend, or ``None`` to keep order.
        embedder: The embedding backend for the shared pool, or ``None``.
        connect: Opens the judge's short per-link transactions, or ``None``.

    Returns:
        The links searched again, the select counts and the judge counts.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        walk_id = walk_of_run(conn, task_id=task_id, run_id=run_id)
        retried = {
            link
            for child, link in _child_links(conn, task_id=task_id, walk_id=walk_id).items()
            if child in _retry_children(conn, task_id=task_id, walk_id=walk_id)
        }
    if not retried:
        return {"links": 0, "backend_mode": backend.mode}
    picked = toc_select_scope(
        io,
        task_id=task_id,
        run_id=run_id,
        context=context,
        backend=backend,
        embedder=embedder,
        only=retried,
        exclude_judged=True,
    )
    judged = toc_judge_scope(
        io,
        task_id=task_id,
        run_id=run_id,
        context=context,
        backend=backend,
        ranker=ranker,
        embedder=embedder,
        only=retried,
        connect=connect,
    )
    return {
        "links": len(retried),
        "backend_mode": backend.mode,
        **{f"select_{k}": v for k, v in picked.items() if k != "usage_totals"},
        **{k: v for k, v in judged.items() if k != "links"},
    }


def _retry_children(conn: Connection, *, task_id: uuid.UUID, walk_id: uuid.UUID) -> set[uuid.UUID]:
    """The walk's reformulated item-search children (their context carries the earlier queries)."""
    rows = conn.execute(
        select(capability_run.c.capability_run_id)
        .select_from(
            capability_run.join(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.parent_capability_run_id == walk_id)
        .where(evidence_scope.c.context.has_key(TOC_REFORMULATE_KEY))
    ).scalars()
    return set(rows)
