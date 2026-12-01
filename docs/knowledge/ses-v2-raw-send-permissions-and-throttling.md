---
type: Integration quirk
title: Amazon SES version 2 for announcement email - raw content, both send actions, one read a second
description: "SES v2 simple content refuses the unsubscribe headers, so the ops server sends raw content. AWS's reference maps v2 SendEmail to three IAM actions without saying which a raw send checks, so the role holds ses:SendEmail and ses:SendRawEmail. ListSuppressedDestinations cannot be limited to one identity and is throttled at one request a second, so the sending client never retries and a separate reading client does."
tags: [aws, ses, email, iam, ops, infra]
generated:
  by: claude-opus/5.5
  at: 2026-12-01
sources:
  - resource: infra/infra/components/email.py
    title: the ops role's SES statements and the From-address condition
  - resource: backend/src/policy_atlas/ops/mail.py
    title: "`ses_client`, `SesMailer`"
  - resource: backend/src/policy_atlas/api/app.py
    title: the ops start-up builds one sending and one reading client
  - resource: https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonsimpleemailservicev2.html
    title: Actions, resources and condition keys for Amazon SES v2
  - resource: https://docs.aws.amazon.com/ses/latest/dg/control-user-access.html
    title: Controlling access to Amazon SES
  - resource: https://docs.aws.amazon.com/ses/latest/dg/quotas.html
    title: Amazon SES service quotas
---

# Rule

The ops server sends announcement email through version 2 of the Amazon SES (Simple Email
Service) API. These facts shaped the mailer and the role.

1. **Simple content refuses the unsubscribe headers; raw content carries them.** The mailer
   builds the whole message itself and sends it as `Content={"Raw": …}` through
   `SendEmail`.
2. **Which permission a raw send checks is not documented.** AWS's reference maps the v2
   `SendEmail` call to `ses:SendEmail`, `ses:SendRawEmail` and `ses:SendTemplatedEmail`,
   and does not say which one a raw send checks. AWS's examples grant both send actions.
   The ops role holds `ses:SendEmail` and `ses:SendRawEmail` in one statement, on the
   sender domain's identity, with the condition `ses:FromAddress` = `updates@<domain>`.
3. **`ses:ListSuppressedDestinations` cannot be limited to one identity.** Its resource is
   `*`.
4. **Every SES action except sending is throttled at one request a second** for the
   account, and that includes reading the suppression list.
5. **So there are two clients.** The client that sends has the SDK's automatic retries
   off (`total_max_attempts: 1`): a retry after a lost answer could deliver a second copy.
   A second client only reads the suppression list and keeps the SDK's standard retries,
   because a read is safe to repeat and is easily throttled.

# Not yet proven live

- Which action a raw send checks (fact 2). Holding both makes the answer not matter, but
  no staging send has run yet.
- Whether the `ses:FromAddress` condition matches a From with a display name
  (`Policy Atlas <updates@…>`). The code passes `FromEmailAddress` with the display name.
  The first staging send shows it; a refusal there names the action and the condition.

# Evidence

- `infra/infra/components/email.py`: the two `PolicyStatement`s; `infra/tests/unit/test_email.py`
  pins them.
- `backend/src/policy_atlas/ops/mail.py`: `ses_client(region, retry=…)`, `SesMailer(client, settings, reader=…)`.
- `backend/src/policy_atlas/api/app.py`: the ops lifespan builds `ses_client(region)` and
  `ses_client(region, retry=True)`.
- `backend/tests/ops/test_mail.py`: `test_a_send_is_tried_once_and_a_suppression_list_read_is_retried`.
- Related: [python-email-message-folding-and-line-breaks](python-email-message-folding-and-line-breaks.md),
  [cognito-invitation-templates-need-ses-sender](cognito-invitation-templates-need-ses-sender.md).
