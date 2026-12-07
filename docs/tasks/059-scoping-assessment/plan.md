# Plan: 059-scoping-assessment

Behaviour ids (BL, LS, B, R, D, T, Q), acceptance checks (A1 to A7), spec changes (SC) and
every term are defined in [contract.md](contract.md), revision 3.4. This plan cites them and
adds nothing to scope. It was written against the as-built code at `1c0d18f3` (dev) as mapped
on 2026-11-30, not against the contract's own claims. Where a phase names a file, the
executor checks it again before editing.

> **Status:** drafted 2026-11-30 · lead. **Plan-stage adversarial review ran 2026-11-30**
> (a fresh Claude reader on the lead's model; Codex was not available): 11 findings, verdict
> "material change needed". The lead checked the code claims of findings 1 to 5; they hold.
> All are folded in (§ Plan-review folds). **Plan
> approved (before implementation): 2026-11-30 · owner ("approve the plan and C1 to C5,
> start at 5").** ADR [0051](../../adr/0051-options-scoping-assessment-reads-without-embedding.md)
> written the same day. Design phase closed. The build runs in one fresh conversation with
> `task-cycle-build` for both pull requests (one orchestrator, so the shared seams stay
> cohesive); each review runs in its own fresh conversation.

The task is two stacked pull requests (contract § Delivery): (1) reads, baseline, longlist
status; (2) assessment, page, report. An option's chain is a snapshot on its assessment,
built with Theory of change's own code. No Theory of change table is changed.

**Executor marks.** `deep-reasoner` is the default doer. Every prompt, every judge rubric
and every eval criterion is `lead`. Frontend work is `frontend-designer`. Throwaway scripts
and measured runs are `builder`. No phase is marked `codex`. Every delegate brief says: run
the phase's gate yourself; the final message is the report, with the gate's tail.

**Verify gates.** Full `make verify` at: Phase 0 (build-open baseline), Phase 1 and Phase 7
(schema), Phase 3 (the baseline chain and the deletion of the old path, which touches
Evidence search files), Phase 2 (shared acquire and ingest code), Phase 4 (the readers and
routes), Phase 8 (the walks and the runner), Phases 9 and 11 (new steps in the harness), the
and the exit of each pull request. The
other phases close on `make verify-fast` · `make prompt-guard` · `make drift-check`, and
`make frontend-verify-fast` for frontend phases. One green commit for each phase, and one
for each loop round that changes a prompt. Parallel delegates use one test database each.

## Decisions fixed here (lead seam design)

Each is a seam: the brief builds it and does not redesign it.

**P1. Stored text is the chunk rows. Line numbers are computed.** No whole-document text is
stored today, and fetched bytes are not kept. This plan adds no new parse profile and
fetches nothing again. One pure function, `numbered_lines(chunks)`, joins a document's
chunks in sequence order and numbers the lines. A second, `chunks_for_range(...)`, gives the
chunk ids that a line range touches. A constant `LINE_POLICY` names the rule and is stored
on every read, so a later change of the rule cannot silently move a citation. New module:
`options_scoping/reads/lines.py`. The function reads the full-text chunk set when the
document's full text was ingested, and the envelope (abstract) chunk when not. If fact F1
shows that text is lost in the join (a heading kept only in a chunk's locator), the
function adds that text as its own line.

**P2. A citation is stored as built.** A sourced sentence cites a document and a line range.
Code maps the range to its chunks and stores ordinary `citation` rows (chunk id and quote),
with the line range in the annotation's payload. A quote that crosses a chunk boundary is
stored as one citation row for each chunk, each with its part of the quote. The number
check (Q3) reads the cited line range, not the whole chunk. So `citation.chunk_id` stays not null, the
grounding judge receives the cited chunks' frozen text exactly as today, and the source
panel in the frontend works without change. This replaces the contract's "a parse profile
or a derived table" (§ Changes to the contract, C1).

**P3. A written output is an artefact with blocks, as built.** The baseline, a page and the
report are each one `artefact` with `block` rows. A `sourced` or `counted` sentence becomes
a span with a `citation` annotation. An `own` sentence becomes a span with the existing
`reasoning` annotation, which the renderer already shows as plain text. So the sentence kind
is stored on every sentence (Q4) with no new annotation type, and the built renderer,
summaries-when-closed, Markdown export and print all apply. The section list (headings,
summaries, block ids) is stored:
- for the baseline, in a `synthesis_result` row, as today, so the check-in and
  `GET /tasks/{id}/artefact` keep their anchor;
- for a page, on its `option_assessment` row; for the report, on its `scoping_report` row.
  Pages and the report write no `synthesis_result`, so they cannot displace the baseline in
  any "latest for the task" read.
The read-model code that turns section specs and blocks into the artefact shape is used by
all three. Section summaries from the writer pass the built summary judge before they are
marked verified.

**P4. One writer pattern** (`options_scoping/reads/write.py`), used three times: call the
writer; validate the reply; store by P3; run the quote matcher on every quote (Q1); run the
number check by code (Q3); run the grounding judge for each section (Q2); make one repair
call for failed sentences; judge those again; store flags. **Only `sourced` and `counted`
sentences go to the judge.** The judge's rule for reasoning claims fails any that states a
fact, and the contract lets the model's own sentences state what it knows and leaves them
unchecked in this task (O16); so `own` sentences are stored but not sent, and the judge's
list of uncited assertions is not stored as flags. The judge's rules do not change. The
repair is its own route step and prompt. No retry is added beyond what the runner and the client already do.

**P5. One analyst pattern** (`options_scoping/reads/analyst.py`), over the generic
`run_tool_loop`. Three tools, plain callables: `document_notes(document)`,
`search_text(words)` (a word search in the chunks of the documents the walk holds, in SQL,
answered as line numbers with the lines around each hit) and `read_lines(document, from,
to)`. Each `read_lines` call stores a `document_read` row (D2). One constant
`ANALYST_TOOL_CALLS` (start: 120). When it is reached, one last turn without tools asks for
the paper from what was read, and the paper says so (B3).

**P6. No embedding in these chains.** Passing no embedder does not turn embedding off:
both stages then fall back to a stub whose vectors are stored as if real, and full-text
chunks are shared between tasks, so another task's search would read stub vectors. So:
- acquire and full-text ingest each gain an explicit switch, set from the scope, that
  writes no vector at all;
- acquire's pass over "chunks waiting for a vector" today covers the whole task; it is
  limited to the calling scope's own documents, so the longlist's acquire does not embed
  the baseline's texts. For a task with one scope this is the same as today;
- a later Evidence search that meets a stored document without vectors embeds it then.
**Changed in the build (owner, 2026-11-30; contract BL11):** every scope of a scoping task
has the switch on, the longlist and option searches included, so acquire's pass does not
run on a scoping task and needs no narrowing. Chat's tools (P15) cover every document the
task holds.
Tests: a baseline and an assessment write no embedding row; an Evidence search over a
document first stored by a baseline gets real vectors; Evidence search tests pass with no
assertion changed.

**P7. The baseline chain.** `BASELINE_CHAIN` in `runtime/scoping_plan.py`:
`baseline_search_plan` → `acquire` → `screen_abstract` → `classify` → `appraise` →
`ingest_full_text` → `first_read` → `measures_ledger` → `baseline_analysts` →
`baseline_write`. The search plan's queries, one group for each department and tier, are
stored on the scope and are run by the built search runner in place of generated queries;
the search directive gains one field for planned queries, used only by these scopes.
The check-in's pause point moves from `synthesise` to `baseline_write`. Constants in one
place: `BASELINE_READ_LIMIT = 400` (documents that passed the screen, best screen result
first), `FIRST_READ_WIDTH`, and a process-wide `READ_SLOTS` semaphore like the built
`CLASSIFY_SLOTS`, so that several walks share one limit on first-read calls. `compile_intent`
moves out of `baseline_prompt.py` into the new baseline package before that file is deleted.

**P8. Deleting the old baseline path** removes `baseline_prompt.py`, the baseline branches
of `synthesise.py`, the import in `section_prompt.py`, `TEMPLATE_KEYS`' baseline entry, the
baseline directive in `scoping_plan.py`, `key_assumption` in `baseline_gate.py` and
`check_ins_read.py`, and the frontend parse and fixtures. Two Evidence search files change
by deletion only. `section_prompt.py` is hash-pinned, so it is re-pinned with the diff
recorded; its prompt text does not change. Evidence search tests pass with no assertion
changed.

**P9. The short form** (`baseline_short_form(conn, task_id)`, BL7) is built by code from the
baseline's key findings, section summaries, stored drivers and stored measures. It replaces
`baseline_sections` and `render_baseline_blocks` at the five readers. The two cut constants
(12,000 and 20,000 characters) are deleted. The five prompt modules are re-pinned because
their input changes; their instructions do not.

**P10. Schema, revision 1 (pull request 1).**
- `document_read`: id, `task_id`, `task_source_snapshot_id`, `purpose` (`first_read`,
  `analyst`, `chat`), `step`, `prompt_version`, `line_policy`, `line_from`, `line_to`,
  `content` JSONB (the notes with quotes and lines, and the outline; or nothing for a line
  read), `capability_run_id`, `created_at`. Insert only.
- `task_source_snapshot.card` (text).
- `scoping_paper`: id, `task_id`, `capability_run_id`, `option_assessment_id` (null for a
  baseline paper), `kind`, `content`, `meta` JSONB (how sure, looked for and not found,
  what was read, whether tool calls ran out). One table for the baseline's five papers and
  an option's six.
- `baseline_measure`: id, `task_id`, `capability_run_id`, name, what it does, responsible
  body, applies in, tier, `state`, `events` JSONB (each a date and what it marks),
  `newest_support` (date), `sources` JSONB, `origin` (`model`, `user`), `removed`,
  `changed_from` JSONB (the value before the user's change).
- `baseline_driver` and `baseline_power`: one row for each driver and for each power.
- `option`: `status` (the five values, checked), `status_also_in` JSONB, `would_be_new`.
  Null means not yet marked.

**P11. Schema, revision 2 (pull request 2).**
- `option_assessment`: id, `task_id`, `option_id`, `design_version`, `generation`, `state`
  (the seven values of B4), `failure_reason`, `plan_version`, `capability_run_id`,
  `evidence_scope_id`, `search_plan` JSONB, `scheme_ledger` JSONB, `map` JSONB, `chain`
  JSONB (P14), `preference_checks` JSONB, `basis` JSONB, `headline`, `ratings` JSONB,
  `artefact_id`, `sections` JSONB, timestamps. Unique on option, design version and
  generation.
- `scoping_report`: id, `task_id`, `generation`, `covers` JSONB (option, design version,
  assessment), `scope_line`, `comparison` JSONB (R2: one row for each option, five cells),
  `artefact_id`, `sections` JSONB, `capability_run_id`, `created_at`.
- `ck_scope_purpose` gains `assessment`.

**P12. The walks.** "Assess" opens one parent walk on a scope of purpose `assessment`. Its
chain is `assess_options` (start one child walk for each option, wait for all) then
`scoping_report`. The child's chain: `option_search_plan` → `acquire` (the six lanes run
inside the child as planned queries, the seam of P7; they are not further child walks) →
`option_screen` → `ingest_full_text` → `first_read` → `scheme_ledger` →
`option_map` → `option_analysts` → `option_claims` → `page_write` → `option_preferences`.
- Children run on their own process-wide pool, apart from the walk workers and from the
  longlist's option-search pool (a walk that waits for children in its own pool can wait
  for ever). Its width is `ASSESS_WIDTH` (start: 5, for the whole process, so two runs
  share it). The value is set from a measurement on staging (peak database connections
  against the pool, and the provider's rate limits), not from a laptop run; a laptop run
  checks only that the code is correct. `OPTION_DOCUMENT_LIMIT = 150` (B6).
- The parent waits `ceil(options / ASSESS_WIDTH) × 5400` seconds. A child still running
  then is marked interrupted and its assessment `failed` with that reason.
- A child that fails sets its assessment to `failed` with the reason; the others go on; the
  parent ends `degraded` (B3).
- **Rerun without repeated work:** a rerun makes a new `option_assessment` row (the next
  generation). Every child step first looks for stored output for the same option and
  design version in any generation: the search plan, the documents the task holds, a first
  read for each document, a paper of each kind. It makes only what is missing.
- The start route refuses when the built fence finds another running parentless walk on the
  task, and when the shortlist holds more than `ASSESS_LIMIT = 10`.
- Progress is the built `tick` with a count, and each row's `state`. No new event type.
- Unattended mode: when the longlist walk of an unattended task ends, a steering event
  with `decided_by: standing_default` is recorded and `open_assessment_walk` (the function
  the start route uses) submits the assessment as a new walk through the capacity gate. It
  does not run on the worker that ran the longlist, so an unattended task holds a worker
  for one walk at a time. It takes the first ten of the proposed shortlist (B2).
- Timeouts for each new step are in `model_routes.toml` (`timeout_s`), set from the
  feasibility times with the stalls left out; the writer steps start at 1,500 seconds.

**P12b. Built so that a queue can take it later.** This task adds no queue and no
infrastructure. Model calls wait on the provider and use almost no processor time, so they
stay as threads in the process under one shared limit (`READ_SLOTS`); a function service
would add nothing for them. What a queue could add later is a run that survives a restart of
the server. Two rules keep that move cheap: every step writes its output to rows and starts
by reading what is stored; no step keeps progress only in the process.

**P12c. No depth (BL10).** `depth` leaves `ScopingPlan`, the draft and patch models, the
readiness rule, the plan-change summary, the baseline check-in bundle and the Task Agent's
parts and prompt (the "Depth" section and the two option ids go). The two target tables
become one constant each; the longlist's is its standard value, 50. A stored plan that
still holds a depth loads and the value is ignored; nothing is converted. The frontend
drops the depth row from the plan document, the plan card and `planVocabulary.ts`. Evidence
search's own depth is not touched.

**P13. The longlist status** is a new non-spine step `longlist_status` in `LONGLIST_CHAIN`,
after `longlist`. It marks every option that has no status. The built "add an option" verb
calls the same function for its one option.

**P14. The chain (T3, T3b).** The `option_claims` step builds the chain as Theory of
change's own types (`Graph`, `Box`, `Link`, `Pathway` in `theory_of_change/graph.py`) and
runs `check_graph` in its "as drawn" mode; one repair call fixes a chain that fails. The
analyst's prompt names that capability's layers and their order. Placements carry the
fields of a Theory of change evidence row (support, quote, relevance); the balance is
`link_verdict`, imported and unchanged, by document, with each document's stored appraisal.
The graph and its placements are then stored as JSON in `option_assessment.chain`, by one
pair of functions (`chain_to_json`, `chain_from_json`) that live in the Theory of change
package beside the types, so the shape has one owner. One test turns a stored chain into
the import response model of `theory_of_change/import_prompt.py` and into a graph that
passes the check (T3b). No module of Options scoping defines a box, a link, a layer or a
verdict of its own.

**P15. Chat (BL9).** Chat on a scoping task gains the three tools of P5 over the baseline's
documents, before and after a longlist exists. They are plain reads of the task's own rows.
Its other readers stay. The citation check accepts the chunk ids those tools returned, and
the chat prompt names the tools. This is needed, not optional: today chat reaches the
baseline's documents through their vectors, and P6 removes those.

**P16. Routes** (all under `/api/v1/tasks/{task_id}`):
- `GET /baseline`: measures, drivers and powers. `POST /baseline/measures`,
  `PATCH /baseline/measures/{id}`, `DELETE /baseline/measures/{id}`: refused unless the
  baseline check-in is open (BL8).
- `POST /assessments`: start (B1). `GET /options/{option_id}/assessment`: the page, its
  chain, ratings, basis and state. `GET /report`. `POST /report/rewrite` (R4).
- `OptionSummaryOut` gains the status fields and a small `assessment` object (state,
  failure reason, whether it matches the current design version), so lists and the progress
  card need no extra route.
The contract names five routes; this is eight (C2).

**P17. Frontend seams.**
- The baseline stays on `ArtefactReport`. With P3 it gains Key findings and summaries with
  no renderer change. The "no Key findings" baseline test and the fixture change.
- One new grouped-rows component serves "Measures in force" and "What is already changing";
  it reuses `GroupName`, `GroupCount`, `iconButtonClass` and `PencilIcon`.
- A flagged sentence gets a visible inline mark (today the flag shows only in the tooltip
  and the sheet). The mark's words and tone live in `ui/brand/evidence.ts`.
- The assessment page is part of `OptionCard`, built from `ReportPage`, `SectionDisclosure`
  and the exported prose renderer.
- Shared with Theory of change, one component each in `ui/brand`: the box (a plain
  component; the canvas node wraps it), the layer names, the critical mark. The evidence
  plot moves there only if the owner says, after A4, that the page shows it. The DESIGN.md
  "Defined once" table gains these rows.
- The Report tab is enabled in `RESULT_VIEWS`. The comparison table is drawn from
  `scoping_report.comparison`, not from prose.
- Export: a Markdown builder for the page and for the report (scope line, basis, table,
  citations), and print rules for both.

## Changes to the contract that this plan asks for

The owner accepted all five on 2026-11-30; contract revision 3.3 holds them.

- **C1.** "What exists" rows on full-text ingest and the grounding judge: no new parse mode
  and no new envelope. Line numbers are computed from stored chunks (P1, P2).
- **C2.** Eight routes, not five (P16).
- **C3.** The six lanes run inside the option's own walk, not through the longlist's option
  search (P12).
- **C4.** The papers live in one table, `scoping_paper`, not on the assessment row (P10).
- **C5.** Shared Evidence search code changes, beyond the deletions the contract names:
  `acquire.py` and `ingest_full_text.py` (the embedding switch and the narrower pass, P6),
  the search directive and `search_loop` (planned queries, P7), and the harness and
  component registry (new steps). Evidence search behaves as before; its tests say so.

## Facts to prove at build open (Phase 0)

- **F1.** Joined in order, a document's chunks give back its parsed text: no overlap, and
  no text lost. A sample of quotes from the feasibility rounds still matches.
- **F2.** What the longlist chain does with baseline documents that have no vectors: its
  acquire pass, and any step that searches them by vector. If a step needs those vectors,
  the lead reports it before Phase 2.
- **F3.** A later Evidence search that meets a stored, unembedded document embeds it then.
- **F4.** `GET /tasks/{id}/artefact` on a scoping task picks the baseline.
- **F5.** The turn function that an options-scoping tool loop can reuse on the `bedrock`
  route with reasoning on (the chat backend's or the section loop's).
- **F6.** `link_verdict` can be called with plain values (P14). The review found that it can.
- **F7.** How two longlist walks at once (ten option searches each) behave against the
  database pool of 15 today, read from staging. This gives the true ceiling for `ASSESS_WIDTH`.

## Pull request 1: reads, baseline, longlist status

### Phase 0 — Build-open baseline and facts F1 to F7 — `lead` (inline), `builder` for F1 to F3

`make verify` on the branch. Results of the seven facts in `verification.md`.

### Phase 1 — Schema revision 1 (P10) — `deep-reasoner`

The revision, the table declarations in `core/schema.py`, the round-trip migration test.
Gate: full verify.

### Phase 2 — Reads (D1 to D3; P1, P5, P6) — `lead` (the first-read prompt), then `deep-reasoner`

`reads/lines.py`; the three tools; the `first_read` step (one call for each document, card
and notes stored, quotes checked by the quote matcher, a document that already has a first
read is skipped); embedding off for these scopes (P6); the route step. Gate: full verify. Tests: a line range maps
to the right chunks and back; a failed quote is removed and counted; no read crosses tasks;
a second run makes no second first read; document text that holds `{{...}}` passes through.

### Phase 3 — The baseline chain and chat (BL1 to BL6, BL9; P3, P4, P7, P8, P15) — `lead` (five prompts and the repair prompt), then `deep-reasoner`

The search plan step; the ledger in batches and its merge; the five analysts (four side by
side, then the fifth); the writer through P4; the stored measures, drivers and powers; the
pause point; chat's three tools (P15), so that chat at the check-in works on every commit;
deletion of the old path. Tests at the stored rows and the artefact read
model: the sections of BL5 in order and no "Key assumption"; every sentence has its kind;
one repair then a flag; dates stored as dates; the search plan names its departments and
tiers; five papers stored. Gate: full verify.

### Phase 4 — Short form, status, corrections, routes, no depth (BL7, BL8, BL10, LS1 to LS3; P9, P12c, P13, P16) — `lead` (status prompt, Task Agent prompt edit), then `deep-reasoner`

The short form and the five readers; `longlist_status`; the measure routes and the read
route; the removal of depth (P12c); `make openapi-sync`; the mock API and fixtures.
Tests: each reader receives the short form; a status for every option; an `in_place` option
can be shortlisted; a correction is stored as the user's with its old value and reaches the
status call; a correction is refused after the check-in is answered; a plan is ready with
no depth and the Task Agent offers none; a stored plan with a depth still loads. Gate: full verify.
(The chat test, an answer from a baseline document with no vector in the task, is in
Phase 3.)

### Phase 5 — Screens: baseline and longlist card — `frontend-designer`

Annex surfaces "Baseline" and "Longlist card", with P17, the plan screens without a depth
row (P12c), and the baseline's export as PDF
and Markdown with its basis and citations (R6). Tests on rendered components
(rubric rows 33 and 34). Gate: `make frontend-verify-fast`, then the agent polish pass.

### Phase 6 — Prompt loops, checks, exit of pull request 1 — `lead`, `builder` for runs

Refinement loops (Q7) for the first read, the ledger, the baseline analysts, the baseline
writer and the status call, against rubric criteria C1, C7, C8, C10 and C11, on the
feasibility questions. The baseline half of the evaluation set (Q5: the 53 reference
measures). A3b (the longlist on the old and the new baseline). One live baseline, run locally, with its
step times and cost; staging times (Q8) are taken once pull request 1 is deployed there. Owner reads one baseline. Gate: full verify; `/code-review`;
`/security-review` (new routes, a write route). Pull request 1 opens against `dev`.

## Pull request 2: assessment, page, report


### Phase 7 — A3c, then schema revision 2 (P11) — `builder`, then `deep-reasoner`

A3c first: one report call with ten options' pages and papers from the feasibility
outputs; size, time and cost recorded. If the call does not fit, the lead brings the owner
a smaller input (pages only for the options past a size) before anything depends on it.
Then the revision and its round-trip test. Gate: full verify.

### Phase 8 — The walks (B1 to B4, B14; P12) — `deep-reasoner`

The start route and its refusals; parent and child chains with stub steps; states; one
failure; rerun without repeated work; the unattended follow-on and its cap. Tests are the
A2 list for B1 to B4 and B2. Gate: full verify.

### Phase 9 — One option (B5 to B13; P4, P5, P14) — `lead` (nine prompts), then `deep-reasoner`

The search plan with six lanes; the option screen; the scheme ledger; the map; the six
analysts; claims, placements and the balance; the page writer; preferences. Tests: six
lanes and a mechanism sentence stored; an abstract-only document is kept and marked; every
chain step has a paragraph that stores its step; one critical link; a preference never
excludes an option; a page rewrite makes no search; the page of an `in_place_in_part`
option says what exists (LS3); a user's correction of a measure reaches the assessment's
input; an `own` sentence that states a fact gets no flag. Gate: full verify.

### Phase 10 — A4, the early check of the balance — `builder`, then the owner

Placements and balances for every step of the round 11 options, by document and by scheme,
beside the analysts' words. The owner decides whether the page shows the plot. Phase 12 does not start before
this.

### Phase 11 — The report and the read side (R1 to R6; P3, P16) — `lead` (report prompt), then `deep-reasoner`

The report step; the comparison rows; out of date and rewrite; no report below two
options; the page and report routes; `make openapi-sync`; mock API and fixtures. Tests: the
first comparison row is "Current policy continues"; no order field and no fused number in
the stored report; out of date when the covered set changes; rewrite makes no search. Gate:
full verify.

### Phase 12 — Screens: Assess, progress, page, report, export — `frontend-designer`

Annex surfaces, with P17 and the A4 ruling. The shared Theory of change components move
first, as their own commit, with the Theory of change tests unchanged. Tests are rubric
rows 35 to 38 and 43. Gate: `make frontend-verify-fast`, then the agent polish pass and the
owner's polish pass.

### Phase 13 — Prompt loops, evaluation set, live check, exit of pull request 2 — `lead`, `builder` for runs

Loops (Q7) for every prompt of Phase 9 and the report, against C1 to C11. The option half
of the evaluation set (Q5) and its script. Step times (Q8). The live check A5 and A6 run on
staging after pull request 1 is deployed there; if staging is not ready, they run locally
and again on staging after the merge, and `verification.md` says which. The owner's hand
check (A7). Gate: full verify; `/code-review`; `/security-review`. Pull request 2 opens
against pull request 1's branch, or `dev` if that has merged.

## Step-6 exit of the task — `lead`

`verification.md` complete (contract § Verification evidence expected); `docs/deferred.md`
updated; the staging live-check addendum if it ran after a merge.

## Rollback

- **Pull requests 1 and 2** add tables and columns and change no stored data of another
  capability. Each revision has a tested downgrade. Options scoping is behind
  `VITE_OPTIONS_SCOPING` and is not in production; a baseline stored in the old shape is
  not converted, so after a rollback an old scoping task on staging needs a new baseline.
- No Theory of change table is touched, so no other capability's data is at risk.

## Plan-review folds (2026-11-30)

| # | Finding | Fold |
|---|---|---|
| 1 | Embedding off did not work: a stub fills in, shared chunks would carry stub vectors, and acquire embeds the whole task | P6 rewritten; F2, F3; C5 |
| 2 | The option's lanes through the option search would make walks three deep in one pool; the connection sum was wrong | P12: own pool, lanes inside the child; F7; C3 |
| 3 | A fixed wait of 90 minutes fails options still queued | P12: the wait grows with the number of options |
| 4 | The unattended follow-on would hold a worker for hours and had no named seam | P12: a new walk through the capacity gate |
| 5 | The judge fails a reasoning claim that states a fact; `own` sentences may | P4: only sourced and counted sentences are judged |
| 6 | Shared Evidence search code changes were understated; gates missing | C5; full verify at Phases 2, 9, 11 |
| 7 | Line ranges over chunks: lost text, quotes across chunks, which chunk set, the number check | P1, P2, F1 |
| 8 | The per-scheme balance was fixed before it was agreed | P14: the built rule, by document; A4 shows a count by scheme beside it |
| 9 | Chat after the longlist would lose the baseline's texts | P15: the tools in both states |
| 10 | Gaps: LS3 and correction tests, the 150 limit, T3 items, baseline export, where timings run, rerun rows, rollback | Phases 5, 6, 9; P12, P14; § Rollback |
| 11 | Chat at the check-in broken between Phases 2 and 4 | P15 built in Phase 3 |

## Executor summary

- **lead:** every prompt and its refinement loop; the seams above; the eval set's answer
  keys; A4's presentation to the owner; live runs read with the owner; spec and deferred
  edits; one-line inline edits.
- **deep-reasoner:** both schema revisions; the reads module; the baseline chain and the
  deletion of the old path; the short form and readers; routes and read models; the walks;
  the option steps; the report.
- **frontend-designer:** Phases 5 and 12 and the agent polish passes.
- **builder:** facts F1 to F3; A3b, A3c, A4; every measured run and its tables; the eval
  script's runs.
- **owner:** the A4 ruling; the hand checks.

## Out of this plan

Everything in contract § Scope "Out"; a check of the model's own sentences for unsourced facts; shorter baseline waits.
