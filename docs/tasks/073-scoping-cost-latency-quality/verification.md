# Verification: 073-scoping-cost-latency-quality

Evidence for the build of this slice (steps 5 and 6). Ids and terms are those of
[contract.md](contract.md); the plan is [plan.md](plan.md). The raw records (probe scripts,
logs, result files, prompt diffs) are in the task's `research/build/` folder, which is not
committed. This file holds totals and counts only: no document text, no page text, no task id
beside a user name, no key.

The build ran on 9 December 2026 in one conversation. The review stack has not run: it runs
in a fresh conversation.

## Summary

| | |
|---|---|
| Landed | M1 · L1, L3, L4, L5, L6, L7, L8, L9 · C1 (analyst steps), C2, C3, C4, C5 · D1, D2, D3, D4, D5, D6, D7, D8, D9 · V1, V2 · S1, S2 · F1, F2, F3, F5, F6 · K1 · U1, U2, U3, U4 · R1 |
| Landed in part | F4: a file that does not exist and a document with no address are not queued again. "A host refused every address" is not built (it needs a stored list of the reasons for each address, which needs a column). |
| Stopped | L2: the load test on event-log appends failed its pass rule (§ Phase 0, X3). It is a laptop measurement. SC4 is put back and ADR 0053 carries an amendment note. |
| Not built, by owner ruling | C1 for the four other steps (plan § 0, R-7). |
| Failed check, for the owner | A4, the content check for C1 to C5, failed its fixed rule. A blind reading then preferred the new papers in 16 of 23 pairs. C1 to C5 are in the branch (§ A4). |
| Waiting for the owner | C1 to C5 after A4; T1 and T2 (the blind pairs are ready); the quota rule for L4, L6, L7, L8, V1, V2 (in the code at the new values, each in a commit that can be reverted alone); the 12 judge flips of A5; whether L2 is reopened on staging. |
| Not run in the build | A7, A8, A9: the live check on staging runs after the merge to `dev` (plan § 6, R-20). |

## Commands run

| Command | Result | Notes |
|---|---:|---|
| `make verify` at build open (`bed700a2`) | pass, with a note | Backend tests 5,494 passed, 2 failed under machine load and passed alone. The other steps were run one by one and passed. |
| `make verify` at the join of group 2 | pass, with a note | Backend tests 5,536 passed, 5 failed under load, all 5 passed alone. Other steps passed. Frontend: 162 files, 2,259 tests. |
| **`make verify` at the step-6 exit** (commit `08d0e46b`, the simplified code) | **pass, with a note** | Backend tests: **5,588 passed, 1 failed** (`test_an_option_walk_queued_for_the_shared_pool_is_not_failed_for_time`). That test passed twice when run alone (15 s each). Because the failed test stops the `verify` target, the other steps were then run one by one, on the same tree, and all passed: `typecheck` (677 source files), `lint`, `build`, `infra test`, `okf-validate`, `eval-check`, `audit-paths`, `rules-check`, `prompt-guard` (77 prompt files unchanged), `font-guard`, `drift-check`, `frontend-verify` (162 files, 2,259 tests). |

The one test that fails inside the parallel suite is a timing test with an 8-second limit for
each walk. It also failed in the build-open baseline run and passes alone on every tree of
this build. It is in § Known unverified items. No commit was made on any other red.

The full suite was also run several times while other agents loaded the machine. Those runs
showed between 3 and 85 failures in files the build did not touch (timeouts, refused database
connections, one restart of the shared Postgres server). They are not evidence and are not
listed here; § Review handoff has the lesson.

## Phase 0: facts proved at build open

| Id | Fact | Result |
|---|---|---|
| X1 | `make verify` on the build-open commit (`bed700a2`) | Backend tests: 5,494 passed, 2 failed while other checks loaded the machine; both pass when run alone. Every other step of `make verify` was then run one by one and passed. See § Known unverified items for the two load-sensitive tests. |
| X2 (A3) | The cache check | **Pass.** Table below. |
| X3 | L2 condition 4: event-log appends with one more child and a working parent | **Fail.** L2 stops. Table below. |
| X4 | L2 conditions 1, 2, 3, 5 on paper | Not needed: L2 stopped on condition 4. |
| X5 | The path by which a baseline document reaches a page (D2) | Path (a) confirmed: the baseline's driver rows carry document handles in their `evidence` and `size` text (9 of 9 and 5 of 9 driver rows of the reference task; 19 of 19 and 15 of 19 on an earlier local task). Measure rows carried none. |
| X6 | The S2 fault | Reproduced by a route test that failed before the fix (the added option held no place). |
| X7 | The GPT-6.2 Sol probe | **Pass.** Table below. |
| X8 | `deferred.md` entry on `uq_ser_memo` | Not checked in the build; for step 8. |
| X9 | Where the replays read stored rows | Two local reference runs on the build-open code (plan § 0, R-1). See § Reference runs. |

### A3: the cache check (41 calls, 1.23 USD, route `bedrock`, standard tier)

