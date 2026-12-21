# db-cpu

## What this alarm means

The database writer `policy-atlas-v3-db-writer` used more than 80% of its processor (CPU,
Central Processing Unit) on average for 15 minutes. Queries queue behind each other.
Users may see slow pages and slow runs. The load test reached this line at 30 runs at once
on production's writer (`db.t4g.large`, 89% to 95%): the writer is the first limit when
the deployment runs full.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week. Act sooner if `api-5xx-rate` or `first-event-p95` fires too.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards): does "Database connections
and processor" rise with "Runs waiting, and runs per live worker" or with the "Ingest
queue"? Then read the database's own log for slow lock waits (it logs every lock wait over
1 second):

```bash
aws logs tail /aws/rds/cluster/policy-atlas-v3-db-cluster/postgresql --since 1h \
  --filter-pattern '"still waiting"' --profile pa-prod --region eu-west-2
```

## Likely causes and what to do

1. **Many runs at once.** Processor load follows the run count. If it fires only in the
   busiest hours, plan the larger class below before raising the run ceiling.
2. **Many documents read at once.** The ingest function writes passages for each
   document. See the "Ingest queue" widget.
3. **Lock waits.** Many "still waiting" lines on one table. Tell the DevOps engineer; a
   query may need a fix.
4. **The writer is too small.** It fires in busy hours every week. Move to a larger
   class: `writer_instance_size` in `infra/db_config.json`, one value (for example
   `t4g.large` to `r7g.large`, 2 processors that are not burstable and 16 GiB; then
   `r7g.xlarge`, 4 processors and 32 GiB), with `writer_max_connections` beside it set
   to the new class's limit. The deploy restarts the writer for a few minutes and costs
   money: the owner decides.

## Who to ask

The DevOps engineer.

## Related alarms

`at-worker-limit`, `db-writer-surplus-credits`, `db-connections`, `db-free-memory`,
`first-event-p95`.
