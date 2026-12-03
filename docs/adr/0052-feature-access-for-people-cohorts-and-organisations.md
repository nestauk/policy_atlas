# ADR 0052 — Feature access is set on the ops pages for people, cohorts and organisations, and the server enforces it

- **Status:** Accepted — 2026-12-03 (owner, task 072 plan gate).
- **Date:** 2026-12-03
- **Task:** [072-capability-access](../tasks/072-capability-access/contract.md).
- **Builds on:** ADR 0046 (the ops server, its database login `pa_ops`, the audit table
  `ops_action`, quota overrides, cohorts) · ADR 0045 (the quota rule).
- **Amends:** ADR 0042 decision 9 · ADR 0046 decision 2 and its cohorts amendment ·
  ADR 0045, in the one point named in decision 8 below.

## Context

Before this decision, a capability (a type of analysis: Evidence search, Theory of
change, Options scoping) was on or off for a whole environment.

- Theory of change had a build flag (a value fixed when the web app is built) and a
  server setting. Both were on for staging only.
- Options scoping had only the build flag. The server did not check it, so a signed-in
  person could create such a task on production through the API (finding M-01 of the
  task 064 security review).
- Evidence search was always on.

The team wants to give a capability to some people first: one person, a pilot cohort, or
an organisation. A build flag cannot do that, and a change needs a deploy.

## Decision

1. **A feature is a part of the product that is on or off for each person.** Today each
   feature is one capability and uses the same key. The word "capability" keeps its
   product meaning. A later feature need not be a capability.
2. **Settings are stored rows.** Table `feature_access` holds an on or off for one feature
   on one person, cohort or organisation. No row means "inherit". Table `feature_default`
   holds, for each feature, the environment's default and its position.
3. **One rule gives a person's access:** the person's own setting, then a cohort's, then
   the organisation's, then the default. One function computes it, and task creation,
   `/me` and the ops pages all call it.
4. **The default has two sources.** `infra/pa_config.json` gives the starting value for
   each environment (all three on for staging, Evidence search only for production). A
   default that an operator changes on the ops pages is stored and wins over the
   configuration. With no configuration at all, only Evidence search is on.
5. **The server enforces access when a task is created**, for all three capabilities,
   with the existing error `capability_not_enabled`. Reads and runs of an existing task
   are not checked: switching a feature off stops new tasks only.
6. **The web app reads the person's features from `/me`.** The two build flags and the
   server setting `POLICY_ATLAS_THEORY_OF_CHANGE` go. A feature that is off shows as
   "Coming soon". This amends ADR 0046 decision 2 in one point: the public `/me` answer
   gains a field. The public API still mounts no ops route.
7. **No exemption.** The rule does not read the administrator or ops grades.
8. **Among several cohorts, the most generous value wins**, for features (on wins) and
   for both quotas ("no limit" first, then the highest number). This replaces "the cohort
   joined most recently" in ADR 0046's cohorts amendment, the cohort level of the quota
   rule that ADR 0045 began. The order of
   the levels does not change: a person's own value still wins over every cohort.
9. **The order of the features on the New page** is set on the ops pages, one order for
   each environment, the same for every person.
10. **Every change leaves an audit row** in `ops_action`. Only a person with the ops role
    can read or change defaults and settings.

## Alternatives considered

- **Keep environment switches and add a server check for Options scoping.** It closes
  M-01 but gives no access for one cohort, and a change still needs a deploy.
- **Columns on the person, cohort and organisation tables, as the quotas have.** Each new
  feature would need three new columns. A row for each setting needs one small migration
  for a new feature.
- **Defaults in the configuration file only.** Fewer parts, and a change is a reviewed
  commit. The owner chose to change defaults on the ops pages, with the file as the
  starting value.
- **The cohort joined last wins** (the quota rule until now). The owner chose the most
  generous value: it needs no join order, and a pilot cohort gives access in every case.
- **An outside feature-flag service.** A new dependency and new runtime egress for three
  switches.

## Consequences

- An operator can open a capability to a pilot group on production without a deploy, and
  can soft-launch a new version: the new version arrives as a new feature, and the
  operator turns the old one off and the new one on for a group.
- Each task creation reads the settings and the defaults: two small queries. Each `/me`
  call makes a third, for the order.
- A change to a setting shows on a person's New page after a reload of the app. The
  server enforces it at the next request.
- A person in several cohorts with different quotas can get a higher limit after the
  deploy than before. No one gets a lower one.
- The configuration cannot say "nothing on"; only stored defaults can.
- An older deferred entry (`docs/deferred.md`, linked source tasks) names "before Options
  scoping is turned on in production" as its condition. This decision sets no condition
  on turning Options scoping on; that entry stays as it is.
- Rollback restores the code and `infra/pa_config.json` together. The two tables stay.
  The previous release has no server check for Options scoping, so after a rollback a
  hand-made request can create such a task on production again, as before this decision.
