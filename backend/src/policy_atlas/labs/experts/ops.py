"""Expert map: who wrote this task's sources, and who policy already listens to.

``experts.build`` stores an ``expert_map`` object (status ``running``) and starts
a run that reads the task's sources and scores their authors. Everything is
public publication data; no contact details are read or stored.

**Who is one expert.** OpenAlex author ids are not stored with the sources, so
authors are grouped by their name and first institution, both normalised
(lower case, accents and punctuation removed). An author listed without an
institution joins the one group of the same name, when there is exactly one.

**Scores, all computed, stored part by part:**

- ``relevance``: how many of this task's sources they wrote, each weighted by
  what the task found about it. Screened relevant (or not screened) counts 1,
  screened not relevant 0.25; then times 0.5 + quality/10 when appraised
  (quality 1 to 5), or times 0.8 when not appraised.
- ``recent_works``: their sources in this task from the last 5 years; with
  ``enrich``, their works in OpenAlex in the last 5 years instead.
- ``impact``: the mean field-weighted citation impact (FWCI: citations compared
  with similar papers; 1 is average) of their sources in this task.
- ``policy_visibility``: how many policy documents in this task name them or
  cite one of their sources.

**Overlooked** means relevance at least ``OVERLOOKED_MIN_RELEVANCE`` and in the
top quarter, at least one recent work, and no policy document in this task
naming them or citing them. It is only judged when the task holds policy
documents.
"""

from __future__ import annotations

