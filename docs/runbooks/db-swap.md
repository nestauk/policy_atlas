# db-swap

## What this alarm means

The database writer `policy-atlas-v3-db-writer` used more than 256 MiB (mebibytes) of
swap for 15 minutes. Swap is disk space the database uses when its memory is full. Disk is
far slower than memory, so queries slow down. Users may see slow pages and slow runs.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week. Act sooner if `api-5xx-rate` or `first-event-p95` fires too.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards), widget "Database free
memory and swap (bytes)". Swap that grows while free memory is low means the writer is
short of memory. Swap that stays flat after a busy hour may be old: the database does not
always give swap back.

## Likely causes and what to do

1. **The writer is short of memory.** Follow the `db-free-memory` page.
2. **Old swap from a past busy hour.** Free memory is fine now. Watch for a day. A restart
   clears it but stops the database for a few minutes: the owner decides.

## Who to ask

The DevOps engineer.

## Related alarms

`db-free-memory`, `db-connections`, `db-cpu`.
