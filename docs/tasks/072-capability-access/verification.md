# Verification: 072-capability-access

Evidence for the build phase (steps 5 and 6), written 2026-12-03 against commit `f1f5d9f1`
on `task/072-capability-access`. The review stack (step 7) ran on the same day and added **Review findings** and
**Rubric status**; its fixes are in the commit after `803ef08e`.

## Commands run

| Command | Result | Notes |
|---|---:|---|
| `COMPOSE_PROJECT_NAME=policy_atlas make verify` | pass | Exit 0 on the third run. Backend: 5,381 tests passed. Frontend: 157 files, 2,192 tests passed; the build passed. `okf-validate`: 205 concepts, 0 violations. `drift-check: OK`. Lint: 0 errors, 1 warning that is older than this slice (`views/splash/SplashField.tsx:181`). |
| `COMPOSE_PROJECT_NAME=policy_atlas make verify` (review phase) | pass | Twice: the baseline before the review lanes, and after the review fixes. After the fixes: backend 5,386 tests passed; frontend 157 files, 2,197 tests passed; infra 178 passed; `okf-validate`: 210 concepts, 0 violations; `drift-check: OK`. |
| `make frontend-verify-fast` | pass | After each frontend phase and after the simplify pass. |
| `make deploy-build-guard-test` | pass | Phase 4 (the deploy script lost the two build flags). |
| `cd frontend && pnpm e2e` | pass | The browser tests against the mock API, 36 tests, in Phase 4. The plan calls this "the mock browser lane"; there is no make target for it. |
| `make -C infra test` | pass | 178 tests in Phase 2; also part of `make verify`. |

**The first two full runs were red.** Both causes are fixed in `f1f5d9f1`:

1. `test_ingest_full_text.py::test_migration_roundtrip_and_checks` pins the number of
   tables (66, now 68). It is the sixth copy of that pin. The fast lane leaves this file
   out, so only the full run sees it.
2. `test_screen_partition_parity.py::test_task_first_partition_returns_the_same_rows`
   failed in both runs and passed alone. Cause: an older test,
   `test_tasks_router.py::test_task_with_a_run_reports_source_count_as_included_screens`,
   commits screening rows and never removed them. The parity test reads the whole
   screening table. The leak is also on `dev`; this slice's new test files changed which
   files share a worker, and that exposed it. The older test now removes its rows.

The plan's gate map (owner ruling 9) ran the full `make verify` once, at the exit. So both
faults showed here and not at the phase where they began, as the ruling expected.

## Checks beyond the build

- **Deterministic tests**, by rubric row:

