# db-free-memory

## What this alarm means

The database writer `policy-atlas-v3-db-writer` had less than 512 MiB (mebibytes) of free
memory for 15 minutes. The writer is the one database copy that takes every write. When
memory runs out, the database uses disk as memory (swap) and every query slows. Users may
not feel it yet.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week. Act sooner if `db-swap` or `api-5xx-rate` fires too.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards), widgets "Database free
memory and swap (bytes)" and "Database connections and processor". Does free memory fall
when connections rise? Each connection holds memory. Then the writer's size:

```bash
aws rds describe-db-instances --db-instance-identifier policy-atlas-v3-db-writer \
  --query 'DBInstances[0].[DBInstanceClass,DBInstanceStatus]' \
  --profile pa-prod --region eu-west-2
```

RDS (Relational Database Service) is Amazon's managed database service.

## Likely causes and what to do

1. **Too many connections.** More processes or larger pools mean more connections. See
   `db-connections`. Smaller pools are a config change and a deploy: the owner decides.
2. **Heavy queries in a busy hour.** Many runs at once. If it passes with the load,
   note the time and the run count for the load test.
3. **The writer is too small.** It stays low on quiet days too. A larger size is
   `writer_instance_size` in `infra/db_config.json`; the change restarts the writer for a
   few minutes (`infra/DEPLOYMENT.md`, "The database writer"). It changes production and
   costs money: the owner decides.

## Who to ask

The DevOps engineer.

## Related alarms

`db-swap`, `db-connections`, `db-cpu`.
