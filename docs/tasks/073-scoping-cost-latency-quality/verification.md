# Verification: 073-scoping-cost-latency-quality

Evidence for the build of this slice (steps 5 and 6). Ids and terms are those of
[contract.md](contract.md); the plan is [plan.md](plan.md). The raw records (probe scripts,
logs, result files, prompt diffs) are in the task's `research/build/` folder, which is not
committed. This file holds totals and counts only: no document text, no page text, no task id
beside a user name, no key.

The build ran on 9 December 2026 in one conversation. The review stack ran on the same day in
a fresh conversation (§ Review findings).

## Summary

| | |
|---|---|
| Landed | M1 · L1, L3, L4, L5, L6, L7, L8, L9 · C1 (analyst steps), C2, C3, C4, C5 · D1, D2, D3, D4, D5, D6, D7, D8, D9 · V1, V2 · S1, S2 · F1, F2, F3, F5, F6 · K1 · U1, U2, U3, U4 · R1 |
| Landed in part | F4: a file that does not exist and a document with no address are not queued again. "A host refused every address" is not built (it needs a stored list of the reasons for each address, which needs a column). |
| Stopped | L2: the load test on event-log appends failed its pass rule (§ Phase 0, X3). It is a laptop measurement. SC4 is put back and ADR 0053 carries an amendment note. |
| Not built, by owner ruling | C1 for the four other steps (plan § 0, R-7). |
| Failed check, for the owner | A4, the content check for C1 to C5, failed its fixed rule. A blind reading then preferred the new papers in 16 of 23 pairs. C1 to C5 are in the branch (§ A4). |
| Decided in the review | C1 to C5 stay (§ A4); neither T1a nor T2a is built (§ A6) |
| Ruled by the owner, 9 December | The quota-gated values L4, L6, L7, L8, V1, V2 land at the new values; the judge flips of A5 are accepted; L2 is not reopened here (§ Owner rulings on the review's items) |
| Not run in the build | A7, A8, A9: the live check on staging runs after the merge to `dev` (plan § 6, R-20). |

## Commands run

| Command | Result | Notes |
|---|---:|---|
| `make verify` at build open (`bed700a2`) | pass, with a note | Backend tests 5,494 passed, 2 failed under machine load and passed alone. The other steps were run one by one and passed. |
| `make verify` at the join of group 2 | pass, with a note | Backend tests 5,536 passed, 5 failed under load, all 5 passed alone. Other steps passed. Frontend: 162 files, 2,259 tests. |
| **`make verify` at the step-6 exit** (commit `08d0e46b`, the simplified code) | **pass, with a note** | Backend tests: **5,588 passed, 1 failed** (`test_an_option_walk_queued_for_the_shared_pool_is_not_failed_for_time`). That test passed twice when run alone (15 s each). Because the failed test stops the `verify` target, the other steps were then run one by one, on the same tree, and all passed: `typecheck` (677 source files), `lint`, `build`, `infra test`, `okf-validate`, `eval-check`, `audit-paths`, `rules-check`, `prompt-guard` (77 prompt files unchanged), `font-guard`, `drift-check`, `frontend-verify` (162 files, 2,259 tests). |
| `make verify` at the review's entry (`ef0bd227`) | **pass** | Backend tests 5,589 passed; frontend 162 files, 2,259 tests; exit 0. The pool-timing test passed inside the suite. |
| `make verify` after the review's fixes | pass, with a note | Backend tests: 5,595 passed, 1 failed (the same pool-timing test), which then passed twice alone. The other steps were run one by one on the same tree and passed: `okf-validate` (217 concepts), `typecheck`, `lint`, `build`, `eval-check`, `infra test`, `audit-paths`, `rules-check`, `prompt-guard`, `font-guard`, `drift-check`, `frontend-verify` (162 files, 2,259 tests). An earlier run on this tree is not evidence: it overlapped with the workers of a stopped run and one test failed on a shared database role. |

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
are a little ahead on figures and named cases. C1 to C5 are in the branch. Group 3 can be reverted as a
whole (plan § 7).

**Decision (9 December, by the lead; the owner left it to the lead): C1 to C5 stay.** The
blind reading prefers the new papers (16 of 23, against a run-to-run preference in 8 of 11
pairs of old against old), the options cost about 26% less, and the new papers do not get
figures wrong more often. Two things to watch in the live check, because the evidence is
thin there: the baseline's analysts (their run cost 15% more, cited fewer documents, and the
bisect points to C1), and the count of figures and named cases in papers.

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
- **Decision (9 December, by the lead; the owner left it to the lead): neither variant is
  built.** T1a: the page without the `here` paper was marked worse (31 against 17), most on
  completeness (7 to 0) and accuracy (6 to 1), and its section on whether the option would
  work in the place lost 17 of 74 conditions rows and 10 of 50 documents. The paper stays, and
  SC10 is not applied. T2a: the variant was marked a little better (21 against 15, 36 the
  same) with no clear gain in any count, from one marker with no measure of its own
  variation. That is too little to justify a prompt change now; it has a `deferred.md` entry
  for the synthesis refinement task. T1a and T2a are not in the code; Phase 13 did not run.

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
   behaviours to know: an option named at planning is never merged away, so it stays beside a
   duplicate (another named option, or one that Policy Atlas found), and the contract's edge
   case "a named option that clustering merged gives the place to the option that holds it"
   cannot occur; a planning-named option that `constrain` excludes loses its place and does
   not get it back, while a place given by hand survives an exclusion; the place of an
   excluded named option is cleared before the shortlist's model call, so it stays cleared
   when that call fails. (The review corrected the first and the third statement.)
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
    semantic pacing test (F6); the level words of the card in the client's presentation test
    (D8); the model pins and the cost fixture (M1); the brief readers of the baseline tests,
    which now read the joined message parts (C1); the order in which the fake Overton backend receives calls
    (L5; the recorded order is still asserted); the ran-out paper (C3); three first-read
    quote tests (D3); two entries of the register of capability branches (added for K1, then
    removed when the rule became a field of the capability spec); the plan data that
    `constrain` receives (D9); the mock API's "suggest still adds one place" set-up (S2).
    No test was deleted without a replacement, skipped or marked expected to fail.
