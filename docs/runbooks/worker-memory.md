# worker-memory

## What this alarm means

One worker process used more than 80% of its memory for 15 minutes. A worker has 8 GiB
and walks up to 5 runs at once. Each run holds its documents and model answers in
memory, so memory grows with the runs it holds. If a worker reaches 100%, the system
kills it (see `container-out-of-memory`) and its runs start again from their last
finished step on another worker. Users do not feel it yet.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week. Act now if `container-out-of-memory` fires too.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards): "Service memory (%)" next
to "Runs waiting, and runs per live worker". Does memory climb with the runs each worker
holds, or does it climb while the run count stays flat?

## Likely causes and what to do

1. **Heavy runs.** In the load test a worker with 5 runs used about 60% of its memory
   (4,748 of 7,936 MiB). Runs over many documents use more. If it passes with the load,
   note the time and the runs held.
2. **The memory per run has grown** (for example after a change to the report-writing
   step). It stays high on ordinary days. Lower `backend.run_executor_max` in
   `infra/pa_config.json` (fewer runs per worker; raise `worker.max_count` to keep the
   same run ceiling), or give the worker more memory (`worker.memory_limit_mib`). Both
   are a config change and a deploy: the owner decides.
3. **Memory that never comes back** (it climbs over hours, even when idle). That is a
   leak: tell the DevOps engineer.

## Who to ask

The DevOps engineer.

## Related alarms

`container-out-of-memory`, `api-memory`, `at-worker-limit`.