Method: the product's request builders and client, cache mode `auto`, a fresh random first
line in the system prompt for each block, first-time successes only. The request under test
was the planned one: one user message of text parts, the shared part with a cache breakpoint,
the question last.

| # | Question | Result |
|---|---|---|
| 1 | Does turn two of a paper read its own chain? | Yes: 99.99% of turn one's input, in both repeats. Pass (rule: 90%). |
| 2 | Does a sibling started after the leader's first turn read the shared start? | Yes: 100% of the shared start (about 35,450 tokens) at gaps of 0 s, 0.25 s and 1 s, two repeats each. Pass. Shortest gap that works: 0 s. |
| 3a | Does a different response format break the read? | Yes: the follower read 0. |
| 3b | A different tool list? A different system prompt? | Yes, each: the follower read 0. |
| 3c | Do two breakpoints in one message work? | Yes: the second-wave leader read the first part (35,451 tokens); its follower read 99.47% of its input. |
| 3d | Does the entry live four minutes? | Yes: read in full after 240 s. |
| 4 | Baseline analysts | `now` and `outlook` share a start (about 39,900 tokens; the follower read 99.68%). `drivers` and `in_place` have their own response formats and cannot share. |

Sixteen of the 41 calls were in blocks that were thrown away because the probe's own output
cap cut an answer; no call failed at the provider.

The check was repeated on the built request builders: see § A4.

### X3: event-log appends under the L2 load (no paid calls)

Method (plan § 0, R-2): the real `screen`, `classify`, `appraise` and `extract` steps through
the runner's own step path over 60 seeded documents (one retracted), with a fake model
backend that sleeps 0.2 to 0.5 s for each call, while 12 child threads each append 81 events
(the largest count of a real child search walk in the local database) to the same task's log
over 30 s. Twenty runs.

| Pass rule | Measured | Verdict |
|---|---|---|
| No append error escapes | 72 errors (tries used up) in 17 of 20 runs; one failed a real step | Fail |
| Largest retry count at most 16 of 32 | 31, in every run | Fail |
| No child waits more than 5 s in total | Worst child 25.5 s; above 5 s in 11 of 20 runs | Fail |

A control with the 12 children only, and no parent steps, also failed all three parts (101
errors; worst child 64.6 s). The test packs a child's events into 30 s, where a real child
spreads them over about 276 s (median), so it is harsher than a real walk. It still shows
that the `max+1` allocation with 32 tries has little room, before L2 adds load. Every wait
seen was an insert into the event log waiting on another transaction's uncommitted row with
the same sequence number; the parent's step transaction stayed open for up to 6 s. One
further fact: a lifecycle append that uses up its tries raises outside the step's error
handling, so it would end the walk, not fail a step.

**This is a laptop measurement** (Postgres in Docker on the build machine, a fake model
backend, events packed more densely than in a real walk). The owner noted on 9 December that
timings and retries measured on a laptop do not necessarily reflect staging or production.
The plan's rule stops L2 on this result, and the build followed the rule. The result does not
show how the event log behaves on staging: L2 can be reopened with a measurement there.

### X7: the GPT-6.2 Sol probe (0.03 USD)

The id `global.openai.gpt-6.2-sol` answers on route `bedrock`. The direct-route id
(`gpt-6.2-sol`) was not called.

| Call | Feature | Result |
|---|---|---|
| 1 | Structured output, effort `low` (`longlist_discover` wire) | Pass |
| 2 | Structured output, effort `medium` (`toc_verdict` wire) | Pass |
| 3a | Streamed structured output as `baseline_write` and `scoping_report` send it | Pass |
| 3b | Streamed structured output as `toc_report` and `toc_draft` send it | Pass (89 pieces, first at 0.82 s) |
| 4 | Explicit cache mode with a system breakpoint, sent twice | Pass (5,120 tokens written, then 5,120 read) |
| 5 | Tools | Not needed: no strong-tier step sends tools |
| 6 | Image input as `toc_import` sends it | Pass |

A control call with a real puzzle showed that GPT-6.2 Sol reasons at both settings (76
reasoning tokens at `medium`, 53 at `low`; GPT-6.1 Sol used 115 and 88) and reports them in
the same usage field. On tiny prompts it spent none.

Price (read on 9 December 2026 from the provider's price page, Standard table, requests up to
272,000 input tokens): 2.00 / 0.10 / 10.00 USD for each million input / cached input / output
tokens. This is the same as GPT-6.1 Sol. The Bedrock price page lists no price for the model;
the repository's rule is that the Bedrock route charges the first-party rates.

## Reference runs (plan § 0, R-1)

Two local runs of Options scoping on the build-open code (`bed700a2`), route `bedrock`, five
options each, with no named or added option. Their stored rows are the data for A4, A4b, A5
and the blind tests. No staging data was copied.

