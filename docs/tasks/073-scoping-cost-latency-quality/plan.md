# Plan: 073-scoping-cost-latency-quality

Behaviour ids (L, C, D, V, S, F, K, M, U, R, T), acceptance checks (A1 to A9), spec changes (SC), the commit groups and every term are defined in [contract.md](contract.md), revision 2. This plan cites them and does not restate them. It was written against the as-built code on branch `task/073-scoping-cost-latency-quality` at `3022bb10`, not against the contract's own claims. Where a phase names a file or a line, the executor checks it again before it edits.

> **Status:** draft 2 · lead. Plan-stage adversarial review: done 2026-12-09 by a Claude reader with no
> context of the authors (Codex not available); its findings are folded in as § 0. Plan approved (before
> implementation): 2026-12-09 · owner, with P-9, P-10 and P-11 and the L2 load test kept. ADR: 0053, accepted 2026-12-09 (contract § Decisions that need a record).
> The build runs in one fresh conversation with `task-cycle-build`. The review runs in another.

**Read § 0 first.** It holds the amendments from the plan review. Where § 0 and a later section differ, § 0 wins.

**Executor marks.** `deep-reasoner` is the default doer. Every prompt text edit, judge envelope, line of copy, pass rule, adjudication and seam design is `lead`. Frontend work is `frontend-designer`. Probes and replays are `builder`. Mechanical sweeps are `fast-worker`. No task is marked `codex`. Every delegate brief says: run the phase gate yourself; the final message is the report, with the tail of the gate output; use your own test database (`DATABASE_URL` with a `*_test` name of your own).

**Prompt text is not drafted here.** Where a step changes a prompt, the plan says what the prompt must achieve. The lead writes the words at build time, re-pins with `python3 scripts/prompt_hash_guard.py --update`, and records the diff.

---

## 0. Amendments from the plan review (these replace the text they name)

The review found 2 blockers, 13 major and 9 minor points. The raw record is in `research/` and is not committed. Each row below is binding on the phase or decision it names.

| # | Replaces | Amendment | Review finding |
|---|---|---|---|
| R-1 | X9, § 9 risk 1, and the data source of A4, A4b, A5, T1, T2 | **Local reference runs.** The first step of Phase 0, after X1, runs the two live-check questions on the build-open code on the lead's machine, route `bedrock`, five options each, from the plan to the report (about 30 USD, about 2 hours). Their stored rows are the data for every replay and blind test. No staging data is copied. A git worktree at the build-open commit, with its own database copy of those rows, gives the "earlier code" runs of A4. If the reference runs cannot complete, each check that needs them stops under the contract's stop rule and is named in `verification.md`. | 2 |
| R-2 | X3; Decision 1 condition 4; § 9 risks 2 and 3 | **X3 uses the real components.** It runs the real `screen`, `classify`, `appraise` and `extract` over a seeded pool that holds at least one retracted document, with a slow fake model backend, while 12 stub children append as many events as a real child does (count them from a reference run of R-1). Pass rule, fixed now: no append error; the largest retry count is at most 16 of 32; and no child waits more than 5 seconds in total on appends. An open transaction that has appended an event and then does slow work (`evidence_search/assess/screen.py:683-755`) would fail the third rule. If X3 fails, L2 stops. This slice does not move appends inside Evidence search components to make L2 fit. | 1, 24 |
| R-3 | Decision 1, "If L2 runs" | Add to the places keyed by step name: `_SKIP_DIRECTIVE_KEYS` (`runtime/runner.py:258`, `:801`) and `OPTIONS_SCOPING_STEPS` with `_validate_registry` (`runtime/task_plan.py:117-130`). Drop the edit "keep query lines for the broad child": the client shows ticks of the tracked walk only, so the lines are lost with the stage row the owner approved. The "S sources" count of the progress line now includes the broad search's documents; state it in the ADR. The broad child is dispatched first, but the child pool is shared by every task: when another task holds the pool, the broad child waits, and a broad child that fails or is cut off fails the walk. The Phase 9 test "parked and resumed between the passes" is replaced by "interrupted between the passes and run again": a longlist walk never parks. | 4 |
| R-4 | Decision 4 (V1) and P-8 | **V1 carries only baseline documents whose full text the task already holds** (`ingested`). They are never queued for a fetch again, so no option walk can take a fetch from another, and the owner's ruling on "one more fetch" is not needed. A carried batch whose screen call fails is dropped, not kept: the fail-open rule of `assess/screen.py:314-322` stays for the option's own documents only. Each carried document that an option keeps is also classified on that option's scope (fast tier; appraise makes no model call): the 2C and 10 briefs state the expected call count from the reference runs, and it is part of the quota-gated set. `basis.documents` marks carried entries, and `documents_found` counts the option's own search only. | 3 |
| R-5 | Decision 7 (S1) | **No History rule.** A planning-named option gets `shortlist_state = "added_by_you"` where the plan's own options are minted, as S2 does in `add_option`. `exclude_option` then clears the place as it does today, and "including it again does not restore the place" stays true. The shortlist step keeps only the two edge cases that need it: an option that clustering merged gives its place to the option that holds it; an option that `constrain` excluded holds none. The brief states that a user place counts towards `ASSESS_LIMIT` (10), so `too_many_options` can come sooner. | 7 |
| R-6 | Decision 8, the stagger | The leader is the first paper of `todo` in each format group, not of the static group. Its event is set in a `finally` around its whole `analyse` call, so a leader that fails before its first turn still frees the others. Followers wait on the event with a timeout of 30 seconds and then start. If A3 shows that a gap above zero is needed after the leader's first turn returns, followers wait that fixed gap after the event; this is a wait before a start, not a time budget inside a fan-out. | 5 |
| R-7 | Decision 8, C1(b); Phase 7; A3 result 4 | **C1(b) is not built.** Four prompt reorders, a new helper in `core/` and a second breakpoint for at most 0.31 USD a task is structure for cents. It goes to "found, not taken". C1(a), C2 and C5 stay. SC7 is narrowed to SC7b now. | 14 |
| R-8 | Phase 0 A3; Phase 7 | A3's pass rules, fixed now: (1) turn two reads at least 90% of turn one's input tokens from the cache; (2) a follower reads at least 90% of the shared start; (3) is a recorded fact with no pass mark. After Phase 7, the same three calls are sent again with the built request builders (about 0.20 USD). A miss there stops C1 under the contract's stop rule. | 10 |
| R-9 | Decision 6 (U4) | The pending "assess" stores the ids of the options that hold a place when it is proposed. At apply, the ids are compared with the current places; if they differ, the chat proposes again and starts nothing. The pending action is consumed in the commit before the walk opens, as `_apply_add` does (`api/longlist_turns.py:797-812`). | 6 |
| R-10 | Decision 3 (D2); A8 | `_ledger_blocks` takes the flag too. The live check also counts, before and after, the page sentences that restate a baseline figure and were repaired or emptied for any reason. If that count does not fall, D2 is not fixed and is reported as open. | 9 |
| R-11 | Phase map and the ownership table | Phase 8 does not run beside Phase 11, and Phase 11 does not run beside Phase 8: both edit `reads/first_read.py`. Add to the ownership table: `runtime/harness.py` (2C for L6, then 8, then 9) and `runtime/task_plan.py` (9). | 8 |
| R-12 | The executor brief line; Phase 2 and Phase 3 | Each parallel lane works in its own git worktree with its own `TEST_DATABASE_URL` and `DATABASE_URL`. `make verify-fast` resets the database that `TEST_DATABASE_URL` names. The lead joins the lanes by merging the worktree branches in Phase 3. | 13 |
| R-13 | Phase 14 | Add: one Options scoping task on the stub backends from the baseline to the report, with the counts of rubric row 14 read from the local database, and the exact command recorded. | 11 |
| R-14 | Phase 5; § 6 | The live check computes cost with `scripts/cost_per_run.py` and its price table, not from the Langfuse price row alone, because staging Langfuse may hold no price for the new model id. Phase 5 records whether the row exists. | 12 |
| R-15 | Decision 9 (K1); § 9 risk 5 | Resolved from the code: a scoping plan can carry `frequent` mode (`runtime/scoping_plan.py:1405-1406` copies it from the draft). `frequent` is the user's own choice of a pause at every step, and K1 does not change it. The default stays `moderate`. | 15 |
| R-16 | Phase 1 done-check | Escape the dot: the check greps for `baseline\.short_form` and `baseline import short_form`. The function name `baseline_short_form` stays. R1 needs no re-pin: no pinned prompt module imports the renamed module. | 16 |
| R-17 | Phase 2E (U1) | The test `frontend/src/views/longlist/ShortlistView.test.tsx:259` asserts the removed line. It is changed to assert that the control is off and has no such description, and the change is recorded for rubric row 5. | 17 |
| R-18 | Decision 2 (L1) | The reader thread opens its own connection. Each read commits on its own, as today, so a read survives a failed ingest run; the brief adds a test that the reader publishes no progress tick under the ingest stage. | 18 |
| R-19 | Phase 7 (A4); Phase 6 and 11 (A4b) | "Earlier code" in A4 is the build-open commit of R-1. A4 also reports the distinct documents opened or preloaded for each paper; the pass rule the lead fixes before the run includes a floor of 90% of the lower of the two earlier runs. The C3 part of A4b (the two first-read fields) runs at the end of Phase 6, on the reference runs. | 19, 20 |
| R-20 | § 6 runbook | The owner or the lead runs the live check in the review conversation, after the merge to `dev` and the staging deploy. The person who runs it drives the browser steps. If no trigger fires in the two runs, K1's flag is shown by the test of Phase 2D and the row says so. | 21 |
| R-21 | Decision 5 (U3) | The flag is false for a task whose plan is unattended, so it does not flash between the longlist's end and the follow-on start. | 23 |
| R-22 | Decision 8, first bullet | The section writer puts its breakpoint on a part of its own message and the task in a second message. The analyst request puts two parts in one message. The request translation accepts it; whether the provider honours it is what A3 measures. | 22 |
| R-23 | The phase map's order and "can run beside" column; § 8 wall time | **Schedule for about 7 to 8 hours of wall time** (owner, 9 December: bring the build time down; scope and checks unchanged). (1) After X1, the group 2 lanes (Phases 1, then 2A to 2E) start at once. They wait for no Phase 0 proof. (2) The reference runs of R-1 run at the same time in their own worktree at the build-open commit; A3, X3, X5 and X7 run beside them or straight after. (3) Phase 5 (M1) runs as soon as X7 passes. (4) After Phase 3, three lanes run side by side in their own worktrees: lane A = Phases 6 and 7 (the analyst prompt files); lane B = Phase 8, then Phase 11 (`reads/first_read.py`, `ingest_full_text.py`, the judge); lane C = Phase 9 if X3 passed, else nothing (`runtime/runner.py`, `runtime/scoping_plan.py`, `runtime/task_plan.py`, `option_search.py`). Phase 12 (U3, U4: `api/` and `frontend/`) runs beside all three. (5) To keep the lanes apart, two small edits move: the split of `OPTION_DOCUMENT_LIMIT` (V2) moves into Phase 2C, so that Phase 10 does not wait for lane C on `runtime/scoping_plan.py`; and Phase 10 (F1, V1, D2) starts after Phase 2D and 2B, beside the lanes, because it edits `assess/screen.py`, `assess/inputs.py`, `search_live.py` and `fetch_live.py` only. `runtime/harness.py` is edited by lane B first, then lane C. (6) Full `make verify` runs at X1, at the join of group 2, at the join of the lanes, and at the Phase 14 exit; a lane runs `verify-fast` at its own end, and the fetch-adjacent lanes (2B, B, 10) also run the ingest test file that `verify-fast` skips. The lead merges lanes in the order A, B, 10, 12, C, and re-pins prompts once at each join. | owner |

