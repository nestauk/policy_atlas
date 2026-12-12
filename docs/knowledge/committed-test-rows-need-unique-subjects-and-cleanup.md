---
type: Testing rule
title: Tests that commit fixed subjects or addresses collide on a kept database and on a shared worker
description: Tests that commit rows with fixed subjects or email addresses collide with leftovers on a kept database and with other tests on the same worker. Suffix them with a UUID. A module that reads a whole table gets its own listed domain and an autouse cleanup.
tags: [testing, database, isolation, xdist, "065"]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
---

# Rule

A test that commits a row stays in the database after the test ends. A fixed name such as `ops-user` or `a@example.test` then collides in two ways. A re-run on a kept database hits the old row. Two tests on the same pytest worker hit each other.

So:

1. Put a UUID suffix in every committed subject and address.
2. A module that reads a whole table, such as the sweep that looks at every waitlist row, must not see other modules' rows. Give it its own domain, listed in the test and unique per run. Add an autouse fixture that deletes its rows before and after each test.
3. A new table with a foreign key to `app_user` and no `ON DELETE CASCADE` breaks every test that deletes all users, once another test on the same worker commits rows in the new table. Such a test deletes the new table's rows first. (The announcement recipient key does not cascade on purpose: a sent email's record must not vanish with an account.)
4. A test that commits rows and leaves them can stay hidden for a long time. It fails another test only when both land on the same worker, and adding test files changes which files share a worker. When a test that reads a whole table fails in the full run and passes alone, run it together with each suspect file on one database to find the file that leaves rows.

# Evidence

- `backend/tests/api/test_tasks_router.py::test_task_with_a_run_reports_source_count_as_included_screens` now removes its screening rows; they had failed `test_screen_partition_parity.py`, which reads the whole screening table.

- `backend/tests/ops/test_sweep.py`: `_DOMAIN = f"sweep-{uuid.uuid4().hex[:8]}.test"` and an autouse fixture at line 45.
- `backend/tests/ops/test_ops_environment.py`, `_empty_app_user`: the helper that deletes every person first deletes, in order, `announcement_recipient`, `missing_paper_resolution` (it points at `feedback_event`), `feedback_event`, `follow_up_shown` and `user_profile`. Each new table that points at `app_user` (directly or through another table) without a cascade joins that list, children before parents.
- Related: [testing-database](testing-database.md), [parallel-agent-test-databases](parallel-agent-test-databases.md).

