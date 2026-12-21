# worker-no-tasks

## What this alarm means

The worker service has had no running process for 10 minutes. Workers take runs from the
queue of runs and do them, so no run moves. Users see their runs wait. This alarm exists
only when the workers run as their own service (`worker_mode: service` in
`infra/pa_config.json`). While the workers run inside the API (Application Programming
Interface, our web server), `api-no-tasks` covers them.

**A full-stop deploy sets this alarm off.** That deploy stops every process on purpose
and turns on "no claims" (no worker takes a new run) until the new release starts. Check
for a deploy first.

## Which on-call question it answers

"Are users' runs starting, progressing and finishing? If not, which step do they stop at?"

## Act now or this week

Act now, unless a deploy is running.

## First thing to check

The service's counts and its last events in ECS (Elastic Container Service, the Amazon Web
Services (AWS) service that runs our containers):

```bash
aws ecs describe-services --cluster policy-atlas-v3-cluster \
  --services policy-atlas-v3-worker-service \
  --query 'services[0].[runningCount,desiredCount,events[0:5].message]' \
  --profile pa-prod --region eu-west-2
```

If processes start and die, list the stopped ones and read their reason, as on the
`api-no-tasks` page, with `--service-name policy-atlas-v3-worker-service`.

## Likely causes and what to do

1. **A full-stop deploy is running.** Check the deploy workflow in GitHub Actions. Wait
   for it to end. Nothing to do.
2. **A deploy failed half-way** and left the range at 0. See `deploy-failed` and
   `infra/DEPLOYMENT.md`, "Recovery from a failed deploy". Putting the range back changes
   production: the owner decides.
3. **The worker fails its health check.** A worker is healthy while its heartbeat (a row
   it renews every few seconds in the database) is fresh. A worker that cannot reach the
   database fails the check. See the log stream `PolicyAtlasWorker` in
   `/policy_atlas_v3/application`, and `db-connections`.
4. **A bug at start.** The stopped reason names the error. Fix and deploy; the owner
   decides.

Runs that a dead worker held are not lost: once a new worker runs, it continues each run
from its last finished step (at most 3 times for one run).

## Who to ask

The DevOps engineer. AWS Support when ECS cannot start a process.

## Related alarms

`deploy-failed`, `api-no-tasks`, `runs-waiting`, `queue-wait-p95`.