| Row | Test |
|---|---|
| 9 | `tests/core/test_migration_feature_access.py`: `test_the_revision_round_trips_on_empty_tables`, `test_the_downgrade_refuses_while_a_setting_is_stored`, `test_the_downgrade_refuses_while_a_default_is_stored` |
| 10 | `tests/core/test_feature_tables.py`: `test_a_setting_with_two_subjects_is_refused`, `test_a_second_setting_for_the_same_feature_and_subject_is_refused`, `test_an_unknown_feature_key_is_refused_for_a_default`, `..._for_a_setting` |
| 11 | `tests/ops/test_pa_ops_login.py`: `test_pa_ops_grants_are_exactly_the_contract_list`, `test_pa_ops_runs_the_feature_reads_and_writes`; `tests/core/test_feature_tables.py`: `test_pa_ops_reads_inserts_updates_and_deletes_settings`, `test_pa_ops_reads_inserts_and_updates_defaults` |
| 12 | `tests/api/test_feature_access.py`: `test_the_person_wins_over_every_cohort`, `test_a_cohort_wins_over_the_organisation`, `test_the_organisation_wins_over_the_default`, `test_a_stored_default_wins_over_the_starting_default`, `test_with_no_configuration_only_evidence_search_is_on` |
| 13 | `test_on_from_one_of_two_cohorts_wins_and_names_that_cohort`, `test_two_cohorts_that_say_on_name_the_first_by_name`, and the first two tests of row 12 |
| 14 | `test_an_administrator_gets_no_feature_the_rule_does_not_give`; the guard in `test_admin_leg.py` is unchanged |
| 15 | `test_with_no_configuration_only_evidence_search_is_on`; `tests/api/test_settings.py`: `test_with_no_features_configured_only_evidence_search_is_on`, `test_the_features_on_list_is_read_comma_separated`, `test_an_unknown_feature_key_stops_the_server` |
| 16 | `infra/tests/unit/test_service_wiring.py::test_both_services_start_with_the_same_features_in_each_environment`, and the two exact environment maps. Grep: see below |
| 17 | `tests/api/test_task_links.py::test_a_task_is_created_only_while_its_capability_feature_is_on_for_the_caller` (three capabilities) |
| 18 | § Places that write a task row, below |
| 19 | `tests/api/test_feature_access.py::test_me_reports_the_rules_answer_in_the_saved_order` |
| 20 | `NewTaskView.test.tsx` (five tests: on, off, before `/me`, no `features`, the deep link), `mutations.test.ts` ("reads /me again when the API refuses a capability that is not enabled"), `capabilities.test.ts` |
| 21 | Grep, below; the lanes of B4 each keep a test (rows 15, 16, 20, and the mock fixtures behind `pnpm e2e`) |
| 22 | `test_a_task_still_reads_after_its_capability_is_switched_off` |
| 23 | `tests/api/test_ops_router.py::test_features_page_counts_people_without_the_deactivated_and_lists_subjects` |
| 24 | `test_default_route_stores_the_default_and_writes_one_audit_row` |
| 25 | `test_settings_routes_save_on_off_and_inherit_with_one_audit_row_each` |
| 26 | `test_a_features_body_with_a_missing_feature_is_refused_and_changes_nothing` |
| 27 | `test_every_ops_route_refuses_without_a_token_or_the_role` (six routes added); `test_service_role.py::test_api_mode_excludes_ops_routes_and_static_bundle` (unchanged) |
| 28 | `tests/core/test_feature_tables.py`: `test_deleting_a_person_removes_their_settings`, `..._a_cohort_...`, `..._an_organisation_...` |
| 29 | `test_a_feature_setting_reaches_the_public_me_route` |
| 30 | `OpsShell.test.tsx`: "lists the sections in order, Features between Cohorts and Emails" |
| 31, 32, 35, 40 | `FeaturesView.test.tsx` |
| 33, 34 | `ManageFeaturesView.test.tsx` |
| 38 | `test_saved_order_comes_back_from_the_ops_page_and_from_me`; `test_the_order_is_the_code_list_until_positions_are_stored` |
| 39 | `NewTaskView.test.tsx`: "lists the features in the order /me gives, with Mapping stakeholders after them" |
| 41 | `tests/api/test_effective_limits.py`: `test_in_several_cohorts_the_higher_limit_wins_whichever_was_joined_last`, `test_in_several_cohorts_no_limit_wins_over_any_number`, `test_cohorts_with_the_same_limit_name_the_first_cohort_by_name` (each for both limits) |
| 42 | `QuotaView.test.tsx`: "a cohort's form says that the most generous of several cohorts applies"; `ManageFeaturesView.test.tsx`: the cohort page test |
| I1 | `test_one_person_many_people_and_everyone_give_the_same_answer` |
| Scenes | `features.journey.test.tsx`: "plays the seven scenes" |

- **Tests replaced, not weakened (rubric 5).** The owner changed the cohort rule (ruling 8),
  so the tests of the last-joined cohort in `test_effective_limits.py` became the tests of
  row 41, and `test_cohorts_joined_at_the_same_moment_tie_break_on_id_not_name` is gone with
  the behaviour it tested. `infra` `test_theory_of_change_is_on_in_staging_only` became the
  row 16 test. The flag tests in `capabilities.test.ts` became the `capabilityRows` tests.
- **Grep (rows 16 and 21).**
  `git grep -n "VITE_OPTIONS_SCOPING\|VITE_THEORY_OF_CHANGE\|POLICY_ATLAS_THEORY_OF_CHANGE\|theory_of_change_enabled" -- . ':!docs/tasks' ':!docs/adr'`
  returns nothing. The hits under `docs/tasks` and `docs/adr` are merged history.
