# Plan annex: steps, keys, shared code, child walks and start surfaces (task 074)

Note on two short names used in this annex: IOF is an intervention outcome finding (table `intervention_outcome_finding`) and ICF is an implementation context finding (table `implementation_context_finding`).


This annex holds the facts the plan needs about today's code. It answers review findings 5, 6,
7, 10, 22, 26 and 30 of the plan review. It serves contract needs A6 to A9, D3, D4, D10 and C4,
and § S1.

Read at commit `04a2cc9d` (dev after task 073). Paths are under `backend/src/policy_atlas/`
unless they start with `docs/` or `frontend/`. Every `file:line` here was opened while writing
this annex. Where an earlier research note and the code disagree, the code is quoted and the
difference is listed in § 9. A line marked **(inferred)** is a reading of the code, not a fact
the code states.

## Words used here

- **Walk**: one `capability_run` row and its chain of steps. A **child walk** has a parent walk
  (`parent_capability_run_id`).
- **Step attempt**: one `runs` row. Every attempt gets a new random `run_id`
  (`runtime/runner.py:6136`).
- **The step's transaction**: the one `engine.begin()` around a step's work
  (`runtime/runner.py:6225`). "conn" means that transaction.
- **A second connection**: a short transaction the step opens and commits on its own, through
  `ingest_connect` (`engine.begin`, `runtime/runner.py:6267-6271`).
- **Skip by walk**: on a rerun, find the work this walk already saved by joining the saved row's
  `run_id` to `runs.capability_run_id`, and do not do that work again.
- **Cut point**: a moment where a stop (crash, deploy, lost lease) can leave part of a step's
  work saved.
- **D3 class**: how hard it is to make a step "read short, work with no connection, write short".
  **easy**: the step already reads, then calls, then writes. **reorder**: writes sit between
  slow calls and must move. **hard**: the step depends on in-process state (threads, futures).

Walk kinds, as short names:

| Short | Walk kind | Chain defined at |
|---|---|---|
| ES | Evidence search | `runtime/task_plan.py:101-116` (spine + discretionary steps) |
| BL | Options scoping baseline | `runtime/scoping_plan.py:244` |
| LL | Longlist | `runtime/scoping_plan.py:267` |
| SL | Shortlist walk | `runtime/scoping_plan.py:285` |
| AP | Assessment parent | `runtime/scoping_plan.py:291` |
| RW | Options "Rewrite the report" (assessment parent, report only) | `runtime/scoping_plan.py:295` |
| OW | Option walk (one option's assessment, a child of AP) | `runtime/scoping_plan.py:302` |
| OS | Option search (child of LL, acquire only) | `runtime/scoping_plan.py:332` |
| ADD | Search for the chat verb *add* (parentless, targeted chain) | `runtime/scoping_plan.py:320` |
| TD / TR | Theory of change draft / read of an uploaded theory (same step) | `runtime/toc_plan.py:357-358` |
| TF | Theory of change full check | `runtime/toc_plan.py:136-155`, `:372` |
| TN | Named check, mode `new_items` | `runtime/toc_plan.py:159-161`, `:363-371` |
| TA | Named check, mode `check_again` or `find_more` (also skips `toc_search_again`) | `runtime/toc_plan.py:366-371` |
| TU | Theory of change "Update the report" | `runtime/toc_plan.py:361-362` |
| TI | Theory of change item search (child of TF/TN/TA, acquire only) | `runtime/toc_plan.py:374-381` |

---

## 1. Step table

### 1.0 The frame every step runs in today

One step attempt, in order (`runtime/runner.py:6119-6464`):

1. T1 (`:6147-6187`): insert `runs` (`running`), append `run.started` and `plan.compiled`.
2. T2 (`:6193-6200`): append `component.started`.
3. A Langfuse span opens (`:6213`).
4. T3, the step's transaction (`:6225-6299`):
   - `_apply_directive` (`:6643-6662`) reads and **updates** the walk's `evidence_scope` row, even
     when the change is empty. That row stays write-locked until T3 ends.
   - `run_harness` (`runtime/harness.py:959`) runs the step on conn.
   - On an error the step catches, the harness appends `component.failed` on conn and returns
     (`runtime/harness.py:260-278`). `_finish` (`runtime/harness.py:817-846`) then sets
     `runs.status` and appends `run.completed` or `run.failed` on conn. **T3 then commits, with
     whatever the step wrote before the error.**
   - `_attach_trace_scores` sends Langfuse scores while T3 is open (`runtime/runner.py:6286`).
   - Option walks only: `child_walk_cut_off_before_commit` (`:6296`) can raise and roll T3 back.
5. Synthesise only: the summary pass runs after T3 commits (`:6300-6340`, see § 5).
6. T4 (`:6346-6358`): append `component.completed` with the step's summary.
7. A read (`:6421-6423`), then T5: append `component.timing` (`:6467-6494`).
8. Any exception in 3-6: the backstop (`:6544-6612`) appends `component.failed` and `run.failed`
   and marks the attempt failed, then T5.

What this means for every row below:

- **The real checkpoint today is `runs.status = 'succeeded'`**, written in T3 with the work.
  `component.completed` comes one transaction later. A stop between T3 and T4 leaves saved work
  and no completion event. This is cut point **C0** for every step.
- A step's own writes on conn are all-or-nothing today only when the error escapes the harness.
  An error the harness catches commits partial work (D10 is half true today).
- Every row's fix assumes the plan's step-end rule: `component.completed` (and the step-end state)
  move into the step's final write transaction. With that rule, C0 disappears.
- Retry: a failed attempt is retried once only for steps in `LLM_BEARING_COMPONENTS`
  (`runtime/runner.py:191-247`). **Not retried today:** `acquire`, `appraise`, `ingest_full_text`,
  `inherit`, `assess_options`, `toc_search_again`.
- **Steering reruns run a step again inside the same walk**: `_run_component_rerun`
  (`runtime/runner.py:4007`, attempt at `:4054`) and `_run_plan_segment_reentry` (`:4456`,
  attempt at `:4330`). A skip keyed only by walk and step would wrongly skip a rerun the user
  asked for. Every "skip by walk" fix below must apply only to a resume of the same step slot,
  not to a steering rerun **(inferred; the plan must pick the key, see § 2)**.

Columns in the tables: **Writes**: END = on conn at the end; INTER = on conn, between slow calls;
ITEM = item by item on a second connection; START = a state move on a second connection as the
step starts. **Events**: only the step's own events (the frame's events are above).

### 1.1 Evidence search steps (also used by other walk kinds)

| Step | Entry | Walk kinds | Slow work | Writes, when | Events, when | D3 class, why | Cut points | Unsafe to rerun today | Fix (key) | External side effects |
|---|---|---|---|---|---|---|---|---|---|---|
| `acquire` | `harness.py:283` → `evidence_search/sourcing/search_loop.py:2167` → `evidence_search/sourcing/acquire.py:621` | ES, BL, LL, OW, OS, ADD, TI; also called inside `toc_select` (`theory_of_change/seminal.py:51`, `:124`) | one query-writing model call; search providers (OpenAlex, Overton); the embedding of new chunks (`acquire.py:1152`) | END: `source_snapshot`, `chunk`, `task_source_snapshot`, `source_tag`, `search_coverage_record` (`acquire.py:832`, `:1074`, `:1127`); then embeddings on conn | `source.acquired` (`acquire.py:913`), `search.executed` (`:967`), `source.seen_again` (`:1032`), all **before** the embedding, on conn | easy: search runs with no connection; only the embedding sits after the writes in the same transaction | C1 after the search; C2 after the write block; C3 after each embedding batch | nothing partial (one transaction), but a rerun repays the model call and every search; duplicate detection is in memory (`acquire.py:713`), so two acquires on one task can store one work twice | one short write transaction for rows, events and coverage; embed after it on a second connection (already `on_conflict_do_nothing`); take `pg_advisory_xact_lock` on (task, "acquire") around the identity preload and the write (no schema) | Langfuse trace of the model call; provider HTTP calls |
| `screen_abstract`, `screen_full` (registry `screen`) | `harness.py:293` → `evidence_search/assess/screen.py:1379` | ES, BL, LL, ADD (`screen_full`: ES only) | stage 1: up to 48 model calls at once; stage 2: 4 at once | END, except retracted documents: their rows are written first (`screen.py:656`, called at `:745`) | `source.screened` per document; the retracted ones **before** the model calls | reorder (small): move the retracted rows and events out of the window before the calls | after each document's verdict (once rows commit per document) | a rerun repays every call. A re-screen picks a new generation each time (`screen.py:737`), so a rerun re-screens everything; stage 2 raises on a partial earlier attempt (`screen.py:1109`) | commit per document; the normal load already skips saved non-failed rows by scope (`screen.py:499`); pin the re-screen generation in the walk's scope context so a rerun reuses it (no schema) | Langfuse traces |
| `screen_in` (helper, not a chain step) | `evidence_search/assess/screen.py:837` | used on conn by `toc_select` (`theory_of_change/check/selecting.py:536`) and `toc_judge` (`theory_of_change/check/judge.py:399`) | none | END on the caller's conn | `source.screened` per document | easy | the caller's | as caller | keep its signature: the Theory of change steps call it on conn | none |
| `classify` | `harness.py:300` → `evidence_search/assess/classify.py:430` | ES, BL, LL, OW, ADD, TF, TN, TA | up to 48 calls, each inside the process slot `CLASSIFY_SLOTS` (`classify.py:349`) | END (`classify.py:524-555`) | `source.classified` per success, at the end (`classify.py:545`) | easy | after each document once committed per document | a rerun repays all calls; two overlapping attempts would collide on `uq_scr_scope_source` (plain insert) | commit per document with `on_conflict_do_nothing` on the existing `uq_scr_scope_source`; skip the event when nothing was inserted | Langfuse traces |
| `appraise` | `harness.py:307` → `evidence_search/assess/appraise.py:256` | ES, BL, LL, OW, ADD, TF, TN, TA | none (a rubric lookup in code) | END, one bulk insert (`appraise.py:498`) | `source.appraised` per row, just before the insert | easy: already short | none useful | safe: the load skips rows saved for the scope | none | none |
| `ingest_full_text` | `harness.py:311` → `evidence_search/sourcing/ingest_full_text.py:1691` | ES, BL, OW | waits for document fetches: polls every 3 s up to 600 s; the fetch and parse run in the cloud function or in local threads | START-like: the queue claim commits first on a second connection (`ingest_full_text.py:1868-1873`); ITEM: each document by the fetch worker, guarded by `ingested_by_run_id` (`evidence_search/sourcing/ingest_document.py:151`, `:256`); `_close_queued` (`ingest_full_text.py:1487`) at the end | none of its own | easy: writes already go item by item; but conn stays open in a transaction through the whole wait | after the claim; after each document; after each embedding batch | a rerun re-claims rows left `queued` under the new attempt id and **sends one more queue message per in-flight document** (the old message then does nothing); no model charge | move the polls and reads off conn; claim by walk, not by attempt: treat a row `queued` by any attempt of the same walk as owned and do not resend it (no schema), or add a walk column (see § 2) | queue messages (one per document per claim); HTTP fetches; also starts `landed_reader` for BL and OW (`harness.py:318-332`) |
| `characterise` | `harness.py:669` → `evidence_search/corpus/characterise.py:798` | ES | theme discovery and assignment calls | END: theme tags and one `characterisation_result` (keyed scope + attempt) | none | easy | after the write | repays all theme calls; result is per attempt, found by the next step through `successful_runs` | read short, call, one short write; skip by walk if a result of this walk exists | Langfuse traces |
| `select` | `harness.py:348` → `evidence_search/corpus/select.py:1692` | ES | optional rerank calls, 4 at once | END: one `selection_result` | none | easy | after the insert | repays rerank calls | one short write; skip by walk | Langfuse traces and a score |
| `extract` / `extract_interventions` | `harness.py:408` / `:507` → `evidence_search/extract/extract.py:2248` | `extract`: ES. `extract_interventions`: LL, ADD | window calls (8 or 16 at once, `extract.py:910`), vetter calls, then one annotator call | INTER: each profile writes after its calls, in a savepoint per document (`extract.py:1329`, `:1384`), after taking `pg_advisory_xact_lock` per memo key (`extract.py:1413-1416`); those locks and rows stay held through the next profile's calls. The annotator reads these just-written rows (`extract.py:2219`). Roll-up `extraction_result` last (`extract.py:2449`) | none | reorder: the transaction-scoped locks must move into each short write | after each document's record and findings | a rerun repays every call (all rolled back) | one short transaction per document: memo lock, insert, commit; keep the conflict-then-reuse path (memo key `uq_ser_memo` is by task and document, so a new attempt finds saved records); annotator and roll-up after | Langfuse traces |
| `group` | `harness.py:657` → `evidence_search/group/group.py:418` | ES | clustering calls per facet | END: one `grouping_result` | none | easy (reads between facets are reads only) | after the insert | repays clustering calls | read up front, one short write; skip by walk | Langfuse traces |
| `synthesise` | `harness.py:731` → `evidence_search/synthesis/synthesise.py:5429` | ES | section proposal; per section a tool loop, claim checks and repairs; key findings; case studies; intro; then the summary pass (§ 5) | INTER: `artefact` inserted **before** the first call (`synthesise.py:5600`); each section's blocks after its calls (`_write_section`, `:4104`); `synthesis_result` last (`:6306`). The tools read the database on conn for the whole step (`borrowed_connection(conn)`, `:5537`) | `ProgressEmitter` frame events, each in its own committed transaction (`runtime/progress.py:28`) | reorder (largest) | after each section's blocks (if committed per section) | a rerun repays the whole report; the guard `same_run_reexecution` (`:5465-5473`) checks the attempt id, so a new attempt is not stopped; per-section commits would leave a second artefact | buffer blocks in memory; write artefact, blocks and result in one short transaction at the end; give the tools short read transactions; skip by walk if a `synthesis_result` of this walk's synthesise slot exists | Langfuse traces; presentation events of a dead attempt stay under its attempt id |

