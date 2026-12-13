# container-out-of-memory

This is an EventBridge rule (an AWS, Amazon Web Services, service that reacts to events),
not a CloudWatch alarm. It sends one email for each container that stopped this way.

## What this alarm means

A container of the cluster `policy-atlas-v3-cluster` was killed. Either the system killed
it because it ran out of memory (its stop reason starts `OutOfMemoryError`), or it ended
with exit code 137, which means it was killed outright. Exit code 137 also happens when a
process does not stop within 120 seconds of being told to stop, for example during a
deploy. A killed worker's runs go back to the queue and another worker carries each one on
from its last finished step. A killed API process drops its open requests.

## Which on-call question it answers

"Are users' runs starting, progressing and finishing? If not, which step do they stop at?"

## Act now or this week

Act now.

## First thing to check

The email holds the event. Read `detail.group` (which service), `detail.stoppedReason`,
and for each container `name`, `exitCode` and `reason`. Or list the recently stopped
processes of a service and read their reasons:

```bash
aws ecs list-tasks --cluster policy-atlas-v3-cluster \
  --service-name policy-atlas-v3-worker-service --desired-status STOPPED \
  --profile pa-prod --region eu-west-2
aws ecs describe-tasks --cluster policy-atlas-v3-cluster --tasks <task-arn> \
  --query 'tasks[0].[stoppedReason,containers[].[name,exitCode,reason]]' \
  --profile pa-prod --region eu-west-2
```

## Likely causes and what to do

1. **A worker ran out of memory** (`OutOfMemoryError` on `policy-atlas-worker-container`).
   Its runs were too heavy for 5 at once. Go to `worker-memory`: lower
   `backend.run_executor_max` or give workers more memory. One kill in a week can wait;
   several in a day need the change now. The owner decides.
2. **The API ran out of memory.** Go to `api-memory`.
3. **Exit code 137 during a deploy, with no `OutOfMemoryError`.** A process took longer
   than 120 seconds to stop. Its runs carry on elsewhere. If it happens at every deploy,
   tell the DevOps engineer.
4. **Exit code 137 on `cloudwatch-agent`** (the tracing helper beside each process) when
   its task stopped. It does not stop the service. Nothing to do unless it repeats outside
   deploys.

## Who to ask

The DevOps engineer.

## Related alarms

`worker-memory`, `api-memory`, `runs-failed-rate`, `deploy-failed`.
