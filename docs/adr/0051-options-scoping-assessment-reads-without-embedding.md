# ADR 0051 — Options scoping assessment: stored document reads, analysts with tools, no embedding, and the early theory of change

- **Status:** Accepted — 2026-11-30 (owner, task 059 plan gate).
- **Date:** 2026-11-30
- **Task:** [059-scoping-assessment](../tasks/059-scoping-assessment/contract.md) (contract
  revision 3.4 and [plan](../tasks/059-scoping-assessment/plan.md), both approved 2026-11-30)
- **Builds on:** [ADR 0043](0043-queued-ingest-document-store-sql-retrieval-step-timeouts.md)
  (the shared document store) · [ADR 0015](0015-prose-first-synthesis-with-span-anchored-claims.md)
  (prose first, claims anchored to spans) · [ADR 0039](0039-options-scoping-longlist-option-searches-and-option-records.md)
  (child walks and their pool) · [ADR 0042](0042-theory-of-change-task-kind.md), a third task kind: theory of change (one theory for
  each task, which this record leaves as it is).

Acronyms: ADR is an architecture decision record. LLM is a large language model. BEAM is
the Balance Evidence Assessment Method that the Theory of change capability uses to weigh
the documents for and against a claim.

## Context

Options scoping stops today at a shortlist. This task adds the assessment: an in-depth page
for each shortlisted option and one report that compares them with current policy. It also
rebuilds the baseline, the account of current policy that every option is judged against.

Thirteen feasibility rounds on five policy questions shaped the method. The baseline in
the product read about 20 documents and cited 10. A cheap first read of every relevant
document, followed by analysts that can look things up, read 297 documents and cited 91
for about two US dollars. A fixed extraction step lost findings that the analysts later
needed. Search by embedding added the most waiting time and was not needed once every
document had notes. Options that nobody has tried were written off when the method only
counted evaluations, so "how well tested" and "how promising" are kept apart.

Two adversarial reviews (contract and plan) tested the design against the code. They
showed that full text is stored only as chunks, that a missing embedder is silently
replaced by a stub, and that the first design for storing an option's chain did not fit
the Theory of change capability's own rules.

## Decisions

1. **Every relevant document gets a stored first read.** One call on the cheap model writes
   notes with exact quotes and line numbers, an outline and a one-line card. Reads are rows
   of a new table, keyed by the task, and are never changed.

2. **Analysts with tools replace selection and extraction.** A working paper is written by
   a model that can open a document's notes, search the held texts for words, and read a
   line range. Judgement is the model's, steered by guidance in the prompt; code computes
   only counts, the evidence balance and the checks.

3. **One writer for each output.** The baseline, a page and the report are each written by
   one call from the working papers. Sections are not written side by side, for coherence.

4. **No embedding in these chains.** The baseline and the assessment write no vectors. The
   switch is explicit, because leaving the embedder out stores stub vectors in a store that
   other tasks share. Evidence search is unchanged. The owner widened this in the build:
   no scope of a scoping task writes a vector (the baseline, the longlist, the option
   searches, an added option and the assessment). Chat on a scoping task reaches every
   document the task holds through the analysts' tools (notes, word search, a line range,
   and the catalogue of cards).

5. **Line numbers are computed, and citations are stored as built.** A document's text is
   its stored chunks joined in order; a named rule numbers the lines. A cited line range is
   stored as ordinary citations of the chunks it touches. The grounding judge, the quote
   matcher and the source panel therefore work without change.

6. **The model's own sentences carry no label and no check for now.** Every sentence stores
   its kind. A sentence with no citation is the model's own, and the absence of a citation
   is its label. Only sourced and counted sentences go to the grounding judge. A check of
   own sentences for unsourced facts is put off to the synthesis refinement work. This is a
   known gap, accepted by the owner.

7. **Two pull requests under one task.** (1) Reads, the baseline, a status on each
   longlist option for what is already in place. (2) The assessment, the page and the
   report.

8. **An option's chain is a snapshot on its assessment.** The page's text refers to the
   steps of the chain, so the chain must not change after the page is written. A theory in
   the Theory of change capability is edited and checked again. The later task that starts
   a theory from an option copies the snapshot. The Theory of change tables are not
   changed, and ADR 0042's "one theory for each task" stands.

9. **One implementation of the logic.** The chain is built as the Theory of change
   capability's own graph types, checked by its graph check in the "as drawn" mode, weighed
   by its balance rule unchanged, stored through one pair of functions that live beside
   those types, and drawn with shared components. A test loads a stored chain as that
   capability's import form, so a drift in either side fails the build. If the assessment
   needs a rule to differ, the shared rule changes for both.

10. **Options run a few at a time, on their own pool.** The number is one constant for the
    whole deployment (start: 5), set from a measurement on staging. A failed option does not
    stop the others, and a rerun reuses stored searches, reads and papers.

11. **One depth.** Options scoping has no rapid or standard setting for now. Rapid and deep
    versions of the whole capability are designed after it is complete.

## Consequences

- A scoping task with five options costs about 18 US dollars, measured on the laptop
  (the plan estimated 10 to 13). The owner accepted this for this release; cost reduction
  is deferred work.
- The baseline takes longer before its first check-in than the few minutes it takes today.
  Accepted; measured on staging in the build.
- Shared Evidence search code changes in a few named places (the embedding switch,
  planned search queries, the removal of the old baseline branch). Acquire's task-wide
  embedding pass does not run on a scoping task, because no scoping scope embeds. Its behaviour does not change, and its tests must pass with no
  assertion changed.
- The old baseline path and its "Key assumption" section are deleted. A baseline stored in
  the old shape is not converted; Options scoping is not in production.
- Documents read only by a baseline or an assessment cannot be found by vector search until
  an Evidence search embeds them.
- No person who knows the policy fields has yet read an output. The owner's hand check and
  an evaluation set built from published briefings are part of the build.

## Rollback

- Pull requests 1 and 2 add tables and columns and change no other capability's stored
  data. Each revision has a tested downgrade, which refuses while rows of the new tables
  exist: remove the scoping tasks first (`scripts/ops_remove_scoping_tasks.py`). After a
  rollback an old scoping task on staging needs a new baseline.
- No Theory of change table is touched.

## Alternatives considered

- **Keep the Evidence search synthesis for the baseline and add extraction for options.**
  Rejected: it read too few documents and lost findings (feasibility rounds 1 to 6, 12b).
- **A new parse mode that stores whole text with line numbers.** Rejected at the plan
  review: it would fetch every document again and add a second stored form.
- **Label or judge the model's own sentences now.** Put off: the judge is built to check a
  claim against a cited source, so this is a new kind of check.
- **Store the chain in the Theory of change tables, with a theory row for each
  assessment.** Rejected: it migrates eight of that capability's tables for data that
  nothing reads yet, and developing the theory later would change the chain under a
  finished page, so a copy would be needed anyway.
- **A separate chain format owned by Options scoping.** Rejected by the owner: two
  implementations of one thing drift apart.
- **Queues or function services for the first reads.** Not needed: model calls wait on the
  provider and use little processor time. A queue for long runs belongs to the scaling work.
