---
type: Invariant (verified)
title: An audit row's before-value is right only if the write locks before it reads
description: "A write that reads the old value with a plain SELECT and then upserts can record a wrong before-value when two writers run at once, even though the stored state ends correct. Lock first: a row lock when the row always exists, a transaction-scoped advisory lock when it may not. The restricted ops login needs no grant for an advisory lock."
tags: [postgres, audit, concurrency, ops, pa_ops]
generated:
  by: claude-fable/5.2
  at: 2026-12-03
sources:
  - resource: backend/src/policy_atlas/ops/features.py
    title: "_lock_defaults, set_default, set_order, set_features"
  - resource: backend/tests/api/test_ops_router.py
    title: "test_a_second_default_write_waits_and_reports_the_first_writers_value_as_before"
---

# Rule

A command that writes an audit row with the value before and after takes its lock
**before** it reads the old value.

- When the row always exists (a person, a cohort, an organisation): `SELECT … FOR UPDATE`
  on that row, as `set_features` and `set_quota` do.
- When the row may not exist yet (a stored default is created on first change): a
  transaction-scoped advisory lock, `pg_advisory_xact_lock(hashtext('<name>'))`. It ends
  with the transaction and needs no grant, so the restricted login `pa_ops` can take it.

An upsert alone is not enough. It makes the second writer wait, but the second writer has
already read the old value, so its audit row says "on → on" for a change that was
"off → on".

# Evidence

- `ops/features.py`: `_lock_defaults` at the start of `set_default` and `set_order`.
- The test in the sources: a second writer waits (seen in `pg_locks`), then reports the
  first writer's value as its before-value.
- Codex and the security lane both found the missing lock at review.