### 1.2 Options scoping steps

| Step | Entry | Walk kinds | Slow work | Writes, when | Events, when | D3 class, why | Cut points | Unsafe to rerun today | Fix (key) | External side effects |
|---|---|---|---|---|---|---|---|---|---|---|
| `inherit` | `harness.py:525` → `runtime/inherit.py:455` | LL | none | END, per link in a savepoint, `on_conflict_do_nothing` on `uq_task_source_snapshot` | none | easy | per link | safe | none | none |
| `suggest` | `options_scoping/suggest/suggest.py:308` | LL | one model call (`:392`) | INTER: the user's own options minted **before** the call (`:377`), suggestions after (`:402`) | none; the entrants list lives only in the `component.completed` payload, read by the fan-out (`runtime/option_search.py:499-515`) | reorder | after own options; after the call | after commit: up to 10 more suggestions and the earlier ones missing from the entrants; a stop in C0 loses the entrants, so suggested options get no search | skip by walk: if options exist whose `created_by_run_id` is an attempt of this walk's suggest slot, return them as entrants with no call. With `component.completed` in the step transaction the entrants become durable with the step | Langfuse trace |
| `longlist` | `options_scoping/longlist/longlist.py:1631` | LL | clustering calls (12 batches at once) | END: options (`:1879`), memberships deleted for the task and rewritten (`:1891`), `longlist_result` (`:1992`) | none | easy | none inside | second charge; second `longlist_result` (newest wins) | skip by walk: a `longlist_result` of this walk's scope whose `run_id` is an attempt of this walk | Langfuse traces |
| `longlist_status` | `options_scoping/status/status.py:209` (→ `mark_status` `:61`) | LL; also the verb *add* outside a walk | one call | END, only where `status IS NULL` | none | easy | per option | safe | none | Langfuse trace |
| `option_profile` | `options_scoping/option_profile/option_profile.py:963` | LL | three waves of calls (13, 4 and 24 at once) | END: option updates (`:1136`), `longlist_result` update (`:1202`) | none | easy | none inside | second charge | skip by walk on `longlist_result.provenance.option_profile.run_id` | Langfuse traces |
| `constrain` | `options_scoping/constrain/constrain.py:788` | LL | authority and judge calls | END: memberships moved (`:945`), options (`:1025`), `longlist_result` (`:1062`); a raise after the membership move commits it alone | none | easy | none inside | second charge; partial commit on a caught error | skip by walk on `provenance.constrain.run_id`; keep the write phase one transaction | Langfuse traces |
| `theme` | `options_scoping/theme/theme.py:200` | LL | clustering calls | END: `longlist_result` themes (`:292`) | none | easy | none inside | second charge | skip by walk on `provenance.theme.run_id` | Langfuse traces |
| `shortlist` | `options_scoping/shortlist/shortlist.py:273` | LL, SL | up to 2 proposal calls; then the note call (`shortlist_note.py:151`) | INTER: lost picks cleared before the call; after it, `FOR UPDATE` on `longlist_result` (`shortlist.py:458`) and the picks; the note call runs **while that lock and the uncommitted picks are held** (`:548`; second lock `shortlist_note.py:187`) | `shortlist.proposed` at the very end (`shortlist.py:572`) | reorder: three short transactions (clear, pick with the existing optimistic check, note) | after picks; after note | after commit: picks redone differently; a second `shortlist.proposed` | skip by walk on `longlist_result.shortlist.provenance.run_id`; append the event with the picks | Langfuse traces |
| `first_read` (+ `landed_reader`) | `options_scoping/assess/first_read.py:107` → `options_scoping/reads/first_read.py:217`; landed reader `:584` | BL, OW | one call per document, 12 at once inside the process slot `READ_SLOTS` | ITEM: `_settle` (`reads/first_read.py:387`) locks the document row, re-checks, inserts `document_read` (`:409-418`); OW only: basis counts on conn at the end; START: OW state → `reading` | none | easy | per document | only calls in flight are paid again | move the basis refresh into a short final transaction | Langfuse traces; the landed reader is a daemon thread started by `ingest_full_text` and dies with the process |
| `baseline_search_plan` | `options_scoping/baseline/search_plan.py:96` | BL | one call, skipped if the plan is saved | END: overwrites the whole scope context it read | none | easy | none | safe (skip if saved) | write with a JSONB merge, not the read copy | Langfuse trace |
| `measures_ledger` | `options_scoping/baseline/ledger.py:638` | BL | part calls (8 at once), then merge calls | ITEM: each part as a `scoping_paper` of kind `ledger_part` (`ledger.py:609-635`); END: measures (`:746`), guarded by an "already built" read (`:672`) | none | easy | per part; after merge; after the final insert | the merge is paid again; two live attempts could both insert parts and measures | save the merge as a part too; one lease per run tree removes the two-attempt case; optional key in § 2 | Langfuse traces |
| `baseline_analysts` | `options_scoping/baseline/analysts.py:456` | BL | four analyst tool loops at once, then one more | ITEM: each finished paper and its applied changes in one short transaction; unapplied papers applied first on a rerun (`:529`) | none | easy: conn only reads | per paper | in-flight analysts paid again; two live attempts could apply a paper twice | one lease per run tree; optional partial unique key in § 2 | Langfuse traces |
| `baseline_write` | `options_scoping/baseline/write.py:69` → `options_scoping/reads/write.py:1121` | BL | writer call, judge calls (12 at once), repair, summary judge, summary repair | INTER: artefact (`reads/write.py:1254`) and blocks stored **before** the summary-judge calls (`:1295`); then `synthesis_result` (`baseline/write.py:175`) | none | reorder | none inside | after commit: a second artefact and a second baseline version | judge summaries before storing; store once; skip by walk on a `synthesis_result` (or an `artefact.capability_run_id`) of this walk's slot | Langfuse traces |
| `assess_options` | `options_scoping/assess/options.py:23` | AP | none (the option walks run before it, § 4) | none | none | step easy; the fan-out before it is hard (§ 4) | see § 4 | see § 4 | see § 4 | see § 4 |
| `scoping_report` | `options_scoping/assess/report.py:266` | AP, RW | as `write_sections` | as `write_sections`, then `scoping_report` with `generation = max + 1` (`:363`) and `capability_run_id` (`:399`) | none | reorder | none inside | a second report generation | skip if a `scoping_report` with this walk's `capability_run_id` exists (column already there) | Langfuse traces |
| `option_search_plan` | `options_scoping/assess/search_plan.py:123` | OW | one call unless saved for the option | START: state → `searching` (`options_scoping/assess/store.py:113`); END: assessment row and a full overwrite of the scope context | none | easy | state move; final write | safe (skip if saved, `store.py:191`) | JSONB merge on the context write | Langfuse trace |
| `option_screen` | `options_scoping/assess/screen.py:266` | OW | batches of 25, up to 12 at once | END: `source_screening_result` (`:437`) | none | easy | none inside | batches paid again; no duplicates (partial unique index) | optional per-batch save | Langfuse traces |
| `scheme_ledger` | `options_scoping/assess/scheme_ledger.py:76` | OW | one call unless saved | START: → `analysing`; END: assessment row | none | easy | state move; final write | safe | none | Langfuse trace |
| `option_map` | `options_scoping/assess/map.py:98` | OW | one call unless saved | END: assessment row | none | easy | final write | safe | none | Langfuse trace |
| `option_analysts` | `options_scoping/assess/analysts.py:141` | OW | six analyst tool loops in two waves | ITEM: each paper on its own transaction | none | easy: already the target shape | per paper | in-flight analysts paid again | none (or the key in § 2) | Langfuse traces |
| `option_claims` | `options_scoping/assess/claims.py:333` | OW | maybe a repair call; one placement call per chain step | END | none | easy | final write | all placement calls paid again | optional per-step save | Langfuse traces |
| `page_write` | `options_scoping/assess/page.py:290` | OW | as `write_sections` | START: → `writing`; INTER: as `write_sections`; END: page fields (`:263`) | none | reorder | state move; final write | after commit: safe (skip on `artefact_id`, `:329`); a caught error after the artefact insert commits an orphan artefact | reorder `write_sections` into one final transaction | Langfuse traces |
| `option_preferences` | `options_scoping/assess/preferences.py:57` | OW | one call if the plan has preferences | END: preference checks (`:138`) and state → `assessed` (`:144`) | none | easy | final write | the call is paid again (no skip) | skip when `preference_checks` is stored | Langfuse trace |
| verb *add* status (`_mark_added_status`) | `api/longlist_actions.py:511` | none (runs beside the ADD walk) | one call **inside** an open `engine.begin` | at the end | none | easy | after the option mint | safe (`status IS NULL`) | call outside the transaction, then write | Langfuse trace |

