"""The Labs operation layer: one list of operations that every front door calls.

The web page (``/api/v1/tasks/{task_id}/labs``), the in-app agent and an outside
assistant (over MCP) all call :func:`run_operation`. Nothing is built twice.

An operation has a name, a one-line summary, a Pydantic input model, an
**effect** and a handler:

- ``read`` and ``comment`` need the read grade on the task (owner, a colleague
  in the same organisation when the task is shared, or an administrator);
- ``write`` and ``start`` need the write grade (the owner).

**Agents propose, people decide.** When an agent (``agent`` set) calls a
``write`` operation, the handler does not run: a ``proposal`` object stores the
operation's name and input, and the person accepts or dismisses it later. A
``start`` operation runs at once, as the person's spend.

**Adding a capability.** Write a module that decorates its handlers with
:func:`operation` (see ``labs/vfm/ops.py``), then add its dotted name to
``CAPABILITY_MODULES`` in ``labs/__init__.py``: that one line registers it.
Long work goes through :func:`start_run`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

import structlog
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.routers.access import accessible_task
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object, task, task_link
from policy_atlas.labs import store
from policy_atlas.labs.store import LabsError

log = structlog.get_logger()

Effect = Literal["read", "comment", "write", "start"]

#: How many Labs runs one person may have running at once, across all tasks.
RUNS_PER_USER = 3


@dataclass
class OpContext:
    """Everything a handler may use.

    Attributes:
        conn: The connection of this call's one transaction.
        engine: The engine, for work that outlives the transaction (runs).
        task_id: The task the call is about.
        user_id: The person acting, or the person an agent acts for.
        agent: The agent acting (``policy_agent``, ``mcp:<client>``), or ``None``.
        settings: Application settings.
        executor: The app's background thread pool (the walk executor).
        after_commit: Jobs to start once the transaction has committed.
    """

    conn: Connection
    engine: Engine
    task_id: uuid.UUID
    user_id: str
    agent: str | None
    settings: Settings
    executor: Executor
    after_commit: list[Callable[[], None]] = field(default_factory=list)


Handler = Callable[[OpContext, Any], dict[str, Any]]


@dataclass(frozen=True)
class Operation:
    """One named operation.

    Attributes:
        name: Dotted name, e.g. ``vfm.update``.
        summary: One line saying what it does, read by people and models.
        input_model: Pydantic model that validates the input.
        effect: ``read`` | ``comment`` | ``write`` | ``start``.
        handler: ``handler(ctx, validated_input) -> dict``.
        person_only: Refuse when an agent calls it (e.g. accepting a proposal).
    """

    name: str
    summary: str
    input_model: type[BaseModel]
    effect: Effect
    handler: Handler
    person_only: bool = False


REGISTRY: dict[str, Operation] = {}


def operation(
    name: str,
    summary: str,
    input_model: type[BaseModel],
    effect: Effect,
    *,
    person_only: bool = False,
) -> Callable[[Handler], Handler]:
    """Register the decorated function as an operation.

    Raises:
        ValueError: When the name is already registered.
    """

    def register(handler: Handler) -> Handler:
        if name in REGISTRY:
            raise ValueError(f"Labs operation {name!r} is registered twice")
        REGISTRY[name] = Operation(name, summary, input_model, effect, handler, person_only)
        return handler

    return register


def jsonable(value: Any) -> Any:
    """Turn rows (uuids, datetimes) into plain JSON values."""
    return json.loads(
        json.dumps(value, default=lambda o: o.isoformat() if hasattr(o, "isoformat") else str(o))
    )


def run_operation(
    *,
    engine: Engine,
    executor: Executor,
    settings: Settings,
    task_id: uuid.UUID,
    user_id: str,
    agent: str | None,
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Run one operation for a person (or an agent acting for them) in one transaction.

    Args:
        engine: Database engine.
        executor: Background pool for ``start`` operations.
        settings: Application settings.
        task_id: The task.
        user_id: The person (the token subject).
        agent: The agent acting, or ``None`` when the person acts.
        name: Operation name.
        args: Input matching the operation's input model.

    Returns:
        The handler's JSON-safe result, or ``{"proposal": …}`` for an agent's write.

    Raises:
        LabsError: Unknown operation, bad input, or a refusal.
        HTTPException: 404 when the task is unreadable, 403 when not writable.
    """
    op = REGISTRY.get(name)
    if op is None:
        raise LabsError(404, "labs_unknown_operation", f"No Labs operation {name!r}.")
    data = _validate(op, args)
    with engine.begin() as conn:
        accessible_task(
            conn, task_id=task_id, user_id=user_id, write=op.effect in ("write", "start")
        )
        ctx = OpContext(conn, engine, task_id, user_id, agent, settings, executor)
        result = _dispatch(ctx, op, data)
    for job in ctx.after_commit:
        job()
    out: dict[str, Any] = jsonable(result)
    return out


