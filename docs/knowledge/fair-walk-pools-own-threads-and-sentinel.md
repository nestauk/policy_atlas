---
type: Pitfall
title: A pool for work that blocks gives each item its own thread; a "no candidate" marker must not be a real key
description: "Python's ThreadPoolExecutor can count one idle thread twice and leave a submitted item with no thread, which is wrong for work that waits by design, so the fair walk pools start one thread per walk. The fair limiter picks the next task with a private sentinel object, because None is a real task key (calls of no task); using None for 'no candidate yet' starves that key."
tags: [runtime, threading, concurrency, walk-pool, fairness, python, pitfall]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: backend/src/policy_atlas/runtime/walk_pool.py
    title: "`WalkPool.submit` (one thread per walk)"
  - resource: backend/src/policy_atlas/core/limits.py
    title: "`FairLimiter`, `_next_task`, `_NO_TASK`"
  - resource: "https://github.com/python/cpython/blob/3.13/Lib/concurrent/futures/thread.py"
    title: "`_worker` releases `_idle_semaphore` on an empty queue; `_adjust_thread_count` skips a new thread when it can take it"
---

# Rule

- **Work that blocks by design does not go on a `ThreadPoolExecutor`.** A walk submitted to a
  fair pool (`runtime/walk_pool.py`) first waits for its task's turn (`FairLimiter.slot`), so
  it can sit for a long time on purpose. `WalkPool.submit` starts one thread per walk instead
  of using a thread pool.
- **A "no candidate yet" marker is a private object, never `None`.** `FairLimiter` keys its
  queues by task id, and `None` is a real key: calls made outside any task. `_next_task`
  starts from `_NO_TASK = object()`. Starting from `None` makes "the best so far is the
  no-task queue" look like "nothing found yet", so any other waiting task replaces it: the
  no-task calls are passed over, however few places they hold, for as long as another task
  has calls waiting.

# Why

In CPython 3.13 (`concurrent/futures/thread.py`), a pool thread that finds the queue empty
adds one to an "idle" counter (`_idle_semaphore`) and then waits on the queue. `submit` puts
the item on the queue and starts a new thread only if it cannot take one off that counter.
The order can go wrong: thread A finds the queue empty; before A adds its count, a submit
finds the counter at zero and starts thread B; A then adds its count and takes the new item;
B finds the queue empty and adds a count too. The counter now says two idle threads where
there is one. A later submit takes a stale count, starts no thread, and its item waits until
some running item ends. For short items that costs a little time. For items that wait for
each other, or for a place only another waiting item would free, it can wait for ever, and it
sits outside the fair queue, where fairness cannot reach it.

# Watch out

- One thread per waiting walk is not bounded. A waiting walk holds no database connection and
  no model call, but if waiting walks ever reach the thousands, the threads need a bound.
- The worker's own run pool (`runtime/worker.py`, `Worker._executor`) is still a
  `ThreadPoolExecutor` with `max_workers` equal to the worker's cap. The same miscount applies
  there: a claimed run can wait for a thread until another run of that worker ends. Runs do
  not wait on each other, so it is a delay, not a hang.
