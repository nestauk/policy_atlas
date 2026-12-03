# Task contract: 072-capability-access

> **Status:** revision 4: revision 3 plus the owner ruling of 2026-12-03 on cohorts (A2, A5;
> § Owner rulings). Revision 3 was revision 2 (approved) plus the contract-stage
> adversarial review (Codex, read-only, 12 findings: § Folded findings).
> Contract approved: 2026-12-02 (owner, in chat, revision 2) and 2026-12-03 (revisions 3
> and 4, with the fourth spec file) · Plan approved: 2026-12-03 (owner, in chat) · ADR:
> [0052](../../adr/0052-feature-access-for-people-cohorts-and-organisations.md).
> Branch `task/072-capability-access`. Tier 4 (a migration and production config).
> Screens and copy: [design-annex.md](design-annex.md) version 3. Rubric:
> [rubric.md](rubric.md).

## Goal

An operator decides on the ops pages who can use which feature of Policy Atlas. Each
feature has a default for the environment, and a person, a cohort or an organisation can
have its own setting. The operator also sets the order in which the features appear on
the product's New page. The first three features are the three capabilities: Evidence
search, Theory of change and Options scoping.

Today the two newer capabilities are on or off for a whole environment, by settings that
are fixed when the product is built and deployed. This slice replaces those settings.

## Deliverable

One PR on `task/072-capability-access` with four steps (§ The work):

- A. The table, the rule that works out a person's access, and the starting defaults.
- B. The server enforces access when a task is created, and tells the web app what the
  signed-in person has.
- C. The ops routes that read and change defaults and settings.
- D. The Features tab, the Manage features page and the three row-menu items.

"Shipped" means: on staging every feature is on for everyone. On production only Evidence
search is on, an operator turns Theory of change on for one cohort, and a member of that
cohort can create a theory-of-change task while a person outside it cannot.

## Terms

| Term | Meaning |
|---|---|
| **Capability** | The product's word for a type of analysis (`docs/specs/vocabulary.md`). In the code: `task.capability`, with the values `evidence_search`, `theory_of_change`, `options_scoping`. Unchanged by this slice. |
| **Feature** | New. A part of the product that is on or off for each person. Today each feature is one capability and uses the same key. Later a feature can be something that is not a capability. |
| **Default** | A feature's value for a person when no setting applies. One value for each feature in each environment. Table `feature_default`. |
| **Order** | The position of each feature on the product's New page. One order for each environment, the same for every person. Table `feature_default`. |
| **Starting default** | The default before an operator changes it. It comes from `infra/pa_config.json`. |
| **Setting** | A stored on or off for one feature on one **subject**. No setting means "inherit". Table `feature_access`. |
| **Subject** | A person, a cohort or an organisation. |
| **Access** | What one person gets for one feature after the rule in A2, with its **source** (this person, a named cohort, a named organisation, or the default). |
| **Ops server / public API** | The two backend services. The ops server is reachable only from the office; the public API serves the product (ADR 0046). |
| **`pa_ops`** | The ops server's restricted database login (ADR 0046). |
| **`/me`** | `GET /api/v1/me`, the public API route that tells the web app who is signed in. |
| **Build flag** | A value fixed when the web app is built (`VITE_OPTIONS_SCOPING`, `VITE_THEORY_OF_CHANGE`). |
| **M-01** | Finding in the security review of task 064: Options scoping is blocked only in the browser, so a signed-in person can create such a task on production through the API. |

## Read first

- [ADR 0046](../../adr/0046-ops-service-ops-pages-self-signup-and-ops-database-login.md):
  the ops service, `pa_ops`, the audit row, quota overrides (§5) and the cohorts amendment,
  which ends "Feature versions per cohort are the next task."
- [ADR 0042](../../adr/0042-theory-of-change-task-kind.md) decision 9 and its amendment:
  the server setting that guards theory-of-change creation. This slice replaces it.
