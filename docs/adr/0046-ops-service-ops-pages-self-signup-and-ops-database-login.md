# ADR 0046 — An ops service behind the office allowlist, with its own pages, its own database login, quota overrides, and self-signup for one domain

- **Status:** Accepted — 2026-11-16 (Karlis Kanders, owner, task 065 plan gate).
- **Date:** 2026-11-16
- **Task:** [065-accounts](../tasks/065-accounts/contract.md) (contract revision 3.1 and plan
  draft 2 approved 2026-11-16), the accounts programme: Cognito email through SES (A), the ops
  service and pages (B), self-signup for `nesta.org.uk` (C).
- **Builds on:** [ADR 0033](0033-organisation-tenancy-and-global-admin-read.md) decision 4
  (the administrator flag) and its Consequences "Deferred" list, both amended here ·
  [ADR 0045](0045-per-user-run-cap-task-quota-offboarding.md) decisions 1, 2 and 5 (the run
  cap, the task quota, the offboard command), extended here · the
  [064 programme map](../tasks/064-security-hardening/programme.md) § "The ops portal is a
  separate task (065)".

## Context

Account work today is done by one engineer at a terminal: creating a Cognito account, enrolling
it in an organisation, moving rows, offboarding, and approving access requests from the waitlist.
Every step needs AWS access, the database and the command-line tool in `policy_atlas.ops`. The
team wants non-technical colleagues to do this work from a web page, and wants people with a
`nesta.org.uk` address to get an account without anyone's help.

Three facts shape the answer. The public API is reachable by anyone and today holds no AWS
permission that can create or disable accounts; the owner wants that to stay true. Cognito can
only send mail through an SES identity in the same AWS account, so each environment owns its
identity and both have production sending access. Metabase already runs behind a listener rule
that admits only office address ranges, with a checked and sized allowlist, so a second service
of the same shape costs nothing new to learn.

ADR 0033 decision 4 made the administrator flag read-only, settable only by the CLI, with a
closed list of code readers, and listed "an admin surface" as deferred. This slice adds that
surface, so decision 4 and the deferred list are amended below rather than left contradicted.

## Decisions

