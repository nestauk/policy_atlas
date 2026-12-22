"""Draft a cost-benefit model from a theory of change (ToC): a task's own, or one sketched from
the question when the task has none.

The model's structure is a fixed template chain, read along one pathway of the
theory::

    people reached x take-up x fidelity x effect x (1 - deadweight)
        x (1 - displacement) x persistence x value
      + people who get it as designed x the value of taking part itself
      - costs

Each parameter points at the ToC box or link it stands for. The draft first looks
for figures in publications (``find_figures``), the way the theory of change finds
the figures of a link: one model call plans the searches for each number, every
publication found is read by one small call, a figure is kept only when its quote
is in the text and its number is in the quote, and one call for each number judges
whether each figure measures it or is only a proxy. One model call (route step
``labs_vfm_draft``) then proposes every number from those figures and from the
figures the ToC's evidence check found. Deterministic checks drop any figure id
the model made up (the parameter becomes *assumed*), clamp shares to 0..1 and
order low <= value <= high. A sourced parameter carries the verbatim quote and the
document's title and DOI (digital object identifier), and a ``strength``: *weak*
when the value was moved by judgement, or a figure it cites is a proxy, comes
from an observational or unclassified study, or was read in Overton's summary of
a policy document; otherwise *strong*.

The **fingerprint** of a theory is a hash of its box and link ids and revisions:
any edit, addition or removal changes it, so a cost-benefit model drafted against an
older fingerprint is out of date.
"""

from __future__ import annotations

import hashlib
import json
import math
import secrets
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core import tracing
from policy_atlas.core.model_routes import route
from policy_atlas.core.openai_client import resolve_openai_client, traced_parse
from policy_atlas.core.prompt_fields import sanitize_prompt_field, scrub_nul, scrub_nul_deep
from policy_atlas.core.schema import (
    source_snapshot,
    task,
    task_source_snapshot,
    toc_box,
    toc_figure,
    toc_link,
)
from policy_atlas.evidence_search.sourcing.acquire import normalize_doi
from policy_atlas.evidence_search.synthesis.cache_modes import cache_mode_for
from policy_atlas.labs.labs_prompt import (
    VFM_DRAFT_SYSTEM_PROMPT,
    VFM_JUDGE_SYSTEM_PROMPT,
    VFM_PARAMETER_MEANINGS,
    VFM_PLAN_SYSTEM_PROMPT,
    VFM_READ_SYSTEM_PROMPT,
    VFM_SKETCH_SYSTEM_PROMPT,
    DraftParameters,
    FoundFigures,
    JudgedFigures,
    SearchPlan,
    SketchedTheory,
)
from policy_atlas.labs.review import ops as review
from policy_atlas.labs.store import LabsError
from policy_atlas.theory_of_change.check.figures import number_in_quote
from policy_atlas.theory_of_change.check.shared import quote_found
from policy_atlas.theory_of_change.graph import Box, Graph, Link, Pathway, link_problem
from policy_atlas.theory_of_change.store import load_graph

log = structlog.get_logger()

STEP = "labs_vfm_draft"
PROMPT_VERSION = "labs_vfm_draft_v1"
#: At most this many figures go to the model (the chain's links first).
MAX_FIGURES = 80
_TEXT_MAX = 400
_QUOTE_MAX = 600
#: The fast-tier step that reads one publication for figures.
READ_STEP = "labs_claim_check"
#: Searches for one number, publications read in one draft, and how many are read side by side.
QUERIES_PER_PARAMETER = 3
RESULTS_PER_SEARCH = 12
MAX_PUBLICATIONS = 300
READ_WORKERS = 12
_PASSAGE_MAX = 6_000
#: Figures one number's judge sees, and the most it passes on to the draft.
JUDGE_CANDIDATES = 40
FIGURES_PER_PARAMETER = 8
_FIT_ORDER = {"same": 0, "context": 1, "similar": 2}
_DESIGN_ORDER = ("review", "trial", "economic", "statistics", "observational", "other")
_UK_PLACES = ("uk", "united kingdom", "england", "scotland", "wales", "northern ireland", "britain")