- [ADR 0045](../../adr/0045-per-user-run-cap-task-quota-offboarding.md): the quota rule
  that A2 copies.
- `backend/src/policy_atlas/api/routers/common.py` `effective_limits`: the precedent for A2.
- `docs/specs/vocabulary.md` (Capability), `docs/specs/product.md` line 63 (build flags),
  `docs/specs/system/web-api.md` (`/me`, the ops host).
- `docs/knowledge/pa-ops-grants-postgres-facts.md`; the knowledge entries "A frontend label
  list is tested against the API's labels" and "Widening an auth boundary needs sweeps for
  both anonymous and signed-in outsiders".
- `docs/tasks/064-security-hardening/original_review.md` § M-01.
- [065 contract](../065-accounts/contract.md) and
  [068 contract](../068-ops-announcements/contract.md): precedent for ops work.
- No product spec covers the ops pages; ADR 0046 and this contract are the intent.

## What exists today

| Capability | Browser | Server | This slice |
|---|---|---|---|
| Evidence search | Always on | Always on | Becomes a feature, on by default everywhere |
| Theory of change | Build flag, set on staging only | Setting `theory_of_change_enabled`, on for staging in `pa_config.json`; `create_task` answers 422 `capability_not_enabled` | Both replaced |
| Options scoping | Build flag, set on staging only | **No check** (M-01) | Flag replaced; the server check is new |
| Mapping stakeholders | "Coming soon" for everyone | Does not exist | **Do not change** |

Tasks that already exist stay readable and runnable when their capability is off. **Do not
change** that.

## The work

### Step A — table, access rule, starting defaults

**A1. Schema** (one migration after `d4e7a2c9f1b6`, reversible):
- Table `feature_access`: `feature` (text), `user_id`, `cohort_id`, `org_id` (each
  nullable, each a foreign key that deletes the row with its subject), `enabled` (boolean,
  not null), `updated_at`. Exactly one of the three subject columns is set. One row at
  most for each feature and subject.
- Table `feature_default`: `feature` (text, the key), `enabled` (boolean, nullable),
  `position` (integer, nullable), `updated_at`. A null `enabled` means the starting
  default (A3). A null `position` means the order of the code's list.
- In both tables `feature` is checked against the closed list of feature keys. A later
  feature is one migration that widens the check, plus one line in the code's list.
- The migration writes no rows.
- Grants for `pa_ops`: `SELECT, INSERT, UPDATE, DELETE` on `feature_access`; `SELECT,
  INSERT, UPDATE` on `feature_default`. The test that
  pins the `pa_ops` permission list changes to match and in no other way.
- A `feature_default` row exists once an operator has changed that feature's default or
  the order. `position` is written only by C6, which writes every feature's position in
  one transaction; the database does not check positions.
- The downgrade drops both tables. At its start it counts the rows of both. If either
  holds a row it raises a named error before any change, and both tables stay, because
  the rows are operator decisions.

**A2. Access rule** (one function beside `effective_limits`; every reader uses it):
- For one person and one feature, the first that exists wins: the person's own setting ·
  a cohort's setting · the organisation's setting · the default.
- In several cohorts with a setting for the feature, the most generous wins: the
  feature is on when any of those cohorts says on. The source is the cohort that says on
  (the first by name when there are several).
- The most generous rule works among cohorts only. A person's own setting still wins over
  every cohort, and a cohort's off still wins over an organisation's on.
- The default is the stored default when it exists, and the starting default (A3) when
  not. A stored default wins over the configuration.
- The result carries its source.
- The rule does not read `is_admin` or `is_ops`. An administrator gets a feature the same
  way as everyone else.
- A person with no `app_user` row gets the defaults.

**A3. Starting defaults:**
- `infra/pa_config.json` gets a list of features that are on by default: all three on
  staging, `evidence_search` only on production. The stack passes the same value to both services (the public API and
  the ops server) as one environment variable, so that both give the same answer (I1).