- **AI evals.** None apply.
- **Manual / API.** The local end-to-end run below. The ops pages were seen only against
  their mock (the polish pass screenshots).

## Places that write a task row (B2, rubric 18)

Searched `backend/src`, `backend/alembic` and `scripts` for every insert into `task`.
No place beyond the plan's list.

| Place | Result |
|---|---|
| `api/routers/tasks.py` `create_task` | Has the check, before the quota check |
| `runtime/agent.py` `_write_plan_row` (called only from `main`) | Exempt: a local command, no signed-in person |
| `scripts/evals/search/checks/engine.py` | Exempt: eval harness, not product code |

`scripts/fixed_questions.py`, `scripts/ops_e2e_local.sh` and `gt_eval.py` create tasks
through `POST /api/v1/tasks`, so the check covers them.

## End-to-end command

A scratch script (not committed), built on the pattern of `scripts/ops_e2e_local.sh`: a
real ops server that runs as the `pa_ops` database login, a real public API, one database,
and **no** `POLICY_ATLAS_FEATURES_ON` (so the defaults are production's: Evidence search
only).

```
DATABASE_URL=postgresql+psycopg://policy_atlas:policy_atlas@localhost:5432/policy_atlas_e2e_test \
  bash features_e2e.sh /path/to/policy_atlas
```

Result: `features-e2e-local: PASS`, 22 checks. They play the contract's "shipped" story:

1. A person without the ops role gets 403 on the features route; the public API has no such route (404).
2. `/me` reports Evidence search on and the other two off.
3. Hand-made requests for a theory-of-change task and an options-scoping task are refused (422); Evidence search is accepted.
4. An operator turns Theory of change on for a cohort. A member creates the task (201); a person outside the cohort is still refused (422).
5. A body with a missing feature is refused (422).
6. An off on the person wins over the cohort's on (422). After a clear, the person has the feature again (201).
7. A default goes on (everyone can create) and off again.
8. A saved order comes back in `/me`. An order with a missing key is refused.
9. One `ops_action` row for each write, in order. The feature rows:

```
cohort.features | <cohort id>: evidence_search inherit → inherit, options_scoping inherit → inherit, theory_of_change inherit → on
person.features | <user id>: ... theory_of_change inherit → off
person.features | <user id>: ... theory_of_change off → inherit
feature.default | options_scoping: default off → on
feature.default | options_scoping: default on → off
feature.order   | order evidence_search, options_scoping, theory_of_change → theory_of_change, evidence_search, options_scoping
```

The script removes its settings, defaults and cohort, and switches the `pa_ops` login off.

## Diff summary

- **Schema.** Tables `feature_access` (a setting on a person, cohort or organisation) and
  `feature_default` (default and position), migration `4a1927bf42cf`, grants for `pa_ops`.
  The downgrade refuses while either table holds a row.
- **Rule.** `feature_access_for`, `feature_access`, `feature_defaults`, `feature_order` in
  `api/routers/common.py`. `effective_limits` takes the most generous cohort value.
- **Enforcement and report.** `create_task` refuses a capability whose feature is off.
  `/me` gains `features`. `POLICY_ATLAS_FEATURES_ON` replaces
  `POLICY_ATLAS_THEORY_OF_CHANGE` on both services.
- **Ops routes.** Six routes in `api/routers/ops_features.py`, writes in `ops/features.py`;
  three read routes gain fields.
- **Product frontend.** The New page reads `features` from `/me`; the two build flags are gone.
- **Ops pages.** The Features tab, the Manage features pages, three menu items.
- **Specs.** Four spec files and the spec log.

