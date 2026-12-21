# Policy Atlas v3 — deployment

Operator runbook for `infra/`. `scripts/deploy.sh` remains the authoritative
deployment sequence. GitHub Actions invokes it for steady-state staging and
prod deploys; operators retain the Makefile entry points for first deploys
and recovery.

## 1. Overview

Four core CloudFormation stacks, plus a staging-only analytics stack:

| Stack | Region | Contents |
| --- | --- | --- |
| `PaV3NetworkStack` | `eu-west-2` | VPC, fck-nat, S3 gateway endpoint, shared ALB + wildcard ACM cert, NAT traffic alarm, alarm email topic, monthly budget, cost anomaly detection |
| `PaV3DatabaseStack` | `eu-west-2` | Aurora Postgres cluster (writer with its own parameter group, Postgres log group), generated credentials secret, `load_secret` Lambda, SSM jumpbox, writer surplus-credits alarm |
| `PaV3AppStack` | `eu-west-2` | ECS Fargate API service + migration task, document-ingest queue + Lambda function (§ 4, "The ingest function"), Cognito, S3 + CloudFront frontend, font bucket |
| `PaV3CertStack` | `us-east-1` | CloudFront's ACM certificate (AWS requires this region for CloudFront certs) |
| `PaV3AnalyticsStack` (staging only) | `eu-west-2` | Metabase Fargate service, dedicated RDS PostgreSQL application database, secrets, shared-ALB route + DNS |

The stacks synth from `infra/app.py`, driven by `-c env_name=<env>` and, on first
deploy only, `-c stage=network|all`. `scripts/deploy.sh` wraps `cdk deploy` of the
eu-west-2 stacks plus `PaV3CertStack`, and owns the imperative steps
CloudFormation can't: migration task invocation, frontend build/sync/invalidation,
font injection.

**Public/private boundary (repo is public, AGPL-3.0):** CDK code and the
`*_config.json` files (`network_config.json`, `db_config.json`, `pa_config.json`,
and `metabase_config.json`)
are committed. The AWS account id is never committed — `app.py` reads it from
`CDK_DEFAULT_ACCOUNT` at synth/deploy time. `infra/cdk.context.json` is gitignored
(it caches `from_lookup` results, including the account id). Secrets live only in
AWS Secrets Manager, referenced by name — never in code, config JSON, or CDK
context. No IP allowlists or similar operationally sensitive values are committed
anywhere.

> `scripts/deploy.sh` is the authoritative sequence — on any discrepancy between
> this file and the script, the script wins. Modes: `check` (read-only committed
> config preflight), `bootstrap` (first deploy, gates A/B), and `update` (steady
> state). Use the Makefile entry points rather than invoking it directly.
>
> **One deploy at a time per environment.** GitHub Actions serializes each
> environment and never cancels an active deploy. There is no cross-system lock:
> a local `deploy.sh` can still interleave with Actions, so coordinate local
> recovery/bootstrap work human-to-human (deferred: see `docs/deferred.md` § Infrastructure and deployment).

### GitHub Actions, Environments, and AWS OIDC

Two workflows automate only steady-state updates:

| Workflow | Trigger | Ref deployed | GitHub Environment |
| --- | --- | --- | --- |
| `deploy-staging.yml` | automatically when `verify` passes on a push to `dev`, or an engineer runs `workflow_dispatch` from `dev` | the commit `verify` passed (or the dispatch SHA), accepted only from `dev` | `staging` |
| `deploy-production.yml` | engineer runs `workflow_dispatch` from `main` with a new `vX.Y.Z` version | the tip of `main`, accepted only when it is in `dev` history | `prod` |

`dev` remains the repository default branch. Pull requests, continuous
integration, and staging deploys stay on `dev`. Every merge to `dev` that passes
`verify` redeploys staging, which briefly stops the staging API while
migrations run.

`main` is the production branch only, and pushing to it deploys nothing. A
ruleset blocks force-pushes and deletion, so `main` only ever moves forward. To
release:

1. Pick the `dev` commit that is working on staging (usually the latest
   successful **deploy staging** run).
2. Move `main` forward to it: `git fetch origin && git push origin <commit>:main`.
   Pull requests into `main` are not used: every GitHub merge method creates a
   commit that is not in `dev` history, which the workflow would refuse.
3. Run **deploy production** from `main` in the Actions tab, entering a new
   version such as `v1.4.0`
   (`gh workflow run deploy-production.yml --ref main -f version=v1.4.0`).
4. A `prod` reviewer other than the person who started the run approves it.

The workflow refuses any other branch, any `main` commit that is not already in
`dev` history, and any version that is not `vX.Y.Z` or is already a tag. These
checks run before the deploy, so a mistake fails before the API is stopped.
After a successful deploy, a separate job tags the commit with the version and
publishes a GitHub Release with generated notes listing the merged pull
requests. If only that job fails, the deploy has already happened: re-run the
failed job rather than the whole workflow.

A failed configuration/ref validation job never reaches the protected Environment
and never requests an OIDC token. Deploy jobs have only `contents: read` and
`id-token: write`. The release job has only `contents: write` and never receives
AWS credentials. Concurrency queues a later deployment and deliberately does not
cancel the active stop→migrate→scale→publish sequence.

Create protected GitHub Environments named exactly `staging` and `prod`.
Each needs these Environment **secrets** (not repository variables or committed
values):

- `AWS_ROLE_ARN` — ARN of that environment's OIDC deployment role.
- `AWS_ACCOUNT_ID` — expected account; passed to CDK and used by the credential
  action's confused-deputy check. Account IDs are masked in logs.

Set each IAM role's maximum session duration to at least two hours. Workflows ask
for a two-hour credential and cap the job at 90 minutes, so a role left at AWS's
one-hour default fails during credential setup instead of expiring partway through
an outage-sensitive deploy.

Restrict `staging` deployment branches to `dev`. Restrict `prod` deployment
branches to `main`, require a reviewer for prod, and enable "prevent
self-review" so the person who starts a release cannot approve it. These restrictions are
security controls, not just UI: an environment-based GitHub OIDC token has a
subject naming the Environment rather than its branch or tag. The workflow
performs a second ref check in code.