- An empty value counts as not set. The configuration cannot say "nothing on"; only
  stored defaults can.
- With no value set, the server's starting default is Evidence search only.
- `make dev` and the test settings turn all three on.
- **A5. The same cohort rule for quotas.** `effective_limits` changes in one point, for
  each of the two limits (tasks in a year, simultaneous tasks): in several cohorts that
  set the limit, the most generous wins in place of the cohort joined last. "No limit"
  (stored as 0) is the most generous; after that, the highest number. The source is the
  cohort that gave the value (the first by name when equal). Nothing else in the quota
  rule changes. On deploy, a person in several cohorts with different limits can get a
  higher limit than before; no one gets a lower one. The cohort quota page's line changes
  to match (annex).
- **A4. Order.** One function returns the feature keys in order: by stored position, and
  the features without one after them in the order of the code's list.
- The key `theory_of_change` in `pa_config.json`, the variable
  `POLICY_ATLAS_THEORY_OF_CHANGE` and `Settings.theory_of_change_enabled` go.

### Step B — the product enforces and reports access

**B1.** `create_task` refuses a capability whose feature is off for the caller: 422
`capability_not_enabled`, as today for Theory of change. This holds for all three
capabilities and closes M-01 for task creation.

**B2.** The check covers every place where a signed-in person creates a task. The sweep
of the code (in the plan) found one: `create_task`. Two other places write a task row and
are exempt, because no signed-in person is involved and neither is reachable from the
product: the command-line agent (`runtime/agent.py` `_write_plan_row`) and the eval
scripts. New work on an existing task (a run, a longlist, an option search, a
theory-of-change check) is not task creation; B5 covers it.

**B3.** `/me` gains `features`: a list in the order of A4, each entry a feature key and
true or false from A2.

**B4.** The web app reads `features` from `/me` in place of the two build flags. The flags
go from the code, `scripts/deploy.sh`, the `Makefile` and the test configurations. Until
`/me` answers, and when the answer has no `features`, only Evidence search can be chosen.
The New page shows the feature rows in the order `/me` gives, and rows that are not
features after them. The web app reads `/me` once for each load of the app. When task
creation answers `capability_not_enabled`, the web app reads `/me` again.

The flag removal changes these test lanes, and each keeps a test of the new behaviour:
the frontend unit tests (`capabilities.test.ts`, `NewTaskView.test.tsx`), the mock API
fixtures that the browser tests use, the backend settings tests and test settings, and
the infra unit tests.

**B5.** Routes that read or run an existing task do not check features.

### Step C — ops routes

All on the ops server, all behind `require_ops`, each write with one `ops_action` audit
row in the same transaction that names the feature, the subject and the old and new value.

- **C1.** `GET /api/v1/ops/features`: the features in the order of A4; for each feature its default and the number of
  people with access out of the number of people (deactivated people are not counted);
  and every subject with at least one setting, with its kind, name, member count and
  settings.
- **C2.** `POST /api/v1/ops/features/{feature}/default` with on or off. It writes the
  stored default. Action `feature.default`.
- **C6.** `POST /api/v1/ops/features/order` with the full list of feature keys in the new
  order. A list that is not exactly the known keys, each once, is refused. Action
  `feature.order`.
- **C3.** `POST /api/v1/ops/people/features`, `POST /api/v1/ops/cohorts/{cohort_id}/features`,
  `POST /api/v1/ops/organisations/{org_id}/features`: the same shapes as the three quota
  routes. The body gives every feature a value: on, off or null (inherit). A missing
  feature is refused, so a setting cannot be cleared by accident. Null deletes the row.
  Actions `person.features`, `cohort.features`, `org.features`. The people route takes a
  list of people, as the quota route does, and writes one audit row for each person.
- **C4.** The people, cohort and organisation read routes each gain the subject's own
  settings. The people route also gains each person's access with its source.