### 1.3 Theory of change steps

| Step | Entry | Walk kinds | Slow work | Writes, when | Events, when | D3 class, why | Cut points | Unsafe to rerun today | Fix (key) | External side effects |
|---|---|---|---|---|---|---|---|---|---|---|
| `toc_draft` | `theory_of_change/draft.py:543` | TD, TR | one or two draft calls (`:594`), streamed when the draft becomes the canvas | END: `store.write_draft` (`:634`; `theory_of_change/store.py:463`) refuses if a graph exists (`store.py:487`); the sketch path (`draft.py:616`) has no such guard | one `toc.changed` at the end | easy | during the call; C0 | after commit: the plain path raises and fails the walk; the sketch path duplicates pathways, bands and the proposal | skip by walk: a `toc.changed` with `step = toc_draft` on an attempt of this walk | in-memory sketch frames; Langfuse trace |
| `toc_select` | `theory_of_change/check/selecting.py:319` | TF, TN, TA | seminal lookup: OpenAlex, then `acquire_sources` on conn **with its embedding** (`selecting.py:379`; `theory_of_change/seminal.py:51`, `:124`); Crossref abstracts (`:418`); one query embedding per link, one after another (`:440`); pick calls, 16 at once (`:498`) | INTER: seminal rows and events, and the shared `source_snapshot` abstract updates, before the picks; END: `toc_select.picked` and `screen_in` (`:517-555`) | seminal `source.acquired` / `search.executed` **before** Crossref, embeddings and picks | reorder | after the join; after seminal; after Crossref; after picks | events held open block every other event append on the task; shared document rows stay locked; every call paid again | commit the seminal acquire in its own short transaction (its events key by walk, so a rerun sees them); slow work with no connection; picks and screen rows at the end | OpenAlex and Crossref HTTP; Langfuse per pick |
| `toc_search_new` | `theory_of_change/check/selecting.py:755` (→ `toc_select_scope(only=…)`, `:787`) | TF | as `toc_select` without the seminal lookup | as `toc_select`; with re-screen | as `toc_select` | easy/reorder: the abstract update is held through the picks | after the second fan-out; after picks | before commit: picks paid again; after commit: a no-op | write abstracts in their own short transaction | Crossref HTTP; Langfuse |
| `toc_discover` | `theory_of_change/check/discover.py:268` | TF | batch calls, 4 at once (`:315`), then one consolidate call | END: boxes (`:428`), links (`:455`), pathways, or a proposal (`:495`) | `toc.changed` at the end (`:505`) | easy | during calls | after commit: duplicate boxes, links, pathways or proposal (no unique key) | skip by walk on `toc.changed` with `step = toc_discover` | Langfuse |
| `toc_merge` | `theory_of_change/check/merge.py:165` | TF | one call (`:238`) | END: folds (`:257`), set-asides | `toc.changed` (`:299`) | easy | during the call | after commit: a second call on the merged graph | skip by walk on `step = toc_merge` | Langfuse |
| `toc_judge` | `theory_of_change/check/judge.py:145` | TF, TN, TA | per link, a rerank (`:232`) and an embedding with conn open; judge calls, 16 at once (`:323`) | ITEM: each link's rows in its own transaction (`:474`); END: counted hashes, `toc.changed` (`:367`), `toc.programme_judged` (`:380`), screen-outs (`:399`) | at the end | reorder | after each link | the links' before-states (for Undo) live only in the end event, so a cut loses them; programme calls paid again; an extra screen generation | already skips links by walk (`_written_by_this_step`, `judge.py:550`); write each link's `toc.changed` before-state in its link transaction; skip programme jobs when this walk has `toc.programme_judged` | Langfuse |
| `toc_search_again` | `theory_of_change/check/judge.py:617` | TF, TN | `toc_select_scope(only=…)` (`:658`) then `toc_judge_scope(only=…)` (`:668`) | INTER: the select half's picked event and screen rows sit on conn **through all judge calls**; judge link rows ITEM | picked and `source.screened` before the judge calls | hard-ish reorder: two steps in one | after picks; after each link | blocks the task's event appends; no runner retry (not in the retry set); a rerun re-picks links the judge will skip | commit the select half first; pick only links not yet written | Langfuse |
| `toc_figures` | `theory_of_change/check/figures.py:199` | TF, TN, TA | one call per judged row, 16 at once (`:284`) | END: `toc_figure` and a `figures_checked_at` stamp (`:303-318`) | none | easy | during calls | before commit all calls paid again; after commit safe (stamp) | write each job's figures and stamp in its own short transaction | Langfuse |
| `toc_choose` | `theory_of_change/check/choose.py:91` | TF | at most one call (`:167`) | END: revision-checked updates | `toc.changed` (`:261`) | easy | during the call | mostly a no-op; maybe a second call | split only; optional skip by walk | Langfuse |
| `toc_summarise` | `theory_of_change/check/summarise.py:58` | TF, TN, TA, TU | one call (`:95`) | END: every link and box updated | `toc.changed` (`:169`) | easy | during the call | a second charge; no duplicates | split only; optional skip by walk | Langfuse |
| `toc_report` | `theory_of_change/report.py:602` | TF, TU | two calls in a row: verdict (`:789`), then the report (`:875`) | **no table writes**: the report lives only in the `component.completed` payload, read back by `latest_report` (`theory_of_change/review.py:125-136`) | `ProgressEmitter` frame events, each committed on its own | easy | during either call; C0 | a cut anywhere, C0 included, loses the report; both calls paid again | the step-end rule (completion in the step transaction) makes the report durable with the step; nothing else needed | Langfuse; frames of a dead attempt stay under its attempt id |

### 1.4 Runner stages (not steps, but they have cut points)

| Stage | Entry | Walk kinds | What it does | Cut points | Unsafe today | Fix |
|---|---|---|---|---|---|---|
| Option searches fan-out and join | `runtime/runner.py:1383-1441` → `runtime/option_search.py:636`, `:886` | LL (children OS) | starts one child per entrant, then waits | inside the submit loop, before the fan-out record (`option_search.py:742-763`); during the join | see § 4 | see § 4 |
| Option assessments fan-out and join | `runtime/runner.py:1361-1382` → `runtime/assessment.py:85` | AP (children OW) | as above, plus the per-walk limit and the post-join row failures (`assessment.py:201-230`) | as above | see § 4 | see § 4 |
| Theory of change item searches (three fan-outs) | `runtime/runner.py:1255-1360` → `runtime/option_search.py:787`, `:886` | TF, TN, TA (children TI) | before `toc_select`; before `toc_search_new`; before `toc_search_again` | as above | see § 4 | see § 4 |

---

## 2. Schema list for rerun safety

### 2.1 Keys and columns the fixes of § 1 need

| # | Table | Columns | Why | Rows written before this task |
|---|---|---|---|---|
| 1 | `runs` | index on `(capability_run_id)` | every "skip by walk" joins through `runs.capability_run_id`; today no index has it (only the primary key and `uq_runs_run_task`, `core/schema.py:593-616`). Also read by `continuation_state.build` (`runtime/continuation_state.py:165-172`), `walk_stages` (`api/routers/sse.py:294-296`) and `child_acquired_total` (`runtime/option_search.py:597-600`) | an index needs no rule |
| 2 | `runs` | new column `component` (text, nullable) — **option** | a skip needs "this walk's attempts **of this step**". `runs` does not store the step; today it is only in the `run.started` payload. Without the column every skip reads events. It also lets the steering-rerun rule (§ 1.0) key a step slot | null on old rows; rule: fall back to the `run.started` payload, or fill it in the migration from those events |
| 3 | `scoping_paper` | partial unique `(capability_run_id, kind)` where `option_assessment_id IS NULL AND kind <> 'ledger_part'` — **option** | `baseline_analysts`: two live attempts could store and apply a paper twice | may hold duplicates: the migration must count first and needs a rule (keep the newest is one) |
| 4 | `scoping_paper` | partial unique `(option_assessment_id, kind)` where `option_assessment_id IS NOT NULL` — **option** | `option_analysts`, same reason | as 3 |
| 5 | `scoping_paper` | unique on `(capability_run_id, md5((meta->'documents')::text))` where `kind = 'ledger_part'` — **option** | `measures_ledger` parts (`options_scoping/baseline/ledger.py:592-635`) | as 3 |
| 6 | `task_source_snapshot` | a walk column for the ingest claim, e.g. `ingested_by_capability_run_id` — **option** | so a rerun does not resend messages for documents an earlier attempt of the same walk queued. The alternative needs no schema: keep `ingested_by_run_id` and join it to `runs` | null on old rows; rule: treat null as "not owned by this walk" |

