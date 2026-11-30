# Task contract: 059-scoping-assessment

One implementation slice. Boundaries are in [AGENTS.md](../../../AGENTS.md); specs in
[docs/specs/](../../specs/index.md).

> **Status:** revision 3.4 (3.3 added BL10, no depth setting; 3.4 settles the chain as a
> snapshot on the assessment built with Theory of change's code), 2026-11-30. The owner approved revision 3 on 2026-11-30. The
> contract-stage adversarial review then found material points (§ Adversarial review); the
> owner ruled on them the same day (§ Open items, O16 to O19) and revision 3.2 holds those
> rulings. Codex was not available (a spend cap on the workspace), so a fresh Claude reader
> on the lead's model stood in. The task is delivered as two stacked pull requests
> (§ Delivery). An option's chain is a snapshot on its assessment, built and checked with
> the Theory of change capability's own code: one implementation of the logic (owner,
> 2026-11-30). The Theory of change tables are not changed. Revision 2 replaced the method of
> revision 1.2 after feasibility rounds 7 to 13b and the owner's answers of 2026-11-26 and
> 2026-11-30 (§ Feasibility rounds). Revision 3 adds the screens: it cites
> [design-annex.md](design-annex.md) version 6, whose direction the owner settled on
> 2026-11-30 after five mock rounds ("okay for now"; further refinement is build work).
> Contract approved (before planning): 2026-11-30 · owner · Plan approved (before implementation):
> 2026-11-30 · owner, with the plan's contract changes C1 to C5, which are applied here ·
> ADR: [0051](../../adr/0051-options-scoping-assessment-reads-without-embedding.md) · Branch: `task/059-scoping-assessment`
> (level with `origin/dev` 1c0d18f3 on 2026-11-30).
>
> The evidence is in the task's `research/` folder (gitignored); § Evidence lists the files.

## Goal

Finish the Options scoping capability. Today a scoping task ends at the shortlist, the
"Assess these N" button is off, and the baseline reads at most 40 documents.

1. Rebuild the **baseline** so that it is right about what already exists: every relevant
   document read, a list of measures in place, the drivers of the problem, and who holds the
   powers.
2. Mark each **longlist** option against that list, so that a user is not offered as new
   something that already exists.
3. For each shortlisted option, gather more evidence, read it, and write an in-depth
   **assessment**: what the option is, its potential impact, where it has been done and what
   happened, where views differ, whether it would work here, and what it would take. An
   option that has not been tried gets the same care as one that has.
4. Write one **report** that compares the assessed options with "current policy continues",
   with no order of options and no combined score.
5. Store what the assessment found in a form that the Theory of change capability can build
   on.

The reader is a senior official or their analyst in government. They read the key findings
first, then the sections they care about closely. The stance is neutral. Where the evidence shows
that an option is clearly weaker or clearly stronger, the text says so.

## Deliverable

One PR to `dev` that lands:

- the rebuilt baseline (BL1 to BL8) and the longlist status (LS1 to LS3);
- the assessment run behind "Assess these N" (B1 to B14) and the report (R1 to R6);
- the stored document reads (D1 to D3);
- each option's chain stored on its assessment as an early theory of change, built with
  Theory of change's own code (T3);
- the runtime checks (Q1 to Q4), the evaluation set (Q5) and the prompt refinement loops
  (Q7);
- the screens of the design annex;
- ADR 0051, the accepted spec changes, and the `docs/deferred.md` changes.

`VITE_OPTIONS_SCOPING` stays. Production does not get the capability in this task.

## Terms