- **C5.** `frontend/openapi-ops.json` and the generated types change through
  `make openapi-sync` only.

### Step D — ops pages

Built from [design-annex.md](design-annex.md): the Features section in the top bar, the
Features tab, the default dialog, the two move items, the Manage features page at three routes, and "Manage
features…" in the three row menus. The feature names on the pages are tested against the
feature keys the API reports.

## Invariants

| Id | Invariant |
|---|---|
| I1 | A person's access to a feature is the same in every place that asks: task creation, `/me`, the ops pages. One function computes it. |
| I2 | A missing value never grants access: an unknown feature key is refused, and the server default with no configuration is Evidence search only. |
| I3 | The browser never decides access. With a feature off, the API refuses the task even when the request is made by hand. |
| I4 | Every change to a default or a setting leaves one `ops_action` row. |
| I5 | Only a person with the ops role can read or change defaults and settings. The public API has no route that writes them. |
| I6 | Deleting a person, cohort or organisation removes its settings. |
| I7 | A change takes effect on the server at the person's next request. No sign-out, no deploy. The New page shows it at the next load of the app, or after a refused creation. |
| I8 | An existing task stays readable and runnable when its capability is switched off. |
| I9 | The order is the same for every person in an environment, and it changes no one's access. |

## Scope / Out of scope

- **In:** `backend` (schema, one migration, `common.py`, `tasks.py`, `me.py`, `ops.py`,
  `ops/commands.py`, settings, contracts); `frontend/src/ops` (shell, routes, api, three
  views, two new views, mock fixtures); `frontend/src/lib/capabilities.ts` and its
  readers; `infra/pa_config.json` and the stack's environment wiring; `scripts/deploy.sh`,
  `Makefile`, test configurations (flag removal only);
  `scripts/evals/theory_of_change/gt_eval.py` (one line: the new setting);
  `frontend/README.md` and `docs/agentic-ops/environment.md` (the flag text);
  `docs/specs/vocabulary.md`, `product.md`, `web-api.md`, and the theory-of-change
  `capability.md`; ADR 0052; `docs/deferred.md`.
- **Out:**
  - Features that are not capabilities. The table and the pages can hold them; none is added.
  - Versions of a feature ("version 2 of search for this cohort"). On or off only.
  - Settings for several ticked people at once.
  - A command-line command for features. The ops pages are the only way.
  - Dates on a setting (on until a day). A cohort's dates stay information only.
  - A page for the `ops_action` log (already deferred).
  - Any change to quotas other than A5, to `is_admin`, or to who can read a task.
  - Mapping stakeholders.

## Deferred work this slice touches

- **Takes in:** M-01 (never tracked as deferred; closed by B1 and B2).
- **Takes in, in part:** `docs/deferred.md`, theory-of-change seams, "removing the build
  flag": B4 removes it.
- **Leaves:** `docs/deferred.md`, linked source tasks (the readers in
  `api/read_models/repository.py`). Owner ruling 4: not in this slice.
- **Leaves:** the quota page reads the whole people list to find one person. The Manage
  features page does the same. The condition (a few hundred people) is unchanged. C4 adds
  no query for each person: access for all people is read in two queries.

## Constraints & approval gates

This slice needs the owner's approval for each of these. Approval of this contract gives it.

| Gate | What |
|---|---|
| Schema | Tables `feature_access` and `feature_default`, one migration, new `pa_ops` grants |
| Auth | Who can create which kind of task changes from "the environment decides" to "the access rule decides" |
| Public interface | `/me` gains `features`; six new ops routes; three ops read routes gain fields |
| Production config | `pa_config.json`: `theory_of_change` goes, the starting defaults arrive; one environment variable replaces another on both services |
| Deploy scripts | The two build flags go from `scripts/deploy.sh` and the `Makefile` |
| Spec | Four spec files change (§ Spec changes) |

