---
type: Invariant
title: A document handle is an id prefix, never a rank; a line range means something only with the task's document row
description: "A document handle is `D` plus the first eight hex digits of the task's document row id (`task_source_snapshot_id`), not a position in a list, because walks of one task insert document rows at the same time. A stored line range is keyed by that row, whose link picks one chunk set: one source can have several full-text snapshots across tasks."
tags: [options-scoping, reads, citations, handles, provenance, invariant]
generated:
  by: claude-opus/5.5
  at: 2026-12-02
sources:
  - resource: backend/src/policy_atlas/options_scoping/reads/handles.py
    title: "`document_handle`, `resolve_handle`"
  - resource: backend/src/policy_atlas/options_scoping/reads/lines.py
    title: "`load_documents` (the chunk set chosen by link)"
  - resource: backend/src/policy_atlas/core/schema.py
    title: "`document_read` (keyed by `task_source_snapshot_id`)"
  - resource: backend/src/policy_atlas/options_scoping/reads/first_read.py
    title: "`NOTE_MAX_LINES`, `_already_read`"
  - resource: ../tasks/073-scoping-cost-latency-quality/verification.md
    title: "§ A4b (the first-read replay)"
  - resource: ../tasks/059-scoping-assessment/verification.md
    title: "§ Review handoff, knowledge candidates"
---

# Rule

- **A handle is computed from the row's own id.** `D` and the first eight hex digits of the
  task's document row id, upper case (`D3F9A2C1`). It needs no stored column, never changes for
  the life of the task, and is resolved by a prefix match within the task (and within the held
  set when one is given). Two documents that share a prefix (about one in 4,000 for a task of
  1,500 documents) resolve to nothing rather than to a guess.
- **Never number documents by rank** (`D001`, `D002` by creation order). Walks of one task add
  documents at the same time (option searches, assessments); each stamps its rows when its
  transaction starts, so a row committed later can carry an earlier time and shift every rank
  after it. A citation would then point at another document with no error.
- **A line range belongs to the task's document row, not to the source.** One source can have
  several full-text snapshots across tasks. The task row links one chunk set (its full-text
  snapshot, else its own snapshot), and line numbers are computed from that set. A stored read
  (`document_read`) therefore keys its range by `task_source_snapshot_id` and records the line
  rule (`line_policy`).

- **Asked for a line range, the model often gives a longer one.** A first read that asks for
  ranges of "at most 8 lines" gets ranges longer than 8 lines in about a quarter of notes. Cutting
  the pointer to its first 8 lines left many notes only partly supported by their lines. So a
  note keeps the model's whole range as its pointer, and only the stored quote is cut to
  `NOTE_MAX_LINES` (`options_scoping/reads/first_read.py`).
- **Stored first reads are not keyed by the prompt version.** A document that already has a
  first read in the task is skipped, whatever `FIRST_READ_PROMPT_VERSION` it was made under. A
  first-read prompt change reaches only documents read after it.

# Why

Citations in the baseline, the assessment pages and chat are handle plus line range. Both halves
must point at the same text for the life of the task, or a citation silently moves.
