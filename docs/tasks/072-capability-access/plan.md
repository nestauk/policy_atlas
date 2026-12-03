# Implementation plan: 072-capability-access

> Status: **approved by the owner 2026-12-03, in chat** (draft 3: draft 2 plus the cohort
> rule and the gate map of 2026-12-03). The plan-stage adversarial review (Codex, read-only,
> 7 findings: 6 material, 1 minor) is folded in (§ Folded findings). Contract: [contract.md](contract.md) revision 4.
> Rubric: [rubric.md](rubric.md), 42 rows. Annex: [design-annex.md](design-annex.md)
> version 3. ADR: [0052](../../adr/0052-feature-access-for-people-cohorts-and-organisations.md).
> Terms, items (A1 to C6), invariants (I1 to I9) and the live checks are the contract's and
> are not restated. The build runs in a fresh conversation with `task-cycle-build`,
> opening on Phase 0. Line numbers are from `dev` at `ae720a97`.

## Context

| Step | What exists after it | Phases |
|---|---|---|
| A. Tables, rule, starting defaults | the two tables; one function that gives a person's access; the setting | 1, 2 |
| B. The product enforces and reports | task creation checks the rule; `/me` reports it; the web app reads it; the build flags are gone | 2, 4 |
| C. Ops routes | six routes on the ops server; three read routes with new fields | 3 |
| D. Ops pages | the Features tab, the Manage features page, three menu items | 5 |

Schema first, then the rule that every later phase calls, then the routes, then the two
frontends. Each phase ends with its tests green and one commit.

## Decisions taken in this plan

Each names the existing code it reuses, or says that none exists.

1. **The key list.** `FEATURE_KEYS` (a tuple, in the starting order: `evidence_search`,
   `options_scoping`, `theory_of_change`, the order of `lib/capabilities.ts` today) goes in
   `api/settings.py`, because settings must check the environment value against it and
   `common.py` already imports `Settings`. No new module. The migration keeps its own copy
   of the list (`.claude/rules/migrations.md`).
2. **The setting.** `Settings.features_on: frozenset[str]`, default
   `frozenset({"evidence_search"})`, read from `POLICY_ATLAS_FEATURES_ON` (keys separated
   by commas) with the existing `_optional`. An unknown key raises `RuntimeError`, like the
   other checks in `load_settings`. It replaces `theory_of_change_enabled` (`:38`, `:86`,
   `:151`).
3. **Infra.** `infra/pa_config.json` gets `"features_on": [...]` in place of
   `"theory_of_change"` (`:31`, `:78`). `policy_atlas_stack.py` passes it to the API
   container (in place of `:259`) and to the ops container beside `TASK_QUOTA_PER_YEAR`
   (`:422`), which is the precedent for "the same value as the API".
4. **Schema.** Both tables are declared in `core/schema.py` after `cohort_member` (`:191`),
   with its `ForeignKey(..., ondelete="CASCADE")` form and the named `CheckConstraint`
   form of `cohort`. "One row for each feature and subject" is three partial unique
   indexes, because the subject columns are nullable. Grants copy
   `6727acd9234c_announcements.py:110-115`. The downgrade refusal copies
   `d4e7a2c9f1b6...py:156-172` (count, then raise before any change).
5. **The rule.** In `api/routers/common.py` (781 lines), after `effective_limits`, which it
   copies (the no-row branch, the source) except for the cohort rule: among a person's
   cohorts with a setting, on wins (A2). `effective_limits` gets the same change (A5):
   its cohort query (`:183-196`) stops ordering by `added_at` and takes, for each limit,
   0 when any cohort has 0 and the highest number otherwise, with the cohort's name as
   the source (the first by name when equal). `cohort_member.added_at` stays in the
   schema. It reuses
   `LimitSource` for the source and has no administrator branch. Signatures (lead-owned):
   - `feature_access_for(conn, user_ids: Sequence[str] | None, *, settings) -> dict[str, dict[str, FeatureAccess]]`
     where `None` means every person who is not deactivated. One query reads the
     settings that apply (own, cohorts', organisation's) for all the people asked for; a
     second reads `feature_default`. Python picks the first rung.
   - `feature_access(conn, user_id, *, settings) -> dict[str, FeatureAccess]`: a one-person
     call of the first. A person with no row gets the defaults. A person named in
     `user_ids` is resolved even when deactivated (the ops pages show such a person);
     only the `None` form leaves deactivated people out.
   - `feature_order(conn) -> list[str]`.
   - `FeatureAccess`: `enabled: bool`, `source: LimitSource`.
   The functions must not name `is_admin`: `tests/api/test_admin_leg.py:852-860` fails if
   a new reader appears, which is the guard that rubric 14 wants.
