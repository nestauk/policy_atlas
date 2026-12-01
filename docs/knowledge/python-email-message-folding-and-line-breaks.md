---
type: Integration quirk
title: Python's EmailMessage folds long headers and refuses more line breaks than \n and \r
description: "Serialising an EmailMessage with the default policy folds a header longer than 78 characters into an encoded word, which breaks a List-Unsubscribe address; serialise with policy.SMTP.clone(max_line_length=None). The header guard refuses every line break str.splitlines() knows, so an input check must use splitlines() too."
tags: [email, python, stdlib, ops, unsubscribe]
generated:
  by: claude-opus/5.5
  at: 2026-12-01
sources:
  - resource: backend/src/policy_atlas/ops/mail.py
    title: "`_WIRE`, `build_message`, `SesMailer.send`, `_check`"
  - resource: backend/tests/ops/test_mail.py
    title: "`test_ses_send_is_raw_to_one_recipient_with_from_reply_to_and_unsubscribe`, `test_a_subject_with_any_line_break_is_refused`, `test_a_line_break_in_a_header_is_refused_and_nothing_is_sent`"
---

# Rule

The announcement mailer builds each email with the standard library's
`email.message.EmailMessage`. Two facts about it decide how the code is written.

1. **The default serialisation folds long headers.** A header line longer than 78
   characters is wrapped, and a long `List-Unsubscribe: <https://…?token=…>` comes out as
   an encoded word (`=?utf-8?q?…?=`). Mail providers then do not read it as a link, so
   one-click unsubscribe silently stops working. Serialise with
   `policy.SMTP.clone(max_line_length=None)`: no folding, and `\r\n` line ends. Lines stay
   under the email standard's 998-character limit because every header value here is
   short.
2. **The header guard refuses every line break that `str.splitlines()` knows**, not only
   `\n` and `\r`: also U+2028, U+2029, `\x0b`, `\x0c`, `\x1c` to `\x1e` and `\x85`. It raises
   `ValueError` when the message is built. So an input check that tests only for `\n` and
   `\r` passes a subject that later fails at build time, for every recipient. The field
   check uses `subject.splitlines() != [subject]`, and the build-time refusal stays as the
   guard against header injection.

# Evidence

- `backend/src/policy_atlas/ops/mail.py`: `_WIRE = policy.SMTP.clone(max_line_length=None)`,
  used by `SesMailer.send`; `_check` refuses a subject with any line break.
- `backend/tests/ops/test_mail.py`: the SES test asserts the unfolded `List-Unsubscribe`
  bytes are in the raw message; the subject test covers ` `, `\x0b`, `\x85` and `\n`;
  a header with a line break raises before any send.
- Related: [ses-v2-raw-send-permissions-and-throttling](ses-v2-raw-send-permissions-and-throttling.md).
