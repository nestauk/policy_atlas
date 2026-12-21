# Task contract: 073-scoping-cost-latency-quality

One implementation slice, delivered as one pull request. Boundaries are in
[AGENTS.md](../../../AGENTS.md); specs in [docs/specs/](../../specs/index.md).

> **Status:** revision 2, approved, with the owner's three rulings of 9 December on the plan's findings (O15). Revision 1 approved 2026-12-08 · owner. Revision 2 folds in
> the contract-stage adversarial review: approved 2026-12-08 · owner ·
> Plan approved (before implementation): 2026-12-09 · owner · ADR: [0053](../../adr/0053-options-scoping-overlapping-work-shared-cache-start-flags-without-pauses.md),
> accepted 2026-12-09; ADR 0042 amended (§ Decisions that need a record) · Branch: `task/073-scoping-cost-latency-quality`. The adversarial review was run by
> a Claude reader with no context of the authors, because Codex was not available.

## Goal

An Options scoping task runs faster and has fewer measured faults. It loses no evidence: the
analysts read what they read today, or more. Its cost goes down a little, or stays the same.

The first staging runs by colleagues (2 to 3 December 2026) gave real measurements. A task
with five options took 53 to 68 minutes of machine time and cost 15.50 US dollars on average.
The review of those runs also found defects in the text and in the shortlist. This slice makes
the changes that the measurements support, and no others.

This is mainly a speed and quality slice. The method spends its money on what the analysts
read, and this slice keeps that reading.

## Deliverable

One pull request into `dev` (owner, 8 December: one pull request, not four). Its commits are
grouped so that a group can be reviewed and reverted alone:

| Group | Holds | Note |
|---|---|---|
| 1 | M1 | Production config for every capability. One commit, so that it can be reverted alone. |
| 2 | D1, D4, D6, D7, D8, D9, U1, U2, R1, F2–F6, L3–L9, S1, S2, K1 | Small and independent. |
| 3 | C1–C5 with checks A3 and A4 | The same prompt files and the same hash pins. |
| 4 | L1, L2, V1, V2, F1, D2, D3, D5, U3, U4, and the code of accepted blind tests | Structure, egress, interfaces. |

With them: a measured before and after (A7); the result of two blind page comparisons for the
owner (§ T); one ADR (§ Decisions that need a record); the spec changes the owner accepted;
rewritten and new entries in [docs/deferred.md](../../deferred.md).

## Terms

| Term | Meaning |
|---|---|
| **Machine time** | Time a task spends working, without the time it waits for the user. Measured as the sum of the stage times on the critical path, from Langfuse. |
| **Critical path** | The chain of stages that sets the total time. In the assessment it runs through the slowest option. |
| **Baseline, longlist, assessment** | The three walks of an Options scoping task: the current-situation account; the list of possible options; the per-option pages and the report. Owned by the [capability spec](../../specs/capabilities/options-scoping/capability.md). |
| **Walk, child walk** | One run of a chain of components for one purpose. A child walk is started by another walk and joined later, as the option searches of the longlist are. |
| **First read** | The step where the fast model reads one document and writes a card, notes and an outline (`options_scoping/reads/first_read.py`). Only the baseline and the assessment do it. The longlist works on abstracts. |
| **Held documents** | The documents of one option: those with a relevant screen row in the option's scope (`assess/inputs.py:206-219`). An option's analysts, page and citation check all use this set. |
| **Analyst paper** | A working paper that one analyst model writes in a tool loop. An option has six: `status`, `happened`, `views`, `takes`, `here`, `impact`. The baseline has five. |
| **Shared cached start** | The first part of a prompt that sibling requests have in common, marked with a cache breakpoint so that the provider stores it once and later requests read it at the cached price. |
| **Cache breakpoint** | The marker `prompt_cache_breakpoint` on a content part. Evidence search's section writer already uses it (`evidence_search/synthesis/section_prompt.py`, ADR 0042). |
| **Stagger** | A short wait between the starts of sibling requests, so that the first can store the shared start before the others ask for it. |
| **Width** | How many calls of one step run at the same time. |
| **Check-in, floor trigger** | A pause that the steering triggers of Evidence search raise in a walk (`runtime/steering_triggers.py`). Not the pauses Options scoping owns (the baseline gate, the shortlist review). |
| **Place** | A position on the shortlist. A place is *Policy Atlas's pick* or *added by you*. |
| **Luna, Terra, Sol** | The fast, standard and strong model tiers (`fast`, `standard`, `frontier` in `model_routes.toml`). |

## Read first

- [Options scoping capability](../../specs/capabilities/options-scoping/capability.md): depths
  and modes, pipeline and gates, check-in points; and its `components.md` §§ 1, 8, 9 and the
  chain table. Spec changes SC1 to SC9 of this contract are already applied.
- [Execution orchestration](../../specs/system/execution-orchestration.md): the trigger floor;
  one active branch; the component boundary is the checkpoint.
- [Prompting](../../specs/system/prompting.md) rule 3 (layout).
- [Provenance and grounding](../../specs/system/provenance-grounding.md) lines 144–164.
- ADRs 0021 (decisions 1 and 3), 0039 (decisions 3, 4, 5, 11), 0040 (decision 1), 0041 (both),
  0042, 0043, 0051 (assessment reads).
- The research folder of this task (not committed): `intent.md` is the owner's confirmed
  intent; the other files hold the measurements each item cites.

## Behaviours

Each item has one id. The rubric, the plan and the reviews use these ids. Estimates are
expected values, not pass marks (§ Measured, not limits).

### L — Latency