Create GitHub's OIDC provider in each AWS account with URL
`https://token.actions.githubusercontent.com` and audience `sts.amazonaws.com`.
Use one role per account/environment. Its trust policy must bind both audience and
the exact Environment subject (replace placeholders; do not commit the result):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {
      "Federated": "arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com"
    },
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": {
        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
        "token.actions.githubusercontent.com:sub": "repo:nestauk/policy_atlas:environment:<staging-or-prod>"
      }
    }
  }]
}
```

The example shows this existing repository's default subject shape. If the GitHub
organisation opts into immutable organisation/repository IDs or a custom OIDC
subject template, inspect the issued claims and bind the role to that exact subject
instead. Do not replace the exact match with a repository-wide wildcard.

The role needs the permissions already required by this runbook: use the CDK
bootstrap deploy/file/image roles; read the named deploy SSM parameters and app
secret metadata; run/inspect the migration task; update/inspect the ECS service;
sync the two deployment buckets; create/wait for the CloudFront invalidation;
list the account's WAF API keys (`wafv2:ListAPIKeys`, read-only; task 064b, so the
deploy can give the frontend its CAPTCHA settings, see § 4 "The firewall"); and
the tightly conditioned `iam:PassRole` grant below. Scope these permissions to the
environment's account and v3 resources. Do not add static AWS access-key secrets.

**Account isolation:** current v3 stack names, physical resource names, and
`/policy_atlas_v3/*` SSM namespace are fixed. Staging and prod therefore
must target separate AWS accounts. Supporting both in one account requires a
separate namespacing design, not a workflow-variable change.

**Prod is intentionally fail-closed today.** Add reviewed `prod`
entries to `network_config.json`, `db_config.json`, and `pa_config.json` before
enabling releases. The values include its domain, globally unique Cognito domain
prefix, app-secret name, region, and capacity. Until then:

```bash
make deploy-check DEPLOY_ENV=prod
```

fails before GitHub requests prod approval or AWS credentials. Never point
the prod workflow at the `staging` config as a workaround.

## 2. First-deploy preconditions (gate A)

Before the first `cdk deploy` of any kind, all of the following must hold.

The first deployment is intentionally not release-triggered: satisfy this section
and run `make deploy-bootstrap DEPLOY_ENV=<environment>` from an attended operator
session. Once gate B passes, GitHub Actions owns steady-state `deploy-update` runs.

1. **NS delegation live.**

   ```bash
   dig NS v3.policyatlas.uk +short
   ```

   Must return the Route53 nameservers for the `v3.policyatlas.uk` hosted zone
   (looked up by name, never created by the stack). This gates **both**
   DNS-validated ACM certificates: the ALB's regional wildcard cert in
   `eu-west-2` and the CloudFront cert in `us-east-1` each wait on public
   resolution of their validation CNAMEs and hang without it.

2. **`cdk bootstrap` present in both regions used:**

   ```bash
   cdk bootstrap aws://$CDK_DEFAULT_ACCOUNT/eu-west-2
   cdk bootstrap aws://$CDK_DEFAULT_ACCOUNT/us-east-1
   ```

   (`us-east-1` is needed solely for `PaV3CertStack`.) Bootstrapping creates
   IAM roles, so it needs an IAM-capable principal — **PowerUserAccess cannot
   run it** (E.1 finding, 2026-07-28). Day-to-day deploys work under
   PowerUser because CloudFormation executes through the bootstrap roles.

3. **Deploying principal can pass the ECS task roles.** The migration step
   (`aws ecs run-task`) requires `iam:PassRole` on the task and execution
   roles, which PowerUserAccess denies. The operator's permission set needs
   (E.1 finding, same date):

   ```json
   {
     "Effect": "Allow",
     "Action": "iam:PassRole",
     "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/PaV3AppStack-*",
     "Condition": { "StringEquals": { "iam:PassedToService": "ecs-tasks.amazonaws.com" } }
   }
   ```

4. **App secret provisioned.** Secrets Manager secret `policy_atlas_v3/app`
   must exist with exactly these JSON keys (see § 5 for consumers):
   - `LANGFUSE_HOST`
   - `LANGFUSE_PUBLIC_KEY`
   - `LANGFUSE_SECRET_KEY`
   - `OPENAI_API_KEY`
   - `OPENALEX_API_KEY`
   - `OPENALEX_EMAIL`
   - `OVERTON_API_KEY`
   - `AWS_BEARER_TOKEN_BEDROCK`: needed only where an environment's
     `backend.model_route` in `pa_config.json` is a Bedrock route and it sets no
     `backend.bedrock_key_source` (that is, `stored`; § 5, Switching to Bedrock);
     ECS (AWS's container service) refuses to start a task that names a missing
     field. Staging and production set `role` and do not read it; keep the field
     for a switch back (§ 4, "The services' Bedrock key").
   - `POSTHOG_PROJECT_TOKEN`: needed only once an environment's `posthog_host` is
     set in `pa_config.json` (see `docs/posthog.md`, "On staging and production").
     The deploy reads the field before it changes anything, and stops if the field
     is missing.

5. **`CDK_DEFAULT_ACCOUNT` exported** in the operator's shell:

   ```bash
   export CDK_DEFAULT_ACCOUNT=<account-id>
   ```

6. **Metabase UI allowlist provisioned in Parameter Store (staging only).**
   Create `/policy_atlas_v3/metabase/allowed_cidrs` in `eu-west-2` as a standard
   `StringList` before deploying the analytics stack:

   ```bash
   aws ssm put-parameter \
     --region eu-west-2 \
     --name /policy_atlas_v3/metabase/allowed_cidrs \
     --type StringList \
     --value '<cidr-1>,<cidr-2>' \
     --overwrite
   ```

   Supply one to eight canonical **IPv4** CIDRs, separated by commas with no
   spaces. An ALB rule holds at most five condition values and the hostname
   takes one, so the deploy splits the list into one listener rule per four
   CIDRs (priorities 20 and 21). Changing the number of CIDRs takes effect on
   the next deploy, like any other allowlist edit. IPv6 entries are rejected: the shared ALB is IPv4-only (IPv4 security
   group ingress, an `A` alias record, default address type), so an IPv6 entry
   could never match a client and an IPv6-only list would lock everyone out
   with a silent 404. Universal `/0` ranges are rejected because they do not
   form an allowlist. The deployment validates the type and CIDRs without
   printing their values; failures name the entry's position, not its address.
   The ALB compares the address that connects directly to it, not
   `X-Forwarded-For`; for users behind a VPN or proxy, allowlist its egress
   CIDR.

   **How a change reaches the ALB rule.** The synthesized template carries only
   the parameter *name*, as an `AWS::SSM::Parameter::Value<List<String>>`
   template parameter; CloudFormation resolves the value at every stack
   create/update ("use previous value" keeps the key, not the value), and the
   pinned CDK CLI never skips a stack whose template carries an SSM-typed
   parameter, even when the template itself is unchanged. So editing the
   parameter alone changes nothing — a removed address keeps access until the
   next deploy — and the normal staging deployment (`make deploy-update
   DEPLOY_ENV=staging`) is what applies it. Rather than rely on that CLI
   behaviour, `deploy.sh` verifies it: after `cdk deploy` it reads the live rule
   on the shared HTTPS listener and fails the deploy if the rule's source-IP set
   differs from the parameter (`elasticloadbalancing:DescribeRules` is required
   by the deploy role). To confirm the effect by hand, look at the analytics
   stack's **Parameters** tab in CloudFormation: it shows the resolved value the
   rule was last deployed with.

7. **WAF CAPTCHA API key created (task 064b; only where `backend.waf.captcha` is
   `true` in `pa_config.json`).** The firewall's CAPTCHA puzzle needs a public
   key that belongs to the AWS account and region, not to the stack, and that
   is created once by hand:

   ```bash
   aws wafv2 create-api-key --scope REGIONAL --region eu-west-2 \
     --token-domains <domain_name>
   ```

   `<domain_name>` is the environment's `domain_name` in `pa_config.json`
   (`v3.policyatlas.uk` on staging, `policyatlas.uk` in production). A key
   cannot be changed afterwards; a new domain needs a new key. The deploy
   script only *lists* keys and takes the one whose token domains equal
   `[<domain_name>]`; with none it stops before touching AWS state and prints
   this command. The key and the script URL it comes with are public by
   design (they ship in the browser bundle), so they are not secrets. See § 4
   "The firewall".

## 3. First deploy (staged bootstrap)

Bootstrap is staged, not circular: `Vpc.from_lookup` in the consumer stacks is a
synth-time context query and must not run before the VPC exists.

1. **Network stack alone:**

   ```bash
   cdk deploy -c env_name=staging -c stage=network PaV3NetworkStack
   ```

2. **All remaining stacks:**

   ```bash
   cdk deploy -c env_name=staging -c stage=all --all
   ```

   The API service starts at one process (its autoscaling range); the worker
   service is created at 0. The database is still empty, so `deploy.sh` then
   takes the first-deploy path of § 4, which stops the API before it migrates.

3. **Gate B** (now satisfiable, since the buckets/pool exist). On a genuinely
   fresh account `deploy.sh bootstrap` deliberately fails loud at this gate —
   the bucket and pool cannot be populated before they exist. Perform the two
   actions below, then rerun `deploy.sh bootstrap` (the stack deploys are
   no-ops on the rerun):
   - Upload font binaries to the fonts bucket (never commit them — see § 7).
   - Create at least one operator Cognito user:

     ```bash
     POOL_ID=$(aws ssm get-parameter --name /policy_atlas_v3/auth/user_pool_id \
       --query Parameter.Value --output text)
     aws cognito-idp admin-create-user \
       --user-pool-id "$POOL_ID" \
       --username <user-email> \
       --user-attributes Name=email,Value=<user-email> Name=email_verified,Value=true \
       --desired-delivery-mediums EMAIL
     ```

     (Self-signup is disabled — operator-created users only, for the migration
     window.)

     Day-to-day, use the operator CLI instead of the raw call. With `ORG` it
     creates the account and enrols it (task 033). Without `ORG` it creates the
     account and an identity row in no organisation, including the address, so
     the person can be found later. A later `user enrol` places them. The make
     wrappers own the setup (session
     check, pool id from SSM, DB credentials, the § 6 tunnel opened or reused):

     ```bash
     export PA_OPS_ACCOUNT_STAGING=<account id>   # operator-asserted, never derived
     make user-create ENV=staging EMAIL=<user-email> NAME="<name>" ORG="<organisation>"
     make user-create ENV=staging EMAIL=<user-email> NAME="<name>"   # no organisation
     ```

     The direct form remains equivalent (the wrappers only forward to it):

     ```bash
     export PA_OPS_USER_POOL_STAGING=$(aws ssm get-parameter \
       --name /policy_atlas_v3/auth/user_pool_id --query Parameter.Value --output text)
     # DATABASE_URL points at the § 6 tunnel
     uv run python -m policy_atlas.ops --env staging user create \
       --email <user-email> --display-name "<name>" [--org "<organisation>"]
     ```

     The CLI verifies that the AWS account and user pool it resolved match the
     database on the far end of the tunnel before it writes anything, and it
     takes **no password**: Cognito emails the invitation. The former
     `make staging-user` / `make prod-user` / `make cognito-user` targets are
     **deleted** — they suppressed the invitation, set a password from argv, and
     left the account unenrolled. For prod, use `ENV=prod` and
     `PA_OPS_ACCOUNT_PROD` with the make wrappers (`--env prod` and the
     `PA_OPS_*_PROD` variables with the direct form) and prod-account
     credentials, not `AWS_PROFILE=pa-dev`.

     **When the invitation email does not arrive**, add `INVITE=manual` (CLI:
     `--invite manual`): the email is
     suppressed and the CLI **mints** a single-use temporary password, printed
     once for out-of-band handover — the person sets their own at first
     sign-in (`FORCE_CHANGE_PASSWORD`, 30-day validity). The CLI still accepts
     no password from anyone, and the mode needs no IAM beyond
     `AdminCreateUser`. If that password expires or is lost before first
     sign-in, `make user-reissue ENV=<env> EMAIL=<user-email>` mints and prints
     a replacement on the same terms (needs `AdminSetUserPassword`, and
     `AdminGetUser` to check that the account is not deactivated). The same
     command resets the password of an account that has already signed in: the
     account gets a temporary password that must be changed at the next sign-in.
     Until that sign-in, expect "Forgot password" not to work for the account
     (Cognito is known to refuse a reset in that state; not yet checked on our
     pool), so a lost temporary password needs another reissue. A deactivated account is refused: reactivate it first.
     Use it for an address with no mailbox (a shared test account, for example).
     A person with a working mailbox should use "Forgot password" on the sign-in
     page instead. SES-backed pool email is now in
     place through task 065; see [Pool email through SES (task 065)](#pool-email-through-ses-task-065).

     **Removing a person's access (task 064a, Q10; task 066).** `user de-enrol`
     changes the database only: the person's Cognito account still signs in and
     their public links stay public. `user deactivate` is the command to use when
     someone leaves (it replaced `user offboard` in task 066). The ops pages have
     the same action as "Deactivate…" on People.

     ```bash
     export PA_OPS_ACCOUNT_STAGING=<account id>   # operator-asserted, never derived
     make user-deactivate ENV=staging EMAIL=<user-email>
     # or: make user-deactivate ENV=staging SUB=<cognito-subject>
     # to undo: make user-reactivate ENV=staging EMAIL=<user-email>
     ```

     Deactivate runs these steps in this order and prints each one: (1) in Cognito,
     disable the account and revoke its refresh tokens (`AdminDisableUser`,
     `AdminUserGlobalSignOut`), so the person cannot sign in again or renew a
     session; (2) in the database, set `app_user.deactivated_at`, clear the
     admin and ops roles (each removal writes the same trace line as `admin
     revoke`), and set every task they own to not public, so their share links
     stop working. **The person keeps their organisation, tasks, projects and
     cohorts** (owner ruling, 2026-11-19), so `user reactivate` is a clean undo:
     it turns the login back on (`AdminEnableUser`) and clears the mark, but does
     not give back a role or a public link. No role can be granted while a person
     is deactivated. Adding a deactivated address again from the ops pages
     reactivates it; approving their waitlist request, or the self-signup sweep,
     refuses instead. Cognito goes first on purpose: if the database step fails,
     the account is already disabled and running the command again finishes the
     rest. Two things it cannot do: an access token already issued stays valid
     for up to 60 minutes (and, with the organisation kept, can read the
     organisation's shared work in that window), and a progress stream that is
     open when the command runs stays open until the run ends.

     **Deleting an organisation (task 066).** `org delete --org <name>` or
     "Delete…" on the Organisations page. It works only when no person, task,
     project or signup domain points at the organisation, and otherwise says
     what is still there.

     With `email.enabled` false the invitation goes through the `COGNITO_DEFAULT`
     sender, which is capped at 50 messages a day; with it true it goes through
     SES (see [Pool email through SES (task 065)](#pool-email-through-ses-task-065)).
     Either way it needs a real deliverable mailbox.

4. **The first-deploy path of § 4** — stop the API, publish the frontend
   (`vite build` with `VITE_*` baked at build time → `aws s3 sync` →
   CloudFront invalidation), run the migration task (`alembic upgrade head`, a
   one-shot ECS task from `PaV3MigrateStack` with a fail-loud wait on its exit
   code) and the take-over, then start the services by putting their
   autoscaling ranges back.

### Staging Metabase first-admin setup

`pa_config.json` enables `PaV3AnalyticsStack` only for staging. Its application
database is deliberately separate from the Policy Atlas database. The service
runs one task in private subnets and is exposed only through the shared ALB at
`https://metabase.v3.policyatlas.uk`.

That hostname's listener rule also requires a source match from the SSM-backed
allowlist. This restriction applies only to the Metabase route; the Policy Atlas
web application and API listener rules are unchanged. A non-matching address
falls through to the shared listener's default response and is never forwarded
to the Metabase target group.

Treat the initial setup as an attended operation: open that address as soon as
the analytics stack reports healthy and create the staging administrator. Until
that account exists, Metabase's first-user setup surface is reachable through the
public staging hostname. Do not leave a first deployment unattended.

Do **not** add the Policy Atlas production/application database with its owner
credentials. This stack creates network reachability only. Source onboarding
requires a separately reviewed, least-privilege login restricted to curated
owner-safe analytics views (or equivalent row-level controls), stored in Secrets
Manager. Configure that connection with SSL after the data-access change is
approved. The Metabase connection-details encryption key is retained in Secrets
Manager because losing or replacing it makes stored source credentials
unreadable. The secret has a CloudFormation-generated name (no fixed name), so
`cdk destroy` followed by a redeploy creates a fresh key rather than failing on
a name collision with the retained one. That fresh key cannot read a database
restored from the destroyed instance's snapshot: to restore, copy the retained
secret's value into the new secret (`aws secretsmanager put-secret-value`)
before the service first starts against the restored database, then delete the
orphaned secret. With no data source connected yet, a lost key costs only the
re-entry of source credentials.

### Pool email through SES (task 065)

Check production access before enabling the sender:

```bash
aws sesv2 get-account --region eu-west-2
```

Confirm `ProductionAccessEnabled` is true. Verify the SES identity first,
then obtain production access, set `email.enabled` to true in
`pa_config.json`, and deploy. The daily sending limit is SES's own
`SendQuota`, returned by the same command. Use `--invite manual` only as
the fallback when an invitation email does not arrive.

### The ops service (task 065)

The ops service is a second ECS (Elastic Container Service) service built from
the same image as the API. It serves the ops pages and the `/api/v1/ops/*`
routes, and nothing else. The load balancer lets in only allowlisted addresses.

**The ops address.** `https://ops.<domain>`, from `ops.subdomain` in
`pa_config.json` (staging: `https://ops.v3.policyatlas.uk`).

**The allowlist parameter.** `/policy_atlas_v3/ops/allowed_cidrs` in Parameter
Store (the AWS settings store). A CIDR (Classless Inter-Domain Routing) range is
an address block such as `203.0.113.0/24`. The parameter is a `StringList` of up
to 8 IPv4 CIDRs, checked by the same validator as Metabase's. Create it by hand
before the first deploy; the deploy fails loudly if it is missing or invalid.

**The ops database secret.** `policy_atlas_v3/ops_db` in Secrets Manager.
CDK (Cloud Development Kit) generates it with the username `pa_ops` and a random
password. The migration task writes `db_connection_string` into it after every
migration, so the ops service always logs in as the restricted `pa_ops`
database role.

**First-deploy order.**

1. Create the allowlist parameter.
2. Deploy with `ops.desired_count` set to 1. One deploy is enough: the template
   always creates the service with no tasks, and `deploy.sh` starts it only
   after the migration and the ops database login check.
3. Grant the first ops role from your machine:

   ```bash
   export PA_OPS_ACCOUNT_STAGING=<account id>   # operator-asserted, never derived
   make ops-grant ENV=staging EMAIL=<email>
   ```

   Only the CLI can grant `is_ops`; no web page can. Until this step the pages
   run but nobody can use them.

**Self-signup.** There are two places that say whether self-signup is on:

- `self_signup.enabled` in `pa_config.json` is the start value: true on
  production and false on staging.
- The switch on the ops pages (People, then "Self-signup"). Once an operator has
  used it, its value replaces the one in `pa_config.json`, also after later
  deploys. The page shows the value in force.

The same page lists the email domains. An operator adds a domain there (it
starts off), turns each domain on or off, and removes one. The command line
does the same with `org-domain-add` (the domain starts on).

`pa_config.json` also sets the hourly cap
(`max_per_hour` caps the invitations the sweep sends, and its failed attempts, per hour; an enrolment of an existing account sends nothing and is not capped). Before switching it on in an environment, make sure each
organisation exists and has its domain (one `org-domain-add` for each domain):

```bash
export PA_OPS_ACCOUNT_PROD=<account id>   # operator-asserted, never derived
make org-create ENV=prod NAME=Nesta
make org-domain-add ENV=prod DOMAIN=nesta.org.uk ORG=Nesta
```

Then turn the switch on (the ops page, or `enabled` true and a deploy where no
operator has used the switch yet). On production, do this only after the
WAF (web application firewall) rate rule from task 064b is live. The sweep also
serves requests that were already waiting when it starts: look at the Requests
page first and reject the ones that must not get an invitation.

**Invite links.** An operator makes an invite link on the ops pages ("Invite
links"): one organisation, optional cohorts, 1 to 10 email domains, a maximum
number of uses and an end date. A person who uses Request access through the
link gets an account without an operator. Things to know:

- Links work only where self-signup is on (see above). With the switch off, a request that carries a code waits on the
  Requests page like any other.
- The ops service builds the link's web address from `PUBLIC_SITE_URL`, which
  the infrastructure code sets to `https://{domain_name}` on the ops container.
  The ops service does not start without it.
- A request from a listed domain still gets its account when its link is
  revoked, expired, full or unknown: it joins the listed organisation, not the
  link's.
- A request that fails for a passing reason (a Cognito throttle, an outage)
  waits 15 minutes before the next try. Only one sweep run works at a time, also
  when two ops tasks overlap during a deploy.
- `max_per_hour` covers link accounts and listed-domain accounts together.
- To stop one link, use Revoke on the page. To stop all of them, turn
  self-signup off on the "Self-signup" page. This also stops the listed domains.
- A link is never deleted from the page. Delete organisation removes the
  organisation's links that are revoked and have no uses; any other link makes
  it refuse.
- "Many from a file" on Add person never turns a deactivated person back on. It
  lists them as not added; add such a person with "One person" if you mean it.

**Rollback, one step at a time.**

- Email (SES): set `email.enabled` to false and deploy. The pool goes back to
  the default sender and templates.
- Ops service: set `ops.desired_count` to 0 and deploy. If the schema must go
  too, stop both services first, then run `alembic downgrade b1e7c3a9d5f2` (the
  revision before task 065). It removes all three 065 migrations, newest first:
  the first-sign-in and rejected-request columns, the cohort tables, then
  `is_ops`, `invited_at`, the four quota columns, `ops_action`, the domain table,
  the waitlist stamp columns, the trigger and the `pa_ops` role. The public API
  reads the quota and cohort tables and writes the first-sign-in column, so it
  must be stopped, and the API image you start afterwards must be one from
  before task 065.
- Self-signup and invite links: turn self-signup off on the ops "Self-signup"
  page. It takes effect within a minute, with no deploy. (Setting
  `self_signup.enabled` to false and deploying works only while no operator has
  used the switch.)
  The sweep stops, so listed domains and invite links both stop making
  accounts. Requests keep arriving and wait. The 065 schema is removed only by
  the full downgrade above.
- Invite-link schema (last resort, **destroys data**: every link, every stored
  code, and the record of which link made which account; ask the owner first):
  stop both services, run `alembic downgrade 4a1927bf42cf` (the revision before
  the invite-link migration `9c5cdd050525`; downgrade any later migration
  first), then start an image from before invite links. A code rollback alone
  needs no downgrade: the new columns are nullable and older code does not
  name them.

A rollback never drops a table while a service that reads it is running.

## 4. Steady-state deploys: three services, three paths

Policy Atlas runs three long-lived services from one image: the **API** (web
requests), the **workers** (they walk runs taken from the queue) and **ops**
(the operator pages). A setting in `pa_config.json`, `worker_mode`, says where
runs are walked: `in_process` (inside the API process; the worker service is
held at zero) or `service` (in the worker service; the API then runs no walk
and is smaller, 1 vCPU and 2 GiB). Both environments run `service`, with
resume (`run_resume`), database notices (`events_notify`) and automatic
rollback (`auto_rollback`) on. Only the first deploy of the run queue needs
them off (below). An environment that runs more than one worker needs a run
ceiling ("The run ceiling and more than one worker", in § 4 below).

**Autoscaling owns the counts.** The templates set no count for the API and
the workers (the worker service is pinned at 0 only while it is unused).
Application Auto Scaling, AWS's service that adds and removes copies of a
service, keeps each between a smallest and a largest count from config
(`backend.min_count`/`max_count`, `worker.min_count`/`max_count`):

| Service | Grows on | Worker mode `in_process` | Worker mode `service` |
|---|---|---|---|
| API | processor load, aim 60%; one process removed at most every 10 minutes | 1 to 1 | config, both environments 1 to 2 |
| Workers | `RunsPerLiveWorker` (runs queued or running ÷ live workers, a metric the app publishes; namespace `PolicyAtlas`, dimension `Environment`), aim 80% of `run_executor_max` (4 of 5) | 0 to 0 | config: staging 1 to 3; production 1 to 6 |
| Ops | no autoscaling: the template pins 0, `deploy.sh` sets `ops.desired_count` | — | — |

A worker that holds runs turns on ECS task protection (a flag that stops ECS
from stopping that task), so scaling in removes only idle workers, and a deploy
leaves an old worker running until it has finished or its drain time
(`drain_seconds`: 1,800 s production, 300 s staging) is up. As built, in the app:

- **Protection.** A worker holding at least one run asks the ECS agent on its
  own host for 15 minutes of protection and asks again every 5 minutes; when it
  holds none, it turns protection off. A failed or refused call is logged
  (`worker.protection_failed`, `worker.protection_refused`) and tried again 10 s
  later; it never stops the worker. Only the worker service does this (the API
  never protects itself), and only where ECS sets `ECS_AGENT_URI`.
- **Drain.** Every 10 s a worker looks at the other workers' rows. When a worker
  of a newer release is alive, it takes no new run, marks its own row
  `draining`, and protects itself no longer than the drain time. When the drain
  time is up it tells its runs to stop at their step end; each goes back to the
  queue whole (with `run_resume` on) and a new worker goes on from its last
  finished step. If the newer release has gone for 60 s (a rollback), the old
  worker takes runs again.
- **Stop signal** (ECS sends it when protection has ended, at scale-in of an
  idle worker, or at a full-stop deploy). The process takes no new run, tells
  its runs to stop at their step end and waits up to 90 s for them, then stops.
  A run still inside its step then is given up with the process: another worker
  takes it at once and repeats that step (with `run_resume` off it ends
  `interrupted`). ECS kills the container 120 s after the signal.
- **API** (worker mode `in_process`): the same stop at a step end when the web
  server stops. The server has 100 s to close its connections
  (`--timeout-graceful-shutdown 100`), inside the 120 s stop time.

**Which path a deploy takes.** Every Alembic migration file states, as a
module-level line, whether the release *before* it can run on the schema it
leaves:

```python
compatible_with_previous = True   # or False; a file that says nothing counts as False
```

Before anything changes, `deploy.sh update` deploys the small migration stack
(`PaV3MigrateStack`, only the migration task definition) so the new image's
migrations are in place, then runs `scripts/deploy_path_check.py` in a one-off
task from it. That script compares the database's current revision with the
new migrations and answers with its exit code:

| Answer | When | Path |
|---|---|---|
| 0 | every migration the database has not run says `True` (or there is none) | rolling |
| 10 | at least one says `False` or says nothing, or "no claims" is still set (an earlier full stop did not finish) | full stop |
| 20 | the database has no `deploy_state` table (the running release predates the run queue), or the table has no row (the first deploy's take-over has not finished) | first deploy |

Every path starts the same way: the CAPTCHA and PostHog values are looked up,
the ops allowlist is checked and the ops pages are built, all before AWS
changes (a missing key or permission changes nothing). `RELEASE`, the release
number the image carries, must be set: the workflows pass their run number,
which only grows; from a laptop, pass a number above the one running
(`RELEASE=<n> make deploy-update DEPLOY_ENV=staging`).

**Rolling path** (the release that is running keeps serving):

1. Wait until the worker tasks all run one release (at most two releases ever
   run side by side), up to the drain time plus 5 minutes.
2. Run the migration.
3. `cdk deploy --all`. CloudFormation rolls the API (in `service` mode: new
   processes start before the old ones stop, 100% / 200%; in `in_process`
   mode: the old process stops first, as before) and the workers (new ones
   start; old ones are stopped later, when their protection ends: "deferred
   clean-up"). The ops service drops to 0 if the stack changed.
4. Put both autoscaling ranges back to config.
5. Wait for the API and worker **service deployments** to succeed and their
   tasks to run, then ask the API's `/readyz` (which opens a database
   connection). Not `aws ecs wait services-stable`: while an old worker drains,
   ECS never reports the service steady.
6. Publish the frontend.
7. Ops: check its database login in a one-off task, then start it.

**Full-stop path** (no process of the old release runs while the schema
changes):

1. `python -m policy_atlas.ops.deploy_stop --wait <drain_seconds>` in a one-off
   task: it sets "no claims" (no worker takes a new run), tells every active run
   to stop at its next step end, and waits up to the drain time. A stopped run
   is queued again with its state kept (with `run_resume` off it ends
   `interrupted`).
2. Both autoscaling ranges to 0, ops to 0; wait until no task of the three is
   left (each task's own status is read: a stopping task no longer shows in
   the running count).
3. Publish the frontend.
4. Run the migration.
5. `cdk deploy --all` (the services are at 0, so nothing starts yet).
6. Put both ranges back to config; the new API and workers start. Wait as in
   the rolling path, then `/readyz`.
7. `python -m policy_atlas.ops.deploy_resume` in a one-off task: claiming
   starts again.
8. Ops, as in the rolling path.

**First deploy of the run queue** (the release before it cannot read the new
shape, so this is a full stop that cannot ask the old release to stop its
runs). `deploy.sh` refuses it unless config holds `worker_mode: in_process`,
`run_resume: false` and `auto_rollback: false`. The committed config has all
three on (for an environment past its first deploy), so a first deploy into a
new environment sets them back for that one deploy. Announce it and ask people
to reload open tabs afterwards. Then:

1. Stop the API and ops by count (they have no autoscaling range yet).
2. Publish the new frontend (the old one cannot show a queued run).
3. Run the migration, then `python -m policy_atlas.ops.takeover` in a one-off
   task (it moves the old release's waiting work into the queue, then writes
   the one row of `deploy_state`, the record that it ran). The take-over runs
   in this path only. Never run it by hand after the new workers are live: it
   would end every running run as `interrupted`.
4. `cdk deploy --all`: creates the worker service (at 0) and the autoscaling
   ranges; the API starts at 1.
5. Put both ranges back to config, wait, `/readyz`, then ops.

There is no older image to go back to after step 3: the way back is the
settings (`events_notify` off; worker mode and resume are already at their
safe values) and a fix forward. `bootstrap` (an empty account) takes this path
too, after it has created the stacks.

**Moving from `in_process` to `service`** is a rolling deploy (no migration,
no outage). The API rolls to its smaller size and stops walking runs; the
worker service starts at its smallest count (1) and autoscaling adds workers
from there. A run that is in progress inside the old API process when it stops
is told to stop at its step end, and the old process's own `run_resume`
decides what follows. With resume already on, the run goes back to the queue
whole and a worker carries it on from its last finished step. If resume is
turned on in the same deploy, the old process still has it off: a run that
reaches its step end within 90 s ends `interrupted` (its user starts it again),
and a run still inside a step after 90 s is given up with the process and
carried on by a new worker, which has resume on. Deploy this change in a quiet
hour.

**Automatic rollback.** Both the API and the worker service have ECS's
deployment circuit breaker: when new tasks keep failing their health checks,
ECS puts the previous release back without a person, `cdk deploy` fails and the
script stops before the frontend. `auto_rollback` in config turns the rollback
half on; it is off for the first deploy (nothing older can run on the new
schema) and turned on afterwards (on in both environments). A worker's health check is
`python -m policy_atlas.worker --healthy` (`worker.health_command`), which
answers from the worker's heartbeat.

**Stopping a process.** API and worker containers get 120 s between the stop
signal and being killed (the Fargate maximum); the API's target group gives an
old process 60 s to finish its requests, and open event streams reconnect to a
new one.

**Recovery from a failed deploy.** The script stops at the first step that
fails and prints that step's name. Fix the cause, then:

- *Rolling:* nothing was stopped. If the circuit breaker rolled a service
  back, the previous release is serving. Run the deploy again.
- *Full stop:* "no claims" may still be set, and the API and workers may be
  at 0. Run the deploy again (with the same image, or with the previous image
  if the migration step had not started). While "no claims" is set, the path
  check always chooses the full-stop path, even when no migration is left to
  run, so the second run goes through the whole full-stop list again: it stops
  the runs (nothing left to stop), sets both ranges to 0 (already 0), skips
  the migrations already run, starts the services, and its step 7
  (`deploy_resume`) clears "no claims". Every step is safe to repeat.
- *Full stop, and only "clear no claims" failed:* the new services are already
  running. Do not run the whole deploy again (it would stop the site a second
  time). Run only that step:
  `PA_DEPLOY_ENV_NAME=<environment> bash scripts/deploy.sh resume`.
- *First deploy:* run the deploy again. The take-over writes the one row of
  `deploy_state` as its very last step. Until that row exists, the path check
  chooses the first-deploy path again, whatever failed before: a step before
  the migration, one of the migrations, the take-over itself. The take-over
  then runs again from the start, which is safe because no new process has
  started. If the deploy failed after the take-over (for example in
  `cdk deploy`), the row is there and the next run takes the rolling path,
  which finishes the stacks and starts the services. Deploy the **same
  release** again in that case. A newer release whose migration needs a full
  stop would try to set the range of a worker service that does not exist
  yet, and fail there on every run.

To bring the running release back by hand without a new deploy (full stop
only, and only if the migration step had not started), put the ranges back,
then clear "no claims" with `PA_DEPLOY_ENV_NAME=<environment> bash scripts/deploy.sh resume`:

```bash
aws application-autoscaling register-scalable-target --service-namespace ecs \
  --scalable-dimension ecs:service:DesiredCount \
  --resource-id service/policy-atlas-v3-cluster/policy-atlas-v3-api-service \
  --min-capacity 1 --max-capacity 1          # the API's range from config
# the same for policy-atlas-v3-worker-service with the workers' range
```

On the first deploy the old release has no range and "no claims" was never
set: start its API with
`aws ecs update-service --cluster policy-atlas-v3-cluster --service policy-atlas-v3-api-service --desired-count 1`,
and only if the migration step had not started.

**The migration runs one at a time.** The migration command takes a Postgres
advisory lock (a named lock held for the length of the migration), so a second
migration started by an overlapping deploy waits for the first. The GitHub
concurrency group already keeps two workflow deploys apart; the lock also
covers a deploy from a laptop.

**New rights for the GitHub deploy role.** The role is made by hand, outside
CDK, so the DevOps engineer adds these before the first deploy that uses this
script:

| Right | Used for |
|---|---|
| `application-autoscaling:RegisterScalableTarget`, `application-autoscaling:DescribeScalableTargets` | setting the ranges to 0 and back |
| `ecs:ListServiceDeployments`, `ecs:DescribeServiceDeployments` | waiting on service deployments |
| `ecs:ListTasks`, `ecs:DescribeTasks`, `ecs:DescribeServices` on the worker service too | stop waits, the two-release wait |
| `ecs:RunTask` on the `policy-atlas-v3-migrate` task definition with command overrides, and `iam:PassRole` for its task and execution roles (now in `PaV3MigrateStack`) | the path check, the deploy stop and resume, the take-over |
| `ssm:GetParameter` on `/policy_atlas_v3/deploy/migrate_task_def_arn` | finding the migration task |

CloudFormation changes themselves still go through CDK's own deploy roles. The
GitHub runner's AWS command line must be recent enough to know
`list-service-deployments` (older versions, such as 2.25, also hide
`earlySuccessCriteria` in `describe-services`).

**Waiting for a one-off task (task 057).** `deploy.sh` asks ECS for the
migration task's status (and the other one-off tasks', which share the waiter)
(`aws ecs describe-tasks`) every 15 seconds until it
reports `STOPPED`, then fails the deploy unless the container exited with code 0,
printing the exit code and ECS's `stoppedReason`. It gives up after
`MIGRATION_WAIT_MAX_S` seconds, 5,400 (90 minutes) by default; set the variable
in the environment that runs `deploy.sh` to change it (the deploy role's session
lasts 7,200 s and the GitHub deploy job 90 minutes, so a larger value only helps
a run from a laptop). On that timeout it prints the last status and the task
ARN and **leaves the task running**: a migration stopped half-way is safe to
rerun, but whether to stop it is the operator's call. A failed `describe-tasks`
call counts as one more poll, not a failure. The previous
`aws ecs wait tasks-stopped` gave up after about 10 minutes, too short for task
057's backfill. `make deploy-migration-wait-test` checks the loop against a
stubbed `aws`.

**Readiness check after the deployments (task 064a, Q4).** The load
balancer's health check asks the API only "is the process alive" (`/healthz`),
not "can you reach the database" (`/readyz`): with the old check a short
database outage made ECS replace the only container and kill every run on it.
The price is that a deploy with a broken database secret would look healthy.
So once the service deployments have succeeded, `deploy.sh` calls `/readyz`
(up to ten tries, 15 seconds apart) and fails the deploy if it never returns
200.

**Before each deploy: who is at the task quota (task 064a, Q8).** Each person
may create at most `backend.task_quota_per_year` tasks (50) in any rolling
365-day window; administrators are exempt. Someone already at or over the limit
sees the quota banner and cannot create tasks from the moment the slice is
deployed. Run this over the § 6 tunnel before the deploy so the owner knows who
that is (it is informational; nothing in the deploy depends on it):

```sql
SELECT owner_user_id, count(*) AS tasks_in_last_365_days
FROM task
WHERE created_at >= now() - interval '365 days'
GROUP BY owner_user_id
HAVING count(*) >= 50
ORDER BY tasks_in_last_365_days DESC;
```

**After task 064a's first deploy: search the old logs once (review finding
H-06).** Until task 064a, every JSON error log carried the local variables of
each stack frame, so user text and the first characters of a secret could have
reached CloudWatch. The fix stops new leaks; it does nothing about lines already
stored (CloudWatch keeps them 30 days). Someone with console access opens
CloudWatch Logs Insights, selects the API service's log group for the
environment, and runs:

```
fields @timestamp, @message
| filter @message like /"locals"/ or @message like /api_key/ or @message like /password/ or @message like /dbadmin/
| sort @timestamp desc
| limit 200
```

If a real secret value appears, rotate the database password (the cluster
secret) and the provider keys in `policy_atlas_v3/app`, then force a new
deployment. Record the result, found or not found, in the task's
`verification.md`. Do this on both environments.

**Task 057 release: run its two migrations before the deploy (recommended).**
Task 057 adds two revisions that are safe to run while the service is up:

- `a3d8f6c1e2b4` (expand) only adds nullable columns, the `queued` status and the
  `vector` extension, takes each brief table lock with a 10-second
  `lock_timeout` (if it times out, run it again), and builds its two indexes
  `CONCURRENTLY`, which does not block the app's writes.
- `b7e2c4a9d1f3` (backfill) copies every stored embedding into the new
  `chunk_embedding.embedding` column and fills `tokens`, 2,000 rows per
  committed batch. On the production writer it is expected to take **tens of
  minutes**, which is why it should not run inside the deploy's outage window.

Because the deploy stops the service before it migrates, run both first, while
the old service still serves, then deploy as usual; the deploy's migration task
finds them applied and runs only what remains. Run them over the § 6 tunnel from
a checkout of the commit being released (the migration ECS task cannot do this
before the deploy: its task definition still holds the image that is running
now, which does not contain these revisions, and `cdk deploy` registers the new
one only as it stops the service). The command has the same shape as the manual
downgrade in § 8:

```bash
# Tunnel open (§ 6). From backend/ in a checkout of the release commit:
DATABASE_URL=<tunnel-url> uv run alembic upgrade b7e2c4a9d1f3
# <tunnel-url> = postgresql+psycopg://dbadmin:<password>@localhost:15432/policy_atlas_db?sslmode=require
```

**It resumes.** Each batch commits on its own and only rows whose `embedding`
is still empty are picked up, so if the tunnel drops, the laptop sleeps or the
command fails, run the same command again: it carries on where it stopped and
redoes nothing. Progress is logged every 25 batches. When it finishes,
`SELECT count(*) FROM chunk_embedding WHERE embedding IS NULL;` returns 0.
Rows the old service writes after that moment (it writes only the JSON column)
are left empty: the third revision fills them.

- `0914321f8de4` (drop the JSON column) runs **inside the deploy's migration
  task**, not before: it first runs the same fill over any rows the old service
  wrote after the pre-run (seconds, as batches), then, under a short table lock
  (10-second lock timeout), checks that no row lacks an embedding and drops the
  old JSON `vector` column. If the check fails it stops with a message that says
  how many rows are missing and why, and drops nothing; fix or delete those rows
  and run the deploy's migration again. Its downgrade rebuilds the JSON column
  from the binary one at float32 precision (approximate).

For normal operator recovery use
`make deploy-update DEPLOY_ENV=<environment>` so local and GitHub execution stay on
the same interface. A GitHub rerun uses the same event SHA. For prod code
rollback, revert the bad change on `dev` (so staging redeploys it first), move
`main` forward to that revert commit, then run **deploy production** from `main`
with a new version. `main` cannot be moved backwards or force-pushed.

**One-time pending step — encrypting the Aurora cluster (026 review hardening).**
The committed template sets `StorageEncrypted` (+ deletion protection, 7-day
backups), but the *live* cluster predates it and encryption cannot be enabled in
place; with the pinned cluster identifier, a plain deploy will fail on a name
collision rather than replace. Run once, **before real data lands** (the recreated
cluster starts empty — today it holds only smoke-run data; the destroy takes an
automatic final snapshot):

```bash
(cd infra && PATH="$PWD/.venv/bin:$PATH" npx cdk@2.1133.0 destroy \
   -c env_name=staging -c stage=all PaV3DatabaseStack)   # live cluster has no delete protection yet
(cd infra && PATH="$PWD/.venv/bin:$PATH" npx cdk@2.1133.0 deploy \
   -c env_name=staging -c stage=all --all --require-approval never)
   # recreates the cluster encrypted; the app stack is a no-op here
(cd infra && PATH="$PWD/.venv/bin:$PATH" npx cdk@2.1133.0 deploy \
   -c env_name=staging -c stage=all PaV3AppStack --force --require-approval never)
   # --force: the app stack template is unchanged, but it must re-resolve the
   # recreated DB security-group ID + secret name from SSM (SSM-coupling caveat
   # below) BEFORE anything scales the API up — its Aurora ingress rule still
   # points at the destroyed security group until this runs
bash scripts/deploy.sh update        # migrate → scale → publish on the fresh DB
```

**Operational caveats (verbatim from the contract):**

- A deploy stops a running run only at a step end (§ 4), so deploy in quiet
  windows. A process killed hard is recovered too: its runs stay held until
  their lease (60 s after the last heartbeat) runs out, then a live worker takes
  each one again. With `run_resume` on, the run goes on from its last finished
  step; with it off, the run ends `interrupted`. Nothing that was saved is
  lost.
- **Blocker preflight before the 033 migration.** The 033 migration takes
  `ACCESS EXCLUSIVE` on `task`, `project` and `conversation` with
  `lock_timeout = '5s'`, so any held lock aborts the migration rather than
  queueing behind it (safe to re-run). With the API at zero, the only
  realistic blocker is an idle-in-transaction jumpbox session. Run this over
  the § 6 tunnel immediately before the migrate step:

  ```sql
  SELECT a.pid, a.usename, a.state, a.query_start, l.relation::regclass, l.mode
  FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid
  WHERE l.relation IN ('task'::regclass, 'project'::regclass,
                       'conversation'::regclass)
    AND a.pid <> pg_backend_pid();
  ```

  Any row is a blocker: confirm the session is yours or stale, end it
  (`SELECT pg_terminate_backend(<pid>)`), and re-run until the result is
  empty. Note the limit: `lock_timeout` bounds lock *acquisition*, not how
  long the migration then holds the lock — the `created_by` backfill runs
  inside that exclusive lock, and its duration at production scale is what
  the pending backfill rehearsal measures.
- A crash means a brief outage until ECS restarts the task; the sweep recovers
  state cleanly in that case too.
- **Stale lookup context after resource replacement:** `cdk.context.json`
  caches `Vpc.from_lookup` results (VPC/subnet IDs). If the VPC is ever
  replaced under the same name, run `npx cdk context --reset` (or delete
  `infra/cdk.context.json`) before the next synth — a stale cache pins
  consumer stacks to deleted resource IDs without any error.
- **SSM-coupled stack references resolve at deploy time only.** The app and
  analytics stacks consume ALB/DB/SG identifiers via constant SSM parameter
  names. If a network/database resource is replaced (new physical ID, same
  parameter name), the consumer template is byte-identical; the pinned CDK CLI
  still submits it because it never skips a stack carrying SSM-typed template
  parameters, and CloudFormation re-resolves the new IDs. Nothing outside a
  deploy re-resolves them, though, so always redeploy the consumer stacks after
  replacing an SSM-exported resource; `--force` is a harmless belt-and-braces
  on that path and the Aurora encryption runbook above keeps it.

### Alarm email, budget and cost anomalies

Each environment has one SNS topic (Simple Notification Service: AWS's way to
send one message to many receivers), `policy-atlas-v3-alarms`, in the network
stack. It sends email to one address. The alarms, the monthly AWS Budgets alerts
(at 50%, 80% and 100% of `alerts.monthly_budget_usd` in `network_config.json`)
and AWS Cost Anomaly Detection (an email when the bill grows unusually, by
20 USD or more) all publish to it. `alerts.notify_all_alarms` in
`network_config.json` decides which alarms email: `true` in production (every
alarm, and the rule for a container killed for memory), `false` in staging (the
dead-letter alarm and a failed deploy only).

**The address is never in the repository.** A person stores it once in each
account, in Parameter Store (AWS Systems Manager's small key-value store), and
CloudFormation reads it at every deploy. Do this **before** the first deploy
that contains the topic, or the deploy fails:

```bash
export AWS_PROFILE=<the environment's profile>
aws ssm put-parameter --region eu-west-2 --type String \
  --name /policy_atlas_v3/alerts/email --value '<the address>'
```

After that deploy, AWS sends a "Subscription Confirmation" email to the address.
**Click its link**: until then nothing is delivered. To change the address, put
the new value with `--overwrite` and deploy; confirm the new email again.

To check that email arrives, set an alarm's state by hand for a moment (it goes
back at its next check):

```bash
aws cloudwatch set-alarm-state --region eu-west-2 \
  --alarm-name policy-atlas-v3-ingest-dlq-depth \
  --state-value ALARM --state-reason "Test of the alarm email"
```

An account allows only one cost anomaly monitor of AWS services. If someone made
one in the console, the deploy fails on `AnomalyMonitor`: delete the console one
(`aws ce get-anomaly-monitors --region us-east-1` lists them) and deploy again.

### The alarms, the failed-deploy notice and the dashboard

Every alarm is one of two kinds. **Act now**: something users feel. **Act this
week**: a cause or a limit getting close. Production emails every alarm to the
topic above; staging emails only a failed deploy and the dead-letter queue (its
other alarms exist and change state, but send nothing). Each threshold is in
`alarms` and `token_day` in `pa_config.json`; the table gives the measurement
behind it. Most come from the load test on a production-sized copy (writer
`db.t4g.large`, workers with 2 vCPU and 8 GiB, up to 30 runs at once). The ones
marked *provisional* have no measurement yet. Each alarm's description names its runbook:
`docs/runbooks/<slug>.md`, where the slug is the alarm name without
`policy-atlas-v3-`.

The application's own figures are published by the app as Embedded Metric
Format (EMF: a JSON log line that CloudWatch turns into a metric) in namespace
`PolicyAtlas`, dimension `Environment` (`staging`, `prod`). Until the app
publishes a figure, its alarm sees no data and stays quiet, except
`token-day-stale`: no token figure at all means it is stale, so that alarm fires.

| Alarm (`policy-atlas-v3-…`) | Kind | Watches | Fires when | Evidence for the line | Runbook |
|---|---|---|---|---|---|
| `api-5xx-rate` | act now | load balancer `HTTPCode_Target_5XX_Count` ÷ `RequestCount`, API target group | over 5% of requests for 3 × 5 min (only with 20 or more requests) | load test: 0 server errors outside a database restart | `docs/runbooks/api-5xx-rate.md` |
| `runs-failed-rate` | act now | app `RunsFinished` by `Outcome` | over 20% of the runs that ended in an hour failed or were interrupted (only with 5 or more) | provisional (the load test used stubbed model calls) | `docs/runbooks/runs-failed-rate.md` |
| `runs-waiting` | act now | app `RunsWaiting` (maximum) | over 20 runs waiting in 15 min | load test: up to 15 waiting when 30 runs were asked of 15 places | `docs/runbooks/runs-waiting.md` |
| `queue-wait-p95` | act now | app `QueueWaitSeconds`, 95th percentile | over 600 s for 2 × 15 min | load test: 64 s in the ramp to 30 runs; 545 s with twice the demand the ceiling allows | `docs/runbooks/queue-wait-p95.md` |
| `first-event-p95` | act now | app `TimeToFirstEventSeconds`, 95th percentile | over 180 s for 2 × 15 min | load test: 83 s in the ramp to 30 runs (it includes the queue wait), so the old line of 60 s would fire at the planned ceiling | `docs/runbooks/first-event-p95.md` |
| `api-no-tasks` | act now | ECS `CPUUtilization` sample count, API service | no running task for 10 min (a full-stop deploy sets it off) | a rule, not a measurement | `docs/runbooks/api-no-tasks.md` |
| `worker-no-tasks` | act now | the same, worker service (only with `worker_mode: service`) | no running task for 10 min | a rule | `docs/runbooks/worker-no-tasks.md` |
| `ingest-dlq-depth` | act now | dead-letter queue messages (exists; both environments email) | 1 or more | a rule | `docs/runbooks/ingest-dlq-depth.md` |
| `deploy-failed-ecs`, `deploy-failed-stack` (EventBridge rules, not alarms) | act now | an ECS deployment failed or rolled back; a `PaV3…` stack create or update failed | at once; both environments email | a rule | `docs/runbooks/deploy-failed.md` |
| `container-out-of-memory` (EventBridge rule, not an alarm) | act now | ECS "Task State Change" events of this cluster: a stopped task with a container whose `reason` starts `OutOfMemoryError` or whose `exitCode` is 137 | at once; production emails | load test: at 10 runs a worker ran out of memory; nothing watched it | `docs/runbooks/container-out-of-memory.md` |
| `api-memory`, `worker-memory` | act this week | ECS `MemoryUtilization` (maximum), API service; worker service (only with `worker_mode: service`) | over 80% for 3 × 5 min | load test: a worker with 5 runs used 4,748 of 7,936 MiB (60%); 10 runs ran out | `docs/runbooks/api-memory.md`, `docs/runbooks/worker-memory.md` |
| `at-worker-limit` | act this week | ECS `CPUUtilization` sample count (running tasks) of the worker service, with app `RunsWaiting` | for 15 × 1 min the workers ran at `worker.max_count` and at least 1 run waited (with `worker_mode: in_process`: the API at its 1 process) | load test: runs waited only when demand passed the ceiling | `docs/runbooks/at-worker-limit.md` |
| `db-free-memory` | act this week | database writer `FreeableMemory` | under 512 MiB for 15 min | load test: lowest 4,666 MiB of 8 GiB at 30 runs | `docs/runbooks/db-free-memory.md` |
| `db-swap` | act this week | writer `SwapUsage` | over 256 MiB for 15 min | provisional | `docs/runbooks/db-swap.md` |
| `db-connections` | act this week | writer `DatabaseConnections` | over 70% of the writer's `max_connections` for 15 min: staging 280 (of about 400, `db.t3.medium`), production 587 (of 839, `db.t4g.large`) | load test: peak 71 of 839 at 30 runs; the pools at the largest counts add up to 290 at most | `docs/runbooks/db-connections.md` |
| `db-cpu` | act this week | writer `CPUUtilization` (average) | over 80% for 15 min | load test: 89% to 95% at 30 runs at once, the first limit reached | `docs/runbooks/db-cpu.md` |
| `db-writer-surplus-credits` | act this week | writer `CPUSurplusCreditsCharged` (sum, 1 hour; exists in the database stack) | above 0: AWS billed surplus CPU credits in the last hour | AWS: Aurora runs `db.t3` and `db.t4g` in Unlimited mode, so an empty credit balance is billed, not slowed. The old balance alarm (under 50) was in ALARM for the whole load test | `docs/runbooks/db-writer-surplus-credits.md` |
| `ingest-queue-age` | act this week | ingest queue `ApproximateAgeOfOldestMessage` | over 900 s for 15 min | provisional | `docs/runbooks/ingest-queue-age.md` |
| `ingest-function-errors` | act this week | ingest function `Errors` | over 5 in 15 min | provisional | `docs/runbooks/ingest-function-errors.md` |
| `ingest-function-throttles` | act this week | ingest function `Throttles` | over 10 in 15 min | provisional | `docs/runbooks/ingest-function-throttles.md` |
| `scheduled-function-errors` | act this week | scheduled function `Errors` | 3 or more in 15 min (every token read failed) | a rule | `docs/runbooks/scheduled-function-errors.md` |
| `provider-throttles` | act this week | app `provider.throttles`, every provider and step added up (a Metrics Insights query: `SELECT SUM("provider.throttles") FROM "PolicyAtlas" WHERE Environment = '<environment>'`) | over 10 in each 5 min for 3 × 5 min | provisional: staging shows bursts from OpenAlex and Crossref of up to 67 in 15 min that do not last 15 min; the load test stubbed provider calls | `docs/runbooks/provider-throttles.md` |
| `calls-at-cap` | act this week | app `model.calls_at_cap`, every step and tier added up (the same kind of query) | above 0 in an hour | a rule: any cut answer fails its step | `docs/runbooks/calls-at-cap.md` |
| `nat-network-out` | act this week | NAT instances' network out (exists, network stack) | over 1 GB per 5 min for 15 min | provisional | `docs/runbooks/nat-network-out.md` |
| `token-day-share` | act this week | app `WeightedTokensDay` | over 85% of the daily cap (production 310 million, staging 600 million); new runs wait | the account's daily token quota | `docs/runbooks/token-day-share.md` |
| `token-day-stale` | act this week | app `TokenDayAgeSeconds` | over 1,200 s, or no figure at all for 5 min (the guard then lets runs through) | a rule | `docs/runbooks/token-day-stale.md` |

The two app figures with many dimensions (`provider.throttles` by provider and
step, `model.calls_at_cap` by step and tier) cannot be watched by one plain
alarm, which needs one exact set of dimensions. Their alarms use a Metrics
Insights query (CloudWatch's SQL-like way to add up every series of a metric),
which also picks up a step or provider that appears later.

The failed-deploy rules publish to the topic through EventBridge, so the topic
admits `events.amazonaws.com` as well as CloudWatch, Budgets and cost alerts.

**The dashboard** `policy-atlas-v3` (CloudWatch → Dashboards) shows the same
figures: API requests and errors, runs by outcome, runs waiting and per
worker, the two waits at the 95th and 99th percentiles, each service's tasks,
processor and memory, the database writer, the ingest queue, function errors,
and the day's tokens against the cap.

### The scheduled function: the day's tokens and the pruning

`policy-atlas-v3-scheduled` is the backend image started with
`policy_atlas.ops.scheduled.handler`, in the private network with database
access (as the ingest function). EventBridge Scheduler (AWS's timer service)
calls it with one of two jobs, and never retries a failed call:

- `{"job": "token_day"}` every 5 minutes: it adds up the account's Bedrock
  tokens for the current day in UTC (input + cache writes + 10 × output, the
  account's `AWS/Bedrock` metrics with no dimension), writes the `token_day`
  row the run queue reads, and publishes `WeightedTokensDay` and
  `TokenDayAgeSeconds`.
- `{"job": "prune_snapshots"}` at 03:30 London time: it deletes stored full
  texts that no task has linked to for 90 days (by hand, from `backend/`:
  `uv run python -m policy_atlas.ops.prune_snapshots --apply`, with
  `DATABASE_URL` set; without `--apply` it only counts).

Its logs are in `/policy_atlas_v3/scheduled`. To run a job by hand:
`aws lambda invoke --function-name policy-atlas-v3-scheduled --payload '{"job": "token_day"}' --cli-binary-format raw-in-base64-out out.json`.

### The run ceiling and more than one worker

The **run ceiling** is the most runs the whole deployment walks at once, across
every worker. A worker takes no new run while the deployment holds this many.
It is `backend.limits.run_ceiling` in `pa_config.json` (the `RUN_CEILING`
setting). Each worker's own cap is `backend.run_executor_max`.

With no value, the ceiling equals one worker's cap. Then a second worker adds
no room: the two workers share the same number of runs.

**The ceiling must be set when the worker service runs more than one worker**
(a `worker.max_count` above 1): the stack refuses to build (synthesise) with
`worker_mode: service`, a `max_count` above 1 and no `run_ceiling`. Make it the
worker cap times the largest worker count. The workers' autoscaling rule assumes
this: it adds a worker when the workers average more than 80% of their cap. If
the ceiling equals one worker's cap, the rule adds a worker just when no worker
may take another run.

| | Worker cap (`run_executor_max`) | Workers (`min_count` to `max_count`) | Run ceiling | Database writer |
|---|---|---|---|---|
| Staging | 5 | 1 to 3 | 15 | `db.t3.medium` |
| Production | 5 | 1 to 6 | 30 | `db.t4g.large` |

**What the load test showed.** On a production-sized copy (writer
`db.t4g.large`, workers with 2 vCPU and 8 GiB), 5 runs for each worker was
safe and 10 was not: at 10 a worker ran out of memory, while at 5 it used about
60% (4,748 of 7,936 MiB). A rolling deploy, a killed worker and the scale-down
all worked at 5. With 30 runs going, the writer's processor ran at 89% to 95%,
so 30 is production's ceiling until the writer grows; staging's smaller writer
gets half. The memory per run comes mostly from the report-writing step:
measure worker memory and the writer's processor again when that step changes.

**Database connections at the largest counts.** Each process holds a pool of
connections (pool size plus overflow): a worker 10 + 5, an API process 15 + 10
(the same in both worker modes), ops 5 + 5. The ingest function opens one
connection per copy (up to 20) and the scheduled function one.

| | Workers | API | Ops | Pools in all | During a rolling deploy (old and new side by side) | Writer limit (`max_connections`) |
|---|---|---|---|---|---|---|
| Staging | 3 × 15 = 45 | 2 × 25 = 50 | 10 | 105 | 2 × 95 + 10 = 200 | about 400 |
| Production | 6 × 15 = 90 | 2 × 25 = 50 | 10 | 150 | 2 × 140 + 10 = 290 | 839 |

Add up to 21 for the two functions. Both stay under the `db-connections`
alarm line (70% of the limit: 280 and 587). The load test's real peak was 71.
`writer_max_connections` in `db_config.json` holds each writer's limit:
Aurora PostgreSQL sets `max_connections` to `LEAST(DBInstanceClassMemory / 9531392, 5000)`;
839 was read on the load test's `db.t4g.large`, and about 400 is the figure for
`db.t3.medium` (4 GiB).

The same block may set the run queue's timings: `lease_seconds`,
`heartbeat_seconds`, `claim_scan_seconds`, `claim_streak_seconds` and
`step_end_write_wait_seconds`. Each reaches the API and the workers only when
it is set; with no value, the app's default applies (`api/settings.py` lists
them).

### When to scale what

Each "act this week" alarm below points to the next scaling step. Every step is
a config change and a deploy; the owner decides.

- **`at-worker-limit`** (the workers at their largest count, runs waiting):
  more workers and a higher ceiling. Raise `worker.max_count` and
  `backend.limits.run_ceiling` together (ceiling = 5 × largest count), check
  the connection table above, and check `db-cpu` first: if the writer is busy,
  grow the writer before adding workers.
- **`db-cpu`** (the writer's processor over 80%): a larger writer class. It is
  one value, `writer_instance_size` in `db_config.json`, with
  `writer_max_connections` beside it set to the new class's limit. Production's
  next classes: `r7g.large` (2 vCPU that are not burstable, 16 GiB), then
  `r7g.xlarge` (4 vCPU, 32 GiB). The deploy restarts the writer for a few
  minutes ("The database writer: size, lock-wait log, Postgres log" below), so
  run it in a quiet hour. Then re-measure before raising the ceiling.
- **`db-connections`**: fewer or smaller pools, or the larger writer class
  above (its limit grows with its memory).
- **`worker-memory`** or **`container-out-of-memory`**: fewer runs per worker
  (`backend.run_executor_max`, with `worker.max_count` raised to keep the
  ceiling), or more memory per worker (`worker.memory_limit_mib`).
- **`provider-throttles`**: for the model provider, ask AWS for a higher Amazon
  Bedrock quota (Service Quotas console) before raising the ceiling; for a
  search service, ask that service, or lower the search widths in
  `backend.limits`.
- **`db-writer-surplus-credits`**: a cost signal. If it fires most days, a
  larger, non-burstable class may cost less and gives more processor.

### The limits on model calls

`backend.limits` in `pa_config.json` may set, for each environment, how many model calls
of each tier may run at the same moment across the whole deployment: `model_calls_fast`,
`model_calls_standard`, `model_calls_frontier` and `model_calls_embed`. A tier with no
value has no limit (today's behaviour in both environments).

Each process (the API and every worker) takes a share: the tier's limit divided by the
number of processes that are alive, and never less than the tier's **floor**. The floor
is the widest single step of that tier, so that one step can never wait on itself:
`fast` 48, `standard` 16, `frontier` 1, and for `embed` the embedding pool's width (12
on Bedrock). A value below the floor stops the process at start, with a message that
names the setting.

**The rule when you set a limit: make it at least the tier's floor times the largest
number of processes the environment can run** (the API's `max_count` plus the worker's
`max_count`). Below that, every process still takes the floor, and together they pass
the limit. Example: `model_calls_fast` 96 with 4 processes lets 4 × 48 = 192 calls run.
The app does not check this at start. The provider's own throttle and the app's waits
on a throttle bound the rest.

Two more things follow from the shares. When a process joins, the others shrink their
share at their next recount (every 10 s), so for that moment the total can be over the
limit by one share. When a process dies, the others keep counting it for the 60 s lease,
so for about 70 s the total stays under the limit.

### Log groups no stack owns

CDK makes a few small helper functions (Lambda functions that do one set-up
job during a deploy). AWS makes a log group for each when it first runs. No
stack owns these, so their retention period (how long CloudWatch keeps the
logs) is unset: forever. In each account there are three, a few KB each. Set
a period by hand, or leave them. To find them and set 30 days:

```bash
aws logs describe-log-groups --log-group-name-prefix /aws/lambda/ \
  --query 'logGroups[?retentionInDays==null].logGroupName' --output text
aws logs put-retention-policy --log-group-name <name> --retention-in-days 30
```

### Tracing

Tracing records what the services did and how long each part took, so a person
can follow one run, one request or one model call. The app makes **one set of
spans** (timed boxes) and sends it to two places: **Langfuse** (our model-call
tracing tool) and **CloudWatch Omni** (AWS's observability site for CloudWatch
data, one "space" per account, signed in to at its own address). Both show the
same tree, the same names and the same ids. CloudWatch tracing is on in both
environments (`tracing.enabled` in `pa_config.json`); Langfuse is on wherever
its keys are set. How the two compare, feature by feature:
[observability-parity.md](../docs/agentic-ops/observability-parity.md).

**The shape of a trace** (the same in both tools):

```
run:<capability>            one run, from its claim to its end; trace id = the run's id
  component:<step>          one try of a step (its span id comes from the step's row)
    <call name>             one attempt of a model call, as Langfuse names it (screen:abstract)
run:<kind>                  a child walk (an option search, an assessment): a trace of its own,
                            linked to the parent's step; every span carries the top run's id
run:chat / turn:task_agent  one chat turn / one Task Agent turn
HTTP <method> <route>       one web request (CloudWatch only); linked to a run it queues
```

Sessions group a task's runs and Task Agent turns (the task id) and a chat's
turns (the conversation id). Every span carries `policy_atlas.top_run_id`; every
span's resource carries the environment and the release (`service.version`,
the image's `RELEASE`). When another worker takes over a run (after a deploy or
a lost worker), its root opens again in the same trace, marked
`policy_atlas.resumed`; the stopped process's root and unfinished step were
never sent, so their finished children show without a parent.

**What is sent, and where it is kept**

| What | From | Where it is kept |
|---|---|---|
| Spans, as above, to Langfuse (without the web request spans) | API and worker containers, straight to the Langfuse host | Langfuse |
| The same spans, rewritten for CloudWatch: Langfuse's attributes become OpenTelemetry's generative-AI names, prompt and answer text only with `model_io` | API and worker containers, through the CloudWatch agent beside each (`localhost:4318`) | Log group `aws/spans` (Transaction Search), 30 days |
| Span metrics: a count and a duration for every finished span, by span name, kind and status (`traces.span.metrics.calls`, `traces.span.metrics.duration`), so one series per run kind, step, call name and route | The same containers, made by AWS's `cloudwatch-plugin-otel` package and sent once a minute through the same agent | CloudWatch OpenTelemetry metrics (15 months, included in the price) |
| Application log lines (JSON), with `trace_id` and `span_id` when written inside a span | All containers and the ingest function | Their own log groups, as before (no second copy) |
| The ingest function's invocations | Lambda's own tracing (active tracing in X-Ray, AWS's tracing service) | `aws/spans` |

Omni draws its service pages (requests, errors, time taken) from the span
metrics, its trace pages from `aws/spans`, and opens a trace's log lines by
their `trace_id`. On CloudWatch's copy a model call is a client span with
`gen_ai.operation.name=chat`, the provider, the model id and the token counts
(cached and reasoning included), which Omni's AI pages and its cost estimate
read. The request that starts a run carries the run's trace id
(`policy_atlas.queued_run_trace_id`), and the run's root span links back to it.
A score Langfuse records on a step also goes on the step's span as an event.

`tracing.model_io` (`TRACE_MODEL_IO`) decides whether prompt, answer and
summary text also go to CloudWatch (yes in both environments); Langfuse always
gets them, as before. With it on, `aws/spans` holds what users asked and text from
their documents, so it is personal data: keep its retention at 30 days and
check who can read it, as for the application logs. Omni's AI features (its
assistant, judge-model evaluations) may process what they read in another EU
Region ([cross-Region inference](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-cross-region-inference-in-cloudwatch-omni.html)).
**To turn the text off** for one environment, set its `model_io` to `false`
and deploy; the timings, ids and token counts still arrive.

Tracing never stops the service: the agent container is not essential, each
destination has its own background queue (one that is down neither slows nor
drops the other), and a failed send is dropped. At a stop, the spans are sent
within 5 seconds, then Langfuse's own queue and the provider stop within 2
seconds each. The four modes: both on (deployed); Langfuse only (a laptop with
Langfuse keys: no web request spans are made); CloudWatch only (the load-test
copy: model calls are client spans without tokens, since Langfuse records
those); both off (tests, stub mode: nothing is installed).

**Done once for each account, by hand** (not in CDK: no CDK construct for them was found, and
staging's were made in the console in November).

1. In the console, open the [CloudWatch Omni setup page](https://setup.cloudwatch-omni.global.app.aws/)
   in Region Europe (London) and create the space for the account. This
   also makes the Dataset integration (which forwards logs and spans into the
   space) and its roles (`CloudWatchOmniSpaceAccessRole-…`,
   `CloudWatchOmniDatasetIntegrationExecutionRole-…`). Staging has one.
2. Sign-in: people sign in with an IAM role (IAM is AWS's identity and
   permissions service), or through IAM Identity Center (single sign-on),
   which must be in the same Region as the space (an AWS Organization
   setting, the DevOps engineer's).
3. Run the set-up script, which prints what is set and, with `--apply`, does
   what is missing and skips the rest: the logs policy that lets X-Ray write
   `aws/spans`, Transaction Search on (destination CloudWatch Logs), 1% of
   spans indexed for the trace list (free), `aws/spans` kept 30 days, and the
   Dataset integration if step 1 did not make one. Before it changes anything
   it names the account (its alias, or the last four digits of its id) and the
   environment that account's API service was deployed for, refuses when that
   is not the environment you gave, and asks you to type the name:

   ```bash
   AWS_PROFILE=<profile> scripts/omni_setup.sh                # look only
   AWS_PROFILE=<profile> scripts/omni_setup.sh --apply prod   # make the changes
   ```

   Spans become searchable about 10 minutes after Transaction Search is
   turned on. `aws/spans` is made when the first spans arrive: if the script
   says it is missing, run it again after the deploy. The Dataset lines need
   an AWS CLI recent enough to have `aws observabilityadmin list-dataset-integrations`.

**Production, before the deploy that carries this change**: steps 1 to 3
above. Until Transaction Search is on, the agent's spans are refused (the
service runs on; only the traces are lost).

**How to check it works** (with the environment's `AWS_PROFILE`):

- Transaction Search is on: `aws xray get-trace-segment-destination` shows
  `CloudWatchLogs` and `ACTIVE`.
- Spans arrive: `aws logs tail aws/spans --since 15m | grep -m1 policy-atlas-api`
  prints a line.
- The task roles hold only `AWSXrayWriteOnlyAccess` and `cloudwatch:PutMetricData` for
  the agent (not the agent's wider managed policy); an `AccessDenied` in the agent's log
  means one more action is needed.
- The agent sends without errors: `aws logs tail /policy_atlas_v3/application --since 15m --log-stream-name-prefix CloudWatchAgent | grep -i -m5 error`
  prints nothing.
- Log lines carry the span ids: `aws logs tail /policy_atlas_v3/application --since 15m --log-stream-name-prefix PolicyAtlasBackend --filter-pattern '{ $.span_id = * }' | head -1`
  prints a line.
- Span metrics arrive: in CloudWatch, Query Studio, PromQL
  `{"traces.span.metrics.calls", "@resource.service.name"="policy-atlas-api"}`
  returns series (a console check: there is no CLI command for it here).
- In the Omni space: **Application map** shows `policy-atlas-api` and
  `policy-atlas-worker`; **Traces** finds a run by its id (the trace id is the
  run id without dashes); **Show logs for this trace** opens its log lines.

**What it costs, in broad terms** (rates per Region on
[Amazon CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/); how
Omni adds up in [Understand CloudWatch Omni pricing](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-understand-pricing.html)):
spans are charged per GB taken in (usage type `Application-Signals-Bytes`) and
stored per GB-month; span metrics per GB taken in (among the OpenTelemetry usage types, such as `CW:OTEL:Bytes`), storage
included; indexing is free for the first 1% of spans (`XRay-Spans-Indexed`);
Omni itself has no fee, and its queries of logs and spans are free up to five
times the month's log and span intake, then charged per GB scanned
(`Omni-DataScanned-Bytes`). Prompt text on spans is most of the span volume.

**Worth turning on in the Omni space** (console, once per environment):

- A service-level objective (SLO: a target with an error budget) for
  availability of `policy-atlas-api` (the share of requests without a server
  error), and one for the time from a run's start to its first event
  (`TimeToFirstEventSeconds`, namespace `PolicyAtlas`). The 1 December 2026
  launch notice describes SLOs with burn-rate alerts; the exact console steps
  were not checked.
- Alerts sent to the existing alarm topic (Amazon SNS, the one the alarms use),
  so they reach the same email.
- An AWS Budgets alert on the usage type `Omni-DataScanned-Bytes`, to hear when
  queries pass the free allowance; keep dashboard refresh at 5 minutes or more.

**Can Omni replace Langfuse, and does it cover application monitoring?** The
feature-by-feature record is
[docs/agentic-ops/observability-parity.md](../docs/agentic-ops/observability-parity.md).

### The database writer: size, lock-wait log, Postgres log

- **Size.** `writer_instance_size` in `db_config.json`, per environment:
  production `t4g.large` (8 GiB of memory), staging `t3.medium`. Staging is
  raised to production's size by this one value for a load-test window, then
  put back.
- **Lock waits.** The writer uses a parameter group of our own (a parameter
  group is the database's settings file in RDS, Amazon's managed database
  service). It logs every wait for a lock longer than 1 second
  (`log_lock_waits` on, `deadlock_timeout` 1 s).
- **Postgres log.** The cluster sends its Postgres log to CloudWatch, log group
  `/aws/rds/cluster/policy-atlas-v3-db-cluster/postgresql`, kept 30 days.

**Restarts.** Changing the writer's size restarts it: a few minutes in which the
API cannot reach the database. CloudFormation applies it during `cdk deploy`, so
run that deploy in a quiet hour. Moving the writer onto our own parameter group
the first time also needs a restart before the settings apply: if the size
changes in the same deploy, that restart covers it. Afterwards check:

```bash
aws rds describe-db-instances --region eu-west-2 \
  --db-instance-identifier policy-atlas-v3-db-writer \
  --query 'DBInstances[0].[DBInstanceClass,DBParameterGroups[0].ParameterApplyStatus]'
```

`in-sync` means the settings are live. `pending-reboot` means a person restarts
the writer in a quiet hour (`aws rds reboot-db-instance --db-instance-identifier
policy-atlas-v3-db-writer`). Staging, whose size does not change, is likely to show
`pending-reboot` after its first deploy with the new group.

### Bedrock callers in staging: one user each, keys made by hand

Staging's `pa_config.json` has a `bedrock_identities` block, so the deploy adds
`PaV3BedrockIdentitiesStack`: one IAM user (an AWS identity) for the staging
deployment, one for each developer and one for evaluations. The names are opaque
ids from the config (`pa-bedrock-dev-1` and so on), never a person's name; keep a
private note of who holds which id. The deployment user may call only the models
of the `bedrock` route in `backend/src/policy_atlas/model_routes.toml`; the
others may call any Bedrock model and nothing else in AWS. Each user carries a
`bedrock-caller` tag, so spend can be split by caller once that tag is turned on
for cost reports (a billing setting made from the organisation's main account).

The stack makes no key. A person makes each key by hand after the deploy, with
an end date of 90 days, and hands it over privately:

```bash
export AWS_PROFILE=<the staging profile>
aws iam create-service-specific-credential --user-name pa-bedrock-dev-1 \
  --service-name bedrock.amazonaws.com --credential-age-days 90
```

The output's `ServiceCredentialSecret` is the key: it is shown once. Never put it
in a file in the repository. To stop a key early: `aws iam delete-service-specific-credential`.

The developer and evaluation users keep their 90-day keys made by hand. The
deployment user is no longer used by the staging service (next section); it stays
for now as an easy way back to a stored key.

### The services' Bedrock key: made from the task role (staging and production)

Both environments set `backend.bedrock_key_source` to `role` in `pa_config.json`.
The API and worker containers then make a short-term Bedrock key themselves from
the AWS credentials their ECS task role already has (the task role is the
identity AWS gives a running container; ECS is AWS's container service). Nobody
makes, stores or renews a key for the services.

- **How long a key lasts.** At most 12 hours, and never longer than the role's own
  credentials (AWS renews those every few hours). The app makes a new key about 5
  minutes before the current one ends (`backend/src/policy_atlas/core/bedrock_key.py`).
  If making a new key fails, the app keeps using the current one while it is still
  valid and logs `bedrock_key.renew_failed` with the error's type (never the key).
- **What the task roles may do.** Call the models the environment's model route
  names in `backend/src/policy_atlas/model_routes.toml` (through their inference
  profiles, the Bedrock addresses that route a call to a model), and
  `bedrock:CallWithBearerToken`, the right to use a Bedrock API key. Nothing else
  in Bedrock. Staging's deployment user has the same rights.
- **What the containers no longer get.** `AWS_BEARER_TOKEN_BEDROCK`. The field
  stays in the `policy_atlas_v3/app` secret in each account, unused, so a switch
  back needs no new key if the old one has not ended.

**Order of the first deploy (the owner deploys each environment by hand):**

1. Deploy staging. In its logs (`/policy_atlas_v3/application`), check that model
   calls answer and that `bedrock_key.renewed` appears at the first model call
   (once in each process: the API, and each worker when workers run separately).
2. Watch staging until at least one renewal has happened: a second
   `bedrock_key.renewed` line, followed by model calls that still answer. This can
   take up to 12 hours (usually less: the key ends with the role's credentials).
3. Then deploy production, and check its first model calls the same way.

**To switch one environment back to a stored key:** make sure the environment's
`policy_atlas_v3/app` secret holds a valid key in `AWS_BEARER_TOKEN_BEDROCK` (make a
new one if it has ended: for staging with the deployment user, as above), then
remove `bedrock_key_source` from that environment's block in `pa_config.json` (no
value means `stored`) and deploy that environment. The other environment is not
affected.

### A second copy of the stacks in one account: the name prefix

`name_prefix` in `pa_config.json` is empty for staging and production; their
templates are then exactly what they were before the prefix existed (a test pins
every fixed name). A copy of the stacks for a load test can live in the staging
account under its own environment block with a short prefix such as `load`
(1 to 8 lowercase letters or digits; not `policy` or `pa`, the first words of
the fixed names). Every fixed name then changes: stack names
(`load-PaV3AppStack`), Parameter Store paths (`/load/policy_atlas_v3/...`), the
load balancer, database, services, queues, log groups, alarms, the alarm topic
and the Bedrock users (`load-...`).

The copy's block must also change what is globally unique or made by hand, as
config values: its own `domain_name` with a hosted zone, `cognito_domain_prefix`
and `upload_bucket_name`; `email.enabled` false, `waf.captcha` false, no
`sign_in.domain`, `deploy_analytics` false, no `bedrock_identities`, and no
`monthly_budget_usd` (an account holds one cost anomaly monitor, which staging
already has). `backend.backend_mode` (`live` by default, or `stub`: no model or
search calls) lets the copy run without model spend.

Not covered by the prefix yet: `scripts/deploy.sh` still uses today's fixed
names, and a sub-domain such as `load.v3.policyatlas.uk` has no hosted zone of
its own. Removing a copy leaves what CloudFormation keeps on purpose (the user
pool, the database's final snapshot, the uploads bucket, log groups): delete
those by hand.

The load test on a copy has its own preconditions (a counts file, the sign-in
pool's settings, the database name, a documents bucket, the stub profile):
`scripts/load/README.md`, "What a person must supply before the live check".

### The ingest function (task 057)

**What it is.** When a run needs the full text of its documents, the API can
hand the reading out instead of doing it itself. It puts one message per
document on a queue, and AWS starts a small worker for each message: the
**ingest function** (`policy-atlas-v3-ingest`, an AWS Lambda function). The
function downloads the document, parses it into passages and writes them to the
database. It makes no AI calls and holds no AI key; the run embeds the passages
itself once they land.

The words, one line each:

- **SQS queue** (Amazon Simple Queue Service): a managed to-do list of messages,
  here `policy-atlas-v3-ingest`. Messages are kept 4 days, encrypted at rest.
- **Visibility timeout** (210 s): once a worker takes a message, the message is
  hidden from other workers for this long. If the worker has not finished by
  then, the message reappears for another try. It is the function's 180 s time
  limit plus 30 s.
- **Retry delay** (30 to 60 s): when a page fetch fails in a way worth trying again
  (a timeout or a network error), the function does not wait for the 210 s above.
  Before it hands the message back, it asks the queue to show it again after a
  random 30 to 60 s (`ChangeMessageVisibility`, a call that resets the timer on one
  message). The first try has ended by then, so the message cannot arrive twice at
  once. The function's role already holds this permission. If the call fails, the
  message still comes back, only after the full 210 s.
- **Dead-letter queue** (`policy-atlas-v3-ingest-dlq`): where a message goes
  after its second failed try, so it stops being retried and a person can look
  at it. Kept 14 days. The function writes the failure reason on the
  document's row before giving up (on its second try, an unexpected error is
  written as `worker_error`), so the run is not waiting on it. The two cases
  it cannot write are a platform kill at the 180 s limit and a database that
  refuses the write; the run's own 600 s deadline then records the document
  as `not_ready`.
- **Event-source mapping**: the AWS-managed poller that reads the queue and
  starts the function, one message per start, at most 20 at once (raise only
  after a staging measurement: the database writer is a small burstable
  instance).

Sizing: 1,769 MB of memory (one full CPU core), 180 s time limit, 512 MB of
scratch disk, in the private subnets with its own security group, which the
database security group admits on port 5432. Its logs go to
`/policy_atlas_v3/ingest`, kept 30 days. Its only environment variables are
`POLICY_ATLAS_DB_SECRET_ARN` (where the database password lives; the function
reads the secret itself at start-up, through its role), `POLICY_ATLAS_MODEL_ROUTE`
and `LOG_FORMAT=json`. It runs the same container image as the API (built once
per deploy), started with
`python -m awslambdaric policy_atlas.ops.ingest_worker.handler` instead of the
web server.

**Which environments use it.** `backend.ingest_mode` in `pa_config.json`, per
environment: `queued` sends documents to the function, `in_process` reads them
inside the API task as before. Today both staging and production are `queued`.
The queue and function exist in both; in `in_process` mode nothing
is sent to them. Changing the value is a config edit plus a deploy.

**Alarms.** Three CloudWatch alarms watch this work. They email through the
alarm topic (see "Alarm email, budget and cost anomalies" above): in production
all three email; in staging only the dead-letter alarm does. The state of every
alarm shows in the CloudWatch console, Alarms page.

| Alarm | Stack | Fires when |
| --- | --- | --- |
| `policy-atlas-v3-ingest-dlq-depth` | app | at least 1 message in the dead-letter queue (5-minute check) |
| `policy-atlas-v3-nat-network-out` | network | the busiest fck-nat instance sends over 1 GB per 5 minutes, 3 periods in a row (about 27 Mbit/s, near a `t4g.nano`'s 32 Mbit/s baseline). **A first guess: review on staging** after a few queued runs and adjust `NAT_NETWORK_OUT_ALARM_BYTES` in `network_stack.py`. |
| `policy-atlas-v3-db-writer-surplus-credits` | database | AWS billed the Aurora writer for surplus CPU credits in the last hour (a cost signal: Aurora does not slow a burstable writer when its credits run out) |

**Draining and inspecting the dead-letter queue.** A message there carries only
two ids and a schema version (no URL, no user). The reason the document failed
is on its row in the database (`task_source_snapshot.full_text_status` and its
reason), so the message is mainly a pointer. With the environment's AWS profile
logged in:

```bash
export AWS_PROFILE=<the environment's profile>   # e.g. the staging SSO profile
DLQ_URL=$(aws sqs get-queue-url --queue-name policy-atlas-v3-ingest-dlq \
  --query QueueUrl --output text)

# How many are waiting:
aws sqs get-queue-attributes --queue-url "$DLQ_URL" \
  --attribute-names ApproximateNumberOfMessages

# Look at up to 10 (they stay in the queue; each reappears after 60 s):
aws sqs receive-message --queue-url "$DLQ_URL" --max-number-of-messages 10 \
  --visibility-timeout 60 --attribute-names All

# Remove one you have dealt with (ReceiptHandle from the receive above):
aws sqs delete-message --queue-url "$DLQ_URL" --receipt-handle '<ReceiptHandle>'

# Or empty the whole dead-letter queue (cannot be undone):
aws sqs purge-queue --queue-url "$DLQ_URL"
```

Nothing needs re-sending by hand: the run has already recorded the document as
not read and carried on without it.

**Deploys and messages in flight.** On every deploy after the first,
`cdk deploy` updates the function to the new image *before* `deploy.sh` runs the
migration task. A message the new function picks up in that gap meets the old
database schema, may fail twice and land in the dead-letter queue (the alarm
fires). This is expected around a deploy: the run records the document as not
read and carries on. Deploy in quiet windows, as for the API.

### The firewall (task 064b)

**What it is.** A firewall (AWS WAF, Web Application Firewall) sits on the
shared load balancer and looks at every request before the API sees it. Its
rules live in one object, the **web ACL** (`policy-atlas-v3-api`, built by
`infra/infra/components/waf.py` in the app stack and attached to the load
balancer). Each rule can **count** a request (note that it matched and let it
through), **block** it (answer 403; the general rate rule answers 429 instead,
see below), or ask for a **CAPTCHA** (answer 405 until
the browser presents a solved-puzzle token). The general rules are scoped to
three hosts on that load balancer: the API, the ops pages and (where it is
deployed) Metabase. The waitlist rules are scoped to the waitlist path. The ops
pages and Metabase also keep their own allowlists of addresses. ADR 0047 has
the reasoning.

**The rules, in order.** `waitlist-captcha` (only when the CAPTCHA is on: a
`POST` to `/api/v1/waitlist` without a valid token is refused with 405 and the
header `x-amzn-waf-action: captcha`); `waitlist-rate` (more than 50 waitlist
posts in 5 minutes from one address are blocked, always); `general-rate` (more
than 6,000 requests in 5 minutes from one address to the three hosts
together; in block mode it answers **429** with `Retry-After: 300`, the API's
error envelope with code `rate_limited`, and the cross-origin headers
`Access-Control-Allow-Origin: https://<domain>` and
`Access-Control-Expose-Headers: Retry-After`, so the app's page can read the
answer and back off);
`managed-common`, `managed-known-bad-inputs`, `managed-ip-reputation` (AWS's
own rule groups for common web attacks, known bad inputs and bad-reputation
addresses, applied to the three hosts except `/healthz` and `/readyz`, so the
load balancer's health check and the deploy's readiness call can never be
refused by them). The common group's `SizeRestrictions_BODY` rule (a body over
8 KB) is always counted and never blocks, because chat messages, plan edits
and theory-of-change imports are often larger. The exclusion list is
hard-coded in the component (`COMMON_RULES_ALWAYS_COUNTED`); a second name goes
there too, and becomes a config key only if the list keeps growing.

**The three keys** under `backend.waf` in `pa_config.json`, per environment:

| Key | Values | Effect |
| --- | --- | --- |
| `enabled` | `true` / `false` | `false` synthesises no firewall at all (the rollback). |
| `mode` | `"count"` / `"block"` | Whether `general-rate` and the three managed groups block or only count. The waitlist rules are not governed by it. |
| `captcha` | `true` / `false` | Adds the CAPTCHA rule and makes the deploy give the frontend its CAPTCHA settings. `true` needs `enabled: true`. |

A missing key, a wrong value or `captcha` without `enabled` fails both `cdk
synth` and `deploy.sh check`.

**The count week.** A new environment, and any environment after a rule change,
runs with `mode: count` for a week so the rules show what they *would* block
without blocking anyone. Right after the deploy, do the deliberate pass: sign
in, open the task list, send one chat message over 8 KB, edit a plan, import a
theory-of-change image, open a public task view, and submit the waitlist form.
Also use the ops pages (open each page, change one quota) and Metabase (open a
dashboard, run and save one question): `mode` is one switch for all three
hosts, and Metabase sends long queries that a managed rule may match.
Then run the report:

```bash
AWS_PROFILE=<profile> scripts/waf_report.sh <staging|prod> [days] [--addresses]
```

It prints, per rule, the counted, blocked and CAPTCHA totals for the last
`days` days (default 7) from CloudWatch metrics, then one query over the
firewall log giving the request count per **rule inside a group** (the metrics
only name the group) and the paths it matched. Client addresses are printed
only with `--addresses`; do not paste them into a public record. The script
reads and never writes. After the week, decide per rule: a rule that matched
only normal use is excluded (below); everything else is ready to block.

**Switching to block.** Set `mode` to `"block"` in `pa_config.json` for that
environment, merge and deploy the normal way. **Repeat the deliberate pass at
once**, because a managed group in count mode stops at its first matching rule,
so a second rule can only surface after the first is excluded. If anything is
refused, set `mode` back to `"count"` (or use the emergency switch below),
exclude the rule, and try again. Staging leads by one release: staging blocks
before production does.

**Excluding one rule.** Add its name to `COMMON_RULES_ALWAYS_COUNTED` in
`infra/infra/components/waf.py` (for a rule in another group, give that group
its own `rule_action_overrides` the same way) and deploy. The rule then reports
`EXCLUDED_AS_COUNT` in the log, which the report shows.

**Turning the firewall off.** `enabled: false` and a deploy removes the web
ACL, its association, the log group and the logging configuration; the deploy
then resolves no CAPTCHA values and the form shows no puzzle. Nothing has to
be restored. `captcha: false` alone removes the CAPTCHA rule and the puzzle at
the next deploy.

**Emergency off switch (production, a false positive that cannot wait for a
release).** Detach the web ACL from the load balancer in seconds, no deploy:

```bash
aws wafv2 disassociate-web-acl --region eu-west-2 \
  --resource-arn "$(aws ssm get-parameter --region eu-west-2 \
    --name /policy_atlas_v3/shared_alb/arn --query Parameter.Value --output text)"
```

**A deploy does not re-attach it**: CloudFormation updates only what changed in
the template and does not see a detached association, so the firewall stays
off until someone puts it back. Make the config change (`mode: count` or an
exclusion), deploy, and then re-attach by hand:

```bash
aws wafv2 associate-web-acl --region eu-west-2 \
  --web-acl-arn "$(aws wafv2 list-web-acls --scope REGIONAL --region eu-west-2 \
    --query "WebACLs[?Name=='policy-atlas-v3-api'].ARN" --output text)" \
  --resource-arn "$(aws ssm get-parameter --region eu-west-2 \
    --name /policy_atlas_v3/shared_alb/arn --query Parameter.Value --output text)"
```

`scripts/waf_report.sh` is the quick check that the firewall is attached and
counting again. A deploy-time check of the association is a deferred seam.

**The token domain and where the CAPTCHA values come from.** The CAPTCHA
puzzle runs on the splash page (`<domain_name>`) and its token is spent on the
API (`api.<domain_name>`). The web ACL's token domain list therefore holds the
environment's `domain_name`, which covers both as subdomains. The page needs
two public values to show the puzzle: the account's CAPTCHA script URL and its
API key (§ 2, precondition 7). `deploy.sh` reads them with `aws wafv2
list-api-keys` before `cdk deploy` and passes them to the frontend build as
`VITE_WAF_CAPTCHA_SCRIPT_URL` and `VITE_WAF_CAPTCHA_API_KEY`; the production
build guard refuses a build without them while the CAPTCHA is on. They are
not secrets and may appear in the deploy log. When the CAPTCHA is off neither
is set and the form behaves as before.

**The log.** Matched requests only (counted, blocked, CAPTCHA'd or
counted-by-override) go to the CloudWatch log group
`aws-waf-logs-policy-atlas-v3` (the `aws-waf-logs-` prefix is AWS's rule),
kept for one month. Ordinary traffic is never logged. The records hold client
addresses and request headers; the `authorization`, `cookie` and
`x-aws-waf-token` headers are redacted before writing, so a signed-in
person's bearer token never reaches the log. The log group is private to the
account.

**Capacity, and the dry run.** A web ACL may use 1,500 capacity units; these
rules use 1,003 with the three hosts of staging (`aws wafv2 check-capacity`,
2026-11-23; 987 when they matched the API host only). The same command is the
dry run for any rule change: it validates every statement against the WAF
service without creating anything (the synth tests cannot, see
`docs/knowledge/cdk-any-typed-property-takes-cloudformation-dict.md`). Take the
`Rules` list from the synthesised `PaV3AppStack.template.json`, base64-encode
each `SearchString`, and pass it as `--rules file://rules.json`.

**Cost.** About $11 a month per environment (the web ACL, six rules), plus
$0.60 per million requests and $0.40 per thousand CAPTCHA puzzles.

### Security headers (task 064c)

**What it is.** CloudFront adds a set of security headers to every response
of the web app: the pages, the scripts, the fonts, and the deep links that
the error responses answer with `/index.html`. A **response headers policy**
(`policy-atlas-v3-security-headers`, built by
`infra/infra/components/security_headers.py` in the app stack) holds them and
is attached to both cache behaviours (the default one and `/index.html`). It
replaced AWS's managed `SECURITY_HEADERS` policy, which cannot be changed.
The API's responses come from the load balancer and the ops pages (task 065)
from the backend, so neither gets these headers. The ops service sends its own
Content Security Policy instead (see "The ops pages" below). ADR 0048 has the
reasoning.

**The headers.**

| Header | Value | Why |
| --- | --- | --- |
| `Strict-Transport-Security` (HSTS) | `max-age=31536000; includeSubDomains` | Browsers use only HTTPS for this host and every subdomain, for one year. |
| `X-Frame-Options` | `SAMEORIGIN` | Only our own pages may show the app in a frame (older browsers). |
| `Referrer-Policy` | `strict-origin-when-cross-origin` | Other sites see only our host name, never the page path. |
| `X-XSS-Protection` | `1; mode=block` | Kept from the managed policy; modern browsers ignore it. |
| `X-Content-Type-Options` | `nosniff` | The browser trusts the declared file type. |
| `Permissions-Policy` | eight features off: accelerometer, camera, geolocation, gyroscope, magnetometer, microphone, payment, usb | The app uses none of them, so nothing on the page may. |
| `Content-Security-Policy` or `Content-Security-Policy-Report-Only` | the CSP below | The browser refuses scripts, network calls and frames from any source not listed. |

The first five have the managed policy's values and override flags (only
`X-Content-Type-Options` replaces a value sent by the origin), with one
change: HSTS adds `includeSubDomains`. The two new headers always replace an
origin value, so a header from S3 can never weaken them.

**HSTS `includeSubDomains` has a long tail.** A browser that saw it forces
HTTPS on every subdomain of the domain for up to a year, even after a
rollback. Every web name under `policyatlas.uk` and `v3.policyatlas.uk`
served HTTPS on 2026-11-18. Do not add a plain-HTTP subdomain under either.

**The CSP (Content Security Policy).** The component builds it from
`pa_config.json`; it is never written by hand. Each directive lists the
sources the browser may use for one kind of resource. `'self'` means the
app's own host.

| Directive | Sources | Where each source comes from |
| --- | --- | --- |
| `default-src` | `'self'` | Anything not listed below. |
| `script-src` | `'self'`, plus `https://*.<aws_region>.captcha-sdk.awswaf.com https://*.<aws_region>.captcha.awswaf.com https://*.<aws_region>.token.awswaf.com` when the CAPTCHA is on | The app bundle; the WAF CAPTCHA script `jsapi.js` (`backend.waf.captcha`). The page asks for it at the integration URL `<id>.<region>.captcha-sdk.awswaf.com`, which redirects (307) to `<id>.<id>.<region>.captcha.awswaf.com`; a CSP checks both. `jsapi.js` loads `challenge.js` from `<id>.<id>.<region>.token.awswaf.com`. Never `'unsafe-inline'` or `'unsafe-eval'`. |
| `style-src` | `'self' 'unsafe-inline'`, plus `https://static.captcha.awswaf.com` when the CAPTCHA is on | The app CSS; Radix (dialogs, sheets) adds a `<style>` element at run time. Inline styles cannot run code. The CAPTCHA's font stylesheet. |
| `img-src` | `'self' data: blob:` | Upload previews (`blob:`) and theory-of-change image exports (`data:`). |
| `font-src` | `'self'`, plus `https://static.captcha.awswaf.com` when the CAPTCHA is on | The self-hosted fonts under `/fonts/`; the font files that the CAPTCHA stylesheet names. |
| `media-src` | `'self' data:`, only when the CAPTCHA is on | The audio puzzle plays its clip from a `data:` address. Without the CAPTCHA, `default-src` covers media. |
| `connect-src` | `'self'`, `https://<backend_subdomain>.<domain_name>`, `https://cognito-idp.<aws_region>.amazonaws.com`, `https://<cognito_domain_prefix>.auth.<aws_region>.amazoncognito.com`, plus the same three regional CAPTCHA hosts as `script-src` when the CAPTCHA is on | The API (including the progress stream); the Cognito sign-in settings; the Cognito token exchange and refresh; the CAPTCHA's own calls (`problem` and `verify` on the captcha host; `inputs`, `mp_verify`, `telemetry` and `voucher` on the token host; `captcha-sdk` in case the script fetches from its own address). When `posthog_host` is set, also `https://eu.i.posthog.com` (analytics events) and `https://eu-assets.i.posthog.com` (the settings that the PostHog browser library reads). |
| `frame-src` | `'self'`, the Cognito hosted domain | The sign-in library's hidden-frame fallback: the frame opens the Cognito domain, which sends it back to our own address. |
| `frame-ancestors` | `'self'` | Who may show our page in a frame (same as `X-Frame-Options`). |
| `form-action` | `'self'` | Where a form may post. |
| `object-src` | `'none'` | No plug-ins. |
| `base-uri` | `'self'` | No `<base>` tag pointing elsewhere. |

Sign-in and sign-out are page redirects to Cognito, which a CSP does not
govern. CloudFront allows at most 1,783 characters in the header; synth fails
above that.

**The key** `csp_mode` in `policy_atlas_config`, per environment:

| Value | Effect |
| --- | --- |
| `"report-only"` | The policy goes in `Content-Security-Policy-Report-Only`. The browser blocks nothing and prints a "[Report Only]" line in the console for each violation. |
| `"enforce"` | The policy goes in `Content-Security-Policy`. The browser blocks every violation. |

The website never gets both headers at once (the ops pages do in report-only
mode, see "The ops pages" below). A missing key or any other value fails `cdk
synth`, which the deploy runs before it changes anything in AWS.
`deploy.sh` does not read the key.

**The manual pass.** There is no report collector, so the browser console is
the only place a violation shows. Run the pass after the first deploy in
report-only mode, again after the switch to enforce, and again whenever a
change adds a third-party library, script or host. In Chrome, open an
Incognito window (browser extensions add their own `font-src` lines in a
normal profile), open the developer console, turn on "Preserve log", and
sign in. To keep the whole log, right-click in the console and select
"Save as…".

1. **First, the proof.** In the console, run `fetch("https://example.com")`.
   In report-only mode it must print a "[Report Only]" line naming
   `connect-src`; in enforce mode, a refusal line. If no line appears, stop:
   console silence then proves nothing.
2. Use every surface once: the splash page and the waitlist puzzle including
   its audio option (where the CAPTCHA is on); sign-in; sign-out; a token
   refresh (keep a signed-in tab open past the access token's one-hour
   lifetime, then use the app); the task list; a new task with an image upload
   preview; a running task with its progress stream; a side sheet; the
   sources view and its CSV and JSON downloads; the map view; a theory of
   change with its PNG, SVG and draw.io exports and print; a report's print;
   a public task view; the legal page; a deep link opened directly in a new
   tab (for example `/tasks/<id>`).
3. Record each console line that names the Content Security Policy, with the
   page and the blocked address. Never record tokens or user data.

Check the headers themselves with `curl`; the deep link proves the policy
reaches the error-response path:

```bash
for p in / /index.html /tasks/x; do
  echo "== $p"; curl -sI "https://<domain_name>$p" \
    | grep -iE 'content-security|permissions-policy|strict-transport|x-frame|referrer|x-content-type|x-xss'
done
```

**The ops pages.** The ops service sends its own policy, because CloudFront
does not serve those pages. The app stack builds it with the same function and
gives it to the ops container (`OPS_CONTENT_SECURITY_POLICY`). It is stricter
than the website's: no API origin, no CAPTCHA hosts, and `frame-ancestors
'none'`. The same `csp_mode` key governs it. In report-only mode the ops pages
still enforce `frame-ancestors 'none'` in a second header. Run the same manual
pass on `https://ops.<domain_name>`: the proof in step 1, then sign-in,
sign-out, every ops page, one change that shows a toast, and a deep link. Both
sites must pass before the switch to enforce.

**Switching to enforce.** After a report-only pass with no unexplained line,
set `csp_mode` to `"enforce"` for that environment, merge and deploy the
normal way, run the `curl` check, and repeat the manual pass at once: apart
from the refusal of the deliberate `fetch` in step 1, it must show zero CSP
lines. Staging leads by one release: staging enforces before
production does.

**Adding a source.** When a pass shows a real need (for example the CAPTCHA
script loading an image from `awswaf.com`), add the source in
`security_headers.py`, update its literal expected string in
`infra/tests/unit/test_security_headers.py`, and deploy. Never edit the policy
in the CloudFront console as a fix. CloudFormation rewrites the policy only
when the code's version of it changes, so a console edit can stay in place,
unseen, through many deploys, and then disappear at an unrelated policy
change. Never add `'unsafe-inline'` or `'unsafe-eval'` to `script-src`; a
library that needs either is a design question, not a header change.

**Rollback.** Set `csp_mode` back to `"report-only"` and deploy. CloudFormation
updates the policy in place; CloudFront applies it within minutes, and
`index.html` has a 60-second cache. For an emergency that cannot wait for a
deploy, edit the policy in the CloudFront console (Policies → Response headers
→ `policy-atlas-v3-security-headers`): move the CSP out of the security headers
or delete it. Then make the config change and deploy at once: that deploy
changes the policy, so it puts the code's version back. A deploy that does not
change the policy leaves a console edit in place. A full revert of the 064c change restores the managed policy. The
HSTS subdomain setting stays in browsers that saw it (above).

**Cost.** Nil. Response headers policies are free (20 custom policies per
account; this is the first).

### Sign-in: authenticator codes, branded page, own address (task 064d)

ADR 0049. One block in `infra/pa_config.json` under `policy_atlas_config`
turns each part on. With no block, nothing changes (a test compares a template
built without the block with a saved copy).

```json
"sign_in": {"mfa": "app", "page": "managed", "domain": "auth.v3.policyatlas.uk"}
```

| Key | Values | What it does |
|---|---|---|
| `mfa` | `"app"`, `"off"` | `"app"`: everyone must type a code from an authenticator app after the password (MFA, multi-factor authentication, by TOTP, a time-based one-time password). SMS and email codes are never used. Password reset by email stays as it is. |
| `page` | `"managed"`, `"classic"` | `"managed"`: Cognito's newer sign-in page ("managed login") with our logo and colours from `infra/branding/`. `"classic"`: the plain AWS page, named explicitly so a rollback really goes back. |
| `domain` | `"auth.<domain_name>"` | The sign-in page on our own address. Adds a certificate in us-east-1 (cert stack), the address in Cognito, a DNS record, and the address in the CSP. The authenticator app names the entry after it. The old `amazoncognito.com` address keeps working. |

**Before the first deploy in an environment.**

1. DNS preflight: list what the zone already has for the name.
   ```bash
   aws route53 list-resource-record-sets --hosted-zone-id <zone-id> \
     --query "ResourceRecordSets[?starts_with(Name,'auth.') || starts_with(Name,'\\052')]"
   ```
   An existing `auth.<domain_name>` record stops the deploy: remove or rename it
   first. A wildcard (`*.`) record is fine; the new exact record takes priority
   for that one name. (Staging checked 2026-11-19: none.)
2. Send the user warning (below) at least one working day before.
3. Deploy outside working hours. The first deploy with `domain` takes about
   eight minutes longer than usual: Cognito sets up a CloudFront distribution
   for the address.

**User warning (send to every user of the environment).**

> Policy Atlas sign-in is getting a second step. From <date>, after your
> password you will type a six-digit code from an authenticator app on your
> phone (for example Google Authenticator, Microsoft Authenticator or
> 1Password). The first time, the sign-in page shows a QR code: scan it with
> the app, then type the code it shows. The sign-in page also moves to
> auth.<domain> and carries the Policy Atlas logo. If you are signed in when the
> change happens, you stay signed in; the new step appears at your next sign-in.
> Lost or changed your phone? Contact <support> and we will reset it.

**After the deploy.** The change phases in: a session that was open keeps
working until its refresh token runs out (at most 14 days). Admins and ops
users should sign out and in again at once, so the stronger sign-in applies to
the accounts that matter most. Then run the live checks in
`docs/tasks/064d-mfa/contract.md` § Acceptance checks.

**A lost or replaced phone.** The person cannot sign in until an operator
clears their app link. First confirm who is asking (for example a reply from
their known email address): the next person to sign in with that password
links their own phone. Then run:

```bash
make user-reset-app ENV=staging EMAIL=<user-email>
# or: make user-reset-app ENV=staging SUB=<cognito-subject>
```

It signs the person out everywhere, then removes the app link, and records the
action with your AWS identity. At their next sign-in they get the QR setup
again. If it fails part way, it says which step failed; running it again is
safe. It refuses a deactivated person. What it does for a person who never
linked an app is not yet tested (staging live check 5 covers it).

**Codes that do not work.** The phone's clock must be right (codes change every
30 seconds). After five wrong codes Cognito slows further tries down for a
while. Waiting a few minutes and using a fresh code is the fix; a reset is only
for a lost phone.

**Rollback**, in this order, each step a config change and a deploy, each
followed by one operator sign-in. Stop and escalate if the sign-in page does
not load or a test user cannot sign in.

1. Branding: set `page` to `"classic"`. Tested: the classic page also asks for
   the app code. (Removing the `page` key is not a rollback: the address stays
   on the newer page with no branding.)
2. MFA: set `mfa` to `"off"`. Tested: one deploy, password-only sign-in. People's
   app links stay stored; turning `mfa` back on reuses them.
3. Address, last resort and **not tested**: remove `domain`. Cognito's
   discovery document then names the `amazoncognito.com` address again. After
   the deploy, reload the app, check
   `https://cognito-idp.<region>.amazonaws.com/<pool-id>/.well-known/openid-configuration`
   names the `amazoncognito.com` endpoints, then sign in and out.

**Production prerequisites.** Staging live checks passed and recorded in
`docs/tasks/064d-mfa/verification.md`; the DNS preflight for
`auth.policyatlas.uk`; the warning sent to production users; then add the
block to the `prod` section and deploy.

**Cost.** Nil beyond today's Essentials plan. The certificate and the custom
domain are free.

### Announcement email from the ops pages (task 068a)

ADR 0051. An operator writes an email on the ops pages and the ops server sends it
through SES (Amazon Simple Email Service) to people who have an account. Three switches
in the `email` block of `infra/pa_config.json` turn the parts on:

```json
"email": {"enabled": true, "announcements": true, "pictures": true,
          "reply_to": "policyatlas@nesta.org.uk", "...": "..."}
```

| Key | What it does |
|---|---|
| `enabled` | It exists already (Cognito's email through SES). It now also adds the DMARC record `_dmarc.<sender domain>` with `v=DMARC1; p=none`. DMARC is the DNS entry that tells other mail servers what to do with email that falsely claims to come from our domain; `p=none` only asks for reports and blocks nothing. |
| `pictures` | A private bucket for announcement pictures. The site's CloudFront distribution serves it at `/email-images/*`. Anyone with a picture's link can open it. |
| `announcements` | The ops server may send from `updates@<sender domain>` and read the SES suppression list (the addresses that bounced or marked our email as spam). The ops container gets `ANNOUNCEMENT_FROM_ADDRESS`, `ANNOUNCEMENT_REPLY_TO` and `PUBLIC_API_URL` (it always has `PUBLIC_SITE_URL`, which invite links also use). With `pictures` also true it may add pictures and gets `ANNOUNCEMENT_IMAGE_BUCKET`. |
| `problem_reports` | The public API may send from `updates@<sender domain>`, to email a copy of each "Report a problem" to the `reply_to` inbox and, on request, to the user who sent it. The API container gets `ANNOUNCEMENT_FROM_ADDRESS`, `ANNOUNCEMENT_REPLY_TO`, `PUBLIC_SITE_URL` and `PUBLIC_API_URL`. It gets no access to the suppression list or to pictures. With this false, a report is stored and not emailed. (ADR 0051, amendment of 2026-12-03.) |
| `reply_to` | Where a reply to an announcement goes. Every recipient sees this address. It is also the inbox that gets every problem report. |

Both switches are true in both environments, so an environment can send from its first
deploy of this code. With `announcements` false the send routes answer 503 and the ops
pages cannot send. No address at the product domain
receives email: a reply goes to `reply_to`.

**Order of steps, for staging first and then production.**

1. Checks by hand. Stop if one fails.
   ```bash
   aws sesv2 get-account --region eu-west-2
   aws sesv2 get-email-identity --email-identity <sender domain> --region eu-west-2
   ```
   - `ProductionAccessEnabled` is true.
   - `SuppressionAttributes.SuppressedReasons` holds `BOUNCE` and `COMPLAINT`.
   - `SendQuota.MaxSendRate` is above 10 (the sender sends at most 10 emails a second, and
     sign-in email from Cognito uses the same rate).
   - The identity shows `DkimAttributes.Status` as `SUCCESS`. DKIM is the signature that
     lets a mail server check that an email really comes from our domain.
   - Look up the parent domain's DMARC record (DMARC is explained in the table above):
     `dig +short TXT _dmarc.<parent domain>`. The new `_dmarc.<sender domain>` record
     (`p=none`) replaces the parent's policy for the sender domain.
2. Deploy the code, the migration and the infrastructure in one go. Stop both services,
   migrate, start, as for every migration (see § 4). This deploy adds the DMARC record,
   the picture bucket with its `/email-images/*` path, the send permission and the ops
   settings. The picture bucket is kept for ever once it exists.
3. Deploy production only after staging passed the live checks in step 4, the checks in
   step 1 passed on the production account, and the Data Protection Officer's approval is
   recorded. Production can send from that deploy on.
4. Run the live checks of the task (contract § Acceptance checks, 1 to 4, 6, 7 and 9).
   Check 2 uses the mail program's own Unsubscribe button: the mail provider's server
   posts to `https://api.<domain>/api/v1/unsubscribe?token=…` with no sign-in, through
   the firewall. If it fails, look in the firewall log group
   `aws-waf-logs-policy-atlas-v3` for the blocked request before you change anything.

**What an operator must know.**

- "Sent" means SES accepted the email. There is no delivery or open tracking.
- A row that shows "Not confirmed" belongs to an email that was in flight when the ops
  server stopped. The server never sends it again, so nobody gets two copies. If it
  matters, send a new announcement to that one person.
- When the ops server starts, it finishes any send that still has waiting rows.
- Every announcement leaves out people who are deactivated, people with no email
  address, and addresses on the suppression list (they bounced or marked our email as
  spam). A product update also leaves out people who unsubscribed or have not signed
  in yet. A service notice reaches everyone else who was chosen.

## 5. Env & secret map

Generated from `settings.py`'s required/optional calls plus the direct
`os.environ` readers (`api/deps.py`, `core/tracing.py`,
`evidence_search/sourcing/search_live.py`). `LANGFUSE_HOST` is what the provisioned
secret carries (v2's key name); tracing accepts it natively, so deployment injects it
instead. Which AI models the backend uses is not set here: it comes from the
committed file `backend/src/policy_atlas/model_routes.toml`, and the deployment
passes only the route name (task 053). Other `POLICY_ATLAS_*` tuning and the
fixture corpus are intentionally omitted from the deployed task.

| Var | Source | Consumer file |
| --- | --- | --- |
| `APP_ORIGIN` | config value: `https://{domain_name}` | `api/settings.py` |
| `DATABASE_URL` | Secrets Manager field: DB secret `db_connection_string` | `api/settings.py`, `core/db.py` |
| `DB_MAX_OVERFLOW` | config value: `backend.db_max_overflow` | `api/settings.py` |
| `DB_POOL_SIZE` | config value: `backend.db_pool_size` | `api/settings.py` |
| `FORWARDED_ALLOW_IPS` | stack value: the VPC's address range (`vpc_cidr_block` from the app stack's VPC lookup; task 064a, Q11) | uvicorn (not the application): only a proxy inside the VPC, which is the load balancer, may set the client address in `X-Forwarded-For`; `*` would let any client write it |
| `LANGFUSE_HOST` | Secrets Manager field: `policy_atlas_v3/app` `LANGFUSE_HOST` | `core/tracing.py` |
| `LANGFUSE_BASE_URL` | omitted (equivalent alias of `LANGFUSE_HOST`) | `core/tracing.py` |
| `LANGFUSE_PUBLIC_KEY` | Secrets Manager field: `policy_atlas_v3/app` `LANGFUSE_PUBLIC_KEY` | `core/tracing.py` |
| `LANGFUSE_SECRET_KEY` | Secrets Manager field: `policy_atlas_v3/app` `LANGFUSE_SECRET_KEY` | `core/tracing.py` |
| `LOG_LEVEL` | config value: `INFO` | container runtime (no current backend reader) |
| `OIDC_CLIENT_ID` | config value: Cognito SPA client ID | `api/settings.py` |
| `OIDC_ISSUER` | config value: Cognito issuer | `api/settings.py` |
| `OIDC_JWKS_CACHE_TTL_SECONDS` | omitted (application default: 300) | `api/settings.py` |
| `OIDC_JWKS_PATH` | omitted (development issuer only; mutually exclusive with JWKS URL) | `api/settings.py` |
| `OIDC_JWKS_URL` | config value: Cognito JWKS URL | `api/settings.py` |
| `AWS_BEARER_TOKEN_BEDROCK` | Secrets Manager field: `policy_atlas_v3/app` `AWS_BEARER_TOKEN_BEDROCK`, passed only on a Bedrock route whose key source is `stored` (neither staging nor production today) | `core/model_routes.py` (via the route's key variable), `boto3` |
| `POLICY_ATLAS_BEDROCK_KEY_SOURCE` | config value: `backend.bedrock_key_source`, passed only when it is `role` (staging and production). Absent means `stored`: the key above | `core/bedrock_key.py`, `core/model_routes.py` |
| `OPENAI_API_KEY` | Secrets Manager field: `policy_atlas_v3/app` `OPENAI_API_KEY` | `core/model_routes.py` (read on `openai-direct`), `core/openai_client.py` |
| `OPENALEX_API_KEY` | Secrets Manager field: `policy_atlas_v3/app` `OPENALEX_API_KEY` | `api/deps.py`, `evidence_search/sourcing/search_live.py` |
| `OPENALEX_EMAIL` | Secrets Manager field: `policy_atlas_v3/app` `OPENALEX_EMAIL` | `evidence_search/sourcing/search_live.py` |
| `OVERTON_API_KEY` | Secrets Manager field: `policy_atlas_v3/app` `OVERTON_API_KEY` | `api/deps.py`, `evidence_search/sourcing/search_live.py` |
| `PA_BACKEND_MODE` | config value: `live` | `api/deps.py` |
| `POLICY_ATLAS_MODEL_ROUTE` | config value: `backend.model_route` (`bedrock` on staging and production) | `core/model_routes.py` |
| `POLICY_ATLAS_INGEST_MODE` | config value: `backend.ingest_mode` (`queued` on staging and production since 2026-11-04; `in_process` is the laptop mode) | backend ingest stage (task 057) |
| `POLICY_ATLAS_INGEST_QUEUE_URL` | stack value: the ingest queue's URL | backend ingest stage (task 057) |
| `POLICY_ATLAS_FIXTURE_CORPUS` | omitted (development/test fixture override) | `evidence_search/sourcing/ingest_full_text.py` |
| `POLICY_ATLAS_SEARCH_CACHE_TTL_S` | omitted (development tuning; application default) | `evidence_search/sourcing/search_live.py` |
| `POSTHOG_HOST` | config value: `posthog_host`, passed only when it is set (staging and production today) | `api/settings.py` |
| `POSTHOG_PROJECT_TOKEN` | Secrets Manager field: `policy_atlas_v3/app` `POSTHOG_PROJECT_TOKEN`, passed only when `posthog_host` is set. `scripts/deploy.sh` gives the same two values to the frontend build as `VITE_POSTHOG_PROJECT_TOKEN` and `VITE_POSTHOG_HOST` | `api/settings.py`, `frontend/src/lib/analytics.ts` |
| `RUN_EXECUTOR_MAX` | config value: `backend.run_executor_max` | `api/settings.py` |
| `RUN_CEILING`, `LEASE_SECONDS`, `HEARTBEAT_SECONDS`, `CLAIM_SCAN_SECONDS`, `CLAIM_STREAK_SECONDS`, `STEP_END_WRITE_WAIT_SECONDS` | config value: the same names in lower case under `backend.limits`, passed only when set (neither environment sets them; the app's defaults apply) | `api/settings.py` |
| `RUNS_PER_USER` | config value: `backend.runs_per_user` (3 in both environments; task 064a, Q7): how many runs one person may have running at once; administrators are exempt | `api/settings.py` |
| `TASK_QUOTA_PER_YEAR` | config value: `backend.task_quota_per_year` (50 in both environments; task 064a, Q8): how many tasks one person may create in a rolling 365 days; administrators are exempt | `api/settings.py` |
| `SSE_HEARTBEAT_SECONDS` | omitted (application default: 15) | `api/settings.py` |
| `SSE_POLL_INTERVAL_SECONDS` | omitted (application default: 0.4) | `api/settings.py` |

**Renamed in task 044:** `POLICY_ATLAS_PLANNER_MODEL` became
`POLICY_ATLAS_TASK_AGENT_MODEL`. No fallback read of the old name was added, and
the application default is unchanged, so a deployment that still sets only the
old name behaves exactly as before — the variable is simply ignored and the
built-in default applies.

**Retired in task 053:** the per-step model settings (`POLICY_ATLAS_CHAT_MODEL`,
`POLICY_ATLAS_SYNTHESIS_MODEL`, `POLICY_ATLAS_AGENT_MODEL` and the rest) are
ignored with a warning; models are chosen in the route file.

**Switching to Bedrock** (task 053; diagrams in
`docs/tasks/053-bedrock-local-route/model-routing.html`):

1. Add a long-term Bedrock API key to `policy_atlas_v3/app` as the field
   `AWS_BEARER_TOKEN_BEDROCK`. Do this first: the stack asks ECS for the field as
   soon as the route is a Bedrock one, and a task naming a missing field fails to
   start.
2. Set `backend.model_route` to `bedrock` for that environment in
   `pa_config.json`, and merge.
3. Deploy. Existing projects were embedded with OpenAI; their chat search finds
   nothing on Bedrock until they are ingested again.

To switch back, set the route to `openai-direct` and deploy; the Bedrock field can
stay in the secret. Rotating the Bedrock key is a secret edit plus a forced new
deployment, like any other secret.

With `backend.bedrock_key_source` set to `role` (staging and production), step 1
is not needed: the containers make their own short-term key from the task role
(§ 4, "The services' Bedrock key", which also says how to switch back).

**Capacity values** (sized together for a 10-concurrent-run ceiling):
`RUN_EXECUTOR_MAX=10`, `DB_POOL_SIZE=15`, `DB_MAX_OVERFLOW=10`, task 2 vCPU /
8 GB (initial hypothesis — measured under load, not just arithmetic). Within
that ceiling one person may hold at most `RUNS_PER_USER=3` running runs (task
064a, Q7); administrators are exempt, like the task quota. No single ordinary user can take every slot.
A run waiting at a check-in is paused and does not count.

**Shared-provider-rate-limit caveat:** OpenAI rate limits are shared across all
concurrent runs on the one instance. At full concurrency, runs degrade to
slower — never to wrong.

## 6. Developer DB access

Local dev stays on docker-compose Postgres, untouched. Direct Aurora access from
a laptop is an SSM port-forward tunnel through a dedicated, no-ingress jumpbox
in a private subnet — the inspection replacement for v2's deleted Supabase
Studio. The jumpbox reaches the public Systems Manager services over HTTPS via
the existing NAT route in staging. In prod, `NetworkStack` creates
private `ssm` and `ssmmessages` interface endpoints and the jumpbox attaches
their pre-wired managed-node SG; it has no public HTTPS fallback. The selection
is explicit in `network_config.json` as `ssm_connectivity: nat` or
`ssm_connectivity: interface_endpoints`. See
[`JUMPBOX.md`](./JUMPBOX.md) for the full operator and IAM guidance.

Prereqs: AWS CLI + session-manager-plugin; IAM allowing `ssm:StartSession` on the
jumpbox instance **and only its generated custom Session document**; permission
to read the database secret. Do not grant the engineer role access to the
AWS-managed remote-host port-forwarding document, which would let the caller
choose a different remote target.

**The ops CLI (task 033) runs over this same tunnel** — the operator's
laptop, `uv run python -m policy_atlas.ops --env staging|prod ...` with
`DATABASE_URL` pointing at `localhost:15432`, or the equivalent make
wrappers (`make user-create ENV=... EMAIL=... NAME=... [ORG=...]` — see the
Makefile's ops block; `scripts/ops_run.sh` performs this section's setup
and tunnel automatically, reusing an already-open one), under the operator's own IAM
(Cognito `cognito-idp:ListUsers` + `cognito-idp:AdminCreateUser` +
`cognito-idp:AdminSetUserPassword`, plus `cognito-idp:AdminDisableUser` and
`cognito-idp:AdminUserGlobalSignOut` for `user deactivate` since task 064a, and
`cognito-idp:AdminGetUser` plus `cognito-idp:AdminEnableUser` for `user reactivate`
since task 066, and `cognito-idp:AdminDeleteSoftwareToken` for `user reset-app`,
nothing more — see `JUMPBOX.md` § Security notes). It is **not** run as an ECS
task: Cognito permission belongs to the human operator, not to a task
role, and the API task role gains no Cognito permission. Every command
verifies the resolved AWS account and user pool against the connected
database before acting and refuses on a mismatch (§ 3 has the commands).
One consequence of that guard to plan for: against a **fresh deployment**
(empty `app_user` — exactly the post-033-migration state) the database's
identity cannot be proven, so the first command requires an interactive
terminal for a typed confirmation. No flag lifts it and no piped or
scripted invocation can make that first write.

```bash
# 1. DB credentials from the generated cluster secret
DB_SECRET=$(aws ssm get-parameter --name /policy_atlas_v3/db/secret_name \
  --query Parameter.Value --output text)
aws secretsmanager get-secret-value --secret-id "$DB_SECRET" \
  --query SecretString --output text | python3 -m json.tool   # host, port, password

# 2. Retrieve and run the fixed-target command emitted by DatabaseStack
aws cloudformation describe-stacks --stack-name PaV3DatabaseStack \
  --query "Stacks[0].Outputs[?contains(OutputKey, 'PortForwardingCommand')].OutputValue | [0]" \
  --output text
# Run the returned command. The generated document defaults localhost to 15432.

# 3. In another shell
psql "postgresql://dbadmin:<password>@localhost:15432/policy_atlas_db?sslmode=require"
```

The document pins the Aurora writer endpoint and port 5432. To select a
different local port, append
`--parameters '{"localPortNumber":["15433"]}'`; callers cannot override the
remote target.

This change does not put backend-to-Aurora traffic through the jumpbox or NAT.
The Fargate task ENIs and Aurora ENIs remain in the same VPC private subnets,
where AWS's implicit `local` route applies, and Aurora independently allows
`BackendSG` on port 5432. The NAT route is used only for internet-bound traffic.

**Warning:** a locally booted API pointed at Aurora is a second instance
sharing the DB — the orphan sweep has no ownership lease and will interrupt the
staging service's executing walks (and vice versa). Tunnel for psql/inspection:
always fine. Local API against Aurora: only with the staging service stopped
(`aws ecs update-service --desired-count 0`).

## 7. Fonts

Averta/Zosia are licensed fonts served from a private S3 bucket
(`RemovalPolicy.DESTROY` — fonts are re-uploadable, never referenced directly by
the CloudFront distribution). `scripts/deploy.sh` fetches them into
`frontend/public/fonts/` before `vite build` so they ship inside the SPA bucket
like any other static asset. Binaries never enter the repo or the CDK asset tree
in committable form — CI's font-guard stays green.

The ops pages are a second build from the same `frontend/public/` folder, and
the deploy builds them first. So the deploy fetches the fonts before that build
too, and they ship inside the backend image under `ops-ui/fonts/`. If the ops
pages show a fallback font and the console says "Failed to decode downloaded
font", the bundle has no fonts: the ops service answered the font request with
the page itself.

**Upload the fonts as `woff2` (once per environment).** The pages ask for
`woff2` files first (a compressed web font format), and the build adds a
preload hint (a line that tells the browser to fetch the font early) only for
a `woff2` file it finds. The licence covers web use. From a folder holding the
licensed `.otf` files:

```bash
# 1. Convert the five Averta files to woff2 (fontTools, run once with uvx).
for weight in Light Regular Semibold Bold ExtraBold; do
  uvx --from fonttools --with brotli fonttools ttLib.woff2 compress "Averta-${weight}.otf"
done
# 2. Copy them into the environment's fonts bucket, beside the .otf files.
FONTS_BUCKET="$(aws ssm get-parameter --name /policy_atlas_v3/deploy/fonts_bucket_name \
  --query Parameter.Value --output text)"
aws s3 cp . "s3://${FONTS_BUCKET}/" --recursive --exclude '*' --include 'Averta-*.woff2'
```

Do it with each environment's credentials (staging, then production). The next
deploy copies the files into the build.

## 8. Rollback

- **The run queue (workers, resume, notices): settings, never an older
  image.** No image from before the run queue can run on its schema. So
  "deploy the previous image", as older entries below say, is not a way back
  past it. The way back is three settings in `infra/pa_config.json`, under the
  environment's `policy_atlas_config`, then a normal deploy:
  - `"worker_mode": "in_process"`: the API walks the runs again and the worker
    service drops to 0.
  - `"run_resume": false`: a run that lost its process ends `interrupted`
    instead of going on from its last finished step.
  - `"events_notify": false`: event streams read the table on a short timer
    instead of being woken by the database.

  Set one, two or all three, as far back as the problem needs. Anything else is
  a fix forward.
- **Task 033 (organisations): roll forward, not back.** The 033 migration's
  downgrade is schema-reversible but **data-destructive and chat-exposing**:
  it drops `conversation.created_by`, so every colleague's chat authorship
  is lost and pre-033 code lists *all* conversations on a task to its
  owner — a rollback after adoption exposes colleagues' private chats to
  the task owner (evidenced by
  `test_downgrade_erases_chat_authorship_exposing_colleague_chats`, which
  also proves a re-upgrade misattributes the rows rather than undoing the
  exposure). It also drops both `visibility` columns, so a later re-upgrade
  resets every row to `org` and no private choice can be reconstructed. The
  real safety net is the dark launch: with no organisations enrolled the
  behaviour is byte-identical to pre-033, and **de-enrolling an
  organisation reverts it without a deploy**. A schema downgrade is a last
  resort requiring a backup restore first (Aurora keeps automatic backups for
  7 days on staging and 35 days on production, `backup_retention_days` in
  `db_config.json` since task 064a).
- **Manual downgrade procedure (last resort — the ECS migration task runs
  `alembic upgrade head` only and has no downgrade path):** scale the API
  to zero → restore or snapshot the cluster → open the § 6 tunnel → from
  `backend/` run `DATABASE_URL=<tunnel-url> uv run alembic downgrade
  b3c7d914e0a2` → deploy the pre-033 image → scale up. Do not do this on a
  database that has enrolled organisations without owner sign-off on the
  chat-exposure consequence above.
- **Task 057 (queued ingest, document store, SQL retrieval):** two independent
  rollbacks. *The reading stage:* set `backend.ingest_mode` to `in_process` in
  `pa_config.json` and deploy; the queue and function stay but receive nothing.
  Messages already in flight finish or dead-letter harmlessly (the row guard
  ignores a result for a row the new run has re-queued). *Retrieval and the
  store:* deploy the previous image, then (last resort, § 6 tunnel, API scaled to
  zero) `uv run alembic downgrade 152a234e2391`, which drops the three task 057
  revisions in order: the JSON vector column is rebuilt from the binary vectors
  at float32 precision (the pre-057 JSON held float64; search order can differ on
  near-ties), the backfilled `tokens` and `embedding` columns are dropped, the
  `queued` status and the two link-row columns (`ingested_by_run_id`,
  `fetched_from`) are dropped (rows in `queued` are set to `not_attempted`
  first). Snapshots stored by the body-hash key stay valid rows for the old
  code. Tested on the test database
  (`tests/core/test_migration_057_document_store.py`); not rehearsed on staging.
- **Each migration commits on its own (task 057):** Alembic now runs one transaction
  per revision. A downgrade that is refused part-way (a guard that stops it) leaves the
  revisions above the refusal already undone and committed; check `alembic current`
  afterwards and decide whether to upgrade back to head or carry on. Before task 057 a
  refusal rolled the whole downgrade back.
- **Task 064a (security quick wins):** every change reverts by deploying the
  previous image and CDK state, with four notes. The one migration adds an
  index only; its downgrade drops the index. The Cognito pool now has deletion
  protection: a deliberate pool replacement must turn it off first, which is
  the point. Lowering `backup_retention_days` again discards the backups older
  than the new value. The 12-character password minimum cannot be undone for
  people who already set a longer password, which is harmless.
- **Task 068a (announcement email):** four independent rollbacks, in the order of how
  much they undo.
  - *Stop sending:* set `email.announcements` false and deploy. Leave `email.pictures`
    true, so pictures in emails already sent keep working. The send routes answer 503;
    the tables and the record of sent announcements stay.
  - *Picture hosting:* set `email.pictures` false and deploy. The CloudFront path goes
    and pictures in sent emails break. The bucket is kept (not deleted), but switching
    back on creates a new, empty bucket: the old pictures stay broken unless someone
    copies the objects across. Do this only if the path itself is the problem.
  - *DMARC:* the record follows `email.enabled`. To remove only the record, delete the
    `TxtRecord` in `infra/infra/components/email.py` and deploy.
  - *Schema (last resort):* stop both services, `alembic downgrade a3c9e1f7b2d4`
    through the § 6 tunnel, deploy the image from before this task. The downgrade drops
    the three tables (`announcement`, `announcement_recipient`, `announcement_draft`):
    the record of every announcement goes, and so does every unsent draft. It also
    drops everyone's opt-out and unsubscribe token: links in emails already sent stop
    working, and after a later upgrade people who unsubscribed are subscribed again. Tested on the test
    database (`tests/core/test_migration_announcements.py`).
- **Task 064b (firewall and CAPTCHA):** three levels, no data to restore.
  `waf.mode: count` undoes a block without removing anything; `waf.captcha:
  false` removes the CAPTCHA rule and the puzzle; `waf.enabled: false` removes
  the whole firewall, its log group included. Each is a config change and a
  normal deploy. The emergency switch in § 4 "The firewall" detaches the
  firewall in seconds without a deploy. The WAF API key is harmless to leave
  behind.
- **Automation:** disable the GitHub Environment or revoke its OIDC role trust to
  stop new deploys, then revert the workflow change. This does not repair an
  already interrupted stop→migrate→scale sequence; use the recovery procedure in
  § 4 against the exact deployed SHA.

- **Repo:** single squash-revert removes `infra/` plus the two named backend
  touches (auth congruence edit, pool sizing) — both regression-tested by the
  suites they ship with.
- **Cloud (non-prod):** `cdk destroy PaV3AppStack PaV3DatabaseStack` — Aurora
  takes a final snapshot via its removal policy on delete. Two manual
  preconditions: disable the cluster's deletion protection first
  (`aws rds modify-db-cluster --db-cluster-identifier policy-atlas-v3-db-cluster --no-deletion-protection`),
  and empty the fonts bucket (CloudFormation cannot delete a non-empty
  bucket). `PaV3CertStack` / `PaV3NetworkStack` destroy cleanly.
- **Cognito pool:** `RemovalPolicy.RETAIN` — deletion is owner-sign-off-only,
  never automatic, since recreating the pool mints new `sub`s and silently
  orphans owner-scoped tasks. NB `RETAIN` protects the *pool and its
  users* from stack deletion, **not** identity continuity across a
  destroy/redeploy: a redeployed stack creates a *new* pool (new issuer, new
  `sub`s) and the retained pool is orphaned outside CloudFormation. To keep
  the same identities after a destroy, re-import the retained pool
  (`cdk import`) instead of letting the redeploy mint a fresh one.
- **Blast radius:** no rollback step can touch a v2-managed resource (v2 is
  read-only from this repo, structurally). v3 DNS records live only in the v3
  zone; worst case is the v3 domain going dark — v2 is never affected.
