---
type: Convention
title: A CloudFront path and its bucket get their own switch when a feature beside them can be rolled back
description: "Do not put a public CloudFront path and its retained S3 bucket behind the same config switch as a feature that may be rolled back alone. Turning the switch off removes the path, and turning it on again makes a new bucket, because CDK does not adopt a retained one. Addresses already sent out (pictures in emails) then break. Picture hosting is email.pictures; sending is email.announcements."
tags: [infra, cdk, cloudfront, s3, rollback, email]
generated:
  by: claude-opus/5.5
  at: 2026-12-01
sources:
  - resource: infra/infra/components/email.py
    title: "the `pictures` and `announcements` switches"
  - resource: infra/tests/unit/test_email.py
    title: "`test_rolling_back_sending_keeps_the_pictures_served_and_removes_every_send_right`"
---

# Rule

An announcement email can carry a picture. The picture lives in a private S3 bucket that
the site's CloudFront distribution serves at `/email-images/*`, and every sent email
points at that address for good.

1. **The first design had one switch** for sending and picture hosting. Rolling back
   sending then also removed the CloudFront path, so pictures in emails already sent
   stopped loading.
2. **Switching back on does not repair it.** The bucket has `RemovalPolicy.RETAIN`, so
   turning the switch off leaves it in the account, but CDK (the AWS Cloud Development
   Kit) does not adopt a retained bucket again: the next deploy creates a new, empty one.
3. **So picture hosting has its own switch, `email.pictures`,** in `infra/pa_config.json`,
   beside `email.announcements` (sending). To stop sending, turn `announcements` off and
   leave `pictures` on. Once an email with a picture has gone out, leave `pictures` on.

The general rule: anything whose public address escapes into the world (email, links,
documents) gets a switch separate from features that may be rolled back.

# Evidence

- `infra/infra/components/email.py`: the module docstring and the `pictures` block.
- `infra/tests/unit/test_email.py`: with pictures only, the bucket is still served and every
  send right and send setting is gone.
- Related: [noop-deploys-dont-reassert-template-pins](noop-deploys-dont-reassert-template-pins.md).
