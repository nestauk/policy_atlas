"""What a step is given to reach the database: short reads, short writes, one end write.

A step's slow work (model calls, searches, waits for fetched documents) must run
while the step holds no database connection. So a step reads in a short
transaction, does its slow work holding nothing, saves each whole item in a
short write transaction, and hands the rest of its results to the step's end:
one transaction in which those results, the attempt's status, the
``component.completed`` event, the walk's stored state and the fence check
commit together. That commit is the step's checkpoint.

A step opts in by taking a :class:`StepIO` as its first argument and wearing
:func:`short_transactions`. A step that has not been converted yet still takes
a ``Connection``: the harness opens one fenced transaction for it, held to the
step's end, exactly as before.

A converted step, in short::

    @short_transactions
    def my_step(io: StepIO, *, task_id, run_id, context, backend) -> dict:
        with io.read() as conn:
            if io.saved(conn, my_result.c.run_id):     # this slot already finished
                return load_summary(conn, task_id)
            todo = load_todo(conn, context.scope_id)   # leaves out items already saved
        for item in todo:
            answer = backend.call(item)                 # slow: no connection held
            io.write_item(                              # one whole item, fenced
                lambda conn: save_item(conn, item, answer, run_id=run_id)
            )
        io.at_end(lambda conn: save_result(conn, run_id=run_id))
        return {"items": len(todo)}
"""

from __future__ import annotations

import contextlib
import functools
import sys
import uuid
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import Column, Select, exists, false, select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core import events
from policy_atlas.core.schema import capability_run, event_log, runs
from policy_atlas.runtime import fencing

#: The layout of ``capability_run.run_state`` this code writes and reads:
#: ``{"v": 1, "slots": {step: n}, "retries": {step: n}}`` beside the walk's
#: own state, which the runner writes (see ``runner._walk_state``): its step
#: outcomes, flags, finished steps, follow-on, watch agent and unattended
#: switches, current plan, joins, and the step whose boundary is still to run.
RUN_STATE_VERSION = 1


def short_transactions[F: Callable[..., Any]](step: F) -> F:
    """Mark a step as taking a :class:`StepIO` instead of one long transaction.

    Args:
        step: The step function, ``step(io, *, task_id, run_id, context, ...)``.

    Returns:
        The same function, marked.
    """
    step.uses_step_io = True  # type: ignore[attr-defined]
    return step


def takes_step_io(step: Callable[..., Any]) -> bool:
    """Whether a step (or a ``functools.partial`` of one) wears :func:`short_transactions`."""
    while isinstance(step, functools.partial):
        step = step.func
    return bool(getattr(step, "uses_step_io", False))


def fenced_connect(
    connect: Callable[[], contextlib.AbstractContextManager[Connection]],
) -> Callable[[], contextlib.AbstractContextManager[Connection]]:
    """``connect`` whose every transaction ends with the fence check on the run's row.

    For the item writes a step makes on transactions of its own (documents a
    fetch lands, reads, papers, links): a worker that lost the run has them
    refused. Outside a fenced run it is ``connect`` unchanged.
    """

    @contextlib.contextmanager
    def opened() -> Iterator[Connection]:
        with connect() as conn:
            yield conn
            fencing.check(conn)

    return opened


class ItemWrite(Protocol):
    """Runs one item write (a function of a connection) in a short transaction of its own."""

    def __call__[T](self, write: Callable[[Connection], T], /) -> T: ...


def item_writes(
    connect: Callable[[], contextlib.AbstractContextManager[Connection]],
) -> ItemWrite:
    """Item writes on the transactions ``connect`` opens, tried again as a walk's writes are.

    For a step handed a connection factory of its own (the runner's
    ``ingest_connect``, already fenced): each write runs in one transaction
    from ``connect`` and, after a passing database failure, runs again as
    :func:`~policy_atlas.runtime.fencing.fenced_write` runs it. So each write
    must be safe to run twice (see :meth:`StepIO.write_item`).

    Args:
        connect: Opens one short transaction, committed when it closes.

    Returns:
        A function that runs one item write and returns what it returned.
    """

    def write_item[T](write: Callable[[Connection], T]) -> T:
        def attempt() -> T:
            with connect() as conn:
                return write(conn)

        return fencing.retry_write(attempt, name="step.item_write")

    return write_item


def as_step_io(
    target: Connection | StepIO, *, task_id: uuid.UUID, run_id: uuid.UUID
) -> StepIO:
    """A converted step's first argument as a :class:`StepIO`.

    A caller that still hands a step one connection (a test, another
    capability's step calling this one on its own transaction) gets a
    ``StepIO`` over that connection: everything lands on it, as before.
    """
    if isinstance(target, StepIO):
        return target
    return StepIO.over_connection(target, task_id=task_id, run_id=run_id)