**Effect on the contract.** R-4 and R-7 change two behaviours and the cost estimate, and R-1 adds about 30 USD of paid calls. They are listed in § 2 as P-9 to P-11 for the owner.

---

## 1. Decisions fixed here (lead seam design)

Each decision answers one open question of the contract, with evidence from the code. The brief builds it and does not redesign it. Paths are under `backend/src/policy_atlas/` unless they start with `frontend/` or `infra/`.

### Decision 1 — L2: the five conditions

| # | Condition | Finding from the code | Verdict |
|---|---|---|---|
| 1 | Existing intent record and purpose | `run_child_search` (`runtime/option_search.py:248-307`) takes a `ChildSearchRequest` with any intent and context, purpose `targeted`. A broad child is a `targeted` record with `acquire_only: true`, no `option_id`, one new context key (for example `broad: true`), and the longlist intent as its intent text. `compose_scoping` (`runtime/scoping_plan.py:1640-1652`) composes `ACQUIRE_ONLY_CHAIN` for it. It must pick `LONGLIST_ACQUISITION_TARGET` (50) and not `OPTION_SEARCH_TARGET` (10) when the key is set. No new purpose value. | Holds |
| 2 | Readers of targeted scopes | See the reader table below. Two readers need an explicit filter. The others already exclude a child with no `option_id` or with a parent. | Holds, with two edits |
| 3 | Stream changes only as approved | Three changes exist that the gate row does not name. See below. | **Does not hold as worded** |
| 4 | Event-log append race | `core/events.py:33-94` allocates `max+1` and retries 32 times. Today the parent's own `acquire` and 10 to 15 children already append at the same time. After L2 there is one more child, and the parent appends from four more component runs while the children acquire. The code cannot show whether 32 tries are enough. | **Not provable from code; measured in Phase 0** |
| 5 | Join timeout | `OPTION_SEARCH_JOIN_TIMEOUT = 1800` is counted from the join call (`option_search.py:924`). With the pre-pass before the join, the children have had 2 to 6 more minutes when the join starts. The bound still holds. The comment at `:105-112` must be rewritten. | Holds |

**Readers of targeted scopes (condition 2).**

| Reader | File and line | Broad child today | Action |
|---|---|---|---|
| `searched_option_ids` | `runtime/option_search.py:518-552` | Skipped only by accident: a null `option_id` raises `ValueError` and is dropped | Add an explicit `option_id IS NOT NULL` filter |
| `_option_search_scopes` | `options_scoping/longlist/longlist.py:1321-1355` | Excluded: needs `parent IS NULL` and a non-null `option_id` | None; add a test |
| Option search read models | `api/read_models/repository.py:4347`, `:5166` | Excluded: filter on `option_id IN (...)` | None |
| `targeted_scope_ids` (chat) | `api/chat_scope.py:187-209` | **Included.** This is wanted: the broad search's documents must stay in the chat's scope set, as they are today through the longlist scope | None; add a test that chat still reaches a broad-search document |
| `_latest_run_row`, `parentless_walk` | `api/routers/common.py:405-445` | Excluded (child, targeted) | None |
| `_is_option_search` | `evidence_search/sourcing/search_loop.py:1370-1377`, used at `:2215` | **Treated as an option search**: live query lines are not published | Keep query lines for the broad child (read the new context key) |
| End-of-walk thread rule | `runtime/runner.py:5922` | Treated as an option search: its end does not close the thread | Correct as is |

**The three unapproved stream changes (condition 3).**

1. **The parent's own "Searching" stage leaves the parent walk.** Today `acquire` is a step of `LONGLIST_CHAIN` (`scoping_plan.py:266`) and its `run.started` and `component.completed` events belong to the longlist walk. `walk_stages` (`api/routers/sse.py:271-290`) folds each walk's own steps, and "an option search's steps name that child walk and stay with it". With the broad search in a child, the longlist walk shows no `acquire` stage row.
2. **The pre-pass needs new step names.** `completed_components` is a set keyed by step name (`runner.py:1024`, `:1569`), and `successful_runs` is a dict keyed by step name (`:1664`). One step name cannot run twice in one walk. The existing alias (`registry_component_for`, `runtime/task_plan.py:317-328`, which maps `screen_abstract` and `screen_full` to `screen`) can map four new step names to the four registry components. The public stage key is then the same (`stage_for_payload`, `api/stage_vocabulary.py:529-563`, reads `registry_component`), so the user sees the four stages twice, as approved. But the raw `run.started` payload carries a new `component` value.
3. **A failed broad child must fail the walk.** Today a failed child is a skipped entrant and the walk ends `degraded` (`runner.py:1420-1441`). The join returns counts only (`JoinOutcome`). New code must read the broad child's status after the join and end the walk `failed`. This is a behaviour the contract asks for, so it is not a gate breach, but it is new runner code.

**Recommendation.** Changes 1 and 2 are small and visible. The owner should either amend the gate row to name them (one line each) or drop L2. Under the contract as written, L2 stops at Phase 0, goes to `deferred.md`, and SC4 is put back. The plan carries L2 as a conditional phase (Phase 9) that runs only after the owner amends the row and the Phase 0 measurement of condition 4 passes.

**If L2 runs, the design is:**
- Dispatch: `dispatch_option_searches` gains the broad child as the first item, so it never queues behind ten option searches. The fan-out event's `child_capability_run_ids` and `total` go up by one (`_fan_out`, `option_search.py:746-760`). The progress line (`_publish_progress`, `:993-1045`) and the sources count follow with no further change.
- Pool: the option-search pool stays at `OPTION_SEARCH_WIDTH` (10). Today the parent's search runs on the parent thread beside ten children, so eleven acquires run at once. With the broad search in the pool, ten run at once. The connection budget does not grow. The chance of a duplicate document from the in-memory dedup (`deferred.md:161-163`) does not rise, because the count of concurrent acquires does not rise.
- Chain: `LONGLIST_CHAIN` loses `acquire` and gains four pre-pass steps after `suggest`, each aliased to its registry component. The join stays before `screen_abstract` (`runner.py:1408-1441`).
- Every place keyed by step name must accept the aliases: `_walk_directive_delta` (`scoping_plan.py:1541-1558`, the screen criteria), `_reference_kwargs` (`runner.py:6012-6037`), `LLM_BEARING_COMPONENTS` (the retry cap, `runner.py:1622`), `FLOOR_BOUNDARY_FOR_COMPONENT` (`steering_triggers.py:582-589`, so that pre-pass triggers still become flags).
- One pass at a time on one scope: the pre-pass and the post-pass are sequential steps of one walk, so the rule of `deferred.md:314-316` holds by construction.
- Extract: the second pass reads the scope's whole screened-in set and serves first-pass documents from the memo (`extract.py:743-811`). `longlist_scope` reads the scope's latest roll-up (`longlist.py:461-471`). The brief must prove with a test that the second roll-up lists the memo-served documents.

### Decision 2 — L1: the hand-off

- **Pattern reused:** `_StageEmbedder` (`evidence_search/sourcing/ingest_full_text.py:1459-1575`): a thread, an inbox, `hand`, `stop`, `finish`, and a copy of the caller's context variables. No new pattern.
- **Seam:** `ingest_full_text_sources` gains one optional parameter, a hand-off object with `hand(ids)`, `stop()` and `finish() -> dict`. Evidence search passes none and behaves as today. The stage's poll loop (`:1817-1849`) hands over the rows that reached a final state (`ingested`, `fetch_failed`, `parse_failed`) at each tick. A row still `queued` is not final: a first delivery that failed for a passing reason leaves the row `queued` (`ops/ingest_worker.py:315`).

```python
class LandedReader(Protocol):
  def hand(self, task_source_snapshot_ids: set[uuid.UUID]) -> None: ...
  def stop(self) -> None: ...
  def finish(self) -> dict[str, Any]: ...   # counts and usage_totals
```

- **The reader** lives in `options_scoping/reads/first_read.py`. The body of `first_read_scope` between job building and the store (`:245-339`) moves into one function that both the step and the reader call. The reader fixes its chosen set at the start with `chosen_documents` (`:81-122`), which reads only the screen, and reads the landed rows that are in that set. It uses `READ_SLOTS` and `FIRST_READ_WIDTH` as today.
- **Wiring:** `_run_ingest_full_text` (`runtime/harness.py:311-319`) builds the reader when the scope turns embedding off (every scoping scope does, `scoping_plan.py:205-218`) and a reads backend is present. The option walk's limit and focus come from the same helper that `chain_first_read_scope` uses (`options_scoping/assess/first_read.py:48-98`).
- **Usage:** the calls run inside the ingest component run, so their usage goes on the `ingest_full_text` run row, as `usage_totals` in that step's summary (`runner.py:6684-6708` reads it from `component.completed`). `document_read.capability_run_id` is the walk and does not change. The before and after table of A7 must add ingest and first read together, because cost moves between the two stage rows.
- **Liveness and progress:** the reader thread copies the stage's context, so its ticks would publish under the ingest stage. The reader publishes no tick of its own. The ingest tick stays "n of M documents". The `first_read` step then reports the rest, with a total that is only what is left.
- **Reruns:** `first_read` stays in both chains and reads what is left. `_already_read` (`:125-136`) is task-wide, so a rerun reads nothing twice.
- **No added try:** a document whose early read failed must not be tried again by the `first_read` step of the same walk (contract § Other constraints). The ingest summary lists the failed ids, and the step reads them from the walk's ingest completion event, as `_summary_entrants` reads the suggest summary (`option_search.py:499-515`).
- **Failure:** a reader error never fails the fetch stage. `stop()` runs on every exit path, as the embedder's does (`:1700-1703`).

### Decision 3 — D2: the path, then the fix

**What the code shows.** Analysts and the page writer both receive `baseline_full_text(conn, task_id, cited=False)` (`assess/analysts.py:168`, `assess/page.py:194`). With `cited=False` the section text is the stored `block.content` (`baseline/short_form.py:236-243`). After it come the Drivers and Measures blocks (`_ledger_blocks`, `:158-207`), which are sent whatever the flag says. These hold model-written free text: `baseline_driver.evidence` and `size`, and `baseline_measure.what_it_does` and `events`. Tools see only `held` (`reads/tools.py:126-131`), and `_Writer.resolve` rejects a handle outside `held` (`reads/write.py:446-468`).

**The research gives the size.** `research/analyst-reading.md` § 5: the baseline text in the brief holds about nine document handles; the `impact` paper cites 1.23 baseline documents on average and opened none of them.

**Candidate paths, most likely first.**

| # | Path | Check (Phase 0, `builder`) |
|---|---|---|
| a | A handle written into driver or measure free text, sent in the Drivers and Measures blocks | Regex `D[0-9A-F]{8}` over `baseline_driver.evidence`, `.size`, `baseline_measure.what_it_does`, `.events` of the two staging tasks |
| b | A handle left in stored `block.content` | The same regex over the baseline's blocks |
| c | A paper reused from an earlier generation with another scope (`assess/analysts.py:16-17`, `stored.papers`) | Compare each failing citation's document with the scopes of `option_scopes` for that option |

