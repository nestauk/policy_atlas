---
type: Invariant (verified)
title: Postgres facts behind the ops login's grants (pa_ops) - row locks, table-wide grants, catalogue reads, SET ROLE in tests
description: "Five Postgres facts met when adding tables and columns that the restricted ops login uses: a gen_random_uuid() column default gives each existing row its own value; SELECT ... FOR UPDATE needs UPDATE on at least one column; a table-wide grant covers columns added later; column-only grants are missing from role_table_grants; tests under parallel workers take pa_ops's rights with SET ROLE, not by switching its login."
tags: [postgres, privileges, migrations, testing, ops, pa_ops]
generated:
  by: claude-opus/5.5
  at: 2026-12-01
sources:
  - resource: backend/alembic/versions/6727acd9234c_announcements.py
    title: the token column default and the pa_ops grants
  - resource: backend/tests/ops/test_pa_ops_login.py
    title: "`test_pa_ops_can_lock_a_person_row_and_read_the_opt_out`, `test_pa_ops_grants_are_exactly_the_contract_list`"
  - resource: backend/tests/core/test_migration_announcements.py
    title: "`test_upgrade_gives_each_existing_person_a_distinct_token`"
  - resource: backend/tests/ops/test_announcements.py
    title: "the `pa_ops` fixture (`SET ROLE` on each new connection)"
---

# Rule

`pa_ops` is the ops server's own database login, with a short, exact list of grants. These
facts hold when a change adds tables or columns it uses.

1. **A column added with a `gen_random_uuid()` default gives every existing row its own
   value.** Postgres calls a volatile default once per row, so it rewrites the whole table
   (slow on a big table, and it holds a lock). The unsubscribe token relies on it: each
   existing person gets a distinct token.
2. **`SELECT … FOR UPDATE` needs the UPDATE right on at least one column**, as well as
   SELECT. `pa_ops` holds column UPDATE grants on `app_user`, so it can lock a person's row
   with no new grant.
3. **A table-wide grant covers columns added later.** `pa_ops`'s table-wide INSERT on
   `app_user` (an older migration) also covers the new opt-out and token columns, so it
   could insert a new person who is already unsubscribed. A column-level grant does not
   widen this way; that is why the ops login's UPDATE grants are column-level.
4. **Column-only grants do not appear in `information_schema.role_table_grants`.** Read
   `information_schema.column_privileges` too. A table-wide UPDATE also lists every column
   there, so drop those tables before comparing column grants.
5. **Under parallel test workers, take `pa_ops`'s rights with `SET ROLE pa_ops`** on a
   connection of your own engine. The other way, `ALTER ROLE pa_ops LOGIN` and back, flips
   a switch that every database on the server shares, because a role belongs to the whole
   server; a worker that switches it off breaks another worker that is using it.
6. **A table without a DELETE grant for `pa_ops` is cleared by a null, not by removing the
   row.** `feature_default` has SELECT, INSERT and UPDATE only. Its migration's downgrade
   refuses while a row exists, so only the database owner can lift that refusal.
7. **The ops route tests run as the database owner.** They prove the route's behaviour, not
   the grants. Only a test that takes `pa_ops`'s rights (`test_pa_ops_login.py`) proves that
   a write needs no grant beyond the migration's.
8. **An advisory lock needs no grant.** `pa_ops` can call `pg_advisory_xact_lock` (see
   [audit-before-value-needs-the-lock-before-the-read](audit-before-value-needs-the-lock-before-the-read.md)).

# Evidence

- `backend/alembic/versions/4a1927bf42cf_feature_access.py` (the grants and the downgrade);
  `backend/tests/ops/test_pa_ops_login.py::test_pa_ops_runs_the_feature_reads_and_writes`.

- `backend/alembic/versions/6727acd9234c_announcements.py`: the module docstring and
  `server_default=sa.text("gen_random_uuid()")`.
- `backend/tests/core/test_migration_announcements.py`: five existing rows get five distinct
  tokens.
- `backend/tests/ops/test_pa_ops_login.py`: the `FOR UPDATE` test as `pa_ops`; the
  catalogue test reads both views and expects `app_user` to show SELECT and INSERT only in
  `role_table_grants`.
- `backend/tests/ops/test_announcements.py`: the `pa_ops` fixture.
- Related: [parallel-agent-test-databases](parallel-agent-test-databases.md),
  [before-update-trigger-does-not-guard-insert](before-update-trigger-does-not-guard-insert.md).
