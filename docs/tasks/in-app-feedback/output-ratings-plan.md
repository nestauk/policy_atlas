# In-app feedback: ratings on smaller outputs, scores for corrections, and a copy event

Phase 0 plan for the brief of 2026-12-09 (branch `task/062-3-output-ratings`, made from
`task/062-in-app-feedback`, PR #127). The headings follow
`docs/tasks/_templates/contract.md` where they carry information.

> **Status:** approved. Plan approved (before implementation): 2026-12-09 · Rosie, with
> "yes to all" for D1 to D11.

## Goal

1. **Part 1.** The action row (Copy, thumbs-up, thumbs-down; no Report) on a chat answer,
   a report section, a finding, a theory-of-change link and an options-scoping assessment.
2. **Part 2.** A Langfuse score for each correction that a user already makes.
3. **Part 3.** The named event `output_copied` when a user presses Copy.

The design is the brief's. This plan does not change it. Where the code makes the brief
wrong or awkward, the point is under [Decisions needed](#decisions-needed-from-rosie).

## Decisions needed from Rosie

Rosie answered "yes to all" on 2026-12-09. The recommended answer of each is now the rule.

| # | Question | Recommended |
|---|---|---|
| D1 | A Task Agent answer stores no trace. Does it take the row? | No. The chat pane only |
| D2 | How does a rating of a link stay with the evidence that the user saw? | The target id names the link **and** its evidence version. One new read-only field on the link |
| D3 | What is the target of a section with several blocks? | The section's first block. The payload lists every block and its hash |
| D4 | Suggested edits from `review` and `chat` have no stored trace. And `discover` and `draft` have no link to their run | No score for `review` and `chat`. For `discover` and `draft`, the step's newest run that started before the proposal |
| D5 | `POST .../toc/links/{link_id}/decide` is a user's verdict on model output. Add a score? | Yes: `toc_evidence_decision` |
| D6 | The model proposes a shortlist and the user changes it. Add a score? | Yes: `shortlist_correction`. Merging: no (there is no user merge) |
| D7 | The exclusion reason is free text. There is no closed list | `option_excluded` has no reason in its metadata |
| D8 | A removed baseline measure cannot be restored, and two steps write measures | `removed` is never deleted. The trace is the `measures_ledger` step's |
| D9 | Three outputs have no "seen" count | Three new browser events: `finding_opened`, `toc_link_opened`, `assessment_opened` |
| D10 | `correction_scores` needs a key in `infra/pa_config.json` and one line in the stack (production config) | Yes, with the value `false` in both environments |
| D11 | The theory-of-change routes commit after the handler returns | Write the score in a background task that reads the committed row. I prove the order with a test first |

**D1. A Task Agent answer has no stored trace.** The chat pane's answer is a `chat_turn`
row, and its `answer_payload` holds `trace_id`, `model_id` and `prompt_version`
(`api/answer_core.py:672-674`, stored at `api/chat_turns.py:539-551`). A Task Agent
answer is a `task_agent_transcript` row. Its payload passes through `AnswerPayloadOut`,
which has no trace field, so the trace id is dropped before the row is stored
(`api/routers/task_agent.py:873-882`, `api/transcript_rows.py:54-84`). A rating with no
trace is not an eval label. To store the trace is a change to the Task Agent's contract,
which is outside this task. So the Task Agent pane keeps its present Copy button and
gets no thumbs. This is a deferred seam.

**D2. The link's evidence summary is overwritten in place.** `toc_summarise` updates
`toc_link.evidence_sentence` (`theory_of_change/check/summarise.py:132-138`). The link
has no summary hash and no "checked at" column. The toggle rule is one active rating
per user, target type and target id (`uq_feedback_event_active_toggle`,
`core/schema.py:2965`). So the smallest change is in the target id, with no schema
change:

- The server stores `target_id = "<link_id>:<evidence_version>"`. The browser sends the
  link id only.
- `evidence_version` is `content_hash(evidence_sentence + counted_hash)`. It is computed
  on read and is not stored. `counted_hash` already names the set of judgements that
  count (`core/schema.py`, `toc_link`).
- The link's read model (`TocLinkOut`, `api/contract/toc.py:99`) gets one new field,
  `evidence_version`. The row finds its saved rating by `"<link_id>:<evidence_version>"`.

After a new check the version changes. The old rating is another target: it is not
retracted, its score stays on the old trace, and the row finds no rating for the new
version. If a check writes the same sentence over the same judgements, the version is the
same and the rating stays. I think that is correct: the user judged the same text.

**D3. Sections and blocks.** The writers make one block for each section
(`evidence_search/synthesis/synthesise.py:4102-4124`,
`options_scoping/reads/write.py:1035`). Only the read model can join several blocks
under one heading (`api/read_models/repository.py:2344-2361`). A block has a `version`
column, but no code changes it and there is no table of versions: the pin is
`block.content_hash`. The target is the first block of the section. The payload has
`blocks: [{block_id, content_hash}]` for every block of the section.

**D4. Suggested edits.** `toc_proposal` has no run and no trace column.

- `review`: made by `run_review` in a thread, with no `runs` row
  (`api/routers/toc.py:1297-1327`). No stored trace. The brief's rule says skip.
- `chat`: made in a Task Agent turn or from an uploaded diagram. No stored trace. Skip.
- `discover` and `draft`: made by the `toc_discover` and `toc_draft` steps, which have
  runs with traces. Nothing joins the proposal to its run. The rule I propose: the
  newest run of that step in the task that started before `toc_proposal.created_at`.
  This is a match by time, not a key. The other choice is no score for these two.

Also: an undo of an accepted proposal removes the boxes and leaves the proposal marked
`accepted` (`toc_proposal` is not in `edits._TABLES`). So the score `accepted` stays
after that undo. A rejection writes no event and has no undo.

**D5.** `decide` accepts or rejects every pending document of one link
(`theory_of_change/edits.py:584`). Only "Find more evidence" makes pending documents:
the judge found them. The evidence `PATCH` has the same verdict for one document
(`action` = `accept` or `reject`). Score: `toc_evidence_decision`, value `accepted` or
`rejected`, one for each document, on the judge's trace. Metadata: the model's support
and relevance, the link, the document.

**D6.** The shortlist step writes `shortlist_state = "proposed"` on the option
(`options_scoping/shortlist/shortlist.py:484-489`). The user's routes change it
(`api/longlist_actions.py:316-417`). Score: `shortlist_correction` on the trace of the
shortlist step (`longlist_result.shortlist` holds its `run_id`). Value `set_aside` when
the user removes a model pick, and `added` when the user adds an option that the model
did not pick. The score is deleted when the option leaves that state. There is no user
merge route: only the model merges. So merging is out.

**D8.** `DELETE .../baseline/measures/{id}` sets `removed = true`, and no route clears it
(`options_scoping/baseline/measures.py:213-232`). `measures_ledger` inserts the model's
rows and `baseline_analysts` can change them later; the row does not say which step
touched it last. I use `measures_ledger`.

**D9.** See [answer 9](#phase-0-answers).

**D11.** The theory-of-change edit routes take `Depends(get_conn)`, which commits after
the handler returns (`api/deps.py:269-288`). The brief says "the route's own write
commits first" and "each route keeps its transaction". So the handler cannot write the
score itself. See [Part 2](#part-2-how-a-score-is-written).

## Phase 0 answers

**1. The smallest contract change.** In `RatingIn` (`api/contract/feedback.py:303`):

- `artefact_id` becomes optional. The server requires it for a claim, as now.
- `target_type` and `surface` get the five new values each.
- One new field: `reasons: list[RatingReason]`, default empty.

The server checks the rest from a table by target type, `RATING_RULES`, with the shape of
`USE_INTENT_RULES` (`api/routers/feedback.py:160`): the flag, the one surface, the
permitted reasons, and the function that reads the target.

**2. The trace of a chat answer.** `record_feedback` gets one optional argument,
`trace_id`. When the caller gives it, `trace_id_for` is not called
(`core/feedback.py:172`). The rating's function reads `chat_turn.answer_payload["trace_id"]`.
The same argument serves a finding, a link and an assessment, where the code knows the
exact run.

One more change is needed, and the brief does not name it. `GET /api/v1/feedback` joins
`capability_run` to find a task's records (`api/routers/feedback.py:1169-1173`). A chat
turn can have no run, so its rating is never listed, and the thumb does not show as
pressed after a reload. Fix: each rating stores `task_id` in its payload, and the list
uses an outer join and also matches the payload's `task_id`.

**3. Two places, one kind of row.** No. Only the chat pane's answer is a `chat_turn`
row with a stored trace. See D1.

**4. The step that writes each thing, and its trace.**

| Thing | Step | From the row to the trace |
|---|---|---|
| Finding (`intervention_outcome_finding`, `implementation_context_finding`) | `extract` | `extraction_record_id` → `source_extraction_record.run_id` → `runs.trace_id`. This is the run that made the record, which can be an earlier walk of the task |
| Link's evidence summary | `toc_summarise` | The newest `toc.changed` event with `step = toc_summarise` whose `before` rows hold the link → `event_log.run_id` → `runs.trace_id` |
| Document's judgement on a link | `toc_judge` or `toc_search_again` | `toc_item_evidence.capability_run_id`, then the newest run of those two steps that started before the row's `created_at`. The row does not say which step |
| Suggested edit | `review`, `chat`: no stored trace. `discover`, `draft`: `toc_discover`, `toc_draft` | See D4 |
| Drafted box or link | `toc_draft` (origin `drafted`), `toc_discover` (origin `found_in_evidence`) | The `toc.changed` event whose `created` list holds the row → `event_log.run_id` → `runs.trace_id` |
| Longlist option | `longlist` (origin `clustered`), `suggest` (`suggested`, `from_evidence_search`) | `option.created_by_run_id` → `runs.trace_id` |
| Baseline measure | `measures_ledger` (see D8) | `baseline_measure.capability_run_id` → `trace_id_for(component="measures_ledger")` |
| Assessment page | `page_write` | `option_assessment.artefact_id` → `artefact.capability_run_id` → `trace_id_for(component="page_write")`. Not the row's own walk: a later walk can copy an earlier page with no model call (`options_scoping/assess/page.py:316-333`) |
| Report section | `synthesise` (Evidence search), `scoping_report` (comparison report) | `block.artefact_id` → `artefact.capability_run_id` → `trace_id_for` |

Each run stores its trace when its span opens (`runtime/runner.py:6502`). A run made
with tracing off has none; the rating is then stored with a null trace and no score, as
now.

**5. The model and the prompt version in the database.**

| Output | Where |
|---|---|
| Chat answer | `chat_turn.answer_payload`: `model_id`, `prompt_version` |
| Report section, Evidence search | `synthesis_result.synthesis_provenance`: `models`, `prompt_versions` |
| Report section, comparison report | None. The prompt version is a constant in code and goes to the trace only |
| Finding | `source_extraction_record.extraction_fingerprint` (it covers the prompt, the model and the schema) |
| Theory-of-change link | None |
| Assessment | None |

I add no column. Where the database has none, the payload has none; the trace has them.

**6.** Answered in D5.

**7.** Answered in D6.

**8. Undo.** Yes. Each Undo passes through `edits.undo()`
(`theory_of_change/edits.py:671`), from one route (`api/routers/toc.py:1004`). The
event that it reverses lists each row that it touched. After the Undo, the route brings
the score of each of those rows into line with the row (see Part 2).

**9. Rated out of seen.**

| Output | Denominator | Source |
|---|---|---|
| Chat answer | Completed chat turns | `chat_turn` rows with `status = 'completed'`. No event |
| Report section | Sections of reports that a person opened | `report_viewed` (exists) with the section list in the database. Per-section "seen" is not known, and I propose no event for it: the row is a hover row, and a scroll event for each section is noise |
| Finding | Expanded finding rows | Nothing gives it. New event `finding_opened` (`task_id`) |
| Theory-of-change link | Opened link panels | Nothing gives it. New event `toc_link_opened` (`task_id`) |
| Assessment | Opened assessment pages | Nothing gives it. New event `assessment_opened` (`task_id`) |

**10. Tutorials and Metabase.** Nothing breaks.

- `backend/tutorials/metabase_feedback_dashboard.py`: each chart filters on one kind, and
  none reads `rating`. New ratings do not show in a chart.
- `backend/tutorials/synthetic_feedback.py`: it reads the lists from `core.schema`, so it
  follows the new values. It makes no rating rows.
- `backend/tutorials/feedback_insights.ipynb`: no break. On real data, the cells that
  count by `kind` (cells 8 and 14) put every target type of `rating` in one number, and
  cell 6 shows one example for each kind. Cell 7 says "five kinds", which is already old.
- No feedback SQL in `infra/metabase_config.json`.

**Clipboard capture (Part 3).** From the PostHog documentation and the `posthog-js`
source:

- The option is `capture_copied_text`: "autocapture will capture the text of any element
  that is cut or copied" (https://posthog.com/docs/libraries/js/config). The event is
  `$copy_autocapture`, and the property `$selected_content` holds the selected text
  (https://posthog.com/docs/product-analytics/autocapture, "Clipboard autocapture").
- The documentation names no option that sends the event without the text.
- The documentation does not say that `mask_all_text` applies. In the source
  (`packages/browser-common/src/autocapture.ts`), `mask_all_text` is used for the text of
  the element only, and the copy branch does not read it. So with `mask_all_text` on, the
  event still holds the copied text.
- So the answer is: not by a setting. Two ways need code from us. (1) Turn the option on
  and make our `before_send` (`frontend/src/lib/analytics.ts`) remove
  `$selected_content`: the SDK still reads the text, and only our hook keeps it from
  PostHog. (2) Our own listener for the browser's `copy` event, which calls `track` with
  no text: the text is never read. The second is safer.
- **Parked (Rosie, 2026-12-09).** No clipboard capture at this stage. The Copy button's
  `output_copied` event is enough for now. It is a deferred seam.

## Part 1: the design in code

**The contract and the migration (step 1).**

- One migration, in the pattern of `a7e3c5d9b1f4`: it drops and re-creates
  `ck_feedback_event_surface` and `ck_feedback_event_target_type` with five more values
  each. No new kind, no new column, no change to the index. The downgrade deletes the
  rows that have a new value, then restores the old lists.
- `FEEDBACK_ELEMENTS` (`api/settings.py:22`) and `FeedbackElement`
  (`frontend/src/lib/feedback.ts`) get `rating_chat`, `rating_section`, `rating_finding`,
  `rating_toc_link`, `rating_assessment`.
- The rating's flag comes from `RATING_RULES[target_type]`. The claim stays behind
  `claim_flag`. The list route returns the ratings whose flag is on.
- The server refuses (422): a reason with a thumbs-up; a reason that is not of the
  target type; a surface that is not the target type's.

**What each rating reads and stores.**

| Target | The server checks | Pin in the payload |
|---|---|---|
| `chat_answer` | The turn is of a `chat` conversation of the task, and `completed` | `content_hash` of the answer, `model_id`, `prompt_version` |
| `section` | The block is in an artefact of the task. Options scoping: a `scoping_report` row names the artefact, so a baseline and an assessment page get a 404 | `blocks` (D3), `artefact_id`, the models and prompt versions for Evidence search |
| `finding` | The finding is in one of the two tables, for this task | `profile` (`iof` or `icf`), `extraction_record_id`, `extraction_fingerprint` |
| `toc_link` | The link is of the task and has an evidence sentence | `link_id`, `evidence_version`, `counted_hash`, `revision` |
| `assessment` | The row is of the task and `assessed` | `artefact_id`, `generation`, `design_version`, `blocks` |

Each payload also has `rating`, `reasons`, `task_id`, and the note if there is one. The
run is in the envelope column `capability_run_id`. The score metadata has `rating`,
`target_type` and `reasons`. The score name stays `rating`, and the value 1 or -1.

A finding has no hash column. Its rows are written once by `extract` and no route
changes them, so the record id and the fingerprint pin it. (Assumption A3.)

**The row (`OutputActions.tsx`).**

- `artefactId` becomes optional.
- A thumbs-up saves and opens no panel (all outputs).
- New prop `reasons`: a list of codes and labels. With it, the thumbs-down panel has the
  chips above the note. Without it (the claim), the panel is as now. The labels live in
  `frontend/src/views/feedback/questions.ts`, beside the use-intent labels.
- New prop `quiet`: the hover form. It is the glyph form until a thumb is pressed. It
  hides with opacity, not with `display`, so the keyboard reaches it in reading order;
  `focus-within`, a saved rating and `@media (hover: none)` make it visible.
- Copy calls `track("output_copied", { task_id, output_type })`. `output_type` is the
  target type, which already has the six values of the brief.

**Where each row is mounted.**

| Output | File | Condition (beside the flag and not a public view) |
|---|---|---|
| Chat answer | `views/workspace/chat/ChatMessages.tsx`, in place of the Copy button | A stored turn with `status === "completed"`. Other turns, and the Task Agent pane, keep the present Copy button (D1) |
| Report section | `renderSection` in `views/ArtefactView.tsx`; `views/longlist/ReportView.tsx` | Not a baseline. `SectionDisclosure` has no foot slot, so the row is the last child of the section |
| Finding | `FindingRow` in `views/FindingsView.tsx`, in the expanded row | None |
| Link | `LinkDetail` in `views/toc/DetailPanel.tsx`, after the Evidence block | `link.evidence_sentence` is set |
| Assessment | `views/longlist/AssessmentPage.tsx`, after References | The page shows only when the state is `assessed` |

Print: the row already has `print:hidden`.

**Copy text.** A chat answer keeps `copyText`. A section: its prose, then "Sources:" with
the references of its claims, from `claimCopyText`'s format (`ArtefactView.tsx:828`). A
finding: its statement, then its source. A link: the link's sentence and the evidence
sentence, then its cited documents. An assessment: the headline and the section prose,
then the sources.

## Part 2: how a score is written

The preferred design of the brief holds: no `feedback_event` row and no new kind.

One new module, `policy_atlas/api/correction_scores.py`, with one function for each
score name. Each function takes the id of the corrected row, **reads the committed row
in a new connection**, and then writes the score or deletes it, so that the score
always says what the row says:

- The row holds a correction of a model output → write the score (the same id replaces
  the earlier one).
- The row holds no correction (cleared, restored, included again, undone) → delete it.
- The row's `origin` says that a user made it, or no trace is found → do nothing.

This gives the brief's rules with one mechanism. A second correction replaces the score.
An undo deletes it. Ten edits are one score. A failed commit leaves the row as it was,
so the score does not change. The score id is `uuid5` of the row id and the score name
(for a proposal: the proposal id, the index and the name).

**When it runs.**

- Options and baseline routes own their transaction (`with engine.begin()`,
  `api/routers/longlist.py:221`, `api/routers/baseline.py:64`). The call goes after the
  block.
- Theory-of-change routes commit after the handler (D11). The call is a FastAPI
  background task. **I must prove with a test that the background task runs after the
  commit of `get_conn`** in this FastAPI version (0.139). If it does not, I stop and
  ask, because the other way is to change the transaction of those routes, which the
  brief forbids.
- The Undo route runs the functions for each row in the undone event.

**Which rows count as a model output.**

| Score | A correction when | Skipped |
|---|---|---|
| `toc_evidence_override` | `support_override` is set | A document that the user added (`added_by`) |
| `toc_evidence_excluded` | `excluded_at` is set | The same |
| `toc_evidence_decision` (D5) | `status` is `counted` or `rejected` and `decided_at` is set | |
| `toc_proposal_decision` | The edit at the index is `accepted` or `rejected` | `review`, `chat` (D4) |
| `toc_draft_edit` | `user_edited` is true (`edited`), or the row is gone (`deleted`) | Origin `user` and `imported`. A box moved on the canvas is not an edit |
| `option_excluded` | `state = excluded` and `exclusion.by = "user"` | Origin `added_by_you` |
| `shortlist_correction` (D6) | See D6 | |
| `baseline_measure_correction` | `changed_from` is set (`corrected`), or `removed` | Origin `user` |

Decisions that an earlier user choice carries onto new judgement rows after a rewording
(`check/selecting.py:594`) get no score: only a user's route writes one.

No score has free text. `baseline_measure_correction` has the names of the changed
fields only, from a comparison of `changed_from` with the row.

**The setting.** `correction_scores` in `Settings`, from
`POLICY_ATLAS_CORRECTION_SCORES=1`, off by default. `infra/pa_config.json` gets
`"correction_scores": false` in both environments, and `infra/infra/policy_atlas_stack.py`
passes it (D10).

## Part 3: the copy event

In `OutputActions.copy`, as above. `docs/posthog.md` gets the row for `output_copied`,
and the rows for the three events of D9 if approved.

## Steps, each with its check and one commit

1. Contract, migration, `OutputActions` → backend tests of the rules table (reason
   refused, flag off, no access) and the migration up and down on rows; the row's tests;
   OpenAPI and types regenerated.
2. Chat answer and report section → backend tests of the pin and the trace for both;
   frontend tests of the hover row, the keyboard, the public view, an unfinished answer.
3. Finding, link, assessment → the same tests; "a rating of old evidence survives a new
   check, and the link reads as not rated".
4. Part 2 → for each score: written after the commit, replaced, deleted on undo, none
   for a user's thing, a failed score does not fail the route, the setting off.
5. Part 3 → Copy sends `output_copied` with the type and no text; `docs/posthog.md`.

Then `make verify`, the read of my diff for deleted lines, and `verification.md`.

## Files

- Backend: `api/contract/feedback.py`, `api/routers/feedback.py`, `core/feedback.py`,
  `core/schema.py`, `api/settings.py`, `api/contract/toc.py` and the link read model
  (D2), one new migration, new `api/correction_scores.py`, and one call in
  `api/routers/toc.py`, `api/routers/longlist.py`, `api/routers/baseline.py`.
  `core/tracing.py`: the two score functions get a general form that takes a score id.
- Frontend: `views/feedback/OutputActions.tsx`, `views/feedback/questions.ts`,
  `lib/feedback.ts`, the five mount files above, `api/feedback.ts` if the types need it.
- Generated: the OpenAPI file and the frontend types.
- Infra: `infra/pa_config.json`, `infra/infra/policy_atlas_stack.py` and its test.
- Docs: `docs/posthog.md`, `docs/deferred.md`, `verification.md`.
- Tests beside each.

## Assumptions

- **A1. Process.** As for the earlier addendum: this plan and `verification.md`, with no
  rubric, no ADR and no review stack.
- **A2.** The list route returns a rating only when the flag of its target type is on.
- **A3.** Finding rows do not change after `extract` writes them.
- **A4.** The Key findings section is a section and takes the row.
- **A5.** `user_edited` on a box or link is true after a user edit of its text and not
  after a move. I check this in step 4 before I rely on it.
- **A6.** Origin `imported` (a diagram that the user uploaded) is the user's thing, so
  its edit gets no score.
- **A7.** The claim's existing ratings need no `task_id` in the payload: they have a
  run, so the list finds them as now.

## Must not change

As the brief lists. The one test assertion that changes is in
`OutputActions.test.tsx` ("saves a thumb on the first click, then the optional note"),
for the thumbs-up only.

## Deferred seams

A row on search queries, themes and source appraisal. A copy score in Langfuse.
Clipboard capture. A stored trace for a Task Agent answer (D1). A trace for `review`
and `chat` proposals (D4). A restore for a removed baseline measure (D8).