6. **Enforcement.** `create_task` (`routers/tasks.py:430-433`): the theory-of-change test
   becomes "the feature for `payload.capability` is off for the caller", before the quota
   check, same error. The capability key is the feature key; no mapping table.
7. **`/me`.** `MeOut` (`contract/tenancy.py:56`) gains `features: list[FeatureOut]`
   (`key`, `enabled`) with an empty list as its default, so the generated type is optional
   and "no `features`" is a real case for B4.
8. **Ops backend modules**, after the `ops_announcements.py` precedent, because
   `ops/commands.py` is 2,629 lines and `routers/ops.py` 783:
   - `backend/src/policy_atlas/ops/features.py` (new): `set_features` (copies
     `commands.set_quota` `:1799`: exactly one subject, row lock, before and after),
     `set_default`, `set_order`. Each takes an open `Connection` and records with the
     existing `commands.record_action`.
   - `backend/src/policy_atlas/api/routers/ops_features.py` (new): the six routes. It
     reuses `require_ops`, `after_commit`, `audit` and `_bulk` from `routers/ops.py` and
     is mounted beside it in `api/app.py:335-342`. It imports contracts, deps, the rule
     in `common.py`, the schema and `ops.features` only, and no public router.
   - Types in the existing `api/contract/ops.py`, beside `QuotaSet` (`:69`) and
     `BulkQuota` (`:308`). The settings body has one required, nullable field for each
     feature key, so a missing feature is a 422 (as `QuotaSet`).
   - C4 edits `_person_out` (`:176`), `_organisation_out` (`:163`), `_cohort_rows`
     (`:218`) in `routers/ops.py`; `list_people` calls `feature_access_for` once.
9. **The product frontend.** `lib/capabilities.ts` keeps the static list (key, name) and
   `capabilityLabel`. One pure function `capabilityRows(features | undefined)` returns the
   rows in `/me` order with `available`; with no features, the static order with only
   Evidence search available; `map_stakeholders` always last and never available.
   `NewTaskView` calls the existing `useMe` (`api/queries.ts:167`) and passes the rows to
   `CapabilityList` and to the `?capability=` test (`:400`). `useCreateTask`
   (`api/mutations.ts`) invalidates `queryKeys.me()` when the error code is
   `capability_not_enabled`; `mutations.test.ts` tests that branch.
10. **The ops frontend.** `views/ManageFeaturesView.tsx` copies `QuotaView.tsx` (page,
    panel, three exports). `views/FeaturesView.tsx` is new and uses only parts from
    `ops/ui.tsx` and `ui/brand/OutlineSwitch.tsx`. Hooks copy `usePeopleQuota`,
    `useCohortQuota`, `useOrganisationQuota` and reuse `sourceLabel` (`ops/api.ts`). The
    ops mock (`ops/mock/index.ts`) gets a `features` state and six handlers, copied from
    its quota handlers; `ops/mock/fixtures.ts` gets the annex example, with the annex's
    counts as fixed numbers. `PeopleView.tsx` is 1,010 lines: it gets one menu line only.
11. **Tests keep all three features on** through two shared settings builders,
    `tests/api/resource_support.py:52` and `tests/api/org_support.py:88`. The `Settings`
    default stays Evidence search only (I2). Other `Settings(...)` sites change only where
    a test fails. Both `/me` fixtures in `frontend/src/mock/fixtures.ts:330-345` get all
    three on, which the browser test lane needs.
12. **Rows that tests commit.** A committed row in either table changes later tests on
    the same worker and makes the migration round-trip test refuse. Committed people,
    cohorts and organisations change the C1 counts. Worker isolation does not help within
    one worker. So: every test that commits such rows removes them in `finally`, children
    first; migration tests return to head in `finally`; and the C1 count test reads the
    counts before and after its own rows and asserts the difference. This goes in the
    briefs of Phases 1 to 3.
13. **No CI change.** No workflow file names a flag; `verify.yml` runs make targets only.

## Places that write a task row (B2)

| Place | Evidence | Result |
|---|---|---|
| `create_task` | `routers/tasks.py:395`, insert `:445` | The check (decision 6) |
| Command-line agent | `runtime/agent.py:1040`, called only from `main` `:1223`; no owner | Exempt: no signed-in person, not reachable from the product |
| Eval harness | `scripts/evals/search/checks/engine.py:93` | Exempt: not product code |

Options scoping creates no child task: `_write_task_links` (`tasks.py:341-390`) links to
existing tasks. `longlist_start.py`, `assessment_start.py` and `task_agent.py` set a
capability on runs and plans of an existing task: that is B5, no check. Phase 2 repeats
this sweep and records it in `verification.md`.

## Flag and setting mentions

