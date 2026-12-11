"""The tick store: a walk's live progress, copied to the database so any API process can read it.

A walk publishes its progress to this process's :data:`~policy_atlas.core.liveness.tick_hub`
(the latest line of each stage, the growing lists, the section being written).
Each process that runs walks has one **tick writer**: a background thread with a
database connection of its own. Every :data:`WRITE_SECONDS` it takes the tasks
whose progress changed, writes their rows to ``live_tick`` in one statement
(an "upsert": insert, or update the row that is there), deletes the rows of
walks that ended, and sends one notice (``pg_notify``) for each batch of changed
walks. A notice carries ids only.

A stream reads the rows by task (:func:`read_rows`) after its access check,
and a :class:`TickReader` turns them into the messages it sends: only what is
new since the stream's last read, and for the section text only the part past
what it has sent.

Ticks are lossy by design: a write that fails is tried again on the next pass,
and the next tick replaces a lost one. A write never fails a walk's step.
"""

from __future__ import annotations

import dataclasses
import json
import threading
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.sql.elements import ColumnElement

from policy_atlas.core import db, events, run_status
from policy_atlas.core.liveness import (
    HubMessage,
    LiveState,
    SearchQuery,
    SectionCard,
    SectionClaim,
    SectionDelta,
    SectionRevising,
    SectionSources,
    SourceNote,
    ThemesFound,
    Tick,
    TickHub,
    TocSketch,
    from_payload,
    tick_hub,
)
from policy_atlas.core.schema import capability_run, live_tick

log = structlog.get_logger()

#: How often the tick writer writes what changed (seconds).
WRITE_SECONDS = 0.5
#: The largest notice the writer sends (Postgres refuses 8,000 bytes or more).
NOTICE_MAX_BYTES = 7_000
#: A reader asks again for rows written this long before its last read, so a
#: write that committed late is not missed (the stream drops rows it has sent).
READ_MARGIN = timedelta(seconds=5)
#: Runs whose ticks a reader shows. Rows of a run that ended are deleted by the
#: writer within one pass; until then this keeps them out of a stream.
#: The order a stream sends the kinds in, as the hub's remembered state did.
_KIND_ORDER = {"query": 0, "themes": 1, "sketch": 2, "tick": 3, "draft": 4, "note": 5}


