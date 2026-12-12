# runs-failed-rate

## What this alarm means

Of the runs that ended in the last hour, more than 20% ended as failed or interrupted. The
alarm judges an hour only when 5 or more runs ended. The figure is `RunsFinished`, which
the app counts by outcome. Users see runs that stop with an error message.

## Which on-call question it answers

"Are users' runs starting, progressing and finishing? If not, which step do they stop at?"

## Act now or this week

Act now. Look within the hour.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards), widget "Runs finished, by
outcome". Is it `failed` (the run met an error) or `interrupted` (the run lost its
process)? Then read the error lines of the last hour:

```bash
aws logs tail /policy_atlas_v3/application --since 1h \
  --filter-pattern '{ $.level = "error" }' --profile pa-prod --region eu-west-2
```

The line that ends a run carries the run id, the capability and the step. Runs execute in
the log streams that start `PolicyAtlasWorker`, or `PolicyAtlasBackend` while the workers
run inside the API, the web server (the setting `worker_mode: in_process`).

## Likely causes and what to do

1. **A deploy stopped runs** (mostly `interrupted`). Check the time against the last
   deploy. When resume is on (`run_resume` in `infra/pa_config.json`), a run that a deploy
   stops at the end of a step goes back to the queue and another worker continues it from
   that step, so a deploy should not end runs. A run whose process was stopped in the
   middle of a step is continued too, at most 3 times. When resume is off, a deploy ends
   the runs in progress. Nothing to fix if it matches a deploy; users can start the run
   again.
2. **A provider fails or throttles us** (mostly `failed`). Errors name Bedrock, OpenAlex
   or Overton. Check `first-event-p95` and the provider's status page. Nothing to change
   on our side; tell users if it lasts.
3. **The app could not make its Bedrock key** (every model call fails). Search the
   logs for `bedrock_key.renew_failed` or `BedrockKeyError`. The app makes a
   short-term key from its task role; the line names the error's type. Check that
   the task role still has its Bedrock rights (`infra/DEPLOYMENT.md`, "The services'
   Bedrock key"); a forced new deployment gets fresh credentials. To switch the
   environment back to a stored key, follow the same section.
4. **The daily token cap was reached.** Check `token-day-share`. Runs in progress fail
   when Amazon refuses model calls.
5. **A bug in a new release**: one capability or one step fails each time. Fix forward and
   deploy; the owner decides.
6. **The database is overloaded**: errors name timeouts or deadlocks. See `db-cpu` and
   `db-connections`.

## Who to ask

The DevOps engineer for deploys and the database. AWS (Amazon Web Services) Support for Bedrock quota errors.
The provider's status page for OpenAlex or Overton.

## Related alarms

`api-5xx-rate`, `first-event-p95`, `token-day-share`, `deploy-failed`, `worker-no-tasks`.
