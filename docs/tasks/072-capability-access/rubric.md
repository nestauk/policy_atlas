# Rubric: 072-capability-access

Draft, with [contract.md](contract.md). The task is **done only if every box holds**. Terms
are in the contract's § Terms; item ids (A1, B2, I3) are the contract's.

## Core

1. [ ] Implementation satisfies [contract.md](contract.md).
2. [ ] `make verify` passes; the live checks in the contract pass.
3. [ ] No approval-gated change beyond the contract's gate table.
4. [ ] No generated files or secrets edited by hand (`make drift-check` green).
5. [ ] No test deleted, skipped or weakened unless its behaviour stays covered by another
       test and the review confirmed it.
6. [ ] Verification evidence recorded in [verification.md](verification.md).
7. [ ] Known gaps and deferred seams listed in [docs/deferred.md](../../deferred.md).
8. [ ] The Tier 4 review stack ran (contract verifier · code and security review ·
       adversarial · simplification); findings in [verification.md](verification.md).

## Slice

| # | Holds when | Item | Evidence |
|---|---|---|---|
| 9 | [ ] The migration goes up and down on empty tables; with a row in either table (one test for each) the downgrade raises before any change and both tables remain | A1 | migration test |
| 10 | [ ] The database refuses a row with two subjects, a second row for the same feature and subject, and an unknown feature key | A1, I2 | stored-row test |
| 11 | [ ] `pa_ops` holds exactly the contract's grants on `feature_access` and `feature_default` | A1 | the grant-list test |
| 12 | [ ] The rule returns the right value and source at each rung: person, cohort, organisation, stored default, starting default | A2 | one test for each rung |
| 13 | [ ] In two cohorts with different settings the feature is on, whichever was joined last; a person's own off still wins, and a single cohort's off wins over an organisation's on | A2 | tests |
| 14 | [ ] An administrator gets no feature that the rule does not give | A2 | test |
| 15 | [ ] With no configuration, only Evidence search is on | A3, I2 | test |
| 16 | [ ] The infra test pins all three on for staging and Evidence search only for production, with the same value on the public API and the ops server; the old Theory of change setting is gone from code and config | A3 | infra unit test, grep |
| 17 | [ ] Task creation answers 422 `capability_not_enabled` for each of the three capabilities when off, and creates the task when on | B1, I3 | route tests |
| 18 | [ ] `verification.md` lists every place that writes a task row, with the check or the reason for the exemption | B2 | sweep list |
| 19 | [ ] `/me` reports `features` equal to the rule's answer | B3, I1 | route test |
| 20 | [ ] The New page offers a feature that is on, shows "Coming soon" for one that is off, offers only Evidence search when `/me` has no `features`, and reads `/me` again after a `capability_not_enabled` refusal | B4 | rendered-component tests |
| 21 | [ ] No build flag for a capability remains in the code, the deploy script, the `Makefile` or a test configuration, and each test lane that B4 names keeps a test of the new behaviour | B4 | grep, test list |
| 22 | [ ] A task whose capability was switched off after creation still reads | B5, I8 | route test |
| 23 | [ ] The features read route returns defaults, counts without deactivated people, and every subject with a setting | C1 | route test |
| 24 | [ ] Changing a default stores it and writes one `ops_action` row | C2, I4 | route test |
| 25 | [ ] Each of the three settings routes saves on, off and inherit, and writes one `ops_action` row with the old and new value (the people route: one row for each person) | C3, I4 | route tests |
| 26 | [ ] A body with a missing feature is refused and changes nothing | C3 | route test |
| 27 | [ ] Every new ops route answers 403 without the ops role, and the public API mounts none of them | C, I5 | route tests |
| 28 | [ ] Deleting a person, a cohort or an organisation removes its settings (one test for each) | I6 | stored-row test |
| 29 | [ ] A setting saved on the ops server changes the person's next `/me` answer | I7 | test across the two apps |
| 30 | [ ] The top bar shows Features between Cohorts and Emails | D | rendered-component test |
| 31 | [ ] The Features tab shows the annex's fixed example, the empty state, and the failure state with "Try again" | D | rendered-component tests |
| 32 | [ ] The default dialog names the feature and the count, and a confirm updates the row | D | rendered-component test |
| 33 | [ ] The Manage features page saves, clears and shows a refusal, for a person, a cohort and an organisation; the Current access panel shows each source | D | rendered-component tests |
| 34 | [ ] "Manage features…" is in the three row menus at the annex's positions and opens the right route | D | rendered-component tests |
| 35 | [ ] The feature names on the pages match the keys the API reports | D | label-list test |
| 36 | [ ] The four spec files and ADR 0052 are updated, with a line in the spec bundle's `log.md` | Spec changes | diff |
| 37 | [ ] The staging live check passed all six steps; the production check passed after the owner's go | Acceptance | notes in `verification.md` |
| 38 | [ ] A saved order comes back from the ops read route and from `/me`, and writes one `ops_action` row; a list with a missing or unknown key is refused and changes nothing | A4, C6, B3, I4 | route tests |
| 39 | [ ] The New page shows the feature rows in the saved order, with Mapping stakeholders after them | B4, I9 | rendered-component test |
| 40 | [ ] "Move up" and "Move down" move the row and save; the first row has no "Move up" and the last no "Move down" | D | rendered-component test |
| 41 | [ ] In two cohorts with different limits a person gets the higher one, and "no limit" over any number, for each of the two limits; the source names that cohort; the other rungs of the quota rule give what they gave before | A5 | tests in `test_effective_limits.py` |
| 42 | [ ] The cohort quota page and the cohort features page say that the most generous applies | A5, D | rendered-component tests |