Items 3 to 5 guard against two live attempts of one step. One lease and one fence for a run and
its whole tree, checked inside every write transaction, removes that case. The plan should
choose one: the keys, or the fence alone. Item 2 is a convenience; joining through events works
without it.

**No schema item is needed for:** `toc_report` and `suggest` (their output becomes durable once
`component.completed` is in the step transaction); `classify` (existing `uq_scr_scope_source`);
`acquire` (a transaction advisory lock); the re-screen generation (kept in the scope context,
which is JSONB); `scoping_report` (`capability_run_id` already a column); the synthesise and
`write_sections` artefacts (`artefact.capability_run_id` already a column, set at
`evidence_search/synthesis/synthesise.py:5600-5605` and `options_scoping/reads/write.py:1254-1257`);
Theory of change skips (they read `toc.changed` events, which carry the step name, joined to
`runs`); a "cut" step attempt (`runs.status` has no check rule, `core/schema.py:598`).

**Steering reruns:** an artefact or result unique per walk would block a steering rerun of the
same step (§ 1.0). So no "one per walk" unique key is proposed for result tables.

### 2.2 Items owed by other sections (listed so the migration is written once)

| Table | Change | Section |
|---|---|---|
| `capability_run` | status check gains `queued` (`core/schema.py:1844-1848` today) | S1, § 4 |
| `capability_run` | partial unique on `task_id` where `parent_capability_run_id IS NULL AND status IN ('queued','running','paused')`; count breakers first | S1 |
| `capability_run` | the stop flag with a reason; the time a worker first claimed the run; lease owner and fence | S1, S2, § 4 |
| `capability_run` | rows a resumed parent restarts need the claim time to count a child's deadline (C4) | § 4 |

### 2.3 Tables filtered by `task_id` with no index that starts with it (contract D9)

Found by reading every table's indexes and keys from `core/schema.py`. D9 says an index is added
only where the query plan before and after shows it is used, so these are **candidates**.

| Table | A query that would use it |
|---|---|
| `artefact` | latest artefact of a task: `runtime/chat_context.py:217-222` |
| `capability_run` | `active_parentless_walk`: `api/routers/common.py:119-129` (the admission check of every start) |
| `characterisation_result` | `runtime/steering_bundles.py:153-158` (task + attempt id; its key starts with the scope) |
| `extraction_result` | `runtime/steering_bundles.py:722-727` |
| `grouping_result` | `runtime/steering_bundles.py:376-381` |
| `selection_result` | `runtime/steering_bundles.py:423-428` |
| `synthesis_result` | `runtime/baseline_gate.py:64-69` |
| `evidence_scope` | `searched_option_ids`: `runtime/option_search.py:533-545` (task + purpose) |
| `finding_reference_union` | `evidence_search/group/group.py:1183-1191` |
| `implementation_context_finding` | count per task: `api/read_models/repository.py:840-846` |
| `intervention_outcome_finding` | count per task: `api/read_models/repository.py:834-840` |
| `intervention_profile_record` | `api/read_models/repository.py:4872-4880` |
| `option_relation` | `api/read_models/repository.py:3914-3920` |
| `runs` | a walk's attempts: `runtime/continuation_state.py:165-172` (index 1 above may serve better) |
| `search_coverage_record` | `runtime/steering_bundles.py:180-186` |
| `source_appraisal_result` | join on task + document: `options_scoping/labels.py:163-170` |
| `source_classification_result` | join on task + document: `options_scoping/labels.py:153-160` |
| `source_tag` | documents of a theme: `api/read_models/repository.py:1286-1295` |
| `toc_item_evidence` | judged hashes per task: `api/routers/toc.py:253-261` |
| `toc_pathway_link` | `_steps`: `api/routers/toc.py:236-244` |

`conversation` has only a partial unique index on `task_id` (active Task Agent conversation);
a query for all of a task's conversations would not use it.

---

## 3. Shared code map for the short-transaction work

### 3.1 Which files each capability's steps pass through

| File | ES | Options | ToC | Why it is shared |
|---|---|---|---|---|
| `runtime/runner.py` | yes | yes | yes | the step frame (`:6119-6464`), the walk loop, fan-out triggers (`:1255-1441`), `_open_capability_run` (`:5794`), `_finish_run` (`:5873`) |
| `runtime/harness.py` | yes | yes | yes | `_run_scope_component` (`:226`), `_finish` (`:817`), every node, `run_harness` (`:959`) |
| `core/events.py` | yes | yes | yes | the one append |
| `runtime/progress.py` | yes (synthesise) | no | yes (`toc_report`) | `ProgressEmitter` |
| `runtime/continuation_state.py` | yes | yes | yes | A6 state rebuild |
| `runtime/option_search.py` | no (only ADD) | yes (LL, AP) | yes (item searches) | the fan-outs and joins |
| `runtime/assessment.py` | no | yes (AP) | no | option assessments |
| `runtime/walk_pool.py` | yes (`CLASSIFY_SLOTS`) | yes (pools, classify) | yes (item pool, classify) | process slots and pools |
| `evidence_search/sourcing/search_loop.py`, `acquire.py` | yes | yes (BL, LL, OW, OS, ADD) | yes (TI; seminal in `toc_select`) | `acquire` |
| `core/embeddings.py` | yes | through acquire | through acquire and `toc_select` | `embed_pending_chunks` (`:1081`) |
| `evidence_search/assess/screen.py` | yes | yes (BL, LL, ADD; `option_screen` imports one helper) | yes (`screen_in`) | screening |
| `evidence_search/assess/classify.py`, `appraise.py` | yes | yes | yes | classify, appraise |
| `evidence_search/sourcing/ingest_full_text.py`, `ingest_document.py`, `ingest_queue.py` | yes | yes (BL, OW; hosts `landed_reader`) | `inline_connect` only (`theory_of_change/check/judge.py:38`) | full text |
| `evidence_search/extract/extract.py` | yes | yes (`extract_interventions` in LL, ADD) | no | extraction |
| `evidence_search/synthesis/synthesis_tools.py` | yes (`borrowed_connection`, `:476`) | yes (`run_tool_loop` and types, `options_scoping/reads/analyst.py:29`) | no | the tool loop |
| `options_scoping/model_calls.py` (`call_with_retry`, `:38`) | no | yes | yes (`theory_of_change/check/shared.py:35`, discover, selecting, judge) | the call retry |
| `options_scoping/reads/first_read.py` | no | yes | no | but started from the ingest step (`runtime/harness.py:318-332`) |
| `evidence_search/corpus/characterise.py`, `select.py`, `group/group.py`, `synthesis/synthesise.py` | yes | no | no | ES only |
| `options_scoping/**` steps, `runtime/inherit.py` | no | yes | no | Options only |
| `theory_of_change/**`, `runtime/toc_plan.py` | no | no | yes | ToC only |

### 3.2 Proposal

**(a) The common step frame: one agent, changed in order, before any lane starts.**

1. `runtime/runner.py` — the step frame: the read transaction, the write transaction, the
   completion event in the write transaction, the directive written in T1 instead of a long row
   lock, the step-end state, and the fan-out triggers.
2. `runtime/harness.py` — how a step hands its writes to the final transaction; `_finish`.
3. `core/events.py` — the append retry with jitter (D6).
4. `runtime/progress.py` — the two users (synthesise, `toc_report`) need it unchanged in shape.
5. `runtime/continuation_state.py` — the step-end state reader (A6).
6. `runtime/option_search.py` and `runtime/assessment.py` — the joins and children (§ 4, C4).
   Both Options and ToC depend on them.
7. The shared Evidence search steps: `evidence_search/sourcing/search_loop.py`,
   `evidence_search/sourcing/acquire.py`, `core/embeddings.py`, `evidence_search/assess/screen.py`,
   `evidence_search/assess/classify.py`, `evidence_search/assess/appraise.py`,
   `evidence_search/sourcing/ingest_full_text.py`, `evidence_search/sourcing/ingest_document.py`,
   `evidence_search/sourcing/ingest_queue.py`, `evidence_search/extract/extract.py`.
8. `runtime/walk_pool.py` — only if the limiter work lands here at the same time.
9. The one migration file for every key and index in § 2.

Files this agent must **not** change, or must change only here: `options_scoping/model_calls.py`
and `evidence_search/synthesis/synthesis_tools.py` (both used by two lanes); `screen_in`'s and
`acquire_sources`'s signatures (called on conn by Theory of change).

**(b) Three lanes after that, no file in two lanes:**

| Lane | Files |
|---|---|
| Evidence search | `evidence_search/corpus/characterise.py`, `evidence_search/corpus/select.py`, `evidence_search/group/group.py`, `evidence_search/synthesis/synthesise.py` (the new read factory for the tools lives here, not in `synthesis_tools.py`) |
| Options scoping | `options_scoping/suggest/`, `longlist/`, `status/`, `option_profile/`, `constrain/`, `theme/`, `shortlist/`, `baseline/`, `assess/`, `reads/` (including `reads/first_read.py` and `reads/write.py`), `runtime/inherit.py`, `api/longlist_actions.py` (`_mark_added_status` only) |
| Theory of change | `theory_of_change/draft.py`, `store.py`, `seminal.py`, `report.py`, `review.py`, `theory_of_change/check/*`, `runtime/toc_plan.py` |

A clean three-way split exists only after (a). The files that force the order are:
`acquire.py` and `screen.py` (ToC calls them on conn); `ingest_full_text.py` (starts the Options
landed reader); `extract.py` (Options longlist); `option_search.py` and `assessment.py` (Options
and ToC joins); `runtime/progress.py` (ES and ToC); `model_calls.py` and `synthesis_tools.py`
(two lanes each, so neither lane may change them).

Not in any lane and still to be owned by the plan: `api/toc_start.py` (the queue, S1),
`api/routers/runs.py` and the other start surfaces (§ 7), and the D9 read models
(`api/read_models/repository.py`, `api/routers/tasks.py`).

---

## 4. Child walks

### 4.1 Today