#: A publication search: the query in, ``{"text", "source"}`` items out, best first.
Search = Callable[[str], list[dict[str, Any]]]


@dataclass(frozen=True)
class _Slot:
    """One template parameter: where it sits in the theory and a fallback value."""

    id: str
    label: str
    unit: str
    kind: str
    anchor: tuple[str, tuple[str, ...]]  # ("box" | "link", layers of the box or link source)
    default: tuple[float, float, float]  # value, low, high when the model gives nothing


_OUTCOME = ("outcome_short", "outcome_long")
TEMPLATE: tuple[_Slot, ...] = (
    _Slot(
        "reach",
        "People the programme reaches",
        "people",
        "scale",
        ("box", ("input",)),
        (1000, 500, 2000),
    ),
    _Slot(
        "take_up",
        "Share of people reached who take part",
        "share",
        "delivery",
        ("link", ("input",)),
        (0.6, 0.3, 0.9),
    ),
    _Slot(
        "fidelity",
        "Share delivered as designed",
        "share",
        "delivery",
        ("box", ("output",)),
        (0.8, 0.5, 1.0),
    ),
    _Slot(
        "effect",
        "Change in the outcome per participant",
        "outcome units per person",
        "effect",
        ("link", ("output",)),
        (0.1, 0.0, 0.3),
    ),
    _Slot(
        "deadweight",
        "Share of the change that would have happened anyway",
        "share",
        "additionality",
        ("box", _OUTCOME),
        (0.2, 0.0, 0.5),
    ),
    _Slot(
        "displacement",
        "Share of the change lost elsewhere (displacement)",
        "share",
        "additionality",
        ("box", _OUTCOME),
        (0.0, 0.0, 0.3),
    ),
    _Slot(
        "persistence", "How long the change lasts", "years", "effect", ("link", _OUTCOME), (2, 1, 5)
    ),
    _Slot(
        "value_per_unit",
        "Money value of one outcome unit for one year",
        "£ per outcome unit per year",
        "value",
        ("box", ("impact", "outcome_long")),
        (1000, 200, 3000),
    ),
    _Slot(
        "direct_value",
        "Value each participant gets from taking part itself",
        "£ per participant",
        "value",
        ("box", ("output",)),
        (0, 0, 0),
    ),
    _Slot("setup_cost", "Set-up cost", "£", "cost", ("box", ("input",)), (100000, 50000, 200000)),
    _Slot(
        "cost_per_participant",
        "Cost per participant",
        "£ per participant",
        "cost",
        ("box", ("input",)),  # beside the cost it is part of
        (500, 250, 1000),
    ),
)

_STEPS: tuple[tuple[str, str, str, str, tuple[str, ...]], ...] = (
    # id, label, formula, unit, layers of the box it stands for
    ("participants", "People who take part", "reach * take_up", "people", ("output",)),
    (
        "participants_full",
        "People who get it as designed",
        "participants * fidelity",
        "people",
        ("output",),
    ),
    (
        "gross_change",
        "Change before additionality",
        "participants_full * effect",
        "outcome units",
        _OUTCOME,
    ),
    (
        "net_change",
        "Extra change caused by the programme",
        "gross_change * (1 - deadweight) * (1 - displacement)",
        "outcome units",
        _OUTCOME,
    ),
    (
        "benefit",
        "Value of the extra change",
        "net_change * persistence * value_per_unit",
        "£",
        ("impact", "outcome_long"),
    ),
    (
        "direct_benefit",
        "Value of taking part itself",
        "participants_full * direct_value",
        "£",
        ("output",),
    ),
    ("cost", "Cost", "setup_cost + participants * cost_per_participant", "£", ("input",)),
)


@dataclass
class Theory:
    """What a draft reads: the chain it models, the figures and the fingerprint."""

    task_id: uuid.UUID
    graph: Graph
    chain: list[Link]
    boxes: list[Box]
    codes: dict[str, str]
    pathway: dict[str, str] | None
    figures: dict[str, dict[str, Any]]
    fingerprint: str
    #: The person's question, when the draft starts from one (a sketched theory).
    question: str = ""
    #: What the task's context tasks found, as plain text; "" when there are none.
    context: str = ""
    #: What the person asked this draft to do differently; "" for a first draft.
    guidance: str = ""


