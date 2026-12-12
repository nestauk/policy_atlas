# ingest-dlq-depth

## What this alarm means

At least one document message sits in the ingest dead-letter queue
`policy-atlas-v3-ingest-dlq`. The ingest function (`policy-atlas-v3-ingest`) reads the
full text of documents for runs. A message goes to the dead-letter queue after its second
failed try. Users feel little: the run records the document as not read and goes on
without it. Both staging and production email this alarm.

**A deploy can set this alarm off.** The function gets the new release before the
database migration runs; a message read in that gap may fail twice.

## Which on-call question it answers

"Is a provider (Bedrock, OpenAlex, Overton, document fetch) slow, failing or throttling
us?"

## Act now or this week

Act now: look the same day. It is rarely urgent, because runs go on.

## First thing to check

The function's errors in its log group for the last hour:

```bash
aws logs tail /policy_atlas_v3/ingest --since 1h --filter-pattern '?ERROR ?error' \
  --profile pa-prod --region eu-west-2
```

Then the messages themselves (they carry only ids; the reason is on the document's row in
the database):

```bash
aws sqs receive-message --queue-url "$(aws sqs get-queue-url \
  --queue-name policy-atlas-v3-ingest-dlq --query QueueUrl --output text \
  --profile pa-prod --region eu-west-2)" --max-number-of-messages 10 \
  --visibility-timeout 60 --attribute-names All --profile pa-prod --region eu-west-2
```

This only looks: each message returns to the queue after 60 seconds.

## Likely causes and what to do

1. **A deploy just ran.** The time matches the deploy. Nothing to fix.
2. **One site refuses or times out.** The log names one address. Nothing to fix.
3. **The database refused the write.** See `db-connections` and `db-cpu`.
4. **A bug in the parser.** The same error for many documents. Fix and deploy; the owner
   decides.

Then empty the dead-letter queue, or the alarm stays on. Deleting messages changes
production: the owner decides. The commands are in `infra/DEPLOYMENT.md`, "Draining and
inspecting the dead-letter queue". Nothing needs re-sending.

## Who to ask

The DevOps engineer.

## Related alarms

`ingest-function-errors`, `ingest-queue-age`, `deploy-failed`.