**The fix follows the cause.**
- If (a) or (b): the baseline text given with `cited=False` carries no handle. One filter in `baseline/short_form.py` removes handle tokens from the text on the `cited=False` path only. This completes the stated intent of that flag ("for a writer that may cite only its own documents"). With V1, the baseline documents that bear on the option are held and reachable through the catalogue, so nothing is lost.
- If (c): `stored_for_option` reuses a paper only when its cited documents are all in the current `held`.
- The allowed set does not grow. `held` stays the only set a page may cite. The basis counts need one new count, "held from the baseline", which V1 supplies (Decision 4).
- If the check finds none of the three paths, D2 stops and reports. No fix is built on a guess.

### Decision 4 — V1 and V2

**V1, which documents.** The baseline's relevant documents are `chosen_documents(conn, task_id=..., scope_id=<baseline scope>, limit=BASELINE_READ_LIMIT)` (`reads/first_read.py:81-122`). The baseline scope is the scope of the walk that `stored_baseline` names (`baseline/short_form.py:44-78`). Reused; no new query shape.

**V1, how they become held.** `option_screen_scope` (`assess/screen.py:226-389`) adds those ids to `found` after `scope_documents`. From there the built path applies: batches of 25, a stage-1 screening row on the option's scope for each decision, and an entry in `basis.documents` with one new key that marks the document as carried from the baseline. `held_documents` (`assess/inputs.py:206-219`) reads the option scope's screen rows, so a kept document is held with no further change. `_already_read` is task-wide, so no first read is repeated.

**V1, the fetch.** `_eligible_rows` (`ingest_full_text.py:1289-1310`) takes every stage-1 relevant row of the scope, and `_run_stage` queues each one that is not `ingested` (`:1764-1775`). A carried document whose baseline fetch failed would be queued again. F4 stops this for failures that will not pass. A carried document with a passing failure gets one more fetch. The ingest step reads no directive today, so a skip list would be new structure. The plan accepts the one extra fetch and counts it in A8. F4 must therefore land before V1.

**V1, the count of extra calls.** The baseline holds about 420 to 540 relevant documents in the staging tasks (`research/waste-audit.md` § 6: 419 first reads; `research/latency-neutral.md` § 1: 471 to 543). At 25 a batch that is 17 to 22 calls for each option, 85 to 110 for a five-option task, on the fast tier. Today an option screen makes about 12 calls. A decision stored by an earlier generation is reused (`screen.py:268-272`), so a rerun adds none.

**V2, the value.** `OPTION_DOCUMENT_LIMIT` has two uses: the read limit (`assess/first_read.py:88`, `assess/inputs.py:219`) and the per-source search cap (`runtime/scoping_plan.py:1495`). The search cap belongs to the synthesis refinement task and must not move. So the constant is split: the search cap keeps 150 under its own name, and the read limit goes to **300**. Evidence: option scopes held 165 to 205 screened-in documents (`research/waste-audit.md` finding 6), about 180 in the contract, and V1 adds carried documents on top. 300 is above the largest observed count plus half again, so it rarely cuts, as the baseline's 1,000 rarely cuts. The ordering rule (policy documents first) stays, so a cut still drops research papers last-in.

### Decision 5 — U3: a new field is needed

The status word feeds the task list (`frontend/src/views/TaskListRow.tsx`), the run trace, the status bar and the browser title (`frontend/src/ui/brand/taskStatus.ts:1-10`). The task list has only `TaskOut`.

| Condition of U3 | Field the client has | Enough? |
|---|---|---|
| Options scoping task | `TaskOut.capability` | Yes |
| Longlist walk ended | `TaskOut.has_longlist`, `latest_run.status`, `active_run == null` | Partly: `LatestRun` carries no purpose (`api/contract/tasks.py:183-211`), so the client cannot tell a finished longlist walk from a finished assessment walk |
| Shortlist holds a place | Only in the longlist read (`longlist.options[].shortlist`) | No, not in the task list |
| No assessment started | Only in the option summaries and the runs list | No, not in the task list |

**Recommendation: the fallback field.** One boolean on `TaskOut` (for example `awaiting_shortlist_review`), computed in the builder at `api/routers/common.py:855-865` beside `has_longlist`. It is true when the task is an Options scoping task, has a longlist, has no active walk, its latest parentless walk ended `succeeded` or `degraded`, at least one option holds a place (`shortlist_state` in `proposed`, `added_by_you`), and the task has no `option_assessment` row. It adds one statement, and only for a scoping task with a longlist and no active walk, so listings stay bounded. The client then maps it to today's paused wording and the paused tone in `taskStatusWord` and `taskStatusTone`. The gate row of the contract already approves this field as the fallback.

### Decision 6 — U4: the `assess` verb and the guidance

**(b) The verb.**
- Sort: `LonglistVerbWire.kind` (`runtime/longlist_verbs_prompt.py:31-45`) gains `assess`. This is prompt text (a pydantic description is prompt text, see `docs/knowledge/pydantic-docstrings-in-tool-schemas-are-prompt-text.md`): `lead`.
- State: `Verb` and `_KINDS` (`api/longlist_turns.py:80-82`) gain the value. `PendingAction` (`:246-285`) already allows a null `option_id`; its validator must accept `assess` with none. `_propose` (`:627-695`) stores the pending action and returns the proposal with the confirm part (`_confirm_part`, `:351-366`). `_apply` (`:714-794`) gains one branch.
- Admission: the branch calls `open_assessment_walk` (`api/assessment_start.py:317-405`), the function the button's route calls (`api/routers/longlist.py:352-380`). It needs the walk executor and the owner's run cap. Both exist in the chat route's scope (`api/routers/task_agent.py:1170-1172`, `_task_owner_run_limit`) and must be passed into `dispatch_longlist_turn` (`:1189-1201`).
- A refusal (`AssessmentRefused`: `run_active`, `too_many_options`, `nothing_to_assess`, `capacity`, `user_capacity`) becomes a reply, and the pending action stays, as `_apply_add` does for `LonglistRefused` (`:848-853`).
- Retry safety: the walk opens first, then the turn commits with no pending action. A retried turn that finds the walk running gets `run_active` from the admission and starts nothing twice.
- Contract shape: `TurnActionOut.verb` gains the value; `make openapi-sync`.
- `OTHER_REPLY` (`:94-98`) says assessing is done elsewhere. The lead rewrites it.

**(a) The guidance.** No server path writes a chat message without a user turn: a transcript row is opened by a turn (`api/transcript_rows.py:22`). The existing end-of-walk message path is in the client: the run trace's top line for a finished walk (`frontend/src/views/workspace/runProgress.ts:462`, `READY_WORDS` in `taskStatus.ts`). The guidance is one more line there, shown for a finished longlist or shortlist walk while the U3 field is true. The lead writes the words in `frontend/src/ui/brand/`. No new event, no new server message.

### Decision 7 — S1 and S2

**S2: the fault is in the server's add path, not in the client.** `add_option` (`api/longlist_actions.py:580-600`) inserts the option with `origin="added_by_you"` and no `shortlist_state`. The option search then runs, and while it runs `admit_longlist_action` refuses a shortlist action with `run_active`. So the user's new option holds no place until the search ends and the user shortlists it by hand. The client is correct: `useAddOption` invalidates the longlist, the options and the task (`frontend/src/api/mutations.ts:459-463`, `:514`), and `ShortlistView` derives the places from `longlist.options` (`frontend/src/views/longlist/ShortlistView.tsx:119-122`). The contract's statement that the server already does this refers to `shortlist_option` (`:316-353`), which is another action.
**Fix:** `add_option` writes `shortlist_state="added_by_you"` in the same insert. It removes no pick. Phase 0 confirms the fault with a failing route test before the fix.

**S1: where.** In `shortlist_scope` (`options_scoping/shortlist/shortlist.py:252-470`), before `kept_rows` is computed (`:306-308`). Not in the prompt alone: the prompt already receives the kept block, and 6 of 6 named options lost because nothing wrote the state. Rule: an option with `origin = 'added_by_you'` and `state = 'included'` and no `shortlist_state` gets the place, unless the History shows that the user took it off (`OPTION_UNSHORTLISTED` event for that option). This respects a user's removal on a rebuild, and it needs no schema change.

| Edge case | Handling |
|---|---|
| `constrain` excluded the named option | No place (`state != included`). It is already in `excluded_rows` with its reason (`:312-315`); the card shows the reason today |
| Clustering merged it into another option | Follow `merged_into_option_id` to the option that holds it and give that option the place. `rows` excludes merged rows (`:300-301`), so this needs its own small read |
| Its search failed | The option row exists and is included, so it holds the place. `kept_ids` leaves it out of the model's cards when it has no card (`:340-342`); the stored place stands |
| More than five named | `to_fill = max(0, PLACES_TARGET - len(kept_rows))` is already 0 (`:324`) |
| Counting rule | `:324` already counts every `added_by_you` row towards five; `suggest` at `:320-321` counts both kinds. No change, one test |

The shortlist prompt gets one rule that the kept places are fixed and are not re-argued (`lead`).

### Decision 8 — C1, C5 and the stagger

**Where the breakpoint goes.**
- `build_analyst_messages` (`reads/analyst_prompt.py:128-140`) takes one string today. It changes to take the shared part and the paper's own part, and sends the user message as two text content parts, the first with `prompt_cache_breakpoint`. This is the shape `build_section_prefix` already sends (`evidence_search/synthesis/section_prompt.py:1373-1388`), and the request translation keeps the key (`core/openai_client.py:666-670`). Cache mode stays `auto` for both analyst steps (`cache_modes.py`).
- `build_option_analyst_brief` (`assess/analyst_prompt.py:266-321`) returns the two parts. The template (`:235-264`) is reordered so that everything the papers of one option share comes first and `YOUR QUESTION` comes last. The guidance block is the same for every paper, so it is shared.
- The last two papers also share the four first papers' text. Their request therefore has the first shared part, then the colleagues' papers, then the question. A3 must show whether two breakpoints in one message work. If not, the last two papers keep one breakpoint after the colleagues' papers.
- `build_baseline_analyst_brief` (`baseline/analyst_prompt.py:169-246`) follows the same shape. Its saving is small (0.07 USD, `research/analyst-loop-cost.md` S5), because the baseline wires differ by kind and `brief_ledger(entries, kind)` may differ by kind. A3 decides whether it lands.
- C1(b), the four single-call steps: today each is `breakpoint` mode, which marks the system message (`with_system_breakpoint`, `openai_client.py:277-313`) and reads it across tasks. Moving the baseline block first needs a second breakpoint on a user content part and the `auto` or a mixed mode. New code in `core/` is one helper beside `with_system_breakpoint`. Each step lands only if A3 result (4) shows a net saving against today's cross-task system cache.

**The response format is inside the cached start** (`research/cache-probe.md`, call H3). So papers share only within one response format: `status`, `views`, `takes` today; `here` and `impact` join them after C2; `happened` shares with none.

**The stagger, with no wall-clock sleep.** The repo rule (`docs/knowledge/result-caps-need-distribution-rule.md`) forbids a time budget inside a fan-out, because it silently drops a tail. A fixed sleep is not that, but an event is better and is exact. `run_analyst` (`reads/analyst.py:119-202`) gains one optional callback that fires when the first model turn returns, in a `finally`, so a failed leader never blocks the others. In `run_side_by_side` (`assess/analysts.py:200-212`) the first paper of each format group starts at once; the others of that group wait on the leader's event and then start. `happened` starts at once. Nothing is dropped and no clock decides. The first analyst turn takes 1.2 to 2 seconds (`research/cache-probe.md`), so the cost in time is a few seconds for each wave, less than the contract's +0.5 minute. The baseline analysts (`baseline/analysts.py:563-570`) use the same gate if A3 lets C1 land there.

