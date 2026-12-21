---
type: Pitfall
title: A streamed answer that fails part-way raises a raw httpx error or a plain openai.APIError; the one retry rule matches both
description: "When a streamed model answer stops arriving mid-way, the error is an `httpx` transport error (`ReadTimeout`), not an `openai.APIError`; a rate limit reported inside a stream arrives as a plain `openai.APIError`, not a `RateLimitError`. The OpenAI clients never retry on their own (`max_retries=0`); the one retry rule (`core/tracing.py`, `failure_kind` and `Retries`) sorts both: the transport error as transient (resent, up to three sends), the in-stream rate limit as a throttle (by the words in its code or type). Product modules may not import an HTTP client (the egress guard test), so the httpx class is matched by name."
tags: [models, streaming, retries, httpx, egress-guard, pitfall]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: backend/src/policy_atlas/core/tracing.py
    title: "`failure_kind`, `_is_httpx_transport_error`, `Retries`, `MODEL_CALL_ATTEMPTS`, `_RATE_LIMIT_WORDS`"
  - resource: backend/src/policy_atlas/core/openai_client.py
    title: "`max_retries=0` on every OpenAI client"
  - resource: backend/tests/evidence_search/sourcing/test_acquire.py
    title: "`test_acquire_module_has_no_http_client` (the egress guard)"
  - resource: ../tasks/059-scoping-assessment/verification.md
    title: "§ Live check 4 (the stalled writer stream)"
---

# Rule

- A streamed call (`stream = true` on a route step) whose answer stops part-way raises an
  `httpx` transport error such as `httpx.ReadTimeout`. It is not an `openai.APIError`, so code
  that catches only the SDK's errors misses it.
- A rate limit the provider reports inside a streamed answer (an error event or a failed
  response) arrives as a plain `openai.APIError`, not as `openai.RateLimitError` (which comes
  only from an HTTP 429 status). Code that catches only `RateLimitError` misses it.
- The OpenAI clients never retry on their own (`max_retries=0`, `core/openai_client.py`). The one
  retry rule is in `core/tracing.py`: `failure_kind` sorts a failure and `Retries` decides the
  wait. A transport error, also part-way through a stream, is `transient`: the call is sent up
  to `MODEL_CALL_ATTEMPTS` (3) times with random, doubling waits. A plain `APIError` whose
  `code` or `type` contains a rate-limit word (`_RATE_LIMIT_WORDS`) is a `throttle`: it is sent
  again until `THROTTLE_BUDGET_S` of waiting is used up, then fails as `Throttled`. Any other
  error (a bad request, an answer that does not parse) is not resent.
- No product module may import `httpx` or another HTTP client outside the sanctioned homes
  (`test_acquire_module_has_no_http_client`). So `_is_httpx_transport_error` walks the
  exception's class hierarchy and matches `TransportError` from a module whose name starts with
  `httpx`.
- Each resend is another full call, billed; count it with the other retry layers
  ([retry-layers-multiply](retry-layers-multiply.md)): the runner runs a failed step once more,
  so one call can be sent up to twice `MODEL_CALL_ATTEMPTS` times. For streamed steps the
  route's `timeout_s` is the longest wait between pieces, sized as
  [client-timeout-sized-to-healthy-tail](client-timeout-sized-to-healthy-tail.md) says.

# Why

In a live check a writer's streamed call (an option page) stalled mid-answer and timed out
after 644 s, and the page failed; started again, it passed. At the time only the SDK's errors
were retried, and the SDK's own retry covers failures before the stream starts.