1. **The ops surface is a second ECS service, from the same backend image, started in ops
   mode, reachable only from the office allowlist.** `POLICY_ATLAS_SERVICE_ROLE=ops` mounts
   health checks, the `/api/v1/ops/*` routes and the ops pages, and nothing that runs work: no
   `/me`, no task or run routes, no run executor, no startup sweep, no continuation drainer, no
   ingest consumer (asserted by a test with those entry points patched). The public API keeps
   no `cognito-idp` permission; the ops task role holds exactly five Cognito actions, scoped
   to the pool. The listener admits the ops hostname only from the address ranges in an SSM
   parameter that the deploy script validates and sizes, the Metabase way. Switching the
   service off is `desired_count` 0; the public app is untouched.

   *Rejected:* **an ops page inside the public app**, calling ops routes on the public API
   (contract revision 2's in-app `/ops` route included). Every ops route would then sit on a
   host anyone can reach, and the public API would need the Cognito permission the owner wants
   it never to hold. *Rejected:* **a path rule on the public service** admitting `/api/v1/ops`
   only from the office. One misconfigured rule would expose the routes; a separate host is a
   boundary a reviewer can read in the listener. *Rejected:* **the AWS Cognito console**: it
   needs AWS access per operator, knows nothing of organisations or rows, and leaves no record
   in our database. *Rejected:* **a separate admin tool (Retool or similar)**: a second
   codebase, a second credential to the database, and a vendor between operators and account
   data. *Rejected:* **running the checks on a timer with no server**: a process that is not
   running cannot answer a click.

2. **The ops pages are served from the ops address itself, not from the public app.** A second
   Vite entry (`frontend/ops.html` → `src/ops/main.tsx`) in the same frontend project, with the
   same design system, sign-in code and Cognito client, built by the deploy script and copied
   into the backend image, served by the ops service as a fallback for every non-API path. One
   address (`ops.<domain>`), so the allowlist covers the pages as well as the routes, the
   browser makes no cross-site calls, and the public bundle carries no ops route, link or
   code. The pages have their own shell: no New, Tasks or Projects, because ops work is
   separate from using the product (owner, 2026-11-16). Several people can be selected and one
   action applied to all of them; the route runs the command once per person with one audit
   row each, so one failure leaves the others recorded. The ops routes have their own OpenAPI
   document; the public one has no ops path and `MeOut` is unchanged.

3. **An ops role separate from the administrator flag, and no HTTP route sets either.**
   `app_user.is_ops` admits a person to the ops routes and grants no read of product rows. It is
   granted and revoked only by the CLI, like `is_admin`. De-enrol and offboard clear both flags
   through the command functions, and a database trigger (decision 6) refuses any statement
   from the ops login that sets either flag from false to true. So taking over the ops pages
   cannot widen anyone's access.

   **Amendment to ADR 0033 decision 4.** Its sentence "no HTTP route writes it and no request
   body can reach it" stays true for `is_admin` and now also for `is_ops`. Its closed reader
   list gains two entries: `routers/common.py::effective_limits` (the quota exemption moved
   there from the task-create route) and `contract/ops.py::PersonOut` (the ops-host people
   list projects both flags); the closed-list test records both. Its wider implication,
   that no HTTP route writes `app_user` or `organisation` at all, no longer holds: the ops
   routes, on the ops service only, create and change both through the same command functions
   the CLI calls. Email addresses are visible to ops-role holders on the ops host; the public
   API's `owner_email` rule is unchanged. ADR 0033's Consequences "Deferred" list: "an admin
   surface" is discharged by this slice; multi-org membership, per-organisation roles and MFA
   stay deferred.

4. **Every ops write goes through a command function and leaves one durable audit row.** Routes
   are thin: parse, call the command, record. `ops_action` (time, actor subject, action,
   target, outcome) is inserted in the same transaction as the change, so the page cannot do
   anything the command line could not and the two cannot drift apart. The table is
   append-only: no route updates or deletes it. The `ops.action` log line stays the live
   signal; the table is the record the one-month log retention never gave us.

5. **Quota overrides per person and per organisation, resolved in one place** (extends ADR 0045
   decisions 1 and 2). Nullable `task_quota_per_year` and `runs_per_user` on `app_user` and on
   `organisation`, `CHECK (>= 0)`; null means inherit, `0` means no limit. One resolver gives a
   person's effective limits: their own override, else their organisation's, else the settings
   value. The task-create check, the run-cap check and `/me` call the resolver and nothing else
   reads the columns. Administrators stay exempt from the task quota. The ops pages edit both
   numbers, with a warning on simultaneous tasks because raising it spends shared capacity
   (owner, 2026-11-16: allow the change, show the warning).

   *Rejected:* a quota table with history. Two columns on rows that exist are enough, and the
   audit row records every change with who and when.

6. **The ops service connects with its own least-privilege database login.** A Postgres role
   `pa_ops`, granted exactly what the command functions and the sweep do (contract B13, as
   the review stack narrowed it on 2026-11-17): `USAGE` on the schema with no `CREATE`;
   `SELECT, INSERT` and column-level `UPDATE` on `app_user` and `organisation`; `SELECT` on
   `organisation_domain`; `SELECT` and column-level `UPDATE` on `waitlist_entry` (the two stamp
   columns); `SELECT, INSERT` on `ops_action`; `SELECT` and column-level `UPDATE` on `task` and
   `project`; `SELECT, DELETE` on `project_membership` (moving a person severs their cross-owner
   memberships); `SELECT, INSERT, DELETE` on `cohort` and `cohort_member` and `UPDATE` on the
   seven cohort detail and quota columns (B14); `UPDATE (rejected_at)` and `DELETE` on
   `waitlist_entry`, with a `BEFORE DELETE` trigger that refuses this login's delete of a row
   that is not rejected (B15; amended at the review stack, 2026-11-18, contract revision 4.1);
   nothing on `capability_run`, `alembic_version` or any other
   table. A `BEFORE INSERT OR UPDATE` trigger on `app_user` refuses this login setting
   `is_admin` or `is_ops` to true, by an update or by inserting a row that already carries the
   flag. A test reads the grants back from the catalogue and compares them to this list. The grants live in a migration so a reviewer can read them, a later migration that
   gives the ops service a new table extends them in the same migration, and a test logs in as
   `pa_ops` with a password and checks both what succeeds and what is refused. The password
   is a generated secret in Secrets Manager; the deploy script sets it after migrations and
   before the ops service starts. The database now refuses what the contract's prose used to
   promise.

   *Rejected:* the master login for both services. A fault in the ops service could then touch
   run and report data.

7. **Self-signup is a sweep in the ops service, for listed domains only, and the public form
   is unchanged.** `organisation_domain` maps a domain to an organisation (one row for now:
   `nesta.org.uk` → Nesta; domains are added by CLI, not created automatically). With the
   self-signup flag true, the ops-mode lifespan runs one loop every 60 seconds that turns
   unstamped waitlist rows with a listed domain (exact match on the lower-cased part after `@`,
   no subdomains) into accounts through one idempotent ensure-account command, oldest first,
   at most `max_per_hour` per hour (default 100 since 2026-11-19; was 20) counted from the audit table. The public
   `POST /api/v1/waitlist` route and its response are byte-identical for a listed and an
   unlisted domain, so the form still reveals nothing. The public API never gains a Cognito
   permission.

   **The abuse ceiling, stated honestly (contract C4).** The form is public, so anyone can
   submit addresses they do not own, and the invitation is sent before mailbox ownership is
   proved; ownership is proved only when the invitation is used. The ceiling: one invitation
   per distinct address ever (unique email, permanent stamp), at most `max_per_hour` per hour
   across all rows, only to addresses in a listed domain, and a one-hour 429 cooldown on
   resend. The honeypot stays. **Ordering rule:** production does not set the self-signup flag
   true before 064b's WAF rate rule is live; staging may run it earlier for testing.

   *Rejected:* creating an organisation from a new domain automatically. A listed domain is a
   decision someone made, so the organisation exists before the row does.

8. **Cognito sends through SES with branded templates, switched per environment.**
   `email.enabled` in `pa_config.json` moves the pool to DEVELOPER sending through the
   environment's own identity; the invitation and verification templates are HTML files under
   `infra/email/` applied only with the SES sender, because the research could not confirm
   custom templates work with the default sender. Rollback is `email.enabled` false and a
   deploy. Nesta's shared SES account cannot carry this mail (fact 2), and the Tech Team accepts
   the project accounts owning their identities.

## Alternatives considered

- **Email two-step sign-in on the ops host now.** Deferred to a later 064 slice, after SES is
  live; until then a stolen laptop on the office network can use the ops pages until the
  session expires or the person is offboarded. Accepted for an internal tool behind an
  address allowlist.
- **An ops page that onboards ops users.** Rejected: granting the ops flag stays a terminal
  action (decision 3), because it is rare and should be deliberate.
- **`gov.uk` and other domains.** Deferred; the domain table makes adding one a row, not a
  deploy.

## Consequences

- **One more server, always on**, at the smallest task size, about the cost of the Metabase
  server. The allowlist needs upkeep when the office network changes; working from home means
  the office VPN.
- **A change to the ops pages is a backend deploy**, because the image carries the bundle. For
  an internal tool used by a few people this is accepted. Ops users bookmark the address; the
  app has no link to it.
- **Deploy order changes:** build the ops pages, update infra, stop both services, migrate and
  sync the ops login, start the API, then the ops service. The same order applies to a
  downgrade, and no rollback drops a table while a service that reads it runs.
- **The administrator reader list stays closed**; the ops flag gets its own closed reader list
  and test. Decision 4 of ADR 0033 is amended as written in decision 3 above, not rewritten.
- **`docs/deferred.md`:** the SES entry is discharged, the admin-surface entry is reopened as
  done, and three seams are added: domains beyond `nesta.org.uk`, the domain table on the ops
  page, application-sent email.
- **Accepted limits recorded by the review stack (2026-11-17).** Cognito calls happen before
  the database commit, so a write that rolls back after Cognito answered can leave a sent
  invitation with no `invited_at` stamp, or a disabled account with a `failed` audit row;
  the next attempt lands on the idempotent branch. The `pa_ops` password travels to Postgres
  as a quoted literal in `ALTER ROLE`, which the server would log only if that statement
  failed under a verbose log setting. The sweep assumes one ops instance: the deploy script
  holds `desired_count` at 0 or 1 and the service rolls with no overlap. A request the sweep
  can never fulfil (an address the command or Cognito rejects) is terminal (`refused`) and
  shown as "Check" for an operator; failed attempts count against the hourly allowance, so
  a bad row cannot drive unbounded Cognito calls. The ops host sets `X-Frame-Options: DENY`.
  The ops service's engine hides bound parameters from error tracebacks.
- **Cohorts (owner, 2026-11-18, contract B14):** named groups of people, separate from
  organisations, managed on the ops pages only; `pa_ops` may create, edit and delete cohorts and
  their memberships. A cohort may set the two quotas; they apply after the person's own and
  before the organisation's, and in several cohorts the most recently joined that sets a
  limit wins. Feature versions per cohort are the next task.
- **Ruled by the owner (2026-11-18):** a sweep-created account keeps the form's name, and
  `max_per_hour` is 5 on production. The ops pages do not move single tasks or projects
  (that stays in the CLI), so `pa_ops` has no grant on `task.updated_at`.
- **Was open for the owner (2026-11-17):** whether a sweep-created account should take the
  waitlist row's name at all (anyone can type a colleague's address with any name; the name
  is never written onto an existing account) and whether an address that already has an
  account should be left for an operator instead of enrolled; and `max_per_hour` on
  production (20 today; 5 was suggested for the first weeks).