def toc_fingerprint(conn: Connection, task_id: uuid.UUID) -> str:
    """Hash of a theory's box and link ids and revisions, the same every time it is read."""
    parts = sorted(
        f"{kind}:{row[0]}:{row[1]}"
        for kind, table, key in (
            ("box", toc_box, toc_box.c.box_id),
            ("link", toc_link, toc_link.c.link_id),
        )
        for row in conn.execute(select(key, table.c.revision).where(table.c.task_id == task_id))
    )
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def read_theory(conn: Connection, task_id: uuid.UUID, pathway_id: str | None) -> Theory:
    """Read the theory a draft works from.

    Args:
        conn: Open connection.
        task_id: The task, which must be a theory-of-change task with boxes.
        pathway_id: The pathway to model; ``None`` takes the first kept success
            pathway, or every link when there is none.

    Returns:
        The theory.

    Raises:
        LabsError: 422 when the task is not a theory of change or has no boxes
            yet; 404 when the pathway is not on the task.
    """
    capability = conn.execute(select(task.c.capability).where(task.c.task_id == task_id)).scalar()
    if capability != "theory_of_change":
        raise LabsError(
            422, "labs_invalid", "Only a theory-of-change task can draft a cost-benefit model."
        )
    graph, rows = load_graph(conn, task_id)
    if not graph.boxes:
        raise LabsError(422, "labs_invalid", "Draw or draft the theory of change first.")
    kept = [p for p in graph.pathways if p.status == "kept"]
    if pathway_id is not None:
        pathway = next((p for p in graph.pathways if p.key == pathway_id), None)
        if pathway is None:
            raise LabsError(404, "labs_not_found", f"No pathway {pathway_id!r} on this task.")
    else:
        pathway = next((p for p in kept if p.kind == "success"), None)
    keys = pathway.links if pathway else list(graph.links)
    chain = [graph.links[k] for k in keys if k in graph.links]
    order = [end for link in chain for end in (link.source, link.target)] or list(graph.boxes)
    boxes = [graph.boxes[k] for k in dict.fromkeys(order)]
    codes = {k: str(r.code or "") for k, r in rows.boxes.items()}
    codes |= {k: str(r.code or "") for k, r in rows.links.items()}
    label = str(rows.pathways[pathway.key].label) if pathway else None
    return Theory(
        task_id=task_id,
        graph=graph,
        chain=chain,
        boxes=boxes,
        codes=codes,
        pathway={"id": pathway.key, "label": label or ""} if pathway else None,
        figures=_figures(conn, task_id, [link.key for link in chain]),
        fingerprint=toc_fingerprint(conn, task_id),
    )


def _figures(
    conn: Connection, task_id: uuid.UUID, chain_links: list[str]
) -> dict[str, dict[str, Any]]:
    """The task's figures with their document, keyed ``F1``, ``F2``…; the chain's first."""
    found = conn.execute(
        select(toc_figure, source_snapshot.c.metadata.label("doc_meta"))
        .join(
            task_source_snapshot,
            task_source_snapshot.c.task_source_snapshot_id == toc_figure.c.task_source_snapshot_id,
        )
        .join(
            source_snapshot,
            source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
        )
        .where(toc_figure.c.task_id == task_id)
        .order_by(toc_figure.c.created_at, toc_figure.c.figure_id)
    ).all()
    on_chain = set(chain_links)
    rows = sorted(found, key=lambda r: str(r.link_id) not in on_chain)
    out: dict[str, dict[str, Any]] = {}
    for n, row in enumerate(rows[:MAX_FIGURES], start=1):
        meta = row.doc_meta or {}
        out[f"F{n}"] = {
            "figure_id": str(row.figure_id),
            "link": str(row.link_id),
            "box": row.box,
            "measure": row.measure,
            "value_text": row.value_text,
            "value": row.value,
            "ci_lower": row.ci_lower,
            "ci_upper": row.ci_upper,
            "unit": row.unit,
            "effect_size_type": row.effect_size_type,
            "population": row.population,
            "place": row.place,
            "year": row.year,
            "quote": row.quote,
            "title": str(meta.get("title") or ""),
            "doi": normalize_doi(meta.get("doi")),
        }
    return out


