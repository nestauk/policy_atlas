# api-5xx-rate

## What this alarm means

The API (Application Programming Interface, our web server) answered more than 5% of
requests with a server error (an HTTP 5xx code) in three 5-minute periods in a row. The
alarm judges a period only when it has 20 or more requests. Users see pages that fail to
load or buttons that fail.

## Which on-call question it answers

"Are users' runs starting, progressing and finishing? If not, which step do they stop at?"

## Act now or this week

Act now. Look within the hour.

## First thing to check

The error lines of the API in the last 30 minutes, grouped by what failed. In CloudWatch
Logs Insights (CloudWatch's log search), pick the log group `/policy_atlas_v3/application`
and run:

```
fields @timestamp, event, level
| filter @logStream like /PolicyAtlasBackend/ and level = "error"
| stats count(*) as errors by event
| sort errors desc
```

The same lines in a terminal:

```bash
aws logs tail /policy_atlas_v3/application --since 30m \
  --log-stream-name-prefix PolicyAtlasBackend --filter-pattern '{ $.level = "error" }' \
  --profile pa-prod --region eu-west-2
```

## Likely causes and what to do

1. **The database is slow, full or restarting.** Errors name the database or a pool
   timeout. Check the `db-connections`, `db-cpu` and `db-free-memory` pages. A request that
   cannot get a database connection should answer 503 "busy"; many of them mean the pool
   or the database is too small. A larger pool or database is a config change and a
   deploy: the owner decides.
2. **A bug in a new release.** The errors started just after a deploy and name one route.
   Fix forward and deploy again; the owner decides. A deploy of an older image is not
   safe after a schema change (see `infra/DEPLOYMENT.md`, "Rollback").
3. **A provider fails** (Bedrock, OpenAlex, Overton). Errors name the provider. Check its
   status page. Nothing to change on our side; wait, and tell users if it lasts.
4. **The process is short of memory.** Dashboard widget "Service memory (%)" near 100%.
   More memory is a config change and a deploy: the owner decides.

This alarm counts only errors that the API itself sends. When no API process runs, the
load balancer answers on its own and this alarm stays quiet; `api-no-tasks` covers that.

## Who to ask

The DevOps engineer for the database and the services. AWS (Amazon Web Services) Support when an AWS service
fails.

## Related alarms

`api-no-tasks`, `runs-failed-rate`, `db-connections`, `db-cpu`, `deploy-failed`.
