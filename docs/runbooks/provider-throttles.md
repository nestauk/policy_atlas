# provider-throttles

## What this alarm means

The services Policy Atlas calls (the models on Amazon Bedrock, and the search services
OpenAlex, Overton and Crossref) refused more than 10 calls in each 5 minutes, for 15
minutes, because we passed their rate limit. The app waits and tries again, so runs slow
down before they fail. The figure adds up every provider and every step. Users may see
slow runs.

## Which on-call question it answers

"Is a provider (Bedrock, OpenAlex, Overton, document fetch) slow, failing or throttling
us?"

## Act now or this week

Act this week. Act now if `runs-failed-rate` or `first-event-p95` fires too.

## First thing to check

The dashboard `policy-atlas-v3`: "Provider throttles and retries, by provider and step".
Which provider refuses, and at which step? Then "Provider calls and errors" for the same
hour: do the calls rise with the runs?

## Likely causes and what to do

1. **The model provider (`model` or `embedding`).** We pass the account's Bedrock quota
   (tokens or requests per minute) when many runs call models at once. Ask AWS (Amazon Web
   Services) for a higher quota: AWS console, Service Quotas, Amazon Bedrock, the model
   named on the route (`backend/src/policy_atlas/model_routes.toml`). Until then, a lower
   `backend.limits.run_ceiling` means fewer runs call at once. The owner decides.
2. **A search service (`openalex`, `overton`, `crossref`).** Their limits are per key and
   per second. Short bursts are normal and pass; on staging they came in bursts of under
   15 minutes. If it lasts, ask the service for a higher limit, or lower the search widths
   in `backend.limits` (`option_search_width`). The owner decides.
3. **A run that loops on calls.** One step makes far more calls than usual. Tell the
   DevOps engineer.

## Who to ask

The DevOps engineer. AWS Support for a Bedrock quota.

## Related alarms

`first-event-p95`, `runs-failed-rate`, `token-day-share`, `at-worker-limit`.