import os
import re
import unicodedata
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from statistics import mean, quantiles
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core.schema import (
    source_appraisal_result,
    source_screening_result,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.evidence_search.sourcing.search_live import (
    OPENALEX_HOST,
    OpenAlexLiveBackend,
)
from policy_atlas.labs import store
from policy_atlas.labs.operations import OpContext, data_task_id, jsonable, operation, start_run
from policy_atlas.labs.store import LabsError

KIND = "expert_map"
#: Experts kept in the map, by relevance.
MAX_EXPERTS = 200
#: Experts looked up in OpenAlex when ``enrich`` is set.
ENRICH_TOP = 30
RECENT_YEARS = 5
#: Roughly "wrote two of this task's sources".
OVERLOOKED_MIN_RELEVANCE = 1.5
NOT_RELEVANT_WEIGHT = 0.25
UNAPPRAISED_WEIGHT = 0.8


class BuildIn(BaseModel):
    """Build options."""

    enrich: bool = False


def normalise(value: str) -> str:
    """Lower case, accents and punctuation removed, single spaces."""
    plain = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", plain.lower()).split())


# --- reading the task --------------------------------------------------------------


def _latest(
    conn: Connection, table: Any, task_id: uuid.UUID, order: Any, *cols: Any
) -> dict[Any, Any]:
    rows = conn.execute(
        select(table.c.task_source_snapshot_id, *cols)
        .where(table.c.task_id == task_id)
        .distinct(table.c.task_source_snapshot_id)
        .order_by(table.c.task_source_snapshot_id, order.desc())
    ).all()
    return {row[0]: row[1:] for row in rows}


def _sources(conn: Connection, task_id: uuid.UUID) -> list[dict[str, Any]]:
    """The task's sources with their metadata and weight."""
    screened = _latest(
        conn,
        source_screening_result,
        task_id,
        source_screening_result.c.screened_at,
        source_screening_result.c.status,
    )
    appraised = _latest(
        conn,
        source_appraisal_result,
        task_id,
        source_appraisal_result.c.appraised_at,
        source_appraisal_result.c.quality_score,
        source_appraisal_result.c.unrated,
    )
    rows = conn.execute(
        select(
            task_source_snapshot.c.task_source_snapshot_id,
            source_snapshot.c.metadata,
            source_snapshot.c.source_locator,
        )
        .join(
            source_snapshot,
            source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
        )
        .where(task_source_snapshot.c.task_id == task_id)
    ).all()
    out = []
    for tss_id, metadata, locator in rows:
        meta = metadata or {}
        status = (screened.get(tss_id) or (None,))[0]
        weight = NOT_RELEVANT_WEIGHT if status and status != "relevant" else 1.0
        score, unrated = appraised.get(tss_id) or (None, False)
        weight *= 0.5 + score / 10 if score is not None and not unrated else UNAPPRAISED_WEIGHT
        doi = meta.get("doi")
        out.append(
            {
                "id": str(tss_id),
                "title": str(meta.get("title") or ""),
                "year": meta.get("year"),
                "doi": doi,
                "url": f"https://doi.org/{doi}"
                if doi
                else (locator if str(locator).startswith("http") else None),
                "backend": meta.get("backend"),
                "fields": meta.get("provider_fields") or {},
                "weight": round(weight, 3),
            }
        )
    return out


# --- grouping and scoring ----------------------------------------------------------


def _group(papers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per (normalised name, normalised first institution)."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for paper in papers:
        seen: set[tuple[str, str]] = set()
        for authorship in paper["fields"].get("authorships") or []:
            name = str(authorship.get("author_name") or "").strip()
            if not normalise(name):
                continue
            institutions = authorship.get("institutions") or []
            countries = authorship.get("countries") or []
            key = (normalise(name), normalise(institutions[0]) if institutions else "")
            if key in seen:
                continue
            seen.add(key)
            entry = groups.setdefault(
                key,
                {
                    "name": name,
                    "institution": institutions[0] if institutions else None,
                    "country": countries[0] if countries else None,
                    "papers": [],
                },
            )
            entry["papers"].append(paper)
    # An author listed without an institution joins the only same-name group that has one.
    by_name: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for key in groups:
        if key[1]:
            by_name[key[0]].append(key)
    for key in [k for k in groups if not k[1]]:
        homes = by_name.get(key[0], [])
        if len(homes) == 1:
            home = groups[homes[0]]
            ids = {p["id"] for p in home["papers"]}
            home["papers"] += [p for p in groups.pop(key)["papers"] if p["id"] not in ids]
    return list(groups.values())


def _policy_visibility(experts: list[dict[str, Any]], policy_docs: list[dict[str, Any]]) -> None:
    """Count, per expert, the policy documents naming them or citing one of their sources."""
    cited_by: list[tuple[set[str], set[str]]] = []
    for doc in policy_docs:
        cites = doc["fields"].get("cites") or {}
        dois = {
            str(item.get("doi")).lower()
            for item in cites.get("scholarly") or []
            if isinstance(item, dict) and item.get("doi")
        }
        people = {
            normalise(str(item.get("person") or ""))
            for item in cites.get("people") or []
            if isinstance(item, dict)
        }
        cited_by.append((dois, people))
    for expert in experts:
        dois = {str(p["doi"]).lower() for p in expert["papers"] if p["doi"]}
        name = normalise(expert["name"])
        expert["policy_visibility"] = sum(
            1 for doc_dois, people in cited_by if dois & doc_dois or name in people
        )


def score(
    papers: list[dict[str, Any]],
    policy_docs: list[dict[str, Any]],
    *,
    this_year: int,
    enriched: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Group the authors of ``papers`` and score each.

    Args:
        papers: The task's scholarly sources (from ``_sources``).
        policy_docs: The task's policy documents (from ``_sources``).
        this_year: The current year, for recency.
        enriched: OpenAlex author records by the expert's index in relevance
            order, when looked up.

    Returns:
        Experts, most relevant first, at most ``MAX_EXPERTS``.
    """
    experts = _group(papers)
    for expert in experts:
        expert["relevance"] = round(sum(p["weight"] for p in expert["papers"]), 3)
    experts.sort(key=lambda e: (-e["relevance"], normalise(e["name"])))
    experts = experts[:MAX_EXPERTS]
    _policy_visibility(experts, policy_docs)
    since = this_year - RECENT_YEARS + 1
    cut = quantiles([e["relevance"] for e in experts], n=4)[-1] if len(experts) > 1 else 0.0
    out = []
    for index, expert in enumerate(experts):
        papers_of = expert["papers"]
        fwcis = [p["fields"]["fwci"] for p in papers_of if p["fields"].get("fwci") is not None]
        impact = round(mean(fwcis), 2) if fwcis else None
        recent = sum(1 for p in papers_of if isinstance(p["year"], int) and p["year"] >= since)
        recent_from = "task"
        author = (enriched or {}).get(index)
        if author is not None:
            recent = sum(
                int(c.get("works_count") or 0)
                for c in author.get("counts_by_year") or []
                if int(c.get("year") or 0) >= since
            )
            recent_from = "openalex"
        overlooked = (
            bool(policy_docs)
            and expert["relevance"] >= max(OVERLOOKED_MIN_RELEVANCE, cut)
            and recent >= 1
            and expert["policy_visibility"] == 0
        )
        scores = {
            "relevance": expert["relevance"],
            "recent_works": recent,
            "recent_works_from": recent_from,
            "impact": impact,
            "policy_visibility": expert["policy_visibility"] if policy_docs else None,
        }
        out.append(
            {
                "name": expert["name"],
                "institution": expert["institution"],
                "country": expert["country"],
                "works": [
                    {"id": p["id"], "title": p["title"], "year": p["year"], "url": p["url"]}
                    for p in papers_of
                ],
                "scores": scores,
                "reasons": _reasons(len(papers_of), scores, overlooked, since, bool(policy_docs)),
                "overlooked": overlooked,
                "openalex_id": author.get("id") if author is not None else None,
                "openalex_works_count": author.get("works_count") if author is not None else None,
            }
        )
    return out


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _reasons(
    n_works: int, scores: dict[str, Any], overlooked: bool, since: int, has_policy: bool
) -> list[str]:
    where = "in OpenAlex" if scores["recent_works_from"] == "openalex" else "in this task"
    reasons = [
        f"Wrote {_plural(n_works, 'source')} in this task "
        f"(weighted relevance {scores['relevance']:g}).",
        f"{_plural(scores['recent_works'], 'work')} {where} since {since}.",
    ]
    if scores["impact"] is not None:
        side = "above" if scores["impact"] > 1 else "at or below"
        reasons.append(
            f"Their sources here are cited {side} the average for their field "
            f"(mean FWCI {scores['impact']:g})."
        )
    if not has_policy:
        reasons.append("This task holds no policy documents, so policy visibility is unknown.")
    elif scores["policy_visibility"]:
        reasons.append(
            f"Named or cited by {_plural(scores['policy_visibility'], 'policy document')} "
            "in this task."
        )
    else:
        reasons.append("No policy document in this task names them or cites their sources.")
    if overlooked:
        reasons.append("Overlooked: relevant and active, but not yet visible in policy here.")
    return reasons


# --- OpenAlex enrichment -----------------------------------------------------------


def _openalex() -> OpenAlexLiveBackend:
    key = os.environ.get("OPENALEX_API_KEY")
    if not key:
        raise RuntimeError("OPENALEX_API_KEY is not set, so authors cannot be looked up.")
    return OpenAlexLiveBackend(key, email=os.environ.get("OPENALEX_EMAIL"))


def _find_author(
    backend: OpenAlexLiveBackend, name: str, institution: str | None
) -> dict[str, Any] | None:
    """One OpenAlex authors search by name; the hit at the same institution, else a sole hit."""
    data = backend._request_json(  # noqa: SLF001 - the shared paced, cached transport
        f"{OPENALEX_HOST}/authors",
        {
            **backend._auth_params(),  # noqa: SLF001
            "search": name,
            "select": "id,display_name,works_count,counts_by_year,"
            "last_known_institutions,affiliations",
            "per-page": "5",
        },
    )
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or not results:
        return None
    if institution:
        wanted = normalise(institution)
        for author in results:
            places = [i.get("display_name") for i in author.get("last_known_institutions") or []]
            places += [
                (a.get("institution") or {}).get("display_name")
                for a in author.get("affiliations") or []
            ]
            if any(normalise(str(p or "")) == wanted for p in places):
                return dict(author)
    return dict(results[0]) if len(results) == 1 else None


# --- the operation -----------------------------------------------------------------


def build_map(engine: Engine, task_id: uuid.UUID, *, enrich: bool) -> dict[str, Any]:
    """Read the task's sources and build the expert map payload.

    Args:
        engine: Database engine.
        task_id: The task.
        enrich: Look up the top ``ENRICH_TOP`` experts in OpenAlex.

    Returns:
        ``{"experts", "counts"}``.
    """
    with engine.connect() as conn:
        sources = _sources(conn, task_id)
    papers = [s for s in sources if s["backend"] != "overton"]
    policy_docs = [s for s in sources if s["backend"] == "overton"]
    this_year = datetime.now(UTC).year
    enriched: dict[int, dict[str, Any]] | None = None
    if enrich:
        ranked = score(papers, policy_docs, this_year=this_year)
        backend = _openalex()
        enriched = {}
        for index, expert in enumerate(ranked[:ENRICH_TOP]):
            author = _find_author(backend, expert["name"], expert["institution"])
            if author is not None:
                enriched[index] = author
    experts = score(papers, policy_docs, this_year=this_year, enriched=enriched)
    return {
        "experts": experts,
        "counts": {
            "sources": len(papers),
            "policy_documents": len(policy_docs),
            "experts": len(experts),
            "overlooked": sum(1 for e in experts if e["overlooked"]),
        },
        "enriched": enrich,
    }


@operation(
    "experts.build",
    "Build a map of the researchers behind this task's sources, scored on relevance, "
    "recent work, citation impact and how often this task's policy documents cite them.",
    BuildIn,
    "start",
)
def build(ctx: OpContext, data: BuildIn) -> dict[str, Any]:
    if data.enrich and not os.environ.get("OPENALEX_API_KEY"):
        raise LabsError(422, "labs_invalid", "Looking authors up needs OpenAlex, not set up here.")
    expert_map = store.create(
        ctx.conn,
        task_id=ctx.task_id,
        kind=KIND,
        user_id=ctx.user_id,
        agent=ctx.agent,
        status="running",
        title="Expert map",
        payload={"experts": [], "enriched": data.enrich},
    )
    task_id, user_id, agent, enrich = ctx.task_id, ctx.user_id, ctx.agent, data.enrich
    sources_from = data_task_id(ctx)

    def finish(engine: Engine, status: str, payload: dict[str, Any]) -> None:
        with engine.begin() as conn:
            store.update_object(
                conn,
                task_id,
                expert_map["id"],
                user_id=user_id,
                agent=agent,
                verb=status,
                status=status,
                payload=jsonable(payload),
            )

    def work(engine: Engine) -> dict[str, Any]:
        try:
            payload = build_map(engine, sources_from, enrich=enrich)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            finish(engine, "failed", {"experts": [], "enriched": enrich, "error": error})
            raise
        finish(engine, "done", payload)
        return {"expert_map_id": expert_map["id"], **payload["counts"]}

    run = start_run(ctx, "Expert map", work, parent_id=expert_map["id"])
    return {"object": expert_map, "run": run}