**C5, the core notes.** The option map (`option_assessment.map`) lists core documents. The notes text for each is built by the function that already builds a `document_notes` result (`reads/tools.py:249-263`), so the analyst sees the same text it would have fetched. The block goes at the end of the shared part, before the breakpoint. It is capped by the map's own core list (11 to 18 documents, about 36,000 tokens, `research/analyst-reading.md` § 10). No new note format.

### Decision 9 — K1: the smallest change

Longlist walks, option searches and assessment walks already run under `unattended_plan` (`option_search.py:310-338`; callers in `runtime/assessment.py:146`, `api/routers/runs.py:224`, `:349`). The baseline walk runs attended, and its lattice holds only the baseline gate (`capability_registry.py:208`). So the floor triggers that paused staging tasks came from the non-lattice branch of `_evaluate_boundary` (`runner.py:2513-2529`), where `screen_abstract`, `classify` and `appraise` carry floor classes (`steering_triggers.py:582-589`).

**Change:** at `runner.py:2527`, the "fired, no pause" return also applies when `state.capability` is Options scoping. The caller then appends `_trigger_fired_flag` (`:2192-2195`, `:5104-5117`), which is the path unattended walks use. The baseline gate is a lattice point with policy `always` and is not touched.

**One more pause path must be closed.** A watch triage can promote a non-pausing attended boundary to a pause (`promoted_escalation`, `runner.py:2188-2190` and `:2392`). With a fired trigger the watch triages the boundary. SC3 says an Options scoping walk "raises none of Evidence search's check-ins", so both sites must also exclude Options scoping. The promotion is still recorded.

**Not changed:** `frequent` mode adds a generic pause at every non-lattice boundary (`runner.py:2530-2531`). The scoping default is `moderate` (`scoping_plan.py:700`). Whether a scoping plan can be `frequent` in the product is not resolved here (§ Risks).

### Decision 10 — L3: the new range

`RETRY_DELAY_RANGE_S = (5, 15)` in place of `(30, 60)` (`ops/ingest_worker.py:96`).

- The wait is set by `_delay_redelivery` (`:168-188`) with `ChangeMessageVisibility`, after the first try has ended and just before the handler returns. So the message cannot arrive while its first try still runs, whatever the value above zero.
- The queue is not changed: visibility timeout 210 s, function timeout 180 s, `max_receive_count` 2, concurrency 20 (`infra/infra/components/ingest_worker.py:44-53`, `:103-105`, `:160`, `:178-180`). The second try is a new function run with its own 180 s. The number of tries stays two.
- If the call fails, the message comes back after 210 s, as today (`:187-188`).
- A throttling host still gets 5 to 15 seconds. `research/findings.md` § Fetch failures: refusals are fixed rules of the site and return in 0.05 s; only one publisher limits by rate.
- Expected gain: the last document of a fetch stage is a second try in 50 of 59 stages, a median 55 s after the first start (`research/latency-neutral.md` § 2).
- The comment above the constant is rewritten to state the new reason. `round(random.uniform(...))` keeps the value an integer above zero.

### Decision 11 — M1: the files and the probe

**Files to change (group 1, one commit).**

| File | Change |
|---|---|
| `backend/src/policy_atlas/model_routes.toml:200`, `:229`, `:287` | Strong-tier id on all three routes |
| `backend/src/policy_atlas/theory_of_change/cost.py:25-31` | Price row for the new id; keep the old row for stored runs |
| `scripts/cost_per_run.py:72-84` | Price row; `PRICES_READ_ON` |
| `scripts/evals/theory_of_change/gt_eval.py:61` | `REVIEW_MODEL` |
| `backend/tests/core/test_model_routes.py` (`:134`, `:139`, `:293`) | Pins |
| `backend/tests/core/data/request_capture_responses.json` | Fixture |
| `backend/tests/scripts/data/cost_per_run_fixture.json` | Fixture |
| `backend/tests/scripts/test_cost_per_run.py` | **Not in the contract's list.** It names the old id |
| `docs/adr/0042-...md` | The amendment line (design phase) |

Not changed: `docs/knowledge/reasoning-effort-omitted-is-medium-gpt6-shapes.md` (the lead checks at step 8 whether its claim is tied to the version); `docs/specs/log.md` (history); `frontend/src/views/toc/fixture.ts:240` names Terra, not Sol. `infra/` names no model id.

**The price** of GPT-6.2 Sol is not in the repo. The lead reads it from the provider's price list at build time and records the date. If it differs from 6.1, A7's cost table states the strong-tier part apart.

**The probe (`builder`, before the commit).** One script, in the scratch folder, on route `bedrock`, with the product's own request builders. For each strong-tier step of `model_routes.toml` (`longlist_discover`, `longlist_shortlist`, `baseline_write`, `scoping_report`, `toc_draft`, `toc_merge`, `toc_choose`, `toc_report`, `toc_review`, `toc_import`, `toc_verdict`) the script first prints the features the step's request uses, read from the code: response format, effort (`low` and `medium` are the two in use), `stream`, `first_content_s`, cache mode, tools, image input. It then sends one small call for each distinct feature set:

| Call | Feature | Pass |
|---|---|---|
| 1 | Structured output, effort `low` | Parses into the wire |
| 2 | Structured output, effort `medium` | Parses |
| 3 | Streamed structured output | Pieces arrive; the final parse holds |
| 4 | Explicit cache body (`prompt_cache_options: explicit`, system breakpoint), sent twice | The second call reads cached tokens |
| 5 | Tools, only if the feature list shows a strong-tier step sends them | A tool call comes back |
| 6 | Image input (`toc_import` is a vision call, `model_routes.toml:187`) | Parses. **Not in the contract's probe list; the product uses it** |

Cost: under 1 USD. A failed call for a feature the product uses stops M1 (contract § Stop conditions).

---

## 2. Changes to the contract that this plan asks for

The owner decides each before the build opens. None is applied by this plan.

| # | Finding | Evidence | Ask |
|---|---|---|---|
| P-1 | L2 condition 3 does not hold as the gate row is worded | Decision 1 | Amend the Public interface row for L2 to name two more changes (the longlist walk has no `acquire` stage of its own; the pre-pass steps carry their own step names in the raw event), **or** drop L2 and put SC4 back |
| P-2 | S2's fault is in the server's add path | Decision 7; `api/longlist_actions.py:580-600` | Note only. The file is in scope. The frontend part of S2 becomes a test, not a fix |
| P-3 | U3 needs the fallback field | Decision 5 | Note only. The gate row already approves it |
| P-4 | Files outside the Scope "In" list that an item must touch | `api/routers/task_agent.py` (U4: pass the executor and cap); `api/routers/common.py` and `api/contract/tasks.py` (U3 field); `api/contract/` turn action (U4); `runtime/harness.py` and `runtime/task_plan.py` (L1, L2); `core/events.py` (one log line for the append-retry count that A7 must record); `backend/tests/scripts/test_cost_per_run.py` (M1) | Add them to Scope "In" |
| P-5 | The M1 probe must cover image input | `toc_import`, `model_routes.toml:187` | Add to the probe list |
| P-6 | V2 must split one constant | `runtime/scoping_plan.py:1495` uses the read limit as the search cap | Note only: the search cap stays 150 |
| P-7 | K1 must also stop the watch's promoted pause for scoping walks | Decision 9 | Confirm it is inside SC3 ("none of Evidence search's check-ins") |
| P-8 | V1 can cause one more fetch of a carried document whose first fetch failed for a passing reason | Decision 4 | Superseded by P-9 |
| P-9 | V1 carries only baseline documents whose full text the task holds; a failed carried screen batch is dropped | § 0, R-4 | Amend V1 in the contract |
| P-10 | C1(b) is not built | § 0, R-7 | Move C1(b) to "found, not taken"; the cost estimate rises by up to 0.31 USD |
| P-11 | Two local reference runs at build open, about 30 USD | § 0, R-1 | Approve the spend; it replaces any copy of staging data |
| P-12 | P-1 to P-7 | Owner rulings of 9 December: P-1, P-7 and P-8 approved; P-2 to P-6 are notes | Recorded in the contract (O15) |

---

## 3. Facts to prove at build open (Phase 0)

| Id | Fact | How | Executor | Gates |
|---|---|---|---|---|
| X1 | `make verify` is green on the branch | Run it | `lead inline` | Everything |
| X2 | **A3**, the cache check, four results for each call name | Probe script; see Phase 0 | `builder`; `lead` adjudicates | C1, C2, C5; SC7b |
| X3 | L2 condition 4: appends are not lost with one more child and a working parent | A stub longlist walk in a scratch test: 16 children that each append a dozen events, and a parent that appends from four component runs. Count the retries of `events.append`. Pass: no `IntegrityError` escapes in 20 runs, and the largest retry count is at most 16 of 32 | `builder` | L2 |
| X4 | L2 conditions 1, 2, 3, 5 on paper | Decision 1 is the paper check. The lead confirms each line reference still holds and records the owner's answer to P-1 | `lead` | L2 |
| X5 | The D2 path | The three checks of Decision 3, on the stored rows of the two staging tasks | `builder`; `lead` adjudicates | D2 |
| X6 | S2 fault reproduced | A route test: add an option at the review; the longlist read shows it with no place | `deep-reasoner` | S2 |
| X7 | The Sol probe | Decision 11 | `builder`; `lead` adjudicates | M1 |
| X8 | `deferred.md:377-381` is stale | Read `extract.py:1355-1397` and its test for `extract.memo_conflict_reused`. If the test exists, the entry is deleted at step 8 | `lead` | Close-out |
| X9 | Where the replays read stored rows from | See § Risks, item 1 | `lead` | A4, A4b, A5, T1, T2 |

Results go into `verification.md`.

---

## 4. Phases

Order: prove the risky things first (Phase 0), land the cheap independent items next (Phases 1 to 4, in parallel lanes), then the model commit (Phase 5), then the prompt group (Phases 6 and 7), then structure (Phases 8 to 13). Commits are tagged with their contract group in the message body, so a group can be reverted alone. The order of commits in history does not have to follow the group numbers.

### Phase map

