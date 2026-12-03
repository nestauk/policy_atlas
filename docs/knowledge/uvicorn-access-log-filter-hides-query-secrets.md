---
type: Integration quirk
title: Removing a secret from uvicorn's access log - rewrite record.args, match a normalised path
description: "uvicorn's access record carries record.args = (client, method, path with query, HTTP version, status). A filter on the uvicorn.access logger can rewrite the third argument before the line is formatted. A secret in a query string must be matched after normalising the path (case, repeated slashes, percent-encoding), and the ? itself can arrive percent-encoded at more than one depth."
tags: [logging, uvicorn, security, secrets, api]
generated:
  by: claude-opus/5.5
  at: 2026-12-01
sources:
  - resource: backend/src/policy_atlas/core/logging.py
    title: "`drop_token_from_access_log`, `install_access_log_filter`"
  - resource: backend/tests/api/test_email_preferences.py
    title: "`test_access_log_line_holds_no_token`, `test_access_log_line_holds_no_token_behind_an_encoded_question_mark`"
---

# Rule

The unsubscribe link carries a secret token in its query string
(`/api/v1/unsubscribe?token=…`). uvicorn, the web server, logs every request line with the
query, so the token would reach the logs.

1. **The record's arguments are a fixed tuple.** uvicorn logs
   `'%s - "%s %s HTTP/%s" %d'` with `record.args` = (client address, method, path with
   query, HTTP version, status code). Formatting happens later, so a filter can replace
   the third argument and the line is written without the token.
2. **A filter on the `uvicorn.access` logger is enough.** A plain function works as a
   filter; it returns `True` to keep the line. `Logger.addFilter` skips a filter that is
   already there, so building the app twice leaves one.
3. **Match the path after normalising it.** `//unsubscribe`, `/API/V1/Unsubscribe` and a
   trailing slash answer 404, but the line is still logged with the token. The filter
   decodes the percent-encoding once, lower-cases, joins repeated slashes and drops
   trailing slashes before it checks the ending.
4. **The `?` can arrive percent-encoded, at any depth** (`%3F`, `%253F`, …), because the
   logged path may be decoded once or encoded again. The query starts at the first `?` or
   `%(25)*3F`, case-insensitive.

# Evidence

- `backend/src/policy_atlas/core/logging.py`: `drop_token_from_access_log`; `configure_logging`
  installs it on both hosts (the ops host answers 404 on these paths but would still log the
  line).
- `backend/tests/api/test_email_preferences.py`: `_access_line` formats a record the way
  uvicorn does, with the filters applied; the two tests cover odd paths and encoded `?`.
- Related: [logging-structlog](logging-structlog.md).
