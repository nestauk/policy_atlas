# scheduled-function-errors

## What this alarm means

The scheduled function `policy-atlas-v3-scheduled` failed 3 or more times in 15 minutes.
It is an AWS (Amazon Web Services) Lambda function, a small program that AWS starts on a
timer. Every 5 minutes it adds up today's AI (artificial intelligence) model tokens and
saves the figure that the token guard reads. Once a night it removes old stored document
texts. Three errors in 15 minutes mean every token count failed. Users feel nothing yet;
after 20 minutes the figure is old and the guard lets every run through (see
`token-day-stale`).

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week. Look the same day: while it fails, nothing stops runs near the daily cap.

## First thing to check

The function's log for the last 30 minutes:

```bash
aws logs tail /policy_atlas_v3/scheduled --since 30m \
  --profile pa-prod --region eu-west-2
```

## Likely causes and what to do

1. **It cannot reach the database.** The error names a connection or a timeout. See
   `db-connections`, and check the writer is up (`db-cpu` page, `describe-db-instances`).
2. **It cannot read the token metrics.** The error names CloudWatch or a permission. A
   permission change is an infrastructure change: the owner decides.
3. **A bug in a new release.** The errors started after a deploy. Fix and deploy; the
   owner decides.

To test a fix, run the job once by hand (this writes the day's figure, which is safe):
`infra/DEPLOYMENT.md`, "The scheduled function".

## Who to ask

The DevOps engineer.

## Related alarms

`token-day-stale`, `token-day-share`, `db-connections`.
