# db-writer-surplus-credits

## What this alarm means

In the last hour, AWS (Amazon Web Services) billed the database writer
`policy-atlas-v3-db-writer` for surplus CPU (Central Processing Unit, processor) credits.
The writer is a burstable class (`db.t3` on staging, `db.t4g` on production). It earns
credits while quiet and spends them to run above its base speed. Aurora runs these classes
in "Unlimited" mode: when the credits run out the writer is **not** slowed down; it keeps
its speed and AWS charges for the extra processor time. So this alarm is about cost, not
speed. Users do not feel it.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week.

## First thing to check

The alarm's own graph (CloudWatch, then Alarms, then
`policy-atlas-v3-db-writer-surplus-credits`), set to 1 week. One busy hour costs little;
charges every day mean the writer runs above its base speed most of the time. Compare with
the dashboard `policy-atlas-v3`, widget "Database connections and processor".

## Likely causes and what to do

1. **A long busy spell** (many runs, or many documents read at once). It passes. Note it.
2. **Steady load above the base speed.** The charges repeat every day. A larger class
   (`writer_instance_size` in `infra/db_config.json`) can cost less than the surplus
   credits and has more processor: see `db-cpu` and `infra/DEPLOYMENT.md`, "When to scale
   what". The change restarts the writer for a few minutes: the owner decides.

## Who to ask

The DevOps engineer.

## Related alarms

`db-cpu`.
