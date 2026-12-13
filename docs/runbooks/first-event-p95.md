# first-event-p95

## What this alarm means

Runs took more than 180 seconds to show their first progress, for two 15-minute periods
in a row. The figure is the 95th percentile of `TimeToFirstEventSeconds`: 95 runs in 100
were faster than this. Users see a run that seems stuck at the start.

## Which on-call question it answers

"How long does a run wait before it starts, and before its first event?"

## Act now or this week

Act now. Look within the hour.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards): compare "Time to first
event (seconds)" with "Queue wait (seconds)". If both are high, the wait is in the queue:
go to `queue-wait-p95`. If only the first event is slow, a run starts but its first step
is slow. Then read the warnings and errors of the last 30 minutes:

```bash
aws logs tail /policy_atlas_v3/application --since 30m \
  --filter-pattern '{ $.level = "error" || $.level = "warning" }' \
  --profile pa-prod --region eu-west-2
```

## Likely causes and what to do

1. **A provider is slow or throttles us.** Lines name Bedrock (Amazon's artificial
   intelligence model service), OpenAlex or Overton, with retries or throttles. Check the
   provider's status page. Nothing to change on our side; the app waits and retries.
2. **Runs waited in the queue first.** See `queue-wait-p95`.
3. **The database is slow.** See `db-cpu` and `db-connections`.
4. **The worker processes are busy.** Dashboard widget "Service processor (%)" near 100%.
   More processor or more workers is a config change and a deploy: the owner decides.

## Who to ask

AWS (Amazon Web Services) Support for Bedrock throttling or quotas. The provider's status page for OpenAlex or
Overton. The DevOps engineer for the services.

## Related alarms

`queue-wait-p95`, `runs-waiting`, `runs-failed-rate`, `db-cpu`.