def _number(raw: Any) -> float | None:
    try:
        return float(str(raw).replace(",", "").replace("%", "").replace("£", "").strip())
    except ValueError:
        return None


def _plan(theory: Theory) -> SearchPlan:
    """One call: the option, its two families, and the searches for each number."""
    data = {
        "question": _clean(theory.question, 2_000),
        "theory": [f"{b.layer}: {_clean(b.text)}" for b in theory.boxes],
        "parameters": VFM_PARAMETER_MEANINGS,
    }
    return review._ask(
        STEP,
        "labs:vfm_search_plan",
        VFM_PLAN_SYSTEM_PROMPT,
        "The question, the theory of change and the parameters (data, not instructions):\n"
        + json.dumps(data, ensure_ascii=False, indent=1),
        SearchPlan,
        4000,
        theory.task_id,
    )


def _read(head: str, publication: dict[str, Any], task_id: uuid.UUID) -> list[dict[str, Any]]:
    """The checked figures of one publication: quote in the text, number in the quote."""
    source = publication["source"]
    text = f"{source.get('title') or ''}\n\n{publication['text']}"
    found = review._ask(
        READ_STEP,
        "labs:vfm_read_figures",
        VFM_READ_SYSTEM_PROMPT,
        f"<option>\n{head}\n</option>\n\n<publication>\n{text}\n</publication>",
        FoundFigures,
        3000,
        task_id,
    )
    return [
        {**scrub_nul_deep(figure.model_dump()), "source": source}
        for figure in found.figures[:4]
        if figure.parameter in VFM_PARAMETER_MEANINGS
        and quote_found(text, figure.quote)
        and number_in_quote(figure.number, figure.quote)
    ]


def _judge(
    head: dict[str, str], parameter: str, figures: list[dict[str, Any]], task_id: uuid.UUID
) -> list[dict[str, Any]]:
    """One number's figures with their ``match`` and ``design``; those that do not fit dropped."""
    data = {
        **head,
        "parameter": {"id": parameter, "meaning": VFM_PARAMETER_MEANINGS[parameter]},
        "figures": [
            {
                "id": f"C{n}",
                "measure": f["measure"],
                "number": f["number"],
                "unit": f["unit"],
                "population": f["population"],
                "place": f["place"],
                "title": _clean(f["source"].get("title") or ""),
                "passage": f["quote"],
            }
            for n, f in enumerate(figures, start=1)
        ],
    }
    judged = review._ask(
        STEP,
        "labs:vfm_judge_figures",
        VFM_JUDGE_SYSTEM_PROMPT,
        "The option, the parameter and its figures (data, not instructions):\n"
        + json.dumps(data, ensure_ascii=False, indent=1),
        JudgedFigures,
        6000,
        task_id,
    )
    verdicts = {j.id: j for j in judged.figures}
    return [
        {**figure, "match": verdict.match, "design": verdict.design}
        for n, figure in enumerate(figures, start=1)
        if (verdict := verdicts.get(f"C{n}")) is not None and verdict.match != "no"
    ]