| Id | Behaviour | Where | Estimate |
|---|---|---|---|
| L1 | The first read of a document starts when its full-text fetch reaches a final state, while the fetch stage still runs. The `first_read` step stays and reads what is left. Same documents, same text. Applies to the baseline and to option walks. | `evidence_search/sourcing/ingest_full_text.py` (pattern: `_StageEmbedder.hand`), `options_scoping/reads/first_read.py` | −4.4 min |
| L2 | In the longlist walk, the documents that the task already holds are screened, classified, appraised and extracted while the option searches run. After the join, the same steps run on the new documents only. Each document passes once. To free the parent, the longlist's broad search runs as one more child walk. The two passes never run at the same time on one scope. A failed broad search fails the walk, as today. See § L2 conditions. | `runtime/runner.py`, `runtime/option_search.py`, `runtime/scoping_plan.py` | −4.0 min |
| L3 | A fetch that fails for a passing reason is delivered again after a shorter wait than today's 30 to 60 seconds. The wait stays above zero, so a site that throttles has time to recover. The number of tries and the queue do not change. | `ops/ingest_worker.py:96` (`RETRY_DELAY_RANGE_S`) | −0.5 min |
| L4 | Clustering assignment runs 12 calls at a time (4 today). | `longlist/longlist.py:175` | −1.3 min |
| L5 | Overton requests of one search are in flight together. The pace of one request each 1.2 seconds does not change. | `evidence_search/sourcing/search_loop.py` (~2022) | −1.0 min |
| L6 | Extraction runs 16 calls at a time in scoping walks (8 today). Evidence search keeps 8. | `evidence_search/extract/extract.py:158` | −0.8 min, after L2 |
| L7 | `option_screen` and `option_placement` do not take the process-wide first-read slots (`READ_SLOTS`). Each keeps the limit of its own walk. | `assess/screen.py:175`, `assess/claims.py:445`, `reads/limits.py` | 0 to −1 min |
| L8 | The option profile pool holds every call of its first wave (13 or more; 12 today). Place sentences run 24 at a time (12 today). Baseline analyst tools take no shared lock when they have their own connection. | `option_profile.py`, `baseline/analysts.py:548` | −0.4 min |
| L9 | Each search request writes one log line: host, milliseconds, status, pacing wait. No query text and no key. | `evidence_search/sourcing/search_live.py` | makes search time measurable |

#### L2 conditions

L2 is the largest build risk. The first step of its build is a check on paper and in code,
before any change, that all of these hold. If one fails, L2 stops and goes to `deferred.md`;
SC4 is then put back.

1. The broad child reuses an existing intent record and scope purpose. No new
   `evidence_scope.purpose` value (that is a schema change).
2. Code that reads targeted scopes as option searches (`searched_option_ids`,
   `option_search.py:518`; `longlist.py:1670`) does not count the broad child as an option.
3. The event stream changes only in the ways § Constraints approves.
4. The event-log sequence race (`deferred.md:979-988`) does not lose appends with one more
   child and a parent that works while children acquire.
5. The join timeout still holds when the parent's broad search is a child
   (`option_search.py:105-112`).

A child search that the join timeout cut off is handled as today: its documents are processed
by the pass after the join if they arrived, or by the next build.

### C — Cost

| Id | Behaviour | Where | Estimate |
|---|---|---|---|
| C1 | Sibling papers of one analyst step share a cached start by an explicit cache breakpoint: in the analyst briefs, option and baseline, the shared material comes first and the paper's own question last, and sibling papers are staggered. The same idea for four other steps that carry the baseline block (search plan, page, profile line, constrain) is not built: it needs new structure for at most 0.31 USD a task (owner, 9 December). | `reads/analyst_prompt.py`, `assess/analyst_prompt.py`, `assess/analysts.py`, `baseline/analyst_prompt.py`, `baseline/analysts.py`, `reads/analyst.py` | −1.03 USD |
| C2 | The `here` and `impact` papers have no structured fields of their own (`conditions`, `smallest_fair_test`, `judgement`, `could_be_wrong`). Their content stays in the paper text, and the question text no longer asks for the rows. Five of the six papers then use one response format. The saving exists only if A3 shows that the response format is part of the cached start. | `assess/analyst_prompt.py` | −0.45 USD |
| C3 | Output that nothing reads is not asked for: `read_closely`, `used_from_notes`, `reading_cut_short` (analysts); `data_years`, `not_covered` (first read). `looked_for_not_found` and `how_sure` stay. When an analyst runs out of tool calls, code adds one line that says so to the paper text (the fact is already stored as `tool_calls_ran_out`). | `reads/analyst_prompt.py`, `reads/first_read_prompt.py`, `reads/reads_backend.py` (stub), `baseline/analysts.py:440-445` | −0.14 USD |
| C4 | For analysts, a notes result does not repeat the document card that the catalogue already gave, and one `search_text` result merges windows that overlap. The quotes stay in notes results. The chat keeps today's results. | `reads/tools.py` | −0.18 USD |
| C5 | The notes of the documents that the option map marks as core are in the shared start of that option's papers. | `assess/analysts.py`, `assess/analyst_prompt.py` | −0.60 USD |

### D — Defects