| | Option searches (OS) | Option assessments (OW) | ToC item searches (TI) |
|---|---|---|---|
| Fan-out | `dispatch_option_searches`, `runtime/option_search.py:636` | `run_option_assessments`, `runtime/assessment.py:85` | `dispatch_toc_item_searches`, `runtime/option_search.py:787` |
| Child intent record | inserted in its own transaction by `run_child_search` (`option_search.py:275-288`) | same | same |
| Child walk row | **not written at start**. Written `running` only when a pool thread starts the child (`runtime/runner.py:5831-5844`) | same; the assessment row is attached then (`runner.py:5845-5853`, `assessment.py:242`) | same |
| Where the parent records its children | the fan-out's `run.started` event with `child_capability_run_ids`, written **after** every submit (`option_search.py:742-763`); read back by `dispatched_children` (`:605`) | same, stage `option_assessments` | same, one stage per fan-out |
| Pool | `option_search_pool` (`runtime/walk_pool.py:44`), width 10 | `assess_pool` (`:79`), width 5 | `toc_item_pool` (`:64`), width 8 |
| In-memory join state | `_futures`, `_abandoned`, `_progress_polls` (`option_search.py:129-133`); local `statuses`, `pending`, `cut` (`:925-928`); deadline from `time.monotonic()` (`:924`); a child with no row "ends" when its future is gone (`_ended`, `:1229-1234`) | same, plus the per-walk limit | same |
| Deadline counted from | the join (`:924`), timeout 1800 s (`:112`): pool wait counts | per walk: the child row's `started_at` (`_running_since_before`, `:1131-1144`): pool wait does not count. Whole wait: `ASSESS_WAIT_CEILING_S` from the join (`options_scoping/assess/limits.py:36`) | the join; `toc_join_timeout` (`option_search.py:782-784`) |
| How a child is stopped | `_interrupt_children` (`:1237`): cancel the future or add to `_abandoned`, then `_end_child` (`:400`) | same, plus `walk_cut_off` before each step (`:1147`, read at `runner.py:1228-1241`) and `child_walk_cut_off_before_commit` (`option_search.py:1174`, read at `runner.py:6296`) | same as OS |
| How the parent learns the result | the child row's status, polled | status, and the assessment row's state | status; later steps read the children's documents (`selecting.py` joins on `runs.capability_run_id`) |

### 4.2 What the rule changes, file by file

The rule under study: one lease and one fence for a run and its whole tree; child rows written
`queued` before any submit; a resumed parent restarts every child that is not terminal; the stop
flag replaces `_abandoned`.

| File | Function | Change |
|---|---|---|
| `runtime/option_search.py` | `run_child_search` (`:248`) | write the intent record **and** the child `capability_run` row (`queued`, parent set) in one transaction; then submit |
| | `_fan_out` (`:712`) | write the fan-out record in the same transaction as the child rows, before any submit; the "interrupt the ones started" path (`:764-768`) is no longer needed |
| | `dispatched_children` (`:605`) | can read child rows by parent instead of the event (inferred: the event can stay as history) |
| | `join_option_searches` (`:886`) | the deadline comes from stored times (each child's claim time; the ceiling from the parent's stored stage start); each poll also reads the parent's stop flag; no future checks |
| | `_ended` (`:1229`) | a child ends only at a terminal status; the future branch goes |
| | `_interrupt_children` (`:1237`), `abandon_children` (`:1266`), `end_if_abandoned` (`:1318`) | set the child's stop flag and end its row; `_abandoned` and `_futures` go |
| | `walk_cut_off` (`:1147`), `child_walk_cut_off_before_commit` (`:1174`) | read the stop flag; the before-commit check becomes the fence check of the root run |
| | `_start_progress_poll` / `_stop_progress_poll` (`:1048`, `:1119`) | rebuilt by whichever worker runs the join |
| `runtime/runner.py` | `_open_capability_run` (`:5794`) | for a child, move the existing `queued` row to `running` (an update, not an insert); keep the assessment attach in the same transaction or move it to the row's creation |
| | `_run_plan_impl` (`:990-1001`) | the `end_if_abandoned` check becomes "stop flag set" |
| | before-step checks (`:1228-1254`) | one read of the stop flag for every walk |
| | `_finish_run` (`:5873`, child cut-off at `:5943-5956`) | keep: a child stopped by its parent keeps the parent's record |
| | `run_plan` except (`:1974-1986`) | abandoning children becomes setting their stop flags |
| `runtime/assessment.py` | `run_option_assessments` (`:85`) | the queued assessment rows and child rows are written together before submit; `attach_walk` (`:242`) can move to child-row creation; post-join failures (`:201-230`) unchanged |
| `runtime/walk_pool.py` | the three pools (`:44`, `:64`, `:79`) | stay as the width inside the worker that holds the tree |
| `api/continuation.py` | `startup_sweep` (`:623`), `mark_interrupted_best_effort` (`:584`) | children follow the root's lease, so neither looks at child rows on their own (inferred) |
| `api/longlist_actions.py` | `add_option` → `run_option_search(parent=None)` (`:625`) | ADD is parentless: it becomes a `queued` run in the one queue, not a child |

### 4.3 Restart from the child's own last step, or from its start

| Child kind | Steps | Restart point |
|---|---|---|
| Option search (OS) | `acquire` only | from the start. One step, so the same thing. Safe once `acquire` is rerun-safe (§ 1.1) |
| ToC item search (TI) | `acquire` only | from the start, as OS |
| Option walk (OW) | 13 steps | from its own last finished step is possible once the step-end state is stored for every walk (A6). Most of its steps already skip saved work (`stored_for_option`, `options_scoping/assess/store.py:191`), and the assessment row's state (`move_state`, `:113`) records progress. A restart from the start also works and repays only the unsaved calls **(inferred)** |

Note: child walks never pause (`unattended_plan`, `runtime/option_search.py:310-338`), so
`continuation_state.build` has never run on one.

---

## 5. After-commit work

The only work between a step's commit and its `component.completed` is the synthesise summary
pass (`runtime/runner.py:6300-6340`).

What it does (`write_summaries_after_commit`, `evidence_search/synthesis/synthesise.py:6337-6514`):

- Reads the saved result by the **attempt** id (`_summary_source`, `:6531-6565`) and each block's
  prose and notes (`:6568`).
- Per block: one writer call and judge calls; after two provider failures in a row it stops
  calling (`:6418-6430`).
- One artefact-level summary.
- Writes each block's and the artefact's `summary` and `summary_status`, each in its own short
  transaction (`_persist_summary_status`, `:6761-6776`).
- Writes the accounting into `synthesis_result.synthesis_provenance` by attempt id
  (`_persist_summary_provenance`, `:6813-6835`).
- Publishes live progress lines.
- Any failure is logged and swallowed (`runner.py:6333-6340`).

What it adds to the `component.completed` payload (`runner.py:6322-6332`):

- `usage_totals` is replaced by the step's usage **plus** the summary usage.
- `summary_usage_totals` is added. No reader of this key was found outside the runner.
- Because `component.timing` reads usage from the completion event (`runner.py:6421-6426`), the
  merged usage also reaches the timing event.

Options for putting `component.completed` in the step's transaction:

1. Make the summary pass its own step after `synthesise`, with its own attempt, its own
   completion event and its own usage. Rerun-safe because each block's status is saved on its own.
2. Run the summary pass inside `synthesise` before the final write, with no connection held:
   summarise from the prose in memory, then write artefact, blocks, summaries, result and the
   completion event in one short transaction.
3. Keep it after the commit, record its usage on a separate event, and have a resumed walk finish
   any block whose `summary_status` is still empty.

---

## 6. Step attempts

How the counters come from rows today:

| Item | Live walk | Rebuilt walk (`runtime/continuation_state.py:104`) |
|---|---|---|
| Retry counter | **memory only**: the local `attempts` list (`runtime/runner.py:1626-1655`). A resume starts a fresh count | not rebuilt |
| `successful_runs` | set when an attempt succeeds (`runner.py:1663`) | latest attempt per step by `run.started` order whose `runs.status = 'succeeded'` (`continuation_state.py:213-241`) |
| `attempted_runs` | `runner.py:1660` | latest attempt per registry step (`:242-244`) |
| `flagged_events` (`retrying`, `retried`, `failed`, `degraded`, `skipped`) | appended in memory (`runner.py:1648-1688`, `:1796-1803`) | **from the park snapshot only** (`:211`); no row derivation |
| `blocked_discretionary` | set on a failed discretionary step (`runner.py:1858`) and on skips (`:1550`) | every discretionary step whose latest attempt is not `succeeded` (`:254-262`), plus skipped outcomes from the snapshot (`:263-265`) |

What a cut attempt (open, then closed by a resume) needs:

- A status that is not `succeeded` and not `failed`, for example `cut`. `runs.status` has no
  check rule (`core/schema.py:598`), so no schema item is needed. `TERMINAL_RUN_STATUSES`
  (`runtime/runner.py:192`) must learn it.
- The rebuild must ignore `cut` attempts when it picks the latest attempt per step. Today
  `continuation_state.py:229-236` takes the latest by `run.started` order whatever its status, so
  a `cut` latest attempt of a discretionary step would enter `blocked_discretionary` (`:255-262`).
- If the plan derives the retry counter from rows, it must count only `failed` attempts.
- The backstop (`_record_failure_backstop`, `runner.py:6544`) must not be used for this: it
  appends `component.failed` and `run.failed` and marks the attempt failed.
- An event that ends the stage's "started" row. The stream maps only `run.started`,
  `component.completed`, `component.failed` and `component.skipped` to stage frames
  (`api/routers/sse.py:266-268`). `walk_stages` replaces the latest open "started" entry of a
  stage (`:347-360`), so a cut attempt's entry stays "started" for ever once a newer attempt
  starts. `component.failed` would show the step as failed. Options, one line each:
  1. A new event (for example `component.cut`) mapped to a new frame or a new status on the stage
     frame (a public interface change).
  2. No new frame: `walk_stages` and the live store drop a "started" entry whose attempt is `cut`
     (needs the attempt status on the frame path).
  3. The resume reuses the cut attempt's `run_id` for its rerun, so no second "started" entry
     exists (conflicts with "a new `run_id` per attempt").
- The frontend's replacement of a started stage (`replaceStartedStage`) must follow the choice.

---

## 7. Every place that starts a walk

"Read" = opened while writing this annex. "Report" = taken from `research/lane-starts.md` and not
re-read line by line.

