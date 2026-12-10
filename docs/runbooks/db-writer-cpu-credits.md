# db-writer-cpu-credits

## What this alarm means

The database writer `policy-atlas-v3-db-writer` has fewer than 50 CPU (Central Processing
Unit, processor) credits left. The writer is a burstable size: it earns credits while
quiet and spends them to run above its base speed. At zero the writer has used its
processor credits. What follows (slower queries, or a charge from AWS, Amazon Web
Services, for the extra processor time) depends on the instance's credit mode, which this
runbook does not state. Users do not feel it yet.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week.

## First thing to check

The alarm's own graph: CloudWatch, then Alarms, then
`policy-atlas-v3-db-writer-cpu-credits`. Set the graph to 1 week. A slow fall over days
means steady load; a sharp drop means one busy spell. Compare the time with the dashboard
`policy-atlas-v3`, widgets "Database connections and processor" and "Ingest queue".

## Likely causes and what to do

1. **A long busy spell.** Many runs, or many documents read at once by the ingest
   function (up to 20 copies at once). The credits come back in quiet hours. Watch for a
   day.
2. **Steady load above the base speed.** The balance never recovers. A larger or
   non-burstable `writer_instance_size` in `infra/db_config.json` restarts the writer for
   a few minutes and costs money: the owner decides.

## Who to ask

The DevOps engineer.

## Related alarms

`db-cpu`, `ingest-queue-age`.