| | Run 1 (childhood obesity) | Run 2 (safe AI in schools) |
|---|---|---|
| Result | Complete: five option pages and a report | Four of five option pages; the report covers three options. The laptop slept during the assessment, and one option failed page writing twice |
| Cost (`scripts/cost_per_run.py`) | 18.59 USD | 14.46 USD (a floor: trace names were lost during sleep) |
| Floor-trigger check-ins | None fired | None fired |

Total 33.05 USD. The estimate was about 30 USD.

These runs are **not** the "before" of the before-and-after table. Their timings and retried
calls were measured on a laptop (in-process fetch, a shared machine, sleep) and do not
reflect staging. The build uses them for stored content, counts and cost only. One count from
them fed X3: a longlist child search walk appends 72 to 83 events (median 79).

## A4: the content check for C1 to C5, and the cache check on the built requests

Subjects: the first three shortlisted options of run 1 and its baseline. R1 and R2 are two
runs of the analyst step on the old code; N is one run on the new code (`5b701730`). All from
the same stored inputs, each on its own database copy. Counted by script. 745 calls and
33.63 USD with the bisect (estimate: 18, and up to 14 more for a bisect).

**Result against the pass rule that the plan fixed: fail.**

| Measure (R1 / R2 / N) | Option 1 | Option 2 | Option 3 | Baseline |
|---|---|---|---|---|
| Papers written | 6/6/6 pass | 6/6/6 pass | 6/6/6 pass | 5/5/5 pass |
| Distinct documents cited (N ≥ 0.9 × lower R) | 33/31/34 pass | 30/29/35 pass | 25/25/30 pass | 79/75/66 **fail** (needs 67.5) |
| Overlap of cited sets: mean J(N,R) against J(R1,R2) − 0.05 | 0.760 against 0.832 **fail** | 0.655 against 0.794 **fail** | 0.693 against 0.873 **fail** | 0.538 against 0.661 **fail** |
| Figures found in their cited lines | 23/24/17 **fail** (needs 20.7) | 22/31/21 pass | 8/27/15 pass | 17/15/12 **fail** (needs 13.5) |
| `looked_for_not_found` items, each paper | pass | pass | pass | pass |
| Papers that ran out of tool calls | 0/0/0 pass | 0/0/0 pass | 0/0/0 pass | 0/1/0 pass |
| Documents opened or preloaded, each paper | pass | pass | pass | pass |

Cost of one analyst run (R1 / R2 / N): option 1: 1.87 / 1.88 / 1.37 USD; option 2: 1.85 /
1.84 / 1.43; option 3: 1.68 / 1.69 / 1.22; baseline: 1.90 / 1.89 / 2.18. So the options cost
about 26% less and the baseline about 15% more.

**The cache check on the built request builders (plan § 0, R-8): pass.** In the N runs a
follower's first turn read 99.99% to 100.06% of the shared start in every subject (options:
`views`, `takes`, `impact`; baseline: `outlook`), and turn two of every paper read at least
99.99% of turn one's input. On the old code a follower read nothing.

