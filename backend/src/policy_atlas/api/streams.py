"""This process's open event streams: who holds them, what wakes them, and the stop.

**Notices.** Postgres can pass short messages between connections (``NOTIFY`` /
``LISTEN``). Each event write sends one on :data:`events.NOTIFY_CHANNEL` with
the task and the event number; the tick writer sends one naming the walks whose
live progress changed; two database triggers send one on
:data:`ACCESS_CHANNEL` naming a task or a user whose access changed. A notice
carries ids only, never content.

**The listener.** Each API process holds one database connection of its own,
outside the pool, that listens on both channels (:func:`listen`). A notice wakes
the streams it names (:class:`StreamRegistry`), and a stream then reads the
database once. Every :data:`PING_SECONDS` the listener asks the database a
trivial question with its own time limit; a database that does not answer in
:data:`PING_TIMEOUT_SECONDS` may be frozen without any error, so the connection
is dropped and opened again. Notices sent while it was not listening are lost,
so after every new connection each stream reads the table once.

**The stop.** When the process is told to stop (the ``SIGTERM`` signal), every
stream ends its response normally at once (:func:`chain_stop_signal`); the
browser reconnects, with its place, to another process.
"""

from __future__ import annotations

import asyncio
import json
import signal
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from typing import Any

import psycopg
import structlog
from sqlalchemy.engine import make_url

from policy_atlas.core import events

log = structlog.get_logger()

#: The channel the access triggers send on.
ACCESS_CHANNEL = "policy_atlas_access"
#: Open streams one user may hold on one API process (task and user streams together).
STREAMS_PER_USER = 10
#: Seconds between the listener's pings.
PING_SECONDS = 10.0
#: Seconds a ping may take before the connection is dropped.
PING_TIMEOUT_SECONDS = 5.0
#: Seconds the listener waits before it connects again after a failure.
RETRY_SECONDS = 1.0


class StreamLimit(Exception):  # noqa: N818 - named for what the caller hit
    """The user already holds :data:`STREAMS_PER_USER` streams on this process."""


@dataclass(eq=False)
class Waker:
    """One open stream's doorbell: what it should read next, and whether to end.

    Attributes:
        task_id: The task streamed, or ``None`` for a user stream.
        user_id: Who holds the stream.
        rung: Set when there is something to do.
        events_due: Read the event table.
        ticks_due: Read the tick store.
        turns_due: Read the caller's Task Agent replies being written.
        access_due: Ask the database again whether the user may read.
        closing: The process is stopping; end the response.
    """

    task_id: uuid.UUID | None
    user_id: str
    rung: asyncio.Event = field(default_factory=asyncio.Event)
    events_due: bool = False
    ticks_due: bool = False
    turns_due: bool = False
    access_due: bool = False
    closing: bool = False

    def ring(
        self,
        *,
        events: bool = False,
        ticks: bool = False,
        turns: bool = False,
        access: bool = False,
    ) -> None:
        """Mark what to read and wake the stream."""
        self.events_due |= events
        self.ticks_due |= ticks
        self.turns_due |= turns
        self.access_due |= access
        self.rung.set()

    def take(self) -> tuple[bool, bool, bool, bool]:
        """Return and clear what is due: ``(events, ticks, turns, access)``."""
        due = (self.events_due, self.ticks_due, self.turns_due, self.access_due)
        self.events_due = self.ticks_due = self.turns_due = self.access_due = False
        self.rung.clear()
        return due

    async def wait(self, timeout: float) -> None:
        """Wait until rung, or for ``timeout`` seconds."""
        with suppress(TimeoutError):
            await asyncio.wait_for(self.rung.wait(), timeout)