| # | Surface | Entry (file:line) | Function that starts the walk | Admission checks | Passed in memory | Source |
|---|---|---|---|---|---|---|
| 1 | Start button | `api/routers/runs.py:435` `create_run` | `executor.submit(_dispatch_run)` `:505`; waits for the row `:518` | under `_dispatch_lock` (`:66`), one transaction: access with row lock `:457`; `run_active` (active parentless walk or in-memory reservation) `:465`; `capacity` `:467`; `user_capacity` `:469-475`; no approved plan (400) `:476-478`; `plan_stale` `:482-500` | engine, task, capability, plan row, backends, user id, minted walk id `:504`, executor, user cap | Read |
| 2 | Theory of change draft then check | inside `_dispatch_run` `runs.py:247-253` | `run_toc_sequence` `api/toc_start.py:288`, inline `run_plan` on the same thread; its `admit_and_mint` `api/toc_start.py:179` | `run_active` (parentless only, no reservation), no plan; no capacity | engine, first outcome, backends | Read (call site); Report (checks inside) |
| 3 | Follow-on longlist (unattended baseline) | `runs.py:237-246` | `_run_follow_on_longlist` `:315`, inline `run_plan` `:344` | `admit_and_mint(check_capacity=False)` `api/longlist_start.py:144` (checks under the lock `:195-252`); no capacity, no user cap | engine, task, capability, backends | Read |
| 4 | Follow-on assessment (unattended longlist or shortlist) | `runs.py:283-299`, after the reservation is given back | `follow_on_assessment` `api/assessment_start.py:407` → `open_assessment_walk(await_run=False)` `:469` | full assessment admission, including capacity (`_admit` `:183-245`) | engine, ended outcome, backends, executor, user id, user cap | Read |
| 5 | Queued Theory of change check (taken when a walk ends) | `runs.py:263-282` | `take_queued_check` `api/toc_start.py:503`, then a recursive inline `_dispatch_run` `runs.py:303` | none: no capacity, no user cap, no active-walk check | scope id, plan row and user from the queued event | Read |
| 6 | Theory of change check routes: `POST …/toc/check` `api/routers/toc.py:1021`; `…/links/{id}/studies` `:1079`; `…/check/full` `:1250`; `…/report/update` `:1410` | `_start_check` `toc.py:778` | `start_toc_check` `runs.py:635` → `queue_check` `:671` (a walk is active) or `executor.submit(_dispatch_run)` `:701` | under the lock: no plan (400) `:666-668`; active parentless walk or reservation → queue `:669-679`; `capacity` `:680`; `user_capacity` `:682-689` | engine, task, links, mode, studies, user, settings, executor, backends; no user cap passed to `_dispatch_run` | Read |
| 7 | Confirm-baseline card | `api/routers/task_agent.py:2120` | `open_longlist_walk` `:2281` (`api/longlist_start.py:288`) | first transaction: capability (422), `run_active` parentless only `:2160-2172`, then a new plan version commits; then the longlist admission (`longlist_start.py:195-252`): `not_scoping`, `run_active` with reservation, `capacity`, `user_capacity`, `no_plan`, plan checks | engine, plan row, backends, executor, user, user cap | Read |
| 8 | Shortlist after a plan change (`PATCH …/plan`) | `task_agent.py:1798`, `:1899` | `_open_shortlist_after_patch` `:1912` → `open_shortlist_walk` (`api/longlist_start.py:454`) | longlist admission plus shortlist refusals (`longlist_start.py:387-447`); a refusal is only logged | as 7 | Read |
| 9 | Suggest more (shortlist) | `api/routers/longlist.py:309` | `open_shortlist_walk` `:333` | as 8 | as 7 | Read |
| 10 | Assess these options | `longlist.py:347` | `open_assessment_walk` `:373` (`api/assessment_start.py:317`, submit `:374`) | `_admit` `assessment_start.py:183-245`: `not_scoping`, `run_active` (parentless, reservation, children, minted-not-opened), `capacity`, `user_capacity`, `no_plan`, option counts | engine, backends, executor, user, user cap | Read (call); Report (each `run_active` part) |
| 11 | Rewrite the report (Options) | `longlist.py:436` | `open_assessment_walk` `:462` (report only) | as 10, plus nothing to rewrite / options not assessed | as 10 | Read (call); Report (extra refusals) |
| 12 | Add an option (button) | `longlist.py:149` | `add_option` `:187` → `run_option_search(parent=None)` `api/longlist_actions.py:625` | under the lock and `task_lock`: `admit_longlist_action` (`not_scoping`, `run_active` with reservation); **no capacity, no user cap**; reservation marked as a search (`longlist_actions.py:622-623`) | engine, option, design, backends, user | Read |
| 13 | Task Agent turn: gate decision opens the longlist | `task_agent.py:1069` route; `_dispatch_gate_turn` `:797` (called `:1159`) | `_open_follow_on_longlist` `:910`, `:984` → `open_longlist_walk` `:1008` | in-memory per-task turn lock (`:185`); phase one (`:606`, report); then as 7; a refusal becomes the reply | engine, plan row of the gate's walk, backends, executor, user, user cap | Read |
| 14 | Task Agent turn: gate decision continues the paused walk | `task_agent.py:955` | `_resume_walk` `:1023` → `claim_continuation` `:1039` → `executor.submit(execute_claimed)` `:1044` | the claim only (`api/continuation.py:428`: task row lock, status must be `paused`); **no capacity** | engine, walk id, backends, **agent**, user | Read |
| 15 | Task Agent turn: longlist verb *assess* | `task_agent.py:1189` → `dispatch_longlist_turn` `api/longlist_turns.py:502` | `_apply` `:797` → `_apply_assess` `:818`, `:962` → `open_assessment_walk` `:1010` | as 10; a refusal becomes the reply | as 10 | Read |
| 16 | Task Agent turn: longlist verb *add* | `api/longlist_turns.py:895` `_apply_add` | `add_option` `:937` | as 12 | as 12, plus the commit hook that consumes the pending action | Read |
| 17 | Check-in card answer | `api/routers/check_ins.py:190` | follow-on: `open_longlist_walk(await_run=False)` `:260`; continuation: `claim_continuation` `:275` → `executor.submit(execute_claimed)` `:281` | access; the answer's own checks (`answer_check_in`); longlist as 7 (refusal logged `:272`); the claim has **no capacity** | engine, walk id, backends, agent, user; user cap for the longlist | Read |
| 18 | Check-in free-text confirm | `check_ins.py:216` (`confirm_free_text`) | same tail as 17 (`:246-289`) | the compile token (in-memory cache, report) | as 17 | Read |
| 19 | Process start | `api/app.py:493` `startup_sweep` (`api/continuation.py:623`) | `executor.submit(_claim_and_execute)` `app.py:495` (claim first) and `:507` (already claimed); body `app.py:657` | the sweep interrupts other `running` walks; the claim as 14 | engine, task, walk id, ingest mode and queue address; backends and agent built in the body (`app.py:689-693`) | Read |
| 20 | Theory of change review (not a walk; uses the walk executor) | `api/routers/toc.py:1294` | `executor.submit(review)` `:1323` | write access only; not counted by `executor_full` | closure over engine, task, backend, user | Read |

Checked and found to start no walk: the Task Agent planner turn (`task_agent.py:1224-1294`
path; no opener is called), the gate turn that carries new text into the planner
(`task_agent.py:938`), and the chat conversations (`api/conversations.py`, `api/chat_turns.py`;
no opener is called). Found by searching every call of the openers and every
`executor.submit` in `api/`.

---

## 8. Reuse table

| New thing | Existing code to reuse | How |
|---|---|---|
| Claim of a queued run | `claim_continuation`, `api/continuation.py:428` | already a row-locked status flip plus a claim event; grow it to `queued → running` with owner and fence |
| End a run whose lease ran out | `mark_interrupted_best_effort`, `api/continuation.py:584`; `_end_child`, `runtime/option_search.py:400`; `_fail_assessment_rows`, `api/continuation.py:567` | the same end, event and assessment-row failure; the lease scan replaces the startup classification (`startup_sweep` `:623`, `_claimed_without_progress` `:698`) |
| Worker body | `_claim_and_execute`, `api/app.py:657`; `execute_claimed`, `api/routers/check_ins.py:142`; `_dispatch_run`, `api/routers/runs.py:161`; `runner_backends_for`, `api/deps.py:264` | `_claim_and_execute` already builds backends with no request |
| Worker mode switch | `IngestMode`, `api/settings.py:16`; `ingest_mode_from_env`, `:258`; `build_queue_client`, `evidence_search/sourcing/ingest_queue.py:385`; `with_ingest_queue`, `runtime/runner.py:398` | the same literal-type setting read from the environment |
| Fan-out helper | `_map_traced`, `theory_of_change/check/shared.py:381` (pool, results in order, an `on_done` hook); `submit_with_context`, `core/tracing.py:55` | lift `_map_traced` to a shared module and put the limiter around each call |
| Pacer | `_SharedPacer`, `evidence_search/sourcing/search_live.py:336-352` | one process-wide pacer per provider key |
| Limiter home | `runtime/walk_pool.py` (`CLASSIFY_SLOTS` `:39`, pools `:44`, `:64`, `:79`) | where process-wide slots already live |
| Listener registry | `TickHub`, `core/liveness.py:441`; `subscribe` `:481`; `unsubscribe` `:527`; delivery through `call_soon_threadsafe` `:1251-1253` | the same per-task subscriber lists for the notice dispatcher |
| Job shape | `/toc/review`, `api/routers/toc.py:1294-1323` (started and finished events and a background job); the Task Agent turn row `task_agent_transcript`, `core/schema.py:1764` (`status` pending/completed/failed `:1782`, unique client turn id `:1785`) | the review gives the event pair; the turn row gives a stored status and result |
| Session advisory lock on its own connection | `ops/sweep.py:102-113` (`pg_try_advisory_lock` on an AUTOCOMMIT connection, unlocked in `finally`) | the pattern for a lock held across work but outside its transaction (for example a migration lease, with its own key) |
| Transaction advisory lock | `api/chat_turns.py:225-227`; `ops/features.py:159`; `evidence_search/extract/extract.py:1413-1416` | `pg_advisory_xact_lock(hashtext(…))` held to the end of the transaction |
| Per-user lock | `api/chat_turns.py:225-227` (`hashtext(user_id)`) | the per-person limit check inside the insert transaction |
| Per-task lock | `task_lock`, `api/locks.py:13` | `SELECT … FOR UPDATE` on the task row |
| A fence that already works across processes | `_run_minted_not_opened`, `api/assessment_start.py:137` | a database read instead of an in-memory set |
| Metrics module | none exists | — |