**Deviations, flagged** (each within the contract's intent):

1. `FEATURE_KEYS` lives in `core/schema.py` and `api/settings.py` imports it. Plan decision 1
   put it in `settings.py`; that would have been a third copy, because `core` cannot import
   from `api`.
2. `MeOut.features` uses a default factory, not `= []`. With `= []` the generated TypeScript
   type was required, not optional, which plan decision 7 wanted.
3. The web app reads an empty `features` list as "no features" (Evidence search only). The
   server always sends every key, so an empty list comes only from an older server.
4. A known feature that a non-empty `/me` list leaves out is not available and comes after
   the ordered ones. The plan did not say.
5. The audit row is written by the route (through the existing `audit` and `_bulk`), not by
   `ops/features.py` as plan decision 8 reads. This is the quota precedent, and it avoids
   two rows for each person in the people route.
6. `feature_defaults` is a public function in `common.py`, so that the Features page and
   `set_default` use the same default as the rule.
7. The people list reads access in four fixed queries, not the two that the contract's
   § Deferred work names. None is per person.
8. An unknown `{feature}` in a path answers 404.
9. `create_task` refuses a capability that has no feature entry (the same 422). No such
   capability exists today; this keeps I2 if one is added without a feature.
10. The refusal message is now "`<capability>` is not enabled for you". The code
    `capability_not_enabled` is unchanged.
11. Out-of-scope test files changed, each for a gate: six table-count pins (66 to 68);
    `test_me_router.py` (pins the `/me` body); `test_tasks_router.py` (the leak above);
    `ops/api.test.ts` (a typed helper); `ComposeAnnouncementView.tsx` (shares one refusal
    function after the simplify pass).
12. `ops/ui.tsx`: the line under a form title is capped at the reading width. This also
    applies to the quota pages and to the announcement page, which passes a line too
    (polish round 1).
13. `docs/deferred.md` and `docs/knowledge/` are **not** written. Plan Phase 6 lists them,
    but the build skill forbids them before the review phase. The candidates are in
    § Review handoff.
14. Rubric row 13 still says "whichever was joined last"; the tests cover the meaning.

## Simplification (build step 5c)

Four read-only reviewers (reuse, simplification, efficiency, altitude), then two fix lanes.
Commit `e33f761c`. No prompt file changed.

**Applied:** one table of feature names (`capabilityLabel`); one `noFeatures()`; one
`inheritedFeature()` used by the page and the ops mock; mock fixtures no longer store access
that is always recomputed; one `refusedOrFailed` helper and the ordered keys worked out once
in `ManageFeaturesView`; one shared `serverSentence` in `ops/format.ts`; no second fetch of
`GET /ops/features` after a successful write; `queryKeys.me()` in both invalidations; named
arguments in `_person_out`; one `STARTING_FEATURES` constant; `make_cohort` test helper (two
of four sites; the other two need an exact name or a back-dated join); deviation 9; one
test title corrected.

**Found, not applied:** see Deferred candidates.

## Review findings

The review stack (step 7) ran on 2026-12-03 in a fresh conversation, against tip `803ef08e`,
after a green baseline `make verify`. Claude agents wrote all the code, so Codex anchored
the review. Raw review records are not committed.

### Lanes

| Lane | Reviewer | Result |
|---|---|---|
| Contract verifier | `contract-verifier` (Opus) | 42 rows checked: none failed; 10 findings (test gaps, small errors in documents) |
| Security | An Opus `general-purpose` agent with a security brief. It stood in for `agent-skills:security-auditor`, which is not installed here | Nothing critical, high or medium. 2 low, 4 notes |
| Adversarial | Codex, read-only brief | 3 material, 1 minor |
| `/code-review medium` | The Claude half of the pair | 8 findings. It ran as one forked run on the whole diff, so its angles did not get separate pathspecs |
| Design | `frontend-designer`, read-only, against annex version 3 | Copy and states match the annex. 3 material fixes, minor notes, views on the 3 open proposals |
| Over-engineering | `ponytail-review` (Opus agent) | 11 candidate cuts, about 135 lines |
| Live traces | Not run: the slice makes no model call and has no live run yet | |
| Re-review of the fixes | Codex, read-only, on the fix delta only | 1 finding, declined (below). One round was enough |

### Adopted and fixed

| # | Finding | Found by | Fix |
|---|---|---|---|
| 1 | `set_default` and `set_order` read the old value without a lock, so two operators at once could put a wrong "before" in the audit row. (The build had listed this as a deferred candidate.) | Codex, security | Both take a transaction-scoped advisory lock before the read. Test: `test_a_second_default_write_waits_and_reports_the_first_writers_value_as_before` |
| 2 | "The first cohort by name" was worked out by Python for features and by the database for quotas, so the two could name different cohorts | `/code-review`, security, contract verifier | The feature rule orders in SQL. Test: `test_the_feature_and_the_quota_name_the_same_first_cohort`. The browser's own ordering on the Manage features page stays (deferred) |
| 3 | After a refused creation the New page read `/me` again, and the form went away with the typed question and the notice | `/code-review` | Owner ruling: the form stays open with the notice "This kind of task is not available to you now." Test in `NewTaskView.test.tsx` |
| 4 | A second move could start while an order save ran | Codex | The move items are off while a save runs; the shown order comes from the save in progress. Test: "starts no second move while an order save runs" |
| 5 | The people route wrote two audit rows when a body named one person twice | Codex | The route drops repeated ids. The route's audit test sends a repeated id |
| 6 | Two tests passed under the old "joined last" rule as well, so they could not catch its return | Contract verifier | Both now set the join order against the expected answer. Each was seen to fail on the old rule |
| 7 | The changed rule lost the test of two cohorts that each give one of the limits | Contract verifier | `test_each_limit_can_come_from_a_different_cohort` |
| 8 | Only one of the three unique indexes had a refusal test | Contract verifier | The test runs for a person, a cohort and an organisation |
| 9 | A successful "Move up" was never checked; no page test for a link to a feature that `/me` says is off; the label test took its keys from the mock | Contract verifier | Three tests added or changed. The label test reads the keys from `frontend/openapi-ops.json` |
| 10 | The Defaults table's row menu did not line up with the other ops tables | Design | The Feature column (and the Settings Name column) takes the spare width |
| 11 | A screen reader did not hear what Inherit gives | Design | `OutlineSwitch` takes `describedBy`; the control is described by its help sentence and its "Inherits …" line. Test added |
| 12 | A switch changed while a save ran was undone when the save succeeded | Design | The draft is replaced only if it is still the one that was sent. Test added. The quota page has the same fault (deferred) |
| 13 | The failed dialogs on the Features tab carried a sentence written for bulk actions | Design, build proposal | Owner ruling: "The table shows what is saved now. Try again, or close." |
| 14 | The Current access panel styled its rows unlike the quota page's panel; straight apostrophes in the cohort quota line | Design | Both changed |
| 15 | The ops mock repeated the server's request checks and nothing used them | Over-engineering | Removed |
| 16 | Two docstring lines that the branch rewrote still named a task number | `/code-review` | Removed; `make openapi-sync` |
| 17 | ADR 0052 said `/me` makes two queries (it makes three) and named ADR 0045 as the home of the cohort rule; this file gave the wrong test file for two row 11 tests; deviation 12 left out the announcement page | Contract verifier | Corrected |
| 18 | A rollback brings back the previous release, which has no server check for Options scoping | Security | Stated in ADR 0052 § Consequences |

Findings 1 and 2 came from two model families, and the build's own list also had 1.
Finding 3 came only from `/code-review`, findings 4 and 5 only from Codex, findings 6 to 9
only from the contract verifier, findings 10 to 12 only from the design lane.

### Declined

| Finding | Found by | Reason |
|---|---|---|
| With no `features` in `/me`, the New page offers Evidence search even if an operator switched it off | `/code-review` | Contract B4 asks for this. The server still refuses the task |
| An empty `POLICY_ATLAS_FEATURES_ON` means Evidence search on | `/code-review` | Contract A3 asks for this |
| `pa_ops` holds an UPDATE grant on `feature_access` that the code does not use | Security | Contract A1 lists the grant |
| Make `MeOut.features` required | Over-engineering | Deviation 2: an optional field makes the web app handle an older server |
| Remove the "capability with no feature entry" guard in `create_task` | Over-engineering | Deviation 9 and invariant I2: a missing value never grants |
| Remove the checks in `set_features` and `set_order` that the request models repeat | Over-engineering | The command layer keeps its own checks, as `set_quota` does |
| Delete three `capabilityRows` tests, the `/me` rule test and the label test as duplicates | Over-engineering | Rubric rows 19, 20 and 35 and contract B4 name them |
| Inline `personInherits`; drop the `featureName` alias | Over-engineering | A matter of taste; a few lines |
| The ops mock's counts do not follow settings | Codex | The backend route test covers the counts. Recorded in `docs/deferred.md` |
| A retry after a failed save discards a later edit (re-review) | Codex | Not so. "Try again" calls the `send` of the render in which the save started, so it compares with that draft; a later edit is another object and is kept |

### Deferred (now in `docs/deferred.md`)

No version check on a settings or quota save (two operators can undo each other; found by
`/code-review` and security) · an audit row for a save that changes nothing · repeated
reads of `feature_default` · the browser's copy of the rule on the Manage features page ·
repeated and very long ids on the other bulk routes · the starting defaults are checked at
start-up, not at synth · the quota page overwrites a field changed during a save · and the
build's own deferred candidates.

### Flagged deviations and proposals

All 14 deviations are confirmed as built. Deviation 12 was corrected in its text. Deviation
14 (rubric row 13 still says "whichever was joined last") stands: the row's tests now prove
that join order does not decide. The contract verifier noted that
`ComposeAnnouncementView.tsx` and `ops/format.ts` are outside the contract's scope list;
deviation 11 flags them and behaviour is unchanged, so they stay.

The three proposals of polish round 1 were ruled by the owner on 2026-12-03: the annex
example lists organisations, then cohorts, then people; a refusal shows as a sentence; the
failed dialogs get the new second sentence. The annex carries all three.

### Fake-done check

No test was deleted, skipped or relaxed in this phase. Each changed test is stricter than
before. No fix swallows an error or returns a stub.

### Screenshots

The design lane walked every changed surface against the ops mock at 1280 and 400 pixels
wide (the pages have no dark theme), and the fix lane took the Features tab and a person's
Manage features page again after the fixes. The files are in
`docs/tasks/072-capability-access/evidence/` (not committed; attached to the pull request).

### Spec line outside the four approved files

`docs/specs/capabilities/theory-of-change/components.md` still said "before the build flag
is removed". It now says "before the feature is turned on by default in production". The
spec log marks it as awaiting the owner's yes.

### Knowledge

New concepts: a response field with a default becomes required in the generated types; a
test for a replaced rule must make the old and new rule disagree; reading a query again
can unmount the form that shows the error; an audit before-value needs the lock before the
read; a new table breaks six table-count pins. Folded into existing concepts: the `pa_ops`
facts (no DELETE on `feature_default`, route tests run as the owner, an advisory lock needs
no grant), the collation concept (one ordering for product code), and the committed-rows
concept (a leak shows when worker grouping changes). Declined: the import alias for a
function and a table of the same name (too small); the worktree base and the 10-minute
limit of a background command (behaviour of the agent tool, not of this repository); the
`column_privileges` fact (already recorded).

## Rubric status

| Rows | Status |
|---|---|
| 1, 3, 4, 5, 6 | Hold. Row 5: the review confirmed each replaced test (contract verifier, list of 14 changes) and restored the one lost case |
| 2 | `make verify` green after the fixes. The live checks wait for the merge (row 37) |
| 7 | Holds: `docs/deferred.md` updated |
| 8 | Holds: this section |
| 9 to 36, 38 to 42 | Hold, each with the evidence in the table above; the contract verifier confirmed each |
| 37 | Open by design: the staging live check runs after the merge and deploy, the production check after the owner's go |

Open besides row 37: the owner's polish pass on the live ops pages (annex polish log,
rounds 2 and 4).

