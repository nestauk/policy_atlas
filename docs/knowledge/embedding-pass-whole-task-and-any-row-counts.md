---
type: Pitfall
title: The acquire step embeds the whole task, stops silently past 20,000 units, and any embedding row counts as done for ever
description: "The shared acquire step's embedding pass covers every unembedded chunk of the whole task, not only its own scope, and embeds nothing once the backlog passes 20,000 (`DEFAULT_MAX_CHUNKS`), with only a log line and a count. A chunk with any `chunk_embedding` row under the active profile counts as embedded for ever, so a stub vector cannot be told from a real one: a switch that turns embedding off must write no row at all."
tags: [embeddings, acquire, options-scoping, pitfall]
generated:
  by: claude-opus/5.5
  at: 2026-12-02
sources:
  - resource: backend/src/policy_atlas/core/embeddings.py
    title: "`embed_pending_chunks`, `_pending_chunks`, `scope_embeds`, `NO_EMBEDDING_KEY`"
  - resource: backend/src/policy_atlas/evidence_search/sourcing/acquire.py
    title: the embedding pass at the end of acquire
  - resource: ../tasks/059-scoping-assessment/verification.md
    title: "§ Phase 0, facts F2 and F3"
---

# Rule

- **The pass is task-wide.** `embed_pending_chunks` picks every chunk of the task's documents that
  has no row for the active profile, whatever scope or walk added the document. A scope that ran
  acquire therefore paid to embed documents other scopes brought in.
- **Over the budget it embeds nothing.** When the pending chunks or units pass `max_chunks`
  (`DEFAULT_MAX_CHUNKS`, 20,000; about 250 full texts), the pass returns at once: an
  `embed.budget_exceeded` log line and `budget_exceeded: 1` in the step's counts. The step does
  not fail, so nothing on screen says vectors are missing.
- **Any row is "done".** A chunk counts as embedded when any `chunk_embedding` row exists for the
  active `embedding_profile` and `unit_policy`. No column says whether the vector is real or a
  stub. A stub row written once blocks the real embedding for ever, also for a later Evidence
  search on the same documents.
- **So a no-embedding switch writes no row.** A scope whose context sets `no_embedding`
  (`NO_EMBEDDING_KEY`, read by `scope_embeds`) skips the pass entirely; there is no stub fallback.
  Every options scoping scope sets it.

# Why

A later Evidence search embeds a stored, unembedded document only if the earlier scope wrote no
row at all (fact F3). A cheap stub "to keep the shape" would quietly break retrieval for every
later task that shares the documents.