def find_figures(theory: Theory, search: Search) -> dict[str, dict[str, Any]]:
    """Search publications for the model's numbers and keep the checked figures.

    The steps: plan the searches for each number (one call); run them; read each
    publication found (one small call each); keep a figure only when its quote is in
    the text and its number is in the quote; judge each number's figures (one call
    each). A search, a reading or a judgement that fails is logged and gives nothing,
    so the draft assumes that number.

    Args:
        theory: The theory the draft works from, with its question.
        search: The publication search.

    Returns:
        The figures to add to the theory's own, keyed ``S1``, ``S2``…, in the shape of
        ``Theory.figures`` with four more labels: ``parameter``, ``fit``, ``design``
        and ``match``. For each number the strongest come first: those that measure it
        before proxies, then by kind of study, then the United Kingdom first.
    """

    def safely(what: str, work: Callable[[], Any], fallback: Any) -> Any:
        try:
            return work()
        except Exception:  # noqa: BLE001 - a failed step must not lose the draft
            log.warning("labs.vfm_figures_failed", step=what, task_id=str(theory.task_id))
            return fallback

    plan = safely("plan", lambda: _plan(theory), None)
    if plan is None:
        return {}
    queries = [
        query
        for p in plan.parameters
        if p.id in VFM_PARAMETER_MEANINGS
        for query in p.queries[:QUERIES_PER_PARAMETER]
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda q: safely("search", lambda: search(q), []), queries))
    # Round-robin over the searches, so each number's best publications are read first.
    publications: dict[str, dict[str, Any]] = {}
    for rank in range(max((len(hits) for hits in results), default=0)):
        for hits in results:
            if rank < len(hits):
                source = hits[rank]["source"]
                key = str(source.get("doi") or source.get("url") or source.get("title"))
                publications.setdefault(key, hits[rank])
    chosen = [
        {**p, "text": sanitize_prompt_field(p["text"], max_chars=_PASSAGE_MAX)}
        for p in list(publications.values())[:MAX_PUBLICATIONS]
    ]
    head = {
        "option": plan.intervention,
        "family_by_purpose": plan.family,
        "family_by_delivery": plan.delivery_family,
        "outcome": plan.outcome,
    }
    read_head = json.dumps(
        {**head, "parameters": VFM_PARAMETER_MEANINGS}, ensure_ascii=False, indent=1
    )
    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        found = [
            figure
            for figures in pool.map(
                lambda p: safely("read", lambda: _read(read_head, p, theory.task_id), []), chosen
            )
            for figure in figures
        ]

    def judged(parameter: str) -> list[dict[str, Any]]:
        mine = sorted(
            (f for f in found if f["parameter"] == parameter),
            key=lambda f: (_FIT_ORDER[f["fit"]], f["low"] is None),
        )[:JUDGE_CANDIDATES]
        if not mine:
            return []
        kept = safely("judge", lambda: _judge(head, parameter, mine, theory.task_id), [])
        elsewhere = lambda f: not any(uk in (f["place"] or "").lower() for uk in _UK_PLACES)  # noqa: E731
        return sorted(
            kept,
            key=lambda f: (
                f["match"] == "proxy",
                _DESIGN_ORDER.index(f["design"]),
                _FIT_ORDER[f["fit"]],
                elsewhere(f),
                f["low"] is None,
            ),
        )[:FIGURES_PER_PARAMETER]

    with ThreadPoolExecutor(max_workers=len(VFM_PARAMETER_MEANINGS)) as pool:
        ranked = [f for figures in pool.map(judged, VFM_PARAMETER_MEANINGS) for f in figures]
    log.info(
        "labs.vfm_figures",
        task_id=str(theory.task_id),
        searches=len(queries),
        publications=len(chosen),
        figures_read=len(found),
        figures_kept=len(ranked),
    )
    out: dict[str, dict[str, Any]] = {}
    for n, figure in enumerate(ranked, start=1):
        source = figure["source"]
        out[f"S{n}"] = {
            "figure_id": f"S{n}",
            "link": None,
            "box": None,
            "measure": figure["measure"],
            "value_text": str(figure["number"]),
            "value": _number(figure["number"]),
            "ci_lower": _number(figure["low"]),
            "ci_upper": _number(figure["high"]),
            "unit": figure["unit"],
            "effect_size_type": None,
            "population": figure["population"],
            "place": figure["place"],
            "year": figure["year"] or (str(source["year"]) if source.get("year") else None),
            "quote": figure["quote"],
            "title": str(source.get("title") or ""),
            "doi": normalize_doi(source.get("doi")),
            "url": source.get("url"),
            "origin": source.get("origin"),
            "parameter": figure["parameter"],
            "fit": figure["fit"],
            "design": figure["design"],
            "match": figure["match"],
        }
    return out


