# runs-waiting

## What this alarm means

More than 20 runs waited in the queue of runs at one moment in the last 15 minutes. The
figure is `RunsWaiting`, which the app publishes. Users see their run as "waiting" and it
does not start.

## Which on-call question it answers

"How long does a run wait before it starts, and before its first event?"

## Act now or this week

Act now. Look within the hour.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards), widget "Runs waiting, and
runs per live worker", and the widget "Weighted tokens today (UTC)" (UTC is Coordinated Universal Time). Then how many
processes run (ECS, Elastic Container Service, the Amazon Web Services service that runs our
containers):

```bash
aws ecs describe-services --cluster policy-atlas-v3-cluster \
  --services policy-atlas-v3-api-service policy-atlas-v3-worker-service \
  --query 'services[].[serviceName,runningCount,desiredCount]' \
  --profile pa-prod --region eu-west-2
```

## Likely causes and what to do

1. **The token guard holds new runs.** Above 85% of the daily token cap, new runs wait;
   runs in progress finish. "Weighted tokens today" is above the "new runs wait" line.
   See `token-day-share`. The runs start after midnight UTC.
2. **Every worker is full.** "Runs per live worker" is at the worker cap and the worker
   count is at its largest. Autoscaling cannot add more. A larger count is a config change
   and a deploy: the owner decides.
3. **No worker runs.** The running count is 0. See `worker-no-tasks` and `api-no-tasks`.
4. **"No claims" is still on after a failed full-stop deploy.** During a full-stop deploy,
   no worker takes a new run. If the deploy failed, the switch can stay on. See
   `infra/DEPLOYMENT.md`, "Recovery from a failed deploy": clearing it changes
   production, so the owner decides.
5. **A burst of use.** Many users started runs at once. The queue empties on its own;
   watch it fall.

## Who to ask

The DevOps engineer for worker counts and deploys.

## Related alarms

`queue-wait-p95`, `token-day-share`, `worker-no-tasks`, `api-no-tasks`, `deploy-failed`.
