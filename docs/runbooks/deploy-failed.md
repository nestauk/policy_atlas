# deploy-failed

Two rules send this email: `policy-atlas-v3-deploy-failed-ecs` and
`policy-atlas-v3-deploy-failed-stack`. They are EventBridge rules (EventBridge is the AWS,
Amazon Web Services, service that passes events between services), not CloudWatch alarms.
The email is the raw event as JSON (a structured text format).

## What this alarm means

A deploy failed or was rolled back. **`deploy-failed-ecs`**: ECS (Elastic Container
Service, which runs our containers) saw new processes fail their health check and put
the previous release back. The event's `resources` names the service. **`deploy-failed-stack`**:
a CloudFormation stack (a set of AWS resources made from our code) whose name starts
`PaV3` failed to create or update. The event's `stack-id` names the stack, and
`status-details` gives the status. Users may feel nothing (the previous release still
serves) or may find the app down (a full-stop deploy that failed after it stopped
everything). Both staging and production email it.

## Which on-call question it answers

"Are users' runs starting, progressing and finishing? If not, which step do they stop at?"

## Act now or this week

Act now: first find out whether the app is up.

## First thing to check

Is anything running, and what did the deploy workflow print? Open the failed run of the
deploy workflow in GitHub Actions and read its last step. Then:

```bash
aws ecs describe-services --cluster policy-atlas-v3-cluster \
  --services policy-atlas-v3-api-service policy-atlas-v3-worker-service \
  --query 'services[].[serviceName,runningCount,desiredCount,events[0].message]' \
  --profile pa-prod --region eu-west-2
aws cloudformation describe-stack-events --stack-name PaV3AppStack --max-items 30 \
  --query 'StackEvents[?contains(ResourceStatus, `FAILED`)].[Timestamp,LogicalResourceId,ResourceStatusReason]' \
  --profile pa-prod --region eu-west-2
```

Use the stack name from the event in place of `PaV3AppStack` when it differs.

## Likely causes and what to do

1. **A rolling deploy rolled back.** The previous release serves; users feel nothing. Read
   why the new processes failed (stopped reason, logs in `/policy_atlas_v3/application`),
   fix, and deploy again. The owner decides.
2. **A full-stop deploy failed before the services started.** The API (the web server) and workers are at
   0 and "no claims" is set (no worker takes a run). Users cannot use the app. Fix the
   cause and run the deploy again, or bring the running release back by hand:
   `infra/DEPLOYMENT.md`, "Recovery from a failed deploy". Both change production: the
   owner decides.
3. **A stack change was refused** (a permission, a name in use, a limit). The
   `ResourceStatusReason` says which. Fix the code or the account; the owner decides.

## Who to ask

The DevOps engineer. AWS Support for an account limit.

## Related alarms

`api-no-tasks`, `worker-no-tasks`, `api-5xx-rate`, `ingest-dlq-depth`.