| Phase | Lands | Group | Executor | Can run beside | Gate |
|---|---|---|---|---|---|
| 0 | X1 to X9 | — | `lead`, `builder` | — | Full `make verify` |
| 1 | R1 | 2 | `fast-worker` | Nothing (touches 21 importers) | `verify-fast` |
| 2A | D1, D4, D6, D7 | 2 | `lead` then `deep-reasoner` | 2B, 2C, 2D, 2E | `verify-fast`, `prompt-guard` |
| 2B | L3, L5, L9, F2 to F6 | 2 | `deep-reasoner` | 2A, 2C, 2D, 2E | **Full `make verify`** |
| 2C | L4, L6, L8 (pool, places), S1, S2, D8 (backend), D9 | 2 | `lead` (S1 prompt, D8 words) then `deep-reasoner` | 2A, 2B, 2D, 2E | `verify-fast`, `prompt-guard`, `openapi-sync`, `drift-check` |
| 2D | K1, L7, L8 (tool lock) | 2 | `deep-reasoner` | 2A, 2B, 2C, 2E | `verify-fast` |
| 2E | U1, U2, D8 (view), S2 (view test) | 2 | `frontend-designer` | 2A to 2D, after 2C's `openapi-sync` for D8 | `frontend-verify-fast` |
| 3 | Group 2 joined | 2 | `lead` | — | `verify-fast`, `drift-check` |
| 4 | T1, T2 harness and pairs to the owner (A6) | — | `builder`; `lead` sets the marks sheet | 5, 6 | None (scratch only) |
| 5 | M1 | 1 | `lead inline`, `fast-worker` for pins | 4, 6 | `verify-fast` |
| 6 | C3, C4, C2 | 3 | `lead` then `deep-reasoner` | 4, 5 | `verify-fast`, `prompt-guard` |
| 7 | C1, C5, then A4 | 3 | `lead` then `deep-reasoner`; `builder` for A4 | 8 | `verify-fast`, `prompt-guard` |
| 8 | L1 | 4 | `lead` (seam) then `deep-reasoner` | 7, 11 | **Full `make verify`** |
| 9 | L2 (conditional) | 4 | `lead` (seam) then `deep-reasoner` | 10, 11 only if file sets stay apart | **Full `make verify`** |
| 10 | F1, V1, V2, D2 | 4 | `deep-reasoner` | 11 | **Full `make verify`** |
| 11 | D3 with A4b, D5 with A5 | 4 | `lead` then `deep-reasoner`; `builder` for replays | 8, 10 | `verify-fast`, `prompt-guard` |
| 12 | U3, U4 | 4 | `lead` (verb prompt, copy) then `deep-reasoner`, `frontend-designer` | 10, 11 | `verify-fast`, `frontend-verify-fast`, `prompt-guard`, `openapi-sync`, `drift-check` |
| 13 | T1a or T2a, if accepted | 4 | `lead` then `deep-reasoner` | — | `verify-fast`, `prompt-guard` |
| 14 | Quota-gated values set; simplify; step-6 exit | — | `lead` | — | **Full `make verify`**, `prompt-guard`, `drift-check` |

### File ownership for parallel lanes

A file has one owner at a time. A later phase that needs the same file starts after the earlier one is committed.

| File | First owner | Later owner (in order) |
|---|---|---|
| `options_scoping/reads/write.py` | 2A (D1) | 11 (D5) |
| `options_scoping/assess/page.py`, `report.py` | 2A (D6) | 13 (T2a) |
| `assess/page_prompt.py` | 2A (D7) | 7 (C1b) |
| `assess/placement_prompt.py` | 2A (D4) | — |
| `evidence_search/sourcing/search_live.py` | 2B (L9, F6) | 10 (F1) |
| `evidence_search/sourcing/fetch_live.py` | 2B (F2) | 10 (F1) |
| `evidence_search/sourcing/ingest_full_text.py` | 2B (F3, F4, F5) | 8 (L1) |
| `evidence_search/sourcing/search_loop.py` | 2B (L5) | 9 (L2, query lines) |
| `ops/ingest_worker.py` | 2B (L3, F3) | — |
| `options_scoping/shortlist/*`, `api/longlist_actions.py`, `api/read_models/card_text.py`, `constrain/constrain.py`, `assess/preferences.py`, `longlist/longlist.py`, `extract/extract.py`, `option_profile/option_profile.py` | 2C | 7 (C1b: profile and constrain prompt modules only) |
| `runtime/runner.py`, `runtime/steering_triggers.py` | 2D (K1) | 9 (L2) |
| `assess/screen.py`, `assess/claims.py`, `reads/limits.py` | 2D (L7) | 10 (V1) |
| `baseline/analysts.py` | 2D (L8 lock) | 6 (C3 line), 7 (C1) |
| `reads/analyst_prompt.py`, `assess/analyst_prompt.py`, `reads/reads_backend.py`, `reads/tools.py` | 6 | 7 |
| `reads/first_read_prompt.py` | 6 (C3) | 11 (D3) |
| `reads/first_read.py` | 8 (L1) | 11 (D3) |
| `runtime/scoping_plan.py` | 9 (L2) | 10 (V2 split) — or 10 first if L2 is dropped |
| `api/longlist_turns.py`, `runtime/longlist_verbs_prompt.py`, `api/routers/task_agent.py`, `api/routers/common.py`, `api/contract/*` | 12 | — |
| `frontend/src/**` | 2E | 12 |
| `scripts/prompt_hashes.json` | The lead only, at each prompt phase's end | — |

`scripts/prompt_hashes.json` is one file for every prompt. Parallel lanes do not re-pin. Each lane reports its prompt diffs, and the lead re-pins once when it joins the lanes.

---

### Phase 0 — Build-open baseline and proofs

**Lands:** nothing in the product. Results X1 to X9.

**A3, the cache check (`builder`; the lead reads the results).** Extend the probe of `research/cache-probe.md` (same builders, same material, a fresh random first line in the system prompt for each block, first-time successes only). Record for each call name:

1. A two-turn analyst request with the breakpoint in place: does turn two read turn one's whole request?
2. A sibling started when the leader's first turn has returned: does it read the shared start? Then the shortest gap that works (0 s, 0.25 s, 1 s after the leader's response).
3. Does a different response format, a different tool list, or a different system prompt break the read? Does a second breakpoint in one message work (Decision 8)? Does the cache entry live for four minutes (the gap between the two analyst waves)?
4. For each C1(b) step (`option_search_plan`, `page_write`, `option_profile_line`, `longlist_constrain`): the token cost of today's request (system prompt read across tasks) against the reordered request, for the real number of calls in one task.

Expected cost: about 25 to 35 calls, under 2 USD. The stored first-turn brief of one option of the childhood obesity reference task is the material, as before.

**Stops:** A3 result 1 or 2 fails for the analyst step → C1(a), C2's saving and C5 stop; Phase 7 is dropped; Phase 6 keeps C3 and C4 and drops C2; SC7 is put back. A3 result 4 shows no net saving for a C1(b) step → that step stays as today. A3 result 3 shows that calls of different steps cannot share → SC7b is applied. X3 fails or P-1 is refused → L2 stops; Phase 9 is dropped; SC4 is put back; `deferred.md` gets the entry. X5 finds no path → D2 stops. X7 fails → M1 stops; Phase 5 is dropped.

**Done-check:** `make verify` exit 0; `verification.md` holds a table for each of X2 to X9.

### Phase 1 — R1, the rename — `fast-worker`

**Steps:** `git mv options_scoping/baseline/short_form.py options_scoping/baseline/text.py`; the same for `backend/tests/options_scoping/test_baseline_short_form.py`; update the 21 importers and any dotted path in tests, docs under `docs/specs/` that name the module path, and `scripts/prompt_hashes.json` if the guard keys on the module path (see `docs/knowledge/prompt-hash-guard-hashes-whole-module.md`). Function names (`baseline_short_form`, `baseline_full_text`) do not change. Merged task docs and ADRs are not rewritten.

**New code:** none.
**Test:** no new test; the existing suite is the test.
**Done-check:** `grep -rn "baseline.short_form\|baseline/short_form" backend/ scripts/ frontend/ docs/specs` returns nothing; `make verify-fast` green.
**Stops:** none.

### Phase 2A — Writers and checks: D1, D4, D6, D7

| Id | Steps | Reuses | Test (file) | Executor |
|---|---|---|---|---|
| D1 | `numbers_in` and its regexes (`reads/write.py:124-141`): a year, an age band and a clock time are not figures. The lead fixes the rule as a table of cases first (from the false-alarm classes in `research/waste-audit.md` finding 5 and its "floor" note) | `_YEAR_GROUP`, `_YEAR_RANGE` already exclude labels; extend that mechanism. No new module | One table-driven test on `numbers_in` and one on `check_citations` at the stored flag: a sentence with a year only raises no `numbers` flag (`backend/tests/options_scoping/test_reads.py`) | `lead` (rule), `deep-reasoner` |
| D4 | The placement prompt asks for the document's own words, and keeps the support words that `docs/knowledge/placement-needs-the-step-source-to-happen.md` fixes | — | Prompt test: the built message holds the support vocabulary and names the document text as the quote source (`test_option_assessment.py`) | `lead` |
| D6 | The page and report writers receive the sentences that the judge flagged in the texts they read, as a block they must not restate. Read the flags from the stored annotations of the earlier outputs | The flag store of `write_sections`; `fence` from the baseline text module | A stored flagged sentence appears in the later writer's messages inside the do-not-restate block (`test_option_page.py`, `test_scoping_report.py`) | `lead` (prompt), `deep-reasoner` |
| D7 | One sentence of guidance in the page, report and baseline writer prompts | — | One test for each of the three built system prompts: the guidance is present. No guard code | `lead` |

**Gate:** `make verify-fast`; `make prompt-guard` after the lead's re-pin.
**Stops:** none of the contract's stop conditions applies. D6 stops if the flagged sentences of an earlier output cannot be read without a new table; it then goes to `deferred.md`.

### Phase 2B — Fetch and search: L3, L5, L9, F2 to F6 — `deep-reasoner`

| Id | Steps | Reuses | Test (file) |
|---|---|---|---|
| L3 | Decision 10 | — | The delay passed to `change_message_visibility` is inside the new range and above zero (`backend/tests/ops/test_ingest_worker.py`) |
| L9 | One structlog line in `_request_json` (`search_live.py:262`): host, milliseconds, status, pacing wait. No params, no URL query, no key | `_host_from_url` | A captured log for one request holds the four fields and no query text or key (`backend/tests/evidence_search/sourcing/`, the live-search test file) |
| L5 | The Overton loop (`search_loop.py:2022-2035`) sends its texts through `execute_batch` (`:1565-1590`) in place of serial `execute`. `last_pages` and `last_post_filter_excluded` are per-instance fields and not thread-safe (`:1472-1527`): return them with each call's result. The pacer keeps 1.2 s. The recorded order of calls stays the plan's order | `execute_batch` | With a fake backend that blocks, two Overton requests are in flight together and the recorded order equals the input order |
| F6 | The semantic interval (`OPENALEX_SEMANTIC_MIN_INTERVAL_S`, `search_live.py:60`, `:416-420`) is kept by one process-wide limiter, not by each backend bundle | The pacing lock of `_TransportMixin`; a module-level instance of the same pacer | Two backend instances share the wait: the second semantic call waits for the first's interval |
| F2 | Europe PMC is tried once more after a timeout (`fetch_live.py:931-992`). Only a timeout, only once. State the time budget of one fetch run: 180 s function timeout less the 10 s reserve, shared with F1 | The existing fetch attempt function | A fake transport that times out once then answers gives the document; two timeouts give the failure |
| F3 | A refusal logs HTTP status, final host and response header **names** (`ingest_full_text.py` refusal path; `ops/ingest_worker.py` `ingest_worker.done`). Never a header value | — | The log line holds the three fields; a `Set-Cookie` value in the response is absent from the line |
| F4 | `_run_stage` (`ingest_full_text.py:1764-1775`) does not queue a row whose stored reason is lasting: the host refused every address, or the file does not exist. The lead fixes the list of lasting reasons from the reason codes in the code before the brief. The row is counted in a new summary count, so the invariant at `:1657` still holds | The stored `full_text_error` reason | A rerun over a row with a lasting reason sends no message for it and counts it; a row with a passing reason is sent |
| F5 | The JavaScript stub page is labelled a refusal (`ingest_full_text.py:1161-1168`), not empty | The reason codes | A body that is the stub gives the refusal reason |

