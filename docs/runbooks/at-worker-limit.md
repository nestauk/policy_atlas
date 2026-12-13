# at-worker-limit

## What this alarm means

For 15 minutes, the workers ran at their largest count (`worker.max_count` in
`infra/pa_config.json`: 3 on staging, 6 on production) and runs still waited in the
queue. The deployment holds as many runs as it may (the run ceiling, 5 runs for each
worker) and more people want runs than that. New runs wait for a free place. This is the
signal to plan the next scaling step. (If the workers run inside the API, with
`worker_mode: in_process`, the alarm watches the one API process instead.)

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week. Act now if `queue-wait-p95` fires too.

## First thing to check

The dashboard `policy-atlas-v3`: "Running tasks, by service" (the workers' line flat at
their largest count), "Runs waiting, and runs per live worker" and "Runs running" (flat at
the run ceiling). Then check the database writer's processor in "Database connections and
processor": it decides which step comes next.

## Likely causes and what to do

1. **More demand than the ceiling.** If the writer's processor stays well under 80% in
   busy hours: raise `worker.max_count` and `backend.limits.run_ceiling` together (the
   ceiling is 5 times the largest count), then check the database connections
   (`infra/DEPLOYMENT.md`, "When to scale what"). A config change and a deploy: the owner
   decides.
2. **The database writer is the limit.** If `db-cpu` fires too or the processor is near
   80%: more workers will not help. Move the writer to a larger class first (`db-cpu`).
3. **Runs are slower than usual**, so places free up later (a slow provider). See
   `first-event-p95` and `provider-throttles`.

## Who to ask

The DevOps engineer. The owner for any change to the counts.

## Related alarms

`runs-waiting`, `queue-wait-p95`, `db-cpu`, `worker-memory`.