**Bisect (the plan's answer to a failed A4).** One run of each earlier commit of the cost
lane, against the same R1 and R2.

| Variant | Baseline | Options |
|---|---|---|
| C3 only | passes every row | not run |
| C3 + C4 | passes every row | not run |
| C3 + C4 + C2 | — | option 1 passes the overlap row; options 2 and 3 fail it |
| + C1 (no preloaded notes) | — | all three fail the overlap row |
| N (+ C5) | fails four rows | all three fail the overlap row |

- **Baseline:** the evidence points to C1 (the reordered brief and the leader-then-followers
  start), on one run of each variant.
- **Options:** no single item is isolated. Taking C5 out does not restore the overlap, and
  the figures row flips between variants with no pattern.
- **Weaknesses of the check, stated plainly.** (1) A confound that the lead's brief did not
  hold fixed: the old code reads up to 150 documents for an option, and every new-code
  variant reads up to 300 (V2). The option scopes hold 174 to 192 documents. N cites only 1
  to 3 documents from outside the earlier 150, so this explains little, but it is not
  excluded. (2) One run of each variant: the run-to-run variation of a variant is not
  measured. (3) The reference overlap J(R1,R2) comes from one pair of runs.
- N does not get figures wrong more often (its share of stated figures found in the cited
  lines is inside or above the range of R1 and R2). Where it fails that row, it states fewer
  figures in sentences that carry a line citation.

**Blind reading (the owner asked on 9 December: "Which looks better?").** Five readers who
did not know which side was which compared the 23 pairs of papers (R1 against N), and 11
pairs of R1 against R2 as the measure of run-to-run variation. One reader for each pair.

| | New better | Old better | Same |
|---|---|---|---|
| Old against new, 23 pairs | 16 (5 clear, 11 slight) | 7 (all slight) | 0 |
| Old against old, 11 pairs | — | one side preferred in 8 (1 clear, 7 slight) | 3 |

By subject (new / old): option 1: 3 / 3; option 2: 6 / 0; option 3: 4 / 2; baseline: 3 / 2.
By head (new / old / same): answers every part of the question 14 / 3 / 6; evidence about the
place 11 / 2 / 10; citations a writer can use 10 / 5 / 8; gaps stated 6 / 1 / 16; depth
7 / 8 / 8; figures 6 / 10 / 7; named cases 6 / 9 / 8; balance 5 / 5 / 13.

**Where this leaves C1 to C5.** By the contract's stop rule, a change that fails its content
check goes to the owner. The lead's reading: the new papers are at least as good; the failed
overlap rule mostly measured run-to-run variation and the larger read limit; the old papers
are a little ahead on figures and named cases. C1 to C5 are in the branch. **The owner has
not ruled.** Group 3 can be reverted as a whole (plan § 7). The pairs are on disk for the
owner to read blind.

## A4b: the first-read replay (D3, C3)

200 stored first reads of run 1 were read again with the new prompt, in memory. 1.00 USD for
both replays.

| | Stored (old code) | New |
|---|---|---|
| Notes kept, same 200 documents | 1,832 | 2,024 |
| Notes dropped (old: quote not found; new: range outside the text) | — | 0 |
| Mean output tokens for each read | 1,778 | 1,531 |

**Pass**: not fewer notes are kept. Pointer quality, for the owner (rubric 16): in a sample
of 100 new notes (50 with a figure, 50 without), judged by a second model that saw only the
note and its lines, the lines did not support the note in 2 of 50 notes with a figure (4%)
and 0 of 50 without. They supported it only in part in 19 of 50 and 15 of 50.

One change followed from the replay. 27% of the new notes pointed to more than 8 lines. The
first build cut the stored pointer to its first 8 lines, and most of those cut notes were
judged "partly". The code now keeps the reader's whole range as the pointer and cuts only the
stored quote to 8 lines (commit `08d0e46b`). The replay was not run again after that change.

## A5: the judge replay (D5)

| Set | Fail to pass | Pass to fail | Unchanged fail | Unchanged pass |
|---|---|---|---|---|
| 300 stored claims (the 4 stored failures and a sample of passes) | 2 | 12 | 2 | 284 |
| The task's 55 first-pass failures, from the stored judge calls | 20 | — | 35 | — |
| The other claims in those calls | — | 10 | — | 216 |

- Every flip was read. Of the 22 fail-to-pass flips: 5 were failures only about the title,
  year or publisher (the fault D5 fixes); 13 look like the judge's own variation; 4 look
  wrong. All 22 pass-to-fail flips have a defensible new verdict.
- **For the owner:** 12 fail-to-pass flips (10 distinct sentences) are on claims that the
  cited text does not fully support for a reason other than title, year or publisher. The
  list is in the replay's result file.
- Judge variation: of 30 failures judged twice with the new envelope, 3 changed between pass
  and fail (10%).
- 30 unchanged verdicts were sampled and all read as reasonable.
- The test that the Evidence search judge request is byte-identical passes
  (`backend/tests/evidence_search/synthesis/test_judge_request_bytes.py`). Scoping stores its
  own envelope version (`scoping_envelope_v1`).
- The second set was added during the replay, because the database keeps only four failures:
  a repaired sentence is stored with its new verdict.

## A6: the blind page tests T1 and T2

Nine options (five of run 1, four of run 2), three pages each, written in memory by the old
code. A marker that did not know the labels compared each pair. 5.52 USD.

| Test | A (today) better | Variant better | Same | Counts, A → variant, over nine pages |
|---|---|---|---|---|
| T1: without the `here` paper | 31 | 17 | 24 | figures 415 → 399; named schemes 33 → 33; documents cited 133 → 132; words 24,165 → 22,938. The section on whether it would work in the place: conditions rows 74 → 57, documents 50 → 40 |
| T2: with the `looked_for_not_found` lists | 15 | 21 | 36 | figures 415 → 401; named schemes 33 → 31; documents cited 133 → 136; words 24,165 → 23,934 |

- T1 by head (A / B / same): accuracy 6/1/2; completeness 7/0/2; figures 4/4/1; schemes
  3/3/3; UK sources 3/3/3; unknowns 3/0/6; neutrality 2/0/7; readability 3/6/0.
- T2 by head (A / C / same): accuracy 3/4/2; completeness 2/4/3; figures 2/4/3; schemes
  2/2/5; UK sources 1/3/5; unknowns 0/1/8; neutrality 1/0/8; readability 4/3/2.
- The preference check of T1 could not be tested: neither reference plan has a preference
  besides the default, which the old code leaves out, so there were no stored checks.
- Limits: one marker model, one pass for each pair, nine pairs for each test, no run to
  measure the marker's own variation.
- **Status: the pairs are ready for the owner (two pairs for each test, blind, with a sealed
  key). The owner has not decided.** T1a and T2a are not in the code; Phase 13 did not run.

## End-to-end command

One Options scoping task from the plan to the report on stub backends (plan § 0, R-13), on
commit `0bb88777`, through the real HTTP routes of a backend on port 8020. The product's stub
setup has no search backend, so the run adds one scratch search double (no network) through
a scratch launcher. `H` is the scratch folder `research/build/stub-e2e/` (not committed).

```bash
$H/setup-db.sh   # create policy_atlas_e2e073, alembic upgrade head, seed the dev user
cd <worktree>/backend && uv run python -m policy_atlas.api.dev_issuer mint --dir $H/.dev-issuer \
  --sub dev-user --client-id policy-atlas-dev --ttl 14400 2>/dev/null | tail -1 > <token file>
FIXTURE_SEARCH_MODE=fresh $H/start-server.sh &      # PA_BACKEND_MODE=stub, port 8020
cd <worktree>/backend && RUN_LABEL=run-fresh PA_TOKEN_FILE=<token file> \
  DATABASE_URL=postgresql+psycopg://policy_atlas:policy_atlas@localhost:5432/policy_atlas_e2e073 \
  uv run python $H/flow.py
docker compose exec -T db psql -U policy_atlas -d policy_atlas_e2e073 -v t="'<task id>'" < $H/counts.sql
```

| Step | Result |
|---|---|
| Plan with one option named at planning | Plan ready; the named option stored |
| Baseline walk | Paused once, at the baseline gate; continued |
| Longlist walk | Succeeded; no check-in; `awaiting_shortlist_review` true |
| Add one option at the review | The option held an *added by you* place at once; the named option kept its place; the pick stayed |
| Start the assessment | By the button's route (three options). The chat verb cannot be driven on stubs: the stub sort always answers "other". The verb is covered by its route tests |
| End | Every walk succeeded; the report exists; `awaiting_shortlist_review` false |

Counts from the database (rubric row 14, on stubs): each held document of the baseline (4)
and of the option walks (26, 26 and 2) has exactly one screen, one classify and one
first-read result. Each of the 64 screened-in longlist documents has one extraction record.
All 52 first reads were made inside the fetch stage (L1); the `first_read` step made none.
The only pause was the baseline gate; one fired trigger was recorded as a flag (K1). Two
baseline documents joined each option's set (V1).

## Diff summary

56 commits on `task/073-scoping-cost-latency-quality` after the design commit; 121 files.
Commit bodies carry the contract's group number. Not pushed.

| Group | What changed |
|---|---|
| 1 | **M1.** The strong tier is GPT-6.2 Sol on the three routes; price rows (the 6.1 row stays for stored runs); the evaluation script's review model; pins and fixtures. One commit. |
| 2 | **R1** rename. **D1** the number check skips years, days of the month, ages and clock times. **D4** the placement quote is the document's own words. **D6** later writers receive the flagged sentences. **D7** guidance on naming people. **D8** card status lines and the level words. **D9** the default preference reaches the preference check; `constrain` receives the assumptions. **S1, S2** user places. **K1** flags without pauses. **L3 to L9** waits, widths and a search log line. **F2 to F6** fetch and search. **U1, U2** frontend. |
| 3 | **C3** unread output removed and the ran-out line. **C4** smaller tool results for analysts. **C2** one response format for five papers. **C1** the shared cached start and the leader-then-followers start. **C5** core notes in the shared start. |
| 4 | **L1** the first read as documents land. **F1** open copies. **V1** baseline documents in option sets. **V2** read limit 300 (the search cap stays 150). **D2** no document handle in the baseline text that a writer cannot cite. **D3** notes by line range. **D5** the scoping judge sees title, year and publisher. **U3** the review status. **U4** the "assess" verb and the guidance line. Also the documents for the stopped L2. |

### Deviations from the contract or the plan (flagged, for the review)

1. **L2 stopped** (contract § L2 conditions, point 4). SC4 is put back in
   `docs/specs/capabilities/options-scoping/components.md` with a line in `docs/specs/log.md`;
   ADR 0053 carries an amendment note on decision 1. The stop rests on a laptop measurement.
2. **F4 landed in part.** A stored reason of "no such file" or "no address" is lasting and is
   not queued again. "A host refused every address" needs the reasons for each address, which
   are not stored; the row has no JSON column to hold them.
3. **F5 is wider than the contract's words.** Any HTML page with no readable text that holds
   a script or a stub marker is recorded as a refusal by the host, not only Elsevier's page.
4. **A4 failed its fixed rule and C1 to C5 stay in the branch**, for the owner (§ A4).
5. **D3:** a note keeps the whole range the reader gave; only its quote is cut to eight lines.
   Quote matching is gone, so three tests of the old matching were rewritten.
6. **S1:** no prompt edit; the shortlist prompt already fixes the reader's places. Three
   behaviours to know: two duplicates named at planning both stay (a user place is never
   merged away); a planning-named option that `constrain` excludes loses its place and does
   not get it back, while a place given by hand survives an exclusion; if the shortlist step
   fails, an excluded named option keeps its place until the next good run.
7. **D8:** the API shape did not change (the option already carried the fields), so the
   approved "new fields on the card read model" gate was not used. The home government shows
   only when the status names no place, as the existing helper already decides.
8. **U3:** the fallback field was needed (`awaiting_shortlist_review` on the task read). The
   status bar and the browser title are unchanged: the status bar shows only during a run,
   and the title marker is a notice of an unseen finish.
9. **U4:** `TurnActionOut.option_id` became optional, because "assess" names no single
   option. One label was written by the lane and kept: "Assess the shortlist". On confirm,
   the turn stores "The assessment has started." and then opens the walk; a refusal rewrites
   the reply, and any other error leaves that reply in place (the "add" verb has the same
   exposure).
10. **K1:** the watch never promotes a boundary in a scoping walk today, so the two edits at
    the promotion sites are a guard; their test replaces the watch's observation. The
    baseline chain has no appraise step, so the tests use the classify boundary.
11. **L7:** tested for the option screen call; no test for the placement call (the stub
    chain gives it no documents).
12. **V1:** the count of documents held from the baseline is stored in the basis and is not
    in the API contract. Reverting V1 alone also needs D2's two page tests dropped or
    rewritten.
13. **F1:** most of the code is in `ingest_full_text.py`, not `fetch_live.py`, because the
    address loop lives there. A PDF found from an open copy's landing page is recorded under
    the route `pdf`, so the count of open copies is a floor. A row stored as "no such file"
    before open copies existed is not tried again.
14. **Tests whose assertions changed** (rubric row 5), each because the behaviour changed:
    the shortlist "A walk is running." description (U1); two number-check cases (D1); the
    retry range of the ingest worker (L3); the rerun counts of the ingest stage (F4); the
    semantic pacing test (F6); the order in which the fake Overton backend receives calls
    (L5; the recorded order is still asserted); the ran-out paper (C3); three first-read
    quote tests (D3); two entries of the register of capability branches (added for K1, then
    removed when the rule became a field of the capability spec); the plan data that
    `constrain` receives (D9); the mock API's "suggest still adds one place" set-up (S2).
    No test was deleted without a replacement, skipped or marked expected to fail.
15. **Order:** the replays A4b and A5 ran after the prompt pins, not before.
16. **Paid checks cost about 74 USD** (reference runs 33.05, A4 with bisect 33.63, blind page
    tests 5.52, A3 1.23, replays 1.00, Sol probe 0.03) against the plan's 30 to 50. The owner
    was told at about 70 USD and approved the blind tests.

## Prompt re-pins

`make prompt-guard` passes. The diffs are saved in `research/build/prompt-diff-*.diff`.

| Pin | Files | What changed |
|---|---|---|
| 1 (group 2) | `assess/placement_prompt.py`, `assess/page_prompt.py`, `assess/report_prompt.py`, `reads/written_prompt.py`, `constrain/constrain_prompt.py`, `shortlist/shortlist_prompt.py` | D4 quote wording; D6 block of sentences that failed a source check; D7 guidance; D9 plan line; the level words |
| 2 (lanes A and 12) | `reads/analyst_prompt.py`, `assess/analyst_prompt.py`, `baseline/analyst_prompt.py`, `reads/first_read_prompt.py`, `runtime/longlist_verbs_prompt.py` | C1 to C3 and C5: fields removed, the question last, parts with breakpoints, the core notes block; U4: the "assess" kind |
| 3 (lane B) | `reads/first_read_prompt.py` | D3: line range in place of a reprinted quote |

No prompt version constant was bumped: no stored row is keyed by one of them. The file
`backend/tests/core/data/request_capture_responses.json` pins a fingerprint of every model
request and was regenerated at each pin.

## Simplification (build step 5c)

Four reviewers read the slice's diff (reuse, simplification, efficiency, altitude). A fifth
agent applied the findings that keep behaviour; commits `b5469617` to `581068a3`.

**Applied:** whether floor triggers pause is a field of the capability spec, not two
comparisons in the runner; one home for document metadata (no in-function import); one home
for the handle pattern; the review predicate moved beside the shortlist reads; the open-copy
route no longer rebuilds the metadata; the scoping extract width lives with the assessment
limits; the early reader holds its lock only for its counters, keeps failed state once and
closes in one place; the fetch stage polls only rows not yet handed over; the
leader-then-followers gate is a parameter of the analyst run; one proposal turn for "assess";
a dead parameter and a restating docstring removed; the shown task status computed once in
the client; the report link built by the existing helper.

**Found and not applied** (structural or not worth it; § Review handoff lists them for
`deferred.md`): a shared base for the early reader and the stage embedder; search counts
returned with the records; failed early reads on a row in place of the event payload; status
lines rendered once by the server; a batch query for the task list's review flag; the nearly
dead year-range branch of the number pattern; a single pass that removes handles from the
joined baseline text (it changes bytes: a handle after a newline inside JSON would survive);
a separate pacer class; a shared helper for "the baseline's documents" (the two callers do
not follow the same rule); four small repeated reads.

## Checks beyond the build

- **Deterministic tests:** each behaviour id that landed has a focused test at a public
  boundary (A2); the lane reports name them. No test asserts a style class name.
- **Not run in the build:** A7, A8 and A9 (the live check on staging, plan § 6). They run
  after the merge to `dev` and the staging deploy, before production.
- **Live check of one field:** the live OpenAlex API accepts `locations` in its field list
  (one unauthenticated search, HTTP 200, open copies returned).
- **Browser:** the frontend lane took screenshots in mock mode for U1 and U2. The run trace's
  guidance line (U4) and the review status (U3) were not looked at in a browser.

## Intent & assumptions

- The quota-gated values (L4, L6, L7, L8, V1, V2) are in the branch at their new values, each
  in a commit that can be reverted alone. On 9 December the owner asked whether the wider
  pools need to wait for the quota raise at all. The fact given: the "Luna near its limit"
  figure is account-wide (production, staging and local development share one account), has
  no label for the environment, and covers days with local live runs; AWS refused no Luna
  call in 14 days. **The owner has not ruled.** The live check measures fast-tier tokens for
  each minute on staging.
- `origin/dev` moved during the build (pull request 164, frontend information pages). It is
  not merged into the task branch; the files do not overlap with this slice's.

## Known unverified items

1. `test_an_option_walk_queued_for_the_shared_pool_is_not_failed_for_time` fails inside the
   parallel suite and passes alone, at build open and at the exit. Not caused by this slice;
   not fixed by it.
2. L2's stop rests on a laptop load test (§ X3).
3. A4's failure and its confound (§ A4). The blind reading had one reader for each pair.
4. The live behaviour of everything that needs staging: stage times, cost, cache share on
   real walks, fast-tier use, the early first read with the queue-driven fetch workers
   (locally the fetch runs in process), the event-log append retries (the log line for the
   retry count was planned for L2 and is not built), the "assess" verb with the real sort
   model, GPT-6.2 Sol on full prompts.
5. The direct-route id `gpt-6.2-sol` was not called.
6. A4b was not run again after the pointer change; the D5 owner list rests on one agent's
   reading of the cited text.
7. Blind tests: one marker, nine pairs for each test; the preference check of T1 not tested.

## Public safety

This file and the committed code hold no secret, no key, no account id, no document text, no
page or paper text, and no staging task id beside a user name. The `research/` folder
(probe scripts, result files with sentence and paper text, pairs for the owner, logs) is
ignored by git and stays local. No real person's name was added to code, tests or fixtures.
One older fixture in `frontend/src/ui/brand/taskStatus.test.ts` uses a historical figure's
name; the build saw it and did not change it. The new log lines (L9, F3) hold a host, a
status, a time and header names only; their tests assert that no query text, key, cookie or
token value is in the line.

## Review handoff (step-7/8 inputs)

**Rubric rows the build cannot close:** 2, 14, 15, 17 to 20, 23 (the staging part): they
need the live check. Row 12 is not met (A4 failed; owner). Row 22 waits for the owner's
decision on T1 and T2. Row 8 is the review. Row 7 and the `deferred.md` half of row 10 are
written at step 8 from the lists below.

**Items for the owner:** (1) C1 to C5 after the failed A4; (2) the quota rule for the six
gated values; (3) T1 and T2; (4) the 12 judge flips of A5; (5) whether L2 is reopened with a
staging measurement.

**Executor provenance** (the family that built; the other family should anchor the review).
Every build agent ran on a Claude model. Codex built nothing.

| Work | Executor |
|---|---|
| Orchestration, prompt wording, copy, pass rules, merges, re-pins, R1, M1, the `constrain` assumptions, the shortlist level words, the part breaks in the analyst message, the D3 pointer change, the SC4 put-back and the ADR note, this file | lead (Claude Fable 5.2) |
| D1, D4, D6, D7 | `deep-reasoner` (Claude Opus 5.5) |
| L3, L5, L9, F2 to F6 | `deep-reasoner` |
| L4, L6, L8 widths, V2 split, S1, S2, D8 backend, D9 | `deep-reasoner` |
| K1, L7, L8 lock | `deep-reasoner` |
| C1 to C5 | `deep-reasoner` |
| L1, D3, D5 | `deep-reasoner` |
| F1, V1, D2 | `deep-reasoner` |
| U3, U4 (backend and frontend) | `deep-reasoner` |
| U1, U2, D8 view, level words in the client, mock API | `frontend-designer` (Claude Opus 5.5) |
| Simplification: four reviewers, then one applier | `general-purpose` on Opus; `deep-reasoner` |
| Probes, reference runs, A4 and bisect, replays, blind tests, stub run, X3 | `builder` (Claude Opus 5.5) |
| Blind reading of analyst papers | `general-purpose` on Opus |

The commit trailers of the lanes name Claude Opus 5.5; the lead's name Claude Fable 5.2.

**Diff scoping for the review:** exclude `frontend/openapi.json`,
`frontend/src/api/gen/types.ts`, `backend/tests/core/data/*.json`,
`backend/tests/evidence_search/synthesis/data/*.json` and `scripts/prompt_hashes.json` from
the reading diff; they get their own checks (`drift-check`, the request capture test,
`prompt-guard`). The history has one merge commit (`0c394ff1`); the other lanes were
cherry-picked.

**Knowledge candidates** (raw; step 8 writes `docs/knowledge/` against the final code):

- The Bedrock prompt cache key holds the response format, the tool list and the whole system
  prompt; two breakpoints in one user message work; a follower can start with no wait after
  the leader's first turn returns; an entry lives at least four minutes.
- Text parts of one message are joined with nothing between them: each part must carry its
  own line break.
- `backend/tests/core/data/request_capture_responses.json` pins every model request; any
  prompt or request-shape edit needs `REQUEST_CAPTURE_UPDATE=1` on its test. The plan did not
  know this.
- A response-model field with a default is required in the generated TypeScript, so a new
  field on the task read breaks the mock fixtures.
- An agent worktree starts from `dev`, not from the task branch; a lane must reset first.
- In a worktree the Makefile's Postgres check needs `COMPOSE_PROJECT_NAME=policy_atlas`.
- Several lanes that run the full suite at once exhaust the machine and the 100 Postgres
  connections; unrelated tests then fail. Lanes should run touched test files; the lead gates.
- Restoring several database copies side by side with parallel jobs restarted the shared
  Postgres server.
- `caffeinate` tied to a server process did not keep the laptop awake; a sleeping laptop
  breaks long live runs and an option walk's 90-minute limit.
- A script that starts the app without a `__main__` guard is imported again by the full-text
  parser's worker processes, which boot a second app whose start-up sweep interrupts the
  live walk.
- The event log's `max+1` sequence allocation with 32 tries failed a laptop load test even
  at today's child count; a lifecycle append that uses up its tries raises outside the
  step's error handling.
- A document that an option search finds again is not counted as found (`source.seen_again`
  is written only for Theory of change), although the option screen's docstring says such
  documents are screened. Seen in the stub run; older than this slice.
- Two option walks that run together can each store the same work as a separate document
  row and first-read it twice (the acquire dedup sees only what the task held at its start).
- The database keeps a judged sentence's last verdict only: a repaired sentence is stored
  with its new text and verdict, so first-pass failures must be read from the traces.
- The grounding judge changed its verdict on 10% of failures when asked twice.
- GPT-6.2 Sol spends no reasoning tokens on trivial prompts at medium effort and does reason
  on real ones.
- The OpenAI client can raise an `AttributeError` about `__pydantic_core_schema__` on the
  first use from several threads at once; the product does not retry it.
- The stub sort of the longlist chat always answers "other", so no chat verb can be driven
  on stubs.
- A first read that is asked for a line range gives ranges longer than 8 lines in about a
  quarter of notes, even when the prompt says "at most 8 lines".
- Stored first reads are not keyed by the prompt version.
- Laptop timings, retries and load results do not reflect staging (owner, 9 December).

**Deferred candidates** (step 8 writes `docs/deferred.md`):

- L2 (the longlist works while its searches run): stopped; reopen with a staging measurement
  of event-log appends, or after the sequence allocation loses its retry race. Notes for the
  existing entries on the cut-off child search and on the sequence race.
- The event log's sequence allocation has little room: for the scaling task (074).
- F4, the second rule: "a host refused every address" needs stored reasons for each address.
- Rows stored as "no such file" before open copies existed are never tried again.
- The count of open copies undercounts when a landing page leads to a PDF.
- C1 for the four other steps (owner, not built).
- The wider values of L4, L6, L7, L8, V1, V2, if the owner rules that they wait.
- The count of documents held from the baseline is not shown in the API.
- The home government is shown only when the status names no place.
- The status bar and browser title do not know the shortlist-review state.
- The entries the contract names for rewriting or notes: the cost entry (585–591), the
  provider rate limits entry (164–167, the OpenAlex semantic part is taken), the `uq_ser_memo`
  entry (377–381, X8 not checked in the build), 701–705, 454–456 and 489–492.
- The simplification findings not applied (§ Simplification).
- The two older behaviours from the stub run (re-found documents; duplicate rows from walks
  that run together).
- The tool description of `document_notes` is shared with the chat and still names the card
  that analysts no longer receive; the merged search windows' `also_at` key is named in no
  description.
- The existing chat test that sends "Assess the options for me" with a stubbed "other" sort
  no longer matches what the chat can do.
- The pool-timing test that fails inside the parallel suite.

## Deferred work

Seams left open → [docs/deferred.md](../../deferred.md), written at step 8 from the list
above. The build wrote no durable record there.

## Review findings

To be added by the review conversation (step 7).

## Rubric status

To be completed by the review conversation. The build's view of each row is in § Review
handoff.