15. **Order:** the replays A4b and A5 ran after the prompt pins, not before.
16. **Paid checks cost about 74 USD** (reference runs 33.05, A4 with bisect 33.63, blind page
    tests 5.52, A3 1.23, replays 1.00, Sol probe 0.03) against the plan's 30 to 50. The owner
    was told at about 70 USD and approved the blind tests.
17. **U3 has one more condition than the contract** (found by the review): the status is
    "Paused · waiting on you" only when the current plan is not unattended, because an
    unattended plan moves on to its assessment by itself.
18. **Additive keys in raw event payloads** (found by the review): the fetch stage's
    completion summary gains `lasting_failed`, `first_read` and `usage_totals`, and the route
    value `open_copy`; the option screen's summary and basis gain `held_from_baseline`. None
    is in the API contract, and the client reads none.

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
  call in 14 days. **Owner ruling, 9 December: the six values land at the new values and do
  not wait for the quota raise.** The scaling task, which is being contracted now, gives
  staging its own Bedrock quotas, apart from production. The live check measures fast-tier
  tokens for each minute on staging; a refused or cut call there reverts the commit of that
  value alone.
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
   (locally the fetch runs in process), the event-log append retries (the review added the log
   line for the retry count), the "assess" verb with the real sort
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
above and from the review's findings. The quota-gated widths have no entry: they landed.

## Review findings