def slot_runs(
    *, capability_run_id: uuid.UUID | None, component: str | None, slot: int | None
) -> Select[Any]:
    """The attempts of one walk's slot of one step, as a query of their run ids.

    A slot is the walk's n-th planned run of a step: a second try after a
    failure keeps the slot, a rerun a person asks for gets a new one. Attempts
    written before slots were stored have none and never match.

    Args:
        capability_run_id: The walk.
        component: The step, as the plan names it (``screen_abstract``, not ``screen``).
        slot: The slot number.

    Returns:
        ``SELECT run_id FROM runs WHERE ...``, for use in ``IN (...)``.
    """
    query = select(runs.c.run_id)
    if capability_run_id is None or component is None or slot is None:
        return query.where(false())
    return query.where(
        runs.c.capability_run_id == capability_run_id,
        runs.c.component == component,
        runs.c.slot == slot,
    )


def saved_in_slot(
    conn: Connection,
    run_id_column: Column[Any],
    *,
    capability_run_id: uuid.UUID | None,
    component: str | None,
    slot: int | None,
) -> bool:
    """Whether a row exists that an attempt of this walk's slot of this step wrote.

    The one "skip if done" question: a step that finds its result saved by an
    earlier attempt of the same slot (a try that died after its end commit)
    returns it instead of doing the work again.

    Args:
        conn: Open connection.
        run_id_column: The result table's column naming the attempt that wrote
            the row (for example ``selection_result.c.run_id``).
        capability_run_id: The walk.
        component: The step.
        slot: The slot.

    Returns:
        ``True`` when such a row exists.
    """
    attempts = slot_runs(capability_run_id=capability_run_id, component=component, slot=slot)
    return bool(conn.execute(select(exists().where(run_id_column.in_(attempts)))).scalar())


