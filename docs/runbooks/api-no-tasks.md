# api-no-tasks

## What this alarm means

The API (Application Programming Interface, our web server) service has had no running
process for 10 minutes. CloudWatch sees no processor samples from the service, so it
counts the missing data as the alarm. Users cannot load the app. While the workers run
inside the API (`worker_mode: in_process`), no run moves either.

**A full-stop deploy sets this alarm off.** That deploy stops every process on purpose,
waits for runs to stop (up to the drain time: 30 minutes in production), migrates, then
starts the new processes. Check for a deploy first.

## Which on-call question it answers

"Are users' runs starting, progressing and finishing? If not, which step do they stop at?"

## Act now or this week

Act now, unless a deploy is running.

## First thing to check

The service's counts and its last events in ECS (Elastic Container Service, the Amazon Web
Services (AWS) service that runs our containers):

```bash
aws ecs describe-services --cluster policy-atlas-v3-cluster \
  --services policy-atlas-v3-api-service \
  --query 'services[0].[runningCount,desiredCount,events[0:5].message]' \
  --profile pa-prod --region eu-west-2
```

`desiredCount` 0 means something set it to 0 (a deploy). `desiredCount` 1 with
`runningCount` 0 means processes start and die: find why with

```bash
aws ecs list-tasks --cluster policy-atlas-v3-cluster \
  --service-name policy-atlas-v3-api-service --desired-status STOPPED \
  --profile pa-prod --region eu-west-2
aws ecs describe-tasks --cluster policy-atlas-v3-cluster --tasks <taskArn from above> \
  --query 'tasks[].[stoppedReason,containers[].[name,exitCode,reason]]' \
  --profile pa-prod --region eu-west-2
```

## Likely causes and what to do

1. **A full-stop deploy is running.** Check the deploy workflow in GitHub Actions. Wait
   for it to end. Nothing to do.
2. **A deploy failed half-way** and left the service at 0. See `deploy-failed` and
   `infra/DEPLOYMENT.md`, "Recovery from a failed deploy". Starting the service again
   changes production: the owner decides.
3. **The new process fails at start** (a missing secret, a wrong setting, no database).
   The stopped reason or the log stream `PolicyAtlasBackend` in `/policy_atlas_v3/application`
   says why. Fix the setting and deploy; the owner decides.
4. **AWS could not place a process** (no capacity, an image it cannot pull). The service
   events say so. Wait and check again; ask AWS Support if it lasts.

## Who to ask

The DevOps engineer. AWS Support when ECS cannot start a process.

## Related alarms

`deploy-failed`, `worker-no-tasks`, `api-5xx-rate`, `runs-waiting`.