No new dependency. No change to CI. No runtime egress.

**Deploy order.** `scripts/deploy.sh` already does what this slice needs: it stops both
services, runs the migration, starts the public API, publishes the web app, then starts
the ops server. No change to the script's order. B4's rule (no `features` means Evidence search only) makes a wrong order safe:
staging would lose the two newer capabilities for a few minutes, and production would see
no change.

**Rollback.** Restore the previous revision of the code **and** of `infra/pa_config.json`
together (one `git revert` of the merge), then deploy: the previous release reads the old
setting, which only the previous configuration carries. Then the previous web app. The
tables stay. The migration's downgrade is needed only to remove them and refuses while
they hold rows.

## Spec changes (need the owner's yes)

- `vocabulary.md`: add **Feature** as in § Terms, and say that the ops pages use it.
- `product.md` line 63: replace "only when their build flags are set" with "only for
  people who have the feature (ADR 0052)".
- `web-api.md`: `/me` gains `features`; the ops host gains the routes in step C.
- `capabilities/theory-of-change/capability.md` (the lines about the build flag and the
  server setting): point to features.
- ADR 0052 amends ADR 0046 decision 2 in one point (`/me` gains a field; the public API
  still mounts no ops route) and replaces ADR 0042 decision 9 (the server setting). It also amends ADR 0046's cohorts amendment and ADR 0045 in one
  point: among several cohorts, the most generous value wins, for quotas and features.

## Public / private boundary

Everything in this slice is public-safe: code, the table definition, the mock and its
invented example people. No real names, no settings from a live environment, in any
committed file.

## Design annex

