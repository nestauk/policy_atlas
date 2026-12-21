# ingest-function-throttles

## What this alarm means

AWS (Amazon Web Services) held back the ingest function `policy-atlas-v3-ingest` more
than 10 times in 15 minutes. AWS limits how many copies of our Lambda functions (small
programs that AWS starts on demand) run at once, for the whole account. When the limit is
reached, AWS refuses to start another copy; the message waits and is tried again. Users
see documents read more slowly.

## Which on-call question it answers

"Is a provider (Bedrock, OpenAlex, Overton, document fetch) slow, failing or throttling
us?"

## Act now or this week

Act this week.

## First thing to check

The account's limit on copies running at once:

```bash
aws lambda get-account-settings --query 'AccountLimit.ConcurrentExecutions' \
  --profile pa-prod --region eu-west-2
```

Our queue starts at most 20 copies at once. If the account limit is near 20 or below it,
the account limit is the cause. Compare with staging (`--profile pa-staging`).

## Likely causes and what to do

1. **The account limit is low.** New accounts get a small limit. Ask AWS Support (Service
   Quotas, "Lambda concurrent executions") for a higher value. The owner decides.
2. **Another function runs at the same time.** The scheduled function
   `policy-atlas-v3-scheduled` and any other function in the account share the limit.
   Short overlaps are harmless.
3. **A large backlog.** Many documents at once. It passes with the load; see
   `ingest-queue-age`.

## Who to ask

AWS Support for the limit. The DevOps engineer.

## Related alarms

`ingest-queue-age`, `ingest-function-errors`.
