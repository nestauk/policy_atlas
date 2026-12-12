---
type: Pitfall
title: Show an error's code and message to a person only for the API's own error classes, never by duck-typing
description: "An openai.APIError carries .message and .code attributes, just like the API's own refusal errors. A failure frame that shows any exception with those attributes therefore shows the model provider's own text to the person, which can name cloud roles and account ids. The background-job failure frames check isinstance against an explicit list of the API's own errors (api/model_jobs.py, _for_the_person); a provider error gets a fixed code and no message."
tags: [api, errors, security, privacy, openai, pitfall]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: backend/src/policy_atlas/api/model_jobs.py
    title: "`_for_the_person`, `error_code`, `error_message`"
  - resource: "https://github.com/openai/openai-python/blob/main/src/openai/_exceptions.py"
    title: "`APIError` sets `message` and, from the response body, `code`"
---

# Rule

A message written for a person comes only from an error class the API owns and writes for
people. Check the class with `isinstance` against an explicit list; never "anything that has
a `message` and a `code`".

As built (`api/model_jobs.py`): `_for_the_person` lists the API's own errors (`ApiConflict`,
`ApiUnprocessable`, `ApiNotFound`, `ApiCapacity`, and the refusal errors of runs, the
longlist, Theory of change, assessments, uploads, edits and paper look-ups). `error_code`
and `error_message` use an exception's `code` and `message` only when it is one of those.
Anything else gets a fixed code (`model_failed`, `not_found` or `invalid`). Its message is the
error answer's own wording for an `HTTPException`, else none, and the browser shows its own
sentence.

# Why

The OpenAI Python SDK's `APIError` (the base of its errors for a failed request: status errors, rate limits,
connection errors) sets `message` to the
provider's error text and `code` from the provider's response body. That text can name
cloud roles and account ids. A check by attribute ("has a string `message`") would match
these errors as if they were the API's own and put that text in a failure frame the person
sees.

# Watch out

- A new error class written for people must be added to the list in `_for_the_person`, or
  its message is replaced by the browser's generic sentence (it fails safe).
- The same holds for any other surface that turns an exception into text for a person:
  log the provider's text, do not show it.