---

## 9. Where earlier notes and the code differ

| Note | Note says | Code says |
|---|---|---|
| plan review, finding 16 | the turn table is `task_agent_turn`, `core/schema.py:1775-1790` | the table is `task_agent_transcript`, `core/schema.py:1764` |
| `lane-starts.md` § 1 | `admit_and_mint` at `longlist_start.py:195-252` | defined at `api/longlist_start.py:144`; `:195-252` is its locked body |
| `plan-ground-runner.md` § 5 | `open_longlist_walk` at `longlist_start.py:279` | `api/longlist_start.py:288` |
| `plan-ground-steps-evidence-search.md` | retracted rows at `screen.py:683-713` | `_exclude_retracted_docs` defined at `evidence_search/assess/screen.py:656`, called at `:745` |
| `plan-ground-steps-toc.md` | seminal lookup in the check folder | `theory_of_change/seminal.py:51` |
| `lane-limits.md`, plan review | fan-out helper at `shared.py:404-415` | `_map_traced` starts at `theory_of_change/check/shared.py:381`; `:404-412` is its body |
| all notes | "skip by walk" as one key | steering reruns run a step again inside the same walk (`runtime/runner.py:4007`, `:4456`), so the key must name the step slot (§ 1.0) |
| all notes | skips "join through `runs.capability_run_id`" | `runs` has no index on that column and no step column (`core/schema.py:593-616`) |
| `plan-ground-runner.md` § 2 | retry counter rebuilt from attempt rows | the retry counter is memory only (`runtime/runner.py:1626`); `build` does not rebuild it |
| — | — | `artefact` already has `capability_run_id` (`core/schema.py:480` table), set by synthesise and `write_sections` |

## 10. What this annex does not settle

- The step-slot key for "skip by walk" (walk + step, with steering reruns excluded): the plan
  must pick one (§ 2, item 2).
- Whether the unique keys of § 2 items 3 to 5 are wanted, or the fence alone.
- The cut-attempt event and frame (§ 6): a public interface choice.
- Where the summary pass goes (§ 5).
- The Theory of change `admit_and_mint` checks and the assessment `run_active` parts were taken
  from `lane-starts.md`, not re-read.
- No test or query plan was run. The D9 list is candidates only.

## 11. Places that list the active run statuses by hand (add queued to each)

A "walk" is one run of a capability. Today the active statuses are `running` and `paused`. Each
place below holds a hard-coded set of run statuses. Each one must learn `queued`. Paths are
under `backend/src/policy_atlas/`. Every line was opened and confirmed on the current branch.

| # | File:line | What it does there |
|---|---|---|
| 1 | `api/routers/common.py:64` | `ACTIVE_WALK_STATUSES`: the shared "walk still going" set that the admission checks and `active_run` read |
| 2 | `api/assessment_start.py:175` | `_assessment_walk_active`: is an assessment walk going for the task |
| 3 | `api/chat_turns.py:247` | `_phase_one_turn`: finds the active walk when a chat turn starts |
| 4 | `api/routers/toc.py:186` | `check_status`: maps a Theory of change check walk to its status |
| 5 | `api/routers/tasks.py:635` | `archive_task_route`: refuses to archive while the latest run is active |
| 6 | `api/routers/projects.py:566` | `_run_active`: is a run active for the task |
| 7 | `api/routers/task_agent.py:1838` | `patch_plan`: finds an active walk before a plan change |
| 8 | `api/read_models/repository.py:4357` | `_added_searches`: skips walks that are not active |
| 9 | `runtime/runner.py:5946` | `_finish_run`: skips ending a walk that is not active |
| 10 | `runtime/task_agent_scoping.py:228` | `baseline_built_from`: excludes walks that are not active |
| 11 | `runtime/option_search.py:414` | `_end_child`: ends a child walk only while it is active |
| 12 | `runtime/option_search.py:1141` | `_running_since_before`: finds an active walk started before a time |
| 13 | `runtime/option_search.py:1171` | `walk_cut_off`: a walk that is not active counts as cut off |
| 14 | `runtime/option_search.py:1226` | `child_walk_cut_off_before_commit`: same test before a child commits |
| 15 | `api/routers/sse.py:407-410` | the frame filter: only the seven known statuses become a `run.status` frame (the set also lacks `queued`) |
| 16 | `core/schema.py:1845` | database check `ck_capr_status`: lists the seven allowed statuses (needs a migration) |

Notes:
- Row 15 and row 16 list all seven statuses, not only the two active ones. Both still need `queued`.
- `api/longlist_start.py:569`, `api/routers/common.py:127,537,864` and `runtime/task_agent_scoping.py:168` use the shared constant, so they follow row 1. They are not counted above.
- Count check: the source note listed 14 hand-written places plus the frame filter (15). The database check (row 16) is the sixteenth.

## 12. Read-only queries to count old-shape data before the first deploy

A person runs these against staging and production; they change nothing.

These count what a running system of today's release holds, so the new shape can take it over.
"Walk" means one run of a capability. "Parentless" means a walk with no parent walk.

1. **Walks running.** Count by capability and whether the walk is parentless.
```sql
SELECT capability, parent_capability_run_id IS NULL AS parentless, count(*)
FROM capability_run WHERE status = 'running' GROUP BY 1, 2;
```

2. **Walks paused.** Count by capability, how many have no saved snapshot, and the oldest start.
```sql
SELECT cr.capability, count(*) AS paused,
       count(*) FILTER (WHERE NOT EXISTS (
         SELECT 1 FROM event_log e WHERE e.task_id = cr.task_id
           AND e.event_type = 'run.parked'
           AND e.payload->>'capability_run_id' = cr.capability_run_id::text)) AS no_snapshot,
       min(cr.started_at) AS oldest
FROM capability_run cr WHERE cr.status = 'paused' GROUP BY 1;
```

3. **Child walks in progress.** Count by child status and parent status.
```sql
SELECT c.status, p.status AS parent_status, count(*)
FROM capability_run c
JOIN capability_run p ON p.capability_run_id = c.parent_capability_run_id
WHERE c.status IN ('running', 'paused') GROUP BY 1, 2;
```

4. **Queued Theory of change checks kept as events.** Count per task of checks queued and not yet taken.
```sql
SELECT q.task_id, count(*) AS untaken
FROM event_log q
WHERE q.event_type = 'toc.check_queued'
  AND NOT EXISTS (
    SELECT 1 FROM event_log d, jsonb_array_elements_text(d.payload->'sequences') s(seq)
    WHERE d.task_id = q.task_id AND d.event_type = 'toc.check_dequeued'
      AND s.seq::bigint = q.sequence)
GROUP BY q.task_id;
```

5. **Continuation requests nobody claimed.** Count by the status of the walk they point at. Only rows with status `paused` are live.
```sql
SELECT cr.status, count(*)
FROM event_log r
JOIN capability_run cr ON cr.task_id = r.task_id
 AND cr.capability_run_id = (r.payload->>'capability_run_id')::uuid
WHERE r.event_type = 'continuation.requested'
  AND NOT EXISTS (SELECT 1 FROM event_log c
                  WHERE c.task_id = r.task_id AND c.event_type = 'continuation.claimed'
                    AND c.payload->>'requested_event_id' = r.event_id::text)
GROUP BY cr.status;
```

6. **Walks claimed with no progress.** The source (`research/plan-facts-interfaces.md` § 7)
   gives no query for this case. It describes it only in prose: a claimed continuation with no
   progress, which today's start-up sweep re-runs. Not copied; the build writes this query.

7. **Assessment intents minted and not opened.** List evidence scopes of purpose `assessment` with no walk, then count assessment rows still `queued` with no walk. These are two queries.
```sql
SELECT es.task_id, es.evidence_scope_id, es.created_at
FROM evidence_scope es
WHERE es.purpose = 'assessment' AND es.context->'option_assessment_id' IS NULL
  AND NOT EXISTS (SELECT 1 FROM capability_run cr
                  WHERE cr.task_id = es.task_id AND cr.evidence_scope_id = es.evidence_scope_id)
  AND es.created_at > now() - interval '1 day';
SELECT count(*) FROM option_assessment WHERE state = 'queued' AND capability_run_id IS NULL;
```

8. **Pending chat and Task Agent turns.** Both expire after 10 minutes on the next touch.
```sql
SELECT 'chat_turn' AS t, count(*) FROM chat_turn WHERE status = 'pending'
UNION ALL
SELECT 'task_agent_transcript', count(*) FROM task_agent_transcript WHERE status = 'pending';
```

9. **Tasks with two active parentless walks.** Should be none.
```sql
SELECT task_id, count(*), array_agg(status ORDER BY started_at)
FROM capability_run
WHERE parent_capability_run_id IS NULL AND status IN ('running', 'paused')
GROUP BY task_id HAVING count(*) > 1;
```

## 13. Model call sites and their output caps today

The cap is the largest answer length (`max_tokens` / `max_output_tokens`) one call may ask for.
It is a Python constant at each site, not a setting in `model_routes.toml`. "No cap" means the
site sets none, so the provider default applies, and the build must add one. Files are under
`backend/src/policy_atlas/`. The step names and model tiers come from the `[steps]` table in
`model_routes.toml`. Where one row covers several steps, they are listed in the same order as
the caps. A step marked "(inferred)" was matched by name, not confirmed in the code.

IOF and ICF are the two extraction schemas: intervention outcome findings and implementation context findings (the tables `intervention_outcome_finding` and `implementation_context_finding`).

Fill the last two columns during the build. "Largest measured output" is the longest answer seen
in the measuring run. "New cap" is the cap the build sets.