| Term | Meaning |
|---|---|
| **Baseline** | The account of where things stand before any new option is chosen. Every option is judged against it. Rebuilt by this task (BL1 to BL8). |
| **Measure** | Something a government or public body has done, decided, announced, consulted on or ended, that bears on the policy question. A row of the measures ledger. |
| **Measures ledger** | The stored list of measures: name, what it does, the responsible body, where it applies, state, dated events (announced, due to start, started, ended), date of the newest support, documents. |
| **Driver** | One cause of the problem, with its evidence and its size where a document gives one. Stored with the baseline. |
| **Status** | How a longlist option relates to the measures ledger: `in_place`, `in_place_in_part`, `announced`, `ended`, `none_found` (LS1). |
| **Assessment** | The stored result for one option at one design version: its searches, documents, schemes, working papers and written page. Table `option_assessment` (new). |
| **Assessment run** | One walk (`capability_run`) that the "Assess" action starts. It starts one child walk for each option. |
| **Lane** | One of six purposes a search is planned for: `effects`, `schemes`, `here`, `delivery`, `against`, `relatives`. |
| **Scheme** | One real case of the option or of a relative: a place, a period and a state (`in force`, `ended`, `pilot`, `proposed`, `modelled only`). The unit the assessment counts. Many documents can describe one scheme. Revision 1.2 called it an instance. |
| **Scheme ledger** | The stored list of schemes for one option, built before the analysis. |
| **Relative** | A policy that works through the same mechanism as the option. A **near relative** is in the same field. An **analogue** is in another field of policy. |
| **First read** | One read of one document by the cheap model: notes in its own words, each with an exact quote and line numbers, and an outline of the text. |
| **Card** | One or two sentences that say what a document is. Written at its first read. |
| **Document read** | One stored read of one document by a model. Table `document_read` (new). |
| **Working paper** | An analyst's answer to one question about the option or the baseline, written with tools over the held documents. |
| **Sentence kind** | `sourced` (what cited documents report), `counted` (a count of schemes or documents) or `own` (the model's judgement, inference, planning assumption or general knowledge). Stored on every sentence of a page, the baseline and the report. |
| **Potential impact** | The assessment's judgement of how much of the problem the option could shift here, reasoned from the driver's size, reach, effect and any existing estimate. |
| **Claim, placement, balance** | A claim is one step of the option's chain ("this leads to that"), built as a Theory of change link. A placement is one document judged against one claim, in the fields of a Theory of change evidence row. Both are stored on the assessment. The balance is `theory_of_change/check/grade.py::link_verdict` over a claim's placements, following BEAM (Balance Evidence Assessment Method). |
| **Theory** | One Theory of change graph. A task has exactly one; this task does not change that. |
| **Basis** | What a page rests on: searches run, documents found, read in full, read as abstract only. |
| **Home government** | The government the user works for on this question: the level that holds the power to bring an option in for the plan's Where (LS1). |

## Read first

- [options-scoping/capability.md](../../specs/capabilities/options-scoping/capability.md)
  § Depths and modes, § Pipeline and gates, § Output structure, § Check-in points.
- [options-scoping/trust.md](../../specs/capabilities/options-scoping/trust.md), all.
- [options-scoping/components.md](../../specs/capabilities/options-scoping/components.md) § 6,
  § 6a, § 9 to 11.
- [provenance-grounding.md](../../specs/system/provenance-grounding.md).
- [ADR 0042](../../adr/0042-theory-of-change-task-kind.md),
  [ADR 0043](../../adr/0043-queued-ingest-document-store-sql-retrieval-step-timeouts.md),
  [ADR 0050](../../adr/0050-responses-api-one-send-module-carried-reasoning.md).
- `docs/deferred.md` § Options scoping, § Evidence search: synthesis and retrieval, § Model
  routes and model calls, § Evaluations.
- Task 055 [contract](../055-scoping-shortlist/contract.md) § Scope.

This contract differs from the spec in the places that § Spec changes lists. The spec is
changed only by the items the owner accepts.

## What exists and what changes

| Part | Today | This task |
|---|---|---|
| Baseline acquisition (`runtime/scoping_plan.py::BASELINE_ACQUISITION_TARGETS`) | 20 documents for each source at standard depth, 10 at rapid | Every relevant document is read (BL1, BL2) |
| Baseline writing (`evidence_search/synthesis/baseline_prompt.py`) | Seven sections written from chunks by the Evidence search synthesis | Its own chain: first reads, measures ledger, five analysts, one writer (BL3 to BL6). The Evidence search synthesis itself: **do not change** |
| Baseline check-in card (`runtime/baseline_gate.py`) | Backend still reads the "Key assumption" section; the screen no longer shows it | That code is removed (BL8) |
| Chat on a scoping task: reads the baseline's documents through chunk embeddings (`api/chat_scope.py`, `evidence_search/synthesis/synthesis_tools.py`) | Search over embedded chunks | The three tools of BL9 over the document reads |
| Readers of the baseline text: suggest, longlist, option profile (cuts it at 12,000 characters), constrain, shortlist (cuts it at 20,000), all through `options_scoping/suggest/suggest.py::baseline_sections`; the Task Agent reads a state sentence only | The full text, cut | The short form of BL7. Their prompts' input changes, so those prompts are re-pinned; their logic does not change |
| Old baseline path (`evidence_search/synthesis/baseline_prompt.py`, the baseline-only branches of `synthesise.py`, `scoping_plan.py`'s baseline directive, `key_assumption` in `api/check_ins_read.py` and the frontend check-in code and fixtures) | Live | Deleted. The new baseline is stored as an artefact with blocks, as today, so the gate and the artefact view keep their anchor; the plan fixes the detail |
| Longlist card | No mark for what already exists | Status and "what would be new" (LS1 to LS3). The longlist build's logic: **do not change** (its baseline input changes, BL7) |
| "Assess these N" (`ShortlistView.tsx`) | Disabled button | Starts the assessment run (B1) |
| Option search (`runtime/option_search.py`) | One search for each longlist option | Not used by the assessment: an option's six lanes run inside that option's own walk as planned queries (plan P12). The longlist's use: **do not change** |
| Screen, classify, appraise | Shared steps | Reused. **Do not change** |
| Full-text ingest and acquire (`evidence_search/sourcing/`) | Fetch, parse, chunk, embed | An explicit switch that writes no vector for the baseline and assessment scopes; acquire's embedding pass limited to the calling scope; the search directive takes planned queries. No new parse mode: line numbers are computed from the stored chunks (plan P1, P6, P7). Evidence search behaves as before, and its tests say so |
| Theory of change tables | Keyed by `task_id` | **Do not change.** Its graph types, graph check and balance rule are reused as code (T3) |
| Grounding judge, quote matcher | Evidence search reports; the judge reads cited chunks | Reused (Q1, Q2). **Do not change** their rules. A cited line range is stored as ordinary citations of the chunks it touches, so the judge reads the cited chunks as built. Only sourced and counted sentences are judged (plan P2, P4) |
| Unattended mode | Ends after the shortlist | Goes on into the assessment (B2) |

## Behaviours

One set of components serves the baseline and the options: the first read, the ledger, the
analyst with tools, the writer. Stages are fixed. Inside a stage the model decides, under
guidance in the prompt. No stage has a coded rule for what the model must conclude.

### The baseline

- **BL1. Search.** The plan covers the lead department, the other departments that bear on
  the problem (planning, welfare, education, taxation, transport, local government,
  regulation) and each nation or tier of government with relevant powers. Sources: OpenAlex
  and Overton. Every candidate is screened on title and abstract.
- **BL2. Read everything relevant.** Every document that passes the screen gets a first read
  (D1), from full text where it can be fetched, the abstract where not. No embedding. The
  limit is one constant, set high (start: 400). There is no target keyed on depth.
- **BL3. Measures ledger.** Built from the first-read notes in batches, then merged: one row
  for each measure (§ Terms). The state comes from the newest document that speaks to it. A date is stored
  as a date with what it marks (announced, due to start, started, ended), not as free text. A
  measure that only one document supports stays in.
- **BL4. Five working papers.** Analysts with the tools of B10, on: the problem now and the
  gap to any target; the drivers and their sizes; what is in place, what is already changing
  and who holds the powers (this paper checks and corrects the ledger); how well current
  measures work, the trend and the cost of inaction; what is contested. The first four run
  side by side; the last receives them.
- **BL5. One writer.** One call writes the baseline from the papers: Key findings · The problem
  now · Who is affected · Trend if nothing changes (with what the trend assumes, and for
  each assumption what would show it to be wrong) · Cost of inaction · What drives it · What
  is in place (the measures in force and who holds the powers) · What is already changing ·
  How well current measures are working · What is contested · What is not known. The order
  is the problem and what it costs, then why, then what is being done.
  No "Key assumption" section. No writer-proposed sections. Sentences carry their kind. As
  for every written output of this task (the baseline, a page, the report), each section
  after the first carries a summary of one or two sentences for when it is closed, and the
  writer cites sentence by sentence. The measures in force and the changes under way are
  shown from the stored ledger, in groups; the writer writes no table of its own for them.
- **BL6. Stored structure.** Beside the text the baseline stores the drivers (name,
  evidence, size or "no size found", the measures that act on it), the corrected measures
  ledger and the powers by level. Each measure carries the date of its newest support; a
  start date that the documents do not confirm is stated as not confirmed.
- **BL7. Short form.** Every later scoping step (suggest, longlist, option profile, constrain,
  shortlist) reads a short form made by code: the key findings, the summary of every section,
  the drivers and the measures. No reader cuts the full text. The report reads the whole
  baseline (R1).
- **BL8. The user corrects the list.** While the baseline check-in is open, and only then,
  the user can correct a measure (state, date, where it applies), add one or remove one.
  After the check-in is answered the list is read-only, so no status or page can go stale. A change is stored as the
  user's, shown as such, and used by every later step. The backend code that reads a "Key
  assumption" section is removed.
- **BL10. No depth setting.** The plan for Options scoping has no depth. The Task Agent does
  not ask for one, the plan and its screens do not show one, and every stage runs at the
  standard depth (the longlist keeps its standard target). A stored plan's depth is ignored.
  What rapid and deep versions of the whole capability should be is a later design question
  (owner, 2026-11-30).
- **BL9. Chat keeps the documents.** Chat on a scoping task answers from the baseline's
  documents through the analysts' three tools (notes, word search, read a line range), in
  place of the search over embedded chunks that it uses today (`api/chat_scope.py`). The
  rest of chat does not change.
- **BL11. No embedding anywhere in Options scoping** (owner, 2026-11-30, in the build: "Turn
  off the longlist's embedding too. The idea is to get rid of embeddings altogether in
  future tasks"). No scope of a scoping task writes a vector: the baseline, the longlist,
  the option searches, an added option and the assessment. Chat's word search and line
  read therefore cover every document the task holds, not only the baseline's; a document
  with no first read answers the notes tool with its abstract. Evidence search still embeds.

### The longlist status

- **LS1. Status.** After the longlist is built, one call marks each option against the
  measures ledger: its status for the **home government**, the other parts of the Where in
  which it exists ("also in place in"), and one sentence on what choosing it could still add.
  The model judges the home government from the stored powers: for a devolved matter the
  government of the plan's nation, for a reserved matter the whole Where. The call does not
  mark an option `in_place` from memory alone. `none_found` covers both "not in place" and
  "cannot tell".
- **LS2. On the card.** Every card shows its status and the "what would be new" sentence. An
  option that is fully `in_place` moves to a group "Already in place here". It can still be
  shortlisted.
- **LS3. Into the assessment.** For a shortlisted option that is `in_place_in_part`, the
  assessment covers what would be new, and the page says what exists.

### The run

- **B1. Start.** `POST` on the task starts an assessment run for every shortlisted option
  that has no finished assessment at its current design version. A failed option counts as
  not assessed. The action is refused while another walk runs on the task. At most 10
  options go to assessment (one constant): the action is off while the shortlist holds more
  than 10. To assess another, the user takes one off the shortlist; its assessment is kept
  and stays readable from its card. The shortlist itself has no limit.
- **B2. Unattended.** In unattended mode the shortlist walk is followed by the assessment
  run on the proposed shortlist, recorded as `decided_by: standing_default`. If the proposed
  shortlist holds more than 10, the first 10 in its order are assessed.
- **B3. Options in parallel.** One child walk for each option, with the number that run at
  the same time set by one constant (start: 5, for the whole deployment; set from a
  measurement on staging) below the deployment's walk and connection limits, so
  that one run cannot block other users. A failure of one option does not stop the others. A
  new run of a failed option reuses its stored searches, reads and finished papers. An
  analyst that runs out of tool calls writes its paper from what it has and says so. The plan
  states a timeout for every new step. The parent ends `degraded` when an option fails, and the failed
  option's assessment holds the reason.
- **B4. Progress.** The parent publishes one stage with a count. Each assessment row holds
  its state: `queued`, `searching`, `reading`, `analysing`, `writing`, `assessed`, `failed`.
  An option's page can be read as soon as that option is `assessed`. The report is written
  last.

### One option

- **B5. Plan the searches.** One call reads the option's design, the plan, the longlist's
  findings, the status (LS1) and the baseline's short form. It states the option's mechanism
  in one sentence with the topic taken out, and plans searches in six lanes: `effects`,
  `schemes`, `here`, `delivery`, `against`, `relatives`. The `relatives` lane has two rings:
  near relatives, then analogues from other fields, starting with the Where's own regimes.
  The user does not edit the plan. It is stored.
- **B6. Search, screen, fetch.** The searches run through the option search. The screen
  keeps proposals and position papers, and marks each document as about the option, a
  relative, or neither. Documents the task already holds are reused. Text is fetched and
  parsed in the background, with line numbers, and is not embedded. A document with no usable
  full text stays in as abstract only. The limit on documents held for an option is one
  constant, set high (start: 150).
- **B7. First read.** D1, for every held document.
- **B8. Scheme ledger.** One call groups the documents into schemes (§ Terms), each marked
  as the option or a relative (with its ring), with its documents and whether an evaluation
  or an official appraisal is held. Schemes the documents name but that were not brought in
  are listed apart.
- **B9. Orientation.** Each analyst gets counts, the scheme ledger and a thematic map of the
  documents under the five questions (themes found from the documents, core documents with
  reasons, where kinds of publisher split, what is thin). The catalogue of cards is on
  request by tool.
- **B10. Six working papers.** One analyst for each question, as a tool loop with reasoning
  on: `status` (what the option is and where it stands), `happened` (what happened where it
  or a relative was done, step by step along the chain), `views` (the case against and where
  views differ), `takes` (cost, time, workforce, powers, dependencies, what proved hard),
  then `here` (would it work in the Where; the smallest fair test) and `impact` (the
  potential impact), which receive the first four. The first four run side by side. Tools:
  the notes of a document, a word search inside the held texts, and a read of a line range.
  Guidance in the prompt, not rules: how well tested and how promising are two different
  things; for an option that is little tried, take the chain one step at a time, say which
  step is the leap and why it has not been tried; choose comparators as a senior official
  would (same mechanism, recent, from the Where or a similar state; none is better than a
  weak one). The model may reason beyond the documents and use what it knows, in any paper;
  such a sentence is marked as its own. Each paper ends with how sure it is, what it looked
  for and did not find, and what it read.
- **B11. Chain, claims and balance.** The `happened` paper names the steps of the chain from
  the first change to the final outcome and says which one link is the leap. Side effects
  are not steps of the chain. Every step has a paragraph in "What the evidence shows", and
  the paragraph stores the step it belongs to, so the page never matches them by order. For each step there
  is one claim; each document that bears on it is placed; code computes the
  balance. The balance is shown with the Theory of change plot (the BEAM plot),
  from one shared component. Today that plot is `EvidenceBalance` in
  `frontend/src/views/toc/Documents.tsx`, typed to Theory of change documents; it moves to
  `ui/brand`, typed on a support word and a weight, with no change to what Theory of change
  shows. The analyst's judgement comes first. The balance is a cross-check: the writer sees
  it, and where the two differ the page says why. Claims and placements are stored on the
  assessment in Theory of change's shapes (T3). § Open items O12.
- **B12. One writer.** One call writes the page from the six papers, the scheme ledger and
  the balances: a headline sentence whose verb carries the certainty; a line of ratings in
  plain words (Potential impact · How sure · Tried · In the Where now · Cost · Main
  condition); then Key findings · The option and where it stands · How it is meant to work ·
  Potential impact · Where it has been tried (or "Comparable policies" when the option itself
  has not been brought in anywhere) · What the evidence shows · Where views differ · Would it
  work in the Where · What it would take · What is not known. Key findings are short. Every
  other section takes the space its substance needs. Counts on the page cover the schemes
  the page uses. Each sourced sentence cites its documents, with line ranges where read.
  Sentences carry their kind.
- **B13. Preferences.** For each plan preference the assessment records `met`, `not_met` or
  `cannot_check` with one sentence of reason. It never excludes an option.
- **B14. Stored evidence.** The task keeps, for each assessment, the search plan, the
  documents, the scheme ledger, the papers, the placements and the page. A rewrite of a page
  or the report starts from these and does not search again. A page states its basis.

### The report

- **R1.** After the options, one call on the top model writes the report from the page and
  papers of every shortlisted option that has a finished assessment at its current design
  version (an option that failed is named in the scope line as not assessed) and the whole stored baseline (its full text, the measures ledger
  and the drivers); "Background: current policy" is drawn from the baseline and adds nothing
  to it. It reads as an options paper and stands alone
  for a reader who has not opened the assessments: a scope line (the options compared, the
  variant of each, and how many other longlist options were not assessed) · Key findings ·
  Background: current policy · Options considered (one paragraph for each option, which
  carries the detail the table leaves out) · Comparison of options · Key differences between the options · Cross-cutting issues (the conditions for
  success, barriers and dependencies that several options share) · Trade-offs ·
  Interactions between options · Risks and uncertainties · Next steps · Questions for
  decision makers. There is no "Options not assessed" section.
- **R2.** The comparison is one table with a row for each option, "Current policy continues"
  first, and five columns: Potential impact · Strength of evidence · Cost · Deliverability
  and timescale · Main risk. It is not widened; it must read well with ten options.
  "Strength of evidence" says what kind of evidence there is (an effect measured on the
  final outcome, on an earlier step, schemes not evaluated, an argument from relatives, a
  proposal only) and how sure it leaves us. "Next steps" gives, for each option, what the
  evidence would support considering: full appraisal, a pilot with an evaluation, only in
  some settings, wait for named evidence, or set aside; with its reason. It names no
  preferred option.
- **R3.** No ordering of options, no number that fuses judgements, no sort. Ratings are plain
  words. The report says which option is stronger on each thing that could matter most, and
  names an option that is clearly weaker. It says so when every assessed option acts on the
  same driver.
- **R4.** The report names the options it covers. When the shortlist no longer matches that
  set, the stored report is marked out of date. The next run rewrites it; when every
  shortlisted option is already assessed, a "rewrite the report" action does it without a new
  assessment.
- **R5.** With fewer than two such options there is no report. The Report tab
  points to that option's assessment.

- **R6. Export.** A page, the baseline and the report download as PDF and Markdown through the
  built menu. An export carries the scope line, the basis and the citations, so a reader of
  the file can see what was considered.

### Document reads

- **D1. First read and card.** One call for each document on the cheap model: notes in its
  own words, each with an exact quote and its line numbers, an outline of the text, and a
  card. One card for each document in a task.
- **D2. Stored.** Every first read and every analyst read of a line range is a row of
  `document_read`: the task, the document, what it was read for, what was read, the notes or
  the lines, the model step and its prompt version. Rows are never changed.
- **D3. Use.** Analysts see the cards and notes and can open any line range. The store is
  keyed by the task. Nothing else reads it in this task.

## Theory of change storage

The owner chose on 2026-11-23 that a later theory can start from an option, and ruled on
2026-11-30 how: **the chain is a snapshot on the assessment, and the logic has one
implementation.** A page's text refers to the steps of its chain, so the chain must not
change once the page is written. A theory in the Theory of change capability is edited and
checked again. They are two things with different lives, so the later task copies the
snapshot into a theory when the user starts one. What must not exist twice is the code.

- **T3.** An assessment stores its chain on the assessment row, as data:
  - built as Theory of change's own graph types (`theory_of_change/graph.py`): one box for
    the option and one for each step from the first change to the final outcome, in that
    capability's layers and their order; one link for each step, each a claim; the step
    that is the leap as the critical link; at most two conditions on a link, the two that
    matter most (the rest stay in the `here` paper); one pathway;
  - checked by Theory of change's `check_graph` in its "as drawn" mode, which needs no
    failure pathway;
  - each document that bears on a claim placed with a support word, a quote and a
    relevance, in the fields of a Theory of change evidence row;
  - weighed by `link_verdict`, unchanged. Acceptance check A4 shows its result beside a
    count by scheme. If counting by document misleads (many documents on one scheme), the
    fix is made in the shared rule with the owner's word, not in a second rule.
- **T3b. The hand-off is tested.** A test turns a stored chain into the form that Theory of
  change's import already accepts (`theory_of_change/import_prompt.py`'s response model)
  and into a graph that passes its check. If either capability's shapes drift, this test
  fails.
- **T3c. The page** shows the chain in "How it is meant to work", stacked top to bottom
  with the Theory of change canvas's own box and its mark for the critical link (shared
  components, not copies; the owner accepts changes to Theory of change frontend code for
  this). The page does not colour the connections by verdict.

Not in this task: a theory table, a theory id on Theory of change tables, any migration of
them (the earlier T1, T2, T4, T5). "Design from an option", the Theory of change run that
copies an assessment's chain and develops it, is a later task and decides what it needs.

## Quality

- **Q1. Quotes.** A quote in a note or a placement must be found in the document text by the
  shared `QuoteMatcher`. One that fails is removed with what rests on it, and is counted.
- **Q2. Claims.** Every sourced sentence of a page, the baseline and the report is checked
  by the grounding judge against the **source text**. A claim that fails gets one repair,
  then stays visible and flagged.
- **Q3. Numbers.** Every number in a sourced sentence is looked for, by code, in the cited
  lines. One that is not found is flagged on the sentence.
- **Q4. Sentence kinds.** Every sentence carries its kind. A sourced sentence shows its citation;
  a sentence with no citation is the model's own. No label is written into the prose.
- **Q5. Evaluation set.** A committed set of reference briefings made by people, across
  several policy fields (candidates: research notes 13, 26, 27, 33, 34). For each option:
  the reference's key points and reference list as our answer key, with links. A script
  reports the share of key points stated, the share of references found, and the points we
  add. It records; it does not pass or fail. For the baseline: a reference list of measures
  from government pages for one question (53 rows exist for childhood obesity), and the
  share of them the ledger holds with the right state. Copied text without a clear licence
  stays out of the repository.
- **Q6. Hand check.** At the end of the build the owner reads the baseline, the assessments
  and the report of the live check. Prompt changes that follow are part of the build.
- **Q7. Prompt refinement loops.** Each new prompt goes through a refinement loop in the
  build. The loops use the quality criteria of the [rubric](rubric.md) (§ Quality criteria)
  and the pages of rounds 10 to 12b as examples of good and bad. The design settled the
  shape; the wording is build work.
- **Q8. Timings on staging.** The build measures each step on staging and records medians,
  with stalled calls counted apart. The feasibility runs on a laptop do not set the design.

## Delivery

One task, two stacked pull requests (owner, 2026-11-30). Each passes `make verify` and is
usable without the next.

1. **Reads, baseline, longlist status:** D1 to D3, BL1 to BL10, LS1 to LS3, and the Q items
   they need.
2. **Assessment, page, report:** B1 to B14, R1 to R6, the screens, and T3.

## Scope / Out of scope

- **In:** BL, LS, B, R, D, T and Q above; the new route steps and prompts; alembic
  revisions; the read models and routes; the screens of the design annex; export of a page, the
  baseline and the report as PDF and Markdown through the built download menu; ADR 0051;
  accepted spec changes; `docs/deferred.md`.
- **In, from `docs/deferred.md`:** full text at assessment; direction of effect; the written
  option summary (the page replaces it); "a neutral home for the loop" (this task adds more
  users of the tool loop); the baseline writer's unfilled tool calls (the new chain replaces
  that writer for scoping); the "burden" line and the legal-change line on "What it would
  take" (the `takes` paper covers both from documents); the two entries marked "Planned (options
  scoping assessment)" under Work to do (the breach line; the live test of the reasoned-guess
  path, which A5 covers with a plan that has a preference).
