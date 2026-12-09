# ADR 0053 — Options scoping: work that overlaps, a shared cached start, flags without pauses, and "assess" from the chat

- **Status:** Accepted — 2026-12-09 (owner, task 073 plan gate).
- **Date:** 2026-12-09
- **Task:** [073-scoping-cost-latency-quality](../tasks/073-scoping-cost-latency-quality/contract.md)
  (contract revision 2 and [plan](../tasks/073-scoping-cost-latency-quality/plan.md), both
  approved by 2026-12-09)
- **Builds on and amends:** [ADR 0021](0021-orchestrator-decider-dial.md) decision 3
  (the trigger floor) · [ADR 0039](0039-options-scoping-longlist-option-searches-and-option-records.md)
  decisions 5 and 11 (child walks in the stream; chat verbs) ·
  [ADR 0040](0040-options-scoping-longlist-refinement.md) decision 1 (the pool is processed
  once) · [ADR 0042](0042-gpt6-switch-per-call-site-routing-and-caching.md) decision 3
  (caching for each call site) · [ADR 0043](0043-queued-ingest-document-store-sql-retrieval-step-timeouts.md)
  decision 1 (work that starts as documents land) ·
  [ADR 0051](0051-options-scoping-assessment-reads-without-embedding.md) (stored first reads,
  analysts with tools).

Acronyms: ADR is an architecture decision record. A walk is one run of a chain of steps for
one purpose; a child walk is started by another walk and joined later.

## Context

Colleagues ran the first Options scoping tasks on staging on 2 and 3 December 2026. A task
with five options took 53 to 68 minutes of machine time and cost 15.50 US dollars on average.
Twelve studies of those runs showed where the time and the money go.

- **Time is between stages, not inside them.** Calls inside a stage already run side by side,
  no call hung, and the gaps between steps are seconds. Two waits have no cause in the data:
  the first read waits for the whole fetch stage, and the longlist waits for its searches
  before it touches documents that the task already holds (64% to 71% of the pool).
- **Cost is what the analysts read.** Every token that enters an analyst's context is paid once
  at the cache-write price. The six papers of one option share no cache, although about a fifth
  of each request is the same. A probe showed why: the provider stores whole requests, so a
  sibling request reads nothing unless a cache breakpoint marks the shared part, and the
  response format is part of what is stored.
- **A pause that nobody answers stops a task.** The low-score check-in borrowed from Evidence
  search fired in 4 of 8 tasks, and two never finished. The owner ruled that these check-ins
  are not shown to users of Evidence search by default and should not pause Options scoping.
- **User testing** asked that the chat can start the assessment at the shortlist review.

Two adversarial reviews (contract and plan) tested the design against the code. They showed
that a broad search in a child walk changes the event stream, that one screen step can hold a
transaction open while it waits for the model and so make other writers of the task's event
log wait, and that a stale chat proposal could start an assessment the user did not confirm.

## Decisions

> **Amendment, 2026-12-09: decision 1 is not built.** The build's load test (the plan's check on
> event-log appends) failed its pass rule: with twelve child searches that append beside a
> working parent, appends used up their 32 tries and the parent's steps failed. Decision 1
> stays recorded as the intended design. The test ran on a laptop, which does not show how the
> event log behaves on staging: decision 1 can be reopened with a measurement there, or built
> after the event log allocates its sequence numbers without the retry race. Decisions 2 to 5
> stand.

1. **The longlist works while its searches run.** The longlist's broad search becomes one more
   child walk, dispatched first. While the child searches run, the parent screens, classifies,
   appraises and extracts the documents the task already holds. After the join, the same four
   steps run on the new documents only. Every document still passes each step once; this
   amends ADR 0040 decision 1, which had the whole pool processed in one pass after the join.
   The two passes are steps of one walk in sequence, so one scope never has two passes at
   once. A broad search that fails or is cut off fails the walk, as it does today. The event
   stream changes in four ways, all approved: the search count and the child count rise by
   one and the sources count includes the broad search's documents; the four stages show
   twice; the longlist walk has no "Searching" stage of its own; and the first pass's steps
   carry their own step names in the raw event while the stage the user sees keeps its name.
   **This decision is conditional.** It lands only if a load test at build open shows that
   the child searches do not wait on the parent's open transactions (no search waits more
   than 5 seconds in total on event-log appends, and no append fails). If the test fails,
   the change stops and goes to the scaling task, where the transaction pattern is the
   subject; this task does not rework Evidence search steps to make it fit.

2. **The first read of a document starts when its text lands.** The fetch stage hands each
   document that reached a final state to a reader, on the pattern that embedding already
   uses (ADR 0043 decision 1). The `first_read` step stays in the chain and reads what is
   left, so a rerun and a revert both work. The set of documents read does not change. Usage
   of the early reads is booked on the fetch step's run. Evidence search passes no reader and
   behaves as before.