def step_slot(
    conn: Connection, *, capability_run_id: uuid.UUID, component: str
) -> tuple[int, int]:
    """The slot of the step a walk runs next, and the failed tries already counted on it.

    The slot is the open attempt's when one is open (its worker died mid-step),
    else the walk's stored count of this step's finished slots plus one. So a
    death before the attempt row was written and a death after the step's end
    both give the right slot.

    Args:
        conn: Open connection.
        capability_run_id: The walk.
        component: The step, as the plan names it.

    Returns:
        ``(slot, failed tries of that slot)``.
    """
    open_slot = conn.execute(
        select(runs.c.slot)
        .where(
            runs.c.capability_run_id == capability_run_id,
            runs.c.component == component,
            runs.c.status == "running",
            runs.c.slot.is_not(None),
        )
        .order_by(runs.c.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    state = _run_state(conn, capability_run_id)
    failed = int(state["retries"].get(component, 0))
    if open_slot is not None:
        return open_slot, failed
    return int(state["slots"].get(component, 0)) + 1, failed


def store_step_end(
    conn: Connection,
    *,
    capability_run_id: uuid.UUID,
    component: str,
    slot: int | None,
    closes_slot: bool,
    walk: Mapping[str, Any] | None = None,
) -> None:
    """Record a step's end in the walk's stored state, inside the step's end transaction.

    A slot that ends (the step succeeded, or failed with no try to follow)
    raises the step's slot count and clears its failed tries; a failure with a
    try to follow adds one failed try.

    Args:
        conn: A connection inside the step's end transaction.
        capability_run_id: The walk.
        component: The step.
        slot: The attempt's slot; ``None`` (outside a walk) records nothing.
        closes_slot: Whether the slot ends here.
        walk: The walk's own state as it stands once this step's end is
            counted (the runner's outcomes, flags and the rest), stored with it.
    """
    if slot is None:
        return
    state = _run_state(conn, capability_run_id)
    slots, retries = dict(state["slots"]), dict(state["retries"])
    if closes_slot:
        slots[component] = max(int(slots.get(component, 0)), slot)
        retries.pop(component, None)
    else:
        retries[component] = int(retries.get(component, 0)) + 1
    _write_run_state(
        conn, capability_run_id, {**state, **(walk or {}), "slots": slots, "retries": retries}
    )


def store_walk_state(
    conn: Connection, *, capability_run_id: uuid.UUID, walk: Mapping[str, Any]
) -> None:
    """Store the walk's own state, keeping its slot and retry counts, in the caller's transaction.

    For the changes that happen between step ends: a join, a skipped step, a
    boundary's decision, a pause.

    Args:
        conn: A connection inside the caller's (fenced) write transaction.
        capability_run_id: The walk.
        walk: The keys to store (see :data:`RUN_STATE_VERSION`).
    """
    _write_run_state(conn, capability_run_id, {**_run_state(conn, capability_run_id), **walk})


def stored_run_state(conn: Connection, capability_run_id: uuid.UUID) -> dict[str, Any]:
    """The walk's stored state as it stands (empty counts when none is stored).

    Args:
        conn: Open connection.
        capability_run_id: The walk.

    Returns:
        The ``run_state`` dict; ``slots`` and ``retries`` are always present.
    """
    return _run_state(conn, capability_run_id)


def _write_run_state(conn: Connection, capability_run_id: uuid.UUID, state: dict[str, Any]) -> None:
    conn.execute(
        capability_run.update()
        .where(capability_run.c.capability_run_id == capability_run_id)
        .values(run_state={**state, "v": RUN_STATE_VERSION})
    )


def _run_state(conn: Connection, capability_run_id: uuid.UUID) -> dict[str, Any]:
    stored = conn.execute(
        select(capability_run.c.run_state).where(
            capability_run.c.capability_run_id == capability_run_id
        )
    ).scalar_one_or_none()
    state = dict(stored or {})
    state["slots"] = dict(state.get("slots") or {})
    state["retries"] = dict(state.get("retries") or {})
    return state


def cut_open_attempts(conn: Connection, *, capability_run_id: uuid.UUID) -> list[uuid.UUID]:
    """Close the attempts of a walk that a dead worker left open.

    Each gets the status ``cut`` and the event ``component.cut`` (payload: the
    walk and the stage), so its stage no longer shows "started". A cut attempt
    counts toward neither the step's retry cap nor the walk's blocked steps,
    and the step's slot is unchanged: the step runs again in the same slot.
    This is not the record of a failure: nothing failed, the worker died.

    Args:
        conn: A connection inside the caller's (fenced) write transaction.
        capability_run_id: The walk.

    Returns:
        The attempts it closed.
    """
    # Imported here: the stage vocabulary imports the API contract, which
    # the steps that import this module must not load first.
    from policy_atlas.api.stage_vocabulary import STAGE_BY_REGISTRY

    open_attempts = conn.execute(
        select(runs.c.run_id, runs.c.task_id)
        .where(runs.c.capability_run_id == capability_run_id, runs.c.status == "running")
        .order_by(runs.c.started_at)
        .with_for_update()
    ).all()
    for attempt in open_attempts:
        started = conn.execute(
            select(event_log.c.payload)
            .where(
                event_log.c.task_id == attempt.task_id,
                event_log.c.run_id == attempt.run_id,
                event_log.c.event_type.in_(("component.started", "run.started")),
            )
            .order_by(event_log.c.sequence.desc())
        ).scalars()
        payload = next((p for p in started if isinstance(p, dict)), {})
        registry = payload.get("registry_component") or payload.get("component")
        stage = payload.get("stage") or STAGE_BY_REGISTRY.get(str(registry), registry)
        conn.execute(
            runs.update()
            .where(runs.c.run_id == attempt.run_id)
            .values(status="cut", ended_at=datetime.now(UTC))
        )
        events.append(
            conn,
            task_id=attempt.task_id,
            run_id=attempt.run_id,
            event_type="component.cut",
            payload={"capability_run_id": str(capability_run_id), "stage": stage},
        )
    return [attempt.run_id for attempt in open_attempts]


class StepIO:
    """A step's way to the database (see the module docstring).

    Built by the runner over the engine, or by a test over one open connection
    (then every read, write and end write runs on that connection, the writes in
    savepoints, so a test that calls a step directly sees it work as before).

    Attributes:
        task_id: The task.
        run_id: This attempt.
        capability_run_id: The walk, or ``None`` outside a walk.
        component: The step as the plan names it, or ``None``.
        slot: This attempt's slot, or ``None`` outside a walk.
    """

    def __init__(
        self,
        *,
        engine: Engine | None = None,
        conn: Connection | None = None,
        task_id: uuid.UUID,
        run_id: uuid.UUID,
        capability_run_id: uuid.UUID | None = None,
        component: str | None = None,
        slot: int | None = None,
    ) -> None:
        if (engine is None) == (conn is None):
            raise ValueError("StepIO needs an engine or a connection, not both")
        self._engine = engine
        self._conn = conn
        self.task_id = task_id
        self.run_id = run_id
        self.capability_run_id = capability_run_id
        self.component = component
        self.slot = slot
        self._end_writes: list[Callable[[Connection], None]] = []
        self._held: contextlib.ExitStack | None = None
        self._held_conn: Connection | None = None

    @classmethod
    def over_connection(cls, conn: Connection, **kwargs: Any) -> StepIO:
        """A ``StepIO`` that runs everything on one caller's connection (tests, tools)."""
        return cls(conn=conn, **kwargs)

    @property
    def engine(self) -> Engine:
        """The engine, for code that opens its own short transactions (ingest's ``connect``)."""
        if self._engine is not None:
            return self._engine
        assert self._conn is not None
        return self._conn.engine

    @contextlib.contextmanager
    def read(self) -> Iterator[Connection]:
        """A short read: a connection that is returned to the pool when the block ends."""
        if self._conn is not None:
            yield self._conn
            return
        assert self._engine is not None
        with self._engine.connect() as conn:
            yield conn

    @contextlib.contextmanager
    def ingest_connect(self) -> Iterator[Connection]:
        """One fenced transaction, for shared code that takes a connection factory.

        For the embedding of acquired documents and the analysts' document
        tools only: that code opens its own transactions with
        ``with connect() as conn``, which cannot be run again, so they are not
        tried again after a passing failure. The embedding adds rows that are
        missing (a chunk left unembedded is embedded later); a tool's write
        failing fails its tool call. A step's own writes use :meth:`write_item`.
        """
        if self._conn is not None:
            with self._conn.begin_nested():
                yield self._conn
            return
        assert self._engine is not None
        with fencing.fenced_begin(self._engine) as conn:
            yield conn

    def write_item[T](self, write: Callable[[Connection], T]) -> T:
        """A short write of one whole item, committed when ``write`` returns.

        Its last statement is the fence check on the run's row: a worker that
        lost the run has the write refused
        (:class:`~policy_atlas.runtime.fencing.FenceLost`). An error inside
        ``write`` writes nothing. A passing database failure runs the whole
        write again (:func:`~policy_atlas.runtime.fencing.fenced_write`), so
        ``write`` only writes values worked out before it and changes no Python
        state: return what the caller needs and apply it after.

        Args:
            write: The item's writes, given the connection.

        Returns:
            What ``write`` returned.
        """
        if self._conn is not None:
            with self._conn.begin_nested():
                return write(self._conn)
        assert self._engine is not None
        return fencing.fenced_write(self._engine, write, name="step.item_write")

    def at_end(self, write: Callable[[Connection], None]) -> None:
        """Hand a write to the step's end transaction.

        It runs only if the step succeeds, in the one transaction that also
        records the attempt as finished, so a reader never sees half of it.
        Writes run in the order they were handed over. Over a caller's one
        connection there is no separate end: the write runs at once on it.
        """
        if self._conn is not None:
            write(self._conn)
            return
        self._end_writes.append(write)

    def saved(self, conn: Connection, run_id_column: Column[Any]) -> bool:
        """:func:`saved_in_slot` for this attempt's walk, step and slot."""
        return saved_in_slot(
            conn,
            run_id_column,
            capability_run_id=self.capability_run_id,
            component=self.component,
            slot=self.slot,
        )

    def slot_runs(self) -> Select[Any]:
        """:func:`slot_runs` for this attempt's walk, step and slot."""
        return slot_runs(
            capability_run_id=self.capability_run_id, component=self.component, slot=self.slot
        )

    # -- the frame's side: not for steps -------------------------------------------------

    @property
    def connection(self) -> Connection:
        """The one long transaction of a step not yet converted.

        Opened on first use and held to the step's end, where the end writes
        commit on it.
        """
        if self._conn is not None:
            return self._conn
        if self._held_conn is None:
            assert self._engine is not None
            stack = contextlib.ExitStack()
            self._held_conn = stack.enter_context(fencing.fenced_begin(self._engine))
            self._held = stack
        return self._held_conn

    def end(self, write: Callable[[Connection], None], *, succeeded: bool) -> None:
        """Commit the step's end: its handed-over writes (on success), then ``write``.

        A step that held the long transaction ends on it; a converted step ends
        in one fenced transaction of its own that waits while the database
        cannot be reached.
        """

        def everything(conn: Connection) -> None:
            if succeeded:
                for end_write in self._end_writes:
                    end_write(conn)
            write(conn)

        if self._conn is not None:
            write(self._conn)
            return
        if self._held_conn is not None:
            stack, conn = self._held, self._held_conn
            self._held, self._held_conn = None, None
            assert stack is not None
            try:
                everything(conn)
            except BaseException:
                stack.__exit__(*sys.exc_info())
                raise
            stack.close()
            return
        assert self._engine is not None
        fencing.fenced_write(self._engine, everything, name="step.end")

    def abandon(self) -> None:
        """Roll back a long transaction still open (the step raised past the harness)."""
        if self._held is not None:
            stack = self._held
            self._held, self._held_conn = None, None
            error = RuntimeError("step abandoned")
            stack.__exit__(RuntimeError, error, None)
