"""What a stream shows of a ``TickHub``, read the way the product reads it.

The hub's changed state goes to the tick store (:meth:`TickHub.take_changes`, as
the tick writer takes it); a stream reads the store's rows through a
:class:`~policy_atlas.core.tick_store.TickReader`. Here the store is a dict
instead of the ``live_tick`` table, so hub tests need no database.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from policy_atlas.core.liveness import HubMessage, TickHub
from policy_atlas.core.tick_store import StoredTick, TickReader

_START = datetime(2026, 1, 1, tzinfo=UTC)


class Store:
    """The tick store as one tick writer fills it from ``hub``."""

    def __init__(self, hub: TickHub) -> None:
        self.hub = hub
        self.rows: dict[tuple[uuid.UUID, str, str], StoredTick] = {}
        self._task_of: dict[uuid.UUID, uuid.UUID] = {}
        self._writes = 0

    def pull(self) -> None:
        """Copy what changed in the hub, as one pass of the tick writer does."""
        states, ended = self.hub.take_changes()
        for state in states:
            self._task_of[state.run_id] = state.task_id
            kept = {(state.run_id, kind, key) for kind, key in state.rows}
            for stored in [k for k in self.rows if k[0] == state.run_id and k not in kept]:
                del self.rows[stored]
            for (kind, key), payload in state.rows.items():
                old = self.rows.get((state.run_id, kind, key))
                if old is None or old.payload != payload:
                    self._writes += 1
                    self.rows[(state.run_id, kind, key)] = StoredTick(
                        capability_run_id=state.run_id,
                        kind=kind,
                        key=key,
                        payload=payload,
                        updated_at=_START + timedelta(seconds=self._writes),
                    )
        for gone in [k for k in self.rows if k[0] in ended]:
            del self.rows[gone]

    def stream(self, task_id: uuid.UUID | None = None) -> Stream:
        """A stream that connects now, of one task or (``None``) of every task."""
        return Stream(self, task_id)

    def snapshot(self, task_id: uuid.UUID | None = None) -> list[HubMessage]:
        """What a stream connecting now is sent first."""
        return self.stream(task_id).read()

    def of_task(self, task_id: uuid.UUID | None) -> list[StoredTick]:
        """The stored rows of one task, or every row."""
        return [
            row
            for (run_id, _kind, _key), row in self.rows.items()
            if task_id is None or self._task_of.get(run_id) == task_id
        ]


class Stream:
    """One stream's reads of the store."""

    def __init__(self, store: Store, task_id: uuid.UUID | None = None) -> None:
        self._store = store
        self._task_id = task_id
        self._reader = TickReader(clock=lambda: _START)

    def read(self) -> list[HubMessage]:
        """Let the writer pass once, then return what this stream sends."""
        self._store.pull()
        return self._reader.messages(self._store.of_task(self._task_id))
