---
type: Invariant
title: An event's number is taken at commit, under the task's advisory lock
description: "event_log.sequence is gap-free per task and follows commit order. events.append only buffers the event on the connection; one commit listener locks the task's event numbers (a per-task advisory lock, the last lock any transaction takes), reads the task's highest number and inserts the buffered events just before COMMIT. There is no retry: two writers on one task take turns for milliseconds, not for the length of their transactions. The task event stream resumes from ?cursor=<sequence>, not from the Last-Event-ID header."
tags: [event-log, persistence, invariant, concurrency, advisory-lock, sse]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: backend/src/policy_atlas/core/events.py
    title: "module docstring; `append`, `_write`, `_flush_then_publish`, `flush`, the savepoint listeners"
  - resource: backend/src/policy_atlas/core/advisory_locks.py
    title: "lock order (the event lock is last); `EVENT_CLASS`, `event_lock`"
  - resource: backend/src/policy_atlas/core/schema.py
    title: "`uq_event_log_task_sequence`; the `(run_id, task_id)` foreign key to `runs`"
  - resource: backend/src/policy_atlas/api/routers/sse.py
    title: "`stream_events` (`cursor` query parameter); the frame's `id:` line"
  - resource: "../adr/0001-walking-skeleton-foundations.md"
    title: "ADR 0001 § 6 (order by sequence, not by time)"
---

# Rule

The `event_log` only grows: no update, no delete (enforced in application code; there is no
database trigger or `REVOKE`). Events of a task are read in `(task_id, sequence)` order, never
by `occurred_at`. The numbers of a task are 1, 2, 3, ... with no gaps, in the order the
writing transactions committed.

How a number is given (`core/events.py`):

1. **Buffered.** `append` does not write. It keeps the event in a list on the connection and
   returns its id. If the transaction rolls back, or the savepoint it was appended in rolls
   back, the event is dropped with it. An `AUTOCOMMIT` connection is refused: there is no
   commit to write at.
2. **Written at commit.** One listener on SQLAlchemy's `commit` event writes the buffer just
   before the database's `COMMIT`. For each task it first share-locks the task row and the
   run rows the events point at (`FOR KEY SHARE`, so it waits for any writer that would
   change their keys). Then it takes the task's advisory lock (a lock Postgres keeps on a
   number the code chooses, not on a row; held until the transaction ends):
   `pg_advisory_xact_lock(EVENT_CLASS, event_lock(task_id))`, tasks in key order. Then it
   reads the task's highest number and inserts the events with the next ones.
3. **Published after commit.** Log lines and metrics registered with `on_commit` run only
   after `COMMIT` succeeds. A failed flush rolls the transaction back and publishes nothing.

Why this cannot deadlock: the event lock is the last lock any transaction takes
(`core/advisory_locks.py`, lock order item 5). A transaction holding it only inserts and
commits, so it never waits for anything another transaction holds.

`read` and `read_for_run` return the connection's own buffered events too, after the stored
ones, with `sequence` `None`. `flush` writes the buffer early inside the transaction; it
refuses inside a savepoint. Nothing in `backend/src` calls it today.

# Why

A per-task number gives one fixed read-back order; `occurred_at` can tie and clocks drift.

Taking the number at commit removes the old problem of a number taken early: a writer that
appended early in a long transaction (a screening pass, an embedding pass) would have held
the number, and every other writer on that task (steering, stop, child walks) would have
waited out its slow work. Now the lock is held only from the flush to the `COMMIT`.

# Watch out

- `event_lock` uses the first 4 bytes of the task id, so two tasks can share a lock. Their
  event writes then take turns; that is safe, only slower.
- The unique constraint `uq_event_log_task_sequence` still stands behind the lock. An
  `IntegrityError` on it means something wrote an event outside `append`.
- An event of a run must belong to that run's task. The database checks it (foreign key
  `(run_id, task_id)` to `runs`), and the refusal now comes at commit, from the flush, not
  from the line that appended.
- `run_id` is nullable: task lifecycle events such as a rename have no run.
- With `EVENTS_NOTIFY=1`, the flush also sends one Postgres notice per event (task id and
  number only), in one `SELECT pg_notify(...)` statement after the inserts, inside the same
  transaction. Postgres delivers notices only when the transaction commits.

# Reading the log from a browser

The task event stream (`GET /api/v1/tasks/{id}/events`) takes its place from the `cursor`
query parameter: it sends the events numbered after it. Each frame carries the event number
as its `id:` line, but the route does not read the `Last-Event-ID` header. A client that
reconnects with the header and no `cursor` gets the whole history again. The web app's client
(`frontend/src/api/sse.ts`) puts its last number in `?cursor=` on every reconnect.