class StreamRegistry:
    """The process's open streams, by task and by user. Used from the event loop only.

    Args:
        per_user: Streams one user may hold at once.
    """

    def __init__(self, per_user: int = STREAMS_PER_USER) -> None:
        self._per_user = per_user
        self._all: set[Waker] = set()
        self._by_task: dict[uuid.UUID, set[Waker]] = {}
        self._by_user: dict[str, set[Waker]] = {}
        self._stopping = False

    def open(self, *, task_id: uuid.UUID | None, user_id: str) -> Waker:
        """Register a new stream.

        Args:
            task_id: The task, or ``None`` for a user stream.
            user_id: Who opens it.

        Returns:
            Its waker; the caller passes it to :meth:`close` when the stream ends.

        Raises:
            StreamLimit: The user already holds the most streams allowed.
        """
        held = self._by_user.get(user_id, set())
        if len(held) >= self._per_user:
            raise StreamLimit
        waker = Waker(task_id=task_id, user_id=user_id, closing=self._stopping)
        self._all.add(waker)
        self._by_user.setdefault(user_id, set()).add(waker)
        if task_id is not None:
            self._by_task.setdefault(task_id, set()).add(waker)
        return waker

    def close(self, waker: Waker) -> None:
        """Forget a stream that ended."""
        self._all.discard(waker)
        held = self._by_user.get(waker.user_id)
        if held is not None:
            held.discard(waker)
            if not held:
                del self._by_user[waker.user_id]
        watching = self._by_task.get(waker.task_id) if waker.task_id is not None else None
        if watching is not None and waker.task_id is not None:
            watching.discard(waker)
            if not watching:
                del self._by_task[waker.task_id]

    def wake_task(self, task_id: uuid.UUID, **due: bool) -> None:
        """Wake every stream of a task with what is due."""
        for waker in self._by_task.get(task_id, ()):
            waker.ring(**due)

    def wake_user(self, user_id: str, *, user_streams_only: bool, **due: bool) -> None:
        """Wake a user's streams with what is due (only their user streams, if asked)."""
        for waker in self._by_user.get(user_id, ()):
            if not user_streams_only or waker.task_id is None:
                waker.ring(**due)

    def wake_user_on_task(self, user_id: str, task_id: uuid.UUID, **due: bool) -> None:
        """Wake one user's streams of one task with what is due."""
        for waker in self._by_user.get(user_id, ()):
            if waker.task_id == task_id:
                waker.ring(**due)

    def wake_all(self) -> None:
        """Wake every stream to read everything once (after notices may have been lost)."""
        for waker in self._all:
            waker.ring(events=True, ticks=True, turns=True, access=True)

    def stop(self) -> None:
        """End every stream now and every stream opened from now on (the process stops)."""
        self._stopping = True
        for waker in self._all:
            waker.closing = True
            waker.rung.set()

    def held_by(self, user_id: str) -> int:
        """How many streams the user holds on this process."""
        return len(self._by_user.get(user_id, ()))


def dispatch(registry: StreamRegistry, channel: str, payload: str) -> bool:
    """Wake the streams one notice names.

    Args:
        registry: The process's streams.
        channel: The channel the notice came on.
        payload: Its JSON text (ids only).

    Returns:
        Whether the notice asks the workers to look at the queue (a run was
        queued or ended).
    """
    try:
        data: Any = json.loads(payload)
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    task_id = _uuid(data.get("task_id"))
    user_id = data.get("user_id")
    if channel == ACCESS_CHANNEL:
        if task_id is not None:
            registry.wake_task(task_id, access=True)
        if isinstance(user_id, str):
            registry.wake_user(user_id, user_streams_only=False, access=True)
        return False
    if "turn" in data:
        # A Task Agent reply grew: only its caller's streams of that task read it.
        if task_id is not None and isinstance(user_id, str):
            registry.wake_user_on_task(user_id, task_id, turns=True)
        return False
    if isinstance(data.get("tick"), list):
        for pair in data["tick"]:
            ticked = _uuid(pair[0]) if isinstance(pair, list) and pair else None
            if ticked is not None:
                registry.wake_task(ticked, ticks=True)
        return False
    if task_id is not None:
        registry.wake_task(task_id, events=True)
    if isinstance(user_id, str):
        registry.wake_user(user_id, user_streams_only=True, events=True)
    return data.get("wake") is True


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def conninfo(database_url: str) -> str:
    """The plain Postgres address of a SQLAlchemy database URL (for psycopg)."""
    return make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)


