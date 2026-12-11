# Verification: in-app feedback addendum (use-intent on a theory and an options report, and the three-week follow-up)

Evidence for step 6 of [use-intent-follow-up-plan.md](use-intent-follow-up-plan.md), written
2026-12-04 on `task/062-in-app-feedback`. It covers the five build commits `75eff015`,
`ff900be1`, `9b000b5d`, `1ea60f69` and `ffbdff1d` (steps 1 to 5), and the commit of this step.

The plan sets the task-cycle aside (§ Assumptions, Process). So this file has no review
findings and no rubric status: there was no review stack and no rubric.

## Commands run

| Command | Result | Notes |
|---|---:|---|
| `make verify` | pass | Exit 0 on the first run. Backend: 5,534 tests passed, `mypy` 0 issues in 692 files, `ruff` clean, the build passed. Infra: 179 passed. Frontend: 173 files, 2,324 tests passed; the build passed. `okf-validate`: 210 concepts, 0 violations. `audit-paths`, `rules-check`: 0 violations. `prompt-guard`: 77 prompt files unchanged. `drift-check: OK`. Lint: 0 errors, 1 warning that is older than this change (`views/splash/SplashField.tsx:181`). |
| `pnpm vitest run src/views/ArtefactView.baseline.test.tsx` | pass | 30 tests. The file has the one test that this step added (see § Checks beyond the build). It was in the tree before the frontend stage of `make verify` began, so that run includes it. |

The tree of the run had one change that was not yet in a commit: a comment in
`frontend/src/lib/feedback.ts` (see § Review handoff).

## Checks beyond the build

- **Deterministic tests**, by the "verify" of each step of the plan:

| Step | The plan's check | Test |
|---|---|---|
| 1 | The migration goes up and down on a database with feedback rows | `tests/core/test_feedback.py::test_the_follow_up_migration_keeps_the_earlier_rows` |
| 1 | The existing feedback tests pass with no edit | `tests/api/test_feedback_use_intent.py` has no change. `tests/api/test_feedback.py` has one change, to a helper (see § Diff summary, Differences from the plan) |
| 1 | One answer for a theory across two checks | `tests/api/test_feedback_use_intent_capabilities.py::test_a_theory_has_one_answer_per_task_across_two_checks` |
| 1 | A wrong capability's reason is refused | `::test_a_field_of_another_capability_is_refused` |
| 1 | The server refuses a baseline | `::test_an_options_answer_is_about_the_comparison_report_only` (the last two assertions: a 404, and no second score) |
| 1 | Each capability has its own flag | `::test_each_capability_has_its_own_flag` |
| 2 | The prompt opens at the end of Detailed information and on export, not before, and not while a form is open | `frontend/src/views/toc/TocResult.feedback.test.tsx` (four tests, one for each clause, and one for the wait on the print dialog) |
| 3 | Opens at the last section of the report | `frontend/src/views/longlist/ReportView.feedback.test.tsx`: "opens at the last section, and not before, and the answer is about the report" |
| 3 | A baseline gets no prompt | `frontend/src/views/ArtefactView.baseline.test.tsx`: "asks no use question on a baseline, and asks it on a report". Added in this step |
| 4 | 20, 21 and 60 days | `tests/api/test_feedback_follow_up.py::test_a_follow_up_is_due_from_21_days_until_60_days` |
| 4 | Before the release date | `::test_an_output_from_before_the_release_date_is_never_due` |
| 4 | Owner only | `::test_only_the_owner_of_the_task_is_asked` |
| 4 | Not listed after an answer or a dismissal | `::test_an_answered_or_dismissed_follow_up_is_not_listed_again` |
| 4 | The paired `use_intent` id | `::test_an_answer_stores_the_first_show_and_the_paired_intent` |
| 4 | Each flag off gives 404 | `::test_with_the_flag_off_the_follow_up_is_a_404` |
| 4 | The settings (D4) | `tests/api/test_settings.py`: three tests with `follow_up` in the name; `infra/tests/unit/test_service_wiring.py` (the three environment variables in both environments) |
| 5 | At most three rows | `frontend/src/views/feedback/FollowUpCard.test.tsx`: "shows at most three follow-ups, in the order of the API, and marks them as shown" |
| 5 | A row leaves after its answer | `FollowUpCard.test.tsx`: "saves a Yes on one click, asks how in place, and the row leaves after Send", and the tests for Skip, Not yet and Not now |
| 5 | The output page asks the outcome question when a follow-up is due | `frontend/src/views/feedback/OutputQuestion.test.tsx`: "asks the follow-up in place of the use-intent question when one is due", and nine more |
| 5 | The card is above the list, and hidden while the archive is open | `frontend/src/views/TasksListView.followUp.test.tsx` (three tests) |

