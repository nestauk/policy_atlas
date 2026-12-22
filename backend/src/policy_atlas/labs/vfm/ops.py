"""Cost-benefit model operations: create, draft from a theory of change, change, copy, appraise.

A cost-benefit model is a Labs object of kind ``value_model`` whose payload is the model
JSON that ``engine.py`` reads. The numbers are always computed on read, never stored.
"""

from __future__ import annotations

import json
import secrets
import uuid
from typing import Any

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.engine import Engine

from policy_atlas.core.schema import task
from policy_atlas.labs import store
from policy_atlas.labs.context import chosen_options, context_notes
from policy_atlas.labs.operations import (
    OpContext,
    context_task_ids,
    operation,
    start_run,
    task_question,
    title_task,
    updates,
)
from policy_atlas.labs.review import ops as review
from policy_atlas.labs.store import LabsError
from policy_atlas.labs.vfm import draft, engine

KIND = "value_model"
EXAMPLES = {path.stem: path for path in sorted((engine.HERE / "models").glob("*.json"))}


class CreateIn(BaseModel):
    """Give a whole model, or the name of an example."""

    model: dict[str, Any] | None = None
    example: str | None = None

    @model_validator(mode="after")
    def _one_source(self) -> CreateIn:
        if (self.model is None) == (self.example is None):
            raise ValueError("give exactly one of model or example")
        return self


class SourceIn(BaseModel):
    """A publication a number comes from, as ``search_publications`` returned it."""

    title: str
    quote: str = Field(description="The sentence of its text, word for word, with the number.")
    reason: str = Field(description="How the value follows from the quote.")
    url: str | None = None
    doi: str | None = None
    year: int | None = None


class ParameterPatch(BaseModel):
    """New numbers for one parameter; leave out what stays.

    A value outside the plausible range widens the range to include it, and the
    range before the first widening is kept as ``evidence_range``.
    """

    id: str
    value: float | None = None
    low: float | None = None
    high: float | None = None
    assumption: str | None = Field(
        default=None,
        description="What the number now rests on, in one or two sentences. Marks it assumed.",
    )
    source: SourceIn | None = Field(
        default=None,
        description="The publication the number now comes from. Marks it sourced.",
    )

    @model_validator(mode="after")
    def _one_basis(self) -> ParameterPatch:
        if self.assumption is not None and self.source is not None:
            raise ValueError("give an assumption or a source, not both")
        return self


class UpdateIn(BaseModel):
    """Change parameters of one model, made against the revision the caller read."""

    id: str
    patch: list[ParameterPatch]
    expected_revision: int


class AppraiseIn(BaseModel):
    """Models to appraise; two or more are also appraised together as a package."""

    ids: list[str]


def _checked(model: dict[str, Any]) -> dict[str, Any]:
    """Fill shared settings and refuse a model the engine cannot run."""
    shared = json.loads((engine.HERE / "appraisal.json").read_text())
    model = {**model, "settings": {**shared, **model.get("settings", {})}}
    try:
        problems = engine.check(model)
    except (KeyError, TypeError, ValueError) as exc:
        problems = [f"the model is missing or misnames a field ({exc})"]
    if problems:
        message = "This cost-benefit model has problems: " + "; ".join(problems)
        raise LabsError(422, "labs_invalid", message)
    return model


def _load(ctx: OpContext, object_id: str) -> dict[str, Any]:
    row = store.get(ctx.conn, ctx.task_id, object_id)
    if row["kind"] != KIND:
        raise LabsError(422, "labs_invalid", f"{object_id} is not a cost-benefit model.")
    return row


@operation(
    "vfm.create",
    f"Create a cost-benefit model from a model JSON or from an example ({', '.join(EXAMPLES)}).",
    CreateIn,
    "write",
)
def create(ctx: OpContext, data: CreateIn) -> dict[str, Any]:
    if data.example is not None:
        if data.example not in EXAMPLES:
            raise LabsError(422, "labs_invalid", f"No example {data.example!r}.")
        model = json.loads(EXAMPLES[data.example].read_text())
    else:
        model = data.model or {}
    model = _checked(model)
    row = store.create(
        ctx.conn,
        task_id=ctx.task_id,
        kind=KIND,
        user_id=ctx.user_id,
        agent=ctx.agent,
        title=str(model.get("title") or model.get("id") or "Cost-benefit model"),
        payload=model,
    )
    return {"object": row}