| Id | Defect today | Behaviour after | Where |
|---|---|---|---|
| D1 | The number check counts years, age bands and clock times as figures. 200 of 285 number-triggered repairs were false alarms. | It checks only figures that carry a quantity. | `reads/write.py:127-139` |
| D2 | Pages cite baseline documents that their option does not hold. The check fails those sentences, and the repair removes the source or the sentence. 81 repairs; 63 sentences lost their source and 18 were emptied. The path by which a baseline document reaches a page is not confirmed: analysts and pages receive the baseline without citations and their tools see only held documents. | The plan first finds the path, with file and line. The fix then follows the cause. The allowed set never grows past the option's held documents plus the documents of the task's baseline scope, and the page's basis counts say which were cited from the baseline. With V1, the baseline documents that bear on an option are held, so D2 may need no separate change. | `assess/page.py:182,216`, `reads/write.py:487`, `assess/inputs.py:292-358` |
| D3 | The first read asks the model to reprint a quote. Code searches the text for the quote to find the lines, and drops the whole note when the reprint is not exact (5.0% of notes). For the notes whose quote matched, the model's own line numbers were right in 96.3%. | The first read gives the line range only. Code takes the quote from those lines, as the writers already work. A range outside the text drops the note and is counted. The quote stays in the stored note and in notes results. The quote match no longer checks the pointer; check A4b measures how many pointers are wrong. | `reads/first_read_prompt.py`, `reads/first_read.py:179-195`, `reads/lines.py`; readers of the quote: `baseline/ledger.py:392`, `assess/claims.py:414`, `reads/tools.py` |
| D4 | 15% of placements in the claims step copy the note's words, so the quote never matches. | The placement call is asked for the document's words. The prompt keeps the support words that the knowledge concept `placement-needs-the-step-source-to-happen` fixes. | `assess/placement_prompt.py:95` |
| D5 | The grounding judge cannot see a document's title, year or publisher. 24% of hand-checked failures were for this alone. | In scoping calls the judge receives the three fields, under its own envelope version for scoping. The Evidence search judge request does not change by one byte. | `reads/write.py:84,710,867`, `evidence_search/synthesis/grounding_judge.py:231-265` |
| D6 | A sentence that the judge flagged can be written again by a later writer. | A later writer receives the flagged sentences as text it must not restate. | `assess/page.py`, `assess/report.py` |
| D7 | The name of a private person can reach a page (about 8 mentions in the staging runs, one of a private person). | The writers' prompts carry one sentence of guidance: name a person only in a public role or as the author of a cited document. No guard removes names. The live check counts the cases. | the page, report and baseline writer prompts |
| D8 | The shortlist card does not show the status, the home government or "would be new", which `longlist_status` already made. The card says "Implemented, not yet evaluated" for a level that only means documents describe the option. | The card shows the three fields, and the wording matches the level. | `api/read_models/card_text.py:81-86`, the shortlist view |
| D9 | `option_preferences` checks nothing, because the default preference ("transferable to the place") is dropped. `constrain` does not receive the plan's assumptions. | The default preference reaches `option_preferences` only; the spec says it is checked at assessment. `constrain` receives the assumptions. | `constrain/constrain.py:275-285`, `assess/preferences.py:85` |

### V — Coverage

| Id | Behaviour | Where | Estimate |
|---|---|---|---|
| V1 | The option screen also judges the baseline's relevant documents whose full text the task holds. Those that pass join the option's held documents. They are already fetched and first-read for the task, and are never fetched or read again. A carried batch whose screen call fails is dropped, not kept. Baseline documents with an abstract only are not carried, and longlist documents are not carried: the longlist never fetched or read them. Which of those to read is a question for the synthesis refinement task (owner, 9 December). | `assess/screen.py`, `assess/inputs.py`, `reads/first_read.py` | +0.25 USD (more screen and classify calls, a larger catalogue) |
| V2 | The read limit of an option (`OPTION_DOCUMENT_LIMIT`, 150) is set so that it rarely cuts, as the baseline's is. The plan sets the number from the staging counts. About 180 documents pass the screen for an option today. | `assess/limits.py:20` | +0.30 USD |

### S — Shortlist places

A place has one stored state for both kinds of user place (`shortlist_state = "added_by_you"`).
The rule that follows from that is stated here, so that no schema change is needed.

| Id | Behaviour | Where |
|---|---|---|
| S1 | An option the user named at planning holds an *added by you* place when the shortlist is built. In the staging runs, 6 of 6 such options got no place. Edge cases: a named option that `constrain` excluded holds no place and the card says why; a named option that clustering merged into another gives the place to the option that holds it; a named option whose search failed still holds a place; when the user named more than five, all hold places and Policy Atlas proposes none. | `shortlist/shortlist.py:320-324`, the shortlist prompt |
| S2 | An option the user adds at the shortlist review takes a place at once and removes no pick, so the shortlist can hold more than five. The server already does this (`api/longlist_actions.py:316-353`); the plan confirms where the fault that users saw lies, which is expected in the client view. | `frontend/src/api/mutations.ts`, the shortlist view |
| — | **One counting rule for both.** Every *added by you* place counts towards the five when Policy Atlas next proposes (a rebuild, a change of appetite, "Suggest more"). No proposal removes a user's place. | `shortlist/shortlist.py:324` |

### F — Full texts

Nothing here hides who we are. No browser-like user agent, no rotating addresses, no headless
browser, no defeat of an access control.

| Id | Behaviour | Where |
|---|---|---|
| F1 | The search asks OpenAlex for a work's list of copies (`locations`). When the first address fails, the fetch tries the open copies. 404 failed fetches in the staging runs had an open copy we did not try. The extra addresses must fit the time of one fetch run; the plan states that budget with F2. | `search_live.py:79-103`, `fetch_live.py` |
| F2 | Europe PMC is tried again after a timeout (once today; 57% fail). | `fetch_live.py:931-992` |
| F3 | A refusal logs its HTTP status, final host and response header names. No cookie or token value is logged. | `ingest_full_text.py`, `ops/ingest_worker.py` |
| F4 | A failure that will not pass is not queued again on a rerun: a host refused every address of the document, open copies included, or the file does not exist. 454 were tried again in the staging runs and 11 succeeded. | `ingest_full_text.py:1764-1775` |
| F5 | The JavaScript stub page that Elsevier returns is labelled as a refusal, not as "empty" (615 cases). | `ingest_full_text.py:1161-1168` |
| F6 | OpenAlex semantic search has one limiter for the whole process. 11 searches were lost for good in the staging runs. | `search_live.py` |

