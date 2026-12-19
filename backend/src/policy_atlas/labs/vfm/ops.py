"""Value model operations: create, draft from a theory of change, change, copy, appraise.

A value model is a Labs object of kind ``value_model`` whose payload is the model
JSON that ``engine.py`` reads. The numbers are always computed on read, never stored.
"""

from __future__ import annotations

import json
import secrets
from typing import Any

from pydantic import BaseModel, model_validator
from sqlalchemy.engine import Engine

from policy_atlas.labs import store
from policy_atlas.labs.operations import OpContext, operation, start_run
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


class ParameterPatch(BaseModel):
    """New numbers for one parameter; leave out what stays."""

    id: str
    value: float | None = None
    low: float | None = None
    high: float | None = None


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
        message = "This value model has problems: " + "; ".join(problems)
        raise LabsError(422, "labs_invalid", message)
    return model


def _load(ctx: OpContext, object_id: str) -> dict[str, Any]:
    row = store.get(ctx.conn, ctx.task_id, object_id)
    if row["kind"] != KIND:
        raise LabsError(422, "labs_invalid", f"{object_id} is not a value model.")
    return row


@operation(
    "vfm.create",
    f"Create a value model from a model JSON or from an example ({', '.join(EXAMPLES)}).",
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
        title=str(model.get("title") or model.get("id") or "Value model"),
        payload=model,
    )
    return {"object": row}


@operation(
    "vfm.update",
    "Change the value, low or high of parameters in a value model.",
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
        params[change.id].update(change.model_dump(exclude={"id"}, exclude_none=True))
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
    "Appraise value models: costs, benefits, net present social value (NPSV), "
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
    """The pathway to model; leave out to take the first kept success pathway."""

    pathway_id: str | None = None


class _IdIn(BaseModel):
    id: str


class _NoInput(BaseModel):
    pass


def _toc_dependency(ctx: OpContext, fingerprint: str) -> list[dict[str, Any]]:
    return [{"kind": "toc", "id": str(ctx.task_id), "revision": fingerprint}]


@operation(
    "vfm.draft_from_toc",
    "Draft a value model from this task's theory of change: one model call fills the "
    "numbers from the theory's figures, each marked sourced (with its quote) or assumed.",
    DraftIn,
    "start",
)
def draft_from_toc(ctx: OpContext, data: DraftIn) -> dict[str, Any]:
    theory = draft.read_theory(ctx.conn, ctx.task_id, data.pathway_id)
    depends_on = _toc_dependency(ctx, theory.fingerprint)
    task_id, user_id, agent = ctx.task_id, ctx.user_id, ctx.agent

    def work(engine_: Engine) -> dict[str, Any]:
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
        return {"value_model_id": row["id"]}

    run = start_run(
        ctx, "Draft a value model from the theory of change", work, depends_on=depends_on
    )
    return {"run": run}


@operation(
    "vfm.check_stale",
    "Say which value models were drafted from an older version of the theory of change, "
    "and mark them out of date.",
    _NoInput,
    "read",
)
def check_stale(ctx: OpContext, data: _NoInput) -> dict[str, Any]:
    fingerprint = draft.toc_fingerprint(ctx.conn, ctx.task_id)
    out = []
    for row in store.list_objects(ctx.conn, ctx.task_id, KIND):
        drafted = next((d["revision"] for d in row["depends_on"] if d.get("kind") == "toc"), None)
        stale = drafted is not None and drafted != fingerprint
        if stale and not row["stale"]:
            store.update_object(
                ctx.conn, ctx.task_id, row["id"], user_id=ctx.user_id, verb="stale", stale=True
            )
        out.append({"id": row["id"], "stale": stale or bool(row["stale"]), "drafted_from": drafted})
    return {"fingerprint": fingerprint, "models": out}


@operation(
    "vfm.duplicate",
    "Copy a value model to try a variant; the copy starts with the same numbers.",
    _IdIn,
    "write",
)
def duplicate(ctx: OpContext, data: _IdIn) -> dict[str, Any]:
    row = _load(ctx, data.id)
    model = {**row["payload"], "id": f"{row['payload']['id']}_{secrets.token_hex(2)}"}
    model["title"] = f"{model.get('title') or 'Value model'} (variant)"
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