@operation(
    "vfm.update",
    "Change parameters of a cost-benefit model: the value, low and high, and what the number rests "
    "on (a new assumption in words, or a publication with its quote). The model's formulas "
    "are fixed. A cost that does not grow with each participant goes in setup_cost, and "
    "cost_per_participant is what one more participant adds (it can be 0).",
    UpdateIn,
    "write",
)
def update(ctx: OpContext, data: UpdateIn) -> dict[str, Any]:
    row = _load(ctx, data.id)
    model = row["payload"]
    params = {p["id"]: p for p in model["parameters"]}
    for change in data.patch:
        if change.id not in params:
            raise LabsError(422, "labs_invalid", f"No parameter {change.id!r} in {data.id}.")
        param, new = params[change.id], change.model_dump(exclude={"id"}, exclude_none=True)
        # ponytail: a source's quote is not checked against the publication here; the person
        # accepting the proposal is the check. Re-fetch and verify if "auto" mode is used widely.
        if "source" in new:
            new |= {"evidence": "sourced", "assumption": None}
            new["source"] = {**new["source"], "figures": []}
        elif "assumption" in new:
            new |= {"evidence": "assumed", "source": None}
        value = new.get("value")
        fixed = "low" in new or "high" in new
        if value is not None and not fixed and not param["low"] <= value <= param["high"]:
            # A value beyond the plausible range widens it; the evidence's range is kept.
            param.setdefault("evidence_range", {"low": param["low"], "high": param["high"]})
            new["low"], new["high"] = min(param["low"], value), max(param["high"], value)
        param.update(new)
    updated = store.update_object(
        ctx.conn,
        ctx.task_id,
        data.id,
        user_id=ctx.user_id,
        agent=ctx.agent,
        expected_revision=data.expected_revision,
        payload=_checked(model),
    )
    return {"object": updated}


def _appraisal(model: dict[str, Any]) -> dict[str, Any]:
    values = engine.evaluate(model)
    torn = engine.tornado(model, "npsv")
    return {
        "appraise": engine.appraise(model, values),
        "waterfall": engine.waterfall(model),
        "tornado": torn,
        "switching": [engine.switching(model, r["id"]) for r in torn[:3]],
    }


@operation(
    "vfm.appraise",
    "Appraise cost-benefit models: costs, benefits, net present social value (NPSV), "
    "benefit-cost ratio (BCR), what drives them, and the package of all of them.",
    AppraiseIn,
    "read",
)
def appraise(ctx: OpContext, data: AppraiseIn) -> dict[str, Any]:
    models = [_load(ctx, object_id)["payload"] for object_id in data.ids]
    try:
        out: dict[str, Any] = {
            "models": {oid: _appraisal(m) for oid, m in zip(data.ids, models, strict=True)}
        }
        if len(models) > 1:
            out["package"] = _appraisal(engine.package(models))
    except engine.FormulaError as exc:
        raise LabsError(422, "labs_invalid", str(exc)) from exc
    return out


class DraftIn(BaseModel):
    """The pathway of the context theory to model; leave out for its first kept success one."""

    pathway_id: str | None = None
    guidance: str | None = Field(
        default=None,
        max_length=2_000,
        description=(
            "What this draft must do differently from the last one, in the person's words "
            '(for example "the videos are recorded once, so treat production as a fixed cost").'
        ),
    )


class _IdIn(BaseModel):
    id: str


class _NoInput(BaseModel):
    pass


def _context_toc(ctx: OpContext) -> uuid.UUID | None:
    """The first context task that is a theory of change, if any."""
    for context in context_task_ids(ctx):
        kind = ctx.conn.execute(
            select(task.c.capability).where(task.c.task_id == context)
        ).scalar()
        if kind == "theory_of_change":
            return context
    return None


def _context_notes(ctx: OpContext) -> str:
    """What the context tasks found (options, report, theory), for the sketch and the numbers."""
    return context_notes(
        ctx.conn, context_task_ids(ctx), chosen=chosen_options(ctx.conn, ctx.task_id)
    )


def draft_from_question(task_id: uuid.UUID, question: str, notes: str) -> dict[str, Any]:
    """Sketch a theory of change for ``question`` and draft a checked cost-benefit model on it."""
    theory = draft.sketch_theory(task_id, question, notes)
    theory.figures = draft.find_figures(theory, review.live_search)
    return _checked(draft.build_model(theory, draft.ask_model(theory)))