The review stack ran on 9 December 2026 in a fresh conversation, on the branch tip `ef0bd227`,
after a green `make verify` (5,589 backend tests, 2,259 frontend tests, exit 0, on a quiet
machine: the pool-timing test passed inside the suite). The raw lane reports are not
committed. No lane found a blocker.

| Lane | Reader | Result |
|---|---|---|
| Contract verifier | `contract-verifier` (Claude Opus 5.5) | 28 rubric rows checked; 11 minor findings |
| Security | `agent-skills:security-auditor` | 0 blocker, 0 major, 5 minor, 2 notes |
| Code review, the Claude half | `/code-review` at `medium` | 7 findings (4 marked important) |
| Adversarial review | **A Claude reader stood in for Codex.** Codex stopped after 9 seconds on the workspace spend cap. A `deep-reasoner` in a fresh context ran the same read-only brief | 1 major, 7 minor |
| Lean review | `ponytail-review`, run by a fresh agent on the lean, speed and missing-test lenses only (the skill loads into the lead, and the lead does not write reviews) | 4 findings |
| Design lane | Not run: the slice is not frontend-heavy and has no design annex | — |
| Live-trace content | Lead, on the A5 replay's flips (below) | 1 item for the owner |
| OKF bundle | `make okf-validate`, inside `make verify` | pass |

**The family flip did not happen.** Every line of the slice was written by a Claude model, and
every reviewer was a Claude model. The second-family read is owed: the Codex session can be
resumed when the spend cap is raised. This is a known gap of this review.

`/code-review` ran as a forked skill, so its finder angles could not be given lens-matched
pathspecs. The five lanes used about 1.0 million subagent tokens for their reading, above the
harness's guide of 750,000.

### Findings adopted and fixed

| # | Finding | Found by | Fix |
|---|---|---|---|
| 1 | The chat stored "The assessment has started." and consumed the proposal before it opened the walk; any error other than a refusal left that false reply | code review, security, adversarial (three lanes) | The turn is rewritten to a reply that says the assessment may not have started (wording in round 2), the proposal is restored, and the error is raised again. `test_an_assessment_that_fails_to_open_says_so_and_can_be_confirmed_again` |
| 2 | A Europe PMC timeout or server error was recorded as "no such file", which F4 now treats as lasting: the document was shut out of every rerun | code review | Europe PMC's "nothing came back" is recorded as a passing reason (`fetch_error`), because the fetch hook cannot tell a missing article from a failed request. `test_a_rerun_queues_a_document_whose_europe_pmc_fetch_gave_nothing`; one existing case now expects `fetch_error` |
| 3 | The number check (D1) dropped real figures: any one- or two-digit number beside a month name ("By March 45 councils"), and a number before "PM" in "10 PM2.5" | code review, adversarial | A day of the month is 1 to 31; the clock pattern does not match before a digit. Four cases added to the D1 test |
| 4 | `without_handles` left a lower-case document handle in the baseline text (D2) | code review | The pattern ignores case; the baseline text test carries a lower-case handle |
| 5 | Two docstrings edited by the slice carried contract item ids | code review | Removed |
| 6 | The refusal log line (F3) kept every header name a remote host chose, with no limit | security | At most 40 names, each cut to 64 characters. `test_a_refusal_logs_at_most_forty_header_names_each_cut_short` |
| 7 | The append-retry log line that the contract's scope names was not built, so the live check could not record event-log append retries | contract verifier | `event_log.append_retried` with the retry count, the task and the event type, written only when an append needed a retry. `test_an_append_that_collides_once_logs_one_retry_and_a_clean_one_logs_nothing` |
| 8 | No test covered the early reader's stop when the fetch stage fails | lean review | `test_a_failed_fetch_stage_drops_the_reads_still_waiting` |
| 9 | A test pinned the shape of papers stored by older code, against the rule of no handling of old stored data | lean review | Test deleted; no product code changed |
| 10 | The "merged" branch of the named-places rule could not be reached: a named option is never merged | adversarial | Branch and its test deleted; deviation 6 corrected |
| 11 | Document errors: deviation 14's list was incomplete; deviation 6's third statement was wrong; ADR 0053 said the replay ran before the prompt pin; U3's extra condition and the new event keys were not flagged | contract verifier | Corrected in this file (deviations 6, 14, 17, 18) and in ADR 0053 |

