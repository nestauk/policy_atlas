# ingest-queue-age

## What this alarm means

The oldest document message in the ingest queue `policy-atlas-v3-ingest` has waited more
than 900 seconds (15 minutes), for 15 minutes. The queue is an SQS (Simple Queue Service,
Amazon's managed to-do list) queue; it is not the queue of runs. Each message asks the
ingest function `policy-atlas-v3-ingest` to read one document. Users see runs that wait
on "reading documents"; after its own 600-second limit, a run goes on without the
documents it has not got.

## Which on-call question it answers

"Is a provider (Bedrock, OpenAlex, Overton, document fetch) slow, failing or throttling
us?"

## Act now or this week

Act this week. Look the same day if runs are slow.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards), widgets "Ingest queue"
(messages waiting and the oldest age) and "Functions: errors and throttles". Then the
queue's counts now:

```bash
aws sqs get-queue-attributes --queue-url "$(aws sqs get-queue-url \
  --queue-name policy-atlas-v3-ingest --query QueueUrl --output text \
  --profile pa-prod --region eu-west-2)" \
  --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible \
  --profile pa-prod --region eu-west-2
```

`ApproximateNumberOfMessages` waits; `ApproximateNumberOfMessagesNotVisible` is being read.

## Likely causes and what to do

1. **A large backlog.** Many runs sent many documents at once. The function reads at
   most 20 at once, so the queue drains slowly. It passes with the load. A higher limit
   needs a staging measurement first (the database writer is small): the owner decides.
2. **The function is throttled.** See `ingest-function-throttles`.
3. **The function fails and retries.** See `ingest-function-errors`.
4. **Sites are slow.** Each try can take up to 180 seconds. Read
   `/policy_atlas_v3/ingest` for timeouts.

## Who to ask

The DevOps engineer.

## Related alarms

`ingest-function-throttles`, `ingest-function-errors`, `ingest-dlq-depth`,
`nat-network-out`, `db-writer-surplus-credits`.