def _validate(op: Operation, args: dict[str, Any]) -> BaseModel:
    try:
        return op.input_model.model_validate(args)
    except ValidationError as exc:
        raise LabsError(422, "labs_invalid", f"{op.name}: {exc}") from exc


def _dispatch(ctx: OpContext, op: Operation, data: BaseModel) -> dict[str, Any]:
    if op.person_only and ctx.agent is not None:
        raise LabsError(
            403, "labs_person_only", f"Only the person can {op.name}; ask them to do it."
        )
    if op.effect == "write" and ctx.agent is not None:
        given = data.model_dump(mode="json", exclude_none=True)
        proposal = store.create(
            ctx.conn,
            task_id=ctx.task_id,
            kind="proposal",
            user_id=ctx.user_id,
            agent=ctx.agent,
            status="pending",
            title=f"{op.name}: {json.dumps(given)[:160]}",
            payload={"operation": op.name, "input": given, "summary": op.summary},
        )
        return {"proposal": proposal}
    return op.handler(ctx, data)


def start_run(
    ctx: OpContext,
    label: str,
    work: Callable[[Engine], dict[str, Any]],
    *,
    parent_id: str | None = None,
    depends_on: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create a ``run`` object (status ``running``) and do ``work`` in the background.

    The run starts after this call's transaction commits. ``work(engine)``
    returns the result payload; the run then reads ``succeeded`` with
    ``payload = {"result": …}``, or ``failed`` with ``{"error": …}`` when it raises.

    Args:
        ctx: The calling operation's context.
        label: The run's title.
        work: The long job; it opens its own transactions on the engine.
        parent_id: The object the run belongs to (e.g. a chat), if any.
        depends_on: What the run reads, for staleness.

    Returns:
        The new run object, at once.

    Raises:
        LabsError: 409 ``user_capacity`` when the person already has
            ``RUNS_PER_USER`` Labs runs running.
    """
    return start_run_on(
        ctx.conn,
        engine=ctx.engine,
        executor=ctx.executor,
        after_commit=ctx.after_commit,
        task_id=ctx.task_id,
        user_id=ctx.user_id,
        agent=ctx.agent,
        label=label,
        work=work,
        parent_id=parent_id,
        depends_on=depends_on,
    )


def start_run_on(
    conn: Connection,
    *,
    engine: Engine,
    executor: Executor,
    after_commit: list[Callable[[], None]],
    task_id: uuid.UUID | None,
    user_id: str,
    agent: str | None,
    label: str,
    work: Callable[[Engine], dict[str, Any]],
    parent_id: str | None = None,
    depends_on: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """:func:`start_run` without an operation context, for a task-less chat.

    Args:
        conn: The caller's transaction.
        engine: The engine the work opens its own transactions on.
        executor: The background pool.
        after_commit: The caller runs these once its transaction commits.
        task_id: The task, or ``None`` for a person's own chat.
        user_id: The person.
        agent: The agent acting, or ``None``.
        label: The run's title.
        work: The long job.
        parent_id: The object the run belongs to, if any.
        depends_on: What the run reads, for staleness.

    Returns:
        The new run object.

    Raises:
        LabsError: 409 ``user_capacity`` at the per-person cap.
    """
    # One start at a time per person, so two starts cannot both pass the cap.
    conn.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"labs_run:{user_id}"))))
    running = conn.execute(
        select(func.count()).where(
            labs_object.c.kind == "run",
            labs_object.c.status == "running",
            labs_object.c.created_by_user_id == user_id,
            # A run the process died under stays "running"; after an hour it no
            # longer counts, so a restart cannot block a person for good.
            labs_object.c.updated_at > func.now() - timedelta(hours=1),
        )
    ).scalar_one()
    if running >= RUNS_PER_USER:
        raise LabsError(
            409,
            "user_capacity",
            f"You already have {running} Labs runs going (limit {RUNS_PER_USER}). "
            "Wait for one to finish.",
        )
    run = store.create(
        conn,
        task_id=task_id,
        kind="run",
        user_id=user_id,
        agent=agent,
        status="running",
        title=label,
        parent_id=parent_id,
        depends_on=depends_on,
    )

    def finish() -> None:
        try:
            outcome: dict[str, Any] = {"result": work(engine)}
            status = "succeeded"
        except Exception as exc:  # a failed run is data, not a crash
            log.exception("labs.run_failed", run_id=run["id"])
            outcome = {"error": str(exc) or type(exc).__name__}
            status = "failed"
        with engine.begin() as done:
            store.update_object(
                done,
                task_id,
                run["id"],
                user_id=user_id,
                agent=agent,
                verb=status,
                status=status,
                payload=jsonable(outcome),
            )

    def submit() -> None:
        executor.submit(finish)

    after_commit.append(submit)
    return run


def list_my_tasks(engine: Engine, user_id: str) -> dict[str, Any]:
    """The person's own active tasks (id, name, kind), newest first, at most 50.

    Args:
        engine: Database engine.
        user_id: The person.

    Returns:
        ``{"tasks": [...]}``, JSON-safe.
    """
    with engine.connect() as conn:
        rows = conn.execute(
            select(task.c.task_id, task.c.name, task.c.capability)
            .where(task.c.owner_user_id == user_id, task.c.status == "active")
            .order_by(task.c.updated_at.desc())
            .limit(50)
        ).mappings()
        out: dict[str, Any] = jsonable({"tasks": [dict(row) for row in rows]})
    return out


def task_scoped_schema(op: Operation) -> dict[str, Any]:
    """An operation's input schema with a required ``task_id`` first (for task-less callers)."""
    schema = op.input_model.model_json_schema()
    schema["properties"] = {
        "task_id": {"type": "string", "description": "The Policy Atlas task id."},
        **schema.get("properties", {}),
    }
    schema["required"] = ["task_id", *schema.get("required", [])]
    return schema


def data_task_id(ctx: OpContext) -> uuid.UUID:
    """The task whose data this task's work reads: the task it starts from, else itself.

    A Labs task kind (a value model, an expert map, a critical review) starts from
    another task through a Link; its work reads that task's theory or sources. The
    person must still be able to read the source.
    """
    source = ctx.conn.execute(
        select(task_link.c.source_task_id)
        .where(task_link.c.target_task_id == ctx.task_id)
        .order_by(task_link.c.created_at)
        .limit(1)
    ).scalar()
    if source is None:
        return ctx.task_id
    accessible_task(ctx.conn, task_id=source, user_id=ctx.user_id)
    return uuid.UUID(str(source))


# --- built-in operations --------------------------------------------------------------


class _NoInput(BaseModel):
    pass


class _ListObjectsIn(BaseModel):
    kind: str | None = None
    status: str | None = None
    parent_id: str | None = None


class _IdIn(BaseModel):
    id: str


class _CommentIn(BaseModel):
    target_id: str
    text: str
    anchor: dict[str, Any] | str | None = None


def describe(op: Operation) -> dict[str, Any]:
    """An operation as a front door lists it (name, summary, effect, input JSON Schema)."""
    return {
        "name": op.name,
        "summary": op.summary,
        "effect": op.effect,
        "person_only": op.person_only,
        "input_schema": op.input_model.model_json_schema(),
    }


@operation("list_operations", "List every Labs operation with its input.", _NoInput, "read")
def _list_operations(ctx: OpContext, data: _NoInput) -> dict[str, Any]:
    return {"operations": [describe(op) for op in REGISTRY.values()]}


@operation(
    "list_objects",
    "List this task's Labs objects, newest first; narrow by kind, status or parent.",
    _ListObjectsIn,
    "read",
)
def _list_objects(ctx: OpContext, data: _ListObjectsIn) -> dict[str, Any]:
    return {
        "objects": store.list_objects(
            ctx.conn, ctx.task_id, data.kind, status=data.status, parent_id=data.parent_id
        )
    }


@operation("get_object", "Read one Labs object by id.", _IdIn, "read")
def _get_object(ctx: OpContext, data: _IdIn) -> dict[str, Any]:
    return {"object": store.get(ctx.conn, ctx.task_id, data.id)}


def _pending_proposal(ctx: OpContext, proposal_id: str) -> dict[str, Any]:
    proposal = store.get(ctx.conn, ctx.task_id, proposal_id)
    if proposal["kind"] != "proposal":
        raise LabsError(422, "labs_invalid", f"{proposal_id} is not a proposal.")
    if proposal["status"] != "pending":
        raise LabsError(409, "labs_refused", f"{proposal_id} is already {proposal['status']}.")
    return proposal


@operation(
    "accept_proposal",
    "Apply an agent's pending proposal as the person's own change.",
    _IdIn,
    "write",
    person_only=True,
)
def _accept_proposal(ctx: OpContext, data: _IdIn) -> dict[str, Any]:
    proposal = _pending_proposal(ctx, data.id)
    op = REGISTRY.get(proposal["payload"]["operation"])
    if op is None:
        raise LabsError(409, "labs_refused", "The proposed operation no longer exists.")
    result = op.handler(ctx, _validate(op, proposal["payload"]["input"]))
    accepted = store.update_object(
        ctx.conn,
        ctx.task_id,
        proposal["id"],
        user_id=ctx.user_id,
        verb="accepted",
        expected_revision=proposal["revision"],
        status="accepted",
        payload={**proposal["payload"], "accepted_by": ctx.user_id},
    )
    return {"proposal": accepted, "result": result}


@operation(
    "dismiss_proposal", "Dismiss an agent's pending proposal.", _IdIn, "write", person_only=True
)
def _dismiss_proposal(ctx: OpContext, data: _IdIn) -> dict[str, Any]:
    proposal = _pending_proposal(ctx, data.id)
    dismissed = store.update_object(
        ctx.conn,
        ctx.task_id,
        proposal["id"],
        user_id=ctx.user_id,
        verb="dismissed",
        expected_revision=proposal["revision"],
        status="dismissed",
        payload={**proposal["payload"], "dismissed_by": ctx.user_id},
    )
    return {"proposal": dismissed}


@operation(
    "add_comment",
    "Comment on a Labs object; anchor optionally says where (e.g. a parameter id).",
    _CommentIn,
    "comment",
)
def _add_comment(ctx: OpContext, data: _CommentIn) -> dict[str, Any]:
    target = store.get(ctx.conn, ctx.task_id, data.target_id)
    comment = store.create(
        ctx.conn,
        task_id=ctx.task_id,
        kind="comment",
        user_id=ctx.user_id,
        agent=ctx.agent,
        parent_id=target["id"],
        title=data.text[:80],
        payload={"text": data.text, "anchor": data.anchor},
    )
    return {"object": comment}
