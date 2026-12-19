"""Source edits on an Evidence search result: exclude, include back, add by DOI.

Each task has at most one ``source_edit`` object, made on first use. Its payload
is an append-only list of entries, each saying who did what and why::

    {"entries": [{"action": "exclude", "source_id": "<task_source_snapshot_id>",
                  "reason": "...", "user_id": "...", "agent": null, "at": "..."}]}

The current state (which sources are out, which DOIs were added) is replayed
from the entries, so the log and the state can never disagree.

"Run another round" is not wired to the pipeline yet: no existing mechanism lets
a new walk or a standalone synthesis honour the edited source set without a
product-code change. ``docs/tasks/075-roadmap-2027/labs-editing-seam.md`` names
the change.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from policy_atlas.core.schema import source_snapshot, task_source_snapshot
from policy_atlas.evidence_search.assess.screen import effective_screen_rows
from policy_atlas.labs import store
from policy_atlas.labs.operations import OpContext, operation
from policy_atlas.labs.store import LabsError
from policy_atlas.options_scoping.longlist.coverage import normalise_doi

KIND = "source_edit"


class ExcludeIn(BaseModel):
    """A source to leave out of the next round, and why."""

    source_id: str = Field(description="The source's id (its task_source_snapshot id).")
    reason: str = Field(default="", max_length=2000)


class IncludeIn(BaseModel):
    """A source to bring back into the next round."""

    source_id: str = Field(description="The source's id (its task_source_snapshot id).")


class AddIn(BaseModel):
    """A paper to add to the next round, by its DOI (digital object identifier)."""

    doi: str = Field(max_length=300)
    reason: str = Field(default="", max_length=2000)


class _NoInput(BaseModel):
    pass


def _edit_row(ctx: OpContext) -> dict[str, Any] | None:
    rows = store.list_objects(ctx.conn, ctx.task_id, KIND)
    return rows[0] if rows else None


def _append(ctx: OpContext, entry: dict[str, Any]) -> dict[str, Any]:
    """Append one entry to the task's source edit, creating the object on first use."""
    entry = {
        **entry,
        "user_id": ctx.user_id,
        "agent": ctx.agent,
        "at": datetime.now(UTC).isoformat(),
    }
    # One edit at a time per task, so two first edits cannot make two objects.
    ctx.conn.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"labs_source_edit:{ctx.task_id}")))
    )
    row = _edit_row(ctx)
    if row is None:
        return store.create(
            ctx.conn,
            task_id=ctx.task_id,
            kind=KIND,
            user_id=ctx.user_id,
            agent=ctx.agent,
            title="Source edits",
            payload={"entries": [entry]},
        )
    return store.update_object(
        ctx.conn,
        ctx.task_id,
        row["id"],
        user_id=ctx.user_id,
        agent=ctx.agent,
        expected_revision=row["revision"],
        payload={"entries": [*row["payload"].get("entries", []), entry]},
    )


def replay(entries: list[dict[str, Any]]) -> tuple[dict[str, str], list[str]]:
    """Return ``(excluded source id -> reason, added DOIs)`` after all entries.

    Args:
        entries: The source edit's entries, oldest first.

    Returns:
        The sources currently left out with their reasons, and the added DOIs in order.
    """
    excluded: dict[str, str] = {}
    added: list[str] = []
    for entry in entries:
        if entry["action"] == "exclude":
            excluded[entry["source_id"]] = entry.get("reason", "")
        elif entry["action"] == "include":
            excluded.pop(entry["source_id"], None)
        elif entry["action"] == "add" and entry["doi"] not in added:
            added.append(entry["doi"])
    return excluded, added


