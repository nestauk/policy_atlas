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
| Baseline and longlist screens, `a6d70d48` | `make verify-fast`, `make frontend-verify-fast` | pass | Built by the frontend-designer |
| Fixes from live baselines 1 to 3, `c04bc5d8`, `a852fd64`, `5917d4dc`, `dd5cf7c5` | `make verify-fast` on each | pass | Ledger merge by row ids, cache mode, streamed writer, number check and repair |
| Evaluation set, `3e37b30b` | `make verify-fast`, `make eval-check` | pass | The eval scripts' own tests run in `make eval-check` |
| Fixes from live check 1, `87821662` | `make verify-fast` | 2 failed, then pass | The first run failed two pins the lead's edits had moved (the analyst timeout pin and the request capture); both refreshed, the rerun passed (5,002 tests), then the commit |
| Simplification, `39207e77` | `make verify-fast`, `make frontend-verify-fast` | pass | 5,002 backend, 2,037 frontend tests |
| Summary repair, `35b269ff` | `make verify-fast` | pass | 5,005 backend tests |
| NUL scrub fix, `51eab3ac` | `make verify-fast` | pass | 5,005 backend tests |
| Pull request 2, phases 7 to 12 (`308d5ffd` to `f98dad20`) | `make verify` on a second test database | pass at `f98dad20` | 5,105 backend and 2,069 frontend tests. The agents reported a green gate before each feature commit; the lead read the full gate itself at `f98dad20` |
| Pull request 2, fixes from live check 1, `8c23bae4` | `make verify` | pass | |
| Pull request 2, simplification, `2db0496a` | `make verify-fast`, `make frontend-verify-fast` | pass | 5,067 backend, 2,069 frontend tests |
| Pull request 2, merge of the summary repair, `12c03922` | type check, lint, `tests/options_scoping` and `tests/core` | pass | 1,093 tests; the full gate follows with the next fixes |
| Review fixes, `934d0c55` | `make verify-fast` | 2 runs failed, then pass | Two runs failed on timing tests while a second gate shared the machine (`test_sse_backlog_to_tail...`, `test_option_searches_run_at_the_configured_width`, one embedding pool test); each passes alone; the third run, alone on the machine, passed (5,010 tests), then the commit |
| Final commit of pull request 1, `52f7e089` | `make verify` | 1 run failed, then pass | The first run failed three tests that pass alone (the machine's load average was above 40); the rerun passed: 5,048 backend tests, type check, prompt guard, drift check, 2,037 frontend tests, build |
| Pull request 2, review fixes, `f8a21227` and `bd44588b` | `make verify` | pass | 5,109 and 5,119 backend tests, 2,070 frontend tests |
| Final commit of pull request 2, `f69c4d59` | `make verify` | pass | 5,119 backend tests, type check, prompt guard (77 files), drift check, 2,070 frontend tests, build |

Two timing tests fail when two test runs share the machine and pass alone. A gate was
counted only from a run with no failure.

Pull request 2's gates run from its own worktree as `COMPOSE_PROJECT_NAME=policy_atlas
TEST_DATABASE_URL=...policy_atlas_w2_test make verify`, so that the two branches do not
share a test database.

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
- 2026-12-01, after the live checks (asked as four questions with the measured figures):
  1. Acceptance check A4: show the evidence plot on the assessment page, as built. The
     count by scheme stays a deferred item for the shared rule.
  2. Cost: accept about 18 US dollars for a five-option task in this release; cost
     reduction is deferred work.
  3. Rule R4: fix it. The report is out of date only against the shortlisted options
     that are assessed; options not assessed are shown by a separate line.
  4. Run a five-option live assessment now, as part of the build.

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

### Live check 2 (2026-12-01): the prompt fixes on real models

Files: `research/build/live-check-2/` (gitignored). The same task, pull request 2's branch
at `8c23bae4`; 0.57 US dollars.

- The report, rewritten from stored evidence (`POST /report/rewrite`, 138 s, 0.32 US
  dollars): no short id is left anywhere (106 before); 2,005 words, 90 sentences, 4
  repaired, none flagged. Summaries: 4 verified, 6 failed.
- The sugar tax page, rewritten from its stored papers and placements (98 s, 0.18 US
  dollars): no sentence speaks of the count, the balance or "our judgement"; the steps
  where the evidence is thin say why in terms of the evidence. Summaries: 5 verified, 4
  failed.
- The 25 statuses again (one call, 38 s, 0.04 US dollars): two of the three wrong ones are
  now right. Front-of-pack labelling is still "in place" on a voluntary scheme, and
  "extend restrictions on less healthy food marketing" went from "in place in part" to
  "none found" although two advertising measures are in force. The status prompt was
  tightened again (`longlist_status_v3`: an option to extend or make mandatory what
  exists is "in place in part"; each answer is checked against its own "would be new").
  Not yet rerun.
- The preference check (B13), with a real preference ("at least moderate evidence that
  they reduce childhood obesity"), passed to the step in memory: procurement `not_met`,
  sugar taxes `cannot_check`, each with one sentence of reason; the checks are stored and
  both options stay `assessed`. 0.02 US dollars.

The summaries are the open fault: the summary judge fails 40% to 60% of them for a small
overstatement, and a failed summary is not shown. The writer now sends each failed
summary back once with the judge's reason and its section's sentences, and judges it
again (`summary_repair_v1`, commit `35b269ff`). Not yet run on live models.

### Live check 3 (2026-12-01): the summary repair and the status wording

Files: `research/build/live-check-3/` (gitignored). The same task, pull request 2's branch
at `bd44588b`; 0.57 US dollars.

- Summaries. The report (generation 3): 6 of 10 summaries failed their first check, all 6
  were repaired and passed the second check; 10 verified, none failed (generation 2: 4
  verified, 6 failed). The sugar tax page: 4 sent to repair, 4 passed; 9 verified, none
  failed (before: 5 and 4). Each repair removed what the judge named (a count, a ranking,
  a condition the section does not state) and put no new claim in its place; the trails
  are in `report-3-summary-trail.json` and `page-sugar-3-summary-trail.json`.
- Statuses with `longlist_status_v3` (one call, 25 marked, none unmarked): "extend
  restrictions on less healthy food marketing" is "in place in part" again, on the
  advertising measures in force; the two activity options stay right. Still open:
  front-of-pack labelling is "in place" on the voluntary scheme (the model reads the
  option as stated as already done, and says a mandatory scheme would go further);
  maternal nutrition and infant feeding support is "none found" although the ledger holds
  measures in force for parts of it; a reformulation option is "in place in part" on
  voluntary programmes while the labelling option on a voluntary scheme is "in place".
  The status is one model reading for each option and changes a little between runs; for
  the owner's hand check.
- The baseline read returns the basis counts 418 read, 245 in full, 173 as abstract
  only, the same as the first check's own count.
- Adding a measure through the route could not be tried live: the check-in of this task
  is closed, and the route refused with `check_in_not_open`, as designed. The fix for the
  500 on a measure with events rests on its route test.
- Faults seen. The page's sentence repair call hung twice until its 600 s timeout and
  then answered in 18 s, so the page took 1,311 s: the three repair steps now wait 180 s.
  One page sentence named a chain step by its id ("Step s3"): the page prompt now forbids
  ids in prose (`option_page_v3`). The report's writer call took 591 s this time (119 s
  in the second check) with no fault recorded; the streamed call's speed varies.

### Live check 4 (2026-12-01): both pages on the final prompts

Files: `research/build/live-check-4/` (gitignored). Pull request 2's branch at `eb49f23a`;
0.40 US dollars. Both pages were rewritten from stored evidence with `option_page_v3`
and the 180 s repair timeout. On each page: no chain step id and no talk of the count in
any sentence, summary or table cell; no flagged sentence (14 and 12 sent to repair; 2
removed by repair on the sugar page); 9 of 9 summaries verified, 3 of them after repair;
no repair call timed out (15 s and 12 s). The procurement page took 289 s (writer 245 s),
the sugar page 109 s (writer 80 s).

Fault seen: the first write of the sugar page failed. The streamed writer call stalled
and timed out after 644 s on its first attempt, and the write does not try a failed
writer call again, so the page failed; started again it passed. The writer call now
gets one more attempt after a transport failure (the fix commit that follows).

### Live check 5 (2026-12-02): five options

Files: `research/build/live-check-5/` (gitignored; `notes.txt`, `step-tables.md`,
`measures.json`, `a4.md`, the exported pages and `report-5.md`). Pull request 2's branch
at `e43c510b` (the merge of `81508272`). The owner asked for this run. It was still going
when the build closed, so these figures were added afterwards from the run's saved files.

Three more options were put back on the shortlist and `POST /assessments` opened three
option walks, not five: the two options already assessed at their current design were not
run again. All three walks and the parent walk succeeded; no step failed. 7.97 US dollars
over 1,226 model calls; peak of 59 model calls at one time.

| Option | Wall s | US dollars | Documents held (in full) | Chain steps | Page words | Sentences repaired / flagged | Summaries verified (after repair) |
|---|---:|---:|---|---:|---:|---|---|
| Combined diet and physical activity programmes | 2,019 | 2.45 | 150 (97) | 4 | 2,352 | 18 / 0 | 9 of 9 (3) |
| Family-based weight-management services | 1,934 | 2.70 | 150 (89) | 6 | 2,371 | 17 / 0 | 9 of 9 (3) |
| Healthy food subsidies | 1,505 | 2.23 | 131 (65) | 5 | 2,614 | 13 / 0 | 9 of 9 (4) |

The three ran at the same time; the parent walk took 2,158 s. With live check 1's
baseline and longlist (5.6 US dollars) a five-option task costs about 18.5 US dollars,
in line with the figure the owner accepted.

- The out-of-date rule, live: with three shortlisted options waiting, the stored
  two-option report read not out of date with 3 to assess; after the run the report read
  not out of date with 0 to assess.
- Three walks read documents at the same time and no document has two first-read rows.
- No analyst ran out of calls; cached share of input 0.69 to 0.84. No chain needed
  repair. In each of the three options the leap step has only "not about" placements and
  the verdict "Not enough evidence" (`a4.md`): for the review to check against the
  documents.
- The report (generation 4) covers all five options: 2,775 words, 11 sections, 142
  sentences, 3 repaired, 1 flagged by the judge, 9 summaries verified and 1 failed after
  repair (`differences`, shown without a summary), no short id in the text; writer call
  109 s on 185,992 input tokens; step 139 s and 0.59 US dollars. The next steps differ by
  option (pilot with evaluation, full appraisal, only in some settings).
- Transport faults, all recovered by the client's own retry: 16 first-read timeouts at
  120 s; one placement call at its 300 s timeout (that claims step took 551 s); six
  connection errors in claims and analysts; one judge timeout and one repair connection
  error. No writer call was sent twice and no repair call reached 180 s.
- Preference checks are empty on the three options because the task's plan holds no
  constraint of kind `preference`; live check 2 covers that step.

The full gate on pull request 2's final build commit, `22baca64`, run after the close,
alone on the machine: pass (5,124 backend tests, type check, prompt guard, drift check,
2,071 frontend tests, build).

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

Pull request 1 (`origin/dev...task/059-scoping-assessment`): 224 files, about 22,200 lines
added and 4,100 removed (the local `dev` branch is behind `origin/dev`; use the remote one
as the base). It adds the document reads (`options_scoping/reads/`), the rebuilt
baseline (`options_scoping/baseline/`), the longlist status (`options_scoping/status/`),
the baseline routes and screens, one schema revision, streamed structured calls in
`core/openai_client.py`, the no-embedding switch on scoping scopes and the evaluation
scripts; it deletes the old baseline path (the Evidence search template branch) and the
plan's depth.

Pull request 2 (`task/059-scoping-assessment...task/059-2-assessment`): 126 files, about
20,300 lines added and 360 removed. It adds the assessment walks and option steps
(`options_scoping/assess/`), the chain built with Theory of change's graph types (two
additive functions in `theory_of_change/graph.py`), the page, the preference check, the
report, their routes and screens, and a second schema revision.

Deviations from the contract and plan, for the review to confirm:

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
- The writer makes one more kind of call than the plan lists: the repair of failed
  section summaries, on the existing repair step.
- The analyst step's timeout is 480 s (plan: derived from measured calls; one paper turn
  took 228 s).
- Pull request 2: the option chain keeps `classify` and `appraise` before the first read,
  because the screen and `link_verdict` need each document's study design.
- Pull request 2: the option analysts have the same fourth tool, `catalogue`.
- Pull request 2: a chain that fails Theory of change's check gets one repair call with
  its own prompt (`chain_repair_prompt.py`); the plan says "one repair".
- Pull request 2: the screens were built before the owner's A4 ruling and show the
  evidence plot; hiding it is a one-line change if the ruling goes that way.
- Pull request 2: the evaluation sample ran on the laptop, not on staging, and covers one
  policy field (the contract asks for several).
- The compact encoding of the writer's output (short keys to save output tokens) was
  considered and declined; streaming removed the need. A deferred candidate.
- Pull request 2: `ReferenceOut` gained an optional `source_id` (the task's document), so
  a table row can find its reference number. Additive on a shared read model; Evidence
  search references carry it too.
- Pull request 2: a page rewrite has no route (contract B14 names a rewrite of a page).
- A writer's citation is a document and a line range; the stored quote is the text of the
  cited lines, cut by code, so a writer's quote cannot be wrong. The quote matcher (Q1)
  checks the quotes that models write: first-read notes and placements.

## Reviews at the pull request exits (plan Phases 6 and 13)

Each branch had one security review and one code review for correctness, by fresh
read-only agents (`agent-skills:security-auditor`, `agent-skills:code-reviewer`) that had
not written the code. The lead confirmed and fixed. This is not the review phase's stack
(no contract verifier, no second model family); that runs in its own conversation.

**Pull request 1, security:** no critical or high finding; routes, tenancy, tool scoping,
model-returned ids and the migration found sound. Fixed in `934d0c55`: the word search
had no floor and no cap on documents loaded (now three letters, eight words, 200
documents); a citation with a very long line number could raise (digits capped); a
document title is no longer logged on a failed read. Left: document titles and the
question enter some prompts as plain text, not JSON values (a prompt change, for the
review phase); a chat line read stores a `document_read` row with no limit.

**Pull request 1, code review:** eight findings, all confirmed, all fixed in `934d0c55`
with a test each: adding a measure with events failed with a 500 (the screen always
sends events; the route test had not); the basis counts read 0 on a baseline from a
retried walk; the first read step stored all reads in one transaction (now one each); the
last analyst was briefed with the uncorrected ledger; options left out of the status
answer stayed unmarked silently (now asked once more and counted); a citation's line
range had no limit (now at most one line read, 300 lines); a section with no summary was
accepted silently (now asked once more and counted); the merge matched row ids
case-sensitively.

**Pull request 2, security:** no critical or high finding; access control on the four
routes, admission, rows read by id, model-returned ids and the frontend found sound.
Two medium findings (no limit on the searches a model's plan asks for; one run's wait
clock runs while another run holds the shared pool) and three low ones (the start fence
can stick; the unattended follow-on skips the per-person cap; no cooldown on the report
rewrite). For the owner to confirm: on a public task an anonymous reader can read the
assessment and the report, with the user's preferences in their own words and the search
queries, as the longlist already allows.

**Pull request 2, code review:** seven findings. In the fix commit that follows: the
double first read between parallel option walks; assessment rows left "on their way"
after a restart; rule R5 when a report exists and fewer than two options are covered; the
start fence; the search plan cap; the follow-on's cap; the shared-pool wait recorded as a
known limit. For the owner's ruling, not changed: a report that covers the assessed
options of a shortlist with one failed option is at once shown as out of date, because
R4 compares with the whole shortlist. Listed as a deviation: a page rewrite exists as a
function with a test but has no route (the plan lists only the report rewrite).

**After the owner's rulings.** The `/security-review` command ran once on pull request 1
at `81508272` (base `origin/dev`): no finding at its bar; one observation below it
(`_measure_names` in `api/read_models/repository.py` reads a measure's name by id with no
task filter; not exploitable, left for the review phase). At the owner's word the build
closed before `/security-review` on pull request 2 and `/code-review` on either branch
were run as commands: they are the review phase's work. Commits after the exit reviews
above that no reviewer has read: on pull request 1 `52f7e089` (repair timeout) and
`81508272` (writer retry on a stalled stream, `call_with_retry` takes a function); on
pull request 2 `bd44588b` (review fixes), `f69c4d59` (page prompt, timeouts), `e7fc9657`
(the out-of-date rule) and the merges. The last full gate on pull request 2 ran at
`e7fc9657` (5,122 backend, 2,071 frontend tests); the merge of `81508272` after it was
checked with lint, the type check and `tests/options_scoping` (621 tests) only.

## Review findings (review phase, step 7; 2026-12-02)

A fresh conversation ran the stack on both branches. Diff bases: pull request 1 is
`origin/dev...task/059-scoping-assessment`; pull request 2 is
`task/059-scoping-assessment...task/059-2-assessment`. Generated files, data files, the
evaluation answer keys and `docs/tasks/**` were left out of every review diff by an
exclude list; the lead checked the data files apart (valid shapes, no secret, no name,
key points are short sentences in our own words).

**Gates before any lane.** `make verify` passed on pull request 1 at `ec2255d3` (5,050
backend, 2,037 frontend tests) and on pull request 2 at `22baca64` (5,124 and 2,071),
the first full gate on that merge commit.

**Gates after the fixes.** `make verify` on pull request 1 after its first fix round
(5,058 backend, 2,041 frontend tests), and again at `e1f3756e` after its second fix round
and the merge of `origin/dev`, which had moved by 15 commits (5,089 backend tests, drift
check, 2,044 frontend tests). Pull request 2: `make verify` after its first fix round
(5,142 backend, 2,085 frontend tests); `make verify-fast` after its second (5,107 backend
tests); the full gate on its final merge `d3c6b6ed`, with `origin/dev` in it (5,175 backend tests,
drift check, 2,088 frontend tests). Only documents changed after these gates.

**Family flip.** Claude agents wrote every surface, so Codex anchored the review: one
adversarial read of each branch, and a re-review of each fix round. The Claude lanes
were the contract verifier, one security lane, `/code-review` at medium, the ponytail
review and the design lane. The conversation ran on Opus until the fix rounds and on
Fable after (the owner changed the model); `/code-review` therefore ran on Opus.

**Lanes and what each found.**

| Lane | Reviewer | Findings | Adopted | Declined or deferred | For the owner |
|---|---|---:|---:|---:|---:|
| Adversarial, pull request 1 | Codex | 10 | 6 | 4 | 0 |
| Adversarial, pull request 2 | Codex | 7 | 4 | 3 | 0 |
| `/code-review` medium, both | Claude (Opus) | 8 | 7 | 1 | 0 |
| Contract verifier, both | `contract-verifier` | 12 | 6 | 2 | 4 |
| Security, both | `agent-skills:security-auditor` | 5 low, 1 note | 3 | 3 | 1 |
| Ponytail review, both | Claude (Opus) | 7 | 3 | 3 | 1 |
| Design, both | `frontend-designer` | 10 and small items | 10 and most small items | 1 (kept the build) | polish round |
| Live traces | lead | 4 read | 0 | 4 (no fault) | 1 note |

Findings that two families made independently (high confidence): a failed sourced
sentence repaired into an own sentence loses its flag (Codex on both branches); an
option walk that keeps running after it is marked interrupted, beside a start fence that
saw parentless walks only (Codex and `/code-review`); `_measure_names` with no task
filter (Codex, the security lane, and the build's `/security-review`); one run's wait
clock running while another run holds the shared pool (`/code-review`, the ponytail
review, the build's exit security review).

Findings only one lane made: the summary repair sharing a route step, the claimed
follow-on cap that was not built, the stale ADR lines and the missing test of drivers
and powers (contract verifier); a note's line numbers not checked against its quote, the
retry that resent any error type, the usage lost on a failed attempt and the unchecked
page headline (Codex); the reservation that stuck after a failed commit and an
interrupted option walk failing its siblings' rows (`/code-review`); the two untested
bulk "fail the rows" paths (ponytail); a table row's citation opening only its first
document and the lost keyboard focus (design).

**Adopted and fixed.** Pull request 1 (`a5d1a5d0`, `445a1559`, `1e023962`, `d847ea66`,
`08b0f333`, `5cfc79d8`, `9b127a9c`):

- A ledger join with fewer than two known rows is skipped and its rows released.
- A first-read note is stored with the lines its quote is found on, not the model's.
- `_measure_names` filters by the task.
- The writer call is sent again only after an httpx transport failure of its stream
  (matched by class name: the reads package may import no HTTP client).
- `call_with_retry` keeps the usage of an attempt that failed with usage attached.
- A sentence the repair turns from sourced or counted into the model's own, and that
  still states a figure, stays flagged. The repair prompt already asks for "no figures";
  code now checks it. The downgrade itself stays (contract O16).
- The summary repair has its own route step (`baseline_write_summary_repair`).
- Measure text refuses control characters with a 422.
- A test that the analysts' drivers and powers become rows and the writer's links are
  stored; the timeout site for `measures_ledger_part` is 240 s; a stale comment; the
  unused `lines_for_chunk` is deleted.
- Screens: keyboard focus stays in and returns from the measure form; the baseline
  shows no kind word above its question; a list marker is dropped from a closed
  section's summary; the pencil sits in the row on a phone.
- ADR 0051 says what was built (no scoping scope embeds; chat's four tools over every
  document of the task; about 18 US dollars; a downgrade needs the scoping tasks removed
  first).

Pull request 2 (`7a82fc92`, merge `1af0fe87`, `998af282`, `a70d2185`, `5c2f9498`,
`49e35b2c`, `63a1541d`, `c0cca049`, `c45fdcce`, `b86033ae`, `31b8c2aa`):

- An option walk past its time limit stops before its next step. A new Assess or report
  rewrite is refused while any assessment walk of the task still runs. An interrupted
  walk fails only the rows it owns. A start whose commit fails leaves no reservation.
- An option's time limit counts from when its walk starts on a worker
  (`ASSESS_WALK_LIMIT_S`, 90 minutes); a walk queued for the shared pool is not timed;
  one ceiling for the parent (`ASSESS_WAIT_CEILING_S`, 12 hours). Both are starting
  values, not measured.
- The unattended follow-on keeps to the owner's run limit. The build record above said
  this was fixed in the build; it was not (`user_cap=None`), and now is.
- Tests for the two bulk paths (the wait running out; a stale row failed by the next
  start).
- The page headline is judged as a summary of the key findings and repaired once; one
  that still fails is not stored.
- After a chain repair that moves the critical link, the old reason is not stored.
- `scoping_report` is unique on task and generation (in the unmerged revision).
- The page and the report each have their own summary repair route step.
- Shared helpers in place of copies (`quote_lines`, `clean_text`, `fence`); a plan item
  id out of a comment; the public-read docstring names the route families.
- Screens: one citation marker for each document of a table row; "Comparable policies"
  as a part inside "Where it has been tried"; the report says it waits while options are
  assessed; quiet links in the comparison table; no Assess on an empty shortlist; Show
  all and Hide all on the page and the report; no-break spaces before middots; the
  progress card in the page's order; "What we searched for" as its own heading; an
  excluded option keeps its reason when assessed.

One older test changed what it sets up, not what it protects:
`test_sweep_fails_the_assessments_an_interrupted_assessment_walk_left_on_their_way` now
seeds a parent walk that lists its row, because a walk fails only its own rows. The
Codex re-review read the change and judged it sound; sibling isolation has its own test.

**Re-review of the fixes (Codex, fix diffs only).** Pull request 1: every fix sound;
four new points. Adopted: two notes that quote a repeated sentence were both given its
first place (`681c645f`, one matcher for a document); focus after a successful save or
remove, and a verified summary that kept its list marker (`000d3071`). Declined: a
trailing newline in a measure field is stripped, not refused (the stored value is
clean). Pull request 2: ten of twelve items fully closed and the changed test sound; two
new points. Adopted: a walk cut off during a step no longer commits that step's writes
(`4c90c8e5`, and `43e4e992`, which limits both stop checks to the assessment's option
walks so that longlist option searches and Theory of change item searches behave as
before, with a test). Deferred: the start reservation is held in one process's memory
(`docs/deferred.md`; the longlist opener works the same way).

**Third and last re-review (the second fix round).** Codex stopped part-way: the workspace
reached its spend cap. A fresh `deep-reasoner` ran the same read-only brief, so a Claude
reader stood in for this round. Verdict: all four commits (`681c645f`, `000d3071`,
`4c90c8e5`, `43e4e992`) fully close their findings; no test was weakened; no writer that
locks a running option walk's row does anything but end it, so the lock check cannot
judge a healthy walk as cut off; no walk kind other than the assessment's option walks
changes. Three low points stay open, because three rounds is the limit; they are in
`docs/deferred.md` and with the owner:

- A narrow race: a cut-off walk can store its own general failure reason before the
  parent stores the time-limit reason.
- A retry of a failed step on a cut-off walk still makes its model calls; the commit
  check then rolls it back.
- When the measure form closes during an unrelated reread of the baseline, focus can
  return to the pencil after the user has moved on. The reread wait added in `000d3071`
  is not needed with the query library's order of calls; the heading fallback is what
  fixed the fault.

Not tested: the branch where the lock is held by the parent, and the stop before a
later step of a longlist search (its test plan has one step).

**Declined, with the reason.**

- A failed first read does not fail the step (Codex): it is counted, the basis counts
  stay honest, and failing the step would rerun it through the runner's retry and fail
  the whole baseline on one stubborn document.
- Two parallel walks storing one record twice (Codex): not seen. The live task holds
  2,125 documents under 2,112 distinct keys after three walks at once; the repeats are
  Overton records with one title stored in one batch.
- A chain with a form problem is stored (Codex): the contract checks "as drawn" (T3);
  the form problems are kept for the later Theory of change task.
- Nested retries (Codex): `call_with_retry` and the runner's retry both exist on `dev`.
- "Add an option" waits for the status call (`/code-review`): a listed deviation, and a
  deferred item.
- `rewrite_page` has no caller (ponytail): it is contract B14's behaviour and the live
  checks used it; a route is deferred.
- The frontend's own limit of 10 (ponytail): the frontend and backend deploy together,
  and the server refuses with its own message.
- 1,000 first reads for a baseline (security): the owner's limit, set in the build.
- Titles as plain text in prompts, and a chat line read stored without a limit
  (security rulings on the build's leftovers): one `str.format` pass, no new channel;
  at most 36 rows for an answer, with no text.
- The report on a shortlist with options not assessed (design): the build follows the
  owner's ruling of 2026-12-01, not the annex, which is out of date on this point.

**Deferred to `docs/deferred.md`.** Scheme names from a first read carry no quote;
parallel walks can each pay for one document's first read; no cooldown on the report
rewrite; no limit on added measures; handles resolved by a query for each call; the
report's scope line is not checked; the reservation above; peak database connections
with five walks.

**Live traces (lead).** Live check 5's own record asked whether the final step of each
new option's chain, which has only "not about" placements, is a fault in placing. The
lead pulled the 19 placement calls from Langfuse and read the call for "If healthier
patterns persist, then childhood obesity falls" with its five documents. Their notes
report weight results (a null trial, a small measured fall, pooled reviews), and the
model placed all five "not about". This follows the Theory of change judge's rule, which
the placement prompt shares: a document tests a step only when the step's source
happened in it. No trial showed that healthier patterns persisted; the null trial is
placed as "refutes" on the earlier step, where diet and activity did not change. So it
is not a fault, and changing it would give the support words a second meaning. It is a
property for the owner's hand check: when a chain has an in-between state before its
outcome, the plot on the last step will usually read "Not enough evidence", and the
analyst's words carry the outcome trials. The other three points read (a placement call
at its 300 s timeout, one report summary shown without text after a failed repair, empty
preference checks) are as designed.

**Flagged deviations (§ Diff summary lists 20, not 22).** Confirmed as inside the
contract: the catalogue tool for analysts (B9); ledger corrections, powers and drivers
from the analysts' papers; `correctable` and the basis counts on `GET /baseline`; the
branch-site registry entry; acquisition of 400 for each source (the read limit is
1,000, not 400 as that bullet says); the 480 s analyst timeout; `classify` and
`appraise` kept for an option; the chain repair call; the plot shown (the owner ruled);
the compact encoding declined; no route for a page rewrite; quotes cut by code. Changed
by this review: the summary repair on a shared route step (it now has its own). Small
deviations that need the owner's sign-off as approval-gated changes: the column
`option.status_basis`; the wider list of stage keys; `ReferenceOut.source_id`; the
removed roll-up key `reasoning_label_missing` (it had no reader); chat's fourth tool
over every document of the task (BL9 says three tools over the baseline's documents).
Contradicts the contract, for the owner: the evaluation set covers one policy field.

**For the owner (open after this review).**

1. Q5 and A6: the evaluation set has answer keys for one policy field and two options;
   the contract asks for several fields.
2. Q7: there is no refinement-loop record for each prompt against criteria C1 to C11.
   The live checks record what changed in each prompt version, not a loop for each.
3. The approval-gated additions listed above.
4. On a public task an anonymous reader sees the user's preferences in words and the
   search queries on an option's assessment (the report read holds neither), as the
   longlist already shows.
5. Options run five at a time, and peak database connections were not measured (F7).
   The ponytail review counts up to five connections for a walk in its analysts step.
6. The property of the plot on a chain's last step (above).
7. R4 as built follows the owner's ruling of 2026-12-01 (a report is out of date only
   against the shortlisted options that are assessed), which differs from the
   contract's text; the sentence "For the owner's ruling, not changed" in the build's
   exit review above is superseded by `e7fc9657`.
8. The second polish round on the screens and the hand check of the texts (Q6, A7).

**Cost of the stack.** Subagent tokens, as the harness reported them: contract verifier
269 K, security 191 K, `/code-review` 184 K, ponytail 180 K, design 320 K, and about 58 K
for the Codex wrappers (Codex's own use is not counted here). The reasoning-class proxy
of 250 K was passed, mostly by the contract verifier on a rubric of 48 items across two
branches.

## Owner's live review (step 9; 2026-12-02)

The owner read the live task in the running app and asked for changes. All are built, on the
two branches, after `origin/dev` (task 068, announcements) was merged in.

**Gates after the changes and the merge.** First branch: 5,245 backend and 2,111 frontend tests
passed. Second branch: 5,338 and 2,162. All other gate steps pass. CI is green on both pull
requests. On the second branch, runs before the merge had one or two timing tests fail under
high machine load; each passed alone, and the final runs had none.

**Changes on the first branch.**

- The baseline's stored title is "Current policy and where it is heading".
- The sentence "Your changes are used in the longlist and in every assessment." is removed.
- Every group of the two measures tables starts closed.
- The scoping reads and baseline migration (`b8d2f4a6c1e3`) now follows the announcements
  migration (`6727acd9234c`), because both were built on the same parent.

**Changes on the second branch.**

- **Report title.** The report page read a field that is always empty for a report, so it showed
  no title. The writer now gives a title (`scoping_report_v3`), stored as the artefact title; it
  falls back to the plan's question.
- **Scope line.** Built by code, not by the model: "Compares N options with current policy in
  {where}.", plus a sentence when a shortlisted option could not be assessed. The count of
  longlist options not assessed is no longer stated (owner ruling).
- **Report citations.** The report prompt has a new rule: a finding, figure, case, date or
  condition keeps its citation in every section; only the comparison is the writer's own. Not
  yet checked on a live report.
- **Whole baseline for the assessment steps** (owner ruling; changes contract item BL7 for these
  steps). The option's search plan, the analysts and the page writer read the whole baseline
  text as plain prose, without citation marks, because a page may cite only documents held for
  its option. Prompts `option_search_plan_v2`, `option_analyst_v2`, `option_page_v4`. The
  longlist and shortlist steps keep the short form. Not yet checked on a live option: a rerun
  keeps the stored plan, papers and page of an option already assessed at its design.
- **Baseline search plan.** The baseline read returns the stored plan and the page shows "What
  we searched for", with the component the option page uses.
- **Shortlist count.** The done card counts the shortlisted options assessed now, not the
  options of the last run.
- **Agent pane.** An assessment walk had no card kind and fell back to the baseline's words and
  link. It now says "The options are assessed" and links to the report. A report rewrite is its
  own walk and keeps its own card.
- **Result tab** opens on the report once one is written.
- **"Show all"** sits after the key findings on the option page and the report.
- **Breadcrumb.** An option page opened from the report leads back to "Report".
- **Links to the option pages** in the report: "Read the assessment" under each name in the
  comparison table, and a list of links under "Options considered".
- **Preferences** (owner ruling). They are lines in the page header under the ratings, not a
  part of "Would it work here", and not in the contents. "Cannot be checked" is "Cannot tell".

**Measured for the owner's questions** (the live task, 14 stored texts, 1,657 sentences).

- First-read notes whose quote was not found in the document: 0 of 12,549.
- Citations dropped because they did not resolve: 1.
- Sourced sentences that failed a check and went to repair: 155 of 678. Flagged after repair: 3.
- Cited sentences: 58% in the baseline, about 45% on an option page, 29% in the report; the
  report's key findings had 1 cited sentence of 10 (the reason for the new citation rule).

**Open after this review.**

- The live check of the new report prompt and of the whole baseline in the assessment steps.
- A plan wish about what the option achieves can be stored as a consideration and is then never
  checked as a preference (`docs/deferred.md`, Options scoping).
- A local database that already ran the two scoping migrations does not run the announcements
  migration; its statements must be applied by hand. Staging and production are not affected.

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

**Pull request 2.** The `simplify` skill ran on `git diff task/059-scoping-assessment...HEAD`
(a deep-reasoner with four read-only reviewers); 22 files, 211 lines added and 266
removed; `make verify-fast` (5,067 tests) and `make frontend-verify-fast` (2,069 tests)
pass. Changed: the assess modules reuse the baseline's helpers (the NUL scrub, the paper
store, the document metadata read, handle resolution, the walk id read, `joinAnd`); two
copies of the listed-ids parse and of the ledger-to-JSON block became one each; dead
constants, a field and two parameters went; the screen writes its decisions in one
insert. Left, with the reason: the assessment opener repeats the longlist opener's
admission steps (a design change across three openers); the follow-on threaded as an
executor parameter; the structured-call block repeated seven times; three copies of
`papers_text` (their output feeds prompts, so a merge needs a byte check); several
repeated cheap reads. The pass also raised five suspected faults; the two confirmed so far
(the no-op NUL scrub, fixed in `51eab3ac`; reference numbers missing on table rows) and
the others are handled in the fix commit that follows.

## Intent & assumptions

The build follows contract revision 3.4 and the plan. Where the build had to choose, it
chose the reading that keeps a model's judgement in a prompt and a count or a check in
code. Assumptions that a reader should know:

- Options scoping is not on staging with stored data, so no old stored baseline or plan
  is converted (one validator ignores a stored `depth`).
- The laptop's dev database stands in for staging in every live check.
- Prices are list prices from Langfuse; a failed call that records no usage is not
  counted.

## Known unverified items

- F7 (above), the staging live check (A5 on staging) and the staging timings (Q8): they
  need deployment.
- A3b (the longlist built on the old baseline against the new one): not run. The old
  baseline path is deleted on this branch; the comparison would need a run from `dev`.
- The migrations were not run on a copy of staging data (round trips pass in the tests).
- The evaluation set covers one policy field and two options.
- The owner's polish pass on the screens and the owner's hand check of the texts (Q6,
  A7) are open. The A4 ruling is made (show the plot).
- A second-family (Codex) review, `/code-review` and the security lane ran in the review
  phase (§ Review findings).
- Q7: no refinement-loop record for each prompt.

## Public safety

No secret, account id or personal name is in the diff. The evaluation answer keys hold
our own wording and links, no copied text (the Blueprint site states no licence). The
live check outputs, the Langfuse exports and the research notes stay in gitignored
folders. The runtime sends no project data to a new outside service: the same model
provider and the same two search sources as before; the options-scoping scopes now send
nothing to the embedding model.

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
| Baseline and longlist screens, both agent polish passes | frontend-designer |
| Fixes after live baselines 1 to 3 (code) | deep-reasoner; prompts by the lead |
| Evaluation scripts and their tests | deep-reasoner; the matching prompt, the briefing prompt and the answer keys by the lead (Blueprint facts collected by a researcher) |
| Live baselines 1 to 4, live checks 1 and 2, A3c | builder |
| Summary repair (code) | deep-reasoner; prompt by the lead |
| Simplification passes | deep-reasoner with opus reviewers |
| Timeout changes, the NUL scrub fix, merge resolutions | lead |
| Pull request 2: every prompt module under `options_scoping/assess/` | lead |
| Pull request 2: schema revision 2, the walks, the option steps, the chain, the page, preferences, the report, the routes | deep-reasoner |
| Pull request 2: assessment and report screens, both agent polish passes | frontend-designer |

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

- Cost: a five-option task is estimated at about 18 US dollars against 10 to 13 accepted.
  The largest parts are the option analysts (about 1.7 US dollars an option) and the
  baseline analysts. Candidates: fewer analysts for an option, a cheaper model for tool
  turns, a smaller document limit.
- The count by scheme counts a document once for each scheme it names; A4 shows it
  inflated. The fix belongs in the shared rule, with the owner's word (contract T3).
- A compact encoding of the writer's output.
- A cache for handle lookups and loaded documents in the tools; a one-row read after a
  measure change; `mark_status` split so that no transaction is open through a model call.
- One admission path for the three walk openers.
- Considerations (cost, time, workforce) are not checked against an assessed option; only
  preferences are (contract B13).
- The evaluation set in more policy fields; a run on staging.
- The old feasibility check script `run_check_7_writing_mode.py` imports a deleted module.
- A walk fails when the analysts step fails after retries; the rerun reuses stored papers
  but a person must start it.
- Starting the backend marks running walks as interrupted, so a reload during `make dev`
  ends a long walk.

## Deferred work

Seams left open → [docs/deferred.md](../../deferred.md).
