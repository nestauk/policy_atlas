# token-day-stale

## What this alarm means

The day's token figure is more than 1,200 seconds (20 minutes) old, or no figure has
arrived for 5 minutes (the alarm counts no data as stale). The scheduled function
`policy-atlas-v3-scheduled` should refresh it every 5 minutes. The figure is
`TokenDayAgeSeconds`. While the figure is old, the token guard opens: it lets every new
run through, even near the daily token cap. Users feel nothing now; if the day then
reaches the cap, runs in progress fail half-way.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week. Look the same day on a busy day.

## First thing to check

Did the scheduled function run, and what did it say?

```bash
aws logs tail /policy_atlas_v3/scheduled --since 30m \
  --profile pa-prod --region eu-west-2
```

No lines at all: the timer did not start it. Error lines: see `scheduled-function-errors`.

## Likely causes and what to do

1. **The function fails.** Follow `scheduled-function-errors`.
2. **The timer does not start it.** EventBridge Scheduler (the AWS, Amazon Web Services,
   timer service) calls it every 5 minutes and never retries. Check that the schedules
   exist:
   `aws scheduler list-schedules --profile pa-prod --region eu-west-2`. A missing or
   turned-off schedule needs a deploy: the owner decides.
3. **The database refused the save.** See `db-connections`.

To refresh the figure once by hand (safe: it only writes the day's count), see
`infra/DEPLOYMENT.md`, "The scheduled function".

## Who to ask

The DevOps engineer.

## Related alarms

`scheduled-function-errors`, `token-day-share`.