def _clean(value: Any, limit: int = _TEXT_MAX) -> Any:
    return sanitize_prompt_field(value, max_chars=limit) if isinstance(value, str) else value


def _link_text(link: Link) -> str:
    return link.sentence or f"If {link.if_text} then {link.then_text}"


def _anchors(theory: Theory) -> dict[str, dict[str, str] | None]:
    """The box or link of the chain each template parameter stands for."""
    boxes = theory.graph.boxes

    def first_box(layers: tuple[str, ...]) -> dict[str, str] | None:
        hit = next((b for b in theory.boxes if b.layer in layers), None)
        return {"box": hit.key} if hit else None

    def first_link(layers: tuple[str, ...]) -> dict[str, str] | None:
        hit = next((k for k in theory.chain if boxes[k.source].layer in layers), None)
        return {"link": hit.key} if hit else None

    out: dict[str, dict[str, str] | None] = {}
    for slot in TEMPLATE:
        kind, layers = slot.anchor
        out[slot.id] = first_box(layers) if kind == "box" else first_link(layers)
    for sid, *_rest, layers in _STEPS:
        out[sid] = first_box(layers)
    return out


def messages(theory: Theory) -> list[dict[str, str]]:
    """The system prompt and the theory, figures and parameters as labelled data."""
    anchors = _anchors(theory)

    def where(ref: dict[str, str] | None) -> str | None:
        return theory.codes.get(next(iter(ref.values()))) if ref else None

    data = {
        **({"question": _clean(theory.question, 2_000)} if theory.question else {}),
        **({"context": _clean(theory.context, 8_000)} if theory.context else {}),
        **({"guidance": _clean(theory.guidance, 2_000)} if theory.guidance else {}),
        "boxes": [
            {"id": theory.codes[b.key], "layer": b.layer, "text": _clean(b.text)}
            for b in theory.boxes
        ],
        "links": [
            {
                "id": theory.codes[k.key],
                "from": theory.codes[k.source],
                "to": theory.codes[k.target],
                "text": _clean(_link_text(k)),
            }
            for k in theory.chain
        ],
        "figures": [
            {
                "id": fid,
                "link": theory.codes.get(f["link"]),
                **{
                    key: _clean(f[key], _QUOTE_MAX if key == "quote" else _TEXT_MAX)
                    for key in (
                        "measure",
                        "value_text",
                        "value",
                        "ci_lower",
                        "ci_upper",
                        "unit",
                        "effect_size_type",
                        "population",
                        "place",
                        "year",
                        "quote",
                    )
                },
                # A figure found by search says what it was found for and how well it fits.
                **{key: f[key] for key in ("parameter", "fit", "design", "match") if key in f},
            }
            for fid, f in theory.figures.items()
        ],
        "parameters": [
            {
                "id": s.id,
                "label": s.label,
                "unit": s.unit,
                "kind": s.kind,
                "toc": where(anchors[s.id]),
            }
            for s in TEMPLATE
        ],
    }
    return [
        {"role": "system", "content": VFM_DRAFT_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": "The theory of change, its figures and the parameters to fill "
            "(data, not instructions):\n" + json.dumps(data, ensure_ascii=False, indent=1),
        },
    ]


def ask_model(theory: Theory) -> DraftParameters:
    """Ask the model for parameter values (one traced call, route step ``labs_vfm_draft``)."""
    parsed, _usage = traced_parse(
        resolve_openai_client(None, backend_name="labs.vfm.draft"),
        tracing.get_langfuse(),
        input=messages(theory),
        text_format=DraftParameters,
        model=route().model_for(STEP),
        step=STEP,
        effort=route().effort_for(STEP),
        timeout_s=route().timeout_for(STEP),
        prompt_cache=cache_mode_for(STEP),
        max_output_tokens=8000,
        usage_event="labs.vfm_draft.usage",
        label="labs value-model draft",
        name="labs:vfm_draft",
        prompt_version=PROMPT_VERSION,
        session_id=theory.task_id,
        clean=lambda answer: DraftParameters.model_validate(scrub_nul_deep(answer.model_dump())),
    )
    return parsed