### K — Check-ins

| Id | Behaviour | Where |
|---|---|---|
| K1 | In an Options scoping walk, a floor trigger that fires does not pause the walk. It is still recorded and shown as a flag, by the path that unattended walks use today (`runner.py:2524-2529`). A pause that the watch would raise at such a boundary is not raised either; it is recorded (owner, 9 December). The walk's own pauses stay: the baseline gate and the shortlist review. In the staging runs the low-score check-in fired in 4 of 8 tasks and two tasks never finished. | `runtime/steering_triggers.py`, `runtime/runner.py`, the scoping chains |

### M — Model

| Id | Behaviour | Where |
|---|---|---|
| M1 | The strong tier is GPT-6.2 Sol on every route, for every capability. The price tables hold its price. Timeouts do not change. Owner decision; no comparison test. | `model_routes.toml:200,229,287`; prices: `theory_of_change/cost.py:28`, `scripts/cost_per_run.py:79`; pins: `backend/tests/core/test_model_routes.py`, `tests/core/data/request_capture_responses.json`, `tests/scripts/data/cost_per_run_fixture.json`, `scripts/evals/theory_of_change/gt_eval.py:61` |

### U — From user testing

| Id | Today | Behaviour after | Where |
|---|---|---|---|
| U1 | After the user clicks "Assess", the shortlist view says "A walk is running." under the Assess control and under Suggest more. This is backend language. | The line is removed in both places. The controls stay off while a run is active; the run status that the page already shows gives the reason. | `frontend/src/views/longlist/ShortlistView.tsx:160,174` |
| U2 | In the report's options table, each option row links to its assessment. The row "Current policy continues" links to nothing. | That row links to the baseline report. | `frontend/src/views/longlist/assessmentPresentation.ts:314`, the report view |
| U3 | When the longlist walk ends and the shortlist waits for the user's review, the task status says "Complete". The status word reads only the latest run's status, and it feeds the task list, the run trace, the status bar and the browser title. | The status uses the wording a paused task has today ("Paused · waiting on you", or the owner's name for other viewers), with the paused mark, when all of these hold: the task is an Options scoping task; its longlist walk ended (complete or complete with gaps); the shortlist holds at least one place; no assessment has started for the task. In every other state the status is as today. The plan derives this from fields the client has; a new field is the fallback. | `frontend/src/ui/brand/taskStatus.ts:56-107`, the task read model |
| U4 | At the shortlist review, the Task Agent does not tell the user what to do next, and the chat cannot start the assessment. | (a) When the longlist walk ends, the chat shows guidance: check and amend the shortlist, then click "Assess". The plan names the mechanism; no user turn exists at that moment. (b) "Assess" is a new verb of the longlist chat. It is proposed in words and applied only on the user's next confirming turn, as every chat verb is (ADR 0039 decision 11). It starts the assessment through the same admission as the button. | `api/longlist_turns.py` (`longlist_verbs_v1`), `api/assessment_start.py`, `api/routers/longlist.py:352` |

### R — Naming

| Id | Behaviour | Where |
|---|---|---|
| R1 | The module `baseline/short_form.py` is renamed `baseline/text.py`. It builds both the short form and the whole baseline text, so the old name misleads. It stays one module: it is the one place where later steps read the baseline (21 importers). No behaviour changes. | `options_scoping/baseline/`, importers and tests |

### T — Blind tests, for the owner to decide

Each test writes pages from stored papers into scratch storage, never onto real rows
(`rewrite_page` clears the stored page). Ten options are used, five from each staging
question. Both sides of a pair are written by the same code in the same session, so that the
writer's own variation is on both sides. A reviewer who does not know which is which marks
each pair on the eight heads of the staging review and counts lost figures, named schemes and
UK sources. The owner reads at least one pair blind and decides.

| Id | Compared | If the owner accepts |
|---|---|---|
| T1 | The page as today against the page written without the `here` paper. The preference check (`assess/preferences.py:94`), which reads the `here` paper, is run again for the variant. | **T1a:** the `here` paper is not written (about −1.30 USD a task); the page, the map question and the preference check work without it. Needs spec change SC10. |
| T2 | The page as today against the page whose writer also receives each paper's `looked_for_not_found` list. About two gaps for each paper are lost today. | **T2a:** the page writer receives the list. |

The slice lands T1a or T2a only if the owner accepts the test. Each then needs its own test
under A2.

## Measured, not limits

The estimates come from token counts, simulations and single probe calls on the staging runs.
No full run has confirmed one. The live check measures stages and whole tasks; it cannot give
a saving for each id, because all changes are in at once and two runs of one question return
different documents.

| | Today | Expected after | How |
|---|---|---|---|
| Machine time | 52 min (sum of the middle values of each stage, five options). Whole tasks: 53 to 68. | about 40 min | L1 to L8 give −12.9, less overlaps; the stagger of C1 adds about +0.5. Without L2: about 44. |
| Cost | 15.50 USD (Langfuse session total at list prices; a floor, because token counts are lost on some error paths) | about 13.70 USD | C1 to C5 give −2.40; D1 and D2 −0.05; V1, V2 and F1 add about +0.62. If A3 fails: about 15.75. |

Not in the table: the price of GPT-6.2 Sol (the strong tier is about 1.20 USD of today's cost),
and T1a (−1.30) if accepted. A change that saves less than its estimate is not a failure. A
change meant to keep content that turns out to alter it goes to the owner (§ Stop conditions).

## Scope / Out of scope

**In:** the behaviours above, in `backend/src/policy_atlas/options_scoping/`, the named files
of `evidence_search/`, `runtime/`, `api/` (`read_models/card_text.py`, `routers/longlist.py`,
`longlist_turns.py`, `longlist_actions.py`, `assessment_start.py`), `ops/ingest_worker.py`,
`core/openai_client.py`, `model_routes.toml`, `theory_of_change/cost.py`,
`scripts/cost_per_run.py`, `scripts/evals/theory_of_change/gt_eval.py`, the frontend files
named above, and their tests and fixtures. Also, from the plan: `api/routers/task_agent.py`,
`api/routers/common.py`, `api/contract/` (the task and turn-action shapes),
`runtime/harness.py`, `runtime/task_plan.py`, `runtime/longlist_verbs_prompt.py`, and one log
line in `core/events.py` for the append-retry count.

**In, from [deferred.md](../../deferred.md):**

| Lines | Entry | What this slice does |
|---|---|---|
| 585–591 | Cost of a scoping task and its levers | Rewrites it with the measured figures. The three levers it names (fewer analysts, a cheaper model, a smaller limit) are not taken. |
| 164–167 | Provider rate limits shared by concurrent runs | Takes the OpenAlex semantic part (F6). The cross-task part stays. |
| 377–381 | Two extract runs collide on `uq_ser_memo`; "due now" | The code already handles the conflict (`extract.py:1355-1397`, log `extract.memo_conflict_reused`). The plan checks the entry and deletes it if it is stale. |
| 633–634 | A child search cut off at the join can still acquire | Stated in § L2 conditions. |
| 701–705 | Option walks can each pay for a first read of one document | V1 raises the overlap. The plan takes the claim-before-call fix in or shows the cost is small. |
| 979–988 | Event-log sequence allocation can lose races when several walks append | L2 raises the load. § L2 conditions, point 4. |
| 454–456, 489–492 | Judge envelope work reserved for the synthesis refinement task | D5 changes the scoping envelope only; the entries get a note. |

**Left on purpose** (the entry stays, with a note that this slice saw it): 161–163 (acquire
dedup in memory; the longlist already runs 10 to 12 child acquires at once, and the plan says
whether one more makes a duplicate document likelier), 314–316 (one screen run for each scope
at a time; L2 keeps that rule), 696–700 (peak connections; measured in the live check),
941–943 (branches inside one run; L2 overlaps walks, not branches), 973–975 (the hand-rolled
fan-out of extract, screen and classify; L6 changes a width, not the shape), 1025–1031 and
1080–1086 (request shape and tool-loop tidy-up; taken only if C1 or C3 must touch that code),
1061–1064 (timeouts of raised steps: the owner ruled that there are too few runs to size
timeouts; no timeout changes in this slice).

**Out — the scaling and robustness task (074):** everything under `infra/`; a larger database;
the fetch cap; deploys that kill running tasks (`startup_sweep`); several tasks at once; limits
for each task and each environment; a retry wait with jitter for model calls; `ASSESS_WIDTH`.

**Out — the synthesis refinement task:** which documents are read and how many (75% of
first-read notes were never opened in one task; 44% of first reads had an abstract only);
longlist documents in option sets; the mix of evidence in the option search plan; the search
limit of 150 for each source; a new shortlist step; narrower reads; shorter catalogue cards;
one shared reading for each option; notes without quotes; a compact output format for the
writers; page length and hedging; `how_sure` for the writer.

**Out — backlog:** the wider refinement of check-ins and of the Task Agent (K1 and U4 are the
only changes here); the longlist ceiling of 25.

**Out — found, not taken** (a structural change for seconds or cents): the summary judge
beside the repair; repairs for each section; the preferences step started early; a streamed
search plan; hedged judge calls; classify and appraise beside the fetch; the map beside the
scheme ledger; the status step beside the profile; ledger parts for each batch; compact notes,
catalogue and search formats; a shared cached start for the search plan, page, profile line
and constrain steps; timeouts; the second classify of baseline documents; chat cache
writes; lower reasoning settings; a faster Overton pace; a second fetch try inside one run.

**Must not change:** the six option papers and the five baseline papers (but see T1a); the
analyst model and its reasoning setting; the documents an analyst can reach, except that V1
and V2 add some; the quotes in notes results; Evidence search behaviour, except the shared
code this contract names; the Evidence search grounding judge, request and verdicts; Theory of
change, except its model tier and price (M1).

## Constraints & approval gates

Approval of this contract approves the gated items below. Anything else that meets a gate
stops the build.

| Gate | Item | What is approved |
|---|---|---|
| Production config | M1 | The committed route file selects production models. The strong tier changes for every capability, with seven Theory of change steps. |
| Runtime egress | F1 | More fetches of full texts from document hosts that OpenAlex names. Same class of destination as today ("document hosts"); no new service. F2 to F6 add no destination. |
| Public interface | L2 | In the longlist's event stream: the fan-out counts one more child search, so the progress line "n of M searches" and the child count of `active_run` go up by one; the stages screen, classify, appraise and extract each run twice in one walk; the longlist walk has no "Searching" stage of its own, because the broad search is a child; and the four steps of the pass before the join carry their own step names in the raw event, while the stage the user sees keeps its name (owner, 9 December). Nothing else in the stream or the read changes. |
| Public interface | D8, U3, U4 | New fields on the option card read model; a field that tells the shortlist review from a finished task, only if the client cannot derive it; one new chat verb ("assess"). Each through `make openapi-sync`. |
| Schema | none | No migration. The removed fields are JSON keys. If any item turns out to need a column, a new check-constraint value or a new `evidence_scope.purpose` value, that item stops. |
| Dependencies, CI, auth, scaffold | none | — |
| Prompts | C1, C2, C3, C5, D3, D4, D5, D6, D7, S1, U4, T2a | Prompt text is hash-pinned. Each edit is lead work and is re-pinned with its diff recorded. D5 edits no text that an Evidence search call sends. |

Other constraints:

- The frontend and the backend deploy together. No handling of old stored data: Options
  scoping is on staging only.
- **Fast-tier quota.** The fast tier reached its quota on 7 of 12 days. L4, L6, L7, L8, V1 and
  V2 add fast-tier calls for each minute. They land at the new values only after the quota
  raise is granted. If it is not granted when the pull request is ready, they land at
  today's values, the live check runs at those values, and the wider values go to
  `deferred.md`.
- A new fan-out uses `submit_with_context` and returns its usage. Retry layers multiply; no
  item adds a try.
- Model output passes `scrub_nul` before it is stored.
- If L2 or C1 stops, the spec changes that describe it (SC4; SC7) are put back.

## Decisions that need a record

One new ADR, written in the design phase after the plan review, for:

1. Work that overlaps in the longlist: the broad search as a child walk and the pass before the
   join. Amends ADR 0040 decision 1 ("the whole pool once") and touches ADR 0039 decision 5.
2. In Options scoping, a floor trigger records a flag and does not pause. Amends ADR 0021
   decision 3 ("never suppressible") for this capability; decision 1 (every decision stays
   visible) holds.
3. The shared cached start for sibling calls of one step, by cache breakpoint. Extends
   ADR 0042 decision 3.
4. The first read as documents land. Extends ADR 0043 decision 1 and ADR 0051.
5. "Assess" as a chat verb under the propose-then-confirm rule. Extends ADR 0039 decision 11.

The strong-tier change is an amendment line on ADR 0042.

## Public / private boundary

Public and committable: the code, tests, this contract, the rubric, the plan, the ADR,
`verification.md` with totals and counts. Private, never committed: the `research/` folder
(with the raw review records), Langfuse traces, document text, page text of real tasks,
staging task ids beside user names, account ids, keys. No real person's name in code, tests
or fixtures.

## Design annex

None. The frontend changes are small: D8 shows three fields that exist, U1 removes a line, U2
adds a link, U3 shows an existing status word, U4 adds guidance text in the chat. The
`frontend-designer` agent makes them, to the shared presentation rules. The lead writes the
copy (the Task Agent's guidance and the "assess" proposal).

## Model route

Route `bedrock`. No step changes tier, and no reasoning setting changes.

| Step group | Tier | Change |
|---|---|---|
| Analysts (`option_analyst`, `baseline_analyst`) | Terra, high | Prompt layout, cache breakpoint, fields (C1, C2, C3, C5). |
| First read | Luna, low | Line range in place of a reprinted quote; two output fields removed (D3, C3); earlier start (L1). |
| Writers (`baseline_write`, `scoping_report`), `longlist_discover`, `longlist_shortlist`, and seven Theory of change steps | Sol | Model version 6.1 → 6.2 (M1). |
| Grounding judge | Luna | Three metadata fields in scoping calls (D5). |
| Option screen | Luna | Also judges baseline documents (V1). |
| Placement, shortlist | Terra, Sol | Prompt fixes (D4, S1). |

Before M1 lands, a probe shows that GPT-6.2 Sol does what the product asks of the strong tier:
structured output at the two reasoning settings in use, streaming, the explicit cache body,
tools for any strong-tier step that sends them, and image input (one Theory of change step
reads a diagram). One call has shown only that the model
answers.

## Disciplines binding this slice

- **Reuse before new code.** The cache breakpoint, the hand-off pattern for work that starts as
  documents land, child walks, the unattended trigger path, the chat verbs and the fan-out
  helper all exist. The plan names the one it reuses for each new piece.
- **No structural change for seconds or cents.** If an item needs more structure than its
  estimate is worth, it stops and goes to "found, not taken".
- **A cache claim needs a clean measurement:** a fresh prefix for each block, first-time
  successes only, the request the product sends, judged for each call name.
- **A judge envelope change re-baselines verdicts** (D5): replay stored claims, read every
  verdict that flips, sample the ones that do not.
- **Flag, don't drop; honest absence.** A note, a sentence, a document or a trigger that is
  removed or silenced is counted and stays visible where it is today.
- **Leave deferred seams as seams** in `deferred.md`.

## Stop conditions

Halt the item and report when:

- a gate in § Constraints is met that this contract does not approve;
- check A3 fails for a step: a later turn of a paper no longer reads its own chain with the
  breakpoint in place, or siblings do not share the start after a stagger. That step's C1
  change stops; if it is the analyst step, C2's saving and C5 stop too;
- one of the § L2 conditions fails;
- a change meant to keep content alters it in its rerun check, by the pass rule the plan fixed;
- the GPT-6.2 Sol probe fails for a feature the product uses;
- the turn or token budget of the plan is spent.

An item that stops does not stop the pull request: the rest lands, and the item goes to
`deferred.md` with its reason.

## Acceptance checks

| Id | Check |
|---|---|
| A1 | `make verify` is green. |
| A2 | One focused test for each behaviour id, at a public boundary (route, public function, rendered component, stored row). The pure width constants (L4, L6, L8 widths) have no test of their own; the live check covers them. |
| A3 | **Cache check, before C1, C2 and C5 are built.** With a fresh prefix for each block and the request the product sends, recorded for each call name: (1) a multi-turn analyst request with the breakpoint reads its own chain on turn two; (2) a sibling started after a stagger reads the shared start, and the shortest stagger that works is recorded; (3) whether a different response format, a different tool list or a different system prompt breaks the read. The pass marks are in the plan (§ 0, R-8), and the check runs again on the built request builders. |
| A4 | **Content check for C1 to C5.** The plan fixes the pass rule in numbers before the run: documents cited and figures kept, against the spread of two runs of the earlier code. Run on three stored options and one stored baseline. |
| A4b | **First-read replay (D3, C3).** Stored documents are read again with the new prompt. Reported against the stored notes: the count of notes kept; and for a sample that includes notes with no figure, the share whose lines do not support the note. |
| A5 | **Judge replay (D5).** Stored scoping claims are judged with the new envelope; every flip is read; a sample of unchanged verdicts is read. One test asserts that the Evidence search judge request is byte-identical to today's. |
| A6 | **Blind tests T1 and T2** are run as § T says and the pairs are given to the owner. |
| A7 | **Live check on staging**, after the pull request is on `dev` and deployed to staging, and before any production deploy. A failed A7 blocks production. The two questions of the staging review are run again from the plan to the report with five options each (childhood obesity in the UK; safe AI in schools), with one option named at planning and one added at the review. Recorded for each stage: time, cost, calls, cache share for each call name, documents fetched and read, peak database connections, fast-tier tokens for each minute, event-log append retries. Compared with the runs of 2 to 3 December. Expected cost of the check: about 30 USD and about 90 minutes. |
| A8 | In A7: no trigger pauses a walk, and fired triggers show as flags; the named option holds a place; the added option shows at once; the card shows the three fields; no page sentence is emptied by a repair of a baseline citation; the status says "Paused · waiting on you" at the shortlist review and "Complete" after the report; one of the two assessments is started from the chat by propose and confirm; the report's first table row opens the baseline. Counted and recorded: names of private persons on pages (D7); baseline documents that joined option sets (V1); documents fetched from an open copy (F1); notes dropped by the first read (D3). |
| A9 | One Theory of change run and one Evidence search run on staging complete on GPT-6.2 Sol, and a person reads their outputs for a fault of form (broken structure, a cut-off answer). |

Deterministic checks are tests (A1, A2 and the byte-identical test of A5). The others are
measured or judged, and their evidence goes into `verification.md`.

## Verification evidence expected

In [verification.md](verification.md): command results; the before and after table for each
stage and for the whole task; the cache check for each call name; the rerun and replay results
with counts and the pass rule; the blind test pairs and the owner's decision; the list of
prompt re-pins with diffs; the items that stopped and why; the entries changed in
`deferred.md`; a public-safety confirmation; known gaps.

## Spec changes for the owner

The owner accepted SC1 to SC10 on 8 December 2026. SC1 to SC9 are applied in the design phase.
SC10 is applied only if the owner accepts blind test T1. The owner accepted the four amendments
of revision 2 on 8 December; SC1b, SC3b, SC6b and SC7b are applied.

| Id | Where | Change |
|---|---|---|
| SC1 | capability.md, components.md § 8 | Accepted: options named at planning hold *added by you* places that count towards the five. An option added at the review takes a place at once, beyond the five. |
| SC2 | components.md § 1 | Accepted: a named option holds an *added by you* place on the shortlist. |
| SC3 | execution-orchestration.md; capability.md § Check-in points | Accepted: an Options scoping walk raises none of Evidence search's check-ins or floor triggers; its own pauses stay. |
| SC4 | components.md (chain, table, § on child walks) | Accepted: the broad search is a child walk too. The walk processes the documents it already holds while the searches run, then the rest after the join. |
| SC5 | components.md (table) | Accepted: the first read of a document starts as its text lands. |
| SC6 | capability.md, components.md § 9 | Accepted: an option's document set also takes the baseline's and the longlist's documents that bear on the option. |
| SC7 | prompting.md rule 3 | Accepted: a data block that several steps share may come first, as their shared cached start. |
| SC8 | components.md § 9 | Accepted: a first-read note points to a line range and code takes the quote from those lines. |
| SC9 | components.md § 9 | Accepted: an analyst that runs out of tool calls writes from what it has, and the paper says so. |
| SC10 | components.md, trust.md | Accepted, conditional on T1: five papers. |
| **SC1b** | the two SC1 passages | Accepted: add "Every *added by you* place counts towards the five when Policy Atlas next proposes." |
| **SC3b** | the two SC3 passages | Accepted: "…pauses for none of Evidence search's floor triggers. A trigger that fires is still recorded and shown as a flag." |
| **SC6b** | the two SC6 passages | Accepted: remove "and the longlist's": only the baseline's documents that bear on the option join the set. |
| **SC7b** | prompting.md rule 3 | Accepted and applied on 9 December: "sibling calls of one step" in place of "several steps". Calls of different steps do not share a start in this slice. |

## Open items for the owner

| Id | Question | Recommendation |
|---|---|---|
| O1–O7 | Settled on 8 December: F1's egress approved; D5 stays here; the strong-tier change may reach Theory of change; the GPT-6.2 Sol quota request does not block the build; no mock for D8; U3 uses today's paused wording; D3 by line ranges; D7 by prompt guidance. | — |
| O8 | Settled (owner, 8 December), as recommended: L2 changes the longlist's event stream (one more child in the search count; four stages run twice) and needs the five conditions to hold. Keep it, with those changes approved? | — |
| O9 | Settled (owner, 8 December), as recommended: V1 is narrowed to baseline documents, because longlist documents were never fetched or read. | — |
| O10 | Settled (owner, 8 December), as recommended: L3 shortens the wait before a second delivery; it no longer retries inside one run. The saving falls from about 1 minute to about half a minute. | — |
| O11 | Settled (owner, 8 December), as recommended: K1 keeps fired triggers visible as flags. | — |
| O12 | Settled (owner, 8 December), as recommended: U4: the chat proposes "assess" and the user confirms on the next turn. | — |
| O13 | Settled (owner, 8 December): one pull request, with commits in four groups. The live check runs on staging after it is on `dev`, before production. | — |
| O15 | Settled (owner, 9 December), from the plan: L2's two further stream changes are approved; K1 also stops the watch's pause in scoping walks; V1's one extra fetch is accepted and counted. | — |
| O16 | Settled (owner, 9 December), from the plan review: V1 carries only baseline documents with full text (this replaces the "one more fetch" ruling); C1's part for four other steps is not built; two local reference runs at build open, about 30 USD, give the data for every replay and blind test, and no staging data is copied; the L2 load test stays. | — |
| O14 | Settled (owner, 8 December), as recommended: The cost estimate is now about 13.40 USD, and about 15.70 if the cache check fails. The Goal says cost "goes down a little, or stays the same". | — |

## Adversarial review

Contract stage, 8 December 2026. Reader: a Claude agent with no context of the authors, in
place of Codex (not available). It read the contract, the rubric, the specs, the ADRs, the
deferred work and the code, and not the research folder. Result: 3 blockers, 23 major and 4
minor findings. The raw record is in `research/` and is not committed.

| # | Finding | Adjudication in revision 2 |
|---|---|---|
| 1 | L2 contradicted its own gate: a broad child and a second pass change the event stream. | Accepted. The gate row now names and approves the stream changes; O8. |
| 2 | V1 rested on a wrong fact: longlist documents were never fetched or read. No rule for "bear on the option". No cost. | Accepted. V1 is baseline documents only, chosen by the option screen, with an estimate; SC6b; O9. |
| 3 | A7 could not run if the quota raise was late. | Accepted. The quota rule and A7 now allow today's widths. |
| 4, 5, 6 | C1 and C2 assumed opposite things about the cache key; C1(b) could cost more than today's system-prompt cache; the stagger had no size and no time cost. | Accepted. A3 now settles all three; `longlist_discover` is out; the stagger is in the time table; SC7b. |
| 7, 8 | D2's cause is not visible in the code; "every document its input cites" let a page cite any task document. | Accepted. The plan finds the path first; the allowed set is bounded. |
| 9 | L3 removed a wait the code has on purpose, and needed two tries in one Lambda run. | Accepted. L3 shortens the wait; O10. |
| 10 | K1 would hide flags, against ADR 0021 decision 1. | Accepted. Flags stay; SC3b; O11. |
| 11 | U4 named the wrong module and skipped propose-then-confirm. | Accepted. U4 is a chat verb; O12. |
| 12 | U3's states were not listed; rubric 3 did not match the gate row. | Accepted. |
| 13 | S1 and S2 share one stored state; edge cases missing; S2's server behaviour exists. | Accepted. One counting rule; SC1b. |
| 14, 15 | The broad child had no intent record and changed failure meaning; a deferred entry on event-log races was mislabelled. | Accepted. § L2 conditions. |
| 16 | The memo collision is already handled in code; the rubric row could not be judged. | Accepted. |
| 17 | D3 trades dropped notes for unchecked pointers; three readers of the quote were not named. | Accepted. Stated in D3; A4b measures it. The owner chose the line-range fix. |
| 18 | D5 had no check that Evidence search stays unchanged; one envelope version is shared. | Accepted. A scoping envelope version and a byte-identical test. |
| 19, 20 | A4 could hardly fail; A7 cannot give a saving for each id. | Accepted. A pass rule fixed before the run; stage-level reporting. |
| 21, 22 | The headline figures did not add up and counted nothing that adds cost; the quota rule covered too few items. | Accepted. One table; the rule covers L7, V1, V2. |
| 23, 24 | M1 missed files and a probe feature; the rollback claim was wrong in one path. | Accepted. M1 is its own commit (the owner chose one pull request); § Risk tier states the path. |
| 25 | T1 touches the preference check and the map; pair count and method were missing. | Accepted. § T. |
| 26 | Several behaviours had no check beyond "a test exists"; some rubric rows could not be judged. | Accepted. A8 counts; rubric reworded. |
| 27–30 | F5's second sentence described today's code; D9 was ambiguous; U1 removes a stated reason; scope and wording slips. | Accepted, except U1: the owner asked for the line to be removed, and the page's run status gives the reason. |
| 31 | Simpler alternatives. | Taken for K1, L3, D2, C1(b), S2, U3. Not taken for L2 (O8). |

## Risk tier & review focus

**Tier 4.** The route file change is production config for every capability. The slice also
adds runtime egress of an existing class, changes how two walks order their work, changes a
public event stream, and edits many hash-pinned prompts. Tier 4 needs: a human-approved plan,
an ADR, a rollback plan, contract-stage and plan-stage adversarial reviews, a security lane,
a human deep review.

**Rollback:** by commit group. Group 1 is one line for each route plus prices and pins. Group
2's items touch separate files and can be reverted alone. Group 3's items share prompt files
and one pin file, so group 3 is reverted as a whole. Group 4's L1 and L2 keep the old order behind the same
step names. One path does not survive a revert of C3: a paper stored by the new code lacks
three fields that the old response format requires (`baseline/analysts.py:440-445`), so a
rerun over such a paper fails validation after a revert. The fix on revert is to run those
papers again; Options scoping is on staging only.

**Review focus:** U4 (the chat starts an assessment only by propose and confirm, under the
button's admission); L2 (the five conditions; overlap of passes on one scope; late documents;
event-log appends); L1 (liveness, usage on the right run row, a rerun that reads what is
left); C1 (the cache claim is measured for each call name; prompt content is the same in a new
order); K1 (flags stay; scoping's own pauses still fire); S1 and S2 (a user place is never
removed); D5 (no Evidence search byte changes); F1 (the address guard holds for new hosts;
headers in logs carry no secret; the time budget of one fetch run); M1 (every place a model
id or price lives); scope creep into the refinement task's questions.
