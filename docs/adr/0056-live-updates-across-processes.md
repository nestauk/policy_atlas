# ADR 0056 — Live updates across processes: notices, a tick store, stream access and jobs

- **Status:** Accepted — 2026-12-09 (owner, task 074 plan gate).
- **Date:** 2026-12-09
- **Task:** [074-scaling-robustness](../tasks/074-scaling-robustness/contract.md) (contract draft 3 with the plan's
  amendments, and [plan](../tasks/074-scaling-robustness/plan.md) draft 3, both approved on 2026-12-09)
- **Builds on and amends:** [ADR 0024](0024-web-app-architecture.md) (the event stream) ·
  [ADR 0039](0039-options-scoping-longlist-option-searches-and-option-records.md) decision 5
  (child walks in the stream) · [ADR 0047](0047-waf-on-the-load-balancer-and-waitlist-captcha.md)
  (the firewall's rate rule).
- **Sister records of the same task:** ADRs 0054 (runs in a worker service), 0055 (deploys and
  scaling), 0056 (live updates across processes), 0057 (limits, retries and model quotas),
  0058 (alarms, metrics, tracing and environments).

Acronyms: ADR is an architecture decision record. API is the web server that answers the
browser. A walk is one execution of a chain of steps; a run is a walk that a user started; a
child walk is started by another walk and joined later.

## Context

- Each open event stream reads the database every 0.4 seconds, and up to about 10 times a
  second while a report section streams. Cost grows with open tabs, not with change.
- Live progress ticks (streamed report text, sources read, a sketch) live in the memory of the
  process that runs the walk. With runs in workers (ADR 0054) they have no path to the browser.
- The browser has 22 timers that poll for data the stream already announces. One user who
  watches a run sends 100 to 455 requests in 5 minutes (read from code). Thirty such users
  behind one office address pass the firewall's 6,000.
- Some routes wait for a model inside the request, for minutes.

## Decisions

1. **The database tells the API of new events.** An event's own transaction sends a notice
   with ids only. Each API process holds one connection that listens. A stream reads the event
   table on a notice, and on a slow timer as a net.
2. **Ticks go through a short-lived store.** A worker writes its changed ticks in one batch
   every half second and sends one notice. The store keeps what a late browser needs and drops
   a run's ticks when it ends. A lost tick loses nothing durable.
3. **A stream checks access before every frame,** from a verdict it keeps in memory and
   renews when an "access changed" notice names its task or user, and on the slow timer. Two
   database triggers send that notice, so every writer is covered.
4. **The stream is the one signal in the browser.** A timer runs only while the stream is not
   connected; a hidden tab sends no timed request; a stage refetches only the data it changes.
5. **A stream for each user** carries the status changes of the runs of the tasks they own. It
   replaces the polls for finish alerts and task lists.
6. **Routes that waited on a model answer at once.** The job is stored first; its result or
   failure arrives as a frame. One result is for the caller alone (a check-in compile): its
   frame carries ids, and an owner-only request returns it.
7. **Versions.** At most two releases run side by side, so a shape may gain a field or a value
   in a release and the release before must ignore what it does not know. The client shows an
   unknown run status as "in progress" and reloads when it sees a newer release.
8. **A firewall block answers 429** with a time to wait, in a form the browser can read.

## Consequences

- An idle open tab costs one waiting connection and no database work.
- A removed user stops receiving frames within about 2 seconds, and within the slow timer if
  a notice is lost.
- New frame types exist; old tabs ignore them. Only the new run status needed the first
  deploy's care (ADR 0055).
- Jobs run in the API process; a job that a stopping process cannot finish is reported as
  failed, and the user tries again.

## Rollback

A setting turns notices off; streams then read the table on a short timer, as before.

## Alternatives considered

- **WebSockets.** Two-way messages are not needed; the current stream type reconnects by
  itself and passes the load balancer.
- **A managed service that holds the connections.** A new service, cost and sign-in path; not
  needed below some thousands of open tabs.
- **Tick content inside the notice.** Some ticks are far over the database's size limit for a
  notice.
- **Send the access notice from application code.** It can miss a writer; triggers cannot.

## Amendment, 2026-12-10: as built

Recorded at the end of the build, from [the build record](../tasks/074-scaling-robustness/verification.md) (flagged deviations and the
owner's rulings). The decisions above stand except where a point below says otherwise.

- **Notices (decision 1)** are sent as one statement for each commit, after the events of
  that commit are inserted: an event's number is taken when its transaction commits, so the
  notices of a transaction go out together there. Measured before that change (laptop
  figures): a notice as its own statement for each event added about 40% to a small
  transaction; inside the insert about 5% for one writer and 14% for eight, because Postgres
  takes one database-wide lock for notices at commit. The shape as built (one statement for
  each commit) has no figure yet; the load test measures it, and the owner decides on those
  numbers. The
  listener's ping has its own time limit and drops the connection when it passes; after every
  reconnect each stream reads the table once, because notices sent in the gap are lost.
  Notices are a setting that is off in both environments until turned on; streams then read
  on the short timer and check access at each read.
- **Ticks (decision 2)** reach a browser every half second (the store's write period), not
  every tenth of a second as before. A crashed worker's tick rows stay until its run ends;
  the reader hides them.
- **Access (decision 3)** holds as written; a removed user's worst case is the slow timer
  when a notice is lost.
- **The user stream (decision 5)** sends its own frame shape (ids, the capability and the
  status, no sequence number), outside the task stream's frame list. A user may hold ten
  streams on one API process; one more answers 429.
- **Routes that waited on a model (decision 6)**: the Task Agent turn, the free-text check-in
  compile, the Theory of change review, adding an option, the Theory of change upload and the
  plan edit. The plan edit answers 202 only when it needs a model call (it adds or rewords
  options); any other edit answers with the plan, as before (owner ruling), so that a plain
  edit does not wait for a frame. Jobs run on a pool of 16 threads in each API process. A job
  whose process stopped is failed with the code `lost` by a sweep that every API process
  runs. The Task Agent turn lock is keyed by the task and held in the database. The reply
  text so far is kept on the turn's pending row and sent, whole, to the caller only. If a
  process dies between ending a turn's row and writing its end event, no frame is sent; the
  browser's own timer covers it.
- **Streamed section text** gains two fields, a restart counter and a character offset
  (owner ruling), so that text is never shown twice after a reconnect now that ticks come
  from the database. The release before ignores them.
- **The firewall's 429 (decision 8)** uses the existing error envelope with the code
  `rate_limited` and `Retry-After: 300`.