**Gate:** **full `make verify`** (ingest-adjacent: the table-count and metadata assertions in `test_ingest_full_text.py` are outside `test-fast`).
**Stops:** L5 stops if `execute_batch` cannot carry the per-call page counts without a change to the Evidence search call record. F4 stops if "refused every address" cannot be read from stored fields without a column.

### Phase 2C — Longlist, shortlist, card: L4, L6, L8, S1, S2, D8, D9

| Id | Steps | Reuses | Test | Executor |
|---|---|---|---|---|
| L4 | `MAX_CONCURRENT_BATCHES = 12` (`longlist/longlist.py:175`). `theme/theme.py:49` imports it, so theme assignment widens too: stated, accepted (one call) | — | None (A2) | `lead inline` |
| L6 | The extract width becomes a parameter of the intervention-profile path with default `MAX_CONCURRENT_EXTRACT` (`extract.py:158`, pools at `:909`, `:1214`). The scoping wiring in `runtime/harness.py` passes 16. Evidence search passes nothing | — | None for the value. One test that an Evidence search extract still builds its pool at 8 | `deep-reasoner` |
| L8 | `OPTION_PROFILE_MAX_CONCURRENT` holds the first wave (`option_profile.py:1037`); place sentences get their own width of 24 (`:1418`) | — | None (A2) | `lead inline` |
| S1 | Decision 7; the prompt rule | `_clear_lost_picks` shape for the write; History events | Stored row: a planning-named option holds `added_by_you` after `shortlist_scope`; one test for each edge case of the table; one test of the counting rule (`test_shortlist.py`) | `lead` (prompt), `deep-reasoner` |
| S2 | Decision 7 | — | Route: after an add, the longlist read shows the option with an `added_by_you` place and every earlier pick still placed (`backend/tests/api/test_longlist_routes.py`) | `deep-reasoner` |
| D8 | The option card read model carries status, home government and "would be new" from the stored `option.status`, `status_also_in`, `would_be_new`. `RUNG_WORDS["described"]` (`card_text.py:84`) gets words that match the level. `make openapi-sync` | `OptionSummaryOut` already carries status fields for lists; reuse the same source | Read model test: the three fields are on the card; the level's words (`test_card_text.py`) | `lead` (words), `deep-reasoner` |
| D9 | `_constraint_lists` (`constrain/constrain.py:275-285`) is used by two steps. Split the filter: `constrain` still drops the default preference; `option_preferences` (`assess/preferences.py:85`) receives it. `constrain` receives the plan's assumptions | — | `option_preferences` builds a call for a plan with only the default preference; `constrain`'s messages hold the assumptions and not the default preference (`test_constrain.py`, `test_option_assessment.py`) | `deep-reasoner` |

**Gate:** `make verify-fast`, `make prompt-guard`, `make openapi-sync`, `make drift-check`.
**Quota rule:** L4, L6 and L8 values are one commit of their own ("widths"), so Phase 14 can set them back.

### Phase 2D — Runtime: K1, L7, L8 lock — `deep-reasoner`

| Id | Steps | Test |
|---|---|---|
| K1 | Decision 9: three edits in `runtime/runner.py` | A baseline walk in `moderate` mode whose appraise boundary fires the collapse trigger does not pause, ends its step, and the walk's collation holds a `triggers_fired` flag; the baseline gate still pauses (`backend/tests/runtime/test_steering_triggers.py` or `test_steering.py`). One Evidence search test asserts its pause is unchanged |
| L7 | `_screen_batch` (`assess/screen.py:175`) and the placement call (`assess/claims.py:445`) drop `with READ_SLOTS`. Each keeps its own pool cap (`screen.py:306`, `claims.py:462`). Fix the module docstrings | With `READ_SLOTS` fully held by a test, an option screen call still runs |
| L8 | `baseline/analysts.py:548`: pass `lock=None` to `run_analyst` when the tools hold a connection factory. The store still takes the lock (`:551`) | With a connection factory, two tool calls of two analysts overlap (a blocking fake) |

**Gate:** `make verify-fast`. L7 is quota-gated: its own commit.
**Stops:** K1 stops if the flag does not reach the place where unattended walks show it today (rubric 19).

### Phase 2E — Frontend: U1, U2, D8 view, S2 view — `frontend-designer`

| Id | Steps | Test |
|---|---|---|
| U1 | Remove the "A walk is running." line at `frontend/src/views/longlist/ShortlistView.tsx:160` and `:174`. The controls stay off. Rewrite the comment at `:172-173` | Rendered: with an active run, both controls are disabled and the text is absent |
| U2 | The "Current policy continues" row links to the baseline report (`frontend/src/views/longlist/assessmentPresentation.ts:314`, the report view) | Rendered: the row is a link to the baseline view |
| D8 | The card shows the three fields; words from the server | Rendered: the three values show for an option that has them, and nothing shows for a null |
| S2 | No fix expected. Mock API: an added option comes back with its place | Rendered: after the add mutation settles, the option is in "Added by you" and the picks are all still listed |

**Gate:** `make frontend-verify-fast`. No test asserts a class name.

### Phase 3 — Join group 2 — `lead`

Merge the lanes, re-pin prompts once, record the diffs. Gate: `make verify-fast`, `make prompt-guard`, `make drift-check`. Phase 2B's full verify stands as the ingest gate; a full verify is not repeated here because lanes 2A, 2C, 2D and 2E touch no schema or ingest file.

### Phase 4 — Blind tests T1 and T2 (A6) — `builder`; marks sheet and adjudication `lead`

**Steps:** a scratch harness (not committed) that, for ten options (five from each staging question), reads the stored papers, chain and ledger, and writes each page three times with the current page writer code in one session: as today; without the `here` paper; with each paper's `looked_for_not_found` list. Output goes to scratch files. It never calls `rewrite_page` and writes no row (`assess/page.py:383-388` clears the stored page). For T1 the preference check (`assess/preferences.py:94`) runs again on the variant, in memory. A second agent that does not know the labels marks each pair on the eight heads of the staging review and counts lost figures, named schemes and UK sources. The owner reads at least one pair blind.

**Cost:** 30 page writes with judge and repair at about 0.21 USD each: about 6.5 USD.
**Stops:** none; the result is the owner's decision. Phase 13 runs only for an accepted variant.
**Done-check:** the pairs and the marks are with the owner; the decision is recorded in `verification.md`.

### Phase 5 — M1 (group 1, one commit) — `lead inline`; pins `fast-worker`

**Before:** X7 passed. **Steps:** the table of Decision 11. **Test:** the route test pins (`test_model_routes.py`) are the test for M1; the cost tests cover the price rows. **Gate:** `make verify-fast`. **Stops:** the probe failed.

### Phase 6 — C3, C4, C2 (group 3)

Runs only as far as A3 allows (Phase 0 stops).

| Id | Steps | Reuses | Test | Executor |
|---|---|---|---|---|
| C3 | Remove `read_closely`, `used_from_notes`, `reading_cut_short` from `AnalystPaperWire` (`reads/analyst_prompt.py:69-78`), and `data_years`, `not_covered` from the first-read wire (`reads/first_read_prompt.py:120-124`); update the stub in `reads/reads_backend.py`. When `tool_calls_ran_out` is true, code appends one fixed line to the paper text before it is stored (`reads/analyst.py`, after the loop). `_stored_paper_wire` (`baseline/analysts.py:440-445`) must still load a paper stored with the old fields: it already copies only the fields the wire has | `tool_calls_ran_out` | Stored row: a paper from a loop that ran out ends with the line; a stored paper with the three old keys in `meta` still rebuilds (`test_reads.py`, `test_baseline.py`) | `lead` (wire descriptions, the line), `deep-reasoner` |
| C4 | For analysts only, a notes result has no `card` (`reads/tools.py:249-255`) and one `search_text` result merges overlapping windows (`:326-335`). Chat keeps today's results: the switch is the tools' `purpose` | `DocumentTools.purpose` | A notes result for purpose `analyst` has quotes and no card; for `chat` it has the card. Two hits five lines apart give one merged window with every line once | `deep-reasoner` |
| C2 | `HerePaperWire` and `ImpactPaperWire` lose their own fields; `option_paper_wire` (`assess/analyst_prompt.py:322-337`) returns the base wire for both; the two question texts no longer ask for rows | — | `option_paper_wire("here")` and `("impact")` give the same response format as `status`; the built questions do not ask for rows (`test_option_assessment.py`) | `lead` |

**Gate:** `make verify-fast`, `make prompt-guard`.

### Phase 7 — C1, C5, then A4 (group 3)

| Id | Steps | Test | Executor |
|---|---|---|---|
| C1(a) | Decision 8: two-part user message with the breakpoint; reordered option template; the leader-then-followers gate; the same for the baseline if A3 allows | The built first-turn request of two papers of one format has byte-identical content up to the breakpoint, and the breakpoint key is on that part. With a blocking fake backend, a follower's first call starts only after the leader's first turn has returned; `happened` starts at once; a failed leader still releases the followers (`test_option_assessment.py`, `test_reads.py`) | `lead` (template order and text), `deep-reasoner` |
| C1(b) | For each step that A3 passed: the baseline block first, the breakpoint after it, the per-call part last. One helper in `core/openai_client.py` beside `with_system_breakpoint` | For each landed step: the content before the breakpoint is equal across two calls of one task | `lead`, `deep-reasoner` |
| C5 | Decision 8 | The shared part of an option's brief holds the notes of each core document of the stored map, and they equal the `document_notes` result text | `lead`, `deep-reasoner` |

**A4, the content check (`builder`; pass rule `lead`).** Three stored options and one stored baseline. For each: two runs of the code at the Phase 5 commit (R1, R2) and one run of the code after Phase 7 (N), all from the same stored inputs. The lead confirms these numbers before the first run and they are then fixed:

| Measure | Pass, for each option and for the baseline |
|---|---|
| Papers written | N has every paper |
| Distinct documents cited across the papers | N ≥ min(R1, R2) × 0.90 |
| Overlap of cited document sets (Jaccard) | mean(J(N,R1), J(N,R2)) ≥ J(R1,R2) − 0.05 |
| Figures in papers that are found in the cited lines | N ≥ min(R1, R2) × 0.90 |
| `looked_for_not_found` items | N ≥ min(R1, R2) − 1 for each paper |
| Papers that ran out of tool calls | N ≤ max(R1, R2) |

Counting is done by a script, not by reading. Cost: about 9 option runs at 1.46 USD and 3 baseline analyst runs at 1.66 USD: about 18 USD.

**Stops:** A4 fails → the item that alters content goes to the owner (contract § Stop conditions). The lead bisects by reverting C5, then C2, then C1's reorder, one at a time, with one more N run each (about 4.5 USD a run).
**Gate:** `make verify-fast`, `make prompt-guard`. Group 3 shares prompt files and one pin file, so it is reverted as a whole.

### Phase 8 — L1 (group 4) — `lead` (the seam of Decision 2), then `deep-reasoner`

**Steps:** Decision 2.
**Tests (boundary: the stored rows and the step summaries; `backend/tests/options_scoping/test_reads.py`, `test_baseline.py`, `test_assessment_walks.py`, and the ingest test file):**
- With a queue fake that lands documents one by one, a `document_read` row for the first document exists before the fetch stage returns.
- After the walk, every held document has exactly one first-read row; the `first_read` step's summary counts the early reads as already read.
- The ingest step's `component.completed` carries the early reads' `usage_totals`.
- A document whose early read failed is not called again by the `first_read` step of the same walk.
- A reader error leaves the fetch stage's counts and status unchanged.
- An Evidence search ingest (no reader) is unchanged: its tests pass with no assertion changed.

