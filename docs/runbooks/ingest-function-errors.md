# ingest-function-errors

## What this alarm means

The ingest function `policy-atlas-v3-ingest` failed more than 5 times in 15 minutes. The
function is an AWS (Amazon Web Services) Lambda function: a small program that AWS starts
for each document message. It downloads the document, splits it into passages and saves
them. A failed message is tried once more, then goes to the dead-letter queue. Users feel
little: a run goes on without a document it could not read.

## Which on-call question it answers

"Is a provider (Bedrock, OpenAlex, Overton, document fetch) slow, failing or throttling
us?"

## Act now or this week

Act this week.

## First thing to check

The function's error lines in the last hour:

```bash
aws logs tail /policy_atlas_v3/ingest --since 1h --filter-pattern '?ERROR ?error ?timeout' \
  --profile pa-prod --region eu-west-2
```

Group them by kind: one site, a timeout, the database, or one error for every document.

## Likely causes and what to do

1. **A deploy just ran.** The function gets the new release before the database
   migration; messages in that gap can fail. Nothing to fix.
2. **Timeouts.** A site is slow, or a document is large. The function has 180 seconds.
   Nothing to fix for one site; many timeouts may mean the network is full: see
   `nat-network-out`.
3. **The database refused the write.** See `db-connections` and `db-cpu`.
4. **A bug.** The same error for every document. Fix and deploy; the owner decides.

## Who to ask

The DevOps engineer.

## Related alarms

`ingest-dlq-depth`, `ingest-queue-age`, `nat-network-out`, `deploy-failed`.
