"""Value model operations: create a model, change its parameters, appraise one or more.

A value model is a Labs object of kind ``value_model`` whose payload is the model
JSON that ``engine.py`` reads. The numbers are always computed on read, never stored.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, model_validator

from policy_atlas.labs import store
from policy_atlas.labs.operations import OpContext, operation
from policy_atlas.labs.store import LabsError
from policy_atlas.labs.vfm import engine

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
