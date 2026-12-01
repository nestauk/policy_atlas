# Verification: 059-scoping-assessment

Evidence for the build of both pull requests. Filled as the build goes; sections marked
"to fill" are not yet done. Terms and ids are in [contract.md](contract.md) and
[plan.md](plan.md).

## Commands run

| When | Command | Result | Notes |
|---|---|---:|---|
| Build open (Phase 0), `790ceca2` | `make verify` | pass | The base was green before any change |
| Phase 1 (schema revision 1), `7508b768` | `make verify` | pass | 4,996 backend tests, 2,025 frontend tests |
| Phase 2 (reads), `19aa8e81` | `make verify` | pass | 5,012 backend tests |
| Phase 3, first half (baseline chain), `adb402cb` | `make verify` | pass, then one red commit | The agent's tree passed (5,018 backend tests). The lead then moved one line of prompt text and committed before reading the type check, which failed on a test import. Fixed in the next commit, `803adb24` (type check and lint pass). A lead error: the commit command did not stop on the failed check |
| Phase 3, second half (old path deleted, chat tools, no vectors), `82ff638a` | `make verify` | pass | 4,999 backend tests, 2,024 frontend tests |
| Phase 4 (short form, status, routes, no depth), `a7d6ad0a` | `make verify` | pass | 5,008 backend tests |
| Basis counts on the baseline read, `439a7f6f` | `make verify-fast`, `make frontend-verify-fast` | one red commit | One assertion the lead wrote expected no documents read; the test's walk reads two. Fixed in `3d700e9b`. The same lead error as above (a piped check before the commit); the lead now runs the check and the commit as separate commands |

## Phase 0: facts proved at build open

The scripts and result files are in the task's `research/build/` folder (gitignored); the
full report is `research/build/facts-f1-f3.md`.

| Fact | Result | What it changed |
|---|---|---|
| F1. Joined in order, a document's chunks give back its text | Holds, with conditions. All 6,068 local full-text documents (248,576 chunks) have unbroken sequences and their stored hash matches the joined chunks; chunks do not overlap. Headings are held only in the chunk's locator (411 of 450 sampled headings are not in the text). About a third of HTML and JATS lines are longer than 200 characters. Quotes need the shared quote matcher: it found 126 of 128 feasibility quotes on the 11 documents where the database holds the same document; a plain substring search found far fewer | The line rule adds a locator heading as its own line, wraps a line above 200 characters and gives blank lines no number. The chunk set is chosen by link, not assumed |
| F2. The longlist and baseline documents without vectors | No longlist step searches by vector. The shared acquire step embeds every unembedded document of the whole task as a side effect, and embeds nothing at all once the backlog passes 20,000 units (about 250 full texts), with only a log line | The owner ruled in the build that no scope of a scoping task writes a vector (contract BL11), so the pass does not run on a scoping task |
| F3. A later Evidence search embeds a stored, unembedded document | Holds, if the earlier scope wrote no embedding row at all. A stub vector cannot be told from a real one by any column | The switch writes no row; there is no stub fallback |
| F4. `GET /tasks/{id}/artefact` on a scoping task picks the baseline | Holds: the read model follows the task's latest `synthesis_result` (`api/read_models/repository.py::artefact_out`), and pages and the report write none (plan P3) | None |
| F5. A turn function for a tool loop with reasoning on | `run_tool_loop` (`evidence_search/synthesis/synthesis_tools.py`) is generic over a turn function; chat (`api/answer_core.py`) and the section writer each pass their own | The analyst passes its own turn function |
| F6. `link_verdict` takes plain values | Holds: it takes judgements and a mapping of document appraisals (`theory_of_change/check/grade.py`) | None |
| F7. Two longlist walks at once against the database pool, read from staging | **Not measured.** It needs staging. `ASSESS_WIDTH` starts at 5 as the owner approved | To measure when pull request 1 is on staging |

## Owner rulings during the build