3. **Sibling papers share one cached prompt start.** An analyst brief puts the material that
   the papers of one option share first and the paper's own question last, with an explicit
   cache breakpoint between them. The first paper of each response format starts; the others
   start when its first turn returns, or after 30 seconds at the latest. No clock decides who
   runs, and nothing is dropped. Because the response format is part of what the provider
   stores, the `here` and `impact` papers give up their own structured fields, which nothing
   read, so that five of six papers use one format. This extends ADR 0042 decision 3. It
   applies to sibling calls of one step only: a shared start for calls of different steps
   was costed at most 0.31 US dollars a task for new structure and is not built. A cache
   check with fixed pass marks (90% of the shared start read from the cache) runs before the
   build and again on the built requests.

4. **In Options scoping, a floor trigger records a flag and does not pause.** A walk of this
   capability pauses for none of Evidence search's floor triggers, and the watch does not
   raise a pause at such a boundary either. The trigger is still recorded and shown as a
   flag, by the path that unattended walks already use. This amends ADR 0021 decision 3
   ("never suppressible") for this capability only; decision 1 of that record, that every
   decision stays visible, holds. The capability's own two gates stay. A user who chooses the
   `frequent` steering mode still gets a pause at every step.

5. **"Assess" is a chat verb, proposed and then confirmed.** The longlist chat can propose to
   start the assessment. It is applied only on the user's next confirming turn, as every chat
   verb is (ADR 0039 decision 11), and through the same admission as the button. The proposal
   stores which options hold a place; if the places differ at the confirming turn, the chat
   proposes again and starts nothing. The proposal is consumed before the walk opens.

6. **Two rules that keep evidence.** A first-read note points to a line range, and code takes
   the quote from those lines; the model no longer reprints a quote for code to find. And an
   option's document set also takes the baseline's documents that bear on the option, where
   the task already holds their full text. Neither rule lets an analyst read less.

## Consequences

- Expected, not promised: machine time of about 40 minutes from 52 (about 44 if decision 1
  stops), and cost of about 13.70 US dollars from 15.50 (about 15.75 if the cache check
  fails). The estimates come from token counts, simulations and single probe calls. The live
  check on staging measures stages and whole tasks; it cannot give a saving for one change.
- The cost of this method is the reading. Larger savings need choices about which documents
  are read and how much, which are left to the synthesis refinement task with the measured
  facts (three quarters of first-read notes were never opened in one task; six papers of one
  option pull 556,000 tokens of which 156,000 are distinct).
- Steps that make model calls inside one database transaction hold a connection while they
  wait, and a step that has written an event makes other writers of that task wait. This is
  recorded for the scaling task. Decision 1 is the first place where it can bite.
- With decision 2, cost moves from the first-read stage row to the fetch stage row. A before
  and after comparison adds the two.
- With decision 6, a note whose model-given lines are wrong is kept (about 4% in the staging
  data), where the quote search would have dropped or corrected it. Analysts read the lines
  before they cite them, and a replay measures the share before the prompt is pinned.
- Prompts that change are hash-pinned again, each with its diff recorded.

## Rollback

By commit group, as the contract states. Decision 2 and decision 1 keep the old order behind
the same step names, so a revert of their commits restores it. Decision 3's files share one
pin file and are reverted together; a paper stored by the new code lacks fields that the old
response format requires, so such papers are written again after a revert. Decision 4 is one
branch in the runner. Decision 5 is a verb and its tests. No migration is involved, and
Options scoping is on staging only.

## Alternatives considered

- **The broad search stays in the parent and the first pass runs after it.** No new child and
  no change of failure meaning, but the parent's search ends when the child searches do, so
  the saving is under one minute for a medium build. Rejected.
- **A reorder of the prompt with no cache breakpoint.** The first probe showed that sibling
  requests read nothing from the cache in that case. Rejected by measurement.
- **A fixed wait between sibling papers.** Works, but an event that fires when the first turn
  returns is exact and cannot drop a tail. Kept only as the 30-second upper limit.
- **All first-read notes in the shared start.** About 210,000 tokens for each option, re-read
  on every turn of every paper: more expensive than today. Rejected.
- **Four papers in place of six; analysts on the fast tier; a first read of 75 documents.**
  Each cuts evidence or reasoning with no proof of no loss. The `impact` paper supplies the
  most content that no other paper gives. Rejected for this task; one blind test (the page
  without the `here` paper) is left to the owner.
- **Turn the triggers off in Options scoping.** That would also hide them, against ADR 0021
  decision 1. Rejected in favour of a flag without a pause.
- **A second fetch try inside one function run; a faster pace against Overton.** The first
  removes a wait that lets a throttling site recover; the second needs Overton's word.
  Neither is taken; the wait before a second delivery is shortened.
