---
type: Pitfall
title: A streamed answer that goes silent part-way fails as a raw httpx error, which no client retry resends
description: "When a streamed model answer stops arriving mid-way, the error is an `httpx` transport error (`ReadTimeout`), not an `openai.APIError`, and the SDK's own retry does not resend it (it covers failures before the stream starts). The call site decides whether to send again. Product modules may not import an HTTP client (the egress guard test), so the class is matched by name."
tags: [models, streaming, retries, httpx, egress-guard, pitfall]
generated:
  by: claude-opus/5.5
  at: 2026-12-02
sources:
  - resource: backend/src/policy_atlas/options_scoping/reads/write.py
    title: "`_stream_went_silent`, used by the writer's retry"
  - resource: backend/tests/evidence_search/sourcing/test_acquire.py
    title: "`test_acquire_module_has_no_http_client` (the egress guard)"
  - resource: ../tasks/059-scoping-assessment/verification.md
    title: "§ Live check 4 (the stalled writer stream)"
---

# Rule

- A streamed call (`stream = true` on a route step) whose answer stops part-way raises an
  `httpx` transport error such as `httpx.ReadTimeout`. It is not an `openai.APIError`, so code
  that catches only the SDK's errors misses it, and the SDK's own retry does not send the request
  again.
- The call site decides. The options scoping writer sends its call once more on this error
  (`options_scoping/reads/write.py`, `_stream_went_silent` as the retry rule). Retry only
  transport errors, not every exception: a wide rule also resends answers that failed to parse.
- No product module may import `httpx` or another HTTP client outside the sanctioned homes
  (`test_acquire_module_has_no_http_client`). So the rule walks the exception's class hierarchy and
  matches `TransportError` from a module whose name starts with `httpx`.
- Each resend is another full call, billed; count it with the other retry layers
  ([retry-layers-multiply](retry-layers-multiply.md)). For streamed steps the route's
  `timeout_s` is the longest wait between pieces, sized as
  [client-timeout-sized-to-healthy-tail](client-timeout-sized-to-healthy-tail.md) says.

# Why

In a live check a writer's streamed call (an option page) stalled mid-answer and timed out
after 644 s, and the page failed; started again, it passed. The shared writer did not resend a
failed call. The general fix (turning these errors into the
SDK's errors in `core/openai_client.py`) waits on an owner decision; see `docs/deferred.md`
§ Model routes and model calls.
