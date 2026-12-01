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

## End-to-end command

To fill.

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

To fill.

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
