# calls-at-cap

## What this alarm means

In the last hour, at least one model answer stopped because it reached the most words
(tokens) the call allows: its output cap. The answer is cut off, so its step fails as a
cut answer. The caps are loose safety limits; an answer that reaches one usually means a
prompt or an input made the model write far more than expected. Users may see a failed or
degraded run.

## Which on-call question it answers

"Are users' runs starting, progressing and finishing? If not, which step do they stop at?"

## Act now or this week

Act this week. Act now if it fires every hour for the same step.

## First thing to check

The dashboard `policy-atlas-v3`: "Answers stopped at the output cap, by step and tier".
Which step? Then find the runs in the application log (CloudWatch Logs Insights, log group
`/policy_atlas_v3/application`):

```
fields @timestamp, step, tier, cap, capability_run_id
| filter event = "model_call.at_cap"
| sort @timestamp desc | limit 50
```

## Likely causes and what to do

1. **One unusual run** (a very long input). Look at it in Langfuse. If it happens once,
   note it.
2. **One step hits the cap often.** The step's prompt or its cap needs a change. That is
   prompt work for the lead: tell the DevOps engineer, who passes it on. Raise a cap only
   with evidence that the answers are right but long.

## Who to ask

The DevOps engineer, then the lead for prompt changes.

## Related alarms

`runs-failed-rate`, `token-day-share`.
