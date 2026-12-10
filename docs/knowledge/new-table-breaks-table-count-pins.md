---
type: Testing rule
title: A new table breaks six tests that pin the number of tables, one of them only in the full run
description: "Six migration round-trip tests assert the exact number of tables. A migration that adds a table must update all six; test_ingest_full_text.py is left out of make verify-fast, so its pin fails only in the full make verify."
tags: [testing, migrations, verify]
generated:
  by: claude-fable/5.2
  at: 2026-12-03
sources:
  - resource: backend/tests/evidence_search/sourcing/test_ingest_full_text.py
    title: "test_migration_roundtrip_and_checks"
  - resource: backend/tests/core/test_embeddings.py
    title: "the table-count assertion"
---

# Rule

When a migration adds or drops a table, search the tests for the old count and change every
pin: `test_embeddings.py`, `test_appraise.py`, `test_classify.py`, `test_screen.py`,
`test_acquire.py` and `test_ingest_full_text.py`. The fast lane does not run the last one,
so run that file by hand (or the full `make verify`) in the phase that adds the table.

One shared count would remove the copies; that cleanup is in `docs/deferred.md` (Test suite).

# Evidence

- The six files each assert the same number.
