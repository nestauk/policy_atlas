---
type: Testing rule
title: A test for a rule that replaced another must use data on which the two rules disagree
description: "When a rule replaces another (most generous cohort wins, in place of the cohort joined last), a test whose data lets both rules give the same answer cannot fail if the old rule comes back. Arrange the data so the old rule would give another answer, and see the test fail on the old code once."
tags: [testing, review, cohorts, quotas, features]
generated:
  by: claude-fable/5.2
  at: 2026-12-03
sources:
  - resource: backend/tests/api/test_feature_access.py
    title: "test_on_from_one_of_two_cohorts_wins_and_names_that_cohort"
  - resource: backend/tests/api/test_effective_limits.py
    title: "test_cohorts_with_the_same_limit_name_the_first_cohort_by_name"
---

# Rule

When a slice replaces a rule, each test of the new rule uses data on which the old rule
gives a **different** answer. Then change the code back to the old rule for a moment and
see the test fail.

# Why

The cohort rule changed from "the cohort joined last wins" to "the most generous wins, and
the first by name gives the source". Two new tests passed under both rules: in one the
cohort that said on was also the one joined last, and in the other the first cohort by name
was also the one joined last. The contract verifier found it at review. The fix back-dates
one join so that join order and the new rule point at different cohorts.

# Evidence

- The two tests named in the sources; both set the join time against the expected answer.