def _task_source(ctx: OpContext, source_id: str) -> str:
    """Refuse an id that is not one of this task's sources; return it normalised."""
    try:
        tss_id = uuid.UUID(source_id)
    except ValueError as exc:
        raise LabsError(422, "labs_invalid", f"{source_id!r} is not a source id.") from exc
    found = ctx.conn.execute(
        select(task_source_snapshot.c.task_source_snapshot_id).where(
            task_source_snapshot.c.task_id == ctx.task_id,
            task_source_snapshot.c.task_source_snapshot_id == tss_id,
        )
    ).scalar_one_or_none()
    if found is None:
        raise LabsError(404, "labs_not_found", f"No source {source_id} on this task.")
    return str(tss_id)


def _action(
    ctx: OpContext, action: Literal["exclude", "include"], source_id: str, reason: str
) -> dict[str, Any]:
    entry = {"action": action, "source_id": _task_source(ctx, source_id), "reason": reason}
    return {"object": _append(ctx, entry)}


@operation(
    "edit.exclude_source",
    "Leave one source out of the next round of this task's evidence search result.",
    ExcludeIn,
    "write",
)
def exclude_source(ctx: OpContext, data: ExcludeIn) -> dict[str, Any]:
    return _action(ctx, "exclude", data.source_id, data.reason)


@operation(
    "edit.include_source",
    "Bring a left-out source back into the next round of this task's evidence search result.",
    IncludeIn,
    "write",
)
def include_source(ctx: OpContext, data: IncludeIn) -> dict[str, Any]:
    return _action(ctx, "include", data.source_id, "")


@operation(
    "edit.add_source",
    "Add a paper by its DOI to the next round of this task's evidence search result.",
    AddIn,
    "write",
)
def add_source(ctx: OpContext, data: AddIn) -> dict[str, Any]:
    doi = normalise_doi({"doi": data.doi})
    if doi is None or not doi.startswith("10.") or "/" not in doi:
        raise LabsError(422, "labs_invalid", f"{data.doi!r} does not look like a DOI (10.xxx/…).")
    return {"object": _append(ctx, {"action": "add", "doi": doi, "reason": data.reason})}


@operation(
    "edit.get",
    "Read this task's screened-in sources with which are left out and why, "
    "the DOIs added, and the edit log.",
    _NoInput,
    "read",
)
def get(ctx: OpContext, data: _NoInput) -> dict[str, Any]:
    row = _edit_row(ctx)
    entries: list[dict[str, Any]] = row["payload"].get("entries", []) if row else []
    excluded, added = replay(entries)
    effective = effective_screen_rows()
    relevant = (
        select(effective.c.task_source_snapshot_id)
        .where(effective.c.task_id == ctx.task_id, effective.c.status == "relevant")
        .distinct()
    )
    rows = ctx.conn.execute(
        select(task_source_snapshot.c.task_source_snapshot_id, source_snapshot.c.metadata)
        .join(
            source_snapshot,
            source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
        )
        .where(
            task_source_snapshot.c.task_id == ctx.task_id,
            task_source_snapshot.c.task_source_snapshot_id.in_(relevant),
        )
    ).all()
    sources = sorted(
        (
            {
                "id": str(tss_id),
                "title": (meta or {}).get("title") or "Untitled source",
                "doi": normalise_doi(meta),
                "year": (meta or {}).get("year") or (meta or {}).get("publication_year"),
                "excluded": str(tss_id) in excluded,
                "reason": excluded.get(str(tss_id)),
            }
            for tss_id, meta in rows
        ),
        key=lambda s: str(s["title"]).casefold(),
    )
    titles = {s["id"]: s["title"] for s in sources}
    log = [{**e, "title": titles.get(e.get("source_id", ""), e.get("doi"))} for e in entries]
    return {"object": row, "sources": sources, "added": added, "log": log[::-1]}


@operation(
    "edit.run_round",
    "Rebuild this task's evidence search result from the edited source set "
    "(not wired to the pipeline yet; it refuses).",
    _NoInput,
    "start",
)
def run_round(ctx: OpContext, data: _NoInput) -> dict[str, Any]:
    raise LabsError(
        409,
        "labs_not_wired",
        "Another round is not wired to the evidence search pipeline yet. Your source edits "
        "are saved and will be used once it is.",
    )