## Intent & assumptions

- The capability key is the feature key; there is no mapping table.
- Tests keep all three features on through the two shared settings builders; the `Settings`
  default stays Evidence search only.

## Known unverified items

- Nothing was checked on staging or production (rubric 37).
- The ops pages were not run against the real ops server, only against their mock.
- The owner's polish pass on the live ops pages has not happened.
- `scripts/evals/theory_of_change/gt_eval.py` got its one-line change and was not run (it
  needs live models).
- Keyboard and screen-reader behaviour of the new pages, beyond what the tests cover.
- The `review-animations` skill cannot be started by an agent; the new pages add no motion.

## Public safety

Safe. The example people in the mock and fixtures are invented. No settings from a live
environment, no secrets, no real names beyond the organisation name in the approved annex.

## Review handoff (step-7/8 inputs)

**Executor provenance** (all Claude; no Codex wrote code):

| Work | Executor |
|---|---|
| Phase 1 (schema, migration, tests) | `deep-reasoner` |
| Phase 2 (rule, setting, enforcement, `/me`, infra) | `deep-reasoner` |
| Phase 3 (ops routes) | `deep-reasoner` |
| Phase 4 (product frontend, flag removal) | `frontend-designer` |
| Phase 5 (ops pages, polish round 1) | `frontend-designer` |
| Phase 6 (specs), `test_tasks_router.py` and `test_ingest_full_text.py` fixes, this file | lead |
| Simplify fixes | `frontend-designer` (frontend), `fast-worker` (backend) |