async def listen(
    registry: StreamRegistry,
    database_url: str,
    *,
    on_run_status: Callable[[], None],
    ping_seconds: float = PING_SECONDS,
) -> None:
    """Listen for notices for as long as the process runs (cancel the task to stop).

    Args:
        registry: The streams to wake.
        database_url: The database (SQLAlchemy form).
        on_run_status: Called for each notice of a run queued or ended; wakes
            this process's worker loop, as a run may wait in the queue.
        ping_seconds: Seconds between pings.
    """
    address = conninfo(database_url)
    while True:
        conn: psycopg.AsyncConnection[Any] | None = None
        try:
            conn = await psycopg.AsyncConnection.connect(
                address, autocommit=True, connect_timeout=10
            )
            await conn.execute(f"LISTEN {events.NOTIFY_CHANNEL}")
            await conn.execute(f"LISTEN {ACCESS_CHANNEL}")
            log.info("api.listener_connected")
            registry.wake_all()
            while True:
                async for notice in conn.notifies(timeout=ping_seconds):
                    if dispatch(registry, notice.channel, notice.payload):
                        on_run_status()
                if not await _ping(conn):
                    log.warning("api.listener_ping_timed_out")
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - any failure means connect again
            log.warning("api.listener_lost", error=type(exc).__name__)
        finally:
            if conn is not None:
                _drop(conn)
        await asyncio.sleep(RETRY_SECONDS)


async def _ping(conn: psycopg.AsyncConnection[Any]) -> bool:
    """Ask the database a trivial question with a time limit of its own.

    A frozen database gives no error, and cancelling a query waits on the
    database, so the ping is left behind (not awaited) when it times out.
    """
    ping = asyncio.ensure_future(conn.execute("SELECT 1"))
    done, _ = await asyncio.wait({ping}, timeout=PING_TIMEOUT_SECONDS)
    if not done:
        ping.cancel()
        return False
    ping.result()
    return True


def _drop(conn: psycopg.AsyncConnection[Any]) -> None:
    """Close the connection's socket without waiting on the database."""
    with suppress(Exception):
        conn.pgconn.finish()


def _put_back(signum: signal.Signals, handler: Callable[[int, Any], Any]) -> None:
    signal.signal(signum, handler)


def chain_stop_signal(on_stop: Callable[[], None]) -> Callable[[], None]:
    """Call ``on_stop`` when the stop signal arrives, then the server's own handler.

    The server (uvicorn) waits for every open response before it runs the
    application's shutdown code, and a stream never ends by itself. So a
    handler placed in front of the server's own ends the streams first. Placed
    only when the server has a handler of its own (not in tests).

    Args:
        on_stop: Called on the event loop when ``SIGTERM`` or ``SIGINT`` arrives.

    Returns:
        A function that puts the server's handlers back.
    """
    loop = asyncio.get_running_loop()
    restore: list[Callable[[], None]] = []
    for signum in (signal.SIGTERM, signal.SIGINT):
        previous = signal.getsignal(signum)
        if not callable(previous) or previous is signal.default_int_handler:
            continue

        def handler(
            number: int, frame: Any, previous: Callable[[int, Any], Any] = previous
        ) -> None:
            loop.call_soon_threadsafe(on_stop)
            previous(number, frame)

        try:
            signal.signal(signum, handler)
        except ValueError:  # not the main thread
            continue
        restore.append(partial(_put_back, signum, previous))

    def put_back() -> None:
        for each in restore:
            with suppress(ValueError):
                each()

    return put_back