- **Left on purpose:** a second search by the analysts after they have read (round 6 did not
  show its value; a paper lists what it looked for and did not find); shortlist recall as an
  eval measure (the report gives no "best" option); "what makes a setting comparable" (the
  `here` paper reasons about it in words); "Search further" at the baseline gate (the
  baseline now reads everything relevant); the longlist under-supplies novel ideas (the deferred
  "assess an option I describe" entry is the first answer to it).
- **Out, the synthesis refinement task:** search of official sites for current policy (the
  reason recent start dates stay "not confirmed"); stronger claim checks (code checks, a
  second model family, sampling by people); a check of the model's own sentences for facts
  stated without a source (the judge is built to check a claim against a cited source, so
  this is a new kind of check; until then such a sentence is not checked, a known gap); better full-text fetching (about 40% of held
  documents are full text today); one read store for Evidence search too.
- **Out, later tasks:** a new run of an option already assessed; "Assess all kept options";
  a full Evidence search for one option; the sense-check branch; "Design from an option" (a
  Theory of change run that copies an assessment's chain and develops it) and
  theories for a package of options; Word export; user testing with policy colleagues;
  removal of `VITE_OPTIONS_SCOPING`; chat over the document reads beyond BL9 (a chat
  refinement task follows the move away from embeddings); reads shared
  between tasks; scaling of the run limit.
- **Out, must not change:** Evidence search chains and outputs; the longlist and shortlist
  builds, except LS1 to LS3, BL10 (the longlist always uses its standard target) and what the design annex names on the card; the rules of the
  grounding judge and the quote matcher; `link_verdict` and its thresholds.

## Constraints & approval gates

Approval is this contract's sign-off, and the plan's for column detail.

- **Schema.** No change to Theory of change tables. `option_assessment`: one row for
  each option, design version and generation, with state, failure reason, plan version,
  walk, search plan, scheme ledger, the chain, preference checks, basis counts and the
  page's artefact. `scoping_paper` holds the working papers
  of the baseline and of the options. `scoping_report`. `document_read` and the card on the task's document row. The baseline's
  drivers, measures (with the user's corrections) and powers. The option's status. Exact
  columns are fixed in the plan.
- **Runtime egress.** More queries to OpenAlex and Overton, more full-text fetches from the
  addresses those sources give, and more model calls on the `bedrock` route. No new
  destination.
- **Public interface.** Eight new routes under the task: read the baseline's measures,
  drivers and powers; add, change and remove a measure; start assessment; read an option's
  assessment; read the report; rewrite the report. The option summary gains the status and
  the assessment's state. `make openapi-sync` regenerates the client.
- **Dependencies, CI, production config, auth:** no change.
- **No compatibility code.** Options scoping is not in production. A baseline stored in the
  old shape is not converted.
- **Document text is data.** Text from a document is never filled into a template as
  template text (a document that held `{{...}}` stopped a feasibility run).

## Public / private boundary

Public: code, prompts, the evaluation answer keys with links, ADR, this contract. Private
(gitignored): `research/`, fetched document text, copied briefing text, traces, the live
check's raw outputs.

## Design annex

[design-annex.md](design-annex.md) version 6 (mock v5:
https://claude.ai/artifact/2BMs5jkRcvC1X3t4T5UPGX, private). This contract pins behaviours,
states, interfaces and measured outcomes; looks live in the annex, so a change of looks is
an annex edit. The surfaces: the baseline with its grouped measures and their correction;
the status on longlist cards; the Assess action and the progress card; the assessment page
with the stacked chain; the report. The mock is direction, not finish: the owner expects
more refinement in the build's polish passes (agent and owner, at build end and review
end). Shared with Theory of change, as one component each and not as copies: the box, the
layer names, the mark for the critical link, and the evidence plot.

Not yet seen on real output, so first shown in the build: section summaries on the baseline
and the pages; "What this trend assumes"; flagged claims; preference results; "also in
place in" on longlist cards; a sentence beside every step of the chain.

## Model route

All on the `bedrock` route, through `core/openai_client.py`. One route step for each call
site. Starting values; the build may change a tier or an effort with a measured reason.

| Step | Tier | Effort | Prompt starts from |
|---|---|---|---|
| Baseline search plan (BL1) | standard | medium | `prompts-v8.md` 1, `prompts-v11.md` change 7 |
| Screen, classify | as built | as built | unchanged |
| First read (D1) | fast | low | `prompts-v9.md` 1 |
| Measures ledger, part and merge (BL3) | standard | medium | `prompts-v12b.md` 1, 2 |
| Baseline analysts (BL4) | standard | high, with tools | `prompts-v12b.md` 3 |
| Baseline writer (BL5) | frontier | medium | `prompts-v12b.md` 4 |
| Longlist status (LS1) | standard | medium | the round 11 in-place prompt |
| Option search plan (B5) | standard | low | `prompts-v10.md` 1, `prompts-v11.md` change 1 |
| Option screen (B6) | fast | low | `prompts-v10.md` 2 |
| Scheme ledger (B8) | standard | medium | `prompts-v10.md` 3 |
| Map (B9) | standard | medium | `prompts-v9.md` 3 |
| Option analysts (B10) | standard | high, with tools | `prompts-v10.md` 4, `prompts-v11.md` change 3, `prompts-v12.md` changes 2, 3 |
| Placement (B11) | standard | low | new; a second prompt beside the Theory of change judge |
| Page writer (B12) | standard | medium | `prompts-v10.md` 5, `prompts-v11.md` changes 4, 6, `prompts-v12.md` changes 1, 4 |
| Preferences (B13) | standard | low | new |
| Report (R1) | frontier | medium | `prompts-v13b.md` |
| Grounding judge (Q2) | as built | as built | unchanged |

All prompts are written by the lead and hash-pinned. The files are in
`research/feasibility/`.

## Disciplines binding this slice

- **Model reasoning under guidance, not coded rules,** for every judgement. Code computes
  only counts, the balance and the checks.
- **Flag, do not drop** (Q1 to Q3): counted and visible.
- **Honest absence:** "not tested", "not known", "not confirmed" and "abstract only" are
  stated, each with its basis. "Not tested" is never written as "does not work".
- **One home:** one first read, one ledger pattern, one analyst loop and one writer pattern
  for the baseline and the options; no second claim store, quote check or balance rule.
- **Limits are permissive:** caps on documents and tool calls are constants in one place,
  set high (the analysts of round 12b ran out at 80 tool calls), and tuned after the build.
- A new step adds no retry of its own. Model output is scrubbed of NUL before storage.

## Measured in the feasibility rounds, not limits

On a laptop, with short pages: a baseline of 80 documents, two options and the report cost
2.55 to 3.45 US dollars for each of five questions. The rebuilt baseline of 297 documents
cost 1.97 US dollars. In-depth papers add about 0.60 US dollars for each option. A scoping
task with five options is therefore likely to cost about 10 to 13 US dollars, against the
3 US dollars that revision 1.2 aimed for (§ Open items O11). Step times on the laptop ran
from 7 to 51 minutes for one option, with many stalled calls; the build measures on staging
(Q8). The first reads are the peak of model calls: several hundred cheap calls for a
baseline or a run of five options if nothing limits them. The plan sets the limit on calls
at the same time, and the build records the peak; the scaling task needs this figure.

## Feasibility rounds

Thirteen rounds, about 41.70 US dollars. Models judged models; no person has checked the
pages. The files are under `research/feasibility/`.

| Round | What it showed | Effect on this contract |
|---|---|---|
| 1 to 6 | Fixed extraction lost findings; three analysis jobs worked but were slow | Revision 1.2 |
| 8b | The longlist card's "what it could take" was wrong in two lines once documents were read | The `takes` paper |
| 9 | A cheap first read with quotes and line numbers found 20 of 272 figure mentions against 24 for a strong deep read, at a tenth of the cost; analysts with tools produced line-cited papers | D1, B10; no deep reads |
| 10 | Two untried options assessed fairly; most English secondary schools already had the "new" rule | B10 guidance; LS1 |
| 11 | Five fields, ten options, one method; potential impact was "small" or "cannot be judged" on nine of ten; the same option gave different documents on two runs | The `impact` paper; Q7 criteria |
| 11, status check | One call marks 25 options: 2 in place, 12 in part; "not in place" and "cannot tell" swap between runs | LS1 to LS3 |
| 12 | Pages of 2,700 to 3,600 words with cases told properly; a poor comparator left the cases but stayed in a count; the Where's own regulators were never searched | B5, B12 |
| 13, 13b | A report of about 2,800 words as an options paper, with a paragraph for each option, a five-column table, cross-cutting issues and a next step for each option that differs with the evidence; one top-model call of about 80 seconds and 0.15 US dollars | R1, R2 |
| 12b | Baseline from 297 documents: 49 measures, 91 documents cited, against 10 cited by the product's stored baseline; the ledger merge barely merged; recent start dates not confirmed | BL1 to BL6; Out of scope |

## Stop conditions

Halt and escalate when: a Theory of change test must change what it asserts; a Theory of change rule or table must change for the assessment to fit; a gate above is
hit in a way this contract does not name; scope would grow past this contract.

## Acceptance checks

- **A1.** `make verify` green.
- **A2. Deterministic tests:** B1 (which options run; refusal; the limit of 10), B3 (one failure), B4
  (states), R4 (out of date; rewrite), R5 (one option, no report), BL7 (the short form), BL8 (a correction is stored and used),
  LS1 (a status stored for each option), LS2 (grouping), B2 (the unattended cap), B13, B14 (a rewrite makes no search), Q2 (one repair, then flagged), T3 and T3b (a stored chain passes the Theory of change graph check as drawn, has one critical link, and loads as that capability's import form), Q1,
  Q3, the read models.
- **A3. Theory of change does not change:** its tests pass with no assertion changed after
  the shared components move (the box, the layer names, the critical mark); no migration
  touches its tables.
- **A3b. The longlist on the new baseline:** on one fixed question, the longlist built from
  the old baseline text and from the new short form are compared (options found, lost and
  gained) and the difference is recorded.
- **A3c. Size of the report call:** one report call with ten options' pages and papers,
  before the build depends on it; input size, time and cost recorded.
- **A4. Early check of the balance (O12),** before the screens are built: placements and
  balances for every step of the options of round 11, set beside the analysts' judgements
  and brought to the owner, who decides whether the plot is shown on the page.
- **A5. Live check on staging:** one new scoping task from the plan to the report, with four
  shortlisted options of which one has not been tried anywhere; then one option added and
  "Assess" again (only the new option runs; the report is rewritten). Times and cost
  recorded for each step.
- **A6. Evaluation set (Q5)** run on the live check and recorded.
- **A7. Owner's hand check (Q6).**

## Verification evidence expected

Command results; the A4 comparison; the live check's task id, times, cost and counts
(documents found, read in full, abstract only; measures by state; quotes removed; sentences
flagged; sentences by kind); the A3 comparison; the A6 table; the refinement-loop records
(Q7); the owner's notes from A7; the migration run on a copy of staging data; known gaps.

## Spec changes for the owner

The owner accepted SC1 to SC17 on 2026-11-30, and the follow-on corrections in other specs that the spec log lists (SC14: "focus on a standard search for now"; a rapid or deep setting for the baseline and the assessment is a later question). They are applied to the specs in this task's
design commit, each with a line in the spec bundle's `log.md`.

| # | Spec | Change |
|---|---|---|
| SC1 | capability § Output structure; components § 9 to 11 | The assessment is the page of B12 on the option card. It replaces the verdict strip, the "At a glance" profile and its section list. |
| SC2 | capability, trust ("how sure") | "How sure" is the analyst's judgement in words. The computed balance for each outcome is a cross-check shown beside it. Units counted are schemes, not documents. |
| SC3 | trust § The transferability cell | No verdict word derived from rows, no ceiling rule. Conditions with their state in the Where, and a summary in words. The model's general knowledge is allowed in any section when the sentence is marked (today: "never inferred"). |
| SC4 | capability § Depths; components § 9, § 10 | Reading is a first read of every held document, then analysts with tools. No `select` read set, no light extraction, no embedding at assessment. |
| SC5 | capability § Output structure; trust § The effect cell | The comparison is in the report only, as R1 to R3, with "current policy continues" as its first row. No table on the Shortlist view, no sorts. A clearly weaker option is named. |
| SC6 | trust § The effect cell | Impact is the "Potential impact" block of B12: a reasoned judgement with its assumptions. A figure that others modelled is reported and marked. |
| SC7 | capability, trust (depth label) | The "scoping pass" label on assessed content is replaced by the page's basis. |
| SC8 | capability § Pipeline | A full Evidence search for one option, and the sense-check branch, are marked deferred. |
| SC9 | 055 changes 1 to 9, 4b, 4c | Accept 1 to 7, 4b, 4c and 9 as written in the 055 contract. Drop 8: unattended runs go on into the assessment (B2). |
| SC10 | capability § Baseline; components § 11; plan-as-object § Thoroughness | The baseline is BL1 to BL8: every relevant document read; the sections of BL5; no "Key assumption" section and no writer-proposed sections; stored drivers, measures and powers; one shape at both depths. |
| SC11 | capability § Longlist; components § 6, § 6a | Each longlist option carries a status against the measures ledger and "what would be new" (LS1 to LS3). |
| SC14 | capability § Depths; capability ("Assess these N" time estimate) | Depth no longer sets the documents read for an option (one constant, B6). The Assess action shows no time estimate. |
| SC15 | system `provenance-grounding.md` | In the outputs of options scoping, a sentence with no citation is the model's own reasoning; the absence of a citation is its label and no other label is shown. |
| SC16 | capability § Depths; components § 1; plan-as-object § Thoroughness | Options scoping has no depth setting for now and runs at the standard one. The plan does not ask. |
| SC17 | capability § Output structure, § Pipeline; components (export) | The specs state the report's sections, its out-of-date mark and rewrite, no report below two assessed options, the limit of ten options with a failure isolated, chat on the baseline through the analysts' tools, and export as PDF and Markdown. |
| SC12 | components § 9 | The option search is planned in six lanes, with relatives in two rings (B5). |
| SC13 | capability § Output structure (ruling 19) | The report no longer lists the kept options that were not assessed; a scope line gives their number. |

The Theory of change spec is not edited. ADR 0051 records the method and T3.

## Open items for the owner

None open.

Settled on 2026-11-30:

| # | Question | Owner's answer |
|---|---|---|
| O7 | Document reads (D1 to D3): stored, used by the analysts only in this task? | Yes. |
| O9 | The "already in place" status: by nation, or for the user's own government? | For the home government, with the other nations on a separate "also in place in" line (LS1). |
| O10 | Rapid depth: does the baseline read fewer documents? | No. One shape at both depths. |
| O11 | Cost: about 10 to 13 US dollars for a task with five options, against the earlier aim of 3. | Accepted for staging. The build reports the cost of each step so that the owner can cut. |
| O12 | The evidence-balance plot has not been run in the new shape. | The placements are stored in any case (T3). Whether the plot is shown on the page is decided by the owner after A4, which sets the plot beside the analyst's words for every step of the round 11 options. |
| O13 | "What it would take" prose. | A paragraph for each of cost, time, workforce, powers, dependencies and coordination, as in round 12. |
| O14 | BL8: who corrects the measures. | The user of the task, at the baseline check-in. |
| O16 | The model's own sentences carry no label and no check, against the provenance spec (finding 1). | The absence of a citation is the label (SC15). No check of those sentences in this task: it goes to the synthesis refinement task (§ Scope). |
| O17 | The Theory of change storage and the size of the slice (findings 2, 6, 10, 11). | Stacked pull requests under this one task (§ Delivery); see O21. |
| O18 | Chat at the baseline check-in (finding 4). | Chat gets the analysts' three tools over the baseline's documents (BL9). A chat refinement task comes later. |
| O20 | Rapid and standard depth. | Removed from Options scoping in this task (BL10, SC16). Everything runs as standard. A cohesive rapid or deep version is designed after the capability is complete. |
| O21 | The Theory of change storage. | A snapshot on the assessment, built, checked and weighed with Theory of change's own code, with a test of the hand-off (T3, T3b). No second implementation of the logic. The Theory of change tables are not changed. Two pull requests. |
| O19 | The wait before the first check-in (finding 13). | Accepted. The plan step's words stay; the owner may refine time and cost afterwards. The build measures it (Q8). |

Settled earlier: O1 to O6 as recorded in revision 1.2; O8, general knowledge is allowed
anywhere and such a sentence carries no citation; the section name is "Potential impact"; one
writer for each page; no "Key assumption" section; at most 10 options go to assessment and
stored assessments are not capped; "assess an option I describe" is a follow-up task, recorded
in `docs/deferred.md`; the assessment stores the chain as an early theory of change and the
page draws it (T3).

## Adversarial review (contract stage, 2026-11-30)

A fresh Claude reader on the lead's model (Codex was not available). The raw record is in
`research/adversarial-review-contract.md` (gitignored). Fourteen findings.

| # | Finding | Disposition |
|---|---|---|
| 1 | An `own` sentence has no visible label and no check, against `provenance-grounding.md` ("honest only because visibly labelled"; no safe harbour for facts) | Owner: SC15 accepted; the check is put off to synthesis refinement (O16) |
| 2 | The wider T3 does not fit Theory of change's rules: layer order and the required failure pathway; conditions belong on the link, not the supporting band; the balance counts documents, not schemes; placements need relevance and appraisal scores; one theory for each option against one assessment for each design version | Owner: § Delivery, pull request 3 (O17) |
| 3 | Baseline readers under-listed; "do not change" contradicted BL7; no check of the longlist on the new input; storage shape and deletions unstated | Folded in: § What exists, BL7, A3b |
| 4 | Chat at the baseline check-in reads chunk embeddings; with no embedding it loses the documents | Owner: BL9 (O18) |
| 5 | The grounding judge reads chunks; line ranges have no stored form | Folded in: § What exists; the plan names the stored form |
| 6 | Several slices in one PR; the stored theory has no reader in this task | Owner: two stacked pull requests; the chain is a snapshot on the assessment (O17, O21) |
| 7 | Runtime at the limit: walk and connection limits, timeouts, resume, tool calls running out, the report call at ten options, unattended spend | Folded in: B2, B3, A3c. Cost at ten options: about 20 to 25 US dollars, by the same arithmetic as O11 |
| 8 | A correction after the check-in leaves statuses and pages stale | Folded in: BL8 (edits only while the check-in is open) |
| 9 | Rubric gaps; export without a behaviour; rows not testable as written | Folded in: R6, A2, A3, rubric |
| 10, 11 | More than one theory in a task: codes, events, keys, derived tables; a theory for a new task; the downgrade remedy | With finding 2, in the Theory of change part |
| 12 | Which options the report covers; an unattended shortlist above ten | Folded in: R1, R5, B2 |
| 13 | The baseline before the first check-in takes longer than the "few minutes" the plan step promises | Owner: accepted, words unchanged (O19) |
| 14 | Spec points outside SC1 to SC13; two deferred entries | Folded in: SC14; § Scope |

## Evidence

In `research/` (gitignored): notes 00 to 41 and `SYNTHESIS.md`; `fresh-take/` (an
independent design and the owner's two sets of answers); `feasibility/` (the prompts and
results of rounds 1 to 13b, the pages of rounds 10 to 13b, `reference-uk-measures.md`);
`contract-rev-1.2.md`; `mock/` (mock versions 2 to 5 and their screenshots).

## Risk tier & review focus

**Tier 4:** new schema, more runtime egress, a
rebuilt baseline that the longlist and shortlist read, new prompts. Human-approved plan,
ADR, rollback plan, contract-stage and plan-stage adversarial reviews, security lane, human
deep review.

Focus: Theory of change unchanged; the longlist and shortlist still work on the new
baseline; provenance (Q1 to Q4); no fused number or order; scope; a parallel implementation
of something that exists.