[design-annex.md](design-annex.md) version 3 (mock:
<https://claude.ai/artifact/Cn6cZT8ctD9iM4u9s1HbNM>), frozen 2026-12-02. This contract pins behaviours, states, interfaces and invariants;
looks live in the annex. Polish round budget: 2 rounds at the end of build and 2 at the
end of review.

## Model route

n/a. No inference, no prompt change.

## Disciplines binding this slice

- **Model only what behaves.** No version, no expiry date, no description column, no
  "kind of feature".
- **Reuse.** The access rule copies `effective_limits`; the routes copy the quota routes;
  the page copies `QuotaView`. A new helper needs a reason in the plan.
- **Fail closed** (I2).
- Leave deferred seams in [docs/deferred.md](../../deferred.md), not silent omissions.

## Stop conditions

Halt and escalate when: a gate outside the table above is hit; the sweep in B2 finds a
creation path that cannot take the check without a design change; the removal of the
build flags breaks a test lane in a way that needs a new mechanism; scope would grow past
this slice; or the turn or token budget is spent.

## Acceptance checks

- `make verify` green.
- Deterministic tests, one for each behaviour, at a public boundary:
  - A4, C6 and B3: a saved order comes back from the ops route and from `/me`; a list
    with a missing or unknown key is refused.
  - A5: two cohorts with different limits give the higher one; "no limit" beats a number.
  - A2: each rung of the rule, on from one of two cohorts, the stored default over the starting
    default, an off on a person over an on from a cohort.
  - B1 and B2: each capability refused when off and accepted when on, for a request made
    without the browser.
  - B3: `/me` reports the same access as the rule.
  - B5: an existing task is readable after its capability is switched off.
  - C: each route's write, its audit row, its refusal without the ops role, a refused body
    with a missing feature.
  - A1: the migration round trip; the `pa_ops` grant list.
  - D: the Features tab, the dialog, the Manage features page for each kind of subject,
    the three menu items; the New page with a feature off and with no `features`.
- No AI eval applies.
- **Live check on staging** (scope: the changed surfaces and one cheap full chain):
  1. After deploy, all three capabilities can be chosen on the New page, with no setting.
  2. Turn Options scoping off for one test person; that person sees "Coming soon" and a
     hand-made API request is refused; another person is not affected.
  3. Clear the setting; the person has it again.
  4. Turn a default off and on again through the dialog; the counts change.
  5. Move a feature up; the New page shows the new order; move it back.
  6. The six actions are in `ops_action`.
- **Live check on production**, after the owner's go: the Features tab shows Evidence
  search on and the other two off; a hand-made request for a theory-of-change task and one
  for an options-scoping task are both refused.

## Verification evidence expected

In [verification.md](verification.md): the `make verify` result, the test list mapped to
the rubric rows, the list of creation paths found by the B2 sweep and what each got, the
live-check notes with the `ops_action` rows, a diff summary, the public-safety
confirmation, known gaps.

## Risk tier & review focus

**Tier 4**: a migration and production config, with schema, auth and public interface
gates. So: a human-approved plan, ADR 0052, the rollback above, the security lane, and
adversarial reviews of the contract, the plan and the code.

Focus: a creation path that misses the check (I3); a fail-open default (I2); the rule
giving different answers in two places (I1); a write route reachable without the ops role
(I5); over-abstraction for features that do not exist yet.

## Owner rulings (2026-12-02, in chat)

1. The wireframes are good. The tab is "Features" and the menu item is "Manage features…".
2. Defaults change on the ops pages. A stored default wins over `pa_config.json`, which
   gives only the starting values.
3. The Defaults section also sets the order of the features on the product's New page
   (A4, B3, B4, C6).
4. The fix for linked source tasks is not in this slice, and this slice sets no
   condition on turning Options scoping on.
5. Administrators get no exemption, for now.
6. A feature that is off shows as "Coming soon".
7. Evidence search can be switched off like the others. The expected use is a soft launch:
   a new version arrives as a new feature, and an operator turns the old one off and the
   new one on for a group.

8. (2026-12-03) A person in several cohorts gets the most generous value among them,
   for features and for both quotas (A2, A5). The order of the rungs stays: person, then
   cohort, then organisation, then default.
9. (2026-12-03) The full `make verify` runs once, at the exit (plan, § Gate map).

## Folded findings (contract-stage adversarial review, 2026-12-02)

Codex, read-only. The raw record is not committed. It did not report on `docs/deferred.md`
or on the two closed-list tests; the plan's own sweep covers those.

| # | Finding | Grade | Result |
|---|---|---|---|
| 1 | The command-line agent writes a task row with no check | Blocker as reported; minor after a check of the code | It is a local command with no signed-in person, not reachable from the product. B2 names it as exempt |
| 2 | B2 did not separate "new task" from "new work on an existing task" | Material | B2 rewritten; new work is B5 |
| 3 | No tie-break for cohorts joined at the same instant | Material | Overtaken by owner ruling 8: the join time is no longer read |
| 4 | The two services could get different starting defaults | Material | A3; rubric 16 |
| 5 | The rollback text was wrong after the configuration change; deploy order left out the migration and the ops server | Material | § Constraints, both paragraphs |
| 6 | The downgrade rule did not say "check before any change" | Material | A1; rubric 9 |
| 7 | Audit rows for the people route, which takes a list | Material | C3; rubric 25 |
| 8 | Rubric 28 did not test deleting a person | Material | Rubric 28 |
| 9 | Flag removal: a search alone can pass while tests are lost | Material | B4 lists the lanes; rubric 21 |
| 10 | ADR 0046 says `/me` is unchanged | Material | § Spec changes: ADR 0052 amends it |
| 11 | No database check on positions | Minor | A1 states that only C6 writes them |
| 12 | A simpler design: separate tables for default and order | Minor | Not taken: one row for each feature is the smaller schema. A1 states when a row exists |

Also folded from the plan's sweep of the code: the web app reads `/me` once for each load
(I7, B4); two more files in scope (`gt_eval.py`, the theory-of-change `capability.md`);
access for all people costs two queries (§ Deferred work).