**Gate:** **full `make verify`** (ingest code).
**Stops:** the seam needs more than the optional parameter in Evidence search code, or liveness cannot stay honest without a new event type → L1 stops, the chains keep today's order, SC5 is put back.

### Phase 9 — L2 (group 4, conditional) — `lead` (seam), then `deep-reasoner`

Runs only if the owner amended the gate row (P-1) and X3 passed.

**Steps:** Decision 1, "If L2 runs".
**Tests (`backend/tests/runtime/test_option_search.py`, `test_scoping_compose.py`, `backend/tests/options_scoping/test_longlist.py`):**
- The fan-out event's `total` is entrants plus one, and the broad child is first.
- The broad child composes the acquire-only chain with the longlist target.
- `searched_option_ids` and `_option_search_scopes` do not return the broad child; chat's scope set still reaches a broad-search document.
- Each held document has one screen, one classify and one appraise result on the longlist scope, and each screened-in document has one extract result, after a walk with both passes.
- The second extract roll-up lists the memo-served documents, and `longlist_scope` sees them.
- A failed broad child ends the walk `failed`; a failed option child still ends it `degraded`.
- A walk parked and resumed between the passes does not fan out twice and does not repeat the pre-pass.
- A trigger that fires in a pre-pass step is recorded as a flag.

**Gate:** **full `make verify`**. Argued: L2 changes the runner, the chain composer and the harness aliases, which every capability's walks pass through.
**Stops:** any of the five conditions fails in the build; a public change beyond the amended row appears → L2 stops; the branch reverts the L2 commits; SC4 is put back; `deferred.md:633-634` and `:979-988` get notes.
**Rollback note:** the old order stays behind the same step names for the post-join steps.

### Phase 10 — F1, V1, V2, D2 (group 4) — `deep-reasoner`

| Id | Steps | Reuses | Test |
|---|---|---|---|
| F1 | `OA_SELECT` (`search_live.py:79-103`) asks for `locations`; the stored source metadata keeps the open copies' URLs; `fetch_live.py` tries them when the first address fails, in order, inside the time budget of F2 (one fetch run, 170 s usable). Every new address passes the existing address guard. F4's "refused every address" now includes the open copies | The address guard and the per-host limiter of `fetch_live.py`; the fetch attempt function | A work whose first address refuses and whose second open copy answers is ingested from the copy, and the route is recorded. An address that the guard refuses (private range, non-http scheme) is never requested. The budget stops further addresses when the deadline is near |
| V2 | Decision 4: split the constant; read limit 300 | — | `runtime` compose test: the option acquire directive still carries 150 (`test_scoping_compose.py`) |
| V1 | Decision 4 | `chosen_documents`, `stored_baseline`, the screen's batch path | Stored rows: a baseline document the screen keeps has a relevant stage-1 row on the option scope, is in `held_documents`, has the baseline mark in `basis.documents`, and gets no second first-read row. A baseline document the screen drops is not held (`test_option_assessment.py`) |
| D2 | Decision 3, by the path X5 found | — | The page writer's messages hold no handle outside `held`; a page sentence that cites a held baseline document passes the check; the basis holds the count of documents held from the baseline (`test_option_page.py`) |

**Order inside the phase:** F1, then V2, then V1, then D2. V1 and V2 are quota-gated: their own commits.
**Gate:** **full `make verify`** (fetch and ingest code; runtime egress of an approved class).
**Stops:** F1 needs a destination class other than document hosts that OpenAlex names, or the guard cannot cover an open-copy URL → F1 stops. V1 needs a schema change → stops. D2: Phase 0 found no path → stops.
**Deferred entry 701-705:** V1 adds no first-read calls (the reads are task-wide and already stored), so the overlap between option walks does not rise. The entry stays, with that note. The claim-before-call fix is not taken.

### Phase 11 — D3 with A4b, D5 with A5 (group 4)

