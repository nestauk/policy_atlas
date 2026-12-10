# In-app feedback addendum: use-intent for Theory of change and Options scoping, and the three-week follow-up

Phase 0 plan for the brief of 2026-12-03 (branch `task/062-in-app-feedback`, PR #127).
The headings follow `docs/tasks/_templates/contract.md` where they carry information.

> **Status:** approved. Plan approved (before implementation): 2026-12-03 · Rosie, with
> "yes" to D1, D2, D3 and D4.

## Goal

1. Ask "Would you use this … in your work?" on a Theory of change and on an Options
   scoping comparison report, as on an Evidence search report now.
2. Ask the task owner "Did you use this … in your work?" from 21 days to 60 days after
   the output was completed.

The design is the brief's. This plan does not change it. Where the code makes the brief
wrong or awkward, the point is under [Decisions needed](#decisions-needed-from-rosie).

## Decisions needed from Rosie

Rosie answered yes to all four on 2026-12-03. The recommended answer of each is now the
rule.

| # | Question | Recommended |
|---|---|---|
| D1 | Which check walk does a theory's answer pin to? | The latest successful check walk **that wrote the report** |
| D2 | May the follow-up read also return an answered follow-up when it is asked for one task? | Yes |
| D3 | Is one small table, `follow_up_shown`, and one small `POST` the right way to store the first show? | Yes |
| D4 | May I add three keys to `infra/pa_config.json` (production config)? | Yes |

**D1. The brief's rule loses the trace after a small check.** The brief says: store the
latest successful check walk, and join the trace to its `toc_report` component. But a
check of named links ("Check again", "Find more evidence", "Search for more") is a
successful check walk with no `toc_report` step: `_NAMED_LINK_SKIPS` removes it
(`runtime/toc_plan.py:159`). For that walk `trace_id_for(component="toc_report")`
finds no run and returns `None` (`core/feedback.py:78`), and a score with no trace is
not written (`core/tracing.py:1123`). So after each small check the answer has no eval
label.

- **Recommended:** pin to the latest successful check walk whose `toc_report` step
  ran. This is the walk that wrote the Detailed information that the reader sees. It
  always has the trace. The same walk gives the "completed" time of a theory, so a
  re-check of one link does not start the 21 days again.
- **As the brief says:** the latest successful check walk of any kind. The row is
  stored, but `trace_id` is null and there is no Langfuse score after a small check.

**D2. The output page must know if an answered follow-up can still change.** The
brief says that the read lists nothing for an answered target, and that the owner can
change the answer from the output page until the window closes. The browser cannot
know when the window closes (the numbers are server settings). Recommended: the read
takes an optional `task_id`. With no `task_id` it is the brief's list (unanswered
only). With a `task_id` it returns that task's follow-up while the window is open,
answered or not, with the id of the stored answer.

**D3. The first show in Postgres.** See [The first show](#the-first-show-d3).

**D4. Infra.** The three numbers are settings, so they need a path from
`infra/pa_config.json` to the API's environment. See [Settings](#settings-d4).

## Phase 0 answers

**1. Does the prompt open on an Options scoping baseline? Yes.** The mount's
condition is `feedbackEnabled("use_intent") && !isPublicView && sections.length > 0`
(`frontend/src/views/ArtefactView.tsx:4171`). It has no baseline check, and
`ArtefactReport` draws the baseline of a scoping task (`ArtefactView.tsx:3555` and
`:3614`). The server accepts the answer: `_run_of_report` checks only that the
artefact belongs to the task (`api/routers/feedback.py:225`).

Fix, as the brief rules:
- Frontend: add `!baseline` to the mount's condition (`baseline` is at
  `ArtefactView.tsx:3681`).
- Server: on an `options_scoping` task, a `use_intent` answer is accepted only when a
  `scoping_report` row names the artefact. A baseline gets a 404.

The production flags are off (`"feedback": ""` in `infra/pa_config.json`), so
production has no such rows. A development database can hold some. They stay valid:
the migration does not touch them.

**2. Can `scoping_report.artefact_id` be null for a readable report? In the schema,
yes. In practice, no.** The column is nullable (`core/schema.py:2243`, migration
`d4e7a2c9f1b6:91`). The one writer always sets it
(`options_scoping/assess/report.py:374`; the id is made at
`options_scoping/reads/write.py:1166`). The read model allows null and then returns
no page (`api/read_models/assessment.py:221`), so `ReportView` has no sections and no
trigger. Rule: the target is always `artefact_id`. A report with a null `artefact_id`
gets no prompt and no follow-up. No second target type is needed.

**3. Which component writes the Options scoping report?** `scoping_report`
(`runtime/harness.py:532`; the chains are `ASSESS_CHAIN` and `REPORT_CHAIN`,
`runtime/scoping_plan.py:291-295`). The `component.started` event stores this name
(`runtime/runner.py:6191`), and `trace_id_for` matches on it. The walk is
`scoping_report.capability_run_id`.

**4. Theory of change: the end of Detailed information, and the start of export.**
- End: the `<section aria-label="Detailed information">` at
  `frontend/src/views/toc/TocResult.tsx:534`. I add an empty element with the id
  `toc-detail-end` as its last child, after `ReportBody`. The prompt observes it.
- Export: `TocDownload` (`TocResult.tsx:131`) gives `DownloadMenu` the items of
  `tocDownloads` (`toc/Editing.tsx:254`). The trigger is each item's `onSelect`.
  `TocDownload` wraps each one. "Report (PDF)" prints after an `await`
  (`toc/exports.ts:164`), so for that item the prompt opens on the window's
  `afterprint` event, not on the click.
- Edit forms: all three are `<form>` elements inside `#toc-canvas` (`AddBoxForm` at
  `toc/Editing.tsx:272`, `BoxEditForm` and `LinkEditForm` at
  `toc/EditForms.tsx:55` and `:124`). Two of them keep their open state inside
  `DetailPanel`. The guard is one DOM check at the time of the trigger:
  `document.querySelector("#toc-canvas form") === null`. When the guard refuses, the
  observer stays on and tries again at the next scroll.

**5. Which view is "the tasks list"?** `TasksListView`
(`frontend/src/views/TasksListView.tsx`), the route `/` of the signed-in router
(`frontend/src/routes.tsx:99`). The card goes between `PageHeader` and the list. It
is hidden while the Archived toggle is on.

**6. Which time is "completed"? One rule for each capability.**

| Capability | The latest output | Completed at | Why |
|---|---|---|---|
| Evidence search | The artefact of the latest `synthesis_result` (the Result tab's rule, `api/read_models/repository.py:725`) | `artefact.created_at` | `synthesise` is the last step of the chain (`runtime/task_plan.py:1190`), and the time is on the target row |
| Options scoping | The `scoping_report` row with the highest `generation` | `scoping_report.created_at` | The row is written by the step that writes the report |
| Theory of change | The check walk of D1 | `capability_run.ended_at` | A theory has no artefact row |

**7. Do the tutorials break? No. Two things change meaning.**
- `tutorials/synthetic_feedback.py:311` draws reasons from
  `get_args(UseIntentChangeReason)`. If that list gets the new codes, the same `SEED`
  gives different data, and Evidence search rows get theory reasons. So I leave
  `UseIntentChangeReason` as it is and add separate lists for the two new
  capabilities. The file's checks are subset checks (`:565-566`), so they pass.
- `tutorials/metabase_feedback_dashboard.py:73-78` counts `kind = 'use_intent'` with
  no filter on the surface. When theory and options answers exist, the chart "Would
  you use this report in your work?" counts them too. Not an error. The later fix is
  `and e.surface = 'report_key_findings'`. Not changed in this task.
- `feedback_insights.ipynb` reads the CSV files only. No break.

**Could not verify:** counts in the local database (reports with a null
`artefact_id`, `use_intent` rows on baselines, check walks with no `toc_report`
step). The query was not permitted in this session. The answers above come from the
code.

## The contract change

Public API, so each item is here for approval.

**`POST /api/v1/feedback`, kind `use_intent`** (`api/contract/feedback.py:154`)
- `surface`: `report_key_findings`, and new `toc_result`, `scoping_report`. The
  surface must match the task's capability, else 422.
- `artefact_id`: now optional. Required for an Evidence search and an Options scoping
  task (422 without it). Must be absent for a theory.
- `change_reasons`: the six codes of now, and new `missing_steps`,
  `implausible_links` (theory), `missing_options`, `wrong_assessment` (options). The
  server refuses a code that does not belong to the task's capability (422).
- Target: `("report", artefact_id)`, or `("task", task_id)` for a theory.
- An Evidence search request and its stored row do not change.

**`POST /api/v1/feedback`, new kind `use_outcome`** (a toggle kind)
- Fields: `surface` (`tasks_list_follow_up` or `output_follow_up`), `task_id`,
  `artefact_id` (as for `use_intent`), `use_outcome` (`as_is`, `with_edits`, `no`,
  `not_yet`, `dismissed`), `how_used` (list), `why_not` (list), `note`.
- `how_used` is accepted only with a "Yes" answer. `why_not` is accepted only with
  `no`, and only the capability's change reasons plus `no_longer_needed` and
  `used_another_source`.
- The server refuses (404) when the caller does not own the task, or when no
  follow-up is due for that target.
- Stored payload: the answer, the chips, the note, `shown_at`, `answered_at`,
  `days_since_completed`, `use_intent_event_id` (or null).
- No `shown_at` in the request: the server reads it from `follow_up_shown`.
- Score name `use_outcome`: 2, 1, 0, and the categorical `not_yet` and `dismissed`.
  The trace is the one that `use_intent` uses for the target.

**New `GET /api/v1/feedback/follow-ups`** (optional `task_id`, see D2)
- Each row: `task_id`, `task_name`, `capability`, `target_type`, `target_id`,
  `completed_at`, `outcome_event_id` (null in the list).
- Newest first.

**New `POST /api/v1/feedback/follow-ups/shown`** (see D3)
- Body: up to three targets. Answer: 204.

Both new routes are declared above `GET /{feedback_event_id}`
(`api/routers/feedback.py:853`). FastAPI tries routes in the order of declaration, so
below it the word `follow-ups` is read as an id and the request gets a 422.

**Flags.** New elements `use_intent_toc`, `use_intent_scoping`, `use_follow_up` in
`FEEDBACK_ELEMENTS` (`api/settings.py:20`) and in `FeedbackElement`
(`frontend/src/lib/feedback.ts:11`). The flag of a `use_intent` request now depends
on the capability of the task, so for this kind the flag check moves from before the
task read (`feedback.py:716`) to after it. Both failures are the same 404, so a
caller sees no difference. `use_intent` stays the flag of Evidence search.

## The first show (D3)

One table and one route. Nothing smaller keeps "once per user and target" in SQL.

```
follow_up_shown
  user_id      text  FK app_user
  target_type  text  CHECK in ('report', 'task')
  target_id    text
  shown_at     timestamptz
  PRIMARY KEY (user_id, target_type, target_id)
```

- The browser calls `POST /follow-ups/shown` when a card row is drawn (at most three)
  and when the output page's dialog opens. The server checks that each target is a
  due follow-up of the caller, then runs `INSERT … ON CONFLICT DO NOTHING`. The
  primary key keeps the first time.
- A `use_outcome` submit does the same insert first, so each answer has a show.
- Response rate from SQL alone: eligible is a query on the three output tables,
  shown is this table, answered is `feedback_event` where `kind = 'use_outcome'`.

Two ways that I rejected:
- A row of `feedback_event` with a kind such as `follow_up_shown`. A show is not
  feedback, so each count of feedback must then filter it out. And a toggle kind
  replaces its row, which loses the first time.
- A write inside the `GET`. It marks rows that the user did not see (the card shows
  three; the dialog shows only at its trigger).

Not included: a `surface` column for the first show. Add it if you want the rate for
each surface.

## The migration

One revision, after the head `974c52e17e31`. It follows `d2f4b6a81c39` (the `rating`
kind): a CHECK and the WHERE of a partial index cannot be changed, so each is dropped
and created again, with a frozen copy of each list.

- Upgrade: kinds `+ use_outcome`. Toggle kinds `+ use_outcome`. Surfaces
  `+ toc_result, scoping_report, tasks_list_follow_up, output_follow_up`. Target
  types `+ task`. Create `follow_up_shown`. No existing row changes.
- Downgrade: delete the `feedback_event` rows that have a new kind, surface or target
  type, drop `follow_up_shown`, bring back the old lists. That data is lost, as in
  the `rating` downgrade (`d2f4b6a81c39:66`).
- Rollback in production: turn the three flags off. The downgrade is for a failed
  deploy only.

## Settings (D4)

| Setting | Environment variable | Default | Rule |
|---|---|---|---|
| Delay | `POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS` | 21 | 0 or more |
| End of window | `POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS` | 60 | more than the delay |
| Release date | `POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE` | unset | an ISO date |

- Unset release date: no output is ever due. A missing value must not open a feature
  (the rule of `features_on`, `api/settings.py:63`).
- A follow-up is due when `completed + delay <= now < completed + window` and
  `completed >= release date`. So it is not due at 20 days, due at 21, not due at 60.
- Infra: three keys in the `backend` block of `infra/pa_config.json`
  (`follow_up_delay_days`, `follow_up_window_days`, `follow_up_release_date`), passed
  in `infra/infra/policy_atlas_stack.py` beside `POLICY_ATLAS_FEEDBACK` (`:274`), and
  named in `infra/tests/unit/test_service_wiring.py`. Both environments get 21, 60
  and an empty release date. The `feedback` value stays `""`, so the three flags are
  off.
- `CLAUDE.md` names `base.yaml` for such numbers. This repository has no `base.yaml`.
  The API's own pattern is the environment and `Settings`, so I use that.

## Files

Backend
- `core/schema.py`: the four lists, the `follow_up_shown` table.
- `alembic/versions/<new>_use_outcome_and_follow_up.py`: the migration.
- `api/settings.py`: three flags, three settings.
- `api/contract/feedback.py`: `UseIntentIn`, `UseOutcomeIn`, the reason lists, the
  follow-up models.
- `api/follow_up.py` (new): the latest output of a task for each capability, and
  "which follow-ups are due". One module, so the read and the submit use one rule.
- `api/routers/feedback.py`: `_use_intent` by capability, `_use_outcome`, the two
  routes, the flag of a kind by capability.
- Tests: `tests/api/test_feedback_use_intent_capabilities.py`,
  `tests/api/test_feedback_follow_up.py`, and a migration case in
  `tests/core/test_feedback.py`, beside the existing ones.
  `tests/api/test_feedback_use_intent.py` is not edited.

Frontend
- `views/feedback/UseIntentPrompt.tsx`: takes its words, answers, second step,
  target, surface and trigger from the caller. One component for the intent and the
  outcome question.
- `views/feedback/questions.ts` (new): the words and the reason lists of each
  capability, for both questions.
- `views/feedback/FollowUpCard.tsx` (new): the card on the tasks list. It uses the
  same second step as the dialog.
- `lib/useIntent.ts`: the key takes a target id (no change for an Evidence search).
- `lib/feedback.ts`, `api/feedback.ts`: the flags, the two hooks.
- `views/ArtefactView.tsx` (the mount: `!baseline`, the new props),
  `views/longlist/ReportView.tsx`, `views/toc/TocResult.tsx`,
  `views/TasksListView.tsx`: the mounts.
- `openapi.json`, `src/api/gen/types.ts`: made by `make openapi-sync`.
- Tests beside each component. In `UseIntentPrompt.test.tsx` only `renderPrompt()`
  changes (the new props). No assertion changes.

Infra and docs
- `infra/pa_config.json`, `infra/infra/policy_atlas_stack.py`,
  `infra/tests/unit/test_service_wiring.py`.
- `docs/tasks/in-app-feedback/verification.md` (new, from the template),
  `docs/deferred.md` (the two seams).

## Order of work

One local commit for each step. No push.

1. Backend contract and migration → verify: the migration goes up and down on a
   database with feedback rows; the existing feedback tests pass with no edit; one
   answer for a theory across two checks; a wrong capability's reason is refused; the
   server refuses a baseline. The server rule of each capability is in this step, not
   in steps 2 and 3: a wider contract with no rule behind it would accept a theory's
   answer as an Evidence search answer.
2. Theory of change prompt (frontend) → verify: the prompt opens at the end of
   Detailed information and on export, not before, and not while a form is open.
3. Options scoping prompt (frontend) → verify: opens at the last section of the
   report; a baseline gets no prompt.
4. Follow-up backend → verify: 20, 21 and 60 days; before the release date; owner
   only; not listed after an answer or a dismissal; the paired `use_intent` id; each
   flag off gives 404.
5. Follow-up frontend → verify: at most three rows; a row leaves after its answer;
   the output page asks the outcome question when a follow-up is due.
6. `make verify`, the read of my own diff for deleted lines, `verification.md`.

## Assumptions

- **Process.** The ruling of 2026-11-18 set the task-cycle aside. This brief asks
  for the templates, so I use the contract headings here and write
  `verification.md` at the end. No rubric, no ADR, no review stack. The template
  puts a schema and public-API change at tier 4 (plan approval, ADR, rollback plan).
  The rollback plan is above. Say if you want the ADR.
- **Who is asked.** The intent question: each signed-in reader of the task, as now.
  The follow-up: the owner only.
- **The scoping trigger.** The report has no "Conclusions" section (its last section
  is "Questions for decision makers",
  `options_scoping/assess/report_prompt.py:37`). So the trigger is the last section,
  as the brief allows.
- **One follow-up for a theory, ever.** The target of a theory is the task, and
  `use_outcome` has one active record for each user and target. So after the owner
  answers, a later check gives no new follow-up. A new report of the other two
  capabilities is a new target and gets its own follow-up.
- **Only the latest output.** When the latest output is 5 days old and the one before
  it is 30 days old, nothing is due.
- **While a follow-up is due, the output page does not ask the intent question.**
  An owner who never answered it has `use_intent_event_id` null.
- **Escape and a click outside** count as "Not now" for both questions, as in the
  existing dialog.
- **Cost of the read.** It looks at each active task that the caller owns. The task
  quota is 50 a year (`api/settings.py:109`), so this is small.

## Out of scope

- No scheduler and no email.
- No change to another feedback kind, route, score name or score value.
- No change to the tutorials.

## Deferred seams

For `docs/deferred.md` at the end of the build:
- **Email follow-up.** An in-app follow-up reaches only people who come back.
- **A use-intent question on the longlist.**