@operation(
    "vfm.draft",
    "Draft a cost-benefit model for this task's question. With a theory of change among the task's "
    "context, the numbers draw on its figures; without one, Policy Atlas first sketches a short "
    "theory of change from the question. Either way it searches publications for each number, "
    "reads every one found and keeps the figures whose quote checks out. Each number is then "
    "sourced with its quote, marked weak when the evidence is a proxy or was adjusted by "
    "judgement, or it is an assumption to check. A draft takes a few minutes.",
    DraftIn,
    "start",
)
def draft_model(ctx: OpContext, data: DraftIn) -> dict[str, Any]:
    title_task(ctx)
    toc = _context_toc(ctx)
    task_id, user_id, agent = ctx.task_id, ctx.user_id, ctx.agent
    question, notes, say = task_question(ctx), _context_notes(ctx), updates(ctx)
    contexts = context_task_ids(ctx)
    theory = draft.read_theory(ctx.conn, toc, data.pathway_id) if toc is not None else None
    if theory is not None:
        theory.question, theory.context = question, notes
    depends_on = (
        [{"kind": "toc", "id": str(toc), "revision": theory.fingerprint}]
        if toc is not None and theory is not None
        else []
    )

    def work(engine_: Engine) -> dict[str, Any]:
        nonlocal theory
        if theory is None:
            say(engine_, "No theory of change in the context, so I am sketching one from your "
                "question: what goes in, what it delivers, and what changes.")
            theory = draft.sketch_theory(task_id, question, notes)
            say(engine_, f"Sketched a chain of {len(theory.boxes)} steps.")
        else:
            say(engine_, f"Drafting from the theory of change, with {len(theory.figures)} "
                "figures from its evidence to draw on.")
        say(engine_, "Searching publications for each number, for this option and for similar "
            "ones, and reading every one found. This takes a few minutes.")
        theory.guidance = data.guidance or ""
        found = draft.find_figures(
            theory, review.publication_search(engine_, contexts, draft.RESULTS_PER_SEARCH)
        )
        theory.figures = {**theory.figures, **found}
        say(engine_, f"Found {len(found)} figures whose quote checks out. Now filling in the "
            "numbers: a number counts as sourced only when it rests on one of them; the rest "
            "are assumptions to check.")
        model = _checked(draft.build_model(theory, draft.ask_model(theory)))
        with engine_.begin() as conn:
            row = store.create(
                conn,
                task_id=task_id,
                kind=KIND,
                user_id=user_id,
                agent=agent,
                title=model["title"],
                payload=model,
                depends_on=depends_on,
            )
        sourced = sum(1 for p in model["parameters"] if p.get("evidence") == "sourced")
        weak = sum(1 for p in model["parameters"] if p.get("strength") == "weak")
        try:
            result = engine.appraise(model, engine.evaluate(model))
            line = (f" Net present social value {result['npsv']:,.0f} pounds, "
                    f"benefit-cost ratio {result['bcr']:.2f}." if result["bcr"] else "")
        except engine.FormulaError:
            line = ""
        say(engine_, f"Done: {len(model['parameters'])} numbers, {sourced} from a publication"
            f" ({weak} of them on weak evidence)."
            f"{line} Open the Result tab to check and change them.")
        return {"value_model_id": row["id"]}

    run = start_run(ctx, "Draft a cost-benefit model", work, depends_on=depends_on)
    return {"run": run}


@operation(
    "vfm.check_stale",
    "Say which cost-benefit models were drafted from an older version of the context theory of "
    "change. Changes nothing.",
    _NoInput,
    "read",
)
def check_stale(ctx: OpContext, data: _NoInput) -> dict[str, Any]:
    toc = _context_toc(ctx)
    fingerprint = draft.toc_fingerprint(ctx.conn, toc) if toc is not None else None
    out = []
    for row in store.list_objects(ctx.conn, ctx.task_id, KIND):
        drafted = next((d["revision"] for d in row["depends_on"] if d.get("kind") == "toc"), None)
        stale = drafted is not None and fingerprint is not None and drafted != fingerprint
        out.append({"id": row["id"], "stale": stale or bool(row["stale"]), "drafted_from": drafted})
    return {"fingerprint": fingerprint, "models": out}


@operation(
    "vfm.duplicate",
    "Copy a cost-benefit model to try a variant; the copy starts with the same numbers.",
    _IdIn,
    "write",
)
def duplicate(ctx: OpContext, data: _IdIn) -> dict[str, Any]:
    row = _load(ctx, data.id)
    model = {**row["payload"], "id": f"{row['payload']['id']}_{secrets.token_hex(2)}"}
    model["title"] = f"{model.get('title') or 'Cost-benefit model'} (variant)"
    copy = store.create(
        ctx.conn,
        task_id=ctx.task_id,
        kind=KIND,
        user_id=ctx.user_id,
        agent=ctx.agent,
        title=model["title"],
        payload=model,
        parent_id=row["id"],
        depends_on=row["depends_on"],
    )
    return {"object": copy}