## Amendment (2026-11-19, task 066): deactivate, reactivate and organisation delete

The owner's first use of the staging ops pages showed that offboarding left no mark the
pages could show, and that re-adding the address left the login disabled. Task 066
([contract](../tasks/066-ops-deactivate/contract.md)) changes this:

- **Deactivate replaces offboard** (owner ruling B). It disables the login, signs the
  person out everywhere, clears the admin and ops roles, takes down their public links
  and sets the new `app_user.deactivated_at`. The person **keeps** their organisation,
  tasks, projects and cohorts. `user offboard` and `POST /people/offboard` are retired.
- **Reactivate** turns the login back on (`AdminEnableUser`) and clears the mark, with
  no role or link given back. No role can be granted while a person is deactivated.
- **Only an operator turns a login back on:** Reactivate, or Add person on that
  address, and then only after the organisation check passes. Waitlist approval and the
  self-signup sweep refuse a deactivated or disabled account. The sweep's outcome
  `deactivated` is terminal and shows as "Check".
- **Whether a login is disabled** is read from `AdminGetUser`, not from `ListUsers`
  (eventually consistent). A failed read fails the command.
- **The ops server's role has six Cognito actions:** the five of decision 7, plus
  `AdminEnableUser`.
- **`pa_ops`** gains `UPDATE (deactivated_at)` on `app_user` and `DELETE` on
  `organisation`. Delete refuses while any person, task, project or domain points at
  the organisation, and the foreign keys refuse as a backstop.