| Call site (file:line) | Step | Model tier | Today's cap | Largest measured output | New cap |
|---|---|---|---|---|---|
| `evidence_search/assess/screen_prompt.py:62` (Evidence search screen) | `screen_abstract`, `screen_full` | fast | 2_048 | | |
| `assess/classify_prompt.py:58` (Evidence search classify) | `classify_document` | fast | 8_192 | | |
| `extract/iof_prompt.py:57` (extract, IOF) | `extract_iof_findings` | fast | 32_768 | | |
| `extract/icf_prompt.py:43` (extract, ICF) | `extract_icf_findings` | fast | 32_768 | | |
| `extract/interventions_prompt.py:59` (interventions) | `extract_interventions` | fast | 8_192 | | |
| `extract/finding_vetter.py:58,220` (finding vetter / ICF vetter) | `extract_vet_iof_findings` / `extract_vet_icf_findings` | fast / fast | 32_768 / 32_768 | | |
| `extract/relevance_prompt.py:36` (relevance) | `extract_annotate_relevance` | fast | 4_096 | | |
| `sourcing/search_prompts.py:85` (search generation) | `search_generate_queries` | fast | 8_192 | | |
| `synthesis_backend.py` (synthesis) | `synthesise_*` (inferred) | standard (mostly) | no cap | | |
| `ranking.py` (ranking, select) | `select_rerank` (inferred) | fast | no cap | | |
| `grounding_judge.py` (grounding judge) | `judge_grounding` | fast | no cap | | |
| `group_clustering.py` (group clustering) | `group_discover`, `group_assign` (inferred) | fast | no cap | | |
| Evidence search theme grouping | `characterise_discover`, `characterise_assign` (inferred) | fast | no cap | | |
| `runtime/agent_prompt.py:46-48` (router / watch decision / watch triage) | `agent_route` / `agent_decide` / `agent_triage` | standard / standard / fast | 8_192 / 8_192 / 1_024 | | |
| `runtime/title_prompt.py:25` (title) | `task_title`, `chat_title` | fast | 64 | | |
| `gate_sort_prompt.py:25`; `longlist_verbs_prompt.py:26` (gate sort / longlist verbs) | `agent_gate_sort` / `agent_longlist_sort` | fast / fast | 1_024 / 1_024 | | |
| `option_design_prompt.py:28` (option design) | `agent_option_design` | standard | 4_096 | | |
| `task_agent_prompt.py:54`; `task_agent_scoping_prompt.py:67`; `task_agent_toc_prompt.py:35` (planner / scoping agent / Theory of change agent) | `task_agent_turn` / `task_agent_scoping_turn` / `task_agent_toc` | standard / standard / standard | 16_384 / 18_432 / 16_384 | | |
| `runtime/chat_prompt.py:31` (chat) | `chat` | standard | 4_096 | | |
| `suggest/suggest_prompt.py:43` (suggest) | `agent_suggest` (inferred) | standard | 16_384 | | |
| `longlist/longlist_cluster_prompt.py:43-44` (longlist discovery / assignment) | `longlist_discover` / `longlist_assign` | frontier / fast | 16_384 / 16_384 | | |
| `theme/theme_prompt.py:19` (theme) | `longlist_themes` (inferred) | standard | 8_192 | | |
| `lever_typing_prompt.py:40`; `option_profile_prompt.py:36`; `place_sentences_prompt.py:43`; `scoping_backend.py:166` (lever typing / option profile / place sentences / folding) | `longlist_type` / `option_profile_*` / `option_profile_place_sentences` / `option_profile_fold` | fast / standard / fast / fast | 16_384 / 18_432 / 8_192 / 16_000 | | |
| `constrain/constrain_prompt.py:53-55` (constrain / distinct / authority) | `longlist_constrain` / `longlist_distinct` / `longlist_authority` | standard each | 18_432 each | | |
| `shortlist_prompt.py:27`; `shortlist_note_prompt.py:21` (shortlist / note) | `longlist_shortlist` / `shortlist_note` | frontier / standard | 4_096 / 400 | | |
| `status/longlist_status_prompt.py:21` (longlist status) | `longlist_status` | standard | 8_000 | | |
| `reads/first_read_prompt.py:21` (first read) | `first_read` | fast | 24_000 | | |
| `reads/analyst_prompt.py:22` (analyst, baseline and option; `reads_backend.py:359`) | `baseline_analyst` / `option_analyst` | standard / standard | 16_000 | | |
| `reads/repair_prompt.py:21` (written repair) | `baseline_write_repair` (inferred) | standard | 8_000 | | |
| `baseline/search_plan_prompt.py:21`; `ledger_prompt.py:22`; `write_prompt.py:19` (baseline search plan / ledger / write) | `baseline_search_plan` / `measures_ledger_part`, `measures_ledger_merge` (inferred) / `baseline_write` | standard / standard / frontier | 6_000 / 16_000 / 32_000 | | |
| `assess/*_prompt.py` (option search plan, line 23 / screen, 19 / scheme ledger, 20 / map, 20 / placement, 21 / chain repair, 20 / page, 23 / preferences, 19 / report, 24) | `option_search_plan` / `option_screen` / `scheme_ledger` / `option_map` / `option_placement` / `option_chain_repair` / `page_write` / `option_preferences` / `scoping_report` | standard / fast / standard / standard / standard / standard / standard / standard / frontier | 8_000 / 6_000 / 16_000 / 12_000 / 8_000 / 4_000 / 32_000 / 3_000 / 32_000 | | |
| `theory_of_change/draft_prompt.py:29`; `import_prompt.py:28`; `review_prompt.py:24`; `plausibility_prompt.py:40`; `report_prompt.py:29` (Theory of change draft / import / review / plausibility / report) | `toc_draft` / `toc_import` / `toc_review` / `toc_sense_check` (inferred) / `toc_report` | frontier / frontier / frontier / standard / frontier | 32_000 / 16_000 / 8_000 / 4_000 / 12_000 | | |
| `theory_of_change/check/*_prompt.py` (discover / consolidate / merge / pick / judge / figures / choose / summary) | `toc_discover` / (not confirmed) / `toc_merge` / `toc_pick` / `toc_judge` / `toc_figures` / `toc_choose` / `toc_summarise` | standard / not confirmed / frontier / fast / standard / fast / frontier / standard | 12_000 / 12_000 / 16_000 / 4_000 / 4_000 / 4_000 / 12_000 / 24_000 | | |

Pass-through sites: the caller chooses the cap. They are `agent_backend.py:635`,
`scoping_backend.py:530`, `reads_backend.py:301`, `write.py:1200`, the Theory of change
`backend.py:369,715`, `chat_backend_openai.py:157-358`, and `task_agent.py:282,390`
(`profile.max_output_tokens`).

Where output tokens are recorded today: each model call is logged to Langfuse (the trace viewer)
with its output token count, grouped by step name. Each component run also stores a total, but
not the largest single answer.

## 14. Removal of the V2 stack: the steps a person runs

No agent runs these steps. A person runs each one.

Run on the staging account only. Names come from `research/old-stack-inventory.md`; `<acct>` is
the account id and `<V2 repo>` is the old project's repository.

Before step 1 and after the last, record the daily cost:
`aws ce get-cost-and-usage --time-period Start=…,End=… --granularity DAILY --metrics UnblendedCost`.
Before every step, check that v3 is healthy: `curl -sf https://api.v3.policyatlas.uk/readyz`.

| # | Step | Check before | Do | Check after |
|---|---|---|---|---|
| 1 | Turn off the V2 workflows | `gh workflow list -R <V2 repo>` shows both deploy workflows active | `gh workflow disable` each | both show `disabled_manually` |
| 2 | QuickSight data source and network connections | `aws quicksight list-data-sources --aws-account-id <acct>` (one); `list-vpc-connections` (two); `describe-network-interfaces --filters Name=vpc-id,Values=<v3 vpc>` shows their 6 interfaces | delete the data source, then both VPC connections | lists empty; the 6 interfaces gone |
| 3 | QuickSight termination protection and subscription | `aws quicksight describe-account-settings` (`TerminationProtectionEnabled: true`); `list-users --namespace default` (3) | `update-account-settings --no-termination-protection-enabled`; `delete-account-subscription`; then `aws iam get-role aws-quicksight-service-role-v0` and delete the role | `describe-account-subscription` shows it unsubscribed |
| 4 | Save data | `aws rds describe-db-clusters --db-cluster-identifier policy-atlas-db-cluster` (available) | `create-db-cluster-snapshot` (named) | snapshot `available` |
| 5 | Terminate the hand-made `t2.medium` server (it blocks stack deletion) | `describe-instances --instance-ids <id>` (running; no IAM profile) | terminate it | `terminated`; `describe-network-interfaces` on its security group is empty |
| 6 | Delete `PolicyAtlasStack` | `describe-stacks --stack-name PolicyAtlasStack`; `list-stack-resources` shows no `PaV3` / `_v3` names; `aws cloudformation list-imports` shows none | `delete-stack` | `DELETE_COMPLETE`; v3 `/readyz` returns 200 |
| 7 | Delete `DatabaseStack` | cluster `DeletionProtection: false`; stack deletion rule is Snapshot | `delete-stack` | `DELETE_COMPLETE`; `describe-db-cluster-snapshots` shows the final snapshot; v3 healthy |
| 8 | Delete `NetworkStack` | `describe-network-interfaces --filters Name=vpc-id,Values=<V2 vpc>` shows only stack-owned interfaces | `delete-stack` | `DELETE_COMPLETE`; `describe-vpcs` shows only v3's VPC (and any default); v3 healthy |
| 9 | Leftovers (closed list): for each, check it exists and is V2's, delete, confirm gone | the 19 old snapshots (`describe-db-cluster-snapshots --snapshot-type manual`, `describe-db-snapshots --snapshot-type manual`); ECR (container image store) `policy-atlas/repo` (`describe-repositories`); the hand-made Cognito (sign-in service) user pool (`describe-user-pool`); the retained log groups (`describe-log-groups --log-group-name-prefix /policy_atlas/`, `/aws/lambda/DatabaseStack-`, `/aws/lambda/NetworkStack-`); two SSM (Systems Manager) parameters (`get-parameter /policy_atlas/frontend/…`) | delete each; for the Cognito pool first run `update-user-pool --deletion-protection INACTIVE` | each one confirmed gone |
| 10 | Buckets | `aws s3api list-objects-v2 --bucket <b> --query 'Contents[].Key'`; `get-public-access-block` | empty and delete `supabase-export-holding-bucket-lh` and `policy-atlas-public` | `head-bucket` returns 404 |
| 11 | Secrets | `describe-secret` (`LastAccessedDate`) for each V2 secret; the owner confirms no key lives only there and cancels V2-only keys at the providers | `delete-secret --secret-id <name>` (default 30-day recovery) | `DeletedDate` is set |
| 12 | After 30 days: delete the final V2 snapshot | `describe-db-cluster-snapshots` | delete the snapshot | gone |

Not touched: `GithubOIDCRole`, the OIDC (OpenID Connect) provider, `CDKToolkit` and its repo and
bucket, DNS zones (and the production NS record), organisation stack sets and tools.
