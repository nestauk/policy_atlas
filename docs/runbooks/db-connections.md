# db-connections

## What this alarm means

The database writer `policy-atlas-v3-db-writer` held more than 70% of its connection limit
for 15 minutes (`max_connections`: about 400 on staging's `db.t3.medium`, 839 on
production's `db.t4g.large`; the line is 280 and 587). Each process (API, the web server; workers; ops pages, the two functions, and the analytics tool
on staging) opens its own connections. Near the writer's limit, new connections are
refused and requests fail. At the largest counts the pools add up to well under the line
(`infra/DEPLOYMENT.md`, "The run ceiling and more than one worker"), so a firing alarm
usually means a connection held outside the pools. Users may not feel it yet.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week. Act now if `api-5xx-rate` fires too.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards): compare "Database
connections and processor" with "Running tasks, by service". Did connections rise when
processes were added? Then, to see who holds them, open the database tunnel
(`infra/DEPLOYMENT.md`, section 6) and run this read-only query:

```sql
SELECT application_name, usename, state, count(*)
FROM pg_stat_activity GROUP BY 1, 2, 3 ORDER BY 4 DESC;
```

`idle in transaction` rows hold a connection without doing work.

## Likely causes and what to do

1. **More processes than usual.** Autoscaling added API processes or workers; each brings
   its pool. This is expected in a busy hour. Smaller pools or a lower largest count is a
   config change and a deploy: the owner decides.
2. **A deploy runs two releases side by side.** During a rolling deploy, old and new
   processes both hold connections. It passes when the old processes stop.
3. **The ingest function runs many copies.** Up to 20 copies at once, each with a
   connection. See the "Functions" and "Ingest queue" widgets.
4. **A process holds connections it does not use** (`idle in transaction`). Note the
   `application_name` and tell the DevOps engineer; it is a bug to fix.

## Who to ask

The DevOps engineer.

## Related alarms

`db-free-memory`, `db-cpu`, `api-5xx-rate`.