- **The test that this step added.** Step 3 says "a baseline gets no prompt". The server
  test of step 1 covers the API, but no frontend test covered the `!baseline` condition in
  `ArtefactView.tsx`. The new test draws a baseline (no question) and then a report (the
  question). I removed `!baseline` from the mount to try it: the test failed. I put the
  condition back.

- **The read of the diff for deleted lines.** `git diff 6b51b68a..HEAD` without the two
  generated files: 3,677 lines added, 202 deleted, in 41 files. I read each deleted line.
  None removes behaviour:

| File | Deleted | What replaced it |
|---|---:|---|
| `frontend/src/views/feedback/UseIntentPrompt.tsx` | 142 | The answer labels and the reason labels moved to `questions.ts` (`REPORT_INTENT` has the same codes, labels and order). The second step moved to `SecondStepForm` in the same file. The chips and the note are now state of `SecondStepForm`, which is drawn only while a second step is open, so "Back" still clears them. |
| `backend/src/policy_atlas/api/routers/feedback.py` | 15 | `_use_intent` reads the target from `_use_target`. For an Evidence search task this is the same `_run_of_report` call and the same 404. The flag check of `use_intent` moved after the task read (`_require_use_intent`), as the plan says. For each other kind the check is the same line. |
| `frontend/src/lib/useIntent.ts` | 11 | The parameter `artefactId` is now `targetId`. The storage key of a report does not change. |
| `backend/src/policy_atlas/api/contract/feedback.py` | 8 | Wider types and new docstrings on `UseIntentIn`. `RatingIn` is still in the union. |
| `frontend/src/views/ArtefactView.tsx` | 6 | The mount is now `OutputQuestion`. The flag check moved into that component. |
| `frontend/src/views/toc/TocResult.tsx` | 6 | `TocDownload` wraps each item's `onSelect`. The marker `toc-detail-end` comes after `ReportBody`. |
| Six test files with `len(metadata.tables) ==` | 6 | 71 is now 72 (`follow_up_shown`). |
| `core/schema.py`, `tests/feedback_support.py`, `tests/api/test_feedback.py`, `UseIntentPrompt.test.tsx`, `toc/Editing.tsx` | 8 | A longer list, more imports, a helper's signature, the new props, and the `prints` mark on one download item. |

- **AI evals.** None. This change has no prompt and no model call.

- **Manual / browser / API.** No browser thread and no API thread in this step. See
  § Known unverified items. One read-only query ran on the local development database
  (`policy_atlas-db-1`, database `policy_atlas`), for the three counts that Phase 0 could
  not get:

| Fact | Count |
|---|---:|
| `scoping_report` rows | 0 (so 0 with a null `artefact_id`) |
| `use_intent` rows | 17, all `report_key_findings` on a `report` |
| `use_intent` rows on an Options scoping baseline | 1 |
| Successful theory check walks | 0 |

  The one baseline row is the case of Phase 0 answer 1. The migration does not touch it.

## End-to-end command

Not run. To see the three new elements in the app, the development database must first
get the new revision (it is at `974c52e17e31`; the head is `a7e3c5d9b1f4`). `make dev` does
not apply migrations:

