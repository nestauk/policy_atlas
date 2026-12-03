---
type: Testing rule
title: Postgres collation ignores spaces at the first level, so ORDER BY is not Python's sorted
description: A test that expects ORDER BY display_name to equal sorted(names) fails on names with spaces, because the database collation compares letters first and spaces later. Compute the expected order from the database, not sorted().
tags: [testing, postgres, collation, ordering, "065"]
generated:
  by: process:okf-migrate
  at: 2026-11-17
---

# Rule

Collation is the rule a database uses to order text. The usual Postgres collations ignore spaces and case at the first level. `Ann Lee` and `Anna Bell` compare as `annlee` and `annabell`, so `Anna Bell` comes first. Python's `sorted` puts the space first, and orders the other way.

So a test must not assert that `ORDER BY name` equals `sorted(names)`. Either ask the database for the expected order (a second query with the same `ORDER BY`), or use names without spaces.

The same holds in product code. "The first by name" must be worked out in one place, by the database (`ORDER BY name`). Python's `min` or `sorted` orders by character code (`Beta` before `alpha`), and a browser's `localeCompare` follows the browser's rules. The feature rule and the quota rule both take the first cohort by name; when one used Python and the other SQL, they could name different cohorts for the same person.

# Evidence

- `backend/src/policy_atlas/api/routers/common.py`: `feature_access_for` orders its rows in SQL, as `effective_limits` does; `backend/tests/api/test_feature_access.py::test_the_feature_and_the_quota_name_the_same_first_cohort` compares the two.

- `backend/tests/api/test_ops_router.py` around line 413: a comment says Postgres orders by its collation, so the expected order comes from it.

