# token-day-share

## What this alarm means

Today's weighted tokens passed 85% of the daily token cap (production 310 million,
staging 600 million). Bedrock, the AWS (Amazon Web Services) AI (artificial intelligence)
model service, allows the whole account a set number of tokens a day. Weighted tokens are
input + cache writes + 10 × output, as Bedrock counts them. The day runs in UTC
(Coordinated Universal Time). The figure is `WeightedTokensDay`, which the scheduled
function saves every 5 minutes.

**Users feel this one, although its kind is "act this week".** Above 85%, the token guard
makes new runs wait in the queue with a message that says why. Runs in progress finish.
The waiting runs start after midnight UTC, when the count starts again.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week for the cause. Today, tell users that new runs start after midnight UTC.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards), widget "Weighted tokens
today (UTC)", with its lines "new runs wait" and "daily cap". Did the count climb all day,
or jump in one hour? A jump points to one heavy user, an evaluation, or a loop.

## Likely causes and what to do

1. **A busy day.** Many users ran many runs. Nothing is broken. If it happens often, ask
   AWS for a higher daily cap.
2. **Another caller in the same account.** The cap is for the whole AWS account:
   evaluations and developers who call Bedrock in this account count too. Find out who
   ran what in that hour, and ask them to move to the staging account.
3. **A run that loops** and calls the model again and again. Langfuse (our trace store
   for model calls) shows the run with most calls. Cancelling a run changes production:
   the owner decides.

The share (85%) and the cap are in `token_day` in `infra/pa_config.json`. Changing them is
a config change and a deploy: the owner decides. Raising the share above what AWS allows
lets runs fail half-way when the cap is reached.

## Who to ask

AWS Support (Service Quotas, Bedrock tokens per day) for a higher cap. The DevOps
engineer.

## Related alarms

`runs-waiting`, `queue-wait-p95`, `runs-failed-rate`, `token-day-stale`.