class TickWriter:
    """Writes the hub's changed progress to ``live_tick``; one for each process that runs walks.

    Args:
        engine: The writer's own engine: one connection, outside the pool the
            walks use.
        notify: Whether to send a notice for the walks that changed
            (the ``EVENTS_NOTIFY`` setting).
        hub: The hub it copies from.
    """

    def __init__(self, engine: Engine, *, notify: bool, hub: TickHub = tick_hub) -> None:
        self._engine = engine
        self._notify = notify
        self._hub = hub
        #: What was last written for each run, (kind, key) → its JSON text.
        self._written: dict[uuid.UUID, dict[tuple[str, str], str]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._flush_lock = threading.Lock()

    def flush(self) -> None:
        """Write what changed since the last pass, in one transaction.

        When the batch fails, each run is tried on its own, so one run whose
        rows cannot be written (its walk row is gone) does not hold back the
        others; a run that still fails is dropped until it changes again.
        """
        with self._flush_lock:
            states, ended = self._hub.take_changes()
            if not states and not ended:
                return
            try:
                with self._engine.begin() as conn:
                    written = self._write(conn, states, ended)
            except DBAPIError as exc:
                log.warning("tick_store.write_failed", error=type(exc).__name__)
                self._write_one_by_one(states, ended)
                return
            self._remember(written, ended)

    def _write_one_by_one(
        self,
        states: Sequence[LiveState],
        ended: dict[uuid.UUID, tuple[uuid.UUID, object | None]],
    ) -> None:
        from policy_atlas.runtime import fencing

        retry: set[uuid.UUID] = set()
        for state in states:
            try:
                with self._engine.begin() as conn:
                    written = self._write(conn, [state], {})
            except DBAPIError as exc:
                if fencing.classify(exc) == "unreachable":
                    retry.add(state.task_id)
                self._written.pop(state.run_id, None)
                continue
            self._remember(written, {})
        for run_id, end in ended.items():
            try:
                with self._engine.begin() as conn:
                    self._write(conn, [], {run_id: end})
            except DBAPIError:
                continue
            self._written.pop(run_id, None)
        self._hub.mark_changed(retry)

    def _remember(
        self,
        written: dict[uuid.UUID, dict[tuple[str, str], str]],
        ended: dict[uuid.UUID, tuple[uuid.UUID, object | None]],
    ) -> None:
        self._written.update(written)
        for run_id in ended:
            self._written.pop(run_id, None)

    def _write(
        self,
        conn: Connection,
        states: Sequence[LiveState],
        ended: dict[uuid.UUID, tuple[uuid.UUID, object | None]],
    ) -> dict[uuid.UUID, dict[tuple[str, str], str]]:
        """Fence-check each run, then upsert, delete and notify inside ``conn``'s transaction."""
        upserts: list[dict[str, Any]] = []
        gone: list[tuple[uuid.UUID, str, str]] = []
        changed: list[tuple[uuid.UUID, uuid.UUID]] = []
        written: dict[uuid.UUID, dict[tuple[str, str], str]] = {}
        for state in states:
            if not _fence_holds(conn, state.fence, run_id=state.run_id):
                continue
            before = self._written.get(state.run_id, {})
            after = {key: json.dumps(row, sort_keys=True) for key, row in state.rows.items()}
            new = [key for key, text in after.items() if before.get(key) != text]
            upserts += [
                {
                    "capability_run_id": state.run_id,
                    "kind": kind,
                    "key": key,
                    "task_id": state.task_id,
                    "attempt": _attempt(state.rows[(kind, key)]),
                    "payload": state.rows[(kind, key)],
                }
                for kind, key in new
            ]
            removed = [(state.run_id, kind, key) for kind, key in before.keys() - after.keys()]
            gone += removed
            if new or removed:
                changed.append((state.task_id, state.run_id))
            written[state.run_id] = after
        if upserts:
            statement = pg_insert(live_tick).values(upserts)
            conn.execute(
                statement.on_conflict_do_update(
                    index_elements=[
                        live_tick.c.capability_run_id,
                        live_tick.c.kind,
                        live_tick.c.key,
                    ],
                    set_={
                        "payload": statement.excluded.payload,
                        "attempt": statement.excluded.attempt,
                        "updated_at": func.now(),
                    },
                )
            )
        if gone:
            conn.execute(
                delete(live_tick).where(
                    tuple_(live_tick.c.capability_run_id, live_tick.c.kind, live_tick.c.key).in_(
                        gone
                    )
                )
            )
        finished = [
            run_id
            for run_id, (_task_id, fence) in ended.items()
            if _fence_holds(conn, fence, run_id=run_id)
        ]
        if finished:
            conn.execute(delete(live_tick).where(live_tick.c.capability_run_id.in_(finished)))
        if self._notify and changed:
            for payload in notice_payloads(changed):
                conn.execute(select(func.pg_notify(events.NOTIFY_CHANNEL, payload)))
        return written

    def start(self) -> None:
        """Start the background thread that flushes every :data:`WRITE_SECONDS`."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="policy-atlas-ticks", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(WRITE_SECONDS):
            try:
                self.flush()
            except Exception:  # noqa: BLE001 - the writer must outlive any one bad pass
                log.exception("tick_store.flush_crashed")

    def stop(self) -> None:
        """Stop the thread after one last pass, and close the writer's connection."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        try:
            self.flush()
        except Exception:  # noqa: BLE001 - a last pass at shutdown is best effort
            log.warning("tick_store.last_flush_failed")
        self._engine.dispose()


def _fence_holds(conn: Connection, fence: object | None, *, run_id: uuid.UUID) -> bool:
    """Check the walk's fence like any write of the walk; a lost fence drops its ticks."""
    from policy_atlas.runtime import fencing

    if not isinstance(fence, fencing.Fence):
        return True
    try:
        fencing.check(conn, fence)
    except fencing.FenceLost:
        log.info("tick_store.fence_lost", capability_run_id=str(run_id))
        return False
    return True


def _attempt(row: dict[str, Any]) -> int:
    attempt = row.get("attempt")
    # The column is a 32-bit integer; the draft's counter is the clock's seconds.
    return attempt if isinstance(attempt, int) and 0 <= attempt < 2**31 else 0


def notice_payloads(changed: Iterable[tuple[uuid.UUID, uuid.UUID]]) -> list[str]:
    """Split the changed walks into notices of at most :data:`NOTICE_MAX_BYTES` each.

    Args:
        changed: ``(task_id, run_id)`` pairs.

    Returns:
        JSON texts ``{"tick": [[task_id, run_id], ...]}``: ids only.
    """
    payloads: list[str] = []
    batch: list[list[str]] = []
    for task_id, run_id in changed:
        candidate = [*batch, [str(task_id), str(run_id)]]
        text = json.dumps({"tick": candidate}, separators=(",", ":"))
        if len(text.encode()) > NOTICE_MAX_BYTES and batch:
            payloads.append(json.dumps({"tick": batch}, separators=(",", ":")))
            batch = [[str(task_id), str(run_id)]]
        else:
            batch = candidate
    if batch:
        payloads.append(json.dumps({"tick": batch}, separators=(",", ":")))
    return payloads


_writer: TickWriter | None = None
_writer_lock = threading.Lock()


def install(database_url: Any, *, notify: bool, start: bool = True) -> TickWriter:
    """Give this process its tick writer (one for each process), started unless told not to.

    A second call for the same database keeps the writer and takes the new
    ``notify``; a call for another database replaces it.

    Args:
        database_url: The database the walks write to.
        notify: The ``EVENTS_NOTIFY`` setting.
        start: Start the timer thread; a test leaves it off and calls :func:`flush`.

    Returns:
        The writer.
    """
    global _writer
    from policy_atlas.runtime import fencing

    with _writer_lock:
        url = make_url(database_url)
        if _writer is not None and _writer._engine.url == url:
            _writer._notify = notify
        else:
            if _writer is not None:
                _writer.stop()
            engine = db.create(url, pool_size=1, max_overflow=0, pool_pre_ping=True)
            _writer = TickWriter(engine, notify=notify)
        tick_hub.fence_hook = fencing.current
        if start:
            _writer.start()
        return _writer


def stop() -> None:
    """Stop this process's writer after a last pass, and forget it (the process stops)."""
    global _writer
    with _writer_lock:
        writer, _writer = _writer, None
    if writer is not None:
        writer.stop()


def flush() -> None:
    """Write what changed now, with this process's writer (tests call this)."""
    if _writer is not None:
        _writer.flush()


@dataclass(frozen=True)
class StoredTick:
    """One row of ``live_tick`` as a reader gets it.

    Attributes:
        capability_run_id: The top-level run it is stored under.
        kind: What it is (see :class:`~policy_atlas.core.liveness.LiveState`).
        key: Which one of its kind.
        payload: Its content.
        updated_at: When it was last written (the database's clock).
    """

    capability_run_id: uuid.UUID
    kind: str
    key: str
    payload: dict[str, Any]
    updated_at: datetime


def read_rows(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    since: datetime | None,
    guard: ColumnElement[bool] | None,
) -> list[StoredTick]:
    """Read a task's tick rows of runs still going, written since ``since``.

    Args:
        conn: Open database connection.
        task_id: The task.
        since: The newest ``updated_at`` the reader has; rows written up to
            :data:`READ_MARGIN` before it are read again. ``None`` reads all.
        guard: An access predicate ANDed into the statement, so rows are read
            only while the caller may read the task.

    Returns:
        The rows, in no particular order.
    """
    statement = (
        select(
            live_tick.c.capability_run_id,
            live_tick.c.kind,
            live_tick.c.key,
            live_tick.c.payload,
            live_tick.c.updated_at,
        )
        .join(capability_run, capability_run.c.capability_run_id == live_tick.c.capability_run_id)
        .where(live_tick.c.task_id == task_id)
        .where(capability_run.c.status.in_(run_status.ACTIVE))
    )
    if since is not None:
        statement = statement.where(live_tick.c.updated_at > since - READ_MARGIN)
    if guard is not None:
        statement = statement.where(guard)
    return [StoredTick(**row._mapping) for row in conn.execute(statement)]


@dataclass
class _DraftSent:
    index: int
    attempt: int
    sent: int
    sources: int
    claims: int
    cards: int
    revising: int


class TickReader:
    """One stream's view of the tick store: what it has sent, and what is new.

    Args:
        clock: The time new section-text messages carry; tests pass a fixed one.
    """

    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._seen: dict[tuple[uuid.UUID, str, str], datetime] = {}
        self._since: datetime | None = None
        self._draft: _DraftSent | None = None
        self._clock = clock

    @property
    def since(self) -> datetime | None:
        """The newest ``updated_at`` read so far, for :func:`read_rows`."""
        return self._since

    def messages(self, rows: Iterable[StoredTick]) -> list[HubMessage]:
        """Turn freshly read rows into the messages to send, skipping what was sent.

        The first call sends where things stand (the latest tick of each kind
        and the growing lists so far), as a heartbeat-free snapshot; later calls
        send only rows that changed. The section text is sent whole on its first
        sight or a restart (``mode="replace"``, ``start=0``) and after that only
        the part past what this stream has sent.

        Args:
            rows: What :func:`read_rows` returned.

        Returns:
            The messages, in the order the kinds are sent.
        """
        first = self._since is None
        fresh: list[StoredTick] = []
        for row in rows:
            seen = (row.capability_run_id, row.kind, row.key)
            if self._seen.get(seen) == row.updated_at:
                continue
            self._seen[seen] = row.updated_at
            fresh.append(row)
            if self._since is None or row.updated_at > self._since:
                self._since = row.updated_at
        fresh.sort(key=lambda row: (_KIND_ORDER.get(row.kind, 9), row.payload.get("n", 0), row.key))
        messages: list[HubMessage] = []
        for row in fresh:
            try:
                messages += self._decode(row, first=first)
            except (KeyError, TypeError, ValueError):
                log.warning("tick_store.row_skipped", kind=row.kind)
        return messages

    def _decode(self, row: StoredTick, *, first: bool) -> list[HubMessage]:
        payload = row.payload
        if row.kind == "tick":
            tick = from_payload(Tick, payload)
            return [dataclasses.replace(tick, heartbeat=False)] if first else [tick]
        if row.kind == "query":
            return [from_payload(SearchQuery, payload)]
        if row.kind == "themes":
            return [from_payload(ThemesFound, payload)]
        if row.kind == "sketch":
            return [from_payload(TocSketch, payload)]
        if row.kind == "note":
            return [from_payload(SourceNote, payload)]
        if row.kind == "draft":
            return self._draft_messages(payload)
        return []

    def _draft_messages(self, payload: dict[str, Any]) -> list[HubMessage]:
        index, attempt, text = int(payload["index"]), int(payload["attempt"]), str(payload["text"])
        sources = tuple((str(source), str(title)) for source, title in payload["sources"])
        claims = [from_payload(SectionClaim, claim) for claim in payload["claims"]]
        cards = [from_payload(SectionCard, card) for card in payload["cards"]]
        revising_count = int(payload.get("revising_count") or 0)
        now = self._clock()
        sent = self._draft
        messages: list[HubMessage] = []
        if sent is None or (sent.index, sent.attempt) != (index, attempt) or len(text) < sent.sent:
            messages.append(
                SectionDelta(
                    index=index, text=text, mode="replace", occurred_at=now, attempt=attempt
                )
            )
            sent = self._draft = _DraftSent(index, attempt, 0, 0, 0, 0, 0)
        elif len(text) > sent.sent:
            messages.append(
                SectionDelta(
                    index=index,
                    text=text[sent.sent :],
                    mode="append",
                    occurred_at=now,
                    attempt=attempt,
                    start=sent.sent,
                )
            )
        sent.sent = len(text)
        if len(sources) != sent.sources and sources:
            messages.append(SectionSources(index=index, sources=sources, occurred_at=now))
        sent.sources = len(sources)
        messages += claims[sent.claims :]
        sent.claims = len(claims)
        messages += cards[sent.cards :]
        sent.cards = len(cards)
        revising = payload.get("revising")
        if revising_count != sent.revising and isinstance(revising, dict):
            messages.append(from_payload(SectionRevising, revising))
        sent.revising = revising_count
        return messages