The `agent-skills:*` skills that the build skill names are not installed in this
environment; briefs asked agents to load them if present.

**Adjudication items:** the 14 deviations above; the three proposals from polish round 1
(annex polish log): the failed dialog's second sentence, the row order of the annex's
example table, refusal text as a sentence.

**Knowledge candidates:**

- Adding a table breaks six copies of a table-count pin, and one of them
  (`test_ingest_full_text.py`) runs only in the full `make verify`.
- `openapi-typescript` turns a property with a `default` into a required field. For an
  optional generated field, use `Field(default_factory=...)`.
- A test that commits rows and does not remove them can stay hidden until new test files
  change which files share a worker. Bisect by running the suspect file and the failing
  test together on one database.
- An agent worktree starts from `dev`, not from the current branch, and the harness deletes
  an unchanged worktree. Recreate it at the wanted commit.
- `pa_ops` has no DELETE on `feature_default`: a default is cleared by a null, and the
  downgrade's refusal can only be lifted by the database owner.
- A table-wide UPDATE grant shows as one line for each column in
  `information_schema.column_privileges`; the grant test already leaves such tables out of
  the column comparison.
- The ops route tests run as the database owner. Only `test_pa_ops_login.py` proves that a
  write needs no grant beyond the migration's.
- A function and a table with the same name (`feature_access`) need an alias on import.
- The 10-minute limit of a background command is close to the length of `make verify`
  (about 9 minutes here).

