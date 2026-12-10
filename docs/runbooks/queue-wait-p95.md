# queue-wait-p95

## What this alarm means

Runs waited more than 600 seconds (10 minutes) in the queue of runs before a worker took
them, for two 15-minute periods in a row. The figure is the 95th percentile of
`QueueWaitSeconds`: 95 runs in 100 waited less than this. Users see their run as
"waiting" for a long time.

## Which on-call question it answers

"How long does a run wait before it starts, and before its first event?"

## Act now or this week

Act now. Look within the hour.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards), widgets "Queue wait
(seconds)" and "Runs waiting, and runs per live worker". Did the wait follow a deploy, or
does it rise with the number of runs waiting?

## Likely causes and what to do

1. **A full-stop deploy.** During a full-stop deploy no worker takes a run, and each run
   in progress is stopped and put back in the queue. When the deploy ends, those runs
   start with a long wait. The figure falls by itself within the hour. Nothing to do.
2. **The token guard holds new runs.** Above 85% of the daily token cap, new runs wait
   until the next day (UTC, Coordinated Universal Time). See `token-day-share`.
3. **Too few workers.** "Runs per live worker" sits at the worker cap. A larger worker
   count is a config change and a deploy: the owner decides.
4. **No worker runs.** See `worker-no-tasks` and `api-no-tasks`.
5. **"No claims" is still on after a failed full-stop deploy.** See `runs-waiting`.

## Who to ask

The DevOps engineer for worker counts and deploys.

## Related alarms

`runs-waiting`, `first-event-p95`, `token-day-share`, `worker-no-tasks`.