| Place | Becomes | Phase |
|---|---|---|
| `api/settings.py:38-39,86,151`; `routers/tasks.py:416-433` | `features_on`; the rule | 2 |
| `tests/api/test_settings.py:62-69` | tests of the new variable: unset, a list, an unknown key | 2 |
| `tests/api/test_task_agent_toc.py:46`, `test_toc_uploads.py:42`, `test_task_links.py:470-487` | `features_on`; the last becomes the B1 test | 2 |
| `Makefile:109` | `POLICY_ATLAS_FEATURES_ON` with all three | 2 |
| `scripts/evals/theory_of_change/gt_eval.py:598` | the new setting | 2 |
| `infra/pa_config.json:31,78`; `policy_atlas_stack.py:128-131,259,422`; `infra/tests/unit/test_service_wiring.py:31,44,105,108-116` | the list key; both containers; the tests renamed and extended to both containers | 2 |
| `frontend/src/lib/capabilities.ts:19-31`, `capabilities.test.ts:17-53` | the static list and `capabilityRows`; its tests | 4 |
| `frontend/vite.config.ts:31-32`, `playwright.config.ts:37`, `src/vite-env.d.ts:29,31`, `Makefile:113`, `scripts/deploy.sh:849-857` | removed | 4 |
| `frontend/README.md:75-76`, `docs/agentic-ops/environment.md:92-95` | rewritten | 4 |
| ADRs 0041 and 0042, task folders 054 to 064 | merged history: not touched | none |

## Gate map

| Boundary | Gate | Why |
|---|---|---|
| Phase 0 | `make verify-fast` | build-open baseline |
| Phase 1 | `make verify-fast`, and the phase's own tests (migration, grants) | schema |
| Phase 2 | `make verify-fast`, `make drift-check`, and the phase's own tests (backend and infra) | auth, a reader of every task creation, infra config |
| Phase 3 | `make verify-fast`, `make drift-check`, `make frontend-verify-fast` | new files and routes; no schema; the ops app is typed against the generated types |
| Phase 4 | `make frontend-verify-fast`, `make deploy-build-guard-test`, the mock browser lane | frontend and scripts |
| Phase 5 | `make frontend-verify-fast` | frontend |
| Phase 7 | `make verify` | exit |

**Owner ruling, 2026-12-03:** the full `make verify` runs once, at the Phase 7 exit. The
task cycle's default is a full run also at the build-open baseline and at each schema
phase; the owner set that aside for this slice. Every other phase ends on the fast checks
above plus its own new tests. A fault that only the full run finds therefore shows at
Phase 7, and the fix lands there.

## Phases

### Phase 0 — build-open (`lead`)
`make verify-fast` on the branch. Stop on red.

### Phase 1 — schema, A1 (`deep-reasoner`)
- Files: `core/schema.py`, one revision after `d4e7a2c9f1b6`,
  `tests/ops/test_pa_ops_login.py:378-407` (the two tables in the grant lists; check how
  the column comparison treats a table-wide UPDATE, knowledge entry
  `pa-ops-grants-postgres-facts`).
- Tests: round trip and the refusal, one test for each table (rubric 9); the three
  database refusals (10); the grant list (11), and under `SET ROLE pa_ops` a successful
  read, insert, update and delete on `feature_access` and a read, insert and update on
  `feature_default`; settings removed with a deleted person,
  cohort and organisation (28).
- Commit.

### Phase 2 — rule, setting, enforcement, `/me`, infra: A2 to A4, B1 to B3, B5 (`deep-reasoner`; signatures from decision 5)
- Files: `api/settings.py`, `api/routers/common.py`, `routers/tasks.py`, `routers/me.py`,
  `contract/tenancy.py`, the two test settings builders, the rows of § Flag and setting
  mentions marked 2, `frontend/openapi.json` and `gen/types.ts` through
  `make openapi-sync`.
- Tests: new `tests/api/test_feature_access.py`, copied in shape from
  `test_effective_limits.py`: each rung with its source (12); on from one of two cohorts,
  a person's off over it, a cohort's off over an organisation's on (13); an administrator (14); no configuration (15); a person with no `app_user` row, a
  deactivated person, a person in no organisation; `feature_access(u)` equal to
  `feature_access_for([u])[u]` and to the `None` form for an active person (I1); a stored default over the setting
  (12); the order function with and without positions (38, in part). Route tests: 422 and
  201 for each capability (17); `/me` equals the rule (19); a task reads after its
  capability is switched off (22). Infra: both containers, both environments (16).
- A5: `tests/api/test_effective_limits.py`: the tests of the last-joined cohort become
  tests of the higher limit and of "no limit" (41). This replaces tests whose behaviour
  the owner changed; rubric 5 is met by the new tests.
- The sweep of § Places that write a task row, repeated and recorded (18).
- Commit.