**Round 2.** A fresh reader re-reviewed only the fixes. It found nine of the ten sound,
checked on its own that no path can merge a named option (fix 10), and confirmed the number
patterns by running them. Two follow-ups were adopted and one was tried: the failure reply of fix 1 said
"could not be started" also when the walk had been handed over before the error, so it now
says "The assessment may not have started. Check the task status, then try again if it is
not running."; one more contract id left an edited docstring. The fix's test still replaces
the opener (repository code): an injected executor that fails cannot show the second half of
the behaviour, because the admission's rows stay after a failed hand-over and the next start
is refused as "a run is active". That is older behaviour of the opener, shared with the
button, and it has a new `deferred.md` entry. No third round was needed.

One cost of fix 2 to know: a document with a PubMed Central id for which Europe PMC has no
full text is now queued again on every rerun, as it was before this slice.

### Findings declined or deferred

| Finding | Found by | Decision |
|---|---|---|
| The number check still skips a count from 1900 to 2099 written with no comma, a ratio whose first part has two digits, and a count after "aged 5 and" | adversarial (major), code review | Deferred (`deferred.md`). The first is the stated shortcut of D1, whose purpose was to stop 200 false alarms in 285 repairs; the grounding judge still reads these sentences. The owner may want it tighter: see the owner items |
| A first-read note's quote is taken from the model's line numbers and no longer checked against the note | code review | Declined: this is D3 as the contract states it, chosen by the owner; A4b measured 4% wrong pointers in notes with a figure |
| A confirm names no proposal, and the sort model's reading of assent can apply the pending "assess" | security | Deferred (`deferred.md`). The same rule serves every chat verb (ADR 0039 decision 11); the admission bounds the cost. A proposal id changes the chat's interface |
| Two confirms from two API processes can leave a stale "assess" proposal over a running assessment | adversarial | Declined: no work is doubled; a later confirm is refused |
| A follower paper waits at most 30 seconds for its leader | code review | Deferred to the live check, which records first-turn times; the cache check on the built code read the shared start in every subject |
| The early reader: usage of reads already made is not recorded when the stage fails; a thread stays when the stage's set-up fails | security | Deferred (`deferred.md`). Cost on error paths is already a floor |
| With no deadline (the in-process queue of local runs) one document can try 12 addresses | security | Declined: the queued path of staging and production sets the deadline |
| F5 labels any script-only HTML page with no text as a refusal | adversarial | Confirmed as deviation 3; such rows are still tried again. `deferred.md` |
| `without_handles` leaves "()" or "See,." when a writer strays from the bracket form | adversarial | Declined: no handle survives; rare; text only |
| Two option walks can leave a document with an abstract-only first read | adversarial | Deferred: added to the existing `deferred.md` entry on first reads of walks that run together |
| The K1 promotion test replaces the watch's observation (repository code) | contract verifier | Confirmed as deviation 10: the watch does not observe scoping walks today, so no real boundary reaches the guard; the adversarial reader confirmed the test fails when the guard is removed |
| No test for the placement call of L7; no test for V2's read limit of 300 | contract verifier | Declined: L7 has its focused test on the screen call; V2 is a constant that the live check measures |
| The S1 test does not check that the card says why a named option holds no place | contract verifier | Declined: the excluded card's reason is existing behaviour with its own tests |
| The byte-identical judge test pins today's request, in the commit that changed the code | contract verifier, adversarial | Accepted as it is: no file of the Evidence search judge changed on the branch, which is the proof; the test guards later changes |
| `docs/specs/log.md` says the load test "showed that the event log cannot take the extra appends", without the laptop caveat | contract verifier | For the owner (a spec file) |
| The early reader keeps a second set of handed documents; `_apply_add` repeats the stored-turn write | lean review | Declined: the first touches reviewed thread code for no gain in behaviour; the build's simplification pass already weighed the second |

