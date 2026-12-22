"""What a task holds, in short: how one task's results reach the agent and later tasks.

``task_summary`` reads any kind of task and returns its result in a compact form:
an evidence search's report, a scoping task's options, a theory of change's boxes
and links, a Labs task's objects. Three readers use it:

- the Policy Agent and MCP (Model Context Protocol) clients, through the
  ``task_summary`` operation, to answer questions about earlier work and to
  carry a chosen option into the next task's question;
- a value-for-money draft, through ``context_notes``, so the sketch and the
  numbers draw on what the context tasks found.

It copies nothing: each call reads the tasks as they are now.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.api.contract.tasks import LABS_KINDS
from policy_atlas.core import run_status
from policy_atlas.core.schema import (
    capability_run,
    option,
    option_assessment,
    task,
    task_link,
    task_source_snapshot,
    toc_box,
    toc_link,
)
from policy_atlas.labs import store
from policy_atlas.labs.operations import OpContext, context_task_ids, operation
from policy_atlas.labs.vfm import engine
from policy_atlas.runtime.inherit import _report_markdown

#: The report text kept in one summary.
REPORT_CHARS = 6_000
#: Options, boxes, links, claims or experts listed in one summary.
MAX_ROWS = 30


def _latest_run(conn: Connection, task_id: uuid.UUID) -> Any:
    return conn.execute(
        select(capability_run.c.capability_run_id, capability_run.c.status)
        .where(capability_run.c.task_id == task_id)
        .order_by(capability_run.c.started_at.desc(), capability_run.c.capability_run_id.desc())
        .limit(1)
    ).one_or_none()


def _options(conn: Connection, task_id: uuid.UUID) -> list[dict[str, Any]]:
    headlines: dict[Any, Any] = {
        row.option_id: row.headline
        for row in conn.execute(
            select(option_assessment.c.option_id, option_assessment.c.headline)
            .where(option_assessment.c.task_id == task_id)
            .order_by(option_assessment.c.generation)  # the newest assessment wins
        )
    }
    rows = conn.execute(
        select(option)
        .where(option.c.task_id == task_id, option.c.state == "included")
        .order_by(option.c.name)
        .limit(MAX_ROWS)
    ).mappings()
    return [
        {
            "option_id": str(row["option_id"]),
            "name": row["name"],
            "description": row["description"],
            "shortlist": row["shortlist_state"],
            "assessment": headlines.get(row["option_id"]),
        }
        for row in rows
    ]


def _theory(conn: Connection, task_id: uuid.UUID) -> dict[str, Any]:
    boxes = conn.execute(
        select(toc_box.c.box_id, toc_box.c.code, toc_box.c.layer, toc_box.c.text)
        .where(toc_box.c.task_id == task_id)
        .order_by(toc_box.c.code)
        .limit(MAX_ROWS)
    ).all()
    codes = {row.box_id: row.code for row in boxes}
    links = conn.execute(
        select(toc_link).where(toc_link.c.task_id == task_id).order_by(toc_link.c.code)
        .limit(MAX_ROWS)
    ).mappings()
    return {
        "boxes": [{"code": b.code, "layer": b.layer, "text": b.text} for b in boxes],
        "links": [
            {
                "code": row["code"],
                "from": codes.get(row["source_box_id"]),
                "to": codes.get(row["target_box_id"]),
                "text": row["sentence"] or f"If {row['if_text']} then {row['then_text']}",
                "evidence": row["evidence_sentence"],
            }
            for row in links
        ],
    }


def _labs_result(row: dict[str, Any]) -> dict[str, Any]:
    """One Labs object in a few lines: what a reader needs before opening it."""
    out: dict[str, Any] = {k: row[k] for k in ("id", "kind", "title", "status", "revision")}
    payload = row["payload"] or {}
    if row["kind"] == "review":
        out["claims"] = [
            {"claim": c["claim"], "verdict": c.get("verdict"), "summary": c.get("summary")}
            for c in payload.get("claims", [])[:MAX_ROWS]
        ]
    elif row["kind"] == "expert_map":
        out["experts"] = [
            {"name": e["name"], "institution": e.get("institution"), "tier": e.get("tier")}
            for e in payload.get("experts", [])[:MAX_ROWS]
        ]
    elif row["kind"] == "value_model":
        out["outcome_unit"] = payload.get("outcome_unit")
        out["parameters"] = [
            {"id": p["id"], "value": p["value"], "evidence": p.get("evidence")}
            for p in payload.get("parameters", [])
        ]
        try:  # the headline numbers, computed on read like everywhere else
            appraisal = engine.appraise(payload, engine.evaluate(payload))
            out["benefit_cost_ratio"] = appraisal["bcr"] and round(appraisal["bcr"], 2)
            out["net_present_social_value"] = round(appraisal["npsv"])
        except (engine.FormulaError, KeyError, TypeError, ValueError):
            pass
    return out


def task_summary(conn: Connection, task_id: uuid.UUID) -> dict[str, Any]:
    """One task's result in short, whatever its kind.

    Args:
        conn: Open connection. The caller has checked that the reader may read the task.
        task_id: The task.

    Returns:
        ``task_id``, ``name``, ``question``, ``kind``, ``finished``, and the part
        that fits the kind: ``report`` and ``sources`` (evidence search),
        ``options`` (options scoping), ``theory`` (theory of change), ``results``
        (the task's Labs objects, for any kind).
    """
    row = conn.execute(
        select(task.c.name, task.c.question, task.c.capability).where(task.c.task_id == task_id)
    ).one()
    out: dict[str, Any] = {
        "task_id": str(task_id),
        "name": row.name,
        "question": row.question,
        "kind": row.capability,
    }
    results = [
        _labs_result(r)
        for r in store.list_objects(conn, task_id)
        if r["kind"] in ("review", "expert_map", "value_model")
    ]
    if results:
        out["results"] = results
    if row.capability in LABS_KINDS:
        out["finished"] = any(r["status"] != "running" for r in results)  # as list_tasks says
        return out
    run = _latest_run(conn, task_id)
    out["finished"] = run is not None and run.status in run_status.WITH_RESULT
    if row.capability == "options_scoping":
        out["options"] = _options(conn, task_id)
    elif row.capability == "theory_of_change":
        out["theory"] = _theory(conn, task_id)
        if out["theory"]["boxes"] and not out["finished"]:
            out["note"] = "The theory is drafted; its evidence check has not finished."
    elif run is not None and out["finished"]:
        report = _report_markdown(conn, source_task_id=task_id, run_id=run.capability_run_id)
        out["report"] = report[:REPORT_CHARS] + (" …(cut)" if len(report) > REPORT_CHARS else "")
        out["sources"] = len(
            conn.execute(
                select(task_source_snapshot.c.task_source_snapshot_id).where(
                    task_source_snapshot.c.task_id == task_id
                )
            ).all()
        )
    return out


def chosen_options(conn: Connection, task_id: uuid.UUID) -> set[str]:
    """The options, of the tasks ``task_id`` starts from, that it was started for."""
    rows = conn.execute(
        select(task_link.c.source_option_id).where(
            task_link.c.target_task_id == task_id, task_link.c.source_option_id.is_not(None)
        )
    ).scalars()
    return {str(option_id) for option_id in rows}


def context_notes(
    conn: Connection,
    task_ids: list[uuid.UUID],
    *,
    chosen: set[str] | None = None,
    chars_each: int = 3_000,
) -> str:
    """The context tasks' results as plain text, for a prompt (data, not instructions).

    Args:
        conn: Open connection.
        task_ids: The context tasks, already filtered to those the person can read.
        chosen: Option ids the reading task was started for (``chosen_options``).
            Such an option is marked and comes first; the others are named only.
        chars_each: The most text kept for one task.

    Returns:
        One block per task, or "" when there are none.
    """
    blocks = []
    for task_id in task_ids:
        summary = task_summary(conn, task_id)
        lines = [f"{summary['kind'].replace('_', ' ')}: {summary['name']}"]
        options = summary.get("options", [])
        picked = [o for o in options if o["option_id"] in (chosen or set())]
        for item in picked:
            lines.append(
                f"- THE OPTION THIS TASK IS ABOUT: {item['name']}. {item['description']}"
                + (f" Assessment: {item['assessment']}" if item["assessment"] else "")
            )
        if picked:
            others = ", ".join(o["name"] for o in options if o not in picked)
            lines.append(f"- other options scoped (not this task's subject): {others}")
        for item in [] if picked else options:
            mark = " (shortlisted)" if item["shortlist"] in ("proposed", "added_by_you") else ""
            lines.append(f"- option{mark}: {item['name']}. {item['description']}")
        for link in summary.get("theory", {}).get("links", []):
            lines.append(f"- step: {link['text']}")
        if summary.get("report"):
            lines.append(summary["report"])
        blocks.append("\n".join(lines)[:chars_each])
    return "\n\n".join(blocks)


class _NoInput(BaseModel):
    pass


@operation(
    "task_summary",
    "Read this task's result in short: an evidence search's report, a scoping task's "
    "options, a theory of change's boxes and links, and any critical review, stakeholder "
    "map or cost-benefit model on it. Also lists the tasks it takes as context.",
    _NoInput,
    "read",
)
def _task_summary(ctx: OpContext, data: _NoInput) -> dict[str, Any]:
    out = task_summary(ctx.conn, ctx.task_id)
    links = ctx.conn.execute(
        select(task_link.c.source_task_id).where(task_link.c.target_task_id == ctx.task_id)
    ).scalars()
    linked = {uuid.UUID(str(s)) for s in links}
    names: dict[Any, Any] = {
        row.task_id: row.name
        for row in ctx.conn.execute(
            select(task.c.task_id, task.c.name).where(task.c.task_id.in_(linked))
        )
    }
    out["context_tasks"] = [
        {"task_id": str(t), "name": names.get(t)} for t in context_task_ids(ctx) if t in linked
    ]
    chosen = chosen_options(ctx.conn, ctx.task_id)
    if chosen:
        out["about_option"] = [
            {"option_id": str(row.option_id), "name": row.name}
            for row in ctx.conn.execute(
                select(option.c.option_id, option.c.name).where(
                    option.c.option_id.in_([uuid.UUID(c) for c in chosen])
                )
            )
        ]
    return out