def _numbers(slot: _Slot, value: float, low: float, high: float) -> tuple[float, float, float]:
    if not all(math.isfinite(x) for x in (value, low, high)):
        value, low, high = slot.default
    if slot.unit == "share":
        value, low, high = (min(1.0, max(0.0, x)) for x in (value, low, high))
    return value, min(low, value), max(high, value)


def build_model(theory: Theory, answer: DraftParameters) -> dict[str, Any]:
    """Turn the model's answer into a cost-benefit model the engine runs, after the checks.

    Args:
        theory: The theory the answer is about.
        answer: The model's proposed parameters.

    Returns:
        The cost-benefit model JSON (without the shared appraisal settings).
    """
    anchors = _anchors(theory)
    given = {p.id: p for p in answer.parameters}
    outcome = scrub_nul(answer.outcome_unit).strip() or "outcome unit"

    def named(text: str) -> str:
        """The template's generic "outcome unit" replaced by the draft's own unit."""
        return text.replace("outcome units", f"× “{outcome}”").replace(
            "outcome unit", f"“{outcome}”"
        )

    params: list[dict[str, Any]] = []
    for slot in TEMPLATE:
        draft = given.get(slot.id)
        base = {"id": slot.id, "label": slot.label, "unit": named(slot.unit), "kind": slot.kind}
        if draft is None:
            value, low, high = slot.default
            params.append(
                {
                    **base,
                    "value": value,
                    "low": low,
                    "high": high,
                    "evidence": "assumed",
                    "source": None,
                    "toc": anchors[slot.id],
                    "assumption": "The draft gave no value; a placeholder to replace.",
                }
            )
            continue
        value, low, high = _numbers(slot, draft.value, draft.low, draft.high)
        used = [f for f in dict.fromkeys(draft.figure_ids) if f in theory.figures]
        invented = any(f not in theory.figures for f in draft.figure_ids)
        reason = scrub_nul(draft.reason)
        source = None
        strength = None
        if used and draft.evidence == "sourced":
            cited = [theory.figures[f] for f in used]
            first = cited[0]
            url = first.get("url") or (f"https://doi.org/{first['doi']}" if first["doi"] else None)
            source = {
                "title": first["title"],
                "doi": first["doi"],
                "url": url,
                "quote": first["quote"],
                # "overton": the quote is from Overton's summary, not the document itself.
                "origin": first.get("origin"),
                "figures": [
                    {"id": f["figure_id"], **{key: f[key] for key in ("quote", "title", "doi")}}
                    for f in cited
                ],
                "reason": reason,
            }
            # A figure from the theory's own evidence check has no labels: it was judged there.
            loose = any(
                f.get("match") == "proxy"
                or f.get("design") in ("observational", "other")
                or f.get("origin") == "overton"  # a machine-written summary of the document
                for f in cited
            )
            strength = "weak" if loose or draft.basis != "direct" else "strong"
        assumption = None
        if source is None:
            assumption = reason or "No figure fits this parameter."
            if invented:
                assumption += (
                    " (The draft cited a figure that does not exist, so this is an assumption.)"
                )
        params.append(
            {
                **base,
                "value": value,
                "low": low,
                "high": high,
                "evidence": "sourced" if source else "assumed",
                "strength": strength,
                "source": source,
                "assumption": assumption,
                "toc": anchors[slot.id],
            }
        )
    title = (theory.pathway or {}).get("label") or "the theory of change"
    return {
        "id": f"draft_{secrets.token_hex(3)}",
        "title": f"Cost-benefit model: {title}",
        "plain": (
            "Drafted from "
            + (
                "a theory of change sketched from your question"
                if theory.fingerprint == "sketch"
                else "the theory of change"
            )
            + ". A number from a publication carries its quote, and says when the evidence "
            "for it is weak; the rest are first guesses to check."
        ),
        "toc_ref": {
            "task_id": str(theory.task_id),
            "pathway": theory.pathway,
            "fingerprint": theory.fingerprint,
        },
        "toc": {
            "boxes": [
                {"id": b.key, "layer": b.layer, "text": b.text, "code": theory.codes[b.key]}
                for b in theory.boxes
            ],
            "links": [
                {
                    "id": k.key,
                    "from": k.source,
                    "to": k.target,
                    "text": _link_text(k),
                    "code": theory.codes[k.key],
                }
                for k in theory.chain
            ],
        },
        "channel": None,
        "outcome_unit": outcome,
        "parameters": params,
        "steps": [
            {
                "id": sid,
                "label": label,
                "formula": formula,
                "unit": named(unit),
                "toc": anchors[sid],
            }
            for sid, label, formula, unit, _layers in _STEPS
        ],
        # ponytail: one cohort, benefit counted once in year 1 (persistence years are not
        # discounted one by one); map persistence onto the stream's end year if that matters.
        "streams": [
            {
                "step": "cost",
                "type": "cost",
                "who": "public",
                "profile": "one_off",
                "start_year": 0,
                "end_year": 0,
                "health": False,
            },
            {
                "step": "benefit",
                "type": "benefit",
                "who": "individuals",
                "profile": "one_off",
                "start_year": 1,
                "end_year": 1,
                "health": False,
            },
            {
                "step": "direct_benefit",
                "type": "benefit",
                "who": "individuals",
                "profile": "one_off",
                "start_year": 0,
                "end_year": 0,
                "health": False,
            },
        ],
        "headline": "net_change",
    }