- **Accepted risk:** an access token issued before deactivation can read the
  organisation's shared work until it expires (up to 60 minutes). It is recorded in
  `docs/deferred.md`.

## Amendment (2026-11-25, task 071): invite links, cohorts at add, and two sweep rules

Approved by the owner (Karlis Kanders) on 2026-11-25 at the task 071 contract and plan
gates ([contract](../tasks/071-self-signup-staging/contract.md)). The task turns
self-signup on for staging. Production keeps the flag false.

- **Decision 7 gains a second way to an account: the invite link.** An operator makes a
  link for one organisation, its cohorts and 1 to 10 email domains, with a maximum number
  of uses and an expiry date. A request that arrives through the link gets an account from
  the sweep without an operator. This is for a pilot where only some people of a domain
  get access, so the domain is not listed.
- **The public route still reveals nothing.** `POST /api/v1/waitlist` accepts an optional
  `invite_code` and stores it. Its answer has the same status, fields and headers for a
  good, an unknown and a missing code. The public API never reads `invite_link` and never
  calls Cognito. Only the sweep checks a code.
- **The code travels in the fragment of the link** (`/#invite=…`), which a browser never
  sends to a server, so no CDN or load-balancer log holds it. It is stored as plain text,
  because an operator must be able to copy the link again. It is in no backend log line
  and no audit row.
- **Precedence.** A request with a redeemable code is redeemed through the link, also when
  its domain is listed. A code that is not redeemable is ignored: a listed-domain request
  still gets its normal account, and any other request waits and shows its reason on the
  Waitlist page. The sweep therefore also runs when no domain is listed.
- **The abuse ceiling of decision 7 is restated.** Invitations go only to addresses in a
  listed domain or in one of the domains of a valid invite link: one invitation for each
  address ever, at most `max_uses` for each link, at most `max_per_hour` each hour. A link
  holder can enter addresses of those domains that are not theirs, and can put the link's
  code on another person's waiting request; the result is an invitation to the mailbox
  owner and nothing else. A known limit (review, 2026-11-26, the owner accepted it): the
  public route cannot tell a real code from a made-up one, so anyone who knows a person's
  address can replace the valid code on that person's waiting request with a made-up one.
  A request in a listed domain still gets its account. A request in an unlisted domain
  then waits; the Waitlist page shows "code not recognised" and an operator approves it
  by hand.
- **One sweep tick at a time.** A tick holds one PostgreSQL advisory lock for its whole
  run; a second tick that finds it taken does nothing. Two ops tasks that overlap during a
  deploy cannot pass `max_per_hour` or `max_uses`. Operator actions do not take this lock.
- **A failed request waits 15 minutes before the next try.** Before, one request that kept
  failing was tried every tick and could spend 60 of the hour's cap. This is read from the
  audit rows the sweep already writes. It applies to listed-domain requests too.