```
(cd backend && uv run alembic upgrade head)
POLICY_ATLAS_FEEDBACK=citation_flag,missing_paper,use_intent,use_intent_toc,use_intent_scoping,use_follow_up,claim_flag,problem_report,onboarding \
VITE_FEEDBACK=citation_flag,missing_paper,use_intent,use_intent_toc,use_intent_scoping,use_follow_up,claim_flag,problem_report,onboarding \
POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS=0 POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE=2026-01-01 \
make dev
```

With a delay of 0 days, each output from after the release date has a follow-up at once.

## Diff summary

- **The use-intent question on three outputs.** `POST /api/v1/feedback` with kind
  `use_intent` now reads the capability of the task and applies that capability's rule
  (`USE_INTENT_RULES` in `api/routers/feedback.py`): the surface, the flag, the reasons, the
  target and the component whose trace gets the score. A theory of change is stored against
  the task (`target_type = 'task'`), pinned to the latest successful check walk that wrote
  the report (D1). An options answer needs a `scoping_report` row, so a baseline is a 404.
- **The follow-up.** `api/follow_up.py` has one rule for "the latest output of a task" and
  one for "due". The list (`GET /feedback/follow-ups`), the first show
  (`POST /feedback/follow-ups/shown`, table `follow_up_shown`) and the answer (kind
  `use_outcome`) all use them. Three settings give the delay, the window and the release
  date. With no release date, nothing is due.
- **The migration** `a7e3c5d9b1f4` adds the kind, the surfaces, the target type `task` and
  the table. It changes no existing row.
- **Frontend.** `UseIntentPrompt` takes its question from the caller (`questions.ts`).
  `OutputQuestion` chooses the follow-up or the intent question for an output page.
  `FollowUpCard` is the card on the tasks list.
- **Infra.** Three keys in each `backend` block of `infra/pa_config.json`, passed to the
  API's environment. `"feedback"` is still `""`, so each new element is off in production.

### Differences from the plan

1. `frontend/src/views/feedback/OutputQuestion.tsx` is a new file that the plan's list does
   not have. The plan put the choice between the two questions in `UseIntentPrompt`. It is a
   separate component so that `UseIntentPrompt` reads no follow-up when that flag is off.
