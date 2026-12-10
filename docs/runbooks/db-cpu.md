# db-cpu

## What this alarm means

The database writer `policy-atlas-v3-db-writer` used more than 80% of its processor (CPU,
Central Processing Unit) on average for 15 minutes. Queries queue behind each other.
Users may see slow pages and slow runs. The writer is a burstable size: a long busy spell
also uses up its CPU credits (see `db-writer-cpu-credits`).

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

1. **Many runs at once.** Processor load follows the run count. If it passes with the
   load, note the time and run count for the load test.
2. **Many documents read at once.** The ingest function writes passages for each
   document. See the "Ingest queue" widget.
3. **Lock waits.** Many "still waiting" lines on one table. Tell the DevOps engineer; a
   query may need a fix.
4. **The writer is too small.** It stays busy on quiet days too. A larger
   `writer_instance_size` in `infra/db_config.json` restarts the writer for a few
   minutes and costs money: the owner decides.

## Who to ask

The DevOps engineer.

## Related alarms

`db-writer-cpu-credits`, `db-connections`, `db-free-memory`, `first-event-p95`.
