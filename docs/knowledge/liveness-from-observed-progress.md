---
type: Convention
title: "\"Is it still running?\" on a page comes from observed progress, not from the start time"
description: "A page that decides a background job has stopped by measuring from created_at calls a long job stopped while it is still running. Measure from the last time the counts changed (or the job started or was retried), and read once more before declaring a job opened late as stopped."
tags: [frontend, polling, ops, background-work]
generated:
  by: claude-opus/5.5
  at: 2026-12-01
sources:
  - resource: frontend/src/ops/views/AnnouncementView.tsx
    title: "`since`, `live`, the `seen` state"
  - resource: frontend/src/ops/views/AnnouncementView.test.tsx
    title: the three tests on staying live and on the stopped state
---

# Rule

The result page of an announcement reads the counts every 3 seconds while people wait. It
must also say when the sender has stopped, so the operator can continue the send.

- **Do not measure from the start.** A window of two minutes from `created_at` calls a send
  to a long list "stopped" while it still runs (the sender is rate-limited, so a list of a few
  thousand people takes longer than that).
- **Measure from the latest sign of progress:** the later of the creation time, the page's
  own retry and the moment the counts last changed. The send counts as stopped only after
  two minutes (`LIVE_MS`) without change.
- **A page opened late reads once more** before it shows the stopped state, so one old
  read alone never decides it.

# Evidence

- `frontend/src/ops/views/AnnouncementView.tsx`: `since(data)` takes the maximum of
  `created_at`, `retriedAt` and `seen.movedAt`; `live` also waits for `seen.checked`.
- `frontend/src/ops/views/AnnouncementView.test.tsx`: "stays live past two minutes while the
  counts keep changing", "says the send stopped once the counts stayed the same for two
  minutes", "shows no stopped state for a send opened late until a second read finds it
  still".