2. The plan says that the existing feedback tests pass with no edit. No assertion changed.
   Three support edits were needed: `feedback_client` in `tests/api/test_feedback.py` now
   passes other settings (the follow-up's delay); `tests/feedback_support.py` has a new
   fixture that removes the tasks of a test and their feedback; `api_client` in
   `tests/api/resource_support.py` takes `settings_values`.
3. Tests outside the plan's list changed: the six table-count pins (71 to 72), and one new
   line in `tests/runtime/test_capability_branch_sites.py` for the capability branch in
   `_use_target`.
4. `frontend/src/views/ArtefactView.baseline.test.tsx` has one new test, from this step.
5. Phase 0 answer 3 names `scoping_report.capability_run_id` as the walk of an options
   report. The code reads `artefact.capability_run_id`. Both are the same value: the writer
   gives one `walk_id` to both rows (`options_scoping/assess/report.py:309-383`).

## Intent & assumptions

The assumptions of the plan stand (§ Assumptions). Rosie approved the plan and D1 to D4 on
2026-12-03.

## Known unverified items

- **No check in a browser.** The local database has no options report and no checked
  theory, so the two new prompts cannot be seen there without a full run of each
  capability (model calls). The component tests stand in for it: they use a fake
  `IntersectionObserver` and a mock API. Not seen in a real browser: the scroll trigger on
  the two new pages, the `afterprint` event after a PDF export, and the card on the tasks
  list.
- **The migration on real data.** The round trip ran on the test database with seeded
  rows. It did not run on the development database, which is still at `974c52e17e31`. Its
  A read-only query on its 33 `feedback_event` rows found five kinds, six surfaces and four
  target types, all in the old lists. The new lists contain the old ones (`_set_lists` in
  the migration), so the new CHECK constraints accept each row.
- **Langfuse.** The tests use a fake client. No score with the name `use_outcome` went to a
  real Langfuse project.
- **Infra.** `make -C infra test` checks the synthesised template. Nothing was deployed.
- **The Metabase tutorial** (`tutorials/metabase_feedback_dashboard.py:73-78`) counts
  `kind = 'use_intent'` with no filter on the surface. When theory and options answers
  exist, its chart for the Evidence search report counts them too (Phase 0 answer 7). Not
  changed: the tutorials are out of scope.

## Public safety

This file has no secret, no source text and no trace. The counts from the development
database are counts only.

## Review handoff

- `frontend/src/lib/feedback.ts` had one change in the working tree when step 6 began. It
  removes "as for `VITE_THEORY_OF_CHANGE`" from the header comment (task 072 removed that
  build flag). Step 6 did not write it, so it has its own commit, after the commit of this
  step, made when Rosie asked for it on 2026-12-04.
- **Knowledge candidates:**
  - A theory check of named links is a successful check walk with no `toc_report` step.
    Code that needs "the walk that wrote the report" must ask for the completed step
    (`toc_report_walk` in `api/follow_up.py`), not for the latest check walk.
  - Six tests pin the number of tables. A new table changes all six, and the fast lane
    leaves one of them out (`test_ingest_full_text.py`).
  - `make dev` does not apply migrations.

## Adversarial review (Codex, 2026-12-09)

Command: `/codex:adversarial-review --base dev` (the whole branch against `dev`, 165 files).
Verdict: **needs-attention**, with two findings. Both are fixed, each with a test that
fails without the fix.

| # | Severity | Finding | Fix | Test |
|---|----------|---------|-----|------|
| 1 | high | `resolve_and_store` (`api/missing_paper.py`) caught each OpenAlex error, set the paper to `None`, and then wrote a final stage (`unresolved`) with `resolved_at`. A short OpenAlex failure became a permanent wrong answer in Postgres and in Langfuse, with no retry. | `lookup_paper` tries the lookup `LOOKUP_ATTEMPTS` (3) times with a wait that doubles from `LOOKUP_BACKOFF_S` (1 s). If each attempt raises and the task's own documents do not match the input, the resolver writes nothing: the record stays pending and no score is sent. A later submit of the same input in the same run starts the resolver again (`submit_feedback`, the `_same_report` branch). | `test_an_openalex_failure_is_tried_again_and_then_leaves_the_record_pending` |
| 2 | medium | `GET` and `DELETE /api/v1/feedback/{id}` only checked that some feedback element was on. With `citation_flag` off and `problem_report` on, a caller could read or retract an old citation flag. | `_require_record_element` reads the kind of the caller's record and returns 404 when the element of that kind is off. A use-intent record is behind the flag of its capability, which its surface names. | `test_a_record_of_an_element_that_is_off_cannot_be_read_or_retracted` |

Checks after the fixes: the eight feedback test files pass (91 tests), and `mypy` and
`ruff check` are clean on the changed files.

Not fixed, for a decision:

- *(Fixed on 2026-12-09, when Rosie asked for it.)* The page showed "Checking where this
  paper went…" with no end when a record stayed pending. `useFeedbackRecord`
  (`frontend/src/api/feedback.ts`) now stops its reads after `RESOLUTION_GIVE_UP_MS` (30 s),
  and the form then says "We couldn't check this just now. Your report is saved." Test:
  "says that the report is saved when the check did not finish" in `MissingPaper.test.tsx`.
- **No job resolves old pending records.** A record stays pending until its user submits
  the same input again. To find them: `missing_paper_resolution.resolved_at IS NULL`.
- **Two resolvers can run for one record** when the user submits again while the first
  resolver is still at work. Both write the same row and the same score id, so the result
  is the same.

## Deferred work

Two seams, now in [docs/deferred.md](../../deferred.md) § Product and future capabilities:
an email for the follow-up, and a use-intent question on the longlist.

Small items that are not in that file:

- `follow_up_shown` has no `surface` column, so the response rate is not split by the card
  and the dialog (plan § The first show).
- `follow_ups()` runs up to three small queries for each task that the caller owns (the
  `ponytail:` comment in `api/follow_up.py`). Make it one query for each capability if the
  tasks list gets slow.
- `noEditFormOpen` in `toc/TocResult.tsx` reads the DOM for an open edit form (its
  `ponytail:` comment says when to change it).

## Output ratings, correction scores and the copy event: Phase 0 (2026-12-09)

Evidence for [output-ratings-plan.md](output-ratings-plan.md), on the branch
`task/062-3-output-ratings`. No implementation yet: the plan waits for approval.

- **The answers to the ten Phase 0 questions** are in the plan, § Phase 0 answers, each
  with the file and line that settles it.
- **How the code was read.** I read these files in full: `api/routers/feedback.py`,
  `api/contract/feedback.py`, `core/feedback.py`, `views/feedback/OutputActions.tsx`,
  `lib/analytics.ts`. Three read-only searches covered the Theory of change routes and
  tables, Options scoping and the baseline, and chat, findings and report sections. I
  then checked these points myself, because the plan rests on them: `get_conn` commits
  after the handler (`api/deps.py:269-288`); `conversation.task_id` is not nullable
  (`core/schema.py`); `toc_summarise` writes its event with its `run_id`
  (`theory_of_change/check/summarise.py:169`); the list route's join on `capability_run`
  (`api/routers/feedback.py:1169`); the installed FastAPI is 0.139.2 (`uv.lock`).
- **Not yet verified.** The other file and line references in the plan come from the
  searches and I did not open each one. I check each again when its step is built. The
  order of a background task and the commit of `get_conn` is not proved (the plan, D11).
- **PostHog clipboard capture.** Sources: https://posthog.com/docs/libraries/js/config
  and https://posthog.com/docs/product-analytics/autocapture (read 2026-12-09), and
  `packages/browser-common/src/autocapture.ts` in the `posthog-js` repository. The
  statement that `mask_all_text` does not remove the copied text is from the source
  code, not from the documentation.

## Output ratings, correction scores and the copy event: the build (2026-12-09)

Branch `task/062-3-output-ratings`, from `task/062-in-app-feedback`. Plan:
[output-ratings-plan.md](output-ratings-plan.md), approved by Rosie on 2026-12-09 (D1 to D11).
One commit for each step:

| Step | Commit | Content |
| --- | --- | --- |
| Plan | `c44fe666` | The plan and the Phase 0 answers. |
| 1 | `4d84a6d2` | The contract, the migration, `OutputActions`. |
| 2 | `32c60a4d` | The row under a chat answer and at the foot of a report section. |
| 3 | `c2bb627a` | The row on a finding, a theory-of-change link and an assessment. |
| 4 | `355b8850` | Part 2: the correction scores. |
| 5 | `1d0c1174` | Part 3: `output_copied`, and the three "opened" events. |

### Commands run

- `make verify`, three runs on 2026-12-09:
  1. Run 1 stopped at the backend tests: 5,671 passed, 1 failed
     (`tests/runtime/test_capability_branch_sites.py`). `rated_section` branches on the kind of
     task, and the test wants a written decision for each such branch. I added the decision to
     `SITES`: a theory of change has no report sections, so it gets 404.
  2. Run 2: the backend tests passed (5,672). It stopped at `make typecheck`: 2 errors in test
     files of this branch (a helper returned `Any` for an `int`). I fixed both. I then ran each
     remaining check by itself, and each passed: `typecheck` (701 files), `lint`, `eval-check`,
     `infra test` (182 passed), `audit-paths`, `rules-check`, `prompt-guard`, `font-guard`,
     `drift-check`.
  3. Run 3, one full run after the fixes: exit code 0. The backend tests: 5,672 passed. Every later
     check passed.

- `make openapi-sync` made `frontend/openapi.json` and `frontend/src/api/gen/types.ts`. No one
  edited them by hand. `make drift-check` says `OK`.
- Frontend: `pnpm exec tsc -b` has no errors. `pnpm exec eslint src` has 0 errors and 1 warning,
  in `SplashField.tsx`, which this branch does not touch. `pnpm exec vitest run`: 184 files,
  2,419 tests, all pass.
- The migration `c5e8f1a94d27` goes up and down on a database with feedback rows:
  `tests/core/test_feedback.py::test_the_output_ratings_migration_keeps_the_earlier_rows`.
- The five rating flags and `correction_scores` are off in each environment
  (`infra/pa_config.json`: `"feedback": ""` and `"correction_scores": false`).
  `infra/tests/unit/test_service_wiring.py` asserts the two values.

### Where each "done when" test is

| Requirement | Test |
| --- | --- |
| A rating of each of the five outputs is stored with its pin and joins to the trace | `tests/api/test_feedback_output_ratings.py` (one case for each output) |
| A reason of another output, and a reason with a thumbs-up, are refused | the same file, and `test_feedback_claim_flag.py` |
| A flag off gives 404 | the same file |
| The row: thumbs-up opens nothing; thumbs-down saves, then opens the panel with the reason chips | `OutputActions.test.tsx` |
| The hover form, the keyboard, the rated state | `OutputActions.test.tsx` |
| No row on a public view or on an unfinished output | `OutputRating.test.tsx`, `ChatMessages.rating.test.tsx`, `DetailPanel.rating.test.tsx`, `FindingsView.test.tsx`, `AssessmentPage.test.tsx`, `ArtefactView.test.tsx` |
| Each correction score: after the commit, replaced, deleted, none for a user's thing, a failure does not fail the route, the setting off | `tests/api/test_correction_scores.py` (11 tests) |
| `output_copied` has the right `output_type` and no text | `OutputActions.test.tsx` (a claim and a finding) |

### Differences from the brief and the plan

Each one is a place where the code did not allow the brief as written.

1. **A Task Agent answer has no row** (D1). The Task Agent stores no trace id with its answer.
   The row is under the answers of the evidence chat only.
2. **The score is not written by a background task** (D11). I measured the order in FastAPI
   0.139.2: a background task runs *before* `get_conn` commits. The score is written by a
   dependency, `corrections_after_commit`, declared before the connection in each route. FastAPI
   leaves dependencies in reverse order, so its code runs after the commit, and it does not run
   when the route raises. Each route keeps its own transaction. Two tests guard this:
   `test_every_correcting_route_declares_the_scores_before_its_connection` (the order of the
   parameters of all 14 routes) and `test_an_override_is_scored_after_the_commit_replaced_and_deleted`
   (the fake Langfuse reads the row in its own connection when the score arrives).
3. **"Edited" is `edited_at`, not `user_edited`** (the plan's assumption A5 was false).
   `edit_box` and `edit_link` do not set `user_edited`. `_update` stamps `edited_at` on a content
   edit, not on a move, and an Undo puts it back to null.
4. **A document that the user added still gets an override score.** The judge wrote its support,
   so a user's override corrects a model output. It gets no `toc_evidence_excluded` score: the
   user chose the document.
5. **A suggested edit from the review or from chat gets no score** (D4). No step run made it, so
   no trace is stored. A suggestion from `discover` or `draft` takes the trace of the newest run
   of its step that started before the suggestion.
6. **An Undo of a decision on a suggested edit does not delete its score.** The edit stays
   marked as accepted in `toc_proposal.edits` after an Undo, so the row still says "accepted".
7. **A removed baseline measure keeps its score.** The baseline has no restore.
8. **The case-studies section of a report has no row.** It is drawn from a stored list, not from
   blocks, so it has no block to rate.
9. **The list route (`GET /feedback`) changed its join.** A rating of a chat answer has no walk,
   so the route now also finds a record by the `task_id` in its payload. It returns a rating
   only when the flag of its type of output is on.
10. **With `rating_chat` off, the old Copy button of a chat answer stays**, and it does not send
    `output_copied`. The event comes from the action row only.
11. **Three more events** (D9): `finding_opened`, `toc_link_opened`, `assessment_opened`. They
    give the count that a rating rate is divided by. The claim already had `claim_opened`.

### Deleted lines

`git diff task/062-in-app-feedback...HEAD` has 109 deleted lines. None removes a behaviour.

| File | Deleted | Why |
| --- | --- | --- |
| `api/contract/feedback.py` | 8 lines of `RatingIn` | The fields are wider now: `surface` and `target_type` take the new values, `artefact_id` is optional (a chat answer has no report), `target_id` has a longer description (still a UUID). The docstring said that a claim is the only rated output. |
| `api/routers/feedback.py` | `"rating": "claim_flag"` and its `ponytail:` comment | The comment said to give a rating its own flag when a second output takes one. `RATING_RULES` now names the flag for each type; the claim's is still `claim_flag`. |
| `api/routers/feedback.py` | the old `_rating` (about 20 lines) | Its claim read moved, unchanged, to `_rated_claim`. The new `_rating` calls the read of the target type. The claim's payload and score metadata are the same (`test_feedback_claim_flag.py` passes with no edit). |
| `api/routers/feedback.py` | `KIND_ELEMENTS`, two `if` lines, the join of `list_feedback` | Rewritten to include the rating flags and difference 9. |
| `api/routers/feedback.py` | `from sqlalchemy import select` | Replaced by an import of `select` with `or_` and `true`. |
| `core/feedback.py` | 5 lines of the `trace_id` lookup | Same lookup, but a caller can now give the trace id (a chat answer stores its own). |
| `core/schema.py` | `FEEDBACK_TARGET_TYPES` (1 line) | The same tuple with five more values. |
| `lib/feedback.ts` | `\| "onboarding";` | The same line without the semicolon: five flags follow it. |
| `ArtefactView.tsx` | 9 lines of the reference line; 4 lines of `renderSection` | The reference line moved to `referenceLine()` so that Copy can use it. The section's blocks are the same lines inside a `div.group`. |
| `FindingsView.tsx` | 3 lines of `onToggle` | The same toggle with `finding_opened` before it. |
| `OutputActions.tsx` | about 17 lines | The docstring and `Panel` type (a thumbs-up opens no panel now, as the brief says); `artefactId` optional; `compact` also true for the quiet form; `storedId`; the reasons in `send`. The claim's row passes `onReport`, so it stays compact with its Report button. |
| `OutputActions.test.tsx` | `"Good claim"` (1 line) | The one assertion that the brief allows to change: the note panel now opens after a thumbs-down, so the test presses "Bad claim". |
| `ChatMessages.tsx` | 3 long lines | Each is the same line with the `rateTaskId` prop or the row added. The old Copy button is still there when the row is not. |
| Two test files | 1 import line each | The same import with one more name. |

### Not verified

- No one has seen a score in a real Langfuse project: the tests use the fake client, and
  `correction_scores` is off everywhere.
- I did not open the pages in a browser. The frontend tests cover the row in each of its places.
- The `ponytail:` comments in `api/correction_scores.py` name two known limits: an Undo sends a
  delete for a row that never had a score (one logged warning), and a baseline measure's score
  goes to the ledger step's trace even when the analysts step changed the measure later.

### Deferred seams

In [docs/deferred.md](../../deferred.md) § Product and future capabilities: a rating row on search
queries, themes and a source's appraisal; a row on a Task Agent answer; a copy score in Langfuse;
PostHog clipboard capture (parked by Rosie, 2026-12-09); correction scores for the steps that
store no trace.
