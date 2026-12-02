---
type: Invariant
title: A document's chunks joined in order give back its parsed text, but headings live only in the locator
description: "Stored chunks, taken in sequence order, join back to the parsed text exactly (no overlap, unbroken sequences, the stored hash matches); a heading is held in the chunk's locator (`heading_path`), not in its text, so a reader that wants headings must add them from the locator."
tags: [full-text, chunks, options-scoping, reads, invariant]
generated:
  by: claude-opus/5.5
  at: 2026-12-02
sources:
  - resource: backend/src/policy_atlas/options_scoping/reads/lines.py
    title: the line rule (`LINE_POLICY`, `numbered_lines`, `load_documents`)
  - resource: ../tasks/059-scoping-assessment/verification.md
    title: "§ Phase 0, fact F1"
---

# Rule

- No whole-document text is stored: a document's text is its `chunk` rows. Taken in `sequence`
  order, the chunks join back to the parsed text exactly. Measured on 6,068 local full-text
  documents (248,576 chunks): unbroken sequences, no overlap, and the stored hash matches the
  joined chunks.
- **Headings are not in the chunk text.** A heading is held in the chunk's `locator`
  (`heading_path`); 411 of 450 sampled headings were not in the text. Code that shows a document
  as text (the options scoping line rule, `options_scoping/reads/lines.py`) adds the heading as its
  own line, from the locator, when the heading path changes. Such a heading line belongs to no
  chunk.
- About a third of HTML and JATS lines run past 200 characters, so a line-numbered view wraps them.
- Pick the chunk set by the task's link (the full-text snapshot when the task row links one, else
  its own snapshot), never by assuming one snapshot per source; see
  [document-handles-and-line-ranges](document-handles-and-line-ranges.md).
- Find a quote in the text with the shared `QuoteMatcher`, not a plain substring search: it found
  126 of 128 feasibility quotes where a substring search found far fewer.

# Why

A reader that cites "lines 120 to 134" must get the same lines every time. That holds only
because the chunks are a faithful split of the text (see also
[fulltext-chunk-hash-determinism](fulltext-chunk-hash-determinism.md)) and the line rule is
fixed and named (`LINE_POLICY`, stored on every read).