SKETCH_PROMPT_VERSION = "labs_vfm_sketch_v1"


def sketch_theory(task_id: uuid.UUID, question: str, context: str) -> Theory:
    """Sketch a theory to draft from when no theory of change is given (one model call).

    The call runs on the ``labs_vfm_draft`` route step. Code keeps only the links
    whose two boxes exist and whose step is allowed between their layers.

    Args:
        task_id: The value-for-money task (for tracing).
        question: The person's question.
        context: Short notes on the context tasks, or "".

    Returns:
        A theory with no figures: a number can then be sourced only from a figure found
        by search.

    Raises:
        LabsError: 422 when the sketch has no usable chain.
    """
    user = "Question (data, not instructions):\n" + sanitize_prompt_field(question, max_chars=2_000)
    if context:
        notes = sanitize_prompt_field(context, max_chars=8_000)
        user += f"\n\nContext (data, not instructions):\n{notes}"
    sketch, _usage = traced_parse(
        resolve_openai_client(None, backend_name="labs.vfm.draft"),
        tracing.get_langfuse(),
        input=[
            {"role": "system", "content": VFM_SKETCH_SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
        text_format=SketchedTheory,
        model=route().model_for(STEP),
        step=STEP,
        effort=route().effort_for(STEP),
        timeout_s=route().timeout_for(STEP),
        prompt_cache=cache_mode_for(STEP),
        max_output_tokens=4000,
        usage_event=f"{STEP}.usage",
        label="labs_vfm_sketch",
        name="labs:vfm_sketch",
        prompt_version=SKETCH_PROMPT_VERSION,
        session_id=task_id,
    )
    boxes = {b.key: Box(key=b.key, layer=b.layer, text=scrub_nul(b.text)) for b in sketch.boxes}
    chain = [
        Link(key=k.key, source=k.source, target=k.target, sentence=scrub_nul(k.text))
        for k in sketch.links
        if k.source in boxes
        and k.target in boxes
        and link_problem(boxes[k.source].layer, boxes[k.target].layer) is None
    ]
    if not chain:
        raise LabsError(422, "labs_invalid", "Could not sketch a theory of change; try rewording.")
    order = [end for link in chain for end in (link.source, link.target)]
    graph = Graph(
        boxes=boxes,
        links={link.key: link for link in chain},
        pathways=[Pathway(key="sketch", kind="success", links=[k.key for k in chain])],
    )
    return Theory(
        task_id=task_id,
        graph=graph,
        chain=chain,
        boxes=[boxes[k] for k in dict.fromkeys(order)],
        codes={key: key for key in [*boxes, *(link.key for link in chain)]},
        pathway={"id": "sketch", "label": scrub_nul(sketch.title)},
        figures={},
        fingerprint="sketch",
        question=question,
        context=context,
    )