### Phase 3 — ops routes, C1 to C6 (`deep-reasoner`; the route table is the contract's step C)
- Files: `ops/features.py`, `routers/ops_features.py`, `contract/ops.py`,
  `routers/ops.py` (C4 only), `api/app.py`, `tests/api/test_ops_router.py:60`
  (`_OPS_ROUTES`), `frontend/openapi-ops.json` and `gen/types-ops.ts` through
  `make openapi-sync`; `frontend/src/ops/mock/index.ts` and `mock/fixtures.ts` for the
  new C4 fields only, so that the ops app still type-checks.
- Tests: the read route, with a deactivated person not counted (23); the default (24);
  the three settings routes with on, off and inherit and their audit rows (25); a body
  with a missing feature (26); 403 without the ops role for all six, and none mounted on
  the public API (27, with the existing `test_service_role.py:92`); an ops write that
  changes the public `/me`, copied from `test_quota_overrides_reach_the_public_me_route`
  (29); the order route, its audit row and its refusals, and the public `/me` giving
  `features` in the saved order (38).
- Commit.

### Phase 4 — product frontend and flag removal, B4 (`frontend-designer`)
- Files: the rows of § Flag and setting mentions marked 4, `api/mutations.ts` and its
  test, `views/NewTaskView.tsx` and
  its test (`:10` mocks `../api/queries` by name and must add `useMe`),
  `frontend/src/mock/fixtures.ts`.
- Tests: `capabilityRows` (on, off, no features, order, Mapping stakeholders last); the
  New page for the same cases and the read of `/me` after a refusal (20, 39); the deep
  link `/new?capability=options_scoping` before and after `/me` answers. Grep for the
  flags (21).
- Commit.

### Phase 5 — ops pages, D (`frontend-designer`; copy is the annex's and is not changed)
- Files: `ops/views/FeaturesView.tsx`, `ops/views/ManageFeaturesView.tsx`, `ops/api.ts`,
  `ops/routes.tsx`, `ops/OpsShell.tsx:154-155`, one menu line in each of
  `PeopleView.tsx:270`, `OrganisationsView.tsx:181`, `CohortsView.tsx:173`,
  `ops/mock/index.ts`, `ops/mock/fixtures.ts`; the one sentence in
  `ops/views/QuotaView.tsx:269` and its test (42); the ops mock's quota resolution, if
  it copies the joined-last rule.
- Tests, copied in shape from `QuotaView.test.tsx`, `OpsShell.test.tsx` and
  `announcements.journey.test.tsx`: rubric 30 to 35 and 40, and one journey test that
  plays the annex's seven scenes. The label-list test (35) takes the keys from the mocked
  `GET /api/v1/ops/features` answer and asserts a name for each; the name table is typed
  `satisfies Record<FeatureKey, string>`, so a missing key also fails the type check.
- Agent polish pass (annex polish log, round 1). Commit.

### Phase 6 — documents (`lead`)
The four spec files and a line in the spec bundle's `log.md`; `docs/deferred.md` (M-01
closed; the build-flag seam closed; the entries the contract leaves); knowledge entries
only for facts that the build verified (36). Commit.

### Phase 7 — exit (`lead`, with the owner)
`make verify`; `verification.md`; the owner's polish pass (round 2); then, after the
review phase and the merge, the staging and production live checks (37). Live check
step 2 needs a reload of the app after the setting is saved (I7).

## Open points for the build

1. `tests/ops/test_pa_ops_login.py`: whether a table-wide UPDATE grant shows in the
   column comparison. If it does, list the columns.
2. If a `Settings(...)` site outside the two shared builders creates one of the newer
   capabilities, it gets `features_on` too. No other change to those tests.

## Folded findings (plan-stage adversarial review, 2026-12-02)

Codex, read-only. The raw record is not committed. Not checked by the review: the Alembic
head (the plan's own sweep confirmed `d4e7a2c9f1b6`), the e2e specs, and every rubric row
against the phases (the lead did that pass: every row has a phase).

| # | Finding | Grade | Result |
|---|---|---|---|
| 1 | Phase 3 changes generated ops types, but the ops mock changed only in Phase 5 | Material | Phase 3 updates the mock for the C4 fields and runs the frontend gate |
| 2 | A generated type cannot be listed at run time for the label test | Material | Phase 5: keys from the mocked answer, plus a type check |
| 3 | The read of `/me` after a refusal had no named place | Material | Decision 9, Phase 4: `useCreateTask` |
| 4 | No test that the one-person and many-people forms agree | Material | Decision 5, Phase 2 |
| 5 | Teardown of feature rows alone does not protect the counts | Material | Decision 12 |
| 6 | No route test for the order in `/me` | Material | Phase 3 |
| 7 | Imports of the new ops module; no proof that `pa_ops` can use the tables | Minor | Decision 8, Phase 1 |