**D3.**
- `lead`: the first-read prompt asks for a line range only, no reprinted quote.
- `deep-reasoner`: `_content` (`reads/first_read.py:179-195`) takes the quote from the lines (`reads/lines.py`); a range outside the sent text drops the note and counts it (`quotes_removed` is renamed in the summary to say what it now counts; the stored key name is the lead's call). The stored note still holds `quote`, `line_from`, `line_to`, so the three readers (`baseline/ledger.py:392`, `assess/claims.py:414`, `reads/tools.py`) need no change. One test for each reader that it still gets a quote.
- Test: a note with a valid range is stored with the quote taken from those lines; a note with a range past the end is dropped and counted (`test_reads.py`).
- **A4b (`builder`), before the prompt is pinned:** read 200 stored documents again with the new prompt (about 0.35 USD). Report against the stored notes: notes kept (pass: not fewer than the stored count for the same documents); and for a sample of 100 notes, at least 40 with no figure, the share whose lines do not support the note, judged by a second agent with the note and the lines only. The share is recorded and shown to the owner (rubric 16). The lead sets no threshold on it; the expected value from the research is about 4%.

**D5.**
- `lead`: the scoping envelope. `_envelope` (`reads/write.py:606-650`) adds title, year and publisher to each chunk entry. The judge template dumps the chunks as JSON (`grounding_judge.py:231-265`), so the fields reach the judge with no change to any text that Evidence search sends. The lead decides from the replay whether the keys alone are enough. If the judge needs to be told, the wording goes into a scoping-only addition that Evidence search never sends.
- `deep-reasoner`: scoping stores its own envelope version (a new constant in `reads/write.py`, stored at `:867`), not the shared `ENVELOPE_VERSION`.
- Tests: the byte-identical test: the Evidence search judge request built from a fixed envelope equals a stored fixture of today's bytes (`backend/tests/evidence_search/synthesis/`). The scoping judge request holds the three fields; the stored version is the scoping one.
- **A5 (`builder`), before the envelope is pinned:** replay 300 stored scoping claims (all stored failures plus a random sample of passes; about 0.10 USD). Read every flip. Read a sample of 30 unchanged verdicts. Record counts by flip direction. A fail-to-pass flip on a claim that is wrong for a reason other than title, year or publisher goes to the owner.

**Gate:** `make verify-fast`, `make prompt-guard`.
**Stops:** A4b keeps fewer notes → D3 goes to the owner. The byte-identical test cannot pass with the fields added → D5 stops.

### Phase 12 — U3 and U4 (group 4)

| Id | Steps | Test | Executor |
|---|---|---|---|
| U3 | Decision 5: the field, `make openapi-sync`, then `taskStatusWord` and `taskStatusTone` take it | Route: the field is true only in the listed state, and false with an active walk, with no place, after an assessment row exists, and for an Evidence search task (`backend/tests/api/test_tasks_router.py`). Frontend: the word and tone for the flag, for owner and for another viewer; "Complete" after the report (`frontend/src/ui/brand/taskStatus.test.ts`) | `deep-reasoner`, `frontend-designer` |
| U4(b) | Decision 6 | Turn tests (`backend/tests/api/test_longlist_turns.py`): an "assess" turn proposes and starts nothing; the confirm button or an assent starts one assessment walk through `open_assessment_walk`; a question between the two leaves the action waiting; a refusal becomes a reply; a retried confirm starts no second walk. One sort-prompt test for the new kind | `lead` (verb description, proposal and reply copy), `deep-reasoner` |
| U4(a) | Decision 6: the guidance line in the run trace | Rendered: a finished longlist walk with the flag true shows the guidance; with the flag false it does not (`frontend/src/views/workspace/RunTrace.test.tsx`) | `lead` (copy), `frontend-designer` |

**Gate:** `make verify-fast`, `make frontend-verify-fast`, `make prompt-guard`, `make openapi-sync`, `make drift-check`.
**Stops:** the verb cannot use the button's admission without a second admission path → U4(b) stops.

### Phase 13 — T1a or T2a, only if accepted — `lead`, then `deep-reasoner`

- **T2a:** `papers_text` (`assess/page.py:148-161`) adds each paper's `looked_for_not_found` under its question; the page prompt says what the list is. Test: the page writer's messages hold the lists.
- **T1a:** the `here` paper is not written; `_write_page` (`:176-178`), the map question (`assess/map_prompt.py:43`) and the preference check (`assess/preferences.py:94`) work without it; SC10 is applied. Tests: five papers stored; a page is written; the preference check runs. T1a also changes the cached groups of Decision 8 (one paper fewer in wave two), so one A4 run is repeated on one option.

**Gate:** `make verify-fast`, `make prompt-guard`.

### Phase 14 — Quota values, simplify, exit — `lead`

1. Ask the owner whether the fast-tier quota raise is granted. If not: revert the quota-gated commits (L4, L6, L8 widths; L7; V1; V2) to today's values, and write the wider values into `verification.md` for the `deferred.md` entry at step 8.
2. Step 5c simplification, per `task-cycle-build`.
3. **Full `make verify`**, `make prompt-guard`, `make drift-check`.
4. `verification.md` complete (contract § Verification evidence expected), with executor provenance for each file.

Then stop. The review stack runs in a fresh conversation.

---

## 5. Gate map

| Boundary | Gate |
|---|---|
| Phase 0 (build-open baseline) | **Full `make verify`** — mandatory |
| Phase 1, 2A, 2C, 2D, 3, 5, 6, 7, 11, 13 | `make verify-fast` |
| Phase 2B (ingest-adjacent) | **Full `make verify`** — mandatory |
| Phase 2E, 12 (frontend parts) | `make frontend-verify-fast` (and `make verify-fast` where the backend changed) |
| Phase 8 (L1, ingest) | **Full `make verify`** — mandatory |
| Phase 9 (L2, runner and composer) | **Full `make verify`** — argued in the phase |
| Phase 10 (F1, fetch and ingest; egress) | **Full `make verify`** — mandatory |
| Phase 14 (step-6 exit) | **Full `make verify`** — mandatory |
| `make prompt-guard` and re-pin | End of 2A, 2C, 3 (joined), 6, 7, 11, 12, 13, 14. The lead re-pins; lanes report diffs |
| `make openapi-sync` then `make drift-check` | 2C (D8), 12 (U3 field, U4 verb), and `drift-check` again at 3 and 14 |

No schema phase exists: the slice has no migration. If any item turns out to need one, it stops (contract § Constraints).

**Consolidation argued:** lanes 2A, 2C, 2D and 2E share no full gate of their own. They touch no schema, no ingest file and no reader of ingest rows; Phase 2B's full gate covers the ingest files, and Phase 8's full gate is the next one that all of group 2 passes through.

---

## 6. Live check runbook (A7 to A9)

Runs after the pull request is on `dev` and deployed to staging, before any production deploy. A failed A7 blocks production.

**Before data.** The staging runs of 2 to 3 December 2026 (`research/findings.md`): childhood obesity in the UK; safe AI in schools. For context only: the Scotland task, the task with seven options that was assessed twice, and the two tasks that stopped at the appraise pause (one on staging, one on production). The task ids are in `research/findings.md`, which is not committed. The saved data files of the review were lost; the lead pulls the before figures again from Langfuse for those two tasks, by stage before the after runs, and checks them against the research figures. Task ids are not written beside user names in `verification.md`.

**Order.**

| Step | Action | What it proves |
|---|---|---|
| 1 | A9: one Theory of change run and one Evidence search run. A person reads the outputs for a fault of form | M1 on the other capabilities |
| 2 | Question 1 (childhood obesity, UK): plan with **one option named at planning**; five options | S1 at the shortlist |
| 3 | Baseline walk to the gate. Check: no trigger paused it; fired triggers show as flags; the gate paused | K1 |
| 4 | Longlist walk. At its end: status reads "Paused · waiting on you"; the guidance line shows; the card shows the three fields; the named option holds a place | U3, U4(a), D8, S1 |
| 5 | **Add one option at the review.** It shows at once with a place and no pick is removed | S2 |
| 6 | Start the assessment **with the button**. Follow to the report. Status reads "Complete"; the report's first table row opens the baseline | U2, U3 |
| 7 | Question 2 (safe AI in schools): the same, but start the assessment **from the chat**: propose, then confirm | U4(b) |
| 8 | Collect the measures below | A7, A8 |

The two questions run one after the other, not together, so that the shared pools do not distort the stage times.

**What is recorded, and from where.**

| Measure | Source |
|---|---|
| Time, cost, calls for each stage and for the task; cost basis is the session total at list prices | Langfuse sessions (session id = task id) |
| Cache share for each call name (cached tokens over input tokens); first-turn cached tokens of sibling papers | Langfuse generations by name |
| Fast-tier tokens for each minute; calls cut by a timeout, with the step | Langfuse generations bucketed by minute; CloudWatch for the provider's throttle metrics |
| Documents fetched and read; documents fetched from an open copy (F1); refusal status and hosts (F3) | CloudWatch: `fulltext.summary` (`by_route`, `by_reason`), `ingest_worker.done`; the ingest stage's completion event |
| Search request times and pacing waits (L9) | CloudWatch: the new search request log line |
| Peak database connections | CloudWatch RDS `DatabaseConnections`, one-minute maximum |
| Event-log append retries | CloudWatch: the append-retry log line (P-4); if that line is not approved, the count of `uq_event_log_task_sequence` errors in the database log |
| One screen, classify and first-read result for each held document; one extract result for each screened-in longlist document (rubric 14) | The database (read-only queries on staging): counts by document and scope |
| Two passes never ran together on one scope (rubric 15); `extract.memo_conflict_reused` count | The event log's `run.started` and `component.completed` times for the walk; CloudWatch |
| Notes dropped by the first read (D3); baseline documents that joined option sets (V1) | `first_read.summary`; `basis.documents` on the assessment rows |
| Number-check repairs for a year, age band or clock time; page sentences emptied by a repair of a baseline citation (D1, D2) | The stored flags and repairs of the pages, by a script |
| Names of private persons on pages (D7) | A person reads the ten pages and counts |
| Flags from fired triggers; pauses | The event log's steering events and the run trace in the product |

**Cost and time:** about 30 USD and about 90 minutes of machine time for the two tasks (contract A7), plus under 2 USD for A9, plus the user steps.

**If the quota raise is not granted,** the check runs at today's widths and says so (rubric 2, 18).

---

## 7. Rollback, by commit group

| Group | Revert | Note |
|---|---|---|
| 1 (M1) | One commit: three route lines, two price rows, the eval constant, the pins and fixtures | No data effect |
| 2 | Each item touches its own files and can be reverted alone. The quota-gated widths and L7 are their own commits | Reverting S1 or S2 leaves stored places as they are; nothing reads a place it cannot read |
| 3 (C1 to C5) | The whole group as one, because the items share prompt files and one pin file | One path does not survive a revert of C3: a paper stored by the new code lacks three fields that the old response format requires, so a rerun over such a paper fails validation (`baseline/analysts.py:440-445`). Fix on revert: run those papers again. Options scoping is on staging only |
| 4 | L1: revert leaves `first_read` reading everything, as today (the step never left the chain). L2: revert restores the chain with `acquire` in the parent; the post-join step names never changed. V1 and V2: revert the two commits; screen rows already written for carried documents stay and are harmless (they are honest decisions on the option scope). F1: revert stops the new fetches; stored open-copy URLs in metadata are inert. D3: notes stored with line-taken quotes stay valid. D5: the scoping envelope version marks which verdicts came from which envelope. U3 and U4: revert backend and frontend together, then `make openapi-sync` | The frontend and backend deploy together |

---

## 8. Budget

Estimates. One agent hour is one delegate working for one hour; lanes run in parallel.

| Phase | Agent hours | Tokens (millions) | Paid product calls (USD) |
|---|---|---|---|
| 0 | 3.0 | 4 | 3 |
| 1 | 0.5 | 1 | 0 |
| 2A | 2.0 | 3 | 0 |
| 2B | 3.0 | 4 | 0 |
| 2C | 3.0 | 4 | 0 |
| 2D | 2.0 | 3 | 0 |
| 2E | 1.5 | 2 | 0 |
| 3 | 0.5 | 1 | 0 |
| 4 | 2.0 | 3 | 7 |
| 5 | 0.5 | 1 | 0 |
| 6 | 2.0 | 3 | 0 |
| 7 | 3.5 | 5 | 18 (A4), up to 14 more if it bisects |
| 8 | 3.0 | 4 | 0 |
| 9 (if it runs) | 4.0 | 6 | 0 |
| 10 | 4.0 | 6 | 0 |
| 11 | 3.0 | 4 | 1 |
| 12 | 3.0 | 4 | 0 |
| 13 (if accepted) | 1.5 | 2 | 5 |
| 14 | 1.5 | 2 | 0 |
| **Total** | **about 43 agent hours; about 10 to 12 hours of wall time with the lanes in parallel** | **about 62** | **about 30 to 50 before the live check** |

**The stop.** The build stops and reports when any of these is reached: 60 agent hours in total; 90 million tokens in total; 500 lead turns; or any single phase at twice its line above. One phase that hits its limit is reported with what is done and what is left; the items left go through the contract's stop rule (the rest lands, the item goes to `deferred.md`).

---

## 9. Risks and unknowns not resolved from the code

| # | Unknown | Why it matters | Check that resolves it |
|---|---|---|---|
| 1 | Where the replays (A4, A4b, A5, T1, T2) read stored rows from. The research had no database access and worked from Langfuse | Every replay needs stored papers, documents, claims and envelopes | X9: the lead confirms a read-only route to the staging database, or a local copy, before Phase 4. If neither exists, the replays rebuild inputs from Langfuse traces, as the cache probe did, and A5's sample shrinks to what the traces hold |
| 2 | Whether 32 append tries hold under L2 | Rubric 15 | X3, then the append-retry count in A7 |
| 3 | Whether a long-open component transaction that has appended an event blocks other appenders of the task until it commits (`deferred.md:979-988` says some callers "append and then do slow work") | It would make the pre-pass and the child searches wait on each other and remove L2's gain | X3 measures wall time as well as retries; a pre-pass that takes longer than the sum of its calls shows it |
| 4 | Cache entry life, and whether two breakpoints in one message work | The last two papers' sharing; C1(b) | A3 result 3 |
| 5 | Whether a scoping plan can run in `frequent` mode in the product | K1 does not stop the generic `frequent` pauses | One check of the scoping Task Agent's plan options and the plan document; if `frequent` is reachable, ask the owner whether SC3 covers it |
| 6 | The exact list of lasting failure reasons for F4, and whether "refused every address" is readable from stored fields | F4, and V1's "not fetched again" | The lead reads the reason codes in `ingest_full_text.py` and `fetch_live.py` before the 2B brief |
| 7 | Whether F1's open-copy URLs and F2's second try fit one 170 s fetch run for a slow host | L3's gain and the stage deadline of 600 s | The F1 test with a deadline; the fetch stage time in A7 |
| 8 | How many baseline documents pass an option's screen | V1's cost and the catalogue size; whether 300 ever cuts | The V1 count in A8; if a count is near 300, the entry goes to the synthesis refinement task |
| 9 | Whether `brief_ledger(entries, kind)` and the baseline wires leave any shared start for the baseline papers | C1(a) for the baseline | A3, on a stored baseline brief |
| 10 | The price of GPT-6.2 Sol | Cost tables; A7's cost line | The lead reads the price list at Phase 5 |
| 11 | Whether the prompt hash guard keys on the module path | R1 would need a re-pin with no text change | Phase 1's done-check; the diff is recorded as "path only" |
| 12 | Whether any strong-tier step sends tools | Probe call 5 | The probe's feature list, read from the code, before it sends |
| 13 | Whether D6 can read the earlier outputs' flagged sentences without a new store | D6 | The 2A brief's first step; else D6 stops |
| 14 | The effect of the stagger on the Luna and Terra quotas is nil, but V1 adds 85 to 110 fast-tier calls in short bursts beside L7 | Rubric 18 | Fast-tier tokens for each minute in A7; both values are quota-gated commits |

---

## 10. What this plan did not read

- `research/infra-measure.md`, `bedrock-quota.md`, `analyst-papers.md`, `grounding.md`, and the two hand-off files. The plan's quota figures come from the contract and from `latency-neutral.md`.
- The specs and ADRs the contract cites (capability.md, components.md, execution-orchestration.md beyond one diff hunk, prompting.md, provenance-grounding.md, ADRs 0021, 0039 to 0043, 0051). Statements about them come from the contract and the adversarial review record.
- `.claude/skills/task-cycle-build/SKILL.md` past step 5b, `task-cycle-review`, `docs/agentic-ops/harness.md` outside § Agent-side model routing, and the `.claude/agents/` definitions.
- `docs/tasks/059-scoping-assessment/plan.md` past Phase 4 (the first 330 lines were read for shape).
- `docs/deferred.md` outside the entries at 155-170, 310-318, 374-383, 625-640, 694-707 and 960-1000.
- Code not read, or read only by search: `runtime/runner.py` outside the fan-out, join, boundary and step-attempt regions (about 5,500 of 6,761 lines unread), so the resume and park paths for L2 are not traced; `runtime/harness.py` outside the ingest and scoping wiring; `runtime/assessment.py`; `runtime/task_agent_scoping.py`; `evidence_search/sourcing/fetch_live.py` (F1, F2: line references are the contract's); `search_live.py` outside the constants and `_request_json`'s head; `search_loop.py` outside the Overton loop; `core/openai_client.py` outside `with_system_breakpoint`; `core/tracing.py`; `reads/tools.py`, `reads/lines.py`, `reads/reads_backend.py`, `reads/first_read_prompt.py`; `assess/claims.py`, `report.py`, `preferences.py`, `map.py`, the four C1(b) prompt modules; `constrain/constrain.py`; `option_profile/option_profile.py` beyond its pool lines; `baseline/ledger.py`; `api/assessment_start.py` beyond its function list; `api/read_models/card_text.py` and `assessment.py`; `api/chat_scope.py` beyond two functions; `section_prompt.py`; every Theory of change module (so the probe's feature list is not filled in here).
- Frontend: only `taskStatus.ts`, part of `ShortlistView.tsx`, part of `mutations.ts` and search results in `runProgress.ts` were read. `assessmentPresentation.ts`, the report view, the option card component and the mock API were not.
- No test file was opened. Test file names come from directory listings; the executor confirms the right file to extend.
- Nothing was run: no test, no `make` target, no probe. Every claim about behaviour is from reading.

---

### Critical Files for Implementation

- backend/src/policy_atlas/runtime/runner.py
- backend/src/policy_atlas/runtime/option_search.py
- backend/src/policy_atlas/evidence_search/sourcing/ingest_full_text.py
- backend/src/policy_atlas/options_scoping/assess/analyst_prompt.py
- backend/src/policy_atlas/api/longlist_turns.py