- 2026-11-30: "Turn off the longlist's embedding too. The idea is to get rid of embeddings
  altogether in future tasks." Recorded as contract BL11 and in plan P6. Chat's word search
  and line read cover every document the task holds. The spec wording for chat (SC17 says
  the baseline's documents) is to be brought to the owner as a numbered spec item.

## Checks beyond the build

### A3c: one report call with ten options (2026-12-01)

Files: `research/build/a3c/` (gitignored). One call on the frontier tier at medium effort,
with ten options (each a page and six papers from the feasibility rounds) and the whole
round 12b baseline with its drivers and measures. It fits.

| Figure | Value |
|---|---|
| Input tokens | 171,501 |
| Output tokens | 13,614 (516 reasoning; limit 32,000) |
| Wall time | 133.5 s (one call; the feasibility rounds saw 68 to 417 s for this kind of call) |
| Cost | 0.48 US dollars |
| Shape | valid against the wire; all 11 sections in order; 11 comparison rows, "current policy" first |

Seven of the ten pages were short pages from round 11, so the input is smaller than the
product will produce. Computed, not measured: about 183,000 to 203,000 input tokens with
every page at 2,500 to 4,500 words. Two faults in the report prompt showed and were fixed
(the length guidance did not scale to ten options; one sentence on next steps was
ambiguous).

### Live baseline 1 (2026-12-01, laptop, route `bedrock`): failed at the measures ledger

Files: `research/build/live-baseline-1/` (gitignored). Task
`0ba5ab6a-4f1a-47f1-af3e-154abd2e4564`, walk `dbdd4861-be4d-4d9f-8bf4-1aebd2b42e6c`,
question "What interventions could reduce childhood obesity?", the United Kingdom. The walk
failed at `measures_ledger` (step 8 of 10) after 2,763 s; about 2.51 US dollars. No papers,
drivers, powers or written baseline were made.

| Step | Wall s | Model calls | Completed calls, median / max s | Timed out or cut off | US dollars |
|---|---:|---|---|---|---:|
| Task Agent | – | 3 | 3.5 / 5.8 | 0 | 0.04 |
| baseline_search_plan | 15 | 1 | 15.0 | 0 | 0.01 |
| acquire | 112 | 0 | – | – | 0 |
| screen_abstract | 29 | 767 | 1.3 / 6.9 | 0 | 0.12 |
| classify | 20 | 565 | 1.1 / 5.6 | 0 | 0.11 |
| appraise | 1 | 0 | – | – | 0 |
| ingest_full_text | 730 | 0 | – | – | 0 |
| first_read | 369 | 410 | 5.4 / 119.4 | 10 timed out at 120 s, all retried | 0.65 |
| measures_ledger (failed twice) | 1,485 | 28 parts, 7 merges | parts 46.5 / 103.8 | 8 parts timed out at 600 s; 4 merges cut off at 16,000 tokens | 1.58 |

Counts: 15 search groups, 34 queries; 2,829 candidates, 649 acquired, 565 passed the
screen; 400 read (198 in full, 202 as abstract only); 126 quotes removed in 75 reads;
median 8 notes for each document. Peak of model calls at one time: 48, during the screen.

Faults found and what was done:

1. The ledger merge asked the model to write the whole ledger again; 198 rows do not fit
   the output limit. The merge now returns which rows are one measure and which are not
   measures, and code joins them.
2. The step's retry rebuilt every part call. Finished parts are now stored.
3. 565 documents passed the screen and the limit of 400 cut inside a tie, so core
   government documents were not read (no row named Northern Ireland) while 259 of the 400
   reads were research papers. The limit is now 1,000 and ties prefer policy documents.
4. The stored plan had 31 Overton and 3 OpenAlex queries; 30 and 19 ran. Cause to be
   reported by the fix.
5. Ledger states disagreed with their own events (a measure "paused" with a confirmed
   start), and rows that are news about a measure, or old strategies, were listed. The part
   and merge prompts now say so.

Reference check against the 53 UK measures (on the ledger recovered from the traces, not
merged): 29 held (55%; 34 with uncertain matches), 17 with the right state (32%). 10 of the
19 missing are Northern Ireland's.

### Live baseline 2 (2026-12-01): stopped in the analysts at the spend cap

Files: `research/build/live-baseline-2/` (gitignored). Task
`b692ec92-de99-4b87-af94-2bd1461ae8f8`. The fixes from run 1 held: 52 and 11 planned
queries ran exactly; 418 of 419 screened-in documents were read (257 in full); the ledger
built (421 part rows, 50 joins, 308 stored measures). The run was stopped 15 minutes into
`baseline_analysts` at 10.12 US dollars: 45 analyst calls cost 8.48 US dollars, because
only 0.4% of 8.4 million input tokens were read from the prompt cache.

Faults found and what was done:

1. The analyst step used the cache mode meant for one-shot calls, so each turn paid full
   price for the whole history. It now uses the mode of the other tool loops. A three-turn
   live probe: cached share of turns 2 and 3 went from 1.9% to 52.7% on the same brief.
2. The shared tool loop ran at most 6 tool calls a turn; the analysts asked for 10 to 19.
   The analyst loop now runs them all, and has its own limit of 40 turns.
3. The brief was 95,000 tokens. It is now about 40,000 (67,000 for the analyst that
   corrects the ledger).
4. 113 of 308 ledger rows were local projects and 60 "in force" rows had no support newer
   than 2019. The part prompt now lists a local scheme only when it is a formal rule and
   marks stale non-statutory measures "not clear".

### Live baseline 3 (2026-12-01): reached the check-in

Files: `research/build/live-baseline-3/` (gitignored). Task
`0b880337-27fe-43d0-b8fe-d31f3658133f`, walk `32c8d62b-bb7b-4012-a148-a7a11ea34dbf`.
The walk paused at the baseline check-in after 5,652 s (94 minutes); 5.90 US dollars.

| Step | Wall s | Model calls | Completed calls, median / max s | Failed or timed out | US dollars |
|---|---:|---|---|---|---:|
| Task Agent | – | 6 | 3.4 / 5.2 | 0 | 0.07 |
| baseline_search_plan | 19 | 1 | 19.2 | 0 | 0.01 |
| acquire | 105 | 0 | – | – | 0 |
| screen_abstract | 19 | 502 | 1.2 / 3.5 | 0 | 0.07 |
| classify | 26 | 445 | 1.1 / 4.3 | 1 timed out | 0.09 |
| appraise | 1 | 0 | – | – | 0 |
| ingest_full_text | 620 | 0 | – | – | 0 |
| first_read | 429 | 445 | 6.2 / 42.5 | 1 timed out | 0.90 |
| measures_ledger | 128 | 16 parts, 1 merge | parts 41.3 / 51.7; merge 34.3 | 0 | 0.73 |
| baseline_analysts | 337 | 34 | 6.6 / 97.7 | 3 connection errors, retried | 3.42 |
| baseline_write | 3,966 | writer 3 attempts, 1 repair, 20 judge, 10 summary judge | writer 1,007.5 | writer: 1 timed out at 1,500 s, 1 connection error at 1,183 s | 0.61 |

The writer's two failed attempts recorded no usage, so their cost, if billed, is missing.
Peak of model calls at one time: 48.

Counts: 24 search groups, 48 queries (all ran as planned); 1,550 candidates, 470 acquired,
444 passed the screen, all 444 read (277 in full, 167 as abstract only), 203 quotes removed
in 109 reads. Ledger: 437 part rows, 78 joins and 1 drop, 259 rows after the merge; the
`in_place` analyst's 21 changes, 10 joins, 7 removals and 2 additions left 239 measures
(110 in force, 89 not clear, 27 announced, 10 ended, 3 consulted on); 32 are local (run 2:
113). 10 drivers, 9 with a size; 10 powers rows. Analysts: 5 to 8 turns each, 84 to 118
tool calls, up to 37 in one turn, papers of 1,970 to 3,428 words, none ran out of calls or
turns; cached share of input 42% to 82% (60% overall).

The written baseline: 5,071 words; all 11 sections in order; 270 sentences (160 sourced,
110 own, none counted); 212 citations of 57 documents; 55 sentences sent to repair, all
repaired; 4 sentences flagged (3 by the judge, 1 by the number check, the last a false
flag on "95th"); 5 of 10 section summaries passed the summary judge.

Reference check against the 53 UK measures (stored, corrected ledger): 30 held (57%; 72%
with uncertain matches); 18 with the right state (34%). 11 held measures have the wrong
state, mostly measures in force that the ledger and the text call "not confirmed" because
the documents give a commencement date and no later document says it happened.

Faults found (fixes in progress at the time of writing):

1. The writer call is too slow and fragile as one unstreamed request (about 18 output
   tokens a second on the successful attempt; two failed attempts).
2. A commencement date set in made regulations is treated as an unconfirmed announcement.
3. "What is not known" reads as instructions to the reader; a few sentences describe the
   documents, not the world.
4. Repaired sentences lose their place, period or unit, and one repair duplicated its
   neighbour.
5. Half the section summaries failed their check.
6. One analyst's first three turns read nothing from the cache.

### Live check 1 (2026-12-01): the whole flow, plan to report

Files: `research/build/live-check-1/` (gitignored). Code: pull request 2's branch at
`f98dad20`, route `bedrock`, the laptop's dev database at schema revision `d4e7a2c9f1b6`.
Task `aca95022-f351-435f-bb6b-58713cae99df` ("What interventions could reduce childhood
obesity?", United Kingdom). The flow ran end to end: plan, baseline, check-in, longlist
with statuses, a shortlist of two options, two option walks, the report. Both options
reached `assessed`. 1 h 58 min from the start of the baseline walk to the stored report;
10.79 US dollars at list prices over 4,553 model calls, peak 53 calls at one time.

| Walk | Wall s | Model calls | Calls with an error | US dollars |
|---|---:|---:|---:|---:|
| Baseline (to the check-in) | 3,111 | 1,475 | 13 | 3.77 |
| Longlist with statuses | 1,202 | 2,190 | 21 | 1.79 |
| Option: healthy food procurement standards | 2,078 | 397 | 12 | 2.52 |
| Option: sugar-content taxes | 1,564 | 450 | 25 | 2.26 |
| Parent walk and the report | 2,579 (report step 500) | 24 | 1 | 0.35 |
| Task Agent, 7 turns | – | 7 | 0 | 0.09 |

So one option costs about 2.4 US dollars and 26 to 35 minutes; the two options ran at the
same time. A five-option task would cost about 18 US dollars at these figures (baseline
3.8, longlist 1.8, five options 12, report 0.4), above the 10 to 13 the contract accepted.
For the owner.

The baseline against live baseline 3: 52 minutes (94); 28 of 238 sentences sent to repair
(55 of 270), all repaired; 2 flagged (4); 9 of 10 section summaries verified (5 of 10);
the writer finished in one streamed call of 141 s (three attempts, 1,008 s); the analysts'
cached share of input 71% to 82% (60% overall). The measures check
(`scripts/evals/options_scoping/checks/baseline_measures.py`, result in
`live-check-1/baseline-measures-aca95022-20261201-1332.md`): 28 of 53 reference measures
held for sure (35 with uncertain matches), 19 with the right state (24). Made-law start
dates now read as in force (the UK advertising rules, England's volume-price rules,
Scotland's promotion rules); the Welsh promotion rules are still "announced".

The longlist: 25 options in 7 themes; statuses 15 in place in part, 8 none found, 2 in
place. Three statuses were wrong (two "in place" where the option would still add
something; one "none found" for an option that joins two things, one of them in place).

Each option: 46 and 49 planned queries, all run; 295 and 279 documents found, 150 held
for each (the limit), 89 and 84 read in full; 56 and 25 schemes in the ledger; six papers
of 2,400 to 3,300 words, no analyst out of calls or turns; a chain of five boxes and four
steps with one leap, no form problem and no repair; a page of 2,143 and 2,324 words in
ten sections, 12 sentences repaired on each and none flagged; summaries 4 of 9 and 7 of 9
verified. The report: 2,183 words in eleven sections, current policy first in the
comparison, 8 sentences repaired, none flagged, 6 of 10 summaries verified, no preferred
option; next steps differ where the evidence differs (a pilot with evaluation; a full
appraisal).

A sample of 15 sourced sentences from each text, read against the first 900 characters
of the cited lines: baseline 9 fully supported, 3 partly, 1 not, 2 not visible in the cut;
pages 10, 1, 0, 4 each; report 9, 3, 0, 3.

**Acceptance check A4** (the balance from `link_verdict` beside the analyst's words, one
row for each chain step; `live-check-1/assess/*/a4.md`). Of eight steps, the count and the
analyst agree on five, roughly agree on one, and the count is stronger than the analyst on
two (both on the procurement option, where weak documents on schemes that exist are
counted as support for an effect). The count by scheme runs higher than the documents
placed when one document names several schemes (one weak placement, "4 supporting"). For
the owner's ruling on showing the plot.

Faults found, and what was done:

1. The baseline analysts step failed once (a connection error after timeouts at 240 s;
   one paper turn took 228 s) and was rerun; the rerun reused the three stored papers.
   The analyst timeout is now 480 s.
2. The report's prose used the internal ids "O1" and "O2". The report prompt now tells
   the writer to use names (`scoping_report_v2`).
3. Two page sentences began "The count differs from our judgement because". The page
   prompt now asks for the reason in terms of the evidence (`option_page_v2`).
4. The three wrong statuses: the status prompt now says "in place" is only for an option
   done in full, and matches a joined option part by part (`longlist_status_v2`).
5. A repaired sentence said "in the cited passage": the repair prompt forbids it
   (`written_repair_v3`). Failed summaries overstated their section (a count, "only",
   "cannot" for "would risk"): the summary rule names these.
6. The Task Agent still said the assessment "is not yet available in this release": its
   prompt now describes the assessment and the report (`task_agent_scoping_v9`, pull
   request 2 only).

Not exercised: the preference check (B13). The test wish ("results within five years")
is a consideration on time to effect by the Task Agent's rules, not a preference, so the
step made no call. Considerations are not read by the assessment; the contract asks only
for preferences. To check with a plan that has a real preference.

Not a fault, for the hand check: the longlist card of the procurement option says no
document evaluates it (6 documents), and its page counts five evaluated schemes (150
documents). The assessment knows more than the longlist did.

**Acceptance check A6** (the evaluation set on the live check). Answer keys for the two
assessed options are committed under `scripts/evals/options_scoping/reference/options/`:
ten key points and the reference list for each, in our own words, from Nesta's Blueprint
for halving obesity (three intervention pages and their rapid reviews; the notes with
links are in `research/build/eval-keys/`). `option_briefing.py` on each page (results in
the gitignored `results/` folder, 0.04 US dollars each):

| Option | Key points stated: yes / partly / no | References held | Of those, cited on the page |
|---|---|---:|---:|
| Healthy food procurement standards | 2 / 5 / 3 of 10 | 2 of 10 | 0 |
| Sugar-content taxes | 2 / 7 / 1 of 10 | 3 of 11 | 0 |

The points missed on procurement are the Boston drinks study, compliance with England's
School Food Standards and Scotland's Healthcare Retail Standard. Most "partly" answers
are a page that says the same thing without the Blueprint's modelled figure (the pages
give no modelled calorie figure where they found no evaluation). The task holds five of
the Blueprint's 21 references and the pages cite none of them: the option searches found
other documents for the same points. This is one field, two options and one reference
source; the contract asks for several fields, which is not done.

## End-to-end command

The flow was driven through the HTTP routes of a backend started from pull request 2's
branch (its own `uvicorn` on port 8000, no reload, no frontend):
`POST /tasks/{id}/task-agent-turns` to a plan, `POST /tasks/{id}/runs`, the check-in
answer, the longlist walk, the unshortlist route to leave two places,
`POST /tasks/{id}/assessments`, then the reads of each option's assessment and of the
report. The driver scripts are `drive.py`, `poll.py` and the export
scripts in `research/build/live-check-1/`. Scope: the contracted flow, on the laptop.
The staging run (A5 on staging, Q8 timings, F7) needs deployment and is not done.

## Diff summary

To fill. Deviations flagged so far:

- The analyst has a fourth tool, `catalogue` (the list of held documents with their cards).
  Plan P5 names three tools; contract B9 says the catalogue is "on request by tool".
- The corrected measures ledger and the powers come from the `in_place` analyst's emission
  (as corrections to ledger rows), and the drivers from the `drivers` analyst's; the writer
  returns only the text and which measures act on which driver. The feasibility writer
  returned all of them; a text of several thousand words plus fifty measure rows in one
  structured answer was judged too fragile.
- `option.status_basis` (JSON: where, date, phrase, home government, matched measures) is
  a column beyond plan P10's list. The design annex's status lines ("In place in England
  since 2022") need it. It was added to the same schema revision, which is not merged.
- `GET /baseline` also returns `correctable` and the basis counts, for the screens.
- The "add an option" verb waits for the status call on its one option (one more model
  call inside the request).
- Stage keys were added for the new baseline steps and `longlist_status`, so progress
  shows during a long baseline. This widens a public list in the API.
- The Evidence search section roll-up lost the key `reasoning_label_missing`, which was
  always false outside the deleted baseline branch and has no reader. For the review to
  confirm against "Evidence search outputs do not change".
- `tests/runtime/test_capability_branch_sites.py` gained one entry: the chat answer's new
  scoping branch, recorded as "a Theory of change task's chat keeps passage search". No
  Theory of change behaviour or test assertion changed. For the review to confirm.
- The baseline acquires up to 400 documents for each source (the read limit); the two
  depth-keyed targets are gone.
- A writer's citation is a document and a line range; the stored quote is the text of the
  cited lines, cut by code, so a writer's quote cannot be wrong. The quote matcher (Q1)
  checks the quotes that models write: first-read notes and placements.

## Simplification (build step 5c)

**Pull request 1.** The `simplify` skill ran on `git diff dev...HEAD` (a deep-reasoner
with four read-only reviewers, one for each area); 27 files changed, 90 lines added and
145 removed; `make verify-fast` (5,002 tests) and `make frontend-verify-fast` (2,037
tests) pass. No prompt, route, response field, schema or copy changed.

Changed: two private copies of the recursive NUL scrub became one helper in
`core/prompt_fields.py`; the label-to-measure-id conversion, copied in two places, became
`ids_of_labels` in the ledger module; the baseline read model reuses `_uuid_members`
(one difference: a stored value that is not a list now reads as empty where it raised);
dead fields, parameters and an alias left `reads/write.py`; the dead "template mode"
branches left the Evidence search directive parser (no template key exists since the old
baseline path was deleted); `joinAnd` has one home in the frontend; unused exports and a
duplicated date pattern went; comments with task or item ids were cleaned.

Left, with the reason: one query for each handle in `resolve_sources`, a document
reloaded on every tool call, and the whole baseline reread after a one-row change (each
needs a design call on where a cache or a one-row read lives); the transaction held open
through the status call of "add an option" (needs `mark_status` split in three); the
shared fields of `MeasureIn` and `MeasurePatch` (public request models); the plan
validator that ignores a stored `depth`; the repeated block loops of `baselineMarkdown`.
These are listed as deferred candidates below.

Suspected, not changed: `scripts/feasibility_checks/options_scoping/run_check_7_writing_mode.py`
imports the deleted `baseline_prompt` module, so that old check no longer runs; the
measure edit form labels its date "Since" also for a change row whose column says "When".

**Pull request 2.** To fill.

## Intent & assumptions

To fill.

## Known unverified items

- F7 (above).

## Public safety

To fill.

## Review handoff (step-7/8 inputs)

**Executor provenance**

| Part | Executor |
|---|---|
| Every prompt module (`*_prompt.py` under `options_scoping/reads/` and `options_scoping/baseline/`) | lead |
| Schema revision 1, its declarations and migration test | deep-reasoner |
| Facts F1 to F3 | builder |
| The reads module (`options_scoping/reads/` except prompts), the embedding switch | deep-reasoner |
| The baseline chain (`options_scoping/baseline/` except prompts), `reads/analyst.py`, `reads/write.py`, planned queries in `search_loop.py` | deep-reasoner |
| Deletion of the old baseline path, chat's document tools, the no-embedding switch on every scoping scope, durable papers | deep-reasoner |
| Short form and its five readers, longlist status step, baseline routes, removal of depth in code and screens | deep-reasoner |
| The Task Agent prompt edit (version 8, no depth), the status prompt, the chat tools note, basis counts on the baseline read | lead |
| Stage wording for the new baseline stages (`api/stage_vocabulary.py`) | deep-reasoner, one blurb reworded by the lead |

**Knowledge candidates**

- Chunk rows join back to the parsed text exactly, but headings live only in the locator.
- The shared acquire step embeds for the whole task, and silently embeds nothing above
  20,000 pending units.
- Any `chunk_embedding` row under the active profile counts as embedded for ever; a stub
  vector cannot be told from a real one.
- One document can have many full-text snapshots across tasks, so a line range means
  something only with its snapshot id.
- A document handle is `D` plus eight hex digits of the task's document row id, not a rank:
  several walks insert document rows at once, so a rank by creation order can shift.
- `runtime/task_plan.py` is hash-pinned as a whole file, so adding a step name to its step
  list needs a re-pin although no prompt text changes.
- A new route step must be added in six places beside `model_routes.toml` (cache modes,
  stage vocabulary, two test registries, the request capture and `scripts/step_timeouts.py`).
- The ledger wire's `unsure` clause is not stored (no column).
- A paper stored before its code part (ledger corrections, drivers, powers) is applied is
  marked by `meta.applied`; a rerun applies it once. No focused test covers that branch.
- A security warning from the harness on the Phase 4 agent ("test removal") was checked:
  the removed tests are the depth tests and the "baseline is cut at N characters" tests,
  each replaced or made void by the contract; no access, tenancy or injection test went.
- The contract package imports the ledger's state and mark values from an options-scoping
  prompt module, against that package's "no runtime imports" note (Theory of change's
  contract already does the same).
- A year or a month as a measure's newest support is stored as its first day.

**Deferred candidates**

- None yet.

## Deferred work

Seams left open → [docs/deferred.md](../../deferred.md).