### Flagged deviations

The review confirms deviations 1 to 5, 7 to 13, 15 and 16 as the build resolved them, and
6 and 14 as corrected above. Deviations 17 and 18 are new and are accepted: an unattended task
has no review to wait for, and the new event keys are additive and outside the API contract.
None is escalated as a contract problem. Deviation 4 (A4) stays with the owner.

### Live-trace content (the A5 judge replay)

The lead read the fail-to-pass flips that the build marked as wrong. In two of them the new
verdict passes a claim whose cited text does not hold it: one states two percentages that are
not in the cited lines, and one states a finding that sits elsewhere in the document, with a
reason that speaks of the review as a whole. The scoping envelope now gives the judge the
title, year and publisher, and the judge's instructions (Evidence search's, unchanged by one
byte) do not say that these fields name the document and are not evidence. With a judge that
changes 10% of failures between two runs, four wrong passes in 22 flips do not prove that the
new fields cause leniency, and they do not exclude it. This is owner item 4, with one option
added: a line of guidance for the scoping judge, which is prompt work.

### Owner rulings on the review's items (9 December)

| # | Item | Ruling |
|---|---|---|
| 1 | C1 to C5 after the failed A4 | Left to the lead: they stay (§ A4) |
| 2 | The quota rule for L4, L6, L7, L8, V1 and V2 | They land at the new values (§ Intent & assumptions) |
| 3 | T1 and T2 | Left to the lead: neither variant is built (§ A6) |
| 4 | The 12 judge flips of A5 | Accepted as built. The live check counts judge failures and repairs; whether the scoping judge needs a line on the new fields goes to the synthesis refinement task (`deferred.md`) |
| 5 | L2 on staging | Not reopened in this pull request. The live check records the append retries (`event_log.append_retried`). A low highest count (under about 8 of the 32 tries with 10 to 12 child walks) makes L2 its own slice; a high one leaves it to the scaling task's sequence fix |
| 6 | The second-family review by Codex | Still owed, when the spend cap allows it |
| 7 | The laptop caveat in `docs/specs/log.md` | Added |
| 8 | D1: a count of 1900 to 2099 with no comma reads as a year | Left as built (`deferred.md`) |

## Rubric status

| Row | Status |
|---|---|
| 1 | Holds for what landed; rows below |
| 2 | `make verify` green; A3 to A6 ran. A7 to A9: after the merge, on staging |
| 3, 4 | Hold (contract verifier: no schema, auth, dependency, CI or infrastructure file in the diff; only the approved interface changes) |
| 5 | Holds. The review deleted two tests: one pinned old stored data, one tested a branch that cannot be reached |
| 6 | Holds |
| 7, 10 | Hold: `docs/deferred.md` written at step 8; L2, F4's second rule and C1 for the other steps have entries; SC4 is put back |
| 8 | Partly: the lanes ran, with a Claude reader in place of Codex. The human deep review is step 9 |
| 9 | Holds, with the gaps declined above (L7 placement call, V2) |
| 11 | Holds |
| 12 | **Not met**: A4 failed its fixed rule. C1 to C5 stay on the blind reading (§ A4) |
| 13 | Holds |
| 14, 15, 17 to 20 | Wait for the live check. Row 15 concerns L2, which stopped |
| 16 | The replay is recorded; it was not run again after the pointer change |
| 21 | Holds for the deterministic part; the flips are with the owner |
| 22 | Holds: the decision is recorded (§ A6); no T1a or T2a code is in the branch |
| 23 | The probe passed and every listed file holds the new id; the staging runs are A9 |
| 24 to 28 | Hold |