- **Cohorts at Add person and at Approve.** Both routes take optional `cohort_ids`. The
  cohorts are resolved before any Cognito call, and the enrolment and the memberships are
  one database transaction. Adding many people from a CSV file uses a check route that
  writes nothing, then the one-person route for each person; there is no bulk-create route.
- **`pa_ops`** gains read and insert on `invite_link` and `invite_link_cohort`, update of
  `label`, `max_uses`, `expires_at` and `revoked_at` on `invite_link`, and update of
  `waitlist_entry.invite_link_id`, and delete on `invite_link`. No route deletes a link.
  The delete right has one use (review, 2026-11-26, the owner's ruling): Delete
  organisation removes the organisation's links that are revoked and have no uses, so a
  link that made no account does not keep an organisation for good. A link that is not
  revoked, or has a use, still blocks the delete.
- **The ops service always gets `PUBLIC_SITE_URL`**, set from the environment's `domain_name`,
  to build the link's address. It is the same setting announcement email uses for the public
  site, and the ops service does not start without it. It is not a secret.
- **Accepted limit.** Cognito is called before the database commit, as in the decisions
  above. If the write fails after Cognito made the account, the sweep tries the
  request again after the 15-minute wait for a failed request and completes it with no
  second invitation. If the link became full, expired or revoked in
  between, the request stays on the Waitlist page with its reason and an operator approves
  it by hand.
- **Rollback** is `self_signup.enabled` false and a deploy. The schema downgrade removes
  data and needs the owner's word.

*Rejected:* a code the public route checks (the answer would reveal which codes exist); a
link with no domain rule (an invitation could go to any address); one bulk-create route
(500 Cognito calls would pass the load balancer's 60-second limit and lose the per-person
outcome); a queue or a Lambda function in place of the 60-second loop (a new moving part
for a wait of at most one minute).

## Amendment (2026-12-08): self-signup on for production, off for staging

Asked for by the owner (Karlis Kanders) on 2026-12-08. `self_signup.enabled` becomes true
for production and false for staging. Staging had the switch on only to test the sweep and
the invite links (task 071), and that test is done. The ordering rule of decision 7 is met in
the committed config: production has the firewall on in block mode, with the rate rule of
task 064b. Production's `max_per_hour` goes from 5 to 100, the value staging ran with, so
that a launch message to two teams does not leave people waiting for an hour. The listed
domains are rows an operator adds with `org domain add`, not config.

When the switch goes on, the sweep also serves requests that were already waiting: every
request of a listed domain that has no account and that no operator rejected, oldest first.
An operator looks at the Requests page before the deploy and rejects the ones that must not
get an invitation.

## Amendment (2026-12-10): the switch and the domains move to the ops pages

Asked for by the owner (Karlis Kanders) on 2026-12-10: an operator turns self-signup on or
off, and manages the listed domains, on the ops pages.

- **The switch.** A one-row table, `self_signup_setting`, holds the operator's choice. With
  no row, `self_signup.enabled` from the committed config applies; once an operator has used
  the switch, the row wins, also after later deploys. The sweep loop now always runs on the
  ops service and reads the switch on each tick, so a change takes effect within a minute.
  This replaces the rollback above: turn the switch off on the page, with no deploy.
- **The domains.** `organisation_domain` gets an `enabled` column. A domain that is off stays
  listed and is not served. The page adds a domain (it starts off, so the operator sees how
  many requests wait before anyone gets an invitation), turns one on or off, and removes one.
- **The grants get wider.** The review of task 065 left the ops login with read access only
  on `organisation_domain`, because only the command line added domains. It now also has
  INSERT, DELETE and UPDATE of `enabled` there, and SELECT, INSERT and UPDATE on
  `self_signup_setting`. So a person with the ops role can open self-signup to every
  address of a domain. The guards: the domain's shape is checked, a short list of public
  email providers (gmail.com and the like) is refused, a new domain starts off,
  turning on asks for a confirmation that states how many requests get an invitation, the
  hourly cap still holds, and each write leaves an `ops_action` row.
- **Accepted limit.** Nothing checks who owns a domain, and the list of public providers is
  short, not complete. A sweep run that has started finishes after the switch goes off (at
  most one minute, within the hourly cap). There is no way back to "use the configured
  value" except deleting the row.

*Rejected:* the config as a ceiling over the switch (staging could then never be turned on
from the page, and the page would show a switch that does nothing); a switch kept in
memory (two ops tasks would disagree, and a restart would lose it).