**Deferred candidates** (found by step 5c, structural or a public-interface change):

- The rule sits in `api/routers/common.py`, a module that describes itself as display
  helpers, and `ops/features.py` imports from a router module. A move to one module beside
  the other `api/*.py` helpers would fix both. `effective_limits` has the same place today.
- `ops_features.py` imports helpers with a leading underscore from `routers/ops.py`
  (`_bulk`, `_cohort_rows`, `_organisation_out`) and calls the route function
  `list_organisations` as a helper.
- The feature keys are typed `str` in the API contracts, so the frontend's key lists are
  not type-checked against the backend. Typing them changes the generated types.
- The Manage features page works out "what Inherit gives" itself when a person has an own
  setting. The server could send the inherited value (a new field).
- `/me` reads `feature_default` twice and the Features page three times; one read could
  serve the defaults and the order.
- The Manage features pages load the whole `GET /ops/features` answer for the defaults and
  the order. A small endpoint would be cheaper (a new route).
- `set_features` deletes and inserts for each changed key; an upsert would halve the
  statements of a bulk change.
- `set_features` repeats the subject lookup and lock of `commands.set_quota`.
- `set_default` reads the old value without a lock; two operators at the same instant
  could get a wrong "before" in the audit row. The stored value is right.
- A feature section for `scripts/ops_e2e_local.sh`, from the scratch script above.
- The leak pattern in `test_tasks_router.py`: other tests there commit runs and scopes and
  do not remove them. Only the screening rows caused a failure.
- From the contract: the linked source tasks readers; the people list read to find one person.

## Deferred work

Seams left open → [docs/deferred.md](../../deferred.md), written at step 8 from the lists above.
