# Verification: 074-scaling-robustness

Evidence for the build of [contract.md](contract.md) by [plan.md](plan.md). Public-safe: no
account ids, addresses, keys or user data. Raw proof output is in `research/proofs/`
(gitignored).

## Progress log (hand-over)

A fresh conversation can go on from this table. One row for each phase of plan § 6.

| Phase | State | Commit | Gate | Open questions |
|---|---|---|---|---|
| Merge of `dev` (a673b8a0, PostHog analytics) into the branch | Done 2026-12-09 | 3b482fde | — | — |
| 0 baseline, proofs, baselines | Done but P7, P11, P14 and the staging baselines (see the table) | — | Baseline green in two parts (see Commands run) | P7 to P11 wait for the owner (AWS sign-ins; approval of P8 and P9; a person runs annex § 12) |
| Added by the owner, 9 December: model call sites use the Responses vocabulary | Done; merged into the task branch | 44bebf65, merge a2bd9adc | With Phase 1's gate (one conflict, in a test) | Owner item 11 |
| 1 foundations | Done | 889b0d3e, 5331d1da, 3279130a | Full `make verify` on the merge commit a2bd9adc: 5,684 passed, 1 failed (the timing test `test_an_option_walk_queued_for_the_shared_pool_is_not_failed_for_time`, which passes alone and also fails under load on the commit before this task); the steps after the tests run by hand, all pass | Owner item 12 |
| 2 the migration | Done. Revision `216c9b734c10`, marked not compatible with the release before | 046f3769 (schema, run models, the 16 status places, the migration lock), 7c1f9566 (generated files, one frontend line) | Full `make verify` on 7c1f9566: 5,690 passed, 1 failed (the same timing test, passes alone); the remaining steps by hand, all pass | P14 on a restored copy of staging is still owed (a local stand-in ran) |
| 3 queue, lease, fencing | Done, in one commit (the removal of the in-memory fence and reservations left no green state between the planned checkpoints) | 0444f93b | Full `make verify`: exit 0, 5,731 backend tests passed, frontend checks pass | Owner item 15; one timing test widened (see the handoff) |
| 4 follow-ons, stop flag, cancel | Done | e144746f (stop flag, the two existing stops on it, cancel, follow-ons in the ending transaction: one commit, they could not be split green), 3de6b788 (the three deploy commands), af663cdb (the take-over command is safe at any later time; a test of the deploy hand-back) | Full `make verify` on 3de6b788 under a load average of 130 to 237: 5,745 passed, 5 failed (three pass alone; the two timing tests failed also alone at that load, each option walk taking about 19 s against an 18 s limit; no timing widened); the steps after the tests all pass by hand. Then `make verify-fast` on af663cdb with the machine quieter: 5,709 passed, 0 failed, typecheck and lint clean | Owner item 16 |
| 5a common step frame | Done | f5096cf8 (the step frame, slots, `cut`, the two fixtures), ca172260 (child walks and joins), c0182135 (shared Evidence search steps, embeddings, the `synthesis_tools` seam), f16b96a9 (the three test fixes for the hang) | Full `make verify` on f16b96a9: 5,789 backend tests, mypy clean, 2,271 frontend tests, all green. Only the final tree was gated; commits 1 to 3 were split by file from it. One earlier full run failed because the local Postgres crashed and recovered mid-run (connection errors only) | Synthesis still holds one transaction across its model calls until the Evidence search lane of 5b converts it. `take_children_as_found` and `cut_open_attempts` are built but no resume path calls them yet (Phase 6). No own test for `screen_full` |
| Join of the lane branches (`task/074-api`, `task/074-load`, `task/074-frontend`, `task/074-infra`) into the task branch | Done, no conflict | 9b10aaaf, 0b57b22b, bfc2c636, dddb8266 | Full `make verify` on dddb8266 with the API file regenerated, twice. Run 1: 5,850 passed, 1 failed (`test_pa_ops_login`: another test file switched off the shared ops role's login at that moment; an old race, both files as on `dev`; passes alone). Run 2: backend 5,851 passed, mypy clean, 229 passed in the next suite, drift-check OK; **the frontend type check failed**: the browser lane's mock frames and reducer do not yet match the server's real frame shapes (`run.resumed`, `stage.restarted`, the nullable `attempt` and `start`). Fixed in 04f9e72c (`frontend-designer`): `make frontend-verify-fast` green (2,309 tests in 167 files, type check clean), drift-check OK | Nothing in the backend writes a `run.resumed` event yet; Phase 6's resume path must. `stage.restarted` names no sections, so the browser drops every unfinished live draft; correct while only one stage streams drafts |
| 5b three lanes | Evidence search, Theory of change and the read queries: done and joined (cc98a8a6, fc200c56, 38ba209e). Options scoping: done on `task/074-5b-os` (af70cd2b, 0c84eca2), joined after the join fixes. Open: D5 in the frame's short write; `inherit`; the shortlist note route | see Review handoff for each lane's commits | Each lane: its own-area tests, type check and lint (the owner's gate rule). Gate on the join of Evidence search, job routes and read queries (fc200c56): 5,835 passed, 5 failed: two timing tests, one sign-in test that fails under load, and two real cross-lane faults (the list of reviewed capability branches; the load script's use of the Task Agent route), in repair | D5 goes to the Phase 6 brief |
| 6 stored state, resume | Done; joined as c501c561 (two import conflicts with Phase 7, resolved by the lead; the 62 tests of the shared files pass) | d4bd54af (stored state, the builder, resume, children, the resume limit, the parity test: one commit, no smaller split was green), 2ba68baf (`stop_requested`, `end_reason`, the stage and label on `run.resumed`), 93b66d48 (D5), 3b2c372f (D7; `inherit` and the shortlist note route), 86395e65 (dead helper) | Lane gate under a load average of 50 to 400: 3,571 passed, 2 stream time-outs and 1 teardown error, all three pass alone; mypy, ruff, prompt-guard, drift-check clean; the parity test alone: 5 chains passed in 714 s. Full gate: with the join | The deploy hand-back is not complete (Phase 10 app side closes it). Not tested: a crash during a boundary's own writes (its steering events can then appear twice); a kill inside a step for steps other than acquire and screen. A child taken again gets a fresh start time, so its time limit starts over |
| 7 limiter, pacers, caps | Done but two parts (see Open questions); joined as d7ed1811 | 2de32ffa (the limiter at the call seams), 1cc7787e (nested waits), 761462a6 (fair process slots), 5878e0b2 (shared pacers), 310091c8 (the output-cap table), 8e8efba5 (the token guard), 1fcb0ec3 (metrics) | Lane gate on the final tree: `tests/core tests/runtime tests/stubs` and the pacer and settings files 1,562 passed; `tests/evidence_search tests/options_scoping tests/theory_of_change` 2,839 passed; mypy, ruff, prompt-guard, eval-check clean. Full gate: with the next join | E5 is half built: the table of output caps exists and a test keeps each constant equal to its row, but the call sites do not read from it, because most constants sit in hash-pinned prompt files (the lead moves them when the new caps are set, with one re-pin); "a call that ends at its cap is logged and counted" is not built. Fairness between tasks on the three walk pools is not built. The limits and the token cap are settings with no value yet in any environment (Phase 10 wires them), so the limiter and the guard are off until then |
| 8 notices, ticks, streams, jobs | Part one built on `task/074-api` (from 0292a0be), not yet merged into the task branch: the listener and streams that read on notice (B2, S7), `: replay.done`, the tick store (B3), access notices (B4), the user stream `/me/events` (S5), J3, 503 `busy` and the 5 s lock wait for requests (D2, D4, S3), L6, L8, `X-Release`, the release test, the chat-cancel half of B5. **Not built: J1 (all six routes, `model_job`, the job executor and sweep, the J1 frames) and the compile half of B5**; they need `api/continuation.py`, which the API lane could not touch | 4eb0d96a, 239a7255 | `make verify-fast` under a load average of 90 to 230, never green in one run: 5,710 passed and 4 failed before the first commit; 5,709 passed and 11 failed before the second (one run in between hung, see Known unverified items). All failing files pass alone (84 tests); typecheck, lint, eval-check clean. No timing widened. The join's gate decides | Part two (9d500764 on `task/074-5b-j1`, not yet joined): four of six J1 routes answer 202 (Task Agent turn, check-in free text with the stored compile and its owner-only read, Theory of change review, plan patch), the job store, the lost-job sweep, the turn lock; narrow gate `tests/api` 1,323 passed, 1 load failure that passes alone. **Still open: `POST /options` and the Theory of change upload**: both need `model_job.kind` widened (a small migration) so that a lost job can be reported; a third agent does them after the read-queries lane's migration is joined |
| 9 the browser | Part one built on `task/074-frontend` (not yet merged into the task branch): the mock frames, the stream client, the read policy, refetching by stage, the 22 timers, the hidden-tab close, the section-text rule, the agent pane's error code, unknown status and the reload on a newer release, loading. Part two (the visible states of the design annex, the J1 routes on the client) waits for the owner's view of the annex | 2c90ad6d to 6852d129 (10 commits) | `make frontend-verify` on 6852d129: typecheck, lint, 2,307 tests in 167 files, build. Under machine load some gate runs lost one to three tests of the ops app to a 5 s timeout; they pass alone | Annex questions 1 to 3 |
| 10 infrastructure and deploy | Infra side built on two branches, not yet merged into the task branch: group 1 on `task/074-config` (off `dev`, for its own pull request); group 2 on `task/074-infra` (on top of group 1). The app side (worker entry point, drain, protection calls, the scheduled handler, the three one-off commands, tracing set-up) belongs to the backend phases | Group 1: 7b2737b1 to 4227574f (6). Group 2: 183e78f1 to 7f1d04c0 (13) | On 7f1d04c0: `make -C infra test` 229 passed; deploy shell tests, `audit-paths`, `rules-check` pass. Staging `cdk diff` saved for each group in `research/proofs/` | Owner items 7 to 10, 13, 14 |
| 10 app side | Done; joined as 15e500dc (one conflict in `runner.py` with Phase 11's log binding, resolved by the lead; the 56 tests of the shared files pass; mypy and ruff clean) | 2b4e7403 (drain and the stop signal), db32b933 (ECS task protection), 117346d5 (the scheduled function; snapshot pruning is now `python -m policy_atlas.ops.prune_snapshots`), 158d6d0a (the token cap and share reach the containers), 9e0ed46c (`VITE_RELEASE`), f6a8ccf4 (deployment note and one runbook) | Lane gate: `tests/runtime tests/ops` and six `tests/api` files 1,275 passed, 0 failed; infra tests 230 passed; mypy and ruff clean. Full gate: with the join | `MODEL_CALLS_*` have no value in any environment (the plan takes them from the load test, H4), so the limiter stays off until then. `RUN_RESUME` is off in staging and production (the first deploy refuses otherwise; the rollout turns it on). Not tested under a deploy stop: the Theory of change and assessment chains, grandchildren |
| 11 metrics, logs, tracing, runbooks | App side built and joined (2d969451); runbooks were written in Phase 10's infra lane. **Open: the rest of G3's list and one G5 field** (see Open questions) | 41c0c179 (the EMF backend and the metrics the alarms and dashboard read), b8866942 (log fields), ac693b11 (OpenTelemetry traces), be259b8e (the signal table in `docs/runbooks/README.md`) | Lane gate: `tests/core tests/runtime tests/api` 2,822 passed, 1 failed (the SQLite logging test that 044a4602 on the task branch fixes); mypy, ruff, prompt-guard, audit-paths clean. The full gate ran once on the final tree; the first two commits were split from it afterwards and not tested alone. After the join: the 35 tests of the shared files pass | Not built from G3: runs started, running and resumed; tokens a minute by tier; calls that end at their output cap. Not built from G5: the opaque user id on the lines that start and end a run. `otel.shutdown(timeout_s)` is not yet called on the stop path (Phase 10 app side owns that path) |
| 12 load-test tooling | Built on `task/074-load` (from 0292a0be), not yet merged into the task branch | fbf07c72 (stubs that take real time, report token counts and inject faults; the profile), 2b987a4c (the load scripts, their tests, the README) | On 2b987a4c under a load average of 120 to 250: typecheck, lint, build, `eval-check`, `audit-paths`, `rules-check`, `prompt-guard` pass; backend tests 5,757 passed, 5 failed, and all 5 pass alone (two known timing tests; the SSE backlog test; `test_task_first_partition_returns_the_same_rows`; `test_workers_claiming_at_once_never_pass_the_ceiling_or_share_a_run`, which is the test of the hang). No timing widened. Not yet green in one run: the join's full gate decides | The profile's token counts, `search.openalex` and `fetch` are placeholders until real runs replace them. The local end-to-end run (4 runs, then 6 at a hold of 3, all succeeded) is a laptop figure |
| Full gate on the task branch at 8fea4543 (phases 0 to 5b, 7, 8, 9, 12 and the test repairs; not yet Phase 6) | **Green, one run, exit 0** | 8fea4543 | Full `make verify`: backend 6,048 passed, 0 failed (25 min 40 s); mypy clean on 745 files; 229 passed in the next suite; drift-check OK; frontend 2,353 tests in 168 files passed; build and the other checks pass. The first all-green run since the lanes were joined. The frontend test that an agent reported as failing at its base (`ArtefactView.publicView.test`) passes here | |
| Gate on the task branch with Phase 6 and the client follow-up (13c6987a) | Green in two parts, not one run | 044a4602 (fix), 13c6987a (join of `task/074-fe3`: b42f4314, 71f5b39a, 06941df6) | Full `make verify` on c501c561 beside three lanes' test runs (72 minutes): backend 6,062 passed, 1 failed: `test_db_error_log_hides_bound_values` opens SQLite through the engine helper, which Phase 6 gave Postgres-only connect arguments; fixed in 044a4602 (the limits are set on Postgres connections only; the 33 tests of the three affected files pass). All five chains of the resume parity test passed in that run. Then, on 13c6987a, the steps after the tests by hand: mypy clean on 750 files, ruff clean, eval-check, audit-paths, rules-check, prompt-guard, font-guard, drift-check OK, frontend 2,360 tests in 168 files, build. **Not rerun: the backend suite on 13c6987a** (the fix and the frontend-only join came after it); the exit gate covers it | The parity test is slow (about 12 minutes alone) |
| Full gate with every phase merged (15e500dc) and the follow-up | Backend one failure, fixed; steps after the tests not yet rerun | d7130147 (the egress guard names `runtime/task_protection.py`), 4b72cf77 (join of `task/074-obs2`: 8f2b2810, ec2a8925, ce37a113, e345678a, 1c587f9e) | Full `make verify` on 15e500dc: backend 6,093 passed, 1 failed: `test_acquire_module_has_no_http_client`, the egress guard, on the new task-protection module's use of `urllib`. The lead read the module (one address, the container agent's `ECS_AGENT_URI`; a fixed body; no project data) and added it to the guard's list with the reason. Follow-up lane gate: 2,287 passed, 0 failed; after its join: ruff and mypy clean on 760 files, the 444 tests of the shared files pass | The exit gate reruns everything in one pass |
| Merge of `dev` (1bd74101: in-app feedback, the synthesis evaluation, two fixes; 186 files, twelve migrations) | Done on `task/074-devmerge`, joined into the task branch | 63862f34 (the merge: 20 conflicts, both sides kept), f2418c03 (one migration head `2a16b6fcd0fe`; a compatibility marker on each of dev's twelve revisions, `c8e2a5f71d46` False because it drops columns the release before writes), cd66c04e (the run-finished analytics event moves to the one run-end hook), 82518afb (a step's trace id goes through the fenced write), a8d91fbe, 5d5882d0 (a test of this task that waited 120 s on a signal never sent; now about 2 s) | Full `make verify` in one run up to the frontend step: backend 6,284 passed, 0 failed; okf-validate, eval-check, infra 232, audit-paths, rules-check, prompt-guard, drift-check pass. Frontend: 28 tests in 5 of dev's feedback test files fail locally on Node's own storage (the known local difference; CI uses jsdom's); with `NODE_OPTIONS=--no-experimental-webstorage` 2,495 tests in 187 files pass and the build passes | Owner's direction, 10 December: feedback is changed to fit the new architecture, with no workaround. Reported and not changed, for the owner: the missing-paper lookup runs in a thread pool in the API with the browser polling (the new form is a stored job with stream frames); `follow_ups` without a task id runs queries for each task and has no caller left; the problem report could send the end reason; the PostHog client's set-up is outside the one build path. Not checked: a live run with Langfuse or PostHog in worker mode |
| Slow tests made lighter, on the owner's word (11 December) | Done in four areas and joined (92a56577, 98a56a2c, 56c17e30, 67687874); a `slow` marker, and `make test-fast` runs `-m "not slow"` with the ingest file back in (f1786c5b, 9341139c) | `task/074-ta` (7 commits), `-tb` (4), `-tc` (6), `-td` (3); no product code changed; 5 tests deleted, each with a named test shown to fail for the same fault; every lightened test but one proven by breaking its rule | **Measured alone on the machine (load 22 to 64):** fast suite 14 min 46 s (6,276 passed, 2 failed); full backend suite 18 min 17 s (6,289 passed, 1 failed); the full suite took 35 min 16 s before, under heavy load, and 25 min 40 s at the last fairly quiet run. With `--dist loadfile` the fast suite ran 11 min 52 s but 25 tests failed and 5 errored (tests of one file disturb each other on one worker): not adopted | **Three failures to examine, each in one run only:** `test_a_run_whose_worker_is_told_to_stop_goes_back_whole…[longlist-True]`, `test_an_option_walk_past_its_time_limit_stops_before_its_next_step`, `test_the_reply_label_reaches_the_caller_before_any_text`. The fast suite is not yet much faster than the full one: its slowest tests are migration round-trips (25 to 38 s) and whole-run tests |
| Three tests that each failed once, and the lean fast suite (11 December) | Two were product faults, fixed; fast suite 8 min 38 s; **the full suite fails one stream test in each run, cause not yet found** | a5146d21 (the task lock is `FOR NO KEY UPDATE`: two lock holders still exclude each other, a walk's foreign-key checks no longer wait on it), d1dc090c (a parent's cut of a child goes through the retrying write), 0fe649a6 (test), a0ea8cf3, 72b0e64a, c26a5c29, f4373d53 and two more to f5978f26 | Alone on the machine: `make test-fast` 518 s and 522 s, 6,170 passed (was 889 s); `make test` 925 s and 929 s, 6,294 tests with 1 failure in each run: `test_sse_skips_an_ephemeral_message_that_cannot_be_encoded_and_keeps_streaming` (passes alone, with its file, and in both fast runs); mypy and ruff clean | (1) Deploy drain: a child's step-opening write lost a deadlock with the parent's hand-back under the task lock, and was recorded as failed, because step openings are not tried again; this reverses the lead's recommendation on owner item 28 (now fixed at the root). (2) An option past its time limit could get the generic failure reason when the parent's cut lost a deadlock with the child's step end. Fast lane: 44 older migration tests are `slow`, guarded fast by `tests/core/test_migration_head.py` (the newest revision down and up; the database at head equals the schema); 64 cut-and-run-again cases are `slow`, with one end-write and one item-write case kept fast for each matrix, each proven by a break; RSA test keys are made once for each process. Target of 7 min not met. Open: step-opening writes still have no retry (in work) |
| The stream test that failed in each full run; step openings tried again | Fixed; **both backend suites green alone on the machine** | d65fa2b8 (the live-progress hub), bd77d46f (step openings and a walk's other repeatable writes go through the retrying write) | `make test-fast`: 6,172 passed, 8 min 46 s. `make test`: 6,296 passed, 0 failed, 15 min 11 s. mypy clean on 787 files, ruff clean | The stream failure was a product fault: the hub's sweep (every 10 s) forgot a run that had no stage at that moment (before its first tick, or between two stages), so the run's live progress stopped reaching the tick store without any log line; reproduced by forcing a sweep in that window; fixed by keeping an idle run's memory until the time-to-live; very likely the cause of three other stream time-outs seen under load (not reproduced one by one). Not this cause, still open: `test_streams.py::test_a_new_event_reaches_a_stream_after_its_notice_and_nothing_is_read_between` (a guess: the listener connects after the test's fixed 0.2 s). Not converted to the retrying write: the join's end (its callbacks change Python state), 20 `with io.write()` item writes. Noted, unchanged: a deadlock is classed as "database unreachable" and waited out with a 0.5 to 5 s pause; the share-refresh thread of a process is never stopped |
| Step 5c, simplify: four read-only reviews (reuse, simplification, efficiency, depth), then fixes | Done (see "Simplification"). First: the frontend clean-up (3c2d8509), one retry loop and one run end (e77ee521), the event number at commit (339c579e to 338aeecd). To do: the backend clean-up with the owner's four rulings, a frontend follow-up | see the rows of Review handoff | After the event-number change, alone on the machine but under load from elsewhere (load 30 to 60): `make test-fast` 6,197 passed (641 s); `make test` 6,322 passed, 0 failed (1,095 s), with the six resume parity cases, the deploy-drain tests, both rewritten lock tests and the new stress test passing; mypy clean on 788 files, ruff, prompt-guard, audit-paths clean | The working list of every finding and its status is `research/simplify-findings.md`; the study and decision for the event number are in `research/event-order/` |
| Step 5c, the backend clean-up with the owner's four rulings | Done; the step signatures followed at the last join (4eb3cb1f) | e528ec6f to f2a65110, 24 commits (`deep-reasoner`) | `make test-fast` 6,197 passed (11 min 46 s at a load of 21); `make test` 6,322 passed, 0 failed (18 min 58 s at a load of 54); mypy clean on 795 files, ruff, prompt-guard, eval-check, audit-paths, drift-check clean; infra 233 passed | Rulings: revision `ad1f84ef6d8b` adds `ix_event_log_run_status` (partial, the run-status event types) and `ix_task_owner`, built without blocking writes; the plan on 350k seeded events goes from a parallel scan (8,171 buffers, 34.6 ms) to index scans (62 buffers, 1.0 ms); laptop figures. The problem report reads the end reason and the stop flag from the run's row; the request rejects those two fields. The tick frame has no `dropped`. The slow timer is 60 s. Not done: steps still accept a plain connection through `as_step_io` (about 89 uses in 44 files; tests only). Skipped: the tick writer's repeated fence check (the finding no longer applied); reading the children's acquired count only on a status change (the "S sources" line would lag). The audit of direct `event_log` queries (by a read-only helper agent; not re-traced by the build agent): no site can miss its own event in production; two can only in the one-connection mode that tests use (`check/judge.py` `_walk_picks`, `check/selecting.py` `_link_candidates`); not fixed |
| 13 join, simplify, exit | Done but the end-to-end run and the last gap lane (in work, 11 December): simplify done; spec changes applied; exit gate green on feb519ae | feb519ae | `make verify` exit 0: backend 6,417, infra 238, frontend 2,526 | See "Commands run" |
| 14 staging | Not started: needs the owner at each AWS change | | | |

**Gate map changed by the owner, 10 December.** The plan's map has each lane run full `make verify` before it hands back. From Phase 5b on: each lane gates with the tests of its own area, the type check and lint; the lead runs the full suite once at each join, one run at a time. Full `make verify` stays at phase ends that touch the schema and at the exit. Reason: five lanes that ran the suite together took 40 minutes and more for a 12-minute suite, with false timing failures, one 48-minute hang and one local database crash.

How the gates run in this worktree: `COMPOSE_PROJECT_NAME=policy_atlas make verify
TEST_DATABASE_URL=postgresql+psycopg://policy_atlas:policy_atlas@localhost:5432/policy_atlas_074_test`
(the worktree's folder name differs from the compose project, and the main folder's suite owns
`policy_atlas_test`).

## Phase 0: proofs

Each proof's note is `research/proofs/<id>.md`. A "no" is a stop.

| # | Proof | Answer | Gates |
|---|---|---|---|
| P1 | State-field table; stored size | **Pass, with two fields added to Decision 4.** 46 fields carried between steps: 14 stored, 21 rebuilt from rows, 11 built by the worker. Over 189 step boundaries of 11 stub chains the largest stored state is 4,731 bytes (limit 256 KB). The two additions: the "run unattended" switch and the walk's current plan id and version (an amendment mints a new plan id, and the row's `plan_id` is written once) | Phase 6 |
| P2 | A parent re-joins its children | **Feasible.** With a shim of about 40 lines, no child ran twice to completion and none was lost, whether the parent died before or after the fan-out record. Today's code loses 2 of 3 children in the first case, and in the second leaves a child row `running` for ever, which blocks the next start. The note lists the ten things today's code lacks; annex § 4.2 plans most | Phase 5a |
| P3 | What a cut step leaves | **Matches the annex, but for one row.** `toc_judge` writes each link's counted hash in that link's own transaction, not at the end (`theory_of_change/check/judge.py:474-486`). Not run: a `first_read` cut and the assessments fan-out (their siblings were) | Phase 5a |
| P4 | Notice cost; `LISTEN` across a reconnect; unlogged table | **The cost part fails the 5% mark as written; the other three parts pass.** A separate `SELECT pg_notify` adds about 40% to a small transaction for one writer (+1.09 ms). Sent inside the insert statement it adds 5.5% mean and 2.2% at the 95th percentile (+0.26 ms) for one writer, and 14.4% mean with 8 writers, because Postgres takes one database-wide lock for notices at commit. A killed listener was detected in 24 ms and the notices sent in the gap were lost, so a stream reads the table once after every reconnect; a frozen backend is caught only by a ping with its own timeout. An unlogged table was no faster than a logged one (18.7 ms against 21.2 ms for a 200-row upsert, within noise); Aurora support not proven locally. A payload of 7,999 bytes passes and 8,000 is refused. Laptop figures. Owner item 6 | Phase 8 |
| P5 | Appended section text after a reconnect | **Fails with today's frame; a fix is proven.** Today's reducer joins text on with no check. Once the draft is a database row read beside notices, a delta already inside the snapshot, a delta sent twice, and a restart sent as appends all duplicate or keep stale text. A frame with a restart counter and a character offset (`attempt`, `start`) and a five-line reducer rule is right in every case tried. This adds two fields to `artefact.section_delta`: owner item 1 below | Phase 8 |
| P6 | Stream and frontend with `component.completed` in the step transaction | **Pass.** Three stub chains (Evidence search, a longlist with 3 child walks, a Theory of change check with 6), completion written in the step's transaction, before and after `run.completed`: stage frames for each walk and `walk_stages` equal today's in all 9 runs. The real frontend reducer gives the same state after every frame (16 cases, and 200 random reorderings of child frames). One reader of the old order: the synthesise summary pass adds its usage to the later append; Decision 3 already moves that pass into the step | Phase 1 |
| P7 | Counts of old-shape data in staging and production | Waits for a person | § 9 |
| P8 | AWS task protection, rollback, long deploy, no pinned count | **Yes to all five** (owner approved 9 December; a throwaway service in staging, removed after). A: a protected worker stayed up through a rolling deploy at a wanted count of 1 and was stopped 20 min 5 s after it asked for protection; the new task's protection was not refused; CloudFormation accepted the raw `EarlySuccessCriteria` override on `aws-cdk-lib` 2.261.0 and the deploy took 119 s. B: a scale-down stopped no protected task before its protection ended (the unprotected task that was stopped was also the older one, so the choice is not proven). C: a failing image rolled back with no person, and the old protected task stayed up. D, shortened: with a task protected for 200 minutes, two more deploys finished in under 3 minutes each, and the task was still up 30 minutes later; the 3-hour mark was not watched. E: with no pinned count the count held at 1; it went to 0 only when the scalable target was set to 0 and stayed 0 after a no-change deploy, so the deploy script must restore the range itself. Three facts for the script: `aws ecs wait services-stable` hangs while an old worker drains (wait on the service deployment); `runningCount` reads 0 while a stopping task still runs (use `list-tasks`); the laptop's AWS CLI does not show `earlySuccessCriteria` | Phase 10 |
| P9 | Staging account calls each model; retention; role credentials | **Pass** (owner approved 9 December). Luna, Terra and Sol answered on the Responses endpoint and Cohere embeddings answered, from the staging account with role credentials and no stored key (a short-term Bedrock key made from the role). Retention mode reads `inherit`; nothing was changed. No single weighted-token metric exists: `InputTokenCount`, `CacheWriteInputTokenCount` and `OutputTokenCount` exist account-wide and sum for a UTC day (production, 8 December: 34,799,577 weighted) | E4 |
| P10 | State of the Omni space on staging | **Partly read.** Transaction Search is on; log group `aws/spans` exists (30 days, empty); the two Omni roles of 25 November exist. The space, domain and dataset integration were not listed: the installed AWS CLI has no Omni commands | G6 |
| P11 | What a firewall block does in a browser today | Waits for an AWS sign-in | L5 |
| P12 | The lease in an outage | **Pass for the outage the plan names, with one hole found and closed.** In a simulated 180 s outage no run stopped, none was resumed, and the 4 waiting step-end writes landed after it. The hole: a claim statement in flight when the outage starts can land right after it, before the owner renews. Fix taken (no schema): the claim judges the "90 s of own heartbeats" rule again just before its commit and rolls back if it no longer holds. Also pinned: the rule uses heartbeat completion times; the allowed gap between heartbeats stays under 50 s; the heartbeat opens a fresh connection after a failure. A simulation with injected time, not real leases | Phase 3 |
| P13 | Query plans for the D9 pages and candidate indexes | **Done.** 12 indexes justified, 9 candidates not (list in `research/proofs/P13-query-plans.md`). Seed size assumed (150 tasks, 5 large), because no production row counts were on file. The three D9 page faults are confirmed with file and line. Two found items outside the list: `child_acquired_total` reads the whole event log; the link-label join's plan shape | Phase 2 |
| P14 | The migration on a restored copy of staging's database | **A local stand-in passed; the real proof is owed** (it needs a restored copy of staging, at the rehearsal). On a seeded local database with old-shape rows added: up, down and up again ran; before, 1 task held two active runs; after, none, and the older run was ended as `interrupted`; 70 tables became 75 and back. Laptop times: about 2 s each way | Phase 2 |
| P15 | The limiter with a parent that waits on children | **Pass, with one rule sharpened.** No deadlock at a limit of 1 under the rule "a walk holds no slot while it waits on children"; holding one does deadlock. The fairness figures of C5 hold only when the limiter serves the task that holds the fewest places first, then in turn order; pure turn order fails them at 2 and 3 tasks on a limit of 5. The prototype is about 90 lines | Phase 7 |
| P16 | Server shutdown with open streams | **Fails today, passes with the limit.** Today's flags: the shutdown code never runs and the server is killed at 120 s. With a graceful limit of 100 s: shutdown code at 100.2 s, but every stop takes 100 s and streams end with a broken read. With streams that watch a shutdown event (scratch stand-in): exit in 0.3 s. Phase 8 adds the event to the stream routes. Laptop times | Phase 10 |
| P17 | Langfuse and the tracing library: one tracer or two | **One today; the fix is proven.** Langfuse registers the global tracer provider, so a second exporter would receive every model-call span with prompt text. Giving Langfuse its own provider (`Langfuse(tracer_provider=…)`) and making the app's provider global sends spans where intended; model-call spans reach the second exporter only when a setting adds it | Phase 11 |
| P18 | Fonts as `woff2` | **Yes.** Zosia is already `woff2`; the five Averta files convert with `fonttools` (143,584 → 68,024 bytes for one). A person uploads the converted files to each environment's fonts bucket; the licence's terms on conversion are the owner's to confirm | L10 |
| P19 | A throttle in the middle of a streamed answer | **Recorded.** A 429 before the stream opens is a `RateLimitError` and is retried. A throttle after text has started arrives as a plain `openai.APIError`, which today's classifier does not retry. Chat and the Task Agent retry once before the first text only; after text went out the user keeps the partial text and a failed line with Retry. Synthesise and Theory of change streams wipe the partial text and fall back to one call without streaming. The three steps that stream a structured answer have no call-level retry: only the runner's second try of the step. Effect on Decision 7, resolved inside it: the one retry layer learns the mid-stream throttle shape, and retries it as a throttle when no text has reached a user | Decision 7 |
| P20 | Fencing under load | **Pass.** 48 writer threads for 60 s (45,363 commits): heartbeat wait at most 51 ms, claim scan at most 334 ms, fence check at most 149 ms, 0 deadlocks, cancels 17 of 17, 30 stale writes refused, no sequence gap. Three statement details the build must follow: the claim's lease test is a `NOT EXISTS` subquery (a join with `FOR UPDATE` locks worker rows and stalls heartbeats); the claim and the cancel lock the run row `FOR NO KEY UPDATE` (a child insert's foreign-key lock blocks `FOR UPDATE`); a cancel follows the lock order, task row then run row (the other order deadlocked with a walk write). Laptop figures | Phase 3 |

## The state-field table of Decision 4, signed by the lead (10 December)

The table is in `research/proofs/P1-state-fields.md` (46 fields, read at 3b482fde). Signed as it
stands, with the two additions the proofs already ruled:

- **Stored in `run_state` (14):** step outcomes; flagged events; completed components;
  `follow_on`; watch agent on or off; the "run unattended" switch; the current plan id, version
  and row id; the five join flags (option searches joined, options assessed, and the three
  Theory of change joins); the retry count of each step; the slot counter of each step.
- **Rebuilt from rows by `continuation_state.build` (21):** fields 15 to 35 of the table. Four
  of them are not rebuilt today and Phase 6 must add them: `scope_context` and
  `parent_capability_run_id` (a resumed Theory of change walk would raise, a resumed child
  would skip its cut-off check), and the child lists of the two fan-outs, read from the child
  rows by parent id.
- **Built by the worker at claim (11):** fields 36 to 46 (backends, sinks, hooks, engine, live
  tick registration, handles, the trace user).
- **Rules for the builder:** the watch agent's on or off is the stored value, never today's
  resume default (which switches it on); `follow_on` survives a claim and the three state
  rebuilds after an amendment; the most recent attempted run falls back to the latest attempt
  that is not `cut`.
- Largest stored state measured: 4,731 bytes, against a limit of 256 KB.

## Output caps (E5): the owner's ruling, 10 December

The contract's rule (a cap is at most twice the largest output over at least 30 traced calls)
gave 30 changes. The owner narrowed it: change only the sites with at least 200 measured calls,
and none in Theory of change. That is 12 sites. Measured on staging and production traces from
23 November, output and reasoning tokens together (`research/e5/results.md`):

| Site | Cap before | Calls | Largest output | Cap now |
|---|---|---|---|---|
| Classify a document | 8,192 | 37,310 | 1,732 | 3,500 |
| Extract findings (ICF) | 32,768 | 204 | 12,722 | 26,000 |
| Extract findings (IOF) | 32,768 | 204 | 12,155 | 25,000 |
| Search query generation | 8,192 | 654 | 710 | 1,500 |
| Option placement | 8,000 | 264 | 651 | 1,400 |
| Option screen | 6,000 | 676 | 1,686 | 3,400 |
| Longlist assignment | 16,384 | 589 | 6,211 | 13,000 |
| Task Agent planner | 16,384 | 267 | 2,036 | 4,100 |
| Report writing (all its calls) | none | 4,744 | 2,385 | 4,800 |
| Ranking | none | 296 | 3,021 | 6,100 |
| Grounding judge | none | 2,129 | 2,890 | 5,800 |
| Theme grouping | none | 424 | 3,341 | 6,700 |

Not changed, against the contract's wording: 17 sites with 30 to 199 calls whose cap is above
twice their largest output (among them the five Theory of change sites), and group clustering,
which keeps no cap (111 calls). The full list the rule gives is `research/e5/proposed_caps_all30.json`.

### The owner's final ruling on output caps, 12 December (replaces the table above as what is built)

The owner asked why caps exist at all and ruled: **caps are loose safety limits**, not tuned limits ("Yeah caps as loose safety limits"; then "Yes go for it" to the values below). Reasons recorded: the quota saving from tight caps was a design assumption that nothing has measured; hidden reasoning tokens count toward the cap, so a hard input can be cut though its visible answer is short; and the classify prompt file carries an earlier measurement with a largest output of 3,610 tokens, above the tuned cap of 3,500 that this task had set from a two-week window. Contract E5's rule (a cap at most twice the largest output seen) is therefore **not** what is built; the contract line is to be reworded at the review.

| Site | Before this task | Tuned (10 December) | As built now |
|---|---|---|---|
| Classify a document | 8,192 | 3,500 | 8,192 |
| Option placement | 8,000 | 1,400 | 8,000 |
| Option screen | 6,000 | 3,400 | 6,000 |
| Longlist assignment | 16,384 | 13,000 | 16,384 |
| Task Agent planner | 16,384 | 4,100 | 16,384 |
| Report writing (all its calls) | none | 4,800 | 16,384 |
| Ranking | none | 6,100 | 16,384 |
| Grounding judge | none | 5,800 | 16,384 |
| Theme grouping | none | 6,700 | 16,384 |

The two extract sites and search query generation keep their earlier caps (they were never lowered in the built code); group clustering keeps no cap. Net effect of contract E5 as built: four sites that had no cap have a loose one; a call that ends at its cap is logged and counted (`model.calls_at_cap`, with its alarm); one table lists every cap (`core/output_caps.py`), kept equal to the constants by a test. Changed: nine number lines, the table, the capture script and its fixture (cap numbers only), 8 of 77 prompt hashes re-pinned; no prompt text.

**What a cut answer does** (read from the code, not run; the owner ruled "leave as is"): the client raises `AnswerCutOff`, does not send the request again, logs and counts it; the cut output is never used. Report writing leaves the part out or tries a simpler way; ranking tries the batch once more and falls back to a fixed order; the Task Agent and chat end the turn with a failure; a scoping read fails for that document; every other site treats it as a failed model call.

**Gate on this change** (lead, one run, alone, before the commit; committed as 357d932d): `make verify` exit 0: backend 6,440 passed, 0 failed (14 min 12 s); mypy clean on 801 files; infra 238; prompt-guard 77 files unchanged after the re-pin; audit-paths, rules-check and drift-check clean; frontend 2,526 passed in 191 files. Log: `research/logs/exit-gate-4.log`.

## Items for the owner's ruling

Found in the build. The lead recommends; the owner rules. Nothing here is built until ruled,
unless the row says it is inside the contract.

| # | Item | Found in | Recommendation |
|---|---|---|---|
| 1 | `artefact.section_delta` gains two fields, `attempt` (a restart counter) and `start` (the character offset of the text). A public frame change that plan § 2 does not list. Without it, streamed section text can show twice after a reconnect once ticks come from the database. `mode` stays, so the release before still reads the frame | P5 | Yes. Additive, so it follows the two-release rule of § S5 |
| 2 | `child_acquired_total` (`runtime/option_search.py:591`) reads the whole event log on each progress poll (30,172 pages on the seeded copy): no `task_id` filter and no index by attempt | P13 | Yes, in Phase 5a with the join: add the task filter (no schema) |
| 3 | The link-label join (`options_scoping/labels.py:153-170`) reads about 8,000 pages because of its plan shape, not a missing index | P13 | Measure on staging first; fix only if it shows there |
| 4 | The staging deployment can call Bedrock by its task role with no stored key, if the app makes the short-term key itself: about 30 lines of request signing with `botocore` (installed), renewed before 12 hours. The plan's § 4 item 11 allowed the role "if P9 shows the path accepts it"; P9 shows it does | P9 | Yes, with `botocore` and no new package |
| 6 | Notices cost more than the plan's mark of 5% (P4): 5.5% for one writer and 14% with 8 writers at the same moment, about a quarter of a millisecond for each event write, and notifying commits queue behind one database-wide lock. The plan's own answers stand: the notify setting (off is today's behaviour) and a repeat on the load-test copy | P4 | Go on as planned, with the notice inside the insert statement; decide on the load-test copy's numbers. The absolute cost is small against a step that takes seconds |
| 7 | The `Team` tag's value. The build set `data-science` as a placeholder; no `Team` tag exists in either account today, and a later change re-tags every resource | Phase 10 | The DevOps engineer names the value before the first deploy |
| 8 | The monthly budget amount, set to 1,000 USD in both environments as a placeholder. Recent months: staging about 710 to 725 USD; production 280 (October), 542 (November), 479 for 1 to 9 December | Phase 10 | The owner sets both numbers |
| 9 | The number of developer Bedrock identities on staging (3 as a placeholder) | Phase 10 | The owner sets the number |
| 10 | `cdk diff` marks the database writer "may be replaced" in both environments, because the parameter group is newly set. AWS's reference says this property updates in place with a restart, and the writer's fixed name means a true replacement would fail and roll back, not swap the database | Phase 10 | Read the change set on the first staging deploy before it runs; then production in a quiet hour |
| 11 | After the rename to the Responses vocabulary, three things still use the older words. (a) Langfuse trace inputs keep the `{"messages": …}` shape, converted at the edge, so that traces before and after compare. (b) `TokenUsage(prompt=, completion=)`. (c) The prompt builders are still named `build_*_messages`, because their items are role messages, which Responses also calls messages | The rename | (a) keep, for trace continuity; (b) rename to `input` and `output` in this task, if the owner wants it (stored usage keys would stay); (c) keep |
| 12 | The rubric's E1 says a model call that times out is requested "at most 3 times in total across all layers". The contract's E1 stops the runner's second try of a step only for a throttle. As built: the call layer sends at most 3 requests, and a step that fails on a timeout is still run once more by the runner, so up to 6 requests | Phase 1 | Keep as built: the second try of a step is what saves a run from one bad minute at a provider, and it is the contract's text. Reword the rubric row to "across the call layers" |
| 13 | Every deploy rolls every service, workers included, because each image carries its release number. The plan's Decision 10 said a deploy that changes only the API drains no worker; that cannot hold. Effect: on each deploy, workers that hold runs drain (up to 30 minutes in production, 5 on staging) and a run still going then stops at its step end and resumes | Phase 10 | Accept. It is OD2 and OD16 as ruled, applied to every deploy |
| 14 | Alarm thresholds, all provisional until the load test (21 alarms; the table is in `infra/DEPLOYMENT.md`). Examples: API errors over 5% for 15 minutes; failed or interrupted runs over 20% in an hour; queue wait at the 95th percentile over 600 s; database free memory under 512 MiB; the day's tokens over 85% of the cap | Phase 10 | Keep as provisional; the owner sets the numbers after H3 (contract G2, G9) |
| 15 | Contract § S6 says nothing updates a run's row between its claim and its end. The plan's Decision 1 stores a Theory of change check that waits behind a run in that run's `queue_payload`, which is such an update (a rare user action, under the task-row-then-run-row lock order). The fence and the lease do not depend on it | Phase 3 | Accept, and reword § S6 to "no worker updates a run's row between its claim and its end; a waiting check may be added to its payload" |
| 16 | § S2 says a cancelled run's plan "goes to the state that a check-in abort gives today". For a walk that never pauses (a longlist, a shortlist, an assessment, any Theory of change walk) that would abandon the whole plan of the task, which a check-in abort can never do to those walks. As built: a cancel abandons the plan only for a walk that can pause; for the others the plan stays approved and the person can start again | Phase 4 | Accept as built, and reword § S2 |
| 5 | Fonts: a person converts the five Averta files to `woff2` and uploads them to each environment's fonts bucket; the licence's terms on conversion need the owner's confirmation | P18 | Owner confirms the licence; then yes |
| 17 | The run ceiling counts runs whose worker has a live lease (a heartbeat younger than 60 s), not walks that are in fact running. If a worker's heartbeat lapses while its walks still work, other workers can start runs above the ceiling until that worker is judged lost. Fencing still stops two workers writing one run | The hang hunt | Accept: the overshoot lasts at most until the take-over, and counting real walks needs a signal that the lease already is |
| 18 | Nothing in the app bounds a lock wait of the progress emitter's own transaction (`ProgressEmitter._append`). No product path closes a wait cycle today, and the step frame removes the long step transaction that made the test cycle possible. A `SET LOCAL lock_timeout` of 10 s there would bound any future cycle; its failure only turns live progress off for that step. Also: until a step's transaction is short, each task-locked request (cancel, plan edit, title) waits for the step; Phase 8 bounds that wait at 5 s with a 503 | The hang hunt | Yes, add the 10 s limit: one line, and it fails safe |
| 19 | Contract § S4 says each J1 route "always answers 202". Plan Decision 9 says the plan patch answers 202 only when the patch adds or rewords options (a model call), else 200 with the plan as today. Built as Decision 9: the route has two answer shapes. Always 202 would make every plan edit wait for a stream frame | Phase 8 part two | Accept as built, and reword § S4 for this route |
| 20 | D9 says each page filters, sorts and pages in SQL. The findings page and the task list now do. The evidence page does not: its title sort (HTML unescape and case folding in Python), its country filter (a Python lookup across spellings), its evidence type and strength (labels inherited from linked tasks) and its status ladder cannot be moved to SQL without a change of order or a second code path | Phase 5b, read queries | Accept for this task; give the evidence page its own task, where a stored sort key and a stored country can be designed |
| 21 | The chat pending cap: a new cap of 4 pending turns for each task, beside the cap of 2 for each person, so that several members cannot together drive unlimited turns on one task | Phase 5b, read queries | Accept 4 |
| 22 | Annex state 15 says a planned update shows in "the announcements banner of the ops pages". The product has no in-app banner: the ops announcements are emails. As built, nothing shows in the app before a deploy; the run strip says "Waiting to start. Policy Atlas is being updated." during one | Phase 9 part two | Accept: the operator's email is the notice. An in-app banner would be a new component, which the annex's rules exclude |
| 23 | Contract B6 says a process's smallest share of a limit is 1. The plan says it is the widest call site of the tier, so that one step can never wait on itself. Built as the plan says: with many processes the sum of shares can pass the limit | Phase 7 | Accept the plan's rule; reword B6. The provider's own throttle and the retry layer bound the rest |
| 24 | D5 says a short write that loses a deadlock is retried up to 3 times. Built: a retrying form of the short write exists and one site uses it; the step ends retry already; the other 21 item writes do not, because a `with` block cannot repeat its body and each must first be shown safe to repeat | Phase 6 | Accept for this task, with the remaining sites as one deferred item. A lost deadlock there fails the step, and the step's own rerun then repeats it |
| 25 | D7's values: connect time limit 10 s and lock wait 60 s outside requests are the builder's choice; the contract gives only the 10 minutes for a session idle in a transaction | Phase 6 | Accept both |
| 26 | On the stop signal a worker waits 90 s for its walks to reach a step end before it gives them up; a run given up inside a step repeats that step on the next worker. The contract gives no figure; the container is killed at 120 s | Phase 10 app side | Accept 90 s |
| 27 | The day's token cap in the config is 600 million for staging and 310 million for production | Phase 10 app side | Confirm, or give the staging figure you want (a lower one protects the shared quota) |
| 28 | A parent run that ends its tree and a child that ends a step at the same moment can deadlock for about 1 s; Postgres breaks it, the child's write loses and is tried again; no run fails. Closing it means a weaker lock mode for the task lock that every API write takes | The follow-up's lock probes | Accept as built for this task; put the lock-mode change on the deferred list with the probe scripts as its evidence |
| 29 | The egress guard's list of modules that may hold a network client gains `runtime/task_protection.py` (one call, to the container service's own agent inside the task; no project data) | The exit gate | Accept |
| 30 | Output caps (E5): two sites already had answers cut at their cap in the measured window: the baseline analyst (2 of its calls, cap 16,000, largest whole answer 14,985) and the first read (1, cap 24,000). The contract's rule only lowers caps, so both are left as they are | The E5 measurement | Raise the analyst to 24,000 and the first read to 32,000 in a later prompt task, with the measurement repeated; not in this task |
| 31 | Step 5c, the owner's rulings of 11 December on findings that touch the schema or a public interface: a partial index on `event_log` for the user stream's read (yes); the problem report reads the run's end reason and stop flag on the server and the request loses those two fields (yes); the progress frame loses `dropped`, which is always 0 (yes); a stream's slow timer goes from 15 s to 60 s (yes: a person whose access was removed waits at most 60 s, and only if a notice is lost); `agent_turn.delta` keeps the whole text so far (no change). The owner also ruled that the three structural findings are done in this task: one error classifier and retry loop for a walk's writes, one function for a run's end, and the event number taken at one fixed point in each transaction | Step 5c | Ruled |
| 32 | Spec sentence on event numbers (`execution-orchestration.md`, about line 302: "with a retry when two writers collide") is false after the event-number change. Proposed: "Event numbers stay 'the highest so far plus one' for each task, given when the transaction commits under a per-task lock taken last, so the numbers of a task have no gaps, follow commit order, and a higher number never commits before a lower one: the event stream and the browser depend on that order, which a database sequence would not keep." | Step 5c | Accept |

### The owner's rulings of 11 December on items found in the build

The owner ruled "I take your recommendation" for the fifteen rows below (the lead had put them to
the owner as A1 to A15). Each is **accepted as built**; where a contract, rubric or plan line
differs, that line is to be reworded at the review, not the code changed.

| Ruled | Item above | What stands |
|---|---|---|
| A1 | 1 | `artefact.section_delta` carries `attempt` and `start` |
| A2 | 12 | A model call that times out is sent at most 3 times by the call layer, and the step runs once more (up to 6 requests); the rubric row E1 is reworded to "across the call layer" |
| A3 | 13 | Every deploy rolls every service, workers included |
| A4 | 15 | A waiting Theory of change check may be added to a run's payload; § S6 is reworded |
| A5 | 16 | A cancel abandons the plan only for a walk that can pause; § S2 is reworded |
| A6 | 17 | The run ceiling counts runs whose worker has a live lease |
| A7 | 19 | The plan patch answers 202 only when the edit needs a model call; § S4 is reworded for this route |
| A8 | 22 | Nothing shows in the app before a planned update; the operator's email is the notice |
| A9 | 23 | A process's smallest share of a limit is the widest call site of the tier; B6 is reworded |
| A10 | 25 | Connect time limit 10 s; lock wait 60 s outside requests |
| A11 | 26 | A worker waits 90 s after the stop signal for its walks' step ends |
| A12 | 29 | The egress guard's list holds `runtime/task_protection.py` |
| A13 | 21 | A cap of 4 pending chat turns for each task |
| A14 | 32 | The spec sentence on event numbers, as proposed in item 32 (to apply in `docs/specs/`) |
| A15 | (new) | `RunOut` and `LatestRun` carry `stop_requested` and `end_reason` (a public interface addition that no gate row covered) |

Closed by later work in the build, no ruling needed: item 24 (every item write is tried again through
the one retry loop), item 28 (the event number is taken at commit; the task lock is `FOR NO KEY
UPDATE`), item 18 (every session has a lock time limit), item 6 (the load test decides, as planned).

Ruled by the owner, 11 December: item 7, the `Team` tag is `methods-discovery` (the owner first said `policy-atlas`, then changed it the same day; `Project` stays `policy-atlas`) (set in `infra/pa_config.json`; no code reads the tag, it is a label for the organisation's cost reports); item 9, three developer Bedrock identities on staging (three developers work on the project).

Ruled by the owner, 11 December (second round):
- Fairness between tasks on the three walk pools (contract C5): build it in this task.
- Item 11 (b): rename the token counters to the Responses words (`input`, `output`): build it.
- The Result-tab banner sentence of state 7 can never be reached: remove it there; the trace's
  sentence stays.
- The access-ended view keeps the task's name and tabs in the header: fix it to match what a
  reload shows.
- The step signatures that accept a plain connection only for tests (`as_step_io`): do it now.
- Item 3 (the link-label join): investigate now for an obvious issue; if none is clear, defer to a
  measurement on staging.
- The six spec sentences the build made false (listed under "Known unverified items"): accepted;
  apply them.
- Item 20 (the evidence page is not paged in SQL) and item 30 (raise the two output caps where
  answers were already cut: the baseline analyst and the first read): the owner's direction is
  that both may fit task 075 (the synthesis refinement task, which rebuilds Evidence search
  synthesis); offer them to that task's design, not to this one.

Ruled by the owner, 11 December (third round): item 4, staging calls Bedrock by its task role with a short-term key the app makes itself, no stored key: build it (staging only). The wait reason shows on the Agent tab, in the trace slot that "Stopping after this step." uses, with the run strip's own three sentences: build it.

Item 3 closed after the investigation the owner asked for (a `deep-reasoner`, read-only, laptop plans): nothing obvious, and the query is fine at this size. On the current schema the link-label join reads about 700 buffers for 50 documents and 2,800 for 400, in 0.5 to 2 ms, once for each request (12 call sites, none in a loop). The 8,275 of the Phase 0 note came from a plan the planner no longer picks with this task's indexes; forced, that plan costs about 32 ms for 400 documents. The one flaw is a row estimate (1 where there are 50), which no cheap change fixes. No change made; watch the statement's time on staging. Notes: `research/link-label-join.md`.

Item 2 ruled "build now" by the owner (11 December) and built by the lead: `child_acquired_total` takes the task's id and filters the event log by it (no schema change; the file's 31 tests, lint and the type check pass). Its plan was not measured again.

Item 8 ruled by the owner (11 December): the monthly budget is 1,500 USD in both environments (`infra/network_config.json`).

Ruled by the owner (11 December): item 27, the day's token caps stay at 600 million (staging) and 310 million (production) for now; the owner expects the provider to raise the quotas as usage grows, and the caps follow then. Item 14, the alarm thresholds stay provisional until the load test.

Item 5 ruled by the owner (11 December): the font licence covers use on a website (the organisation uses the typeface across its websites and publications), so the five files may be converted to `woff2` and uploaded; the conversion and upload stay an action by hand at the deploy.

Ruled by the owner (11 December), two changes to production's configuration: (1) production also makes its Bedrock key from the task role in this task (the owner deploys production by hand, after watching a key renewal on staging); (2) contract OD7, which was open for production: tracing is on in production too, with prompt and answer text (`tracing.enabled` and `tracing.model_io` true). The lead told the owner beforehand what OD7 records: with the text on, users' questions and document text are stored in CloudWatch. Actions by hand that follow, in the production account before its first deploy with tracing on: turn Transaction Search on, set the retention of the log group `aws/spans`, and check who can read it; the privacy notice and the data protection record are the owner's to check.

Still waiting for the owner: item 10 (read the change set for the database writer on the first staging deploy: an action at Phase 14, not a ruling now).

### The gap work after the rubric evidence check (11 December)

A read-only `deep-reasoner` checked every rubric box against the committed tests (draft: `research/rubric-evidence.md`): 38 met, 27 need staging, 43 partly, 13 not met. Four `deep-reasoner` lanes then closed the build-phase gaps, each with own-area gates; the lead ran one full gate at the join.

- **Queue, resume and deploy tests** (`task/074-x1`, 20 commits): the 16 missing tests. Two found product faults, both fixed: the stage list a run's read serves raised on a `stage.restarted` frame, so the runs read failed after a resume (`api/routers/sse.py::walk_stages`); and the embedding tier's widest call site was a literal 8 where the Bedrock pool runs 12 (it now reads the route's pool width). `CONFLICT_TRIES` is 3, the contract's number.
- **Step tests** (`task/074-x2`, 12 commits): 22 new cut-and-run-again cases, all in the slow lane (about 93 s of test time): a cut test for each step that had none, and a cut after the first saved item for each item-by-item step (`longlist_status` and `constrain` write once, so they have no such point). No step fault found. Six of the seven weakened tests are back at full strength; one of them (the Task Agent stream test) had compared against an empty string and could not fail. Not restored: the `run_state` check of the "nothing updates a run's row" test, which waits to be written to ruling A4. The hub's coalescing was shown dead by a test and deleted.
- **Routes** (`task/074-x3`, 4 commits): the shortlist note refresh answers 202 with a job (kind `shortlist_note`, revision `601c880dc411`, compatible; frames `shortlist.note_written {job_id, written}` and `shortlist.note_failed`); `toc.review_changed` carries `code` and `message` on an end that did not finish, and the page shows "The review did not finish. Run it again."; a route test for `plan.patch_failed`.
- **The Bedrock key from the task role** (`task/074-key`, 3 commits; staging and production, on the owner's ruling): `core/bedrock_key.py`, the setting `POLICY_ATLAS_BEDROCK_KEY_SOURCE` (`stored` by default, `role` in both environments' config). Not provable here: that Bedrock accepts a key made by these roles, that embeddings and Converse sign with the role alone, that the key ends with the role credentials on ECS, and that no account-wide rule blocks short-term keys. The first staging deploy must show a second `bedrock_key.renewed` line before production is deployed.
- **Join gate** (lead, one run, alone, `NODE_OPTIONS=--no-experimental-webstorage`, on d9148005): backend 6,390 passed, 0 failed (13 min 52 s); mypy clean on 799 files; infra 237 passed; drift-check OK; frontend 2,511 passed in 188 files; exit 0. Log: `research/logs/join-gaps.log`.
- **A safety flag on one lane**: the queue lane ran `rm -rf /tmp` by mistake (the system refused it; nothing was lost) and deleted one empty file it had created by error in the main worktree. The lead read that lane's 158 commands and scanned the other three lanes' commands: no AWS command, no push, no stash, no secret file.
- **For the review**: with one stored draft, the last streamed text of a report section is not shown live when the next section's card arrives in the same tick-writer pass (the finished section still arrives through events).

- **The accepted spec sentences** (`task/074-specs2`, 38c8c20d, `deep-reasoner`, each confirmed against the code before it was written): ticks and the sketch come from the tick store, not process memory, and the tick has no `dropped`; `artefact.section_delta` carries `attempt` and `start`; the chat cap of 4 in flight for each task beside 2 for each person; the firewall's 429 `rate_limited`; one Deprecations entry dated 2026-12-11 (removals, the routes that now answer 202 with a job id, additions); the full-text stage runs outside the process that walks the run; the rows for the newest frames and the note route's 202. `make okf-validate`: 217 concepts, 0 violations. One proposal came back from that lane: the error envelope's code list lacked 429 `stream_limit`. The owner accepted it the same day ("Yeah, go ahead") and the lead applied it (738847bd).

- **The owner's second and third rounds, as built (11 December):**
  - Fair turns on the three child-walk pools (`task/074-f1`, c53a07aa, `deep-reasoner`): the three pools are one class (`runtime/walk_pool.py`), which now admits children through the existing `FairLimiter`, keyed by task. Two tests over all three pools (`tests/runtime/test_walk_pool_fairness.py`), each shown to fail on the first-come code. **Flagged deviation from plan Decision 6** ("a fan-out holds threads only for calls that hold a slot"): a waiting child now holds an idle thread (no place, no database connection, no model call), and idle threads stay after a burst; the code carries a `shortcut:` comment. Fairness is inside one process, as C5 says. A child submitted with no task bound shares one key (the chat "add" path).
  - The run-row check written to ruling A4 (1aa19d04): every column is equal at the claim and before the end, except `run_state` (only inside the walk's fenced transactions) and the `pending_checks` key of `queue_payload`. Shown to fail on three kinds of stray write.
  - The token counters use the Responses words (17160103): `TokenUsage.input` and `.output`. Stored and public names keep the old words and are listed in the lane's report: the `usage_totals` keys in event payloads, the `*_tokens` fields of traces and logs, Langfuse's own usage shape, the embedding provider's field. `token_day.weighted_tokens(prompt=, completion=)` was left; open to rename.
  - Frontend (`task/074-fe4`, d37b597e, 79a70713, 7b7a8b58, `frontend-designer`; and e604cf57 by the lead): the wait reason in the Agent tab's trace after 5 s, from one home for the three sentences; the unreachable Result-tab sentence removed (unreachability shown by reading every route); a task whose read answers 404 shows the unavailable view with no name and no tabs on every tab. **Wider than the ruling:** a fresh load showed the tabs and an empty body before, so the lane fixed the fresh load too; told to the owner. A screen reader hears "Waiting to start." before the reason.
  - `child_acquired_total` filters by task (0e0ac45e, lead); the `Team` tag, the budget, tracing and the key source in production's config (lead).

- **The last join (11 December):** the latest `dev` merged a second time (`task/074-dev2`, 9fc510a1, `deep-reasoner`; 17 commits, 93 files: the self sign-up switch, feedback changes, PostHog and feedback on for production, a Theory of change section rating, "rename yourself", three migrations). One piece changed to fit the new architecture: the PostHog deployment name comes from Settings in each process's start-up, and the lazy client from the environment that `dev` brought back is gone (4c892ecc). Nothing else needed a change; the lane's report says what it checked for each new route and view. Migrations joined into one head (`0e70c4964544`); `dev`'s three revisions gained the compatibility marker: two true, and false for `a3d8e6f1b702` (the profile's "No profession": the release before reads professions through a closed list). Every step takes the step frame only (45 steps; `as_step_io` deleted; 305f7c25, 97375018, 64368f41, 4eb3cb1f). The lane predicted that `test_migration_model_job_paper_lookup.py` could fail in the full order; it passed in the exit gate.

## What the browser now needs from the server (Phase 8 builds it)

1. The SSE comment `: replay.done` once after each connection's backlog (without it the client waits 2 s).
2. `GET /me/events` with `run.status` frames (`task_id`, `capability_run_id`, `capability`, `status`); 429 with `Retry-After` over the stream cap.
3. 503 `busy` and the firewall's 429, each with `Retry-After`, and the cross-origin headers that expose `Retry-After`.
4. A response header `X-Release` on every API answer, exposed to the browser; the deploy sets `VITE_RELEASE` when it builds the frontend.
5. The frames of plan § 2 with exactly those names and fields, each stored frame with its `id:` line. Until `toc.review_changed` exists, the end of a Theory of change review shows only at the next stage frame.
6. `artefact.section_delta` with `attempt` and `start` together (owner item 1).
7. The `woff2` Averta files in each environment's fonts bucket; until then the `.otf` second source serves.

Build chunks after L10 (laptop build): the Theory of change result 286 kB and its editor 773 kB, image export 12 kB, and the four information pages 4.5 to 25 kB each, all loaded when opened; the main chunk is 565 kB (183 kB compressed).

## Alarms that can mislead, as built

Found while the runbooks were written. Each runbook says so; the rows marked "fix" are changed
in the build.

| Alarm | What misleads | Answer |
|---|---|---|
| `api-no-tasks`, `worker-no-tasks` | Fire during a normal full-stop deploy (up to 30 minutes of drain in production) | Said first in both runbooks |
| `runs-failed-rate` | Counts interrupted runs, so a deploy with runs in progress can trip it while resume is off | Runbook; gone once resume is on |
| `queue-wait-p95` | Can fire after a full-stop deploy, when held runs start with long waits | Runbook |
| `token-day-share` | Is "act this week", but users feel it at once: new runs wait | Runbook |
| `token-day-stale` | Stayed quiet if the scheduled function stopped altogether (no data counted as healthy) | Fix: no data now breaches |
| `api-5xx-rate` | Counts only errors the API sends; in a full outage the load balancer's own errors are not counted | Runbook points to `api-no-tasks` |
| `deploy-failed` | Cannot see the certificate stack, which lives in another region | Runbook; deferred candidate |

## Phase 0: baselines

Laptop measurements, taken while other suites ran (load average 30 to 100); staging decides.
Source: `research/proofs/baseline-stub-runs.json`. Re-run for the after-comparison, from
`backend/`, with a new `--name`:
`DATABASE_URL=<own test database> uv run python ../docs/tasks/074-scaling-robustness/research/proofs/baseline_stub_runs.py --name <name>`.

One stub run of each capability alone, 3 repeats:

| Capability | Median wall time (s) | Peak pool connections in use | Peak Postgres connections |
|---|---:|---:|---:|
| Evidence search | 10.795 | 2 | 3 |
| Options scoping baseline | 6.894 | 2 | 2 |
| Options scoping longlist (3 child searches) | 11.584 | 5 | 6 |
| Options scoping assessment (3 options) | 17.654 | 10 | 12 |
| Theory of change Start (draft, then check) | 17.103 | 7 | 7 |

SQL statements for one request (D9):

| Page | Size | Statements |
|---|---|---:|
| Evidence page | 2, 20 and 200 documents | 10 each |
| Findings page | 2, 60 and 600 findings | 5 each |
| Task list | 5 tasks | 22 |
| Task list | page of 20 | 74 |
| Task list | 50 rows (`page_size` 200) | 172 |

The evidence and findings pages already run a fixed number of statements; their D9 fault is
that they load the whole task and cut the page in Python (P13). The task list runs about 3.3
more statements for each row.

Release fixtures of today's code (events, replay frames, run and task responses for five
capabilities, and `openapi-before.json`) are in `research/proofs/fixtures/`. They hold finished
walks only; Phase 3 commits the ones its test needs under `backend/tests/`.

Not taken yet: requests in 5 minutes for each tab on staging, and the wall time and peak
connections of one real run of each capability (they need a browser session and real runs on
staging).

## Commands run

| Command | Result | Notes |
|---|---:|---|
| `make verify` at build open (3b482fde), first run | 8 failed, 5,601 passed | All 8 failed with Postgres "too many clients already": the proof builders shared the local database (limit 100). The run stopped at the test step |
| The three test files that hold those 8 tests, run alone | 75 passed | |
| The verify steps the first run did not reach: `typecheck`, `lint`, `build`, `eval-check`, `audit-paths`, `rules-check`, `prompt-guard`, `font-guard`, `drift-check`, `make -C infra test`, `frontend-verify`, `okf-validate` | pass | Run one by one on the same commit |
| `make verify`, the final run of the build phase, one run, alone, `NODE_OPTIONS=--no-experimental-webstorage`, on cd530403 (the last gap lane merged) | exit 0 | Backend 6,440 passed, 0 failed (13 min 53 s); mypy clean on 801 files; infra 238 passed; audit-paths and rules-check 0 violations; drift-check OK; frontend 2,526 passed in 191 files. Log: `research/logs/exit-gate-3.log` |
| `make verify` at the exit, one run, alone, `NODE_OPTIONS=--no-experimental-webstorage`, on feb519ae (every lane and the latest `dev` merged) | exit 0 | Backend 6,417 passed, 0 failed (14 min 45 s); mypy clean on 801 files; infra 238 passed; audit-paths and rules-check 0 violations; drift-check OK; frontend 2,526 passed in 191 files. Log: `research/logs/exit-gate-2.log`. The Node option makes this machine store browser settings as CI does (28 feedback tests fail here without it and pass on CI) |
| `make verify` at the join of the gap work, one run, alone, on d9148005 | exit 0 | Backend 6,390 passed; infra 237; frontend 2,511. Log: `research/logs/join-gaps.log` |
| `make verify` before the gap work, one run, on 6e1bdac4 | exit 0 | Backend 6,322 passed; infra 233; frontend 2,508. Log: `research/logs/exit-gate.log` |

### The end-to-end run on the local stack (11 December)

One run driven through real, separate processes on a scratch database, in stub mode (no model call, no spend), by a `deep-reasoner` that changed no product file. The exact commands, copy-pasteable with every setting as an explicit variable, are in `research/e2e-local/RUN.md` (gitignored), with `vars.sh`, `drive.sh`, `q.sh` and the raw logs beside it. In short: the API started with `uv run --no-env-file uvicorn policy_atlas.api.app:create_app --factory --host 127.0.0.1 --port 8074 --timeout-graceful-shutdown 100` in worker mode `service` with resume and event notices on; each worker with `uv run --no-env-file python -m policy_atlas.worker`; the run started through the HTTP routes the browser uses; the stream read with `curl -N`. All timings are laptop figures.

| Step | Result | Evidence |
|---|---|---|
| The API in service mode runs no walk; a worker registers | passed | `worker.registered kind=api runs_walks=False`; `worker.ready` |
| A start answers at once with a `queued` run | passed | 201 in 0.6 to 0.9 s, `status: queued`, `first_claimed_at: null`; claimed 3.6 to 4.9 s later |
| The worker is killed (`kill -9`) inside `screen_full` | passed | The run's row: `running`, fence 1 |
| A second worker takes the run over and resumes it | passed | `run.claimed entry_point=resume fence=2 lease_ran_out=True`; frames `stage.restarted` then `run.resumed`; the cut attempt reads `cut` and wrote 0 rows; the run ends `succeeded` with its report. Kill to take-over: 99 s, of which 90 s is the new worker's own wait before it may judge another worker lost |
| A reconnect with `?cursor=` replays with no gap and no duplicate | passed | Ids after 805 exactly once, then `replay.done` |
| A stop signal as at a deploy hands the run back; a third worker finishes it | passed | `run.released_for_deploy`, `queued` with the deploy reason; the worker gone 21.6 s after the signal; the next worker claimed 0.03 s after it started and the run ended `succeeded` |
| A cancel ends a run as stopped | passed | 202 with `stop_requested: true`; `aborted`, reason `cancel`, 5.3 s later |
| The API exits cleanly on the stop signal | passed | Both open streams logged `api.sse_stopping`; `Application shutdown complete`; 0.57 s. Exit code 143: the server re-raises the signal after a complete shutdown |

**The exact commands** (run from `backend/` in the task's worktree; `$E2E` is a scratch folder for the logs and the private sign-in key, `$REPO` the repository root). Every process is started with `env -i` and the settings below, so nothing else from the shell and no local settings file reaches it.

```bash
export COMPOSE_PROJECT_NAME=policy_atlas; unset VIRTUAL_ENV
DB=postgresql+psycopg://policy_atlas:policy_atlas@localhost:5432/policy_atlas_074_e2e
PORT=8074; API=http://127.0.0.1:$PORT/api/v1
COMMON=(PATH="$PATH" HOME="$HOME" DATABASE_URL="$DB" PA_BACKEND_MODE=stub
  STUB_PROFILE=$REPO/scripts/load/stub_profile.json STUB_SEED=7
  WORKER_MODE=service RUN_RESUME=1 EVENTS_NOTIFY=1 RELEASE=1
  POLICY_ATLAS_FEATURES_ON=evidence_search,options_scoping,theory_of_change TASK_QUOTA_PER_YEAR=100000)
API_ENV=(OIDC_ISSUER=http://dev-issuer.local OIDC_CLIENT_ID=policy-atlas-dev
  OIDC_JWKS_PATH="$E2E/issuer/jwks.json" APP_ORIGIN=http://localhost:5173)

# The scratch database
docker exec policy_atlas-db-1 psql -U policy_atlas -d postgres -c 'CREATE DATABASE policy_atlas_074_e2e'
env DATABASE_URL=$DB uv run --no-env-file alembic upgrade head

# Sign-in: a private dev issuer and a 4-hour token (both deleted at the end)
env -i PATH="$PATH" HOME="$HOME" uv run --no-env-file python -m policy_atlas.api.dev_issuer init --dir $E2E/issuer
env -i PATH="$PATH" HOME="$HOME" uv run --no-env-file python -m policy_atlas.api.dev_issuer mint \
  --dir $E2E/issuer --sub e2e-user --client-id policy-atlas-dev --ttl 14400 2>/dev/null | tail -1 > $E2E/issuer/token

# 1. The API in service mode, and worker A (each worker needs its own id on one host)
env -i "${COMMON[@]}" "${API_ENV[@]}" uv run --no-env-file uvicorn policy_atlas.api.app:create_app \
  --factory --host 127.0.0.1 --port $PORT --timeout-graceful-shutdown 100 > $E2E/logs/api.log 2>&1 &
env -i "${COMMON[@]}" ECS_CONTAINER_METADATA_URI_V4=local-e2e-worker-a \
  uv run --no-env-file python -m policy_atlas.worker > $E2E/logs/worker-a.log 2>&1 &

# 2-3. A task, its event stream (curl -N, kept open), Task Agent turns until the plan is approved, Start
bash $E2E/drive.sh run1          # the script is printed below

# 4. Read the claim, then kill worker A hard while a step is in flight
docker exec policy_atlas-db-1 psql -U policy_atlas -d policy_atlas_074_e2e -c "select status, claimed_by, fence, crash_resumes from capability_run"
docker exec policy_atlas-db-1 psql -U policy_atlas -d policy_atlas_074_e2e -c "select component, status from runs order by started_at"
kill -9 <worker A's python PID>

# 5. Worker B takes the run over and resumes it
env -i "${COMMON[@]}" ECS_CONTAINER_METADATA_URI_V4=local-e2e-worker-b \
  uv run --no-env-file python -m policy_atlas.worker > $E2E/logs/worker-b.log 2>&1 &

# 6. Reconnect the stream at a cursor
curl -sN --max-time 8 -H "Authorization: Bearer $(cat $E2E/issuer/token)" "$API/tasks/<task 1>/events?cursor=805"

# 7. A second run; the stop signal to worker B during a step; worker C; a third run, cancelled
bash $E2E/drive.sh run2
kill -TERM <worker B's python PID>
env -i "${COMMON[@]}" ECS_CONTAINER_METADATA_URI_V4=local-e2e-worker-c \
  uv run --no-env-file python -m policy_atlas.worker > $E2E/logs/worker-c.log 2>&1 &
bash $E2E/drive.sh run3
curl -s -X POST -H "Authorization: Bearer $(cat $E2E/issuer/token)" "$API/tasks/<task 3>/runs/<run 3>/cancel"

# 8. The stop signal to worker C, then to the API (two event streams still open)
kill -TERM <worker C's python PID>
kill -TERM <the API's python PID>

# Clean-up
docker exec policy_atlas-db-1 psql -U policy_atlas -d postgres -c 'DROP DATABASE policy_atlas_074_e2e'
rm -rf $E2E/issuer
```

`drive.sh`, the browser's sequence for one run (`vars.sh` holds the settings above):

```bash
#!/usr/bin/env bash
# Make an Evidence search task, open its event stream, get the plan approved through
# the Task Agent, and start the run: the browser's sequence (as scripts/load/run_load.py).
# Usage: bash drive.sh <label>   (writes logs/<label>-*.{json,log}; prints TASK and RUN ids)
set -euo pipefail
source "$(dirname "$0")/vars.sh"
L=$1
TOKEN=$(cat "$E2E/issuer/token")
AUTH="Authorization: Bearer $TOKEN"
J() { python3 -c "import json,sys; print(json.load(sys.stdin)$1)"; }

TASK=$(curl -sf -H "$AUTH" -H 'Content-Type: application/json' -X POST "$API/tasks" \
  -d "{\"name\": \"e2e $L\", \"capability\": \"evidence_search\"}" | J "['task_id']")
echo "TASK=$TASK"
# The event stream, as a browser holds it (kept running after this script ends).
nohup curl -sN -H "$AUTH" "$API/tasks/$TASK/events" > "$E2E/logs/$L-stream.log" 2>&1 &
echo "STREAM_PID=$!"
sleep 1
for turn in 1 2 3 4 5 6; do
  status=$(curl -s -H "$AUTH" "$API/tasks/$TASK/plan" | python3 -c "import json,sys; print(json.load(sys.stdin).get('status'))" || true)
  [ "$status" = approved ] && break
  if [ $turn = 1 ]; then msg='What helps young people who are out of work find jobs?'; else msg='Yes, that is right. Go ahead.'; fi
  ctid=$(python3 -c 'import uuid; print(uuid.uuid4())')
  curl -sf -o /dev/null -H "$AUTH" -H 'Content-Type: application/json' -X POST "$API/tasks/$TASK/task-agent-turns" \
    -d "{\"message\": \"$msg\", \"client_turn_id\": \"$ctid\"}"
  for _ in $(seq 1 120); do
    grep -q "$ctid" "$E2E/logs/$L-stream.log" && grep -A1 'agent_turn\.\(completed\|failed\)' "$E2E/logs/$L-stream.log" | grep -q "$ctid" && break
    sleep 1
  done
  echo "turn $turn ended: $(grep -B1 "$ctid" "$E2E/logs/$L-stream.log" | grep -o 'agent_turn\.[a-z]*' | tail -1)"
done
echo "plan: $status"
T0=$(python3 -c 'import time; print(time.time())')
START=$(curl -s -w '\nHTTP %{http_code} in %{time_total}s' -H "$AUTH" -H 'Content-Type: application/json' -X POST "$API/tasks/$TASK/runs" -d '{}')
echo "$START" > "$E2E/logs/$L-start.json"
echo "START: $START"
```

Read back from the database: no step attempt left `running`; the fence rose by one at each take-over; event numbers gapless and unique for every task (1 to 1,046, 1 to 1,043, 1 to 216); the cut run and a run of the same input that was not cut have the same row counts (screening 374, classification 187, appraisal 187, extraction 50, snapshot 187, synthesis 1, artefact 1).

**One fault found, in the load-test script, not the product:** `scripts/load/run_load.py` reconnected its stream with a `Last-Event-ID` header, which the stream route does not read (it reads `?cursor=`, as the browser sends). After a reconnect the script got the whole history again, so its count of resumes would have counted twice. Fixed by the lead with a test (`tests/scripts/test_load_scripts.py::test_a_dropped_stream_is_reopened_from_the_last_frame_it_read`).

Not driven: a stop signal that finds a run still inside its step after the worker's 90 s wait; a drain caused by a newer release beside an older one; the real frontend (the stream was read with `curl`). Seen and not a fault: two workers on one host share a worker id unless each gets its own container metadata address (on the container service each has its own; a local set-up with two workers must set it); a worker killed hard leaves its row with an old heartbeat.

## Diff summary

Against `origin/dev` (b2a24007, fully merged into the branch), from a read-only second evidence pass (`deep-reasoner`, 11 December; command outputs kept in the gitignored `research/evidence-2/raw/`). Minor deviations are flagged under "Flagged deviations" in the review handoff and under the owner's rulings above.

Against `origin/dev` at b2a24007, which is fully merged into `task/074-scaling-robustness`
(HEAD 43a0758d; the last code commit is feb519ae, the commits after it change the build
record only). `git diff origin/dev...HEAD` therefore holds only this task's changes. Command
output: `raw/diff-shortstat-by-area.txt`, `raw/diff-stat-other.txt`, `raw/src-added-deleted.txt`.

#### Size by area

| Area | Files | Lines added | Lines removed |
|---|---:|---:|---:|
| `backend/src` | 236 | 22,485 | 9,688 |
| `backend/tests` | 243 | 31,067 | 4,714 |
| `frontend/src` | 103 | 6,143 | 1,379 |
| `infra/` (stacks, config, infra tests, `DEPLOYMENT.md`) | 32 | 3,549 | 301 |
| `scripts/` | 29 | 2,570 | 603 |
| `docs/` (task documents, five ADRs, 21 runbooks, four spec files, the specs log) | 39 | 5,493 | 100 |
| `.github/` | 2 | 6 | 0 |
| Other (`backend/alembic/env.py` and README, `backend/Dockerfile`, `backend/Makefile`, `backend/pyproject.toml`, `frontend/openapi.json`, `frontend/package.json`, `frontend/pnpm-lock.yaml`, `frontend/vite.config.ts`, migrations) | 31 | 1,930 | 136 |
| **All** | **715** | **73,243** | **16,921** |

Commits in `origin/dev..HEAD`: 372 (333 ordinary commits and 39 merges: lane joins and two
merges of `dev`). New backend modules: 32; new frontend modules: 12 (7 of them source, 5
tests). Eight new migration revisions (two of them merge points); one head, `0e70c4964544`.

#### What changed, by contract group

**A. Runs survive deploys, crashes and scale-down.**
1. A start no longer runs a walk: every start surface stores a `queued` run with
   `api/run_queue.py::queue_run`, and a worker (`runtime/worker.py`, started as
   `python -m policy_atlas.worker` from `worker.py`) claims it. The queue is the
   `capability_run` table itself.
2. A worker holds a run through a lease on its own `worker` row (a heartbeat); the shared
   claim queries are in `core/claims.py`. A claim raises the run's fencing number, and every
   write transaction of the walk checks it (`runtime/fencing.py`), so a worker whose run was
   taken over can write nothing more.
3. A run is rebuilt from what it stored and goes on from its last finished step; a step cut
   in the middle has its attempt marked `cut` and runs again, and the stream sends
   `run.resumed` and `stage.restarted`. The walk loop in `runtime/runner.py` was rewritten for
   this (the largest single change, about 2,400 lines touched).
4. One stop flag with a reason (`runtime/stops.py`: cancel or deploy) stops a walk at its step
   end, at a join, or before a claim; one function ends every walk (`api/run_end.py`).
5. Deploys: each image carries a release number (`RELEASE`, the workflow's run number); a
   worker that sees a newer release drains and protects itself from scale-in while it holds a
   run (`runtime/task_protection.py`). `ops/deploy_stop.py` and `ops/deploy_resume.py` run the
   full-stop deploy; `ops/takeover.py` moves the release before's in-memory work into the
   queue at the first deploy; migrations hold a database lock so only one runs at a time
   (`backend/alembic/env.py`), and `scripts/deploy.sh` with `scripts/deploy_path_check.py`
   picks the rolling or full-stop path from each revision's compatibility marker.

**B. Scaling by adding processes.**
6. The infrastructure gains a worker service beside the API and ops services, autoscaled on a
   custom metric (`RunsPerLiveWorker`; the API scales on processor use), and a small stack for
   the migration task (`infra/infra/policy_atlas_stack.py`, `infra/infra/migrate_stack.py`).
   Both environments stay in `in_process` mode until the rollout turns the worker service on.
7. Live updates cross processes: each event write sends a Postgres notice that wakes every
   API process's streams (`api/streams.py`); live progress ticks are copied to the database
   (`core/tick_store.py`) so any API process can send them, replacing the in-memory hub's
   subscriber queues in `core/liveness.py`.
8. A process's share of each model-call limit follows the number of live workers
   (`core/limits.py`), with the widest call site of a tier as its floor (ruling A9).

**C. Admission and fairness.**
9. A person's run cap counts `queued` runs, checked in the same transaction as the insert;
   the old in-memory reservations and the 409 `capacity` answer are gone; a run waits and its
   reason shows (`waiting_reason`).
10. Model calls queue fairly between tasks through `FairLimiter` (`core/limits.py`), and the
    three child-walk pools admit children through the same fair limiter keyed by task
    (`runtime/walk_pool.py`).
11. A token-day guard (`core/token_day.py`) keeps new runs `queued` when the account's daily
    weighted tokens pass the set share; the scheduled function (`ops/scheduled.py`) reads the
    account's figure from CloudWatch every five minutes.

**D. Database.**
12. A step's slow work runs while it holds no database connection: steps take a step frame
    (`runtime/step_io.py`) with short reads, short item writes and one end write; every step
    now takes the frame only.
13. Every new connection sets a connect limit, a lock-wait limit and an idle-in-transaction
    limit (`core/db.py`); a request that gets no connection or waits too long for a task's
    lock answers 503 `busy` with `Retry-After` (`api/app.py`); item writes that lose a
    deadlock run again through one retry loop (`CONFLICT_TRIES = 3`, `runtime/fencing.py`).
14. Event numbers are taken at commit under a per-task lock taken last (`core/events.py`);
    advisory locks and their order are in one place (`core/advisory_locks.py`). New indexes
    serve the findings pages and the user stream, and the task list reads a page in a fixed
    number of statements.

**E. Providers and tokens.**
15. One retry rule for model and search calls: a throttle keeps trying for 90 s with growing,
    differing waits and obeys `Retry-After` up to 30 s; the runner no longer reruns a step for
    a throttle (`core/tracing.py`, `evidence_search/sourcing/search_live.py`); search providers
    share one pacer per worker.
16. Output caps for every model call site live in one table (`core/output_caps.py`); nine
    sites got lower measured caps, and an answer cut at its cap fails as a cut answer and is
    counted. Model call sites use the Responses vocabulary (`TokenUsage.input`/`.output`).
17. The Bedrock key can be made from the task role (`core/bedrock_key.py`, setting
    `POLICY_ATLAS_BEDROCK_KEY_SOURCE`, `role` in both environments); staging gets its own
    Bedrock identities (`infra/infra/bedrock_identities_stack.py`).

**G. Alarms, metrics and tracing.**
18. Metrics are written as CloudWatch Embedded Metric Format log lines (`core/metrics.py`);
    traces of runs, steps, model calls and requests go through OpenTelemetry to a CloudWatch
    agent sidecar (`core/otel.py`), on in both environments with prompt text.
19. Alarms, a dashboard, budgets, cost-anomaly alerts and an alert topic are new
    (`infra/infra/components/monitoring.py`, `alerts.py`, `scheduled_jobs.py`), each alarm
    with a runbook under `docs/runbooks/` (21 pages and a README); every resource carries
    `Team` and `Project` tags (`infra/infra/app_tags.py`).

**H. Load-test tooling.**
20. Stub models that take real time, report real-sized token counts and inject faults
    (`stubs/timing.py`, `stubs/load.py`, `stubs/corpus.py`), and scripts that seed, run and
    remove a load-test copy (`scripts/load/`); stacks take a name prefix so a copy can live in
    the same account (`infra/infra/naming.py`).

**J. Request paths.**
21. Routes that waited on a model answer 202 with a job id and send the result or the failure
    as a stream frame (`api/model_jobs.py`): the Task Agent turn, the check-in free-text
    compile, adding an option, the Theory of change upload and review, the shortlist note, the
    plan patch when it needs a model, and the missing-paper lookup. A sweep fails the jobs of a
    process that died. The Task Agent's turn lock is a database lock across processes
    (`api/turn_lock.py`); chat streams no longer hold a thread while they wait.

**L. What the browser asks of the server.**
22. The browser keeps one stream per open task plus a user stream (`store/userStream.ts`,
    `GET /me/events`); timers send no request while a stream is connected or the tab is
    hidden (`store/streamPresence.ts`); a stage frame refetches only its own keys
    (`store/staleKeys.ts`); reads follow one retry policy (`api/readPolicy.ts`); a firewall
    block shows as a blocked state (`api/networkBlocked.ts`); a tab reloads at a safe moment
    after a newer release (`lib/release.ts`, the `X-Release` header). Heavy screens load in
    their own chunks and `recharts` is removed.

**Interfaces.**
23. Three routes are added (the user stream, run cancel, the compile result), six answers
    change code (five to 202 only, the plan patch to 200 or 202) and the review's 202 body
    becomes a job id; 21 frame and answer models are added and 8 removed; `RunOut`
    and `LatestRun` gain the claim time, the wait reason, the stop flag and the end reason
    (details: fragment 05).

## Simplification (build step 5c)

Run on the whole change after the last phase, with the `simplify` skill: four read-only reviewers in parallel (reuse, simplification, efficiency, altitude; each a `deep-reasoner`), then fixes in lanes, each gated, then one full gate. The working list of every finding with its state is the gitignored `research/simplify-findings.md`.

**Applied**

- **One retry classifier and one retry loop** for every write of a run (`runtime/fencing.py`: `classify`, `retry_write`, `fenced_write`). It also corrected a wrong classification. Owner's word: "Go ahead with B and C too."
- **One function for a run's end** (`api/run_end.py::end_run`), called by all six end paths; the side effects that had drifted between the copies (the live-progress hub's end, the analytics event) now happen once.
- **The event number is given at commit** (`core/events.py`): events are kept on their transaction and numbered by one commit listener under a per-task lock taken last. This removed the root of three deadlocks the build had met, the retry on a collision and its metric. Owner's word: "I think we should probably fix D at the root now too". The task lock is `FOR NO KEY UPDATE`.
- **The backend clean-up** (24 commits): one home for the run statuses (`core/run_status.py`), for "runs held under a live lease" (`core/claims.py`) and for every advisory lock key with the lock order (`core/advisory_locks.py`); one table of job kinds and one `model_jobs.start` for the job routes; the runtime closes itself in reverse order of start-up for the API and the worker alike (`WalkRuntime.close()`), and the share-refresh thread stops; a status notice names the owner only for a top-level run and wakes workers only when a run is queued or ends; fewer queries on the stream and join paths; dead code removed (the old run pool, the hub's subscriber queues, the double storing of a paused run's state, the long-transaction step path).
- **The owner's five rulings on findings that touch the schema or a public interface** (item 31): two indexes for the user stream's read (revision `ad1f84ef6d8b`), the problem report reads the end reason on the server, the tick frame loses `dropped`, a stream's slow timer is 60 s; `agent_turn.delta` keeps the whole text (ruled: no change).
- **The frontend clean-up** (6 commits, then a 5-commit follow-up): one table of run statuses keyed by the generated union, one `awaitJob` helper, the generated user-stream frame, one home for "has a result"; two defects found from the screenshots fixed.
- **Every step takes the step frame only** (45 steps; `as_step_io` deleted). First deferred, then ruled "do it now" by the owner and done at the last join.
- **The hub's coalescing**, shown dead by a test, deleted in the gap work.

**Found and not applied** (each is on the deferred candidates list in the review handoff)

- `SET lock_timeout` is flipped on shared pool checkouts: measure first.
- The tick read margin of 5 s re-reads whole drafts about ten times: tuning, after the load test.
- Idle background queries, about 9 to 10 for each process every 10 s: small.
- The turn lock opens an unpooled connection for each turn: count it in the pool budget.
- `core/output_caps.py` is read only by a test: kept, as the one documented table of caps (the call sites' values sit in hash-pinned prompt files).
- Test seams on the worker (`Worker.stop(remove=, wait_for_runs=)`, `Worker.wait_idle`).
- Older task markers on lines the task touched but did not write.
- A waiting child walk holds an idle thread in the fair walk pools (plan Decision 6): bound the threads if waiting walks reach the thousands.

No hash-pinned prompt file was changed by the simplify step.

## Intent & assumptions

- **Intent.** A run survives a deploy, a crash and a scale-down; the product scales by adding processes; one person or task cannot starve another; the database and the model providers are protected from the product's own load; a person sees a plain, true state for a run that waits, resumes, stops or is lost. Contract groups A to L.
- **The new shape ships switched off.** Both environments' config keeps runs inside the API (`worker_mode: in_process`), resume off and event notices off. The rollout in `infra/DEPLOYMENT.md` turns each on by hand, staging first. So "the API runs no walk" is true in the code and the tests, and not yet in any environment.
- **Nothing here is proven on AWS.** Every timing and load figure in this record is a laptop figure and is labelled so. The contract's live check is the load test on a staging copy (H3) and the staging checks of Phase 14; 39 rubric boxes wait for them (see the rubric status below).
- **Frontend and backend deploy together**, and at most two releases run side by side during a roll; each migration says whether the release before can run on it. The first deploy of this task is a full stop.
- **No old stored data is handled** for run shapes that never reached production in the new form; stored token totals and trace fields keep their old names so that earlier runs still read.
- **The owner's rulings stand in for contract wording** where the build differs: they are listed under "Items for the owner's ruling" and the four rulings blocks after it. The contract, rubric and plan lines they name are to be reworded at the review, not the code changed.
- **Stub mode** stands in for the model, search and embedding providers in every test and in the local end-to-end run; no real provider was called by the build after Phase 0's proofs.

## Known unverified items

- **Closed on 10 December** (6b8a36bb, d5b4305f, a9bcce5f, a3cd1cd0, 99078089; `deep-reasoner`; its gate: 2,799 passed, infra 231 passed, mypy, ruff, prompt-guard, eval-check, drift-check clean): of the list below, A10 (a take-over of a run that carries the deploy stop flag does not count; a run given up inside a step at four deploy stops in a row still succeeds; before the fix it ended interrupted), C6 (the fetch cap is a setting, 20 in both environments), the trace id (the message's run id is the step's id, not the trace id, so the fetch function looks up its run and puts the trace id on its log lines; it writes no spans), and the stale `capacity` code. Side effect of the A10 fix: a worker that truly crashes while its run carries the deploy flag is not counted either. Still open from the list: the test bucket (Phase 14) and the `in_process` setting (by design until the rollout).
- **Output caps after the build's findings:** the lead put three of the 12 back to their earlier values (6b8a36bb): the two extract sites (the stored extraction key includes the cap, so a lower cap would make every stored document be extracted again) and search query generation (one constant caps seven steps and two providers; one step on one provider was measured). Nine sites keep the new caps: classify 3,500; option placement 1,400; option screen 3,400; longlist assignment 13,000; the planner 4,100; report writing 4,800; ranking 6,100; the grounding judge 5,800; theme grouping 6,700. The table in the section on output caps above lists the 12 the owner approved; these nine are what is built. What a cut answer does at the four newly capped sites (read from the code, not run): ranking retries the batch once and falls back to a fixed order; report writing leaves the part out or retries, and fails the step on the section plan and on a forced last turn; the grounding judge and theme grouping retry once and then fail the step.
- **Contract items found not built, when the specs were written against the code** (10 December):
  - A10, in part: a deploy stop counts toward the three resumes when the run is still inside a step 90 s after the stop signal (the worker gives it up and the claim counts it as a lost run). A run stopped at its step end does not count.
  - C6 / SC6: the fetch function's cap is still a fixed 20 in `infra/`, not a setting.
  - SC10: the ingest message carries no trace id (its group id is the run's id); no test bucket exists in `infra/`.
  - The 409 `capacity` code is still in the API's list of conflict codes, though nothing raises it.
  - Both environments are configured to run walks inside the API (`in_process`) until the rollout turns the worker service on, so "the API runs no walk" is not yet true anywhere.
- **Spec sentences the build made false that are not among SC1 to SC10** (proposals for the owner, not edited): the live ticks and the Theory of change sketch are said to come from process memory (they come from the tick store); the `artefact.section_delta` row lacks `attempt` and `start`; the chat cap for each task; the firewall's 429 `rate_limited` in the error envelope; no deprecation entry for the removed 409 `capacity` and for the Task Agent turn's new answer; "the full-text stage is the first work outside the API process".

- **The local default test database was reset once by mistake** (10 December): a lane ran `make reset-test-db` with `DATABASE_URL` set, as the lead's brief wrongly said; the target reads `TEST_DATABASE_URL`, so it dropped and recreated `policy_atlas_test`, the main folder's test database. No lane of this build uses it. Later briefs name `TEST_DATABASE_URL`.

- **The hang under load: cause found, a test fault.** On 10 December two gates each stopped for 48 minutes. A `deep-reasoner` reproduced the cycle on e6d5a7bb with the real code: a test cleans up with `delete_task_data` while its walk still runs; the walk's step transaction (after the artefact insert in synthesis) holds a key-share lock on the run row; the cleanup's `DELETE FROM capability_run` waits for it; the walk's own event insert, on a second connection, waits on the deleted `runs` row. One side is in Python, so Postgres never breaks it. Fixes, test code only: `delete_task_data` sets a 60 s lock wait; three tests wait for their walk before cleanup; the claim test's workers heartbeat. The claim count of 3 against 2 was also the test's own fault: its workers never heartbeat, so after 60 s under load their leases lapsed and their claims stopped counting. Production has no path that deletes a task's run rows, and a cancel-style writer did not close the cycle in a direct test. Not checked: the other locking sites in product code (about 50) for a writer that could close it; the database's own timeouts on Aurora. Two product facts came out of it: owner items 17 and 18.

## Public safety

Read-only scan, 11 December 2026, of every added line of `git diff origin/dev...HEAD` on
`task/074-scaling-robustness` at 43a0758d (base `origin/dev` b2a24007): **73,244 added lines**
in 715 files. Script output with every hit: `raw/public-safety-scan.txt`.

**Result: no real account id, ARN with an account, IP address or allow-list, email address,
person's name, key, token or secret was found. Every hit is a fake test value or a public
address.**

| Pattern | Hits | Judgement |
|---|---:|---|
| A standalone 12-digit number (an AWS account id) | 12 | All fake: 1 in `infra/tests/unit/test_alerts.py:63` (`"111111111111"`, a test account); 10 are the last block of made-up UUIDs in `frontend/src/store/reducer.test.ts` and `frontend/src/store/timers.test.tsx`; 1 is inside a SHA-256 digest in `scripts/prompt_hashes.json:54`. The deploy workflows take the account from `secrets.AWS_ACCOUNT_ID` |
| An ARN with an account id | 0 | ARNs in infra code are built with `self.account` / `format_arn` at synth time |
| IP addresses or ranges (CIDR) | 23 | All `127.0.0.1` (local test servers; the tracing agent's local address `127.0.0.1:4317/4318` in `infra/infra/policy_atlas_stack.py:99`) or `0.0.0.0` (the server's bind address in `backend/Dockerfile:76`). No allow-list: the ops allow-list stays in Parameter Store by name (`/policy_atlas_v3/ops/allowed_cidrs`) |
| Email addresses | 3 | Fake: `backend/tests/api/test_feedback.py:316-317` (`updates@example.test`, `team@example.test`); `backend/tests/scripts/test_load_scripts.py:307` (`u:p@db.internal`, a made-up database URL). The alarm address is read from Parameter Store by name (`/policy_atlas_v3/alerts/email`, `infra/network_config.json`) |
| AWS access keys (`AKIA…`, `ASIA…`), private key blocks | 0 | — |
| Token-shaped strings (OpenAI `sk-`, GitHub `ghp_`, Slack, Langfuse `pk-lf-`/`sk-lf-`, Bedrock API keys `ABSK…`/`bedrock-api-key-`, JSON web tokens `eyJ…`, PostHog `phc_`) | 7 | All `phc_test` in `backend/tests/core/test_posthog_ai.py` (lines 33, 68, 83, 103, 134, 313, 371): a fake PostHog token |
| Literal secret assignments (`password=`, `api_key=`, `token=` with a quoted value) | 6 | Fake: the same `phc_test` lines, and `backend/tests/api/test_streams.py:474` (`secret = "words a person wrote"`, the text a test checks never reaches a notice) |
| Hostnames | 62 URL hits | Only `127.0.0.1`, `localhost`, `testserver`, `dev-issuer.local` (the local sign-in stand-in), `*.test`, `*.invalid`, `example.org`, `openalex.org` (a public data provider, in `backend/src/policy_atlas/stubs/corpus.py:347`), the product's public domains `v3.policyatlas.uk` / `api.v3.policyatlas.uk`, AWS service names (`bedrock.amazonaws.com`, `events.amazonaws.com`, …) and one made-up bucket URL `pa-load-docs.s3.eu-west-2.amazonaws.com` in `backend/tests/stubs/test_corpus.py:72` |
| The owner's name | 0 | Case-insensitive grep of the owner's first and last name over all added lines |
| Other people's names | 0 found | Heuristic grep of added lines in `docs/`, `infra/DEPLOYMENT.md`, `scripts/load/` and test fixtures for capitalised names after "ask", "contact", "by", "from", "tell", "named", "with": only product and AWS terms. Bedrock identity names are opaque (`pa-bedrock-staging-app`, `pa-bedrock-dev-1` to `-3`, `pa-bedrock-eval`). The organisation's name appears (a "Nesta rule" comment, the "Nesta AWS rules" headings, and a made-up citation `"Nesta 2021"` in a test): the organisation is public and named elsewhere in the repository |
| Internal URLs | 0 | No internal host, VPN address or console link with an account |

#### New fixture files over 200 lines

Three, all under `backend/tests/fixtures/release_before/` (the release before this one, used by
the "an old reader still reads the new answers" tests; `raw/new-fixtures-over-200.txt`):

| File | Lines | What it holds |
|---|---:|---|
| `openapi-before-schemas.json` | 3,601 | The answer schemas of the API description published before this task |
| `events-evidence_search.json` | 2,887 | The 99 events of one stub Evidence search run on the code before this task: synthetic titles ("Synthetic review of housing affordability policies"), no user id, no email, no real document text |
| `start-routes-before.json` | 1,954 | Each start route's success code and answer schema before this task (nine routes) |

No other new fixture file exceeds 200 lines (3 new files under any `fixtures/` folder in all).

#### Not checked

- Commit messages (372 commits) and branch names.
- The gitignored `research/` folder (never committed).
- Binary files (none added by the diff that `git` reports as binary was opened).

## Rubric status (second evidence pass, 11 December)

A read-only `deep-reasoner` checked all 121 rubric boxes against the code at feb519ae and opened each test to see what it asserts. It re-opened every box the first pass had marked partly or not met and every box whose test file had changed, and spot-checked 25 of the 38 the first pass had marked met.

**What changed after this pass** (so the table below is one step behind for these boxes):

- The last gap lane (`task/074-g2`, 13 commits, `deep-reasoner`) added the tests the table lists as missing for D3 (`screen_full` holds no connection), D9 (the findings page's statement count; the evidence page stays out by the owner's ruling), B6 (the share refresh, and the as-built bound when a worker joins or dies), P1 (the worker and lease settings), G3 (no metric carries an id as a dimension: `core/metrics.py` now declares its allowed dimensions and refuses any other; the runbook's signal map has the 8 metrics it lacked), S4 and J1 (the stored job row read before the held call is released; the review route with a held model; the lost-job sweep for a plan patch; a compile whose model call fails), Core 5 (child walks count toward neither a person's run limit nor the ceiling), and three cut points (`measures_ledger` after its last part, `toc_search_new` during its pick, `toc_select` after its Crossref abstracts).
- **A product fault found by that lane and fixed:** the `frontier` floor in `core/limits.py` was 16; no frontier step fans out, so it is 1. Before, a `MODEL_CALLS_FRONTIER` of 1 to 15 was refused at start. The floor test now requires each floor to equal the widest importable width of its tier.
- The lists this pass found missing from this record (A9, E6, S4) are the three sections below. ADRs 0054, 0057 and 0058 carry amendments for the production rulings, the fair walk pools, the floors and the event numbers; ADR 0054 names what it supersedes (ADR 0001 § 6 and the one-process limit of ADR 0039 decision 13; it does not supersede ADR 0053 decision 1, which stays unbuilt).
- **Final gate after that lane** (lead, one run, alone, on cd530403): `make verify` exit 0: backend 6,440 passed, 0 failed (13 min 53 s); mypy clean on 801 files; infra 238; audit-paths and rules-check 0 violations; drift-check OK; frontend 2,526 passed in 191 files. Log: `research/logs/exit-gate-3.log`.

**Still open after the build phase**

- *Needs staging or the load test:* 39 boxes (the table says what will show each).
- *Later phase by design:* the review stack (Core 8); the V2 removal steps a person runs (I1 to I6); the targets after the load test (G9); AWS's answers on the token cap and the function-copy limit (E8, the owner asks).
- *Records since added to this file:* the server's connection settings (J2, below); query plans before and after for the 16 indexes of revision `216c9b734c10` and for `ix_task_owner` (D9, below).
- *Records for the close-out (step 8 writes them against the final code; the build phase may not write durable records):* `docs/deferred.md` entries from the deferred candidates in the review handoff (Core 7); for G7, the two staging measurements named in the tracing parity section below (the per-feature answer itself is in that section).
- *Waiting for the owner:* nothing from the build phase; the rulings below are made.
- *Known and untested:* a process that makes a model call before its first recount of live workers would size itself as if alone.

### The server's connection settings (rubric J2)

As built in `backend/Dockerfile:76` (the API container's start command) and the infrastructure:

| Setting | Value | Why |
|---|---|---|
| `--timeout-keep-alive` | 125 s | The load balancer keeps an idle connection for 120 s (`infra/infra/network_stack.py`, `idle_timeout`). The server's default of 5 s closed connections first and caused 502 answers; 125 s outlasts the balancer |
| `--proxy-headers` with `FORWARDED_ALLOW_IPS` | The VPC's address range (`infra/infra/policy_atlas_stack.py`, API and ops containers) | The real client address is read from `X-Forwarded-For`, trusted only when the request comes from inside the VPC (the load balancer) |
| `--no-server-header` | on | The answer carries no `server: uvicorn` header |
| `--timeout-graceful-shutdown` | 100 s | On the stop signal the server waits at most 100 s for open requests, so its shutdown code runs inside the container's 120 s stop time |
| Load balancer deregistration delay | 60 s | A task leaving the balancer finishes its open requests first |

### Query plans for the new indexes (rubric D9)

Measured by a `builder` on a scratch local database (dropped afterwards), 11 December: the 16 indexes of revision `216c9b734c10` and `ix_task_owner`. The plans for `ix_iof_task_created`, `ix_icf_task_created` and `ix_event_log_run_status` are recorded earlier in this file. **These are laptop plans on a local Docker Postgres with every page in memory**; compare buffers, not milliseconds (times moved up to twofold between runs of one plan; buffers did not). Seed: the Phase 0 seed plus extra rows: 3,000 tasks of 300 owners, 9,280 capability runs in every status, 20 workers, 11,160 tick rows, 24,960 model jobs, 780,000 events. "Without" is the query with the index dropped inside a transaction that was rolled back; each figure is the median of three runs. Full notes, the seed and every raw plan: `research/index-plans/PLANS.md` (gitignored).

| # | Index | Table and columns | Query it serves (file, function) | Without the index (node · buffers · ms) | With the index (node · buffers · ms) | Used by the planner |
|---|---|---|---|---|---|---|
| 1 | `uq_capr_one_active` | `capability_run (task_id) WHERE ((parent_capability_run_id IS NULL) AND (status = ANY (ARRAY['queued', 'running', 'paused'])))` | admission check: the task's active parentless walk: `api/routers/common.py active_parentless_walk` | Index Scan using ix_capr_task_status on capability_run · 2 buffers (hit 2, read 0; on the table 2) · 0.011 ms | Index Scan using uq_capr_one_active on capability_run · 1 buffers (hit 1, read 0; on the table 1) · 0.007 ms | yes |
| 2 | `ix_capr_claim_scan` | `capability_run (started_at) WHERE ((parent_capability_run_id IS NULL) AND (status = ANY (ARRAY['queued', 'running'])))` | the queue's claim (worker): `runtime/worker.py _CLAIM (Worker.claim)` | ModifyTable on capability_run; Bitmap Heap Scan on capability_run; Bitmap Index Scan using uq_capr_one_active; Bitmap Index Scan using ix_capr_task_status; Bitmap Index Scan using ix_capr_task_status; Index Scan using uq_capr_id_task on capability_run · 170 buffers (hit 170, read 0; on the table 142) · 0.545 ms | ModifyTable on capability_run; Bitmap Heap Scan on capability_run; Bitmap Index Scan using ix_capr_claim_scan; Bitmap Index Scan using ix_capr_task_status; Bitmap Index Scan using ix_capr_task_status; Index Scan using uq_capr_id_task on capability_run · 171 buffers (hit 171, read 0; on the table 143) · 0.408 ms | yes |
| 3 | `ix_capr_claim_scan` | `capability_run (started_at) WHERE ((parent_capability_run_id IS NULL) AND (status = ANY (ARRAY['queued', 'running'])))` | the ceiling count of live runs (lease check): `core/claims.py LIVE_RUNS_SQL (live_runs)` | Bitmap Heap Scan on capability_run; Bitmap Index Scan using uq_capr_one_active · 64 buffers (hit 64, read 0; on the table 63) · 0.099 ms | Bitmap Heap Scan on capability_run; Bitmap Index Scan using ix_capr_claim_scan · 68 buffers (hit 68, read 0; on the table 67) · 0.090 ms | yes |
| 4 | `ix_capr_task_status` | `capability_run (task_id, status)` | task list: each task's active walk, a page of 20: `api/routers/common.py _active_walks` | Seq Scan on capability_run · 221 buffers (hit 221, read 0; on the table 221) · 1.635 ms | Bitmap Heap Scan on capability_run; Bitmap Index Scan using ix_capr_task_status · 35 buffers (hit 35, read 0; on the table 35) · 0.037 ms | yes |
| 5 | `ix_artefact_task_created` | `artefact (task_id, created_at)` | the task's latest report: `runtime/chat_context.py:216-221 (rebuilt)` | Seq Scan on artefact · 27 buffers (hit 27, read 0; on the table 27) · 0.048 ms | Index Scan using ix_artefact_task_created on artefact · 3 buffers (hit 3, read 0; on the table 3) · 0.010 ms | yes |
| 6 | `ix_char_task_run` | `characterisation_result (task_id, run_id)` | steering bundle: one characterisation result: `runtime/steering_bundles.py:153-157 (rebuilt)` | Seq Scan on characterisation_result · 28 buffers (hit 28, read 0; on the table 28) · 0.033 ms | Index Scan using ix_char_task_run on characterisation_result · 3 buffers (hit 3, read 0; on the table 3) · 0.007 ms | yes |
| 7 | `ix_exr_task_run` | `extraction_result (task_id, run_id)` | steering bundle: one extraction result: `runtime/steering_bundles.py:722-726 (rebuilt)` | Seq Scan on extraction_result · 28 buffers (hit 28, read 0; on the table 28) · 0.073 ms | Index Scan using ix_exr_task_run on extraction_result · 3 buffers (hit 3, read 0; on the table 3) · 0.010 ms | yes |
| 8 | `ix_iof_task_record` | `intervention_outcome_finding (task_id, extraction_record_id)` | group step: finding references of 100 extraction records: `evidence_search/group/group.py _load_finding_references` | Bitmap Heap Scan on intervention_outcome_finding; Bitmap Index Scan using ix_iof_record; Bitmap Index Scan using ix_iof_task_created · 220 buffers (hit 220, read 0; on the table 160) · 1.015 ms | Bitmap Heap Scan on intervention_outcome_finding; Bitmap Index Scan using ix_iof_task_record · 105 buffers (hit 105, read 0; on the table 45) · 0.864 ms | yes |
| 9 | `ix_icf_task_record` | `implementation_context_finding (task_id, extraction_record_id)` | group step: finding references of 100 extraction records: `evidence_search/group/group.py _load_finding_references` | Bitmap Heap Scan on implementation_context_finding; Bitmap Index Scan using ix_icf_task_created; Bitmap Index Scan using ix_icf_record · 195 buffers (hit 195, read 0; on the table 119) · 0.877 ms | Bitmap Heap Scan on implementation_context_finding; Bitmap Index Scan using ix_icf_task_record · 105 buffers (hit 105, read 0; on the table 29) · 0.808 ms | yes |
| 10 | `ix_ipr_task_record` | `intervention_profile_record (task_id, extraction_record_id)` | group step: finding references of 100 extraction records: `evidence_search/group/group.py _load_finding_references` | Bitmap Heap Scan on intervention_profile_record; Bitmap Index Scan using ix_ipr_record · 183 buffers (hit 183, read 0; on the table 109) · 0.867 ms | Bitmap Heap Scan on intervention_profile_record; Bitmap Index Scan using ix_ipr_task_record · 105 buffers (hit 105, read 0; on the table 31) · 0.764 ms | yes |
| 11 | `ix_iof_task_record` | `intervention_outcome_finding (task_id, extraction_record_id)` | funnel: count of outcome findings: `api/read_models/repository.py:836-842 funnel_out (rebuilt)` | Index Only Scan using ix_iof_task_created on intervention_outcome_finding · 23 buffers (hit 23, read 0; on the table 23) · 0.273 ms | Index Only Scan using ix_iof_task_record on intervention_outcome_finding · 8 buffers (hit 8, read 0; on the table 8) · 0.246 ms | yes |
| 12 | `ix_icf_task_record` | `implementation_context_finding (task_id, extraction_record_id)` | funnel: count of context findings: `api/read_models/repository.py:842-848 funnel_out (rebuilt)` | Index Only Scan using ix_icf_task_created on implementation_context_finding · 13 buffers (hit 13, read 0; on the table 13) · 0.148 ms | Index Only Scan using ix_icf_task_record on implementation_context_finding · 8 buffers (hit 8, read 0; on the table 8) · 0.130 ms | yes |
| 13 | `ix_runs_capability_run` | `runs (capability_run_id)` | resume: the attempts of one walk: `runtime/continuation_state.py:223-228 (rebuilt)` | Seq Scan on runs · 269 buffers (hit 269, read 0; on the table 269) · 0.396 ms | Index Scan using ix_runs_capability_run on runs · 3 buffers (hit 3, read 0; on the table 3) · 0.011 ms | yes |
| 14 | `ix_runs_capability_run` | `runs (capability_run_id)` | step start: the walk's open slot of a step: `runtime/step_io.py step_slot` | Seq Scan on runs · 269 buffers (hit 269, read 0; on the table 269) · 0.502 ms | Index Scan using ix_runs_capability_run on runs · 3 buffers (hit 3, read 0; on the table 3) · 0.010 ms | yes |
| 15 | `ix_scov_task_scope` | `search_coverage_record (task_id, evidence_scope_id)` | steering bundle: search coverage of one scope: `runtime/steering_bundles.py:177-187 (rebuilt)` | Seq Scan on search_coverage_record · 14 buffers (hit 14, read 0; on the table 14) · 0.032 ms | Index Scan using ix_scov_task_scope on search_coverage_record · 3 buffers (hit 3, read 0; on the table 3) · 0.011 ms | yes |
| 16 | `ix_sar_task_source` | `source_appraisal_result (task_id, task_source_snapshot_id)` | evidence page: the appraised documents: `api/read_models/repository.py:1279-1285 evidence_page (rebuilt)` | Seq Scan on source_appraisal_result · 319 buffers (hit 319, read 0; on the table 319) · 1.468 ms | Index Only Scan using ix_sar_task_source on source_appraisal_result · 7 buffers (hit 7, read 0; on the table 7) · 0.225 ms | yes |
| 17 | `ix_stag_task_theme` | `source_tag (task_id, theme_id)` | evidence page: the documents of one theme: `api/read_models/repository.py:1290-1297 evidence_page (rebuilt)` | Seq Scan on source_tag · 337 buffers (hit 337, read 0; on the table 337) · 1.425 ms | Bitmap Heap Scan on source_tag; Bitmap Index Scan using ix_stag_task_theme · 10 buffers (hit 10, read 0; on the table 10) · 0.022 ms | yes |
| 18 | `ix_toc_evidence_task_link_hash` | `toc_item_evidence (task_id, link_id, item_hash)` | theory-of-change graph: judged item hashes: `api/routers/toc.py:270-274 toc_graph_out (rebuilt)` | Seq Scan on toc_item_evidence · 774 buffers (hit 774, read 0; on the table 774) · 3.001 ms | Index Only Scan using ix_toc_evidence_task_link_hash on toc_item_evidence · 33 buffers (hit 33, read 0; on the table 33) · 0.569 ms | yes |
| 19 | `ix_live_tick_task` | `live_tick (task_id)` | the stream's first tick read (since none, with the read guard): `core/tick_store.py read_rows (called as api/routers/sse.py:243 does)` | Seq Scan on live_tick · 584 buffers (hit 584, read 0; on the table 360) · 2.706 ms | Bitmap Heap Scan on live_tick; Bitmap Index Scan using ix_live_tick_task · 286 buffers (hit 286, read 0; on the table 62) · 0.925 ms | yes |
| 20 | `ix_live_tick_task` | `live_tick (task_id)` | the stream's tick read (since its last read 5 s ago, with the read guard): `core/tick_store.py read_rows (called as api/routers/sse.py:243 does)` | Seq Scan on live_tick · 363 buffers (hit 363, read 0; on the table 360) · 0.981 ms | Bitmap Heap Scan on live_tick; Bitmap Index Scan using ix_live_tick_task · 65 buffers (hit 65, read 0; on the table 62) · 0.044 ms | yes |
| 21 | `ix_model_job_task_kind_status` | `model_job (task_id, kind, status)` | check-in answer: the compiled preview holding the token: `api/continuation.py:389-397 answer_check_in (rebuilt)` | Seq Scan on model_job · 1,185 buffers (hit 1,185, read 0; on the table 1183) · 4.059 ms | Bitmap Heap Scan on model_job; Bitmap Index Scan using ix_model_job_task_kind_status · 31 buffers (hit 31, read 0; on the table 29) · 0.025 ms | yes |
| 22 | `ix_task_owner` | `task (owner_user_id)` | user stream: active runs of the person's tasks: `api/routers/sse.py _user_runs_now` | Seq Scan on task · 74 buffers (hit 74, read 0; on the table 55) · 0.200 ms | Bitmap Heap Scan on task; Bitmap Index Scan using ix_task_owner · 31 buffers (hit 31, read 0; on the table 12) · 0.043 ms | yes |
| 23 | `ix_task_owner` | `task (owner_user_id)` | run start: the person's waiting or running runs (capacity): `api/run_queue.py check_user_capacity` | Seq Scan on task · 74 buffers (hit 74, read 0; on the table 55) · 0.196 ms | Bitmap Heap Scan on task; Bitmap Index Scan using ix_task_owner · 31 buffers (hit 31, read 0; on the table 12) · 0.030 ms | yes |

**Every index is used by the planner for the query it was added for.** What the plans also show:

- `uq_capr_one_active` gives no read gain (another index answers the same read). Its job is the rule "one active top-level run for each task", which a plan cannot show.
- `ix_capr_claim_scan` gives no gain at this size: without it the planner uses `uq_capr_one_active`, whose condition covers the claim's. **The claim reads every queued and running top-level run, sorts them and keeps one**, because its order starts with "is this a continued run", which no index holds in order. So the claim's cost grows with the queue's depth plus the running runs. At the seeded 181 such runs it is 171 buffers and under half a millisecond; the load test's queue wait and claim time will show whether it matters at 30 runs.
- `ix_icf_task_record` gives no gain on the funnel count (a later index of this task also starts with `task_id`); both `*_task_record` indexes still halve the group step's reads.
- The stream's first tick read still scans `capability_run` (221 buffers) inside its join, because the planner expects few tick rows; the later reads use primary-key lookups.

Not measured: what each index costs on writes; production sizes (none is recorded, so the seed is an assumption).

### Tracing parity: what Langfuse shows today and what the OpenTelemetry traces as built carry (rubric G7)

The per-feature answer, read from the code (`core/otel.py`, `core/tracing.py`) and the Phase 0 proofs, not from a live system. "OTel" is the traces the app sends to CloudWatch Transaction Search.

Read from the code (`core/otel.py`, `core/tracing.py`) and proofs P10 and P17, not from a live
system. "OTel" = the traces the app sends to CloudWatch Transaction Search on staging.

| Langfuse feature we use | OTel traces as built | What is missing |
|---|---|---|
| A trace for each step of a run (`run:<component>` with a `component:` child), grouped by session (the task) | One trace for each whole run (trace id = run id): `run` → `step <name>` → `model.call`. Each API request is its own trace | No session grouping: a task's runs are separate traces, joined only by the `policy_atlas.task_id` attribute. The start request's HTTP trace is not linked to the run's trace (joined by the run id in log lines) |
| Model input and output on each generation | On `model.call` as `gen_ai.input.messages` / `gen_ai.output.messages`, only when `TRACE_MODEL_IO=1` and only when Langfuse is also on (the text is copied from what is written to the Langfuse generation); cut at 60,000 characters | No text when Langfuse is off. Calls outside `traced_attempts` (embeddings, `traced_call` sites, theme grouping) get no `model.call` span |
| Token counts by kind | `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `policy_atlas.usage.total_tokens` on `model.call` | Cache-read and reasoning-token breakdowns (nested dicts) are not copied |
| Cost per call and per trace (Langfuse prices from the token counts) | None | No cost: Omni would have to price tokens itself, or the app would have to send a price |
| Scores (`score_summary`, screening, classification, ranking scores) | None | Scores are not copied to spans |
| User id | `user.id` on `model.call` (the opaque sign-in id, from `trace_scope`) | Not on the run or step spans |
| Sessions (by task) | None (see the first row) | Session view |
| Prompt versions | `policy_atlas.prompt_version` on `model.call`, when the call records one in its metadata | Langfuse prompt-management links (we do not use them) |
| Errors on an attempt | Span status ERROR with the error's class name only (a message can quote user text) | The error message |
| Retries as separate generations with a shared call id | One `model.call` span per attempt with `policy_atlas.attempt` | The shared `logical_call_id` is not copied |
| Environment (`langfuse.environment`) | Resource attribute `deployment.environment.name` from `OTEL_RESOURCE_ATTRIBUTES` | Nothing |

Not measured here: the monthly cost with prompt text on (G7 asks for it; it needs a staging
week of `aws/spans` volume), and whether Omni's AI features read the `gen_ai.*` attributes.

So the traces as built are not yet a replacement for Langfuse: cost, scores and the session view are missing, and model text reaches a span only when Langfuse is also on. Langfuse stays on (the contract does not remove it). The two things that only staging can give, the monthly cost of the spans with prompt text on and whether CloudWatch Omni reads these attributes, are Phase 14 checks.

### The rulings at the end of the build phase

**All ruled by the owner on 12 December.** R1 to R5: "Accept all five", each as the lead recommended; for R5 the rule is written in `infra/DEPLOYMENT.md` § "The limits on model calls" (a tier's limit is at least its floor times the largest number of processes; no start check is built). R6, the owner's polish pass: the owner reviewed the screenshots of the states (`research/shots-states/`, mock mode, 1280 and 400 wide) and signed off: "I've taken a look at the screenshots and it looks fine". The owner did not look at the live app in this pass. Asked whether the screenshot sign-off stands as the build phase's owner polish pass, the owner ruled the same day: "Screenshots stand". So the polish passes of the build phase are complete: the agent's pass (four rounds, in the annex's polish log), the annex updated, and the owner's sign-off recorded. The owner then looked at the live app as well and signed off the same day: "I've looked on the live app and it's fine." So the owner's polish pass is done on the live app too. (The lead had started a further agent pass on the live local app; the owner said it was not needed, and it was stopped before it produced anything.)


| # | Item | The lead's recommendation |
|---|---|---|
| R1 | Two interface additions from the gap work have no ruling: the frames `shortlist.note_written` / `shortlist.note_failed`, and `code` and `message` on `toc.review_changed` | Accept; they follow the other jobs' pattern (contract § S4) |
| R2 (replaced on 12 December by the owner's final ruling on output caps, above: loose safety limits) | Output caps: the owner approved 12 sites; the lead put 3 back (the two extract sites, whose stored extraction key includes the cap, so a lower cap would extract every stored document again; and search query generation). Nine stand | Accept nine |
| R3 | The missing-paper route answers 201 with a job id, not 202: one route serves every kind of feedback and the record is written at once | Accept as built |
| R4 | Actions by hand outside the contract's list: one restart of staging's writer, the retention of three CDK helper log groups, Transaction Search and the spans log group in each account, the load-test copy's sign-in pool and bucket settings | Accept; each is in `infra/DEPLOYMENT.md` |
| R5 | The limit can be passed by more than one share when a tier's limit divided by the number of processes is below the tier's floor (for example `fast`: limit 96, floor 48, 4 processes allow 192). Ruling A9 accepted the floor; this is its consequence. The plan's start check against the largest worker count is not built | Accept, with the rule in the deployment guide: a tier's limit is at least its floor times the largest number of processes; or have the start check built |
| R6 | The owner's polish pass on the live app (build step 5b) and its sign-off: the agent pass and the annex are done; screenshots are in `research/shots-states/` | The owner's pass, when the owner chooses |

### The table

Read-only, 11 December 2026, on `task/074-scaling-robustness` at 43a0758d (the last code
commit is feb519ae; the commits after it change `verification.md` only). No test was run;
"opened" means the test was read and its assertions checked against the box. The first pass
(`research/rubric-evidence.md`) was made on 6e1bdac4, before the gap work. Two read-only
lanes did the box-by-box work (`parts/01a.md`: Core, A to D; `parts/01b.md`: E to the end);
the lead of this pass spot-checked their citations by grep and corrected one row (S4, the
check-in 204).

Words used:
- **BE** = `backend/tests`, **FE** = `frontend/src`, **verif** = this task's `verification.md`.
- **met**: a committed test or record shows it. **met as ruled**: built differently from the
  contract's wording, and the owner accepted it (rulings A1 to A15 and the later rounds of
  11 December, verif lines 165-226). **needs staging**: every code clause is met; what is left
  can only be shown on staging, in the load test (H3) or with real runs. **partly**: something
  named is missing. **not met**: nothing yet, with the reason.
- A box takes the weakest status of its clauses, except that a box whose only open clauses are
  staging or load-test checks is **needs staging**.
- **Cut point**: a place inside a step where a test stops the step on purpose (as a dying
  worker would), then runs it again. **CDK**: the AWS Cloud Development Kit. **EMF**:
  CloudWatch's Embedded Metric Format. **ADR**: architecture decision record.

#### Counts (121 boxes)

| Status | This pass | First pass (6e1bdac4) |
|---|---:|---:|
| met | 46 | 38 |
| met as ruled | 6 | 0 (the first pass found no recorded rulings; they were recorded afterwards) |
| needs staging | 39 | 27 |
| partly | 19 | 43 |
| not met | 11 | 13 |

Of the 11 not met: 9 are later phase by design (Core 8 the review stack; E8 an owner action
with AWS; G9 targets after the load test; I1 to I6 the V2 removal steps a person runs); 2 are
real gaps (Core 7, J2).

| Status | Boxes |
|---|---|
| met (46) | Core 4; A1, A2, A3, A6, A7, A8, A10, A11, A15; B1, B2, B3, B4, B5, B9; C1, C2, C3, C4, C5, C6; D4, D5, D10; E2, E3, E10; G8; H0; S3, S5, S7, S8; J3; L2, L3, L4, L6, L7, L8, L12, L13; K2, K3; Nesta 2 |
| met as ruled (6) | D7 (A10), D11 (A13), E1 (A2), S2 (A5), S6 (A4), L9 (A8 and the second round) |
| needs staging (39) | Core 2; A4, A5, A12, A13, A14, A16, A17, A18; B7, B8, B10; C7; D1, D2, D6, D8; E4, E7, E9; P2; G1, G2, G4, G5, G6; H1, H2, H3, H4, H5, H6; S1; L1, L5, L10, L11; K1; Soak |
| partly (19) | Core 1, Core 3, Core 5, Core 6; A9; B6; D3, D9, Measured changes; E5, E6; P1; G3, G7; S4; J1; Nesta 1; Specs; ADR |
| not met (11) | Core 7, Core 8; E8; G9; I1, I2, I3, I4, I5, I6; J2 |

#### Core

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| Core 1 | Implementation satisfies the contract | partly | The rows below; verif "Known unverified items" (lines 334-348) | The `partly` and `not met` boxes of this file and of the other lane; all staging and load-test clauses |
| Core 2 | `make verify` passes; H3 live check passed | needs staging | verif line 324: `make verify` on feb519ae exit 0 (backend 6,417 passed, 0 failed; mypy clean; infra 238; drift-check OK; frontend 2,526). `git diff --stat feb519ae..HEAD` = only `verification.md` (+5 lines), so the gate holds for HEAD | H3 not run (verif row 41, Phase 14 not started) |
| Core 3 | No approval-gated change beyond the gate table | partly | First-pass gaps now ruled: `stop_requested`/`end_reason` (ruling A15), plan patch 200 or 202 (A7), egress guard list (A12), `section_delta` fields (A1); production Bedrock key from the task role and production tracing with prompt text (verif line 224, owner); staging key from role (verif line 212) | Two public-interface additions made in the gap work have no plan § 2 entry and no recorded ruling: the frames `shortlist.note_written {job_id, written}` / `shortlist.note_failed`, and the new `code` and `message` fields on `toc.review_changed` (verif line 234; plan.md:327 lists only `reviewing`). Same kind as A15, which needed a ruling |
| Core 4 | No generated file or secret hand-edited; drift-check green | met | verif line 324 (drift-check OK in the exit gate) | — |
| Core 5 | No test deleted, skipped or weakened unless covered and the review confirmed | partly | Test-removal list: see fragment 04 (other lane). Gap work restored six of seven weakened tests (verif line 233) and the seventh (run-row check) was rewritten to ruling A4 (verif line 244; opened BE/api/test_run_queue.py::test_nothing_updates_a_run_row_between_its_claim_and_its_end) | The review that must confirm has not run (Core 8). Detail in fragment 04 |
| Core 6 | Evidence recorded in verif | partly | Progress log, proofs, rulings, gap work, exit gate are recorded | Empty sections: "Diff summary", "Simplification (build step 5c)", "Intent & assumptions", "Public safety" (verif lines 328-333, 350). Progress-log row 40 (Phase 13) still says "Not started" though the exit gate ran |
| Core 7 | Known gaps in `docs/deferred.md`, each with its number | not met | `git diff origin/dev...HEAD -- docs/deferred.md`: 10 lines removed (4 fixed entries), 0 added | No entry for the build's open items (list under "Real gaps left") |
| Core 8 | Tier 4 review stack ran | not met (later phase by design) | verif row 40: Phase 13 not started; verif line 354: Codex second-family review owed | Review stack (task-cycle phase C) |

#### A. Runs survive deploys, crashes and scale-down

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| A1 | Service mode: start makes a `queued` run; API runs no walk; a worker runs it | met | BE/api/test_run_queue.py::test_in_service_mode_the_api_runs_no_walk_and_a_worker_does (opened: app built with `worker_mode="service"`; the app's own worker `scan()` takes nothing; row stays `queued`, unclaimed; a separately built worker runs it). Closes the first pass's gap (the app's start-up now decides) | — |
| A2 | Two workers claim different runs; no one acts on another's live lease; a starting process interrupts nothing | met | BE/runtime/test_worker.py::test_two_workers_claim_different_runs_and_leave_a_live_lease_alone, ::test_workers_claiming_at_once_never_pass_the_ceiling_or_share_a_run (opened: 100 rounds, 4 workers, distinct ids); BE/api/test_run_queue.py::test_a_process_that_starts_touches_no_run_and_a_queued_run_survives_a_restart (opened) | — |
| A3 | Taken-over worker refused on every write path; stop only on a failed fence, child walk included; cut-off worker starts no model call | met | Write paths: BE/runtime/test_worker.py::…cannot_write_its_state_rows, ::…cannot_append_its_events, ::…cannot_end_the_run (opened); BE/api/test_streams.py::test_a_worker_whose_lease_was_taken_over_is_refused_a_tick_write; BE/runtime/test_step_frame.py::test_an_item_save_by_a_worker_whose_lease_was_taken_is_refused; BE/evidence_search/sourcing/test_ingest_stage.py::test_a_worker_that_lost_its_run_sends_no_fetch_message; BE/runtime/test_child_joins.py::test_a_worker_whose_lease_was_taken_writes_no_child. Child walk: BE/runtime/test_deploy_drain.py::test_a_running_child_walk_whose_run_was_taken_over_is_refused_its_next_write (new, opened: root fence raised while an option search is held in a step; the child ends with `FenceLost` and its rows are unchanged). Only on a fence: BE/runtime/test_worker.py::test_a_worker_stops_a_run_only_when_a_fence_check_fails. No model call: ::test_a_worker_cut_off_longer_than_its_lease_starts_no_new_model_call | — |
| A4 | Outage longer than the lease resumes nothing; load test: writer restart, 0 resumes | needs staging | BE/runtime/test_worker.py::test_an_outage_longer_than_the_lease_resumes_nothing_and_waiting_writes_land (simulated outage) | Load test: a writer restart with 0 resumes |
| A5 | Expired lease reclaimed, goes on from last finished step, children kept; load test: kill-to-claim under 2 / 4 min | needs staging | BE/runtime/test_resume_parity.py::test_a_run_taken_over_at_any_step_boundary_ends_as_one_never_stopped (slow; 5 chains), ::test_a_run_taken_over_at_a_middle_step_boundary_ends_as_one_never_stopped; BE/runtime/test_child_joins.py::test_a_parent_taken_over_keeps_finished_children_and_restarts_the_others; BE/runtime/test_resume.py::test_a_resumed_parent_takes_its_children_again_under_their_own_ids | Load test: time from killed worker to new claim |
| A6 | Each capability and step boundary: resumed step gets the same context | met | BE/runtime/test_resume_parity.py::test_a_run_taken_over_at_any_step_boundary_ends_as_one_never_stopped (opened: chains evidence_search, baseline, longlist, assessment, theory_of_change; built state equals live state; `scope_context` compared as a subset) | Note: the shortlist walk and the report-rewrite walk have one step each (`SHORTLIST_CHAIN`, `REPORT_CHAIN` in `runtime/scoping_plan.py`), and that step runs inside the longlist and assessment chains, so no boundary of theirs is untested |
| A7 | Each follow-on survives a worker killed after the first walk | met | BE/api/test_follow_ons.py: the four `…_survives_the_worker_dying` tests and ::test_a_walks_end_and_what_follows_it_commit_together_or_not_at_all (spot-checked) | — |
| A8 | After a resume no attempt left open; no stage started for ever | met | BE/runtime/test_resume.py::test_a_run_killed_inside_a_step_goes_on_from_that_step_and_says_so (opened, new lines 89-97: no attempt `running`; `sse.walk_stages` has no stage left `started`). The gap work found and fixed a product fault here (`walk_stages` raised on `stage.restarted`, verif line 232) | — |
| A9 | verif lists every step with its cut points; a cut test per cut point; two acquires store one document once | partly | Cut tests now cover every step the first pass found without one (opened): BE/evidence_search/test_shared_steps_rerun.py::test_full_text_screen_cut_after_a_documents_verdict_matches_a_run_never_cut, ::test_full_text_screen_cut_before_its_end_asks_for_nothing_again, ::test_screen_in_cut_after_its_first_document_writes_nothing_and_runs_again_whole, ::test_appraise_cut_and_run_again_matches_a_run_never_cut; BE/options_scoping/test_longlist_steps_rerun.py::test_the_intervention_profile_cut_and_run_again_matches_a_run_never_cut, ::test_inherit_cut_and_run_again_matches_a_run_never_cut, ::test_an_added_option_s_status_cut_and_run_again_matches_one_never_cut, ::test_shortlist_cut_after_its_lost_picks_were_cleared_…; BE/options_scoping/test_baseline_steps_rerun.py::test_a_baseline_step_cut_after_its_first_item_was_saved_asks_only_for_the_others_again (first_read, measures_ledger, baseline_analysts), ::test_a_landed_reader_cut_after_its_first_read_leaves_the_step_only_the_others; BE/options_scoping/test_assessment_steps_rerun.py::test_option_analysts_cut_after_its_first_paper_…, ::test_assess_options_cut_and_run_again_…, ::test_the_option_walks_fan_out_cut_and_run_again_starts_each_walk_once. Exact call counts now asserted (screen, full-text screen, item-after-1 cases; ToC matrix per commit 0dd25973). Two acquires: ::test_two_acquires_on_one_task_store_each_document_once (opened; links only) | verif has no as-built list of every step with its cut points; the only list is the plan's (`plan-annex-steps.md` § 1) and the first pass's § 2, which is gitignored and now out of date |
| A10 | Four pauses and four deploys both finish; fourth claim after a lost worker ends interrupted and tells the user | met | BE/runtime/test_worker.py::test_claims_after_four_pauses_raise_the_fence_and_never_the_crash_count (new, opened: four pause-and-requeue rounds, each claim gives `running`, fence +1, crash count 0); BE/runtime/test_deploy_drain.py::test_a_run_given_up_in_its_step_at_a_stop_is_taken_over_from_that_step_and_no_crash_counts[4]; BE/api/test_run_queue.py::test_the_fourth_take_over_after_a_lost_worker_ends_the_run_interrupted_and_says_why (opened); BE/api/test_cancel_run.py::test_a_run_past_the_resume_limit_reads_resumes_exhausted; FE/views/ArtefactView.test.tsx "says a run interrupted too often…" | Note: the four-pause test's walk body does nothing, so it proves no limit ends the run, not a full walk to its end |
| A11 | `run.resumed`; reconnect gets each event once; no doubled partial output; `cut` + `stage.restarted`; FE resumed state | met | BE/runtime/test_resume.py::test_a_run_killed_inside_a_step_goes_on_from_that_step_and_says_so (opened: one `cut`, one `stage.restarted`, one `run.resumed`); BE/api/test_run_queue.py::test_a_take_over_says_it_resumed_at_the_stage_of_the_attempt_it_cut (opened); BE/api/test_sse.py::test_sse_replay_idempotence_and_cursor_suffix; BE/api/test_streams.py::test_a_stream_sends_only_the_new_part_of_the_section_text, ::test_a_resumed_run_and_a_cut_step_map_to_their_frames; FE/views/workspace/RunTrace.test.tsx, FE/store/reducer.test.ts | — |
| A12 | Load test: rolling deploy at 20 runs ends 0 runs; drain-end run stops at step end and resumes; a join stops at once; staging: no old worker past drain | needs staging | BE/runtime/test_deploy_drain.py::test_a_worker_drains_when_a_newer_release_runs_and_takes_runs_again_after_a_rollback, ::test_a_run_whose_worker_is_told_to_stop_goes_back_whole_and_ends_as_one_never_stopped; join at once: ::test_a_stop_while_a_walk_waits_in_its_join_hands_the_run_back_before_the_children_end (new, opened: the run is handed back `queued`/`deploy` while the held child is still `running` inside its step; a second worker ends it as a run never stopped); cancel in a join: BE/api/test_cancel_run.py::test_a_join_ends_at_once_when_its_run_is_cancelled | Load test (rolling deploy at the 20-run step); staging (two deploys in a row) |
| A13 | DEPLOYMENT.md and spec state the order; second migration waits on the lease; staging full-stop deploy, every run resumed | needs staging | `infra/DEPLOYMENT.md` § 4; `docs/specs/system/web-api.md` "Deployment posture"; BE/core/test_migration_lock.py::test_a_migration_run_waits_while_another_holds_the_lock | Staging: the full-stop deploy once, every run resumed |
| A14 | First deploy full-stop with announcement, recorded; no rollout step names an older image | needs staging | `plan.md` § 10; `infra/DEPLOYMENT.md` ("There is no older image to go back to") | The first deploy and its record |
| A15 | Stop flag at step end, at a join, before a claim; ToC stop and assessment cut-off use it | met | BE/api/test_cancel_run.py::test_a_running_run_cancelled_ends_aborted_at_its_step_end_and_its_children_get_the_flag, ::test_a_deploy_stop_ends_the_run_at_its_step_end_interrupted_with_resume_off, ::test_a_join_ends_at_once_when_its_run_is_cancelled, ::test_a_cancelled_run_whose_worker_died_is_ended_at_the_next_claim_not_run; BE/theory_of_change/test_edits.py::test_a_stop_sets_the_checks_stop_flag_and_drops_the_checks_waiting_behind_it; BE/runtime/test_option_search.py::test_interrupting_a_still_queued_child_ends_it_at_once; BE/options_scoping/test_assessment_walks.py::test_an_option_walk_past_its_time_limit_stops_before_its_next_step | Note (carried): no test reads the flag's value on the time-limit path itself; the behaviour is tested |
| A16 | Staging: failing image rolled back with no person, API and workers | needs staging | Probe P8 part C on a throwaway service only (verif line 63) | Staging check on the real services |
| A17 | Staging: idle process stops inside 120 s, traces arrive | needs staging | Support: infra/tests/unit/test_stop_budget.py; BE/api/test_streams.py::test_a_stream_ends_normally_when_the_process_stops | Staging check |
| A18 | The three settings each have their effect; staging rehearses the way back | needs staging | `in_process`: BE/api/test_run_queue.py::test_a_start_answers_with_the_queued_run_it_stored, infra/tests/unit/test_synth.py::test_autoscaling_pins_the_api_and_holds_the_workers_at_zero_in_process; resume off: BE/api/test_run_queue.py::test_with_resume_off_a_run_whose_worker_died_is_interrupted_by_the_claim (opened); notify off: BE/api/test_streams.py::test_with_notices_off_a_stream_reads_on_its_short_timer | Staging rehearsal of the way back with a passing run |

#### B. Scaling by adding processes

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| B1 | Two starts on two API instances give one run | met | BE/api/test_two_api_processes.py::test_two_starts_for_one_task_on_two_processes_make_one_run (two real server processes) | — |
| B2 | Event reaches streams on two instances after its notice; with notices off within the slow timer; no read between events but the timer | met | BE/api/test_api_notices.py::test_a_new_event_reaches_a_stream_on_each_of_two_api_processes; BE/api/test_streams.py::test_an_event_whose_notice_was_lost_arrives_within_the_slow_timer, ::test_with_notices_off_a_stream_reads_on_its_short_timer, ::test_a_new_event_reaches_a_stream_after_its_notice_and_nothing_is_read_between | Note: verif line 379 records this last test once failing on a read of the Task Agent's pending reply text; it passed in the exit gate, the cause was not written up |
| B3 | Worker's section delta reaches another API instance; late browser gets latest tick of each kind; no tick of a finished run kept | met | BE/api/test_api_notices.py::test_section_text_written_by_another_process_reaches_an_api_process_that_never_ran_the_walk (spot-checked: draft on connect, then the next part with `start` offset); BE/api/test_streams.py::test_a_late_stream_gets_the_latest_tick_of_each_kind_and_the_lists_so_far, ::test_the_tick_store_holds_no_tick_of_a_run_that_ended | Note (carried): the API process starts before the run, not after; it never held the run in memory, which is what the clause guards |
| B4 | Removed access: no further frame within 2 s with notice, within slow timer without | met | BE/api/test_api_notices.py::test_a_colleague_whose_access_is_removed_gets_no_frame_after_the_access_notice; BE/api/test_streams.py::test_a_lost_access_notice_still_closes_the_stream_within_the_slow_timer | — |
| B5 | Chat cancel and plan confirm work on the other instance | met | BE/api/test_chat_stream.py::test_a_chat_cancel_that_reaches_another_api_process_cancels_the_turn (second process simulated in one); BE/api/test_model_jobs.py::test_a_confirm_reads_the_compile_from_its_stored_job_and_uses_the_token_once (re-opened, file touched: the confirm needs only the stored job row; token used once) | — |
| B6 | Shares follow the rule for limits 5, 4, 12 and 1, 2, 3, 5 workers; after join or death, within the limit inside one refresh; never over by more than one share | partly | Rule (as ruled A9, floor = the tier's widest call site): BE/core/test_limits.py::test_each_process_takes_its_whole_share_of_the_limit (12 cases), ::test_a_share_is_never_below_the_widest_call_site_of_its_tier, ::test_each_tiers_widest_figure_covers_the_widest_pool_or_fan_out_it_runs. Over by at most one share: BE/runtime/test_shares.py::test_two_processes_hold_at_most_the_limit_and_one_share_between_them (new, opened). Join and death: BE/core/test_limits.py::test_a_refresh_after_a_worker_joins_resizes_the_share; BE/runtime/test_shares.py::test_a_refresh_counts_only_live_workers_and_resizes_the_share (a worker with a 600 s old heartbeat is not counted); BE/core/test_limits.py::test_after_a_shrink_no_place_is_granted_until_calls_in_flight_fall_below_it | "Inside one refresh interval" is not tested: no test drives the refresh loop (`runtime/process.py::_start_share_refresh`, every `heartbeat_seconds`). As built a dead worker stops counting only when its heartbeat is older than the lease (60 s), so the bound after a death is the lease plus one refresh, not one refresh |
| B7 | Load test: 10 to 30 runs adds workers then falls back; `cdk diff` shows ranges and rules; a deploy does not undo a count | needs staging | Synth: infra/tests/unit/test_synth.py::test_autoscaling_rules_and_ranges_with_the_worker_service_on, ::test_each_environment_sets_a_smallest_and_largest_count_for_both_services, ::test_app_stack_deploy_invariant_values_are_template_pinned | Load test; the `cdk diff` of each environment at deploy; a deploy that keeps the count |
| B8 | Stopping worker claims nothing, protected while it holds a run in its drain; load test: scale-down lost 0 runs | needs staging | BE/runtime/test_deploy_drain.py::test_a_worker_drains_when_a_newer_release_runs_and_takes_runs_again_after_a_rollback (`claims_open` false; opened lines 300-329); BE/runtime/test_task_protection.py::test_protection_is_set_on_the_first_claim_renewed_and_dropped_when_idle, ::test_a_draining_worker_protects_itself_no_longer_than_its_drain | Load test: scale-down under load |
| B9 | No claim over the worker cap; many workers never pass the ceiling (100 tries) | met | BE/runtime/test_worker.py::test_a_worker_claims_no_run_over_its_cap, ::test_workers_claiming_at_once_never_pass_the_ceiling_or_share_a_run (both opened) | Ceiling counts runs under a live lease (ruling A6) |
| B10 | Load test: peak connections at 30 runs under the plan's safe count | needs staging | Plan gives 60 until H4 (`plan.md` about line 606) | Load test |

#### C. Admission and fairness

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| C1 | Each start surface stores `queued`; oldest first, continued run first; `queued` survives restart; refusal logs reason; FE waiting state | met | First pass's surfaces (BE/api/test_run_queue.py, test_longlist_start.py, test_shortlist_start.py, test_longlist_turns.py, test_longlist_routes.py, test_runs_router.py, test_follow_ons.py, test_continuation_protocol.py) plus the two missing ones (commit cc18d08a, opened): BE/options_scoping/test_scoping_report.py::test_a_rewrite_stores_a_queued_run_started_from_the_report (`("queued", "report")`), BE/options_scoping/test_assessment_walks.py::test_a_start_assesses_the_shortlisted_options_with_no_finished_assessment (now asserts `("queued", "assess")`). Order: BE/runtime/test_worker.py::test_a_continued_run_is_claimed_before_older_new_starts (opened). Restart: BE/api/test_run_queue.py::test_a_process_that_starts_touches_no_run_and_a_queued_run_survives_a_restart. Log: ::test_a_refused_start_logs_its_reason (opened). FE/views/RunStatusBar.test.tsx | — |
| C2 | Assessment after longlist and check-in continuation go through the queue; person at limit refused in the insert's transaction; continuation not refused | met | BE/api/test_follow_ons.py::test_the_assessment_after_a_longlist_survives_the_worker_dying_and_no_limit_refuses_it (spot-checked); BE/api/test_continuation_protocol.py::test_an_answer_committed_before_a_crash_stays_queued_and_resumes; BE/api/test_runs_router.py::test_queued_runs_count_against_the_cap. Same transaction: BE/api/test_run_queue.py::test_two_starts_by_one_person_one_place_below_their_limit_admit_exactly_one (new, opened: the second start waits on the first's lock, then is refused `user_capacity`). Continuation at the limit: BE/api/test_check_ins_router.py::test_a_paused_run_continues_after_its_check_in_while_its_owner_is_at_the_run_limit (new, opened: new start 409 `user_capacity`, the answer is accepted) | — |
| C3 | Start answer and stored state agree | met | BE/api/test_run_queue.py::test_a_start_answers_with_the_queued_run_it_stored | — |
| C4 | A child that waited past its deadline in the pool, then ran inside it, is not failed | met | BE/runtime/test_child_joins.py::test_a_child_that_waited_past_its_deadline_in_the_pool_then_ran_inside_it_is_not_failed; BE/options_scoping/test_assessment_walks.py::test_an_option_walk_queued_for_the_shared_pool_is_not_failed_for_time, ::test_an_option_walk_queued_past_the_whole_wait_then_run_inside_it_is_not_failed | — |
| C5 | 2 and 3 tasks on 5, 6 tasks on 4: each holds its share; none waits behind two turns of another | met | Model-call limiter, exact numbers: BE/core/test_limits.py::test_with_no_more_tasks_than_places_each_task_reaches_its_share[(2,5),(3,5)], ::test_with_more_tasks_than_places_none_waits_behind_two_turns_of_another (6 on 4) (opened). Walk pools, built on the owner's second-round ruling (verif line 196, 243): BE/runtime/test_walk_pool_fairness.py::test_a_second_task_gets_its_share_of_places_while_the_first_still_has_walks_waiting, ::test_with_more_tasks_than_places_none_waits_behind_two_turns_of_another, each over all three pools (opened; the pools admit through the same `FairLimiter`) | Note: the walk-pool tests use width 4 (2 tasks; 6 tasks), not "3 tasks on 5"; the limiter they share has that case. Flagged deviation from plan Decision 6: a waiting child holds an idle thread (verif line 243) |
| C6 | Each queue message carries its run id as group id | met | BE/evidence_search/sourcing/test_ingest_stage.py::test_each_fetch_message_carries_its_run_as_the_message_group | — |
| C7 | 30 users behind one address under 50% of the firewall limit | needs staging | No browser session recorded; P11 waits (verif line 66) | The L11 browser session on staging, or an owner ruling |

#### D. Database

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| D1 | Load test: free memory above 1 GiB at 30 runs | needs staging | — | Load test |
| D2 | Pool timeout answers 503 `busy`; load test: 0 pool timeouts | needs staging | BE/api/test_busy.py::test_a_request_that_gets_no_database_connection_in_time_answers_busy | Load test |
| D3 | Every step holds 0 connections during a stubbed slow call | partly | Fixture BE/runtime/step_checks.py::held_connections; per-step tests in the six rerun files (Evidence search: acquire, screen_abstract, classify, extract, ingest, embedding, characterise, select, group, synthesise; Options scoping: the `_STEPS` of longlist, baseline, assessment plus scoping_report; the added option's status call; Theory of change: every step of `_STEPS`); BE/runtime/test_step_frame.py::test_a_converted_step_holds_no_connection_during_its_slow_call | `screen_full` has no held-connection test: BE/evidence_search/test_shared_steps_rerun.py::test_screen_holds_no_connection_during_its_calls runs `screen_abstract` only, and the full-text calls go through their own fan-out (`evidence_search/assess/screen.py` about lines 1325-1347). (`extract_interventions` shares `extract_scope` with the tested extract; `inherit`, `appraise`, `assess_options` make no slow call.) No test proves the parametrised lists name every registered step |
| D4 | Stop during a slow step returns in under 5 s (screen, search, `toc_select`); append waiting past 5 s gets 503 | met | BE/evidence_search/test_shared_steps_rerun.py::test_a_stop_during_a_slow_step_is_not_held_up_by_it (spot-checked: cancel plus event append while the step is held, under 5 s); BE/theory_of_change/test_steps_rerun.py::test_a_stop_during_a_slow_step_is_not_held_up_by_it; BE/api/test_busy.py::test_a_request_that_waits_too_long_for_a_tasks_lock_answers_busy | — |
| D10 | Failed and cut steps leave whole items or nothing; a cut-off leaves no partial write read as finished | met | BE/runtime/test_step_frame.py::test_a_failed_step_leaves_whole_items_and_no_end_block, ::test_a_cut_step_leaves_whole_items_and_nothing_that_reads_as_finished; time cut-off: BE/options_scoping/test_assessment_walks.py::test_an_option_walk_cut_off_during_a_step_stores_none_of_that_steps_writes (re-opened, commit c0df73e2: the cut step's attempt is not `succeeded`, no artefact stored, the option card reads `failed` with no headline, page or sections and the time-limit reason) | — |
| D11 | One test for each of the three faults | met as ruled | Chat cap: BE/api/test_chat_turns.py::test_members_reserving_on_one_task_at_once_cannot_pass_the_task_cap (cap of 4 per task: ruling A13); archive deadlock: BE/api/test_tasks_router.py::test_archive_waits_for_a_start_holding_the_task_then_refuses_its_run; add-option transaction: BE/options_scoping/test_longlist_steps_rerun.py::test_an_added_option_s_status_call_holds_no_connection | — |
| D5 | A forced deadlock on a short write is retried and succeeds | met | BE/runtime/test_write_retry.py::test_two_writers_that_deadlock_both_land (opened: two writers lock in opposite orders on real Postgres, both land), ::test_an_item_write_that_loses_a_deadlock_runs_again_and_its_rows_land_once, ::test_a_conflict_is_tried_again_after_a_short_pause_and_no_more_than_its_tries (3 tries pinned as a figure; `CONFLICT_TRIES = 3` in `runtime/fencing.py:162`, the contract's number). Every item write of a step uses the retrying `io.write_item` (verif line 431) | Note: about 170 `fenced_connect` sites and the ingest and embedding code behind them are not on the retry loop (verif line 431); they are not step short writes |
| D6 | An append that uses up its retries fails the step normally; load test: 0 allocation failures; allocation still `max + 1` | needs staging | Retry loop removed on the owner's ruling (item 31, event number at commit, verif line 162). BE/runtime/test_step_end.py::test_a_step_whose_opening_event_is_refused_fails_in_the_normal_way; `max + 1` under a per-task lock at commit (`core/events.py`), gap-free numbers in BE/core/test_events.py::test_a_flush_numbers_each_tasks_events_from_one_with_no_gap | Load test |
| D7 | Three session timeouts set on a new connection; idle-in-transaction one turned on after D3 held | met as ruled | BE/core/test_db.py::test_a_new_session_has_the_three_time_limits. Values: connect 10 s and lock wait 60 s are ruling A10; 10 minutes idle is the contract's. Order: verif rows 22-23: the Phase 5b lanes (their gates include the held-connection tests) were joined before D7 in Phase 6 (3b2c372f); the exit gate (line 324) passes every held-connection test with the timeout on | Note: D3's own gap (`screen_full`) means "D3 held for every step" is true only for the tested steps |
| D8 | Staging: a lock wait over 1 s is in the database log | needs staging | — | Staging check |
| Measured changes | verif lists each speed or load change with before and after, kept or reverted | partly | Scattered figures: D9 indexes (verif line 415: page 1 from 1,425 buffers to 326), user-stream index (row 39: 8,171 buffers / 34.6 ms to 62 / 1.0 ms), limiter off/on 1.65 s vs 1.69 s (line 421), slow-test lane (rows 35-37), link-label join (line 214, no change) | No section of its own. Changes with no before/after figure: `child_acquired_total` task filter (line 216: "plan not measured again"), the walk-pool fairness change, `CONFLICT_TRIES` 5 to 3, the slow timer 15 s to 60 s, output caps (E5 table has caps, not timings) |
| D9 | Each new index has its plan before and after; each D9 page a fixed number of queries; task list fixed per page; migration adds the indexes | partly | Plans in verif: `ix_iof_task_created`, `ix_icf_task_created` (line 415), `ix_event_log_run_status` (row 39). Task list: BE/api/test_tasks_router.py::test_a_task_list_page_reads_in_the_same_number_of_statements_whatever_its_size. Migration: BE/core/test_migration_head.py::test_the_database_at_head_has_the_declared_schema | (1) No statement-count test for the evidence page or the findings page (grep of BE finds only the task-list one; the evidence and findings counts are laptop baselines, verif lines 295-307). (2) Plans before and after are not in the record for the other indexes this task adds: in revision `216c9b734c10` (P13's set: `ix_capr_task_status`, `ix_char_task_run`, `ix_exr_task_run`, `ix_icf_task_record`, `ix_iof_task_record`, `ix_ipr_task_record`, `ix_sar_task_source`, `ix_scov_task_scope`, `ix_stag_task_theme`, `ix_toc_evidence_task_link_hash`, `ix_artefact_task_created`, `ix_runs_capability_run`; plans only in gitignored `research/proofs/P13-query-plans.md`) and `ix_task_owner` (revision `ad1f84ef6d8b`, no plan recorded). Contract D9's "evidence page pages in SQL" is not built; the owner offered it to task 075 (item 20, verif lines 207-210) |


#### E. Providers and tokens

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| E1 | Timed-out call sent at most 3 times; throttle waits ≥90 s, growing, differing; `Retry-After` up to 30 s; runner does not rerun a step for a throttle | met as ruled | Ruling A2 (verif item 12): 3 requests "across the call layer", the step may run once more. BE/core/test_retry_rule.py::test_a_timed_out_call_is_sent_at_most_three_times_by_the_call_level_layers, ::test_a_throttled_call_waits_growing_random_times_for_90_seconds_then_fails (two threads, waits differ), ::test_a_throttle_obeys_retry_after_up_to_30_seconds, ::test_the_runner_does_not_run_a_step_again_for_a_throttle | Rubric row wording still to change at review (A2 says so) |
| E2 | Same for a search call; a connection error is retried | met | BE/evidence_search/sourcing/test_search_live.py::test_a_throttled_search_keeps_trying_for_90_seconds_then_fails[OpenAlex, Overton], ::test_two_throttled_searches_of_one_provider_wait_different_times_for_90_seconds (new; one search after the other with seeded jitter, waits differ), ::test_a_throttled_search_obeys_retry_after_up_to_30_seconds, ::test_a_passing_failure_is_retried_then_succeeds[connection] | — |
| E3 | Two bundles in one worker share one pacer per provider | met | BE/evidence_search/sourcing/test_search_pacers.py::test_two_bundles_wait_on_one_pacer_for_each_provider | — |
| E4 | Staging and local default call Bedrock with a staging-account identity; test calls and retention recorded; a real staging run passed | needs staging | Key from the task role now built: BE/core/test_bedrock_key.py (10 tests, e.g. ::test_role_source_sends_the_current_key_and_then_the_renewed_one, ::test_key_never_outlives_the_role_credentials); infra/tests/unit/test_service_wiring.py::test_staging_makes_its_bedrock_key_from_the_task_role, ::test_production_makes_its_bedrock_key_from_the_task_role (production by owner's ruling, verif line 224); test calls and retention: verif P9 (line 64) | Staging deploy and a real run; a second `bedrock_key.renewed` line (verif line 235). "Local default" = developers using their staging keys, made by hand at deploy |
| E5 | Caps ≤2× largest output over ≥30 traced calls; five uncapped sites capped; a call at its cap fails as a cut answer and is counted; H6 had 0 | partly | Owner's ruling of 10 Dec (verif lines 99-123) narrows to 12 sites with ≥200 calls, none in Theory of change (covers group clustering staying uncapped). Built: 9 of the 12 (`core/output_caps.py`; BE/core/test_output_caps.py::test_every_cap_constant_equals_its_row). At-cap: BE/core/test_openai_turns.py::test_an_answer_that_ends_at_its_cap_fails_as_a_cut_answer_logged_and_counted_once; BE/evidence_search/test_answers_cut_at_cap.py | The lead put 3 owner-approved caps back (extract ICF 26,000, extract IOF 25,000, search generation 1,500; verif line 337) with no owner ruling recorded. H6's "0 at cap" needs staging |
| E6 | Three abstract screens in one worker stay within its share; verif lists every fan-out with its shared limit | partly | BE/evidence_search/assess/test_screen_shared_limit.py::test_three_abstract_screens_at_once_stay_within_the_tiers_share | verif has no fan-out list (only prose); the list is in the gitignored first-pass file § 3, and now misses that the three walk pools admit children through `FairLimiter` |
| E7 | Separate identities with the contract's rights; one day's calls and spend by identity; no person's name | needs staging | infra/tests/unit/test_bedrock_identities.py::test_one_user_for_the_deployment_each_developer_and_evaluations_with_opaque_names, ::test_developers_and_evaluations_may_call_any_bedrock_model_and_nothing_else, ::test_no_key_password_or_managed_policy_is_made; item 9 ruled (3 developers, verif line 193); deployment by role now built (E4 row) | Deployed identities, the role's test call, one day's split by identity (needs cost tags turned on) |
| E8 | AWS's answers on production's token cap and function-copy limit recorded | not met | No record in verif | Later phase by design: an owner action (plan § 12 row "E8: the owner") |
| E10 | Above the share a start stays `queued` with its reason, a running run finishes; a figure >20 min old opens the guard | met | BE/runtime/test_token_guard.py::test_above_the_share_a_start_stays_queued_with_the_reason_and_a_running_run_is_untouched (asserts the running run stays `running`; the guard acts only at claim), ::test_a_figure_older_than_twenty_minutes_opens_the_guard; FE/views/RunStatusBar.test.tsx (`token_limit`) | — |
| E9 | Read from the AWS metric every 5 min; metric and alarm exist; verif states runs a day per capability | needs staging | infra/tests/unit/test_monitoring.py::test_two_schedules_send_the_two_jobs (`rate(5 minutes)`), ::test_every_alarm_exists_with_its_kind_and_runbook; BE/ops/test_scheduled.py::test_the_token_job_writes_todays_weighted_tokens_and_overwrites_them_later | Runs a day per capability, from H6's measured weighted tokens |

#### P. Limits as settings

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| P1 | Each setting changes its limit; unset gives the old constant | partly | BE/api/test_limit_settings.py::test_each_setting_changes_its_limit (12 pool, width and join settings), ::test_each_model_call_setting_gives_its_tier_that_many_places (new), ::test_the_token_day_settings_set_the_share_of_the_cap_above_which_runs_wait (new), ::test_with_no_setting_each_limit_is_the_old_constant; BE/api/test_worker_settings.py::test_unset_settings_take_the_code_defaults; fetch cap: infra/tests/unit/test_ingest_worker.py::test_the_fetch_cap_is_set_per_environment_in_the_config | The worker cap and lease settings (`LEASE_SECONDS`, `HEARTBEAT_SECONDS`, `CLAIM_SCAN_SECONDS`, `CLAIM_STREAK_SECONDS`, `RUN_CEILING`, `DRAIN_SECONDS`, `STEP_END_WRITE_WAIT_SECONDS`) have tests for the default and for a bad value only; no test sets a valid value and reads the changed limit |
| P2 | Each production value in `infra/pa_config.json` cites its load step; fetch cap 20 | needs staging | Fetch cap: infra/tests/unit/test_ingest_worker.py::test_the_fetch_cap_is_set_per_environment_in_the_config | Production values come from H4 (load test) |

#### G. Alarms, metrics and tracing

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| G1 | A test alarm reached the owner from each environment; the address not in the repo | needs staging | infra/tests/unit/test_alerts.py::test_every_environment_reads_the_alert_address_from_parameter_store | The address stored by hand, then a test alarm in each environment |
| G2 | `cdk diff` lists every alarm in two kinds; staging notifies for two only; runbooks; each path tested by hand on staging; thresholds cite a measure or are provisional | needs staging | infra/tests/unit/test_monitoring.py::test_every_alarm_exists_with_its_kind_and_runbook, ::test_staging_alarms_do_not_email_and_production_alarms_do, ::test_a_failed_deploy_emails_from_every_environment, ::test_thresholds_come_from_config_and_are_marked_provisional; infra/tests/unit/test_alerts.py::test_staging_emails_only_the_dead_letter_alarm; `docs/runbooks/` ; thresholds provisional by the owner's ruling on item 14 (verif line 220) | A `cdk diff` of both environments on the final tree (the saved staging diffs are gitignored and older); each notification path set by hand on staging |
| G3 | Each EMF metric written with its value; no id as a dimension; dashboard with p95/p99 in the load test; verif maps each signal to the five on-call questions | partly | Values: BE/core/test_metrics.py (::test_a_queued_stub_run_publishes_every_run_metric, ::test_each_model_request_publishes_its_time_by_step_and_outcome, ::test_a_slot_publishes_its_wait_and_the_places_held_under_its_kind, ::test_a_walk_pool_publishes_each_walks_wait_and_the_walks_running, ::test_a_throttled_then_answered_model_call_publishes_its_calls_error_throttle_and_retry, ::test_the_token_guard_publishes_the_days_weighted_tokens_and_their_age), BE/core/test_openai_turns.py (`WeightedTokens`, `model.calls_at_cap`), BE/runtime/test_resume.py (`RunsResumed`). Dimensions: `core/metrics.py` takes only Provider, Step, Tier, Capability, Outcome; dashboard synth: infra/tests/unit/test_monitoring.py::test_one_dashboard_shows_the_aws_and_app_metrics_with_both_percentiles | (1) No test asserts that no metric line carries a user, task, run or worker id (the function signatures enforce it). (2) The signal map is in `docs/runbooks/README.md` (lines 102-126), not verif, and lacks 8 metrics: `provider.call_seconds`, `WeightedTokens`, `pool.wait_seconds`, `pool.held`, `RunsStarted`, `RunsRunning`, `RunsResumed`, `model.calls_at_cap`. (3) The dashboard in the load test needs staging |
| G4 | Budgets, anomaly detection, log retention in both environments | needs staging | infra/tests/unit/test_alerts.py::test_monthly_budget_alerts_at_50_80_and_100_percent (staging template; 1,500 USD in both environments by the owner's ruling, `infra/network_config.json`), ::test_cost_anomalies_are_sent_to_the_topic; infra/tests/unit/test_synth.py::test_every_log_group_the_stacks_make_has_a_retention_period | Deployed in both environments. Note: three CDK helper log groups have no retention (verif line 400) and no test reads production's budget |
| G5 | A run's log line carries run id, trace id, service, environment; start/end lines carry task, opaque user, capability, entry point; killed worker followed by logs alone (load test) | needs staging | BE/runtime/test_run_log_fields.py::test_a_runs_step_lines_carry_its_ids_and_a_line_after_it_carries_none, ::test_every_line_names_the_release_environment_and_service, ::test_the_lines_that_start_and_end_a_run_name_the_run_task_user_capability_and_entry_point; BE/core/test_otel.py::test_a_log_line_inside_a_span_carries_its_trace_id | The load-test case |
| G6 | One staging trace from start through worker, model call, fetch; model span carries text, tokens, model, user id; production tracing off | needs staging (production clause met as ruled) | BE/core/test_otel.py::test_a_queued_run_is_one_trace_whose_root_is_the_run_and_whose_children_are_its_steps, ::test_a_model_call_is_a_span_under_its_step_with_tokens_but_no_text_when_model_io_is_off (tokens, `gen_ai.request.model`), ::test_the_model_call_span_carries_the_callers_opaque_user_id (new), ::test_with_model_io_on_the_text_is_on_the_model_call_span_only. Production: the owner ruled tracing ON with prompt text (OD7, verif line 224); infra/tests/unit/test_service_wiring.py::test_each_environment_traces_through_a_cloudwatch_agent_beside_the_api_and_the_workers[staging, prod] now asserts `TRACE_MODEL_IO=1` in both; the old test that production has no tracing is gone | One real staging trace end to end. The fetch function writes no spans (only the trace id on its log lines). Production hand actions before its first deploy (Transaction Search, `aws/spans` retention and readers). ADR 0058 decision 4 still says production stays off |
| G7 | Parity record: each Langfuse feature with Omni's answer, gaps, measured monthly cost | partly | `research/G7-parity.md` (gitignored; features and gaps against the OTel traces as built) | Not committed in the task folder; compares with the traces, not Omni's answer per feature; monthly cost with prompt text not measured (needs staging traces) |
| G8 | `Team` and `Project` tags on every taggable resource | met | infra/tests/unit/test_synth.py::test_every_taggable_resource_carries_the_team_and_project_tags; `Team` = `methods-discovery` by the owner's ruling on item 7 (verif line 193; `infra/pa_config.json` lines 95, 202) | — |
| G9 | Three targets with the owner's numbers and an alarm each | not met | — | Later phase by design: after H3, the owner sets the numbers |

#### H. Load test

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| H0 | Each probe answer recorded before group A was built on it | met | verif P8 (line 63), P12, P20 (lines 67, 75) and the Phase 0 table | Note: P8 part D was shortened (the 3-hour mark not watched) |
| H1 | Stub waits its drawn time; fault switches; medians within 25% of real runs; stub run wrote nothing into a shared store | needs staging | BE/stubs/test_timing.py (12 tests, e.g. ::test_a_stub_call_waits_for_its_drawn_time_and_reports_the_profiles_tokens, the throttle, timeout and slow-factor tests); BE/stubs/test_load_backends.py::test_a_stub_run_stores_only_test_documents_and_records_profile_tokens | Profile medians vs real runs (placeholders until H6); the "no shared store" clause rests on the separate stack copy (OD17), shown at H3/H5 |
| H2 | Script ran from one named command as test users with the mix | needs staging | `scripts/load/`; BE/scripts/test_load_scripts.py | The H3 run |
| H3 | Every step and case ran in the OD17 environment; results rows; worker cap recorded | needs staging | — | The load test |
| H4 | 30-run step steady or ruled; sizing times | needs staging | — | The load test |
| H5 | Named removal script ran; no real row deleted | needs staging | `scripts/load/remove_copy.py`; BE/scripts/test_load_scripts.py::test_the_removal_runs_its_steps_in_order_with_names_from_the_prefix | Runs after H3 |
| H6 | Real runs recorded with weighted tokens, a forced resume each, reports read; unproven list | needs staging | — | Real runs on staging |

#### Interfaces (contract § Interfaces)

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| S1 | Each start route keeps its code and body; `started_at` set and claim time empty while queued; two starts give one run and one 409; no 409 `capacity`; migration pre-check on real data | needs staging | BE/api/test_release_before.py::test_each_start_route_answers_with_the_code_and_body_of_the_release_before (new; every start route's 2xx code and schema against the stored fixture BE/fixtures/release_before/start-routes-before.json); BE/api/test_run_queue.py::test_a_start_answers_with_the_queued_run_it_stored, ::test_a_second_start_for_a_task_is_refused_by_the_database; BE/api/test_two_api_processes.py::test_two_starts_for_one_task_on_two_processes_make_one_run; no `"capacity"` code left in `backend/src` or `frontend/openapi.json` (grep) | The migration's pre-check on staging and production data (P7) |
| S2 | Cancel: queued/paused end `aborted` at once; running at step end, join at once, reaches children; child id 404; no follow-on; second cancel 202; cancel plus deploy stop gives `aborted`; dead worker's cancelled run ended at next claim | met as ruled | Ruling A5 (verif item 16): a cancel abandons the plan only for a walk that can pause. BE/api/test_cancel_run.py::test_a_queued_run_is_cancelled_at_once_and_a_second_cancel_answers_the_same, ::test_a_paused_run_is_cancelled_at_once_as_a_check_in_abort_ends_it, ::test_a_running_run_cancelled_ends_aborted_at_its_step_end_and_its_children_get_the_flag, ::test_a_join_ends_at_once_when_its_run_is_cancelled, ::test_a_child_walks_id_is_not_a_run, ::test_a_cancelled_run_starts_no_follow_on_and_an_unattended_plan_stays, ::test_with_a_deploy_stop_and_a_cancel_both_set_the_run_ends_aborted, ::test_a_cancelled_run_whose_worker_died_is_ended_at_the_next_claim_not_run | Contract § S2 wording to change at review (A5) |
| S3 | 503 in the envelope, code `busy`, `Retry-After` | met | BE/api/test_busy.py::test_a_request_that_gets_no_database_connection_in_time_answers_busy, ::test_a_request_that_waits_too_long_for_a_tasks_lock_answers_busy | — |
| S4 | verif lists each J1 route; each answers 202 in every case, job stored first; failure as a frame; lost job marked failed and shown | partly | 202 and frames: BE/api/test_model_jobs.py (compile, review incl. new ::test_a_theory_review_that_fails_ends_with_its_code, option, upload, paper lookup, shortlist note: ::test_a_note_refresh_answers_202_before_the_model_and_its_frame_says_it_was_written, ::test_a_note_whose_call_fails_sends_the_failure_frame_and_stores_nothing); plan patch: BE/api/test_task_agent_scoping_options.py::test_a_patch_refused_after_its_design_sends_the_failure_frame_and_keeps_the_plan (new, `plan.patch_failed`); lost jobs: BE/api/test_lost_turn_sweep.py::test_the_sweep_fails_a_pending_turn_whose_process_lost_its_heartbeat (new), BE/api/test_model_jobs.py::test_the_sweep_ends_a_lost_theory_review_with_lost, ::test_the_sweep_fails_a_lost_shortlist_note and the earlier sweep tests; browser: FE/views/toc/TocResult.test.tsx "says the review did not finish when its end carries a failure code…", FE/api/mutations.test.ts "a shortlist note refresh ends with its own job's frame…". Plan patch 200 or 202: ruling A7 | (1) No test reads the stored job row while the model is held (job stored before the 202). (2) Not 202 in every case, with no ruling: the missing-paper route answers 201 (one feedback route for every kind; verif line ~390). The check-in route's 204 for non-free-text kinds is not this task's change: `dev`'s handler already returned 204, on the owner's task-045 plan-review ruling P16a (`docs/specs/system/web-api.md` about line 729); this task only declared it in the API description. A7 covers only the plan patch. (3) verif has no single list of the J1 routes (they are named across lines 25, 234, 390, 419) |
| S5 | User stream: active runs on connect, then changes, with capability; nothing of an unreadable task; 11th stream 429; the release before ignores unknown field and value | met | BE/api/test_streams.py::test_the_user_stream_sends_active_runs_on_connect_then_their_changes, ::test_the_user_stream_sends_nothing_of_a_task_the_user_may_not_read, ::test_the_eleventh_stream_of_a_user_on_one_process_gets_429; BE/api/test_release_before.py::test_frames_mapped_from_the_release_befores_events_satisfy_its_reader, ::test_new_fields_and_the_new_status_are_the_only_differences_an_old_reader_sees, ::test_a_new_frame_type_matches_no_frame_the_release_before_knows, ::test_the_mapper_sends_nothing_for_an_event_type_it_does_not_know | — |
| S6 | Two workers never share a run (100 tries); claim after a pause raises the fence not the crash count; lease expiry on the database clock; nothing updates the run row between claim and end | met as ruled | Ruling A4 (verif item 15): a waiting Theory of change check may be added to the payload. BE/runtime/test_worker.py::test_workers_claiming_at_once_never_pass_the_ceiling_or_share_a_run, ::test_claims_after_four_pauses_raise_the_fence_and_never_the_crash_count (renamed, now four pauses), ::test_lease_expiry_reads_the_database_clock_when_a_worker_clock_is_wrong; BE/api/test_run_queue.py::test_nothing_updates_a_run_row_between_its_claim_and_its_end (rewritten to A4: whole row equal except `run_state`, which changes only inside the walk's fenced transactions, and `queue_payload.pending_checks`) | Contract § S6 wording to change at review (A4) |
| S7 | No notice carries content; a late browser gets the lists so far; notices off still delivers within the slow timer | met | BE/api/test_streams.py::test_no_notice_carries_content, ::test_a_late_stream_gets_the_latest_tick_of_each_kind_and_the_lists_so_far, ::test_with_notices_off_a_stream_reads_on_its_short_timer, ::test_an_event_whose_notice_was_lost_arrives_within_the_slow_timer | — |
| S8 | An invalid setting stops the start and names it | met | BE/api/test_limit_settings.py::test_a_value_that_is_not_valid_stops_the_start_naming_the_setting, ::test_a_model_call_setting_below_its_widest_call_site_stops_the_start_naming_it; BE/api/test_worker_settings.py::test_a_bad_value_stops_the_start_and_names_the_setting | — |

#### I. The V2 stack

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| I1 | V2 deploy workflow off | not met | No record in verif | Later phase by design: a person runs plan § 11 |
| I2 | Each removal step run by a person, dated; leftovers match the closed list; v3 staging run after; daily cost before and after | not met | No record | Later phase by design (plan § 11) |
| I3 | QuickSight gone, network connections first; no QuickSight cost line | not met | No record | Later phase by design |
| I4 | Export bucket gone, reason recorded | not met | No record | Later phase by design |
| I5 | Public bucket gone | not met | No record | Later phase by design |
| I6 | Six V2 secrets deleted with a recovery window, after the owner confirms keys | not met | No record | Later phase by design |

#### J. Request paths

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| J1 | Each J1 route answers before its model call ends; result on the stream | partly | Held-model tests: turn, compile, option, upload (BE/api/test_model_jobs.py `_HeldAgent`, `_HeldDesign`, `_HeldToc`), plan patch (BE/api/test_task_agent_scoping_options.py `_HeldDesigns`), shortlist note (now a 202 job: BE/api/test_model_jobs.py::test_a_note_refresh_answers_202_before_the_model_and_its_frame_says_it_was_written), paper lookup (BE/api/test_feedback_missing_paper.py::test_a_report_answers_before_the_lookup_and_its_end_names_the_record) | The Theory of change review: BE/api/test_model_jobs.py::test_a_theory_review_answers_202_and_the_stream_shows_it_start_and_end uses a stub that answers at once, so it does not show the 202 comes before the model call ends |
| J2 | Both values and the Dockerfile line in verif | not met | Values are in `backend/Dockerfile` line 76 (`--timeout-keep-alive 125`, `--proxy-headers`) | Not written in verif |
| J3 | More chat streams than the old pool all progress | met | BE/api/test_chat_stream.py::test_more_chat_streams_than_the_shared_thread_pool_all_make_progress | — |

#### L. What the browser asks of the server

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| L1 | No timer sends while connected or hidden; ≤60 requests in 5 min per tab (L11 session) | needs staging | FE/store/timers.test.tsx "send no request while the task's stream is connected, and resume when it drops", "send no request from a hidden tab" | The L11 browser session |
| L2 | A stage frame refetches only its keys; opening fetches each query once | met | FE/store/useRunStream.test.tsx "a stage frame refreshes only what its stage changes, once per window", "opening a task reads each query once; a reconnect's backlog reads what it touched once" | — |
| L3 | 4xx not retried except 429; 503 with `Retry-After` at most twice; failing timed query slows | met | FE/api/readPolicy.test.ts "does not try a 4xx read again", "tries a 429 read again after its Retry-After", "tries a busy 503 read again after its Retry-After, at most twice", "slows a timed read while it fails" | — |
| L4 | Reconnect from the last event; a short connection keeps the wait | met | FE/api/sse.test.ts "after a read that throws, reconnects after its last event", "does not reset the wait for a connection that closes at once, and does for one that lived 30 s" | — |
| L5 | Staging: today's block recorded first; a blocked address gets a readable 429 with `Retry-After`; FE blocked state, backoff, blocked permission request as network failure | needs staging | FE/api/sse.test.ts "on a 429 is blocked…", "treats a blocked permission request, which the browser cannot read, as a network failure"; FE/ui/feedback/feedback.test.tsx; synth: infra/tests/unit/test_waf.py::test_a_rate_block_answers_429_in_the_error_envelope_readable_by_the_app | P11 (today's block, needs an AWS sign-in) and the deployed 429 |
| L6 | Permission answer cached 2 hours | met | BE/api/test_streams.py::test_every_answer_names_the_release (asserts `Access-Control-Max-Age` 7200) | — |
| L7 | Hidden idle tab closes its stream and reopens at its place | met | FE/store/useRunStream.test.tsx "closes the stream after 5 minutes with no run in progress, and reopens at its place" | — |
| L8 | JSON compressed, streams not | met | BE/api/test_streams.py::test_json_answers_are_compressed_and_streams_are_not | — |
| L9 | Design annex exists; each state has its FE test | met as ruled | `design-annex.md`. State 8's review sentence now built and tested (FE/views/toc/TocResult.test.tsx "says the review did not finish…"); the other state 8 sentences in FE/lib/errors.test.ts, FE/views/workspace/planStart.test.ts, CheckInCard.test.tsx, LonglistView.test.tsx; state 7 in TaskAgentPane.test.tsx, its Result-tab sentence removed by the owner's second-round ruling (verif line 198); state 15: nothing in the app, ruling A8 (item 22); states 1-6, 9-14, 16, 17 found in RunStatusBar, TaskAgentPane, RunTrace, reducer, taskStatus, feedback, AppShell tests | — |
| L10 | Heavy screens in own chunks; no `recharts`; production serves `woff2` | needs staging | Chunks: verif line 261 (laptop build); `recharts` absent from `frontend/package.json`; `woff2` sources in `frontend/src/index.css` | The five Averta files converted and uploaded at deploy (licence ruled, verif line 222); production serving them |
| L12 | Agent pane shows the conflict sentence | met | FE/views/workspace/TaskAgentPane.test.tsx "shows the conflict's own sentence…" | — |
| L13 | Unknown status shows as in progress; tab reloads on a newer release | met | FE/ui/brand/taskStatus.test.ts "shows as in progress, with the running tone"; FE/lib/release.test.ts "reloads the tab at a safe moment" | — |
| L11 | Recorded sessions and Lighthouse report in the task folder, counts per tab | needs staging | — | The staging browser sessions |

#### K. Small infrastructure items

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| K1 | Staging: the scheduled function ran once, result recorded | needs staging | infra/tests/unit/test_monitoring.py::test_two_schedules_send_the_two_jobs, ::test_scheduled_function_runs_the_backend_image_in_the_private_network | A run on staging |
| K2 | `cdk diff` shows the S3 gateway endpoint | met | `research/proofs/cdk-diff-staging-group1.txt` (gitignored); infra/tests/unit/test_synth.py::test_staging_uses_nat_without_interface_endpoints (one S3 gateway endpoint on the private route tables) | — |
| K3 | Engine pin matches live | met | infra/tests/unit/test_synth.py::test_aurora_engine_pin_matches_the_live_version (17.9; the live version is stated in a code comment) | — |

#### Nesta AWS rules

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| Nesta 1 | `cdk diff` empty after the last deploy; verif lists every hand action, the contract's named exceptions and nothing else | partly | Hand actions: verif lines 393-400, 224, 442 | Hand actions outside the contract's list (contract lines 741-744) with no ruling that adds them: reboot of staging's writer; retention of three CDK helper log groups; Transaction Search on staging kept by hand (verif line 442); production's Transaction Search, `aws/spans` retention and `aws xray update-trace-segment-destination` (follow the owner's tracing ruling, but the ruling does not name them as exceptions); the load copy's sign-in pool settings and document bucket policy ("not yet in `infra/`"). The empty `cdk diff` needs staging and production deploys |
| Nesta 2 | No new CDK context setting; no new cross-stack reference | met | `git diff origin/dev...HEAD -- infra/cdk.json` empty; no added `get_context`, `try_get_context`, `import_value`, `export_name` or `CfnOutput` in `infra/infra` or `infra/app.py` | — |

#### Soak and date (OD12)

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| Soak | Staging ran the new code with real users ≥48 h before production's first code deploy; not in the 48 h before 14 December or on the day; dates recorded | needs staging | — | No staging deploy yet |

#### Specs and ADR

| Box | Requirement in a few words | Status | Evidence (test or record) | What is missing |
|---|---|---|---|---|
| Specs | Each accepted spec item (SC1-SC10) applied with a line in `docs/specs/log.md`; none other | partly | `docs/specs/log.md` 2026-12-10 block covers SC1-SC10 and the owner's 11 December sentences (ruled: A14 for item 32, the six false sentences, verif line 205). Item 32 applied: `docs/specs/system/execution-orchestration.md` lines 302-304 | (1) The 429 `stream_limit` line (commit 738847bd) is logged as "(owner, 11 December)", but verif line 240 still says it was "left for the owner, not edited", and no ruling is recorded. (2) SC10's test bucket is not built (the log says so; Phase 14) |
| ADR | ADRs 0054-0058 Accepted with sign-off date; each names the ADR decisions it amends | partly | Line 3 of each: "Accepted — 2026-12-09 (owner, task 074 plan gate)". Named: 0025 d3-5, 0024 d6, 0039 d4, d5, d13, 0043, 0045 d1 (now in 0054), 0026 d3, 0038 d5, 0047, 0051 d10 | Not named in any of the five: ADR 0053 decision 1 and the retired § 6 of ADR 0001 (contract lines 677-681). Not recorded as an amendment: the owner's 11 December rulings that production also traces with prompt text and makes its Bedrock key from the role (ADR 0058 decision 4 still says production stays off) |


#### Open after the build phase

##### Needs staging (what will show it)

- **Load test (H3 and its cases):** Core 2; A4 (writer restart, 0 resumes); A5 (kill to claim
  under 2 min with 2+ workers, 4 with one); A12 (rolling deploy at the 20-run step ends 0
  runs); B7 (10 to 30 runs adds workers, then falls back); B8 (scale-down loses 0 runs); B10
  (peak connections under the safe count); D1, D2, D6 (memory above 1 GiB, 0 pool timeouts, 0
  allocation failures at 30 runs); G5 (the killed worker's runs followed through logs and
  metrics alone); H1 to H5; P2 (production values cite their load step).
- **Staging deploys and checks:** A12 (two deploys in a row), A13 (a full-stop deploy, every
  run resumed), A14 (the first deploy, full-stop with the announcement), A16 (a failing image
  rolls back on its own), A17 (an idle process stops inside 120 s, traces arrive), A18 (the
  way back rehearsed), D8 (a lock wait over 1 s in the database log), E4 (a real run and a
  second `bedrock_key.renewed` line), E7 (deployed identities, one day's split by identity),
  G1 (a test alarm reaches the owner), G2 (`cdk diff` of both environments; each alarm path set
  by hand), G4 (budgets, anomaly detection, retention deployed), G6 (one real trace from start
  to fetch; production's hand actions before tracing), K1 (the scheduled function ran once),
  S1 (the migration's pre-check on staging and production data), L5 (today's block recorded,
  then the deployed 429), L10 (the `woff2` files uploaded), Soak (48 hours with real users).
- **Real runs and browser sessions:** C7, L1, L11 (the recorded browser sessions); E9 and H6
  (weighted tokens per capability, a forced resume in each).

##### Later phase by design

- Core 8: the review stack (task-cycle phase C), with the Codex second-family review; Core 5:
  the review's confirmation of the deleted and weakened tests (fragment 04).
- E8: the owner asks AWS about production's token cap and function-copy limit.
- G9: the three targets and their alarms, after H3.
- I1 to I6: the V2 removal steps, each run and dated by a person (plan § 11).
- Specs: SC10's test bucket (Phase 14).
- The rubric and contract rewordings that rulings A2, A4, A5, A7 and A9 ask for "at the review".

##### Real gaps left (work possible now; the lead fixes or puts to the owner)

Records (add to `verification.md`):
1. **A9, the step list:** verif has no as-built list of every step with its cut points and
   tests. Close: paste fragment `02-step-list.md`.
2. **E6, the fan-out list:** verif has only prose. Close: paste fragment
   `03-fan-outs-and-routes.md` (a).
3. **S4 (c), the J1 route list:** no single list. Close: paste fragment 03 (b).
4. **J2:** the keep-alive (`--timeout-keep-alive 125`) and forwarded-headers
   (`--proxy-headers`) values and the Dockerfile line (`backend/Dockerfile:76`) are not in
   verif. Close: one line.
5. **Measured changes:** no section of its own. Close: one table (change, before, after, kept
   or reverted, "laptop" marked): indexes, user-stream index, limiter on and off, test lanes;
   and say which changes have no figure (`child_acquired_total` filter, walk-pool fairness,
   conflict tries 5 to 3, slow timer 15 s to 60 s).
6. **D9, query plans:** before-and-after plans are in verif for three indexes only. Close: copy
   the plans of every index this task adds (the set in revision `216c9b734c10`, and
   `ix_task_owner`) from the gitignored `research/proofs/P13-query-plans.md`, or measure them.
7. **Core 6:** empty verif sections "Diff summary" (fragment 07), "Simplification (build step
   5c)", "Intent & assumptions", "Public safety" (fragment 06); progress-log row 40 out of date.
8. **Core 7, `docs/deferred.md`:** four entries removed, none added. Candidates named in verif:
   the remaining `fenced_connect` sites off the retry loop; the walk pools' idle waiting threads
   (`shortcut:` comment); raw `event_log` reads in one-connection mode (`check/judge.py`
   `_walk_picks`, `check/selecting.py` `_link_candidates`);
   `token_day.weighted_tokens(prompt=, completion=)`; three CDK helper log groups with no
   retention; `deploy-failed` cannot see the certificate stack; the stream test once failing
   (verif line 379); the last streamed section text not shown live in one case (line 238); the
   load-sensitive timing tests and the two `pa_ops` tests; items 20 and 30 (offered to 075).
9. **G3 (b):** the signal-to-question map is in `docs/runbooks/README.md`, not verif, and lacks
   eight metrics (`provider.call_seconds`, `WeightedTokens`, `pool.wait_seconds`, `pool.held`,
   `RunsStarted`, `RunsRunning`, `RunsResumed`, `model.calls_at_cap`).
10. **G7:** the Langfuse-to-tracing parity record is gitignored and gives no per-feature answer
    for the replacement; the monthly cost needs staging traces. Close: commit the record.

Tests:
11. **D3:** no held-connection test for `screen_full` (the full-text screen,
    `backend/src/policy_atlas/evidence_search/assess/screen.py` about 1325-1347); BE
    `evidence_search/test_shared_steps_rerun.py::test_screen_holds_no_connection_during_its_calls`
    runs `screen_abstract` only. No test checks that the parametrised step lists name every
    registered step.
12. **D9:** no statement-count test for the evidence page and the findings page (only the task
    list has one).
13. **B6:** no test drives the share refresh loop (`runtime/process.py::_start_share_refresh`);
    as built a dead worker stops counting only when its heartbeat is older than the 60 s lease,
    so the bound after a death is the lease plus one refresh, not one refresh. Needs a test, and
    an owner ruling to reword B6 or a change.
14. **P1:** the worker and lease settings (`LEASE_SECONDS`, `HEARTBEAT_SECONDS`,
    `CLAIM_SCAN_SECONDS`, `CLAIM_STREAK_SECONDS`, `RUN_CEILING`, `DRAIN_SECONDS`,
    `STEP_END_WRITE_WAIT_SECONDS`) are tested for the default and a bad value only, not for a
    valid value changing the limit (`backend/tests/api/test_worker_settings.py`).
15. **G3 (a):** no test that no metric line carries a user, task, run or worker id as a
    dimension (the signatures in `core/metrics.py` enforce it).
16. **S4 (a):** no test reads the stored `model_job` row after the 202 and before the held model
    is released (job stored first).
17. **J1:** the Theory of change review's route test uses a stub that answers at once
    (`BE/api/test_model_jobs.py::test_a_theory_review_answers_202_and_the_stream_shows_it_start_and_end`),
    so it does not show the 202 comes before the model call ends. Close: a held review stub.

17b. **Core 5:** one deleted test has nothing checking the same fault now:
    `dev`'s `backend/tests/api/test_longlist_start.py::test_the_capacity_rule_counts_parentless_walks_only`
    (child walks never count against the run limit). The rule still lives in
    `runtime/worker.py:58` and `api/run_queue.py:236-240`; no test sets child walks against a
    run limit (fragment 04). Close: one test at the claim or the start.

17c. **J1 / S4 tests, from fragment 03:** no lost-job sweep test for the plan patch job (the
    sweep code covers it); no test of a check-in compile that fails because of the model (only
    the `lost` case).
17d. **B6 / E6, the floor table:** `WIDEST_CALL_SITE["frontier"] = 16` (`core/limits.py:42`)
    matches no frontier fan-out (each frontier step makes one call at a time); a floor set too
    high lets the shares of many processes add up past the limit. The floor test checks `>=`
    only, so it cannot see a floor that is too high. `verification.md` line 421 still says
    "embed 8" (it now follows the pool, 12 on `bedrock`). The model-call limiter is off in both
    environments until the load test sets `MODEL_CALLS_*` (by design).

Owner rulings needed:
18. **Core 3:** two public-interface additions without a ruling: the frames
    `shortlist.note_written` / `shortlist.note_failed`, and `code` and `message` on
    `toc.review_changed` (fragment 05).
19. **E5:** the lead put three owner-approved caps back (extract ICF, extract IOF, search
    generation; verif line 337) with no recorded owner ruling.
20. **S4 (b):** the missing-paper lookup route answers 201 (with a `job_id`), not 202; no
    ruling. (The check-in route's 204 for other kinds predates this task: owner ruling P16a
    of task 045.)
21. **Nesta 1:** hand actions outside the contract's named list with no ruling: the staging
    writer's reboot, retention of three CDK helper log groups, Transaction Search on staging,
    production's Transaction Search, `aws/spans` retention and trace destination, the load
    copy's sign-in pool settings and document bucket policy.
22. **Specs:** `docs/specs/log.md` records the 429 `stream_limit` line as "(owner, 11
    December)", but verif line 240 says it was left for the owner, not edited (commit
    738847bd). Record the ruling or revert.
23. **ADR:** none of ADRs 0054 to 0058 names ADR 0053 decision 1 or ADR 0001's retired § 6
    (contract lines 677-681); ADR 0058 decision 4 still says production tracing stays off, and
    the production key-from-role ruling is not recorded as an amendment.

#### Boxes re-opened and carried over

- **Re-opened** (the first pass's partly or not met, a test file touched since 6e1bdac4, or a
  spot check of a box it marked met): Core 1, 2, 3, 5, 6, 7, 8; A1, A2, A3, A6, A7, A8, A9,
  A10, A11, A12, A15, A18; B3, B5, B6, B7, B9; C1, C2, C4, C5; D3, D4, D5, D7, D9, D10, D11,
  Measured changes; E1, E2, E4, E5, E6, E7, E8, E9; P1, P2; G2, G3, G4, G6, G7, G9; H1; S1, S2,
  S4, S5, S6; I1 to I6; J1, J2; L2, L5, L7, L9, L13; Nesta 1; Soak; Specs; ADR. Spot checks of
  boxes met in the first pass: A6, A7, B1, B3, B5, D4, E3, E10, G5, G8, H0, S3, S7, S8, J3, L1,
  L3, L4, L6, L8, L10, L12, K2, K3, Nesta 2 (25 of 38).
- **Carried over** (status unchanged, cited test names confirmed to exist by grep): Core 4; A4,
  A5, A13, A14, A16, A17; B2, B4, B8, B10; C3, C6, C7; D1, D2, D6, D8; G1; H2 to H6; L11; K1.

## Steps and their cut points (rubric A9)

Worktree `policy_atlas-074`, branch `task/074-scaling-robustness`, HEAD `43a0758d`. Base for "what
this task changed": `origin/dev` `b2a24007`, which is also the merge base (dev is fully merged
in). The first pass of this list was on `6e1bdac4` (`research/rubric-evidence.md` § 2); this pass
re-reads every rerun test file as it is at HEAD. Read-only: nothing was run but
`pytest --collect-only` (which lists tests without running them). Every collection used here is
saved under `raw/` (`collect-<file>.txt` for all cases, `collect-slow-<file>.txt` for the slow
ones).

#### How a cut test works, in plain words

A **step** is one unit of work in a run (for example "screen the abstracts" or "write the
report"). A **cut** imitates a worker process killed in the middle of a step: the test makes one
named function raise `Cut`, an exception of the `BaseException` kind, so no ordinary error
handler in the product catches it, just as nothing catches a killed process.

The helper is `backend/tests/runtime/step_checks.py`:

- `cut_at(owner, name, after=n)` lets the first `n` calls of `owner.name` through and makes every
  later call raise `Cut` (the cut is "sticky", so the step's other threads stop too).
- `run_slot(...)` runs one step the way the runner does. Before it runs, it closes any attempt a
  cut left open (marks it `cut`), so the step runs again in the same place, as a resumed run would.
- `task_rows(engine, task_id)` counts everything the task owns: every table with a `task_id`
  column (except the attempt rows, the raw event log and the live ticks), the task's documents,
  their chunks and embeddings, and the task's events by type (except the attempts' own
  start/end events, which a rerun writes again by design).
- `slow_but(cases, *fast)` marks every case of a parameter list `slow` except the named ones.

Each cut test runs the step twice on two fresh tasks: once never cut (the "clean run"), and once
cut and then run again. It then compares the two.

**"In calls"** means the cut fires inside the first model call, before anything is saved.
**"Before the end"** means the cut fires as the step's last transaction (the step end) is
stored, so everything the step saves item by item is already saved. **"After item 1"** means the
cut fires at the second item save, so exactly one item is saved and the rest are not. This last
point is the one that proves a step does not redo or lose saved work.

**The fast lane and the slow lane.** `make test-fast` runs `pytest -m "not slow"`;
`make test` (inside `make verify`, which CI runs) runs everything. A case marked `slow` runs
only in the full gate.

##### The assertion letters

| Letter | Meaning | How the tests check it |
|---|---|---|
| **D** | No duplicate row | `task_rows` of the cut-and-rerun task equals the clean task's |
| **L** | No lost row | the same comparison |
| **M** | No second model call for a saved item | the stub model's call count on the rerun equals the clean run's count minus the saved items (exact), or the total equals the clean count (or twice it for a step that writes only at its end) |
| **F** | No second fetch or search | the search stub's call count, the queue's message count, or the seminal-works lookup count |

D and L come from one comparison of counts, so a lost row and a duplicate row in the same table
would cancel out. "n/a" means the step makes no such call.

##### File short names

| Short name | File |
|---|---|
| ES1 | `backend/tests/evidence_search/test_shared_steps_rerun.py` |
| ES2 | `backend/tests/evidence_search/test_report_steps_rerun.py` |
| OS1 | `backend/tests/options_scoping/test_longlist_steps_rerun.py` |
| OS2 | `backend/tests/options_scoping/test_baseline_steps_rerun.py` |
| OS3 | `backend/tests/options_scoping/test_assessment_steps_rerun.py` |
| TOC | `backend/tests/theory_of_change/test_steps_rerun.py` |
| PAR | `backend/tests/runtime/test_resume_parity.py` |
| DRAIN | `backend/tests/runtime/test_deploy_drain.py` |
| JOINS | `backend/tests/runtime/test_child_joins.py` |
| RES | `backend/tests/runtime/test_resume.py` |
| FRAME | `backend/tests/runtime/test_step_frame.py` |

Matrix test names used below:

- OS1 `…in_calls[step]` = `test_a_longlist_step_cut_in_its_calls_runs_again_to_the_rows_of_a_run_never_cut[step]`; `…before_end[step]` = `test_a_longlist_step_cut_before_its_end_runs_again_to_the_rows_of_a_run_never_cut[step]`.
- OS2 the same with `test_a_baseline_step_…`; plus `…after_item_1[step]` = `test_a_baseline_step_cut_after_its_first_item_was_saved_asks_only_for_the_others_again[step]`.
- OS3 the same with `test_an_assessment_step_…`.
- TOC `matrix[id]` = `test_a_step_cut_and_run_again_matches_a_step_never_cut[id]`. **The ids do not say the cut point**; from the `_CUTS` list (TOC lines 438-457): `-0` is "during the step's model call", `-1` is "before the end" (for `toc_report`: `-0` during the verdict call, `-1` during the report call, `-2` before the end); an id ending in `-` (`toc_search_new-`, `toc_judge-`, `toc_figures-`) is the only cut of that step in the matrix, "before the end".

The step registry (`backend/src/policy_atlas/runtime/harness.py`, `build_graph` about line 860,
`_SCOPING_STEPS` line 582, `_TOC_STEPS` line 656) has 45 nodes: 11 Evidence search nodes (the
`screen` node serves the two components `screen_abstract` and `screen_full`), 23 Options scoping
steps and 11 Theory of change steps. Every one is in the table below, plus the helper
`screen_in`, the landed-document reader, the *add* verb's status call and the three kinds of
fan-out (a parent run starting child runs and waiting for them, the "join").

#### The table

"Lane" gives each listed case as fast (F) or slow (S).

##### Evidence search steps (also used by the other capabilities)

| Step | How it writes | Cut points tested now | Asserts | Lane | Tests |
|---|---|---|---|---|---|
| `acquire` | One short item write (rows and events); then embeddings on their own connection | after the search (nothing saved); after the write; inside the embedding | D, L, M exact (query-writing calls), F exact (search calls once when saved, twice when not); embedding calls not counted | F, S, S | ES1::test_acquire_cut_and_run_again_matches_a_run_never_cut[after_search], [after_write], [in_embedding]; also RES::test_a_run_killed_inside_a_step_goes_on_from_that_step_and_says_so[acquire] (F; D, L, statuses) |
| `acquire` twice at once | as above, under a per-task lock | two walks search, then both write | 3 distinct document links only (no row, chunk or embedding counts) | F | ES1::test_two_acquires_on_one_task_store_each_document_once |
| `screen_abstract` | Item by item (one verdict per document), skip if saved; re-screen generation pinned | after document 1 | D, L, M exact (the saved document is not asked again; every other one as often as in the clean run) | F | ES1::test_screen_cut_after_a_documents_verdict_matches_a_run_never_cut; ES1::test_a_rescreen_run_again_after_a_cut_finishes_its_own_generation (F; generation counts only); RES `[screen]` (F) |
| `screen_full` | Same code, stage 2 | after document 1; before the end | D, L, M exact (rerun = clean − 1; before the end: no call at all) | S, S | ES1::test_full_text_screen_cut_after_a_documents_verdict_matches_a_run_never_cut; ES1::test_full_text_screen_cut_before_its_end_asks_for_nothing_again |
| `screen_in` (helper) | On the caller's connection (the Theory of change steps' transaction) | after document 1 | nothing written at all after the cut; D, L after a rerun; a third run changes nothing. No model call (n/a) | S | ES1::test_screen_in_cut_after_its_first_document_writes_nothing_and_runs_again_whole |
| `classify` | Item by item, skip if saved | after document 1 | D, L, M (the saved document asked exactly once; the others are not compared with the clean run) | F | ES1::test_classify_cut_after_a_saved_document_matches_a_run_never_cut |
| `appraise` | One item write (no model call) | in its write; before the end | D, L (M n/a) | S, S | ES1::test_appraise_cut_and_run_again_matches_a_run_never_cut[in_its_write], [before_the_end]; frame tests in FRAME use it only to count slots |
| `ingest_full_text` | Queue claim first; then each document landed by the fetch worker; earlier try's rows adopted | after the claim; after document 1 landed | D, L, F (one queue message per document, as in the clean run); M n/a | F, S | ES1::test_ingest_cut_and_run_again_sends_no_second_message[after_the_claim], [after_the_first_document] |
| `characterise` | At its end | in a call; in the end write | D, L. No call count | F, F | ES2::test_characterise_cut_and_run_again_matches_a_run_never_cut[in_a_call], [in_the_end_write] |
| `select` | At its end | in a call; in the end write | D, L. No call count | S, S | ES2::test_select_cut_and_run_again_matches_a_run_never_cut[in_a_call], [in_the_end_write] |
| `extract` | Item by item (each document's record, reused by its memo key); roll-up at the end | after document 1; before the roll-up | D, L, M exact per document for the extraction calls; the finding vetter and relevance annotator calls are not counted | S, S | ES1::test_extract_cut_and_run_again_matches_a_run_never_cut[after_first_document], [before_the_roll_up] |
| `group` | At its end | in a call; in the end write | D, L. No call count | S, S | ES2::test_group_cut_and_run_again_matches_a_run_never_cut[in_a_call], [in_the_end_write] |
| `synthesise` | The whole report is one item write; the section summaries at the end | in a section (nothing saved); in the summaries; in the end write | D, L (live report frames left out of the comparison), exactly one report, summaries equal; M: no section rewritten when the report was saved, every section once when not, summaries redone | S, F, S | ES2::test_synthesise_cut_and_run_again_matches_a_run_never_cut[in_a_section], [in_the_summaries], [in_the_end_write] |

##### Options scoping steps

| Step | How it writes | Cut points tested now | Asserts | Lane | Tests |
|---|---|---|---|---|---|
| `extract_interventions` | Same code as `extract` | after document 1; before the roll-up; before the end | D, L, M exact (rerun = clean − saved documents) | S, S, S | OS1::test_the_intervention_profile_cut_and_run_again_matches_a_run_never_cut[after_first_document], [before_the_roll_up], [before_the_end] |
| `inherit` | One item write (links to the documents of a linked Evidence search); no model call | in its write; before the end | D, L (M n/a) | S, S | OS1::test_inherit_cut_and_run_again_matches_a_run_never_cut[in_its_write], [before_the_end] |
| `suggest` | The user's own options as an item before the call; suggestions at the end | in calls (= after item 1: own options saved); before the end | in calls: D, L (no count); before the end: D, L, M (2× clean, nothing saved before the end) | F, F | OS1 `…in_calls[suggest]`, `…before_end[suggest]`; OS1::test_suggest_keeps_the_user_s_own_options_when_its_call_is_cut (F; own options kept) |
| `longlist` | One item write before its end, skip if saved | in calls; before the end | in calls: D, L; before the end: D, L, M exact (no second call) | S, F | OS1 `…in_calls[longlist]`, `…before_end[longlist]` |
| `longlist_status` | **One** item write for every option at once (corrects the first pass, which said "per option") | in calls; before the end | as `longlist` | S, S | OS1 `…[longlist_status]` both |
| `option_profile` | At its end | in calls; before the end | in calls: D, L; before the end: D, L, M (2×) | S, S | OS1 `…[option_profile]` both |
| `constrain` | **One** item write before its end (corrects the first pass) | in calls; before the end | as `longlist` | S, S | OS1 `…[constrain]` both |
| `theme` | At its end | in calls; before the end | as `option_profile` | S, S | OS1 `…[theme]` both |
| `shortlist` | Two item writes: clear lost picks; then the picks | in calls; after item 1 (lost picks cleared, picks not saved); before the end | D, L everywhere; M exact after item 1 and before the end | S, S, S | OS1 `…[shortlist]` both; OS1::test_shortlist_cut_after_its_lost_picks_were_cleared_runs_again_to_the_rows_of_a_run_never_cut |
| *add* verb's status call (`_mark_added_status`, runs beside a walk, not a step) | Call with no transaction open, then one write | in the call; before the write | D, L, M exact (one call) | S, S | OS1::test_an_added_option_s_status_cut_and_run_again_matches_one_never_cut[in_the_call], [before_the_write] |
| `first_read` | Item by item (one read per document), skip if saved | in calls; after item 1; before the end | in calls: D, L; after item 1: D, L, M exact (clean − 1); before the end: D, L, M exact | S, S, F | OS2 `…in_calls[first_read]`, `…after_item_1[first_read]`, `…before_end[first_read]` |
| landed-document reader (started by `ingest_full_text`) | Same item saves as `first_read` | after its read 1 | D, L, M exact (the `first_read` step then asks clean − 1) | S | OS2::test_a_landed_reader_cut_after_its_first_read_leaves_the_step_only_the_others |
| `baseline_search_plan` | At its end, skip if saved | in calls; before the end | in calls: D, L; before the end: D, L, M (2×) | F, F | OS2 `…[baseline_search_plan]` both |
| `measures_ledger` | Item by item (each part); the merged measures as one more item | in calls; after item 1 (part 1); before the end | D, L; M exact after item 1 and before the end. Not cut between the last part and the merge call | S, S, S | OS2 `…[measures_ledger]` all three |
| `baseline_analysts` | Item by item (each paper) | in calls; after item 1; before the end | as `measures_ledger` | S, S, S | OS2 `…[baseline_analysts]` all three |
| `baseline_write` | At its end (report held in memory) | in calls; before the end | in calls: D, L; before the end: D, L, M (2×) | S, S | OS2 `…[baseline_write]` both |
| `assess_options` | No model call; its read and end write | in its read; before the end | D, L (M n/a) | S, S | OS3::test_assess_options_cut_and_run_again_matches_a_run_never_cut[in_its_read], [before_the_end] |
| `scoping_report` | At its end | in calls; before the end | in calls: D, L; before the end: D, L, M (2×) | S, S | OS3 `…[scoping_report]` both |
| `option_search_plan` | State move at its start; at its end | in calls; before the end | as `scoping_report` | F, F | OS3 `…[option_search_plan]` both |
| `option_screen` | At its end | in calls; before the end | as `scoping_report` | S, S | OS3 `…[option_screen]` both |
| `scheme_ledger` | State move at its start; at its end | in calls; before the end | as `scoping_report` | S, S | OS3 `…[scheme_ledger]` both |
| `option_map` | At its end | in calls; before the end | as `scoping_report` | S, S | OS3 `…[option_map]` both |
| `option_analysts` | Item by item (each paper) | in calls; after item 1; before the end | in calls: D, L; after item 1: D, L, M exact (clean − 1); before the end: D, L, M exact | S, S, F | OS3 `…[option_analysts]` both; OS3::test_option_analysts_cut_after_its_first_paper_was_saved_asks_only_for_the_others_again |
| `option_claims` | At its end | in calls; before the end | as `scoping_report` | S, S | OS3 `…[option_claims]` both |
| `page_write` | State move at its start; at its end | in calls; before the end | as `scoping_report` | S, S | OS3 `…[page_write]` both |
| `option_preferences` | At its end | in calls; before the end | as `scoping_report` | S, S | OS3 `…[option_preferences]` both |

##### Theory of change steps

Every TOC matrix case now asserts M exactly, call name by call name (commit `0dd25973`): a cut in
a call expects the clean run's calls again; a cut before the end expects none for the steps
that save everything before their end and the clean calls for the others. Live report frames are
left out of the row comparison.

| Step | How it writes | Cut points tested now | Asserts | Lane | Tests |
|---|---|---|---|---|---|
| `toc_draft` | At its end | during the call; before the end | D, L, M exact | F, F | TOC matrix[toc_draft-0], [toc_draft-1] |
| `toc_select` | Seminal-works acquire as an item; Crossref abstracts as an item (live mode only); picks and screen rows as an item before the end | during a pick; after the seminal works stored; before the end | D, L, M exact; the seminal case also F (no second lookup) and picks made once. Not cut after the Crossref abstracts (live only; stated in verification.md line 416) | S, S, S | TOC matrix[toc_select-0], [toc_select-1]; TOC::test_select_cut_after_the_seminal_works_were_stored_does_not_look_them_up_again |
| `toc_search_new` | As `toc_select`, without the seminal lookup | before the end only | D, L, M exact (no call again) | S | TOC matrix[toc_search_new-] |
| `toc_discover` | One item before its end | during a call; before the end | D, L, M exact | S, S | TOC matrix[toc_discover-0], [toc_discover-1] |
| `toc_merge` | One item before its end | during the call; before the end | D, L, M exact | S, S | TOC matrix[toc_merge-0], [toc_merge-1]; TOC::test_a_step_failing_after_its_call_leaves_no_partial_work (F; a caught failure, not a cut) |
| `toc_judge` | Each link as an item; one change event and the programme judgements at the end | after link 1; before the end | D, L, no link judged twice, one change event, M exact (clean − links saved) | F, S | TOC::test_judge_cut_after_a_link_was_saved_judges_only_the_others_again; TOC matrix[toc_judge-] |
| `toc_search_again` | The select half's picks first; then links as items | after its picks; after link 1 | D, L, no link judged twice, M exact (picks once; judge calls clean − saved) | S, S | TOC::test_search_again_cut_after_its_picks_were_saved_does_not_pick_again; TOC::test_search_again_cut_after_a_link_was_saved_judges_only_the_others_again |
| `toc_figures` | Each judgement's figures and stamp as an item | after judgement 1; before the end | D, L, M exact (one call per on-topic judgement in the clean run; rerun clean − 1), every judgement stamped, `already_done == 1` | S, S | TOC::test_figures_cut_after_a_judgement_was_saved_asks_only_for_the_others_again; TOC matrix[toc_figures-] |
| `toc_choose` | One item before its end | during the call; before the end | D, L, M exact | S, S | TOC matrix[toc_choose-0], [toc_choose-1] |
| `toc_summarise` | At its end | during the call; before the end | D, L, M exact | S, S | TOC matrix[toc_summarise-0], [toc_summarise-1] |
| `toc_report` | Report in the end write | during the verdict call; during the report call; before the end | D, L, M exact | S, S, S | TOC matrix[toc_report-0], [toc_report-1], [toc_report-2] |

##### Runner stages: fan-outs and joins

| Stage | How it writes | Cut points tested now | Asserts | Lane | Tests |
|---|---|---|---|---|---|
| Option searches (longlist starts one child search per option, then waits) | The fan-out record and all child rows commit before any child starts | fan-out before the first child starts; parent taken over with one child finished, one mid-step, one not opened; a worker whose lease was taken; worker told to stop while a child runs; stop while the parent waits in its join; a running child of a taken-over run | children start under their own ids, none twice; finished children kept; the cut child attempt marked `cut`; refused write leaves child rows as they were (`FenceLost`); D, L and walk statuses equal a run never stopped | all F | JOINS::test_the_fan_out_record_and_the_child_rows_commit_before_any_child_starts, ::test_a_parent_taken_over_keeps_finished_children_and_restarts_the_others, ::test_a_worker_whose_lease_was_taken_writes_no_child; RES::test_a_resumed_parent_takes_its_children_again_under_their_own_ids; DRAIN::test_a_run_whose_worker_is_told_to_stop_goes_back_whole_and_ends_as_one_never_stopped[longlist-True], ::test_a_stop_while_a_walk_waits_in_its_join_hands_the_run_back_before_the_children_end, ::test_a_running_child_walk_whose_run_was_taken_over_is_refused_its_next_write; PAR `[longlist]` (S) |
| Option assessments (an assessment run starts one walk per option, then waits) | As above | before the fan-out; in the join; every step boundary of the chain | D, L (that each walk started once is shown only through equal row counts, not counted directly) | S, S, S | OS3::test_the_option_walks_fan_out_cut_and_run_again_starts_each_walk_once[before_the_fan_out], [in_the_join]; PAR `[assessment]`. **Still no fast-lane cut case** |
| Theory of change item searches (three fan-outs: before `toc_select`, `toc_search_new`, `toc_search_again`) | As above | every step boundary of the chain, children included | D, L, walk statuses, stored state equals in-memory state | S | PAR `[theory_of_change]`; JOINS::test_a_child_that_waited_past_its_deadline_in_the_pool_then_ran_inside_it_is_not_failed[toc_item_searches] (F; timing only, not a cut) |

##### Cuts across whole chains (every step boundary)

PAR::test_a_run_taken_over_at_any_step_boundary_ends_as_one_never_stopped[evidence_search],
[baseline], [longlist], [assessment], [theory_of_change] (all S): worker A is killed just after
each step's end commits; worker B takes the run over. Asserts D, L, every walk's status, and that
the state rebuilt from the database equals the state held in memory. Never M or F. The baseline
chain keeps every boundary of its own walk and only the first and last of the follow-on walks
(those are covered by their own chains). Fast form:
PAR::test_a_run_taken_over_at_a_middle_step_boundary_ends_as_one_never_stopped (one Evidence
search, one take-over).

Other stops (all F): DRAIN::…goes_back_whole…[evidence_search-False] (stop at the first step
boundary; D, L, statuses, no cut attempt, no crash counted);
DRAIN::test_a_run_given_up_in_its_step_at_a_stop_is_taken_over_from_that_step_and_no_crash_counts[1], [4]
(given up inside `screen`; asserts end status, one `cut` attempt per stop, crash count 0 and a
`run.resumed` event; **no row comparison**);
RES::…killed_inside_a_step…[acquire], [screen] (D, L, statuses, one `cut` attempt, one
`stage.restarted` and one `run.resumed` frame, no attempt left running, no stage left "started").
Step-frame cuts in FRAME (all F; frame level, on `appraise`):
::test_a_cut_step_leaves_whole_items_and_nothing_that_reads_as_finished,
::test_a_death_before_the_attempt_row_and_after_the_step_end_give_the_right_slot,
::test_a_failed_try_is_counted_so_a_resumed_walk_does_not_try_again_past_the_cap,
::test_a_cut_attempt_is_closed_with_its_event_and_counts_toward_no_retry.

#### Findings

##### Steps still with no cut test of their own

**None among the 45 registered steps.** Since the first pass, own cut tests were added for
`screen_full`, `screen_in`, `appraise`, `extract_interventions`, `inherit`, the landed-document
reader, `assess_options`, the *add* verb's status call and the option-assessment fan-out. What
remains:

- **The Theory of change item-search fan-outs** have no cut test of their own; they are cut only
  by the slow whole-chain test PAR `[theory_of_change]` (after each step end). The one JOINS test
  that uses that stage checks a time-out rule, not a cut.
- **The option-assessment fan-out** has its own cut tests now, but all are slow; no fast-lane case
  cuts it.

##### Steps never cut after item 1 of n

Closed since the first pass: `first_read`, `measures_ledger`, `baseline_analysts`,
`option_analysts`, `shortlist`, the landed-document reader, `screen_full`,
`extract_interventions`, `toc_judge`, `toc_search_again`, `toc_figures`. The first pass also
listed `longlist_status` and `constrain`; that was wrong: each writes all its work in **one**
item, so "after item 1" equals "before the end", which is tested.

Still not cut at an item boundary:

- `toc_select` after the Crossref abstracts are saved (live mode only; the stub never saves
  them). Stated as not tested in verification.md line 416.
- `toc_search_new`: tested only before the end (no cut during a pick, no cut between its abstracts
  item and its picks item).
- `measures_ledger`: no cut between the last saved part and the merge call (the merge's result is
  the step's last item).
- `screen_in` is cut after document 1, but it writes on the caller's transaction, so the test
  shows "nothing written", not "one item kept".

##### Weak or missing assertions

| Where | What is weak or missing |
|---|---|
| OS1, OS2, OS3 "in calls" matrices (23 steps), ES2 `characterise`, `select`, `group` | No call count at all (M missing). For a cut before anything is saved, M would be "the clean run's calls once more"; nothing checks that. |
| `extract`, `extract_interventions` | M counts only the extraction calls; the finding vetter and relevance annotator calls are not counted. |
| `classify` | M checks only that the saved document is asked once; the other documents' counts are not compared with the clean run. |
| `acquire` | Embedding calls are not counted after the write or inside the embedding. |
| `ES1::test_two_acquires_on_one_task_store_each_document_once` | Checks 3 distinct document links only; not documents, chunks, embeddings or `source.acquired` events. |
| Option-assessment fan-out cut | "Starts each walk once" (its name) is shown only by equal row counts; child starts are not counted. |
| PAR, DRAIN, RES (whole-chain take-overs, stops, resumes) | D, L and statuses only; never M or F. So "no second search" (F) is not checked where `ingest_full_text` or `acquire` runs inside a chain. |
| DRAIN `…given_up_in_its_step…[1]`, `[4]` | No row comparison at all. |
| Every D, L check | Counts per table, so a lost row and a duplicate row in the same table cancel out. |
| ES2 `synthesise`, every TOC matrix case | Live report frames (`event:artefact.*`) are left out of the row comparison by design (a cut attempt keeps its own frames); a duplicated frame would not be caught. |
| TOC matrix ids | `-0`, `-1`, `-2` do not name the cut point; a reader must look up `_CUTS` (TOC lines 438-457). |

Fixed since the first pass: M is exact (not "under twice the clean run") for `screen_abstract`,
`extract`, `toc_judge`, `toc_search_again`, `toc_figures`, and is now asserted on every TOC
matrix case.

##### Cases per file (from `--collect-only`)

"Cut cases" counts every case that cuts, stops or kills a step and then checks the rerun (for
ES1 the concurrent-acquire race is counted separately). First-pass figures (from reading, on
`6e1bdac4`) in brackets.

| File | Total | Slow | Fast | Cut cases | Raw file |
|---|---:|---:|---:|---:|---|
| ES1 | 24 (19) | 10 (5) | 14 | 15 + 1 race (10 + 1) | `raw/collect-evidence_search_test_shared_steps_rerun.txt` |
| ES2 | 18 (18) | 6 (6) | 12 | 9 (9) | `raw/collect-evidence_search_test_report_steps_rerun.txt` |
| OS1 | 38 (30) | 19 (11) | 19 | 23 (15) | `raw/collect-options_scoping_test_longlist_steps_rerun.txt` |
| OS2 | 21 (17) | 11 (7) | 10 | 14 (10) | `raw/collect-options_scoping_test_baseline_steps_rerun.txt` |
| OS3 | 33 (28) | 20 (15) | 13 | 23 (18) | `raw/collect-options_scoping_test_assessment_steps_rerun.txt` |
| TOC | 38 (38) | 20 (20) | 18 | 23 (23) | `raw/collect-theory_of_change_test_steps_rerun.txt` |
| PAR | 6 (6) | 5 (5) | 1 | 6 (6) | `raw/collect-runtime_test_resume_parity.txt` |
| DRAIN | 7 (5) | 0 (0) | 7 | 6 (4) | `raw/collect-runtime_test_deploy_drain.txt` |
| JOINS | 5 (5) | 0 (0) | 5 | 2 (2) | `raw/collect-runtime_test_child_joins.txt` |
| RES | 4 (4) | 0 (0) | 4 | 3 (3) | `raw/collect-runtime_test_resume.txt` |
| FRAME | 11 (11) | 0 (0) | 11 | 4, frame level (4) | `raw/collect-runtime_test_step_frame.txt` |
| **All** | **205** | **91** | **114** | **128** | |

The growth in ES1, OS1, OS2 and OS3 is 5 + 8 + 4 + 5 = **22 new cut cases, all slow**, matching
verification.md ("22 new cut-and-run-again cases, all in the slow lane"). Slow ids per file are in
`raw/collect-slow-<file>.txt`.

**The fast lane still holds one cut case of each kind of write** (the rule written in
`slow_but`'s docstring): a step that writes only at its end (`acquire[after_search]`,
`characterise`, `suggest`, `baseline_search_plan`, `option_search_plan`, `toc_draft`), a step that
saves each item before its end, cut after item 1 (`screen_abstract`, `classify`, `toc_judge`), a
cut before the end with items saved (`longlist`, `first_read`, `option_analysts`), a report saved
before its summaries (`synthesise[in_the_summaries]`) and the queue claim
(`ingest[after_the_claim]`). Every cut at the first saved item of `first_read`,
`measures_ledger`, `baseline_analysts`, `option_analysts`, `shortlist`, `screen_full`, `extract`,
`extract_interventions`, `toc_search_again` and `toc_figures` is slow.

## Fan-outs and the routes that used to wait on a model (rubric E6, J1; contract S4)

Read on worktree `policy_atlas-074`, branch `task/074-scaling-robustness`, HEAD 43a0758d. Read only: no test was run.
Paths in tables are under `backend/src/policy_atlas/` (source) or `backend/tests/` (tests, written `BE/…`).
The grep outputs this note relies on are in `raw/03-*.txt`.

Words used:
- **Fan-out**: one step sending several model calls at once from a thread pool.
- **Tier**: the model size a step uses (`fast`, `standard`, `frontier`), from the route file `model_routes.toml`, plus `embed` for embeddings.
- **Limiter**: `FairLimiter` (`core/limits.py:117`), a count of free places shared fairly between tasks. There is one per tier for model calls (the "model-call limiter"). Process "slots" (`limits.slots`, `core/limits.py:376`) and the walk pools use the same class.
- **Seam**: the shared code point every model call goes through, where the limiter is applied.

#### (a) Fan-outs (rubric E6)

##### The model-call limiter, and whether it is on

- **Seams** (`raw/03-jobs-seams-floor.txt`):
  - `traced_attempts` → `model_place(step)` (`core/tracing.py:850`). This covers every non-streamed step call.
  - `with_model_place` (`core/tracing.py:205-217`) for streamed calls. Users: chat (`runtime/chat_backend_openai.py:305`), Task Agent (`runtime/task_agent.py:318`), Theory of change (`theory_of_change/backend.py:732, 743`) and synthesis (`evidence_search/synthesis/synthesis_backend.py:1547, 1556, 1822, 1831, 1968, 1977, 2190, 2199`).
  - A fallback on every `responses.create` (`core/openai_client.py:202`, `model_place_for_model`).
  - The two embedding requests (`core/embeddings.py:310` OpenAI and `:407` Bedrock, tier `embed`).
- **The task key** is `liveness.current_task_id()` (`core/tracing.py:132`).
- **What a process gets**: its places are `share()` = max(⌊limit ÷ live processes⌋, the tier's widest call site) (`core/limits.py:204`).
- **One model call outside the seams**: `raw/03-model-client-call-grep.txt` finds four raw client calls. Three are seams. The fourth is the Bedrock Converse call in `evidence_search/sourcing/search_generation.py:383`. It goes through `tracing.traced_call` (`:437`), which takes no place (`core/tracing.py:327-359`). It only runs on the `bedrock-claude` route (`search_queries.backend = "claude"`, `model_routes.toml:299-301`). Both environments use the `bedrock` route (`infra/pa_config.json:25, 131`), where query generation runs through `openai` and the seams. So it is not live today, but it would pass the limiter on that route.
- **The limiter is off in every environment.**
  - Each tier's limit is read from `MODEL_CALLS_<TIER>`. When the variable is unset, the value is `None` and the tier has no limit (`api/settings.py:495-504`, `core/limits.py:253-271`).
  - The infra code passes through only the keys present in `backend.limits` (`infra/infra/policy_atlas_stack.py:74-83, 440`). Neither `staging` (`pa_config.json:30`) nor `prod` (`:136`) sets any `model_calls_*` key.
  - The token day cap is set: `TOKEN_DAY_CAP` is 600,000,000 on staging and 310,000,000 on prod, with share 0.85 (`policy_atlas_stack.py:467-468`, `pa_config.json:76, 183`).
  - With no limit, `model_place` returns at once (`core/tracing.py:124`).
- **What is set per environment** (`pa_config.json` `backend.limits`):

| Setting | Code default | Staging | Prod |
|---|---|---|---|
| `read_slots` | 12 | 6 | 12 |
| `classify_slots` | 48 | 24 | 48 |
| `ingest_threads` | 10 | 5 | 10 |
| `option_search_width` | 10 | 5 | 10 |
| `toc_item_width` | 8 | 4 | 8 |
| `assess_width` | 5 | 4 | 5 |
| `model_calls_*` | none (off) | not set (off) | not set (off) |
| `run_executor_max` | 2 | 10 | 10 |

##### The fan-out list

Widths are per call of the step, inside one walk. "Shared limit" names what bounds the calls *across* walks in one process. With the limiter off (today), only the process slots, the walk pools and the ingest slots do that. Tiers come from `model_routes.toml` `[steps]` (`:60-185`); the `bedrock` route's step table changes timeouts and one effort only, never a tier (`:244-275`).

| # | Fan-out | file:line | Tier (step) | Width (source) | Shared limit across walks | Test |
|---|---|---|---|---|---|---|
| 1 | Worker's walk executor | runtime/worker.py:281 | (walks, not calls) | `RUN_EXECUTOR_MAX` setting (default 2; 10 in both environments) | the worker cap and the deployment ceiling at claim | BE/runtime/test_worker.py (first pass; not reopened) |
| 2 | Classify | evidence_search/assess/classify.py:385 (slot :354, :357) | fast (`classify_document`) | 48 `MAX_CONCURRENT_CLASSIFY` :50, constant | process slot `classify` (`CLASSIFY_SLOTS`: 48 prod, 24 staging) + limiter via `traced_attempts` | BE/runtime/test_option_search.py:1073 `test_the_classify_slots_bound_every_walk_together`; BE/runtime/test_nested_waits.py:63 `[classify]` |
| 3 | Screen, abstracts | evidence_search/assess/screen.py:680 | fast (`screen_abstract`) | 48 `MAX_CONCURRENT_STAGE1` :57, constant | limiter only | BE/evidence_search/assess/test_screen_shared_limit.py:82 |
| 4 | Screen, full text | evidence_search/assess/screen.py:1318 | fast (`screen_full`) | 4 `MAX_CONCURRENT_STAGE2` :58 | limiter only | none of its own |
| 5 | Select rerank | evidence_search/corpus/select.py:917 | fast (`select_rerank`) | 4 `MAX_CONCURRENT_RERANK_BATCHES` (corpus/ranking.py:68) | limiter only | none |
| 6 | Extract (Evidence search / Options scoping) | evidence_search/extract/extract.py:910 | fast (`extract_*`) | 8 `MAX_CONCURRENT_EXTRACT` :158; 16 for Options scoping (`SCOPING_EXTRACT_MAX_CONCURRENT`, options_scoping/assess/limits.py:29, passed at runtime/harness.py:536) | limiter only | none |
| 7 | Finding vetter | evidence_search/extract/extract.py:1219 | fast (`extract_vet_*`) | same `max_concurrent` as row 6 | limiter only | none |
| 8 | Clustering assignment batches | core/clustering_engine.py:561 | fast (`group_assign`, `characterise_assign`, `longlist_assign`, `longlist_assign_themes`) | `max_concurrent_batches`: 4 (evidence_search/group/group.py:833; corpus/theme_grouping.py:33), 12 (options_scoping/longlist/longlist.py:177, reused by theme/theme.py:172) | limiter only | none |
| 9 | Embedding pool | core/embeddings.py:628 (built at :1182 and evidence_search/sourcing/ingest_full_text.py:1800) | embed | adaptive: starts at 6 (`POOL_START_WIDTH` :75), climbs to the route's `pool_cap`: 8 openai-direct (`model_routes.toml:210`), 12 bedrock (:239) | limiter (`embed` tier) at :310 / :407 | BE/core/test_embeddings.py:1256 (width only) |
| 10 | Ingest threads | evidence_search/sourcing/ingest_queue.py:230 | parse + embed (embeddings through row 9) | `INGEST_THREADS` setting (10 / staging 5) | parse under process slot `ingest` (ingest_full_text.py:1148); embeds through the limiter | BE/runtime/test_option_search.py:1117; BE/api/test_limit_settings.py |
| 11 | Search fetches | evidence_search/sourcing/search_loop.py:1594 | none (search providers) | 8 `SEARCH_CONCURRENCY` :228 | provider pacers | (first pass: BE/evidence_search/sourcing/test_search_pacers.py) |
| 12 | Search legs | evidence_search/sourcing/search_loop.py:2381 | fast (query steps inside) | one thread per leg | pacers; limiter inside | none |
| 13 | Crossref lookups | evidence_search/sourcing/search_live.py:1280 | none | 3 `CROSSREF_WORKERS` :1221 | none (not a model call) | none |
| 14 | Options first read | options_scoping/reads/first_read.py:307 (slot :193) | fast (`first_read`) | 12 `FIRST_READ_WIDTH` (reads/limits.py:9) | process slot `read` (`READ_SLOTS` 12 / staging 6) + limiter | BE/runtime/test_nested_waits.py:63 `[read]`; BE/api/test_limit_settings.py |
| 15 | Landed-document reader | options_scoping/reads/first_read.py:509 | fast (`first_read`) | 12 `FIRST_READ_WIDTH` | slot `read` (same `_call`, :193) + limiter | none of its own |
| 16 | Option screen batches | options_scoping/assess/screen.py:374 | fast (`option_screen`) | min(12, batches) | limiter only | none |
| 17 | Option placement | options_scoping/assess/claims.py:471 | standard (`option_placement`) | min(12, links) | limiter only | none |
| 18 | Option analysts | options_scoping/assess/analysts.py:241 | standard (`option_analyst`) | number of papers to do: 4 then 2 (assess/analyst_prompt.py:27-28) | limiter only | none |
| 19 | Baseline analysts | options_scoping/baseline/analysts.py:598 | standard (`baseline_analyst`) | number of first papers: 4 (baseline/analyst_prompt.py:27) | limiter only | none |
| 20 | Measures ledger | options_scoping/baseline/ledger.py:443 | standard (`measures_ledger_part`) | 8 `LEDGER_WIDTH` :83 | limiter only | none |
| 21 | Written grounding judge | options_scoping/reads/write.py:812 | fast (`judge_grounding`) | 12 `JUDGE_WIDTH` :123 | limiter only | none |
| 22 | Written summary judge | options_scoping/reads/write.py:1072 | standard (`synthesise_judge_summary`) | 12 `JUDGE_WIDTH` | limiter only | none |
| 23 | Constrain batches | options_scoping/constrain/constrain.py:505 | standard (`longlist_constrain`) | 4 `CONSTRAIN_MAX_CONCURRENT` :154 | limiter only | none |
| 24 | Constrain side calls | options_scoping/constrain/constrain.py:870 | standard (`longlist_distinct`, `longlist_authority`) | 2, literal | limiter only | none |
| 25 | Option profile: typing | options_scoping/option_profile/option_profile.py:335 | fast (`longlist_type`) | 4 `TYPING_MAX_CONCURRENT` :174 | limiter only | none |
| 26 | Option profile: the 11 profile calls + 2 folds | option_profile.py:1044 | mostly standard (`option_profile_*`); folds fast | 13 `OPTION_PROFILE_MAX_CONCURRENT` :177 | limiter only | none |
| 27 | Option profile: place sentences | option_profile.py:1433 | fast (`option_profile_place_sentences`) | 24 `PLACE_SENTENCES_MAX_CONCURRENT` :179 | limiter only | none |
| 28 | Option design | runtime/scoping_plan.py:1244 | standard (`agent_option_design`) | min(texts, 4) `OPTION_DESIGN_MAX_CONCURRENT` :1195 | limiter only | none |
| 29 | ToC discover | theory_of_change/check/discover.py:325 → shared.py:453 | standard (`toc_discover`) | 4 `DISCOVER_WORKERS` :63 | limiter only | width-vs-floor only: BE/core/test_limits.py:347 |
| 30 | ToC pick | theory_of_change/check/selecting.py:527 → shared.py:453 | fast (`toc_pick`) | 16 `PICK_WORKERS` :93 | limiter only | same |
| 31 | ToC judge | theory_of_change/check/judge.py:322 → shared.py:453 | standard (`toc_judge`) | 16 `JUDGE_WORKERS` :95 | limiter only | same |
| 32 | ToC figures | theory_of_change/check/figures.py:333 → shared.py:453 | fast (`toc_figures`) | 16 `FIGURES_WORKERS` :55 | limiter only | same |
| 33 | API job pool (J1 jobs and Task Agent turns) | api/model_jobs.py:155 | mixed (frontier `toc_review`, `toc_import`; standard planner, design, note; and others) | 16 `WORKERS` :43, constant | own width; limiter inside | none for width |
| 34 | Background title and chat-judge threads | api/titles.py:192 (core/background.py:31); api/routers/conversations.py:910, 920 | fast (`task_title`, `chat_title`, `judge_grounding`), standard (`chat`) | one thread per request | limiter inside only | none |

Changes since the first pass:
- The ToC fan-outs now share one helper, `theory_of_change/check/shared.py:453` (`_map_traced`).
- The Bedrock embedding pool width is 12 (the route's `pool_cap`), and the floor table now reads that value (below).
- The API job pool also runs the shortlist note (kind `shortlist_note`).
- Row 34 and the Converse call above were not in the first pass.

Seen together, two things matter for scale:
1. **While the limiter is off, only the process slots and the walk pools bound calls across walks.** Every other row is bounded only by its own width inside one walk. Examples: three walks screening abstracts at once send up to 144 `fast` calls from one process. The toc_pick and toc_judge rows multiply the same way by the number of checks running.
2. **When the limiter is turned on, every row except the Converse call goes through a seam.**

##### The three child-walk pools (contract C5 fairness)

All three are one class, `WalkPool` (`runtime/walk_pool.py:38`):
- It is a `ThreadPoolExecutor` with no bound on threads.
- It admits each submitted walk through a `FairLimiter(width)` (`:59`), keyed by `liveness.current_task_id()` read at submit time (`:66-77`).
- A waiting walk holds an idle thread but no place, no database connection and no model call. The code marks this as a `shortcut:` (`:54`). It deviates from plan Decision 6, as verification.md records.
- A child submitted with no task bound falls under the key `None`.
- Pools are made lazily and cached by (kind, width) (`:86-97`).

| Pool | Getter file:line | Width setting (default / staging / prod) | Who submits | Key |
|---|---|---|---|---|
| Option searches | walk_pool.py:100 | `OPTION_SEARCH_WIDTH` (10 / 5 / 10) | runtime/option_search.py:320 (`_submit_child`, the default pool), :1436 | task bound at submit |
| ToC item searches (3 stages) | walk_pool.py:109 | `TOC_ITEM_WIDTH` (8 / 4 / 8) | runtime/option_search.py:1000; `_STAGE_POOLS` :1435-1441 (item, new-link and retry stages) | same |
| Assessment option walks | walk_pool.py:121 | `ASSESS_WIDTH` (5 / 4 / 5) | runtime/assessment.py:102; option_search.py:1440 | same |

Tests (opened):
- BE/runtime/test_walk_pool_fairness.py is parametrised over all three pools, with child walks held on `threading.Event`s:
  - `:105 test_a_second_task_gets_its_share_of_places_while_the_first_still_has_walks_waiting`
  - `:124 test_with_more_tasks_than_places_none_waits_behind_two_turns_of_another`
- BE/api/test_limit_settings.py:23-25 checks that each width setting changes its pool's width.
- BE/runtime/test_nested_waits.py:73 checks that children on the shared pool finish while the parent waits.

##### The floor table (`WIDEST_CALL_SITE`, `core/limits.py:39-44`)

This table is the smallest share a process may get of a tier's limit (owner ruling A9).

| Tier | Value now | Widest call site in the code | Matches? |
|---|---|---|---|
| fast | 48 (literal) | 48: classify (row 2) and screen abstracts (row 3) | Yes |
| standard | 16 (literal) | 16: ToC judge (row 31). Next: option profile 13, placement 12, summary judge 12. The API job pool (16, mixed) is the same size. | Yes |
| frontier | 16 (literal) | **No frontier fan-out exists.** Every frontier step (`longlist_discover`, `longlist_shortlist`, `baseline_write`, `scoping_report`, `toc_draft`, `toc_merge`, `toc_choose`, `toc_report`, `toc_review`, `toc_import`, `toc_verdict`) is one call per step. The only way to get 16 frontier calls at once is the API job pool (16 review or upload jobs), which is not one step's fan-out. | **No.** 16 is the guess recorded in verification.md:421. Under the ruling's meaning ("widest call site of the tier") the figure would be 1, or 16 if the job pool is counted as a call site. A floor above the real need lets the processes' shares add up to more than the deployment limit: for example a frontier limit of 32 with 4 live processes gives each 16, so up to 64 in flight. |
| embed | `route().embeddings.pool_cap`: 12 on `bedrock` (deployed), 8 on `openai-direct` | the `AdaptivePool` cap is the same value (core/embeddings.py:589) | Yes (fixed since the first pass) |

What the floor test checks:
- BE/core/test_limits.py:347 runs once per route in a fresh process.
- It checks that `widest[tier] >= width` (not `==`) for 7 fan-outs: classify, screen abstract, first read and the four ToC fan-outs. It also checks `embed >= pool cap`.
- It does not cover rows 6, 8, 16-28 or 33. Each of those is still within its floor.
- Because it uses `>=`, it cannot catch a floor that is too high (the frontier case).

Stale text: verification.md:421 still says the floors are "`embed` 8". The code now reads the route's pool width (12 on `bedrock`).

#### (b) Routes that could wait on a model (rubric J1, contract S4)

How the job framework works (`api/model_jobs.py`):
- A route stores a `model_job` row and commits it before answering (`create`, :158-198).
- The work runs on the API process's pool (`start`, :271-318).
- When the work ends, the job's end and its event are written in one transaction (`finish`, :201-248).
- A failure event carries `code` (from `error_code`, :90) and `message`.
- Frames are mapped in `api/routers/sse.py:595-642` (`_JOB_FRAMES` :628-642; the review is :601-610). Failure frames share `_FailedFrameBase {code, message}` (`api/contract/sse.py:47`), and `message` is null for `lost`.

The lost-job sweep, `sweep_lost` (`model_jobs.py:330-380`):
- It fails **every pending `model_job` of any kind** whose owning process has no live heartbeat, using that kind's failure event and code `lost`.
- It also fails pending Task Agent turns (`agent_turn.failed`, code `lost`).
- Every API process runs it on a timer (`api/app.py:918`).

| Route | Handler | Answer now | Job kind | Result frame | Failure frame | Sweep test | Held-model test (answer proven before the call ends) |
|---|---|---|---|---|---|---|---|
| POST `/api/v1/tasks/{id}/task-agent-turns` | api/routers/task_agent.py:988 (work submitted :1105) | 202 `{job_id, client_turn_id}` | turn row (`task_agent_transcript`), on the job pool | `agent_turn.delta {client_turn_id, text, label}` (to the caller only); `agent_turn.completed {client_turn_id, turn_index, turn}` | `agent_turn.failed {client_turn_id, turn_index, code, message}` | BE/api/test_lost_turn_sweep.py:32 | **Yes**: BE/api/test_task_agent_stream.py:109 (`GatedTaskAgent`; 202 checked, then the planner released). Failure: :224 |
| POST `…/check-ins/{cid}/response`, `free_text` | api/routers/check_ins.py:166 | 202 `{job_id}`; other kinds 204 (this predates the task: dev's handler answered 204, owner ruling P16a of task 045, docs/specs/system/web-api.md about line 729); result by GET `…/compile/{job_id}` (:274, caller only) | `compile` | `checkin.compiled {job_id, check_in_id}` (ids only) | `checkin.compile_failed {job_id, check_in_id, code, message}` | BE/api/test_model_jobs.py:188 | **Yes**: test_model_jobs.py:71 (`_HeldAgent`). No test of a failure caused by the model itself; the failure frame is tested only through the sweep |
| POST `…/toc/review` | api/routers/toc.py:1351 | 202 `{job_id}` | `review` (bare: no `job_id` in its events) | `toc.review_changed {reviewing: true}` at accept, then `{reviewing: false, code: null, message: null}` | `toc.review_changed {reviewing: false, code, message}` | test_model_jobs.py:344 | **No.** :260 and :298 use an unheld stub. They show the 202 and the frames, but not that the answer comes before the call ends |
| PATCH `…/plan` | api/routers/task_agent.py:1768 | 200 `PlanOut` when no option needs a design; 202 `{job_id}` only when one does (`_patch_design_call` :2074 does no model call; it returns a callable). Matches ruling A7 | `plan_patch` (no success event of its own) | `plan.updated {…, version, job_id}` (sse.py:853) | `plan.patch_failed {job_id, code, message}` | **No test** for kind `plan_patch`. The sweep code is kind-agnostic, so it is covered by the code but not by a test | **Yes**: BE/api/test_task_agent_scoping_options.py:288 (`_HeldDesigns`: 202 checked, call seen started, then released; failure frame `run_active`). :240 checks `plan.updated` carries the job id |
| POST `…/options` | api/routers/longlist.py:154 | 202 `{job_id}` | `option_design` | `option.designed {job_id, option_id}` | `option.design_failed {job_id, code, message}` | test_model_jobs.py:623 | **Yes**: :425 (`_HeldDesign`); failure :470 |
| POST `…/toc/uploads` | api/routers/toc.py:1176 | 202 `{job_id, upload_id}` | `upload` | `toc.upload_read {job_id, upload_id, answered, counts}` | `toc.upload_failed {job_id, upload_id, code, message}` | test_model_jobs.py:623 | **Yes**: :548 (`_HeldToc`); failure :585 |
| POST `…/shortlist/note` (new since the first pass) | api/routers/longlist.py:493 | 202 `{job_id}` | `shortlist_note` | `shortlist.note_written {job_id, written}` | `shortlist.note_failed {job_id, code, message}` | test_model_jobs.py:888 | **Yes**: :770 (held writer); :808 (places changed while held); failure :850 |
| POST `/api/v1/feedback`, kind missing paper (an OpenAlex lookup, not a model) | api/routers/feedback.py:1204; job :344-386 | **201** `FeedbackOut` with `job_id` (one route for every feedback kind) | `paper_lookup` | `feedback.paper_resolved {job_id, feedback_event_id}` | `feedback.paper_failed {job_id, feedback_event_id, code, message}` | test_model_jobs.py:677 | **Yes**: BE/api/test_feedback_missing_paper.py:217 (`HeldLookup`); failure :274 |

Every J1 route above has a failure frame and a sweep. Gaps in the tests:
- No route test holds the model during a **theory review**.
- No test sweeps a lost **plan_patch** job.
- No test covers a **compile** failure caused by the model (only the lost case).

##### Search for a route that still waits on a model inside the request

How the search was done:
- `api/` has no raw client call or client construction. `resolve_openai_client`, `responses.create`, `.converse`, `invoke_model` and `embeddings.create` give no hit (`raw/03-api-model-grep.txt`, `raw/03-api-client-construct-grep.txt`). The only `.create(` / `stream(` hits are `db.create` and the chat stream generator.
- Every model backend a route can reach is built in `api/deps.py:317-436` (Task Agent, runner bundle, agent, titles, chat, chat embedder, grounding judge). The one exception is `run_queue.py:730, 802`, which runs in the worker, not in a request (`raw/03-api-backend-direct-grep.txt`).
- So every route that can reach a model declares one of those dependencies (`raw/03-api-model-deps-grep.txt`). I read each such route.
- The helper modules with model calls (`gate_turns`, `longlist_turns`, `answer_core`, `chat_*`) are called from routers only inside the turn job (`_settle_turn`, task_agent.py:1144, :1176, :1204) or the chat worker thread (`raw/03-api-model-helpers-callers.txt`).

| Hit | file:line | Where the model call runs |
|---|---|---|
| Task Agent turn: gate sort, verbs, planner, answer embedding | routers/task_agent.py:820, 1144-1210 | job pool (`run_turn`, :1105) |
| Plan patch design | routers/task_agent.py:2074-2120, 1806-1828 | job (`plan_patch`), or no call |
| Check-in compile | routers/check_ins.py:199-218 | job (`compile`); `free_text_confirm` and other kinds make no model call |
| Option add design | routers/longlist.py:191-224 | job (`option_design`) |
| Shortlist note | routers/longlist.py:529-591 | job (`shortlist_note`) |
| ToC upload read | routers/toc.py:1218-1260 | job (`upload`) |
| ToC review | routers/toc.py:1371-1390 | job (`review`) |
| Task title after a run start, plan question edit, or turn | routers/runs.py:155-158; task_agent.py:1418-1420, 1918 | background daemon thread (`api/titles.py:192`): outside the request, no job, no frame, no sweep (a lost title is not reported; it is not a J1 route) |
| Chat turn | routers/conversations.py:691-931 | its own daemon thread (:920); the request streams NDJSON (newline-delimited JSON) until the turn ends. It is kept as it was by plan Decision 9 ("Chat turns already stream to the caller and stay as they are"). The request thread is not held, but the HTTP connection stays open while the model streams |
| Chat title and chat grounding judge | routers/conversations.py:809-823, 895-918 | background daemon threads |
| ToC `/check`, `/check/full`, `/links/{id}/studies`, `/report/update`; longlist `/shortlist/suggest`, `/assessments`, `/report/rewrite`; POST `/runs` | toc.py:1047, 1107, 1307, 1479; longlist.py:338, 372, 456; runs.py:65 | queued walks (202 or 201 with the run); the worker makes the calls |

**Conclusion: none left.** No route waits on a model inside the request. The shortlist note refresh, which the first pass found waiting, is now a 202 job.

#### Summary for the caller

- **Fan-outs with no shared limit**: in every environment the model-call limiter is off (no `MODEL_CALLS_*` set). So every fan-out except classify, first read, landed read (process slots), ingest parse and the three walk pools is bound only by its own width inside each walk. Even with the limiter on, the Bedrock Converse query call (`search_generation.py:383`, `bedrock-claude` route only, not deployed) passes no seam. The background title and chat-judge threads have no width of their own (one per request).
- **Floor mismatch**: `frontier` = 16 matches no frontier fan-out (all frontier steps are single calls; only the API job pool reaches 16). The floor test checks `>=` on 7 sites and cannot catch a floor set too high. `fast` 48, `standard` 16 and `embed` (route `pool_cap`, 12 on `bedrock`) match. verification.md:421 still says embed 8.
- **Routes waiting on a model in the request**: none left.
- **J1 test gaps**: the theory review has no held-model test; `plan_patch` has no lost-job sweep test (the sweep code covers it); the compile has no model-failure test (only `lost`). Every J1 route has a failure frame and is covered by the sweep code. The feedback route answers 201, not 202.

## Tests removed or changed by this task (rubric Core 5)

Worktree `policy_atlas-074`, branch `task/074-scaling-robustness`, HEAD `43a0758d`. Compared with
`origin/dev` `b2a24007`, which is the merge base (dev is fully merged in, twice over the task).
So the three-dot diff `git diff origin/dev...HEAD` holds only this task's own changes; a test that
dev itself deleted is not in it. Read-only: no test was run; the only pytest use was
`--collect-only`, which lists tests without running them. Raw outputs are under `raw/` (names
start `t2-`). "BE" below means `backend/tests`, "FE" means `frontend/src`.

#### Headline

| Question | Answer |
|---|---|
| Size of the test diff | `git diff origin/dev...HEAD --stat -- backend/tests frontend/src infra/tests`: 357 files changed, 38,532 insertions, 6,148 deletions (`raw/t2-diff-stat-tests.txt`) |
| Test files deleted | None against dev. Two files were added and deleted inside the task (never on dev) |
| Test names removed and not added back | 73 backend and infra, 13 frontend |
| Deleted with no test covering the same fault | **1**: `BE/api/test_longlist_start.py::test_the_capacity_rule_counts_parentless_walks_only` (below) |
| The seven tests the first pass found weakened | 4 restored in full, 2 changed with a mechanism deleted by design, 1 partly restored (a known gap flagged for review) |
| `skip`, `xfail`, `.only`, `.todo` added | **0** |
| Slow marker | New in this task (dev had none): 75 `@pytest.mark.slow` lines in 42 files plus 17 uses of the `slow_but` helper; **147 slow cases** of 6,417 backend cases; 53 of the 147 are cases of tests that already existed on dev |

#### 1. Deleted test files

`git log --diff-filter=D --name-only --format= origin/dev..HEAD -- backend/tests frontend/src infra/tests`
(`raw/t2-log-deleted-files.txt`):

| File | On dev? | What happened |
|---|---|---|
| `BE/runtime/test_item_write_retry.py` | No (`git log origin/dev -- <file>` is empty) | Added in 93b66d48, deleted in 35e2a6dd when the item-write retry joined the one write-retry loop; its tests live in `BE/runtime/test_write_retry.py` |
| `FE/api/streamFrames.ts` | No | Not a test file: a hand-typed frame type, replaced by the generated contract type (0cfbc985) |

The three-dot diff confirms it: `git diff --diff-filter=D origin/dev...HEAD` lists no deleted test
file (`raw/t2-threedot-deleted-files.txt`). One file was renamed:
`BE/scripts/test_prune_unlinked_snapshots.py` → `BE/ops/test_prune_snapshots.py` (94 % similar;
`raw/t2-threedot-renamed-files.txt`). Since dev was merged twice, the log list was checked
against dev: neither deleted file was ever on dev, so neither deletion is dev's.

#### 2. Removed test functions

Method: in the three-dot diff, every removed `def test_…` line (backend and infra) or `it("…")` /
`test("…")` line (frontend test files), minus names that are added back anywhere in the diff.

- Backend and infra: 95 removed `def test_` lines, 532 added; **73 removed names not added back**
  (`raw/t2-be-removed-not-readded-with-file.txt`). The first pass found 72; the one new name is
  `test_a_held_tick_schedules_one_flush_per_key_and_memory_one_sweep`, deleted with the hub's
  coalescing (a2848851).
- Frontend: 17 removed `it(`/`test(` lines; 4 come back under the same name (edited in place:
  `reducer.test.ts`, `ArtefactView.test.tsx`, `InfoViews.test.tsx`, `TocResult.live.test.tsx`);
  **13 not added back** (`raw/t2-fe-removed-not-readded.txt`). The first pass counted 17 because it
  counted removed lines, not names.

Classes: **renamed** = the same fault is checked by a test with a new name in the same file
(often with wording changes the design asked for); **deleted, covered** = another test (opened
and read) checks the same fault; **deleted by design** = the behaviour was removed on purpose;
**deleted, not covered** = the behaviour still exists and no test checks it.

| Class | Backend and infra | Frontend | Total |
|---|---:|---:|---:|
| renamed | 42 | 8 | 50 |
| deleted, covered | 10 | 1 | 11 |
| deleted by design | 20 | 4 | 24 |
| deleted, not covered | 1 | 0 | 1 |
| **Total** | **73** | **13** | **86** |

The first pass had 0 "not covered"; the one below was filed there among the reservation tests
deleted by design. The class counts differ slightly from the first pass (44 / 9 / 19 backend)
because each removed name was classified again here, one by one.

##### 2.1 Deleted, not covered (1)

| Deleted | What it checked | Why no cover |
|---|---|---|
| `BE/api/test_longlist_start.py::test_the_capacity_rule_counts_parentless_walks_only` | Child walks (an option search under a longlist) never count against the run limit | The in-memory dispatch it tested is gone (by design), but the rule itself lives on in the worker's claim query (`backend/src/policy_atlas/runtime/worker.py:58`, `WHERE r.parent_capability_run_id IS NULL`) and the run counts (`api/run_queue.py:236-240`). No test seeds child walks and checks that they do not count: `BE/runtime/test_worker.py::test_a_worker_claims_no_run_over_its_cap` and `::test_workers_claiming_at_once_never_pass_the_ceiling_or_share_a_run` use parentless runs only (grep of `test_worker.py`, `test_run_queue.py`, `test_runs_router.py`, `test_child_joins.py` for child or parent with a cap finds nothing). |

##### 2.2 Deleted, covered (11) — each cover opened

| Deleted | Cover now | What the cover asserts |
|---|---|---|
| `BE/core/test_events.py::test_append_and_read_ordered_by_sequence` | same file `::test_a_flush_numbers_each_tasks_events_from_one_with_no_gap`, `::test_a_transaction_reads_its_own_unwritten_events_in_order` | events read back in order with numbers 1, 2, 3; unflushed events read in order |
| `BE/core/test_events.py::test_cross_task_event_append_rejected` | same file `::test_an_event_of_another_tasks_run_is_refused_at_commit` | `IntegrityError` at commit, nothing stored |
| `BE/core/test_events.py::test_sequence_is_per_task` | same file `::test_a_flush_numbers_each_tasks_events_from_one_with_no_gap` | the second task's events start at 1 |
| `BE/evidence_search/sourcing/test_search_live.py::test_retry_once_then_succeed` | same file `::test_a_passing_failure_is_retried_then_succeeds` | 3 calls, success, waits of 1 then 2 units |
| `BE/evidence_search/sourcing/test_search_live.py::test_retry_backoff_doubles_then_succeeds` | the same cover | the same doubling waits |
| `BE/evidence_search/sourcing/test_ingest_full_text.py::test_parse_worker_output_is_byte_identical_serial_and_concurrent` | same file `::test_parse_worker_output_is_identical_to_the_in_process_parse` (fast, light corpus) and `::test_parse_worker_output_on_the_whole_pinned_documents_matches_the_digest` (slow, whole documents, digest pinned) | worker-process parse equals in-process parse |
| `BE/options_scoping/test_assessment_walks.py::test_an_assessment_writes_no_embedding` | `BE/options_scoping/test_option_assessment.py::test_an_option_assessment_writes_no_embedding` | at least 3 documents, 0 embeddings |
| `BE/runtime/test_steering_events.py::test_two_walks_in_one_task_get_distinct_capability_runs` | `BE/runtime/test_steering_history.py::test_two_walk_rebuild_from_fresh_connection` | two stories with the two distinct walk ids |
| `BE/runtime/test_steering_history.py::test_payload_partition_matches_story_walk` | the same cover | each story's event payloads carry only its own walk id; the two sets are disjoint |
| `BE/theory_of_change/test_figures.py::test_a_judgement_already_done_is_not_asked_again` | `BE/theory_of_change/test_steps_rerun.py::test_figures_cut_after_a_judgement_was_saved_asks_only_for_the_others_again` (slow) | one figures call per on-topic judgement, every one stamped, `already_done == 1`, rerun asks clean − 1. The old test used a second walk; the cover uses a resumed walk; both reach the same skip (`figures.py:251`, skip when `figures_checked_at` is set, whatever walk set it) |
| FE `store/useRunStream.test.tsx` "coalesces stage.completed invalidations into one trailing refresh" | same file "a stage frame refreshes only what its stage changes, once per window" | nothing refreshed before the window ends, then each affected query once. Weaker in one way: it sends one `stage.completed`, not several |

##### 2.3 Deleted by design (24)

| Behaviour removed | Contract or ruling | Deleted tests |
|---|---|---|
| In-memory run reservations and the one-minute start fence | contract B9, C2, C3 (0444f93b) | `BE/api/test_runs_router.py::test_a_theory_of_change_check_gives_its_reservation_back_once_the_row_exists`; `BE/options_scoping/test_assessment_walks.py::test_a_run_minted_but_never_opened_holds_the_task_for_a_minute_only` |
| An *add*'s option search no longer left out of the owner's count (it now fences its task and counts for its owner) | contract (start rules) | `BE/api/test_longlist_start.py::test_the_capacity_rule_leaves_out_an_added_option_search` (new: `::test_an_added_option_search_fences_its_task_and_counts_for_its_owner`) |
| The unattended follow-on is never refused by the owner's limit (inverted rule) | contract | `BE/options_scoping/test_assessment_walks.py::test_the_unattended_follow_on_keeps_to_the_owners_run_limit` (new: `::test_the_unattended_follow_on_is_never_refused_by_the_owners_run_limit`) |
| The streamed Task Agent reply (now a 202 answer and a stored job) | contract J1 (9d500764, 585e0165) | `BE/api/test_task_agent_stream.py::test_a_client_that_stops_reading_still_gets_the_turn_stored`; FE `api/mutations.test.ts` "hands over progress and deltas in order, then returns the one terminal event", "says the connection dropped when the body ends before a terminal event" |
| The 32-try event-number loop | item 31; verification.md (339c579e) | `BE/core/test_events.py::test_an_append_that_collides_once_logs_one_retry_and_a_clean_one_logs_nothing` |
| The live hub's subscriber queues, the `dropped` counter and resync | item 31 (6997777d) | `BE/core/test_liveness.py::test_a_full_queue_counts_dropped_messages_and_the_next_tick_carries_the_count`, `::test_a_full_queue_is_resynced_with_the_whole_draft_and_no_partial_appends`, `::test_cards_count_as_dropped_on_a_full_queue`, `::test_queries_count_as_dropped_on_a_full_queue`, `::test_source_notes_count_as_dropped_on_a_full_queue`, `::test_sources_and_claims_count_as_dropped_on_a_full_queue`, `::test_a_publish_racing_the_snapshot_from_a_thread_is_never_lost_or_doubled`, `::test_a_tick_published_during_subscription_lands_exactly_once` (the last two are covered at the stream by `BE/api/test_sse.py::test_sse_ticks_written_while_the_stream_connects_are_each_sent_once`) |
| The hub's coalescing window | verification.md "gap work": "shown dead by a test and deleted" (a2848851); the coalescing code is gone from `core/liveness.py` | `BE/core/test_liveness.py::test_a_burst_coalesces_to_one_tick_now_and_the_latest_after_the_window`, `::test_two_stages_coalesce_independently`, `::test_a_held_tick_schedules_one_flush_per_key_and_memory_one_sweep` (its memory-sweep half lives on in `::test_memory_arms_one_sweep_and_it_re_arms_while_a_task_is_remembered`) |
| The baseline writer's own two-call retry (one shared retry loop instead) | contract E1 (5331d1da) | `BE/options_scoping/test_baseline.py::test_a_writer_stream_that_goes_silent_once_is_sent_again_and_stored`, `::test_a_writer_stream_that_goes_silent_twice_fails_the_write_after_two_calls` (new: `::test_a_writer_stream_that_goes_silent_is_not_sent_again_by_the_writer`) |
| The whole-task refresh on a stage frame | contract L2 (0131b658) | FE `store/useRunStream.test.tsx` "a parent stage.completed refreshes every query under the task", "a window with both parent and child frames refreshes everything once" |
| Follow-ups listed again on every task | owner's direction on feedback (183e1861) | `BE/api/test_feedback_follow_up.py::test_an_answered_or_dismissed_follow_up_is_not_listed_again` (new: `::test_an_answered_or_dismissed_follow_up_can_be_changed`) |

##### 2.4 Renamed (50)

Backend and infra (42), old → new, same file unless shown:

| File | Old → new |
|---|---|
| `BE/api/test_analytics.py` | `test_a_finished_run_is_an_event_for_the_owner_of_the_task` → `test_a_run_end_is_one_event_for_the_owner_of_the_task_once_it_commits`; `test_a_run_of_a_task_with_no_owner_sends_nothing` → `test_a_run_the_user_did_not_start_sends_nothing` (now also child walks and the chat verb's search) |
| `BE/api/test_continuation_protocol.py` | `test_crash_after_claim_is_reexecuted_not_interrupted` → `test_with_resume_on_a_claimed_continuation_whose_worker_died_walks_on`; `test_crash_before_claim_drains_then_resumes` → `test_an_answer_committed_before_a_crash_stays_queued_and_resumes`; `test_crash_mid_execution_after_claim_is_interrupted` and `test_orphan_sweep_double_boot_is_idempotent` → both in `test_with_resume_off_a_run_whose_worker_died_is_interrupted_once` (interrupted, and a second scan adds no event); `test_sweep_fails_the_assessments_…` → `test_an_interrupted_assessment_walk_fails_the_assessments_it_left_on_their_way`; `test_sweep_survives_running_walk_with_no_attachment` → `test_a_lost_run_with_no_attachment_is_interrupted` |
| `BE/api/test_effective_limits.py` | `test_user_at_run_cap_with_no_cap_is_never_at_the_cap` → `test_the_person_limit_with_no_cap_never_refuses` |
| `BE/api/test_feedback_missing_paper.py` | `test_a_slow_resolution_answers_pending_and_finishes_later` → `test_a_report_answers_before_the_lookup_and_its_end_names_the_record`; `test_an_openalex_failure_is_tried_again_and_then_leaves_the_record_pending` → `…_and_then_fails_the_lookup` (end state changed with the job design) |
| `BE/api/test_longlist_start.py` | `test_the_opener_counts_reservations_against_the_cap` → `test_the_opener_counts_waiting_walks_against_the_cap` |
| `BE/api/test_runs_router.py` | `test_reservations_count_against_the_cap` → `test_queued_runs_count_against_the_cap` |
| `BE/api/test_sse.py` | `test_sse_drains_every_queued_message_in_one_poll` → `test_sse_sends_every_tick_one_read_finds`; `test_sse_snapshot_race_loses_nothing` → `test_sse_ticks_written_while_the_stream_connects_are_each_sent_once` |
| `BE/api/test_task_agent_stream.py` | `…planner_failure_is_one_failed_line…` → `…one_failed_frame…`; `test_a_ready_turn_streams_and_approves_the_plan` → `test_a_ready_turn_approves_the_plan`; `test_refusals_before_the_stream_are_json_errors` → `test_refusals_before_the_answer_are_json_errors`; `test_the_completed_line_does_not_wait_for_the_task_title` → `test_the_completed_frame_…`; `test_the_stream_sends_progress_deltas_and_one_completed_turn` → `test_a_turn_answers_202_before_the_planner_and_its_end_is_one_completed_frame` with `test_a_turns_live_text_reaches_its_caller_and_not_a_colleague_on_the_same_task` |
| `BE/core/test_liveness.py` | `…card_for_another_section_starts_a_fresh_draft_and_flushes_held_text` → `test_a_card_for_another_section_starts_a_fresh_draft` (see § 3); `…claim_flushes_the_held_append_first…` → `test_a_claim_sends_the_held_append_first_and_is_remembered`; `…lone_surrogate_reaches_a_subscriber…` → `…reaches_a_stream…`; `test_appends_merge_and_replace_and_revising_flush_the_held_append_first` → `test_appends_between_two_reads_arrive_as_one_and_revising_comes_after_its_text`; `test_the_draft_concatenates_resets_and_is_capped_while_the_stream_is_not` → `…_and_a_stream_sees_it_to_the_cap` |
| `BE/core/test_openai_turns.py` | `…goes_silent_mid_answer_is_not_tried_again_here` → `…is_a_passing_failure`; `test_send_turn_translates_the_request_…` → `test_send_turn_sends_the_request_…` |
| `BE/core/test_traced_attempts.py` | `test_passing_failures_are_retried_once` → `test_passing_failures_are_retried`; `test_rate_limit_waits_for_retry_after_up_to_the_cap` → `…up_to_30_seconds` |
| `BE/evidence_search/extract/test_extract_write_order.py` | `test_memo_keys_are_locked_in_sorted_order_before_the_first_write` → `test_each_document_is_written_in_its_own_transaction_under_its_memo_lock` |
| `BE/evidence_search/sourcing/test_search_live.py` | `test_retry_exhausted_raises_search_transport_error` → `test_a_passing_failure_is_sent_three_times_then_raises_redacted` |
| `BE/evidence_search/synthesis/test_summary_runtime.py` | `test_summaries_are_post_commit_and_absent_when_synthesis_does_not_commit` → `test_summaries_need_a_saved_synthesis_result` |
| `BE/options_scoping/test_option_assessment.py` | `…share_the_status_papers_response_format` → `…answer_format` |
| `BE/runtime/test_option_search.py` | `test_a_child_abandoned_before_its_row_ends_interrupted_on_opening` → `test_a_child_stopped_before_it_opened_runs_no_step`; `test_a_fan_out_that_raises_part_way_interrupts_the_children_it_sent` → `test_a_fan_out_whose_submit_fails_ends_the_children_not_yet_started`; `test_interrupting_a_still_queued_child_does_not_deadlock` → `…ends_it_at_once` |
| `BE/runtime/test_task_agent.py` | `test_streamed_turn_retries_at_most_once` → `test_streamed_turn_tries_a_dropped_connection_at_most_three_times` |
| `BE/theory_of_change/test_edits.py` | `test_a_stop_request_is_seen_by_the_runner_check` → `test_a_stop_sets_the_checks_stop_flag_and_drops_the_checks_waiting_behind_it` |
| `infra/tests/unit/test_ingest_worker.py` | `…with_a_cap_of_twenty` → `…with_the_configured_cap` (plus a per-environment test) |
| `infra/tests/unit/test_service_wiring.py` | `test_alb_timeout_and_migration_deploy_export_are_present_without_autoscaling` → `…are_present` (autoscaling now exists; own tests in `test_synth.py`); `test_only_the_api_task_role_may_use_the_uploads_bucket_under_tasks` → `test_only_the_api_and_worker_task_roles_may_…` |
| `infra/tests/unit/test_synth.py` | `test_removed_service_discovery_and_autoscaling_resources_are_absent` → `test_removed_service_discovery_resources_are_absent` |

Frontend (8): `mutations.test.ts` "useArchiveProject … (round 11)" → same without the tag;
`sse.test.ts` "stays within the 1s floor at attempt 0" → "spreads the first reconnect from half a
second to five seconds" (the wait changed by design); `mock/api.test.ts` "serves the planner turn
as a stream…" → "answers the planner turn 202 and sends it on the task stream…";
`transcript.test.ts` "fills the pending turn from the stream: the progress label and the deltas
joined (task 058, N9)" → "…the step label, then each text replacing the one before", "keeps what
streamed when the connection drops…" → "keeps what arrived while the turn waits…";
`useRunStream.test.tsx` "a tick from any other stage refreshes nothing" → "a tick of a stage that
writes only at its end refreshes nothing"; `MissingPaper.test.tsx` "shows the stage that a later
poll brings" → "…that the lookup's answer brings"; `TaskAgentPane.test.tsx` "fills the pending
turn from deltas under the action line…" → "fills the pending turn as its text grows under the
step line…".

#### 3. The seven tests the first pass found weakened: their state now (each opened)

| Test (now) | First-pass finding | State now |
|---|---|---|
| `BE/theory_of_change/test_steps_rerun.py::test_figures_cut_after_a_judgement_was_saved_asks_only_for_the_others_again` | Asserted only "fewer than twice the clean calls" and `already_done > 0` | **Restored** (10c86516): one figures call per on-topic judgement in the clean run, every judgement stamped after the rerun, `already_done == 1`, rerun calls = clean − 1 |
| `BE/core/test_liveness.py::test_the_draft_concatenates_resets_and_is_capped_and_a_stream_sees_it_to_the_cap` | "The stream sends the long text uncut" gone; docstring stale | **Changed by design, not weak**: the draft store is capped at 200,000 characters (`DRAFT_MAX_CHARS`) and streams read the draft; the test asserts a stream gets the text whole up to the cap and nothing past it. The docstring is now correct (`core/liveness.py:680`) |
| `BE/core/test_liveness.py::test_a_card_for_another_section_starts_a_fresh_draft` | No longer asserts the held text is sent before the card | **Partly restored**: the section's text reaches the stream before the next section's card **when a read comes between them** (the test reads after the text, then publishes the card). When both land in one pass of the tick writer the last text is not sent live; verification.md names this "for the review" (only the finished section arrives, through events). Not asserted either way |
| `BE/core/test_liveness.py::test_appends_between_two_reads_arrive_as_one_and_revising_comes_after_its_text` | The 0.1 s coalescing window no longer asserted | **Mechanism deleted by design** (a2848851): the window no longer exists. The test asserts appends between two reads merge into one, a later append arrives as an append, and a revising mark comes after its text |
| `BE/api/test_run_queue.py::test_nothing_updates_a_run_row_between_its_claim_and_its_end` | Left out `run_state` (ruling pending) | **Restored to ruling A4** (1aa19d04): every column equal between the claim and the end except `run_state`, which may change only inside the walk's own fenced transactions (checked at every fence check), and the `pending_checks` key of `queue_payload`. **Stale line**: verification.md's "gap work" bullet still says "Not restored: the `run_state` check…"; a later bullet in the same file records the fix |
| `BE/api/test_task_agent_stream.py::test_a_turns_live_text_reaches_its_caller_and_not_a_colleague_on_the_same_task` (the split pair) | "Deltas joined equal the reply" became "the reply starts with the text so far"; stored suggestions not asserted | **Restored** (684d3bd9): waits for the first frame with text, asserts that text is the reply's start, the end frame carries the whole reply, and the stored turn is `completed` with that reply and 3 suggestions. Verification.md says the earlier form compared against an empty string and could not fail |
| `BE/api/test_analytics.py::test_a_run_end_is_one_event_for_the_owner_of_the_task_once_it_commits` | "No analytics client configured sends nothing" dropped | **Restored** (8b2ccd9b): with no client configured, a run end sends nothing and still commits |

#### 4. `skip`, `xfail`, `.only`, `.todo` added

**None.**

- `git diff origin/dev...HEAD | grep -n "^+.*\(skip\|xfail\)"` finds 125 lines
  (`raw/t2-grep-skip-xfail-added.txt`); every one is a product or fixture word ("skipped" counters,
  `skip_locked`, "skips what it already wrote"), not a test marker.
- The marker search over `backend/tests`, `infra/tests`, `frontend/src` and `scripts` for
  `mark.skip`, `mark.xfail`, `pytest.skip(`, `pytest.xfail(`, `skipif`, `importorskip`, `.skip(`,
  `.only(`, `.todo(`, `.fails(`, `xit(`, `xdescribe(`, `xtest(` on added lines finds 0
  (`raw/t2-grep-test-skip-markers-added.txt`), and none was removed either.

#### 5. Tests marked slow

**The slow marker is new in this task**: dev has no `mark.slow` line and no `slow_but` use
(`git grep` on `origin/dev`: 0). On dev, `make test-fast` instead left out one whole file,
`tests/evidence_search/sourcing/test_ingest_full_text.py`.

- Marker lines added: **75** `@pytest.mark.slow` lines (or `marks=pytest.mark.slow`) in **42
  files**, plus **17** uses of `slow_but(...)`, which marks every case of a parameter list slow but
  the named ones (`raw/t2-slow-marker-lines-added.txt`, by file in
  `raw/t2-slow-marker-lines-by-file.txt`). 26 of the 42 files are in `BE/core`, 23 of them migration tests.
- Cases: `pytest --collect-only -q -m slow tests` (collection only; no database work):
  **147 slow of 6,417** backend cases (`raw/t2-collect-slow-whole-backend.txt`).
- Of the 147, **53 are cases of test functions that already existed on dev**, now taken out of the
  fast lane (`raw/t2-slow-cases-of-tests-already-on-dev.txt`): migration round trips and
  downgrade guards (most of them), the fixture-corpus parse and inline-versus-workers runs,
  `test_no_truncation_long_report`, `test_start_drafts_then_checks_and_the_thread_stays_open`,
  `test_an_os_longlist_and_a_toc_check_join_side_by_side`,
  `test_the_baseline_and_longlist_walks_write_no_vector`. The other **94** are cases of tests new
  in this task (chiefly the rerun matrices and the whole-chain take-over test). Meanwhile the fast
  lane gained the rest of `test_ingest_full_text.py`, which dev's fast lane left out whole.

**The rule for what stays fast**, written in three places:

- `backend/pyproject.toml` lines 95-98: slow is "a test that is slow by nature and guards one
  mechanism (a whole chain run again, two real server processes, a corpus parse). The fast gate
  leaves these out; the full gate runs them."
- `backend/Makefile` lines 62-66: `test-fast` runs `pytest -n auto -m "not slow"`; `test` (and so
  `make verify`, which CI runs: `.github/workflows/verify.yml` line 37) runs everything.
- `backend/tests/runtime/step_checks.py` `slow_but` docstring: a cut-and-run-again matrix "keeps
  one fast case for each way a step writes (all at its end; each item before its end, skipped once
  saved); the full suite runs every case". `02-step-list.md` shows the fast lane holds one cut case
  of each such kind.

AGENTS.md says only that `make verify-fast` gates intermediate commits and `make verify` is the
green bar; it does not state the slow rule. So the full gate, and CI, still run every slow case;
what moved is only what an intermediate commit is checked against.

## Hard-gate changes

Read-only check, 11 December 2026, on `task/074-scaling-robustness` at 43a0758d. The base is
`origin/dev` at b2a24007, which is fully merged into the task branch, so
`git diff origin/dev...HEAD` holds only this task's own changes. The contract's gate table is
`contract.md` lines 729-737 ("Constraints & approval gates"); owner rulings are in
`verification.md` (items 1 to 32, "The owner's rulings of 11 December", rulings A1 to A15 and
the later rounds). Command outputs are in `raw/`.

**NOT COVERED: two public-interface additions from the gap work** (marked below): the frames
`shortlist.note_written {job_id, written}` and `shortlist.note_failed`, and the new `code` and
`message` fields on `toc.review_changed`. Contract § S4 asks that a J1 route's result and
failure arrive as frames, but the gate row approves "plan § 2 (the new frames with their
fields)", and plan § 2 has neither (plan.md:327 lists `toc.review_changed` with `reviewing`
only). The same kind of additive change (`stop_requested`, `end_reason`) needed ruling A15.
Every other change below sits in a gate-table row, in plan § 2 or § 3 (which the owner
confirmed at the plan gate), or in a recorded owner ruling. Two wording gaps remain for the
review to reword (not code changes), listed at the end.

#### Schema (migrations)

`alembic heads` gives one head: `0e70c4964544` (`raw/alembic-heads.txt`). Every new revision
states `compatible_with_previous` (can the release before run on the schema it makes?); the
deploy script (`scripts/deploy.sh`, `scripts/deploy_path_check.py`) takes the rolling path
only when every new revision says True, and a revision with no marker counts as False
(`backend/alembic/README`).

Revisions this task added (`raw/migrations-added.txt`):

| Revision | What it does | Marker | Covered by |
|---|---|---|---|
| `216c9b734c10` run queue, workers and live ticks | Run-row queue columns, the `queued` status, `runs.component`/`slot`, the `cut` status, new tables (`worker`, `live_tick`, `model_job`, `token_day`, `deploy_state`), two Task Agent transcript columns, two access-notice triggers, one-active-walk unique rule | False | Schema row; plan § 3; OD13, OD19 |
| `b7d41e0c9a15` findings page order indexes | Two indexes (by task, newest first) | True | Schema row ("indexes that a query plan justifies", D9) |
| `9ec018bbe334` model job: option design and upload | Widens `model_job.kind` | True | Schema row ("jobs for the J1 routes") |
| `2a16b6fcd0fe` merge | Joins the run-queue chain with `dev`'s feedback chain; no schema change | True | Merge of `dev` |
| `1b51b9fd11ee` model job: paper lookup | Adds kind `paper_lookup` | True | The owner's direction of 10 December on feedback (verif progress row 34, line ~390) |
| `ad1f84ef6d8b` user stream indexes | `ix_event_log_run_status` (partial) and `ix_task_owner`, built without blocking writes (`CONCURRENTLY`, 10 s lock limit) | True | Item 31 (ruled) |
| `601c880dc411` model job: shortlist note | Adds kind `shortlist_note` | True | Schema row ("jobs for the J1 routes"): the shortlist note route waited on a model, so it is a J1 route; plan Decision 9 does not name it by name |
| `0e70c4964544` merge | Joins the run-queue tail with `dev`'s self sign-up chain; no schema change | True | Second merge of `dev` |

`dev`'s own revisions that this task edited (only to add the marker; `raw/migrations-marker-on-dev-revisions.txt`): 15 files. Thirteen say True; two say False: `c8e2a5f71d46` (drops columns the release before writes) and `a3d8e6f1b702` (the release before reads professions through a closed list). Covered by the deploy rule A13 and the merge rows of verif.

`backend/alembic/env.py`: every migration run now holds a Postgres advisory lock (key
`740740001`) so a second run waits (rubric A13). Scaffold, inside the CI/deploy row.

#### Dependencies

`raw/deps-diff.txt`: across `backend/pyproject.toml`, `backend/uv.lock`, `frontend/package.json`,
`frontend/pnpm-lock.yaml` and `infra/requirements*.txt`:

| Change | Covered by |
|---|---|
| `recharts` removed from `frontend/package.json`; its lock entries (redux toolkit, d3 types, etc.) gone from `pnpm-lock.yaml` | Dependencies row (L10) |
| `immer@11.1.15` in the lock becomes `optional: true` (it was only pulled in through `recharts`) | Lock side effect of the removal; no new package |
| `backend/pyproject.toml`: only the pytest `slow` marker declaration (4 lines) | Not a dependency |
| `backend/uv.lock`, `infra/requirements*.txt`: no change | No Python package added. The Bedrock key from the role is signed with `botocore`, already installed (item 4) |
| CloudWatch agent sidecar image `public.ecr.aws/cloudwatch-agent/cloudwatch-agent:1.300075.0b2061` (`infra/infra/policy_atlas_stack.py:96`) | Dependencies row ("the CloudWatch agent as a sidecar container", G6) |

OpenTelemetry packages were already on `dev`. Font files: `frontend/vite.config.ts` preloads
`woff2` Averta files only if a deploy copied them in (the licensed binaries are not committed);
item 5 ruled.

#### CI

`.github/` (`raw/ci-diff.txt`): the two deploy workflows each gain one environment value,
`RELEASE: ${{ github.run_number }}` (the release number the image carries). Covered by the CI
row (three services, rolling deploy).

`scripts/deploy.sh` (+426/-74 lines), new `scripts/deploy_path_check.py` (chooses rolling or
full-stop from the compatibility markers), `scripts/test_deploy_build_guard.sh`,
`scripts/test_deploy_migration_wait.sh`: CI row ("the rolling deploy, the full-stop deploy,
the migration lease"). `backend/Dockerfile`: `ARG/ENV RELEASE` and uvicorn
`--timeout-graceful-shutdown 100`: production config row ("stop, drain and lease times").

#### Production configuration

`raw/infra-json-diff.txt`. Production (`prod`) blocks:

| File and key | Change | Covered by |
|---|---|---|
| `db_config.json` `writer_instance_size` | `t3.medium` to `t4g.large` | Production config row ("writer class"); OD3 |
| `pa_config.json` `bedrock_key_source` | `role` (the app makes a short-term Bedrock key from its task role; no stored key) | Owner ruling of 11 December, "production also makes its Bedrock key from the task role" |
| `pa_config.json` `tracing` | `{"enabled": true, "model_io": true}`: traces on, with prompt and answer text | Owner ruling of 11 December on OD7 (verif line ~224); the hand actions in the production account before the first deploy are listed there |
| `pa_config.json` `token_day` | daily cap 310,000,000, alarm share 0.85 | Item 27 (owner, 11 December) |
| `pa_config.json` `tags` | `Team: methods-discovery`, `Project: policy-atlas` | Item 7 (owner, 11 December) |
| `network_config.json` `alerts` | alarm address read from Parameter Store by name, `notify_all_alarms: true`, monthly budget 1,500 USD | Item 8 (budget, owner); production config row (alarms, budgets) |
| `pa_config.json` `worker` block | worker service: 2 vCPU, 8 GiB, min 1 max 2 (marked provisional), pool 10 + 5, health command | Production config row (worker service, autoscaling) |
| `pa_config.json` `worker_mode` | `in_process` (walks stay in the API until the rollout) | Production config row; plan § 10 |
| `pa_config.json` `drain_seconds` | 1800 (staging 300) | Production config row ("drain times"); ruling A3 |
| `pa_config.json` `run_resume`, `events_notify`, `auto_rollback` | all `false` | Production config row (the three settings of A18) |
| `pa_config.json` `limits` | read 12, classify 48, ingest 10, option search 10, ToC item 8, assess 5 and the join/time limits: the old constants (staging gets half) | Production config row ("every P1 setting") |
| `pa_config.json` `ingest_max_concurrency` | 20 (the fetch cap as a setting) | Production config row ("the fetch cap"); C6 / SC6 |
| `pa_config.json` `service_mode_size`, `min_count`, `max_count` | API size for worker mode; API autoscaling range 1 to 2 | Production config row (autoscaling) |
| `pa_config.json` `alarms` | 12 thresholds, all marked provisional | Production config row; item 14 (provisional until the load test) |
| `pa_config.json` `ops` | ops pool 5 + 5 | Production config row ("pools") |
| `pa_config.json` `name_prefix` | `""` (no change to any deployed name; a load-test copy sets one) | Production config row / OD17 (load-test copy) |

No token limit on model calls is set in either environment (`MODEL_CALLS_*` absent): the
model-call limiter stays off until the load test sets it (fragment 03).

#### Public interfaces

`raw/openapi-diff.txt` (`frontend/openapi.json` on `origin/dev` against HEAD; generated by
`make openapi-sync`).

| Change | Covered by |
|---|---|
| Route added `GET /api/v1/me/events` (the user stream) | S5; plan § 2 |
| Route added `POST /api/v1/tasks/{task_id}/runs/{run_id}/cancel` | S2 |
| Route added `GET /api/v1/tasks/{task_id}/check-ins/{check_in_id}/compile/{job_id}` | Plan Decision 9 (the compile result is for the caller only) |
| Routes removed | none |
| `POST …/task-agent-turns` 200 to 202 | J1 / S4 |
| `POST …/check-ins/{id}/response` declared 200 to 202 and 204 | J1 for `free_text` (202 with a job id). The 204 for every other kind is not new: `dev`'s handler already returned 204 (owner, task 045 plan review P16a, in `docs/specs/system/web-api.md`); `dev`'s OpenAPI only failed to declare it |
| `POST …/options` 201 to 202; `POST …/toc/uploads` 201 to 202; `POST …/shortlist/note` 200 to 202 | J1 / S4 |
| `PATCH …/plan` 200 to 200 or 202 | Ruling A7 (item 19) |
| `POST …/toc/review` 202 body: a free-form map to `JobAcceptedOut` | J1 / S4 |
| `GET /api/v1/feedback/follow-ups`: `task_id` becomes required | The owner's direction on feedback (10 December) |
| Answer models added: `JobAcceptedOut`, `TaskAgentTurnAcceptedOut`, `TocUploadAcceptedOut` | Plan § 2 |
| Frame models added: `RunResumedFrame`, `StageRestartedFrame`, `AgentTurnDeltaFrame`, `AgentTurnCompletedFrame`, `AgentTurnFailedFrame`, `CheckinCompiledFrame`, `CheckinCompileFailedFrame`, `OptionDesignedFrame`, `OptionDesignFailedFrame`, `PlanPatchFailedFrame`, `TocReviewChangedFrame`, `TocUploadReadFrame`, `TocUploadFailedFrame`, `UserRunStatusFrame` | Plan § 2 |
| Frames added: `ShortlistNoteWrittenFrame`, `ShortlistNoteFailedFrame` | **NOT COVERED** by a named row or ruling (S4 in principle; not in plan § 2) |
| `TocReviewChangedFrame` carries `code` and `message` on an end that did not finish (the frame itself is in plan § 2 with `reviewing` only) | **NOT COVERED** by a named row or ruling (same reason) |
| Frames added: `FeedbackPaperResolvedFrame`, `FeedbackPaperFailedFrame` | The owner's direction on feedback |
| Schemas removed: `TaskAgentCompletedEvent`, `TaskAgentDeltaEvent`, `TaskAgentFailedEvent`, `TaskAgentFailedEventError`, `TaskAgentProgressEvent`, `OptionAddedOut`, `TocUploadOut` | J1 (the old streamed and synchronous answers) |
| Schema removed: `FollowUpTarget`; `FollowUpShownIn` body `targets` to `task_id` | The owner's direction on feedback |
| `RunOut`, `LatestRun` gain `first_claimed_at`, `waiting_reason` | Plan § 2 |
| `RunOut`, `LatestRun` gain `stop_requested`, `end_reason` | Ruling A15 |
| `ArtefactSectionDeltaFrame` gains `attempt`, `start` | Ruling A1 (item 1) |
| `TickFrame` loses `dropped` | Item 31 (ruled) |
| `PlanUpdatedFrame` gains `job_id` | Plan Decision 9 |
| `FeedbackOut` gains `job_id` | The owner's direction on feedback |
| `RunStatusFrame.status` gains `queued` | Schema / public interface rows (the `queued` status) |
| Seven answer models (`TaskAgentTurnOut`, `TurnActionOut`, `TurnDecisionOut`, `AnswerPayloadOut`, `CitedSourceOut`, `PartOptionOut`, `PartProposalOut`) mark optional fields `default: null`; `SseFrame`'s union gains the new frames; the other 22 "changed" schemas differ in descriptions only | No shape change for a reader |
| Not in `openapi.json`: 503 `busy` with `Retry-After`; 429 on the firewall block and on the 11th stream; the `X-Release` header; the SSE comment `: replay.done`; the problem report request loses its end-reason fields | Public interface row (503, 429); plan § 2; item 31 (the problem report) |

#### Auth and secrets

| Change | Covered by |
|---|---|
| The user stream `GET /me/events` and its access rule (a person sees only runs of tasks they may read) | Auth row (S5) |
| Stream access checked again on an access notice | Auth row (B4, OD20) |
| Staging: IAM users for the deployment, three developers and evaluations, with `bedrock:CallWithBearerToken` and invoke rights (`infra/infra/bedrock_identities_stack.py`); opaque names | Auth row (E7, OD15); item 9 (three developers, owner) |
| Both environments: the walker task role gains the deployment's Bedrock invoke rights and `bedrock:CallWithBearerToken` when `bedrock_key_source` is `role` (`policy_atlas_stack.py:573-576`); `AWS_BEARER_TOKEN_BEDROCK` is then not passed from the app secret | Owner rulings of 11 December (staging, third round; production, same day) |
| Worker task role: `ecs:UpdateTaskProtection`, `ecs:GetTaskProtection` on its own cluster's tasks | Auth row ("IAM permissions for task protection") |
| Scheduled function: `cloudwatch:GetMetricData` on `*`, read of the database secret | Auth row ("the scheduled function") |
| Migration task role: get and put the ops database login secret | Production config row ("a small stack for the migration task") |
| SNS topic resource policy (`sns:Publish` from CloudWatch, Budgets, EventBridge, limited to the account) | Production config row (alarms, budgets) |
| `AWSXrayWriteOnlyAccess` on the task role where tracing is on | Egress / dependencies rows (G6) |
| Load-test users with a lifted limit (`scripts/load/make_test_users.py`) | Auth row (H2) |

#### Runtime egress (the running product sending data out)

`raw/egress-grep.txt`. The zero-egress guard
(`backend/tests/evidence_search/sourcing/test_acquire.py::test_acquire_module_has_no_http_client`)
lists the modules that may hold an HTTP client; this task added one.

| New outbound call | Data | Covered by |
|---|---|---|
| `runtime/task_protection.py`: `PUT $ECS_AGENT_URI/task-protection/v1/state`, the container service's own agent inside the task | Fixed body; no project data | Ruling A12 (item 29) |
| `core/otel.py`: spans to the CloudWatch agent sidecar on `127.0.0.1:4318`, which sends them to CloudWatch in the same account | With `model_io` on, prompt and answer text | Egress row for staging (G6, OD18); production by the owner's ruling on OD7, 11 December |
| `ops/scheduled.py`: CloudWatch `GetMetricData` (the account's Bedrock token figure) | None leaves; reads a metric | Production config row ("a scheduled function"); E9, K1 |
| `core/bedrock_key.py`: signs a short-term key locally with `botocore` (no network call of its own) | — | Owner rulings on the key source |
| `stubs/corpus.py`: reads stub documents from an S3 bucket, load-test mode only | Test documents | H1; load-test mode only |
| Staging's Bedrock calls go to the staging account | Model calls | Egress row (OD4) |

#### The project scaffold

| Change | Covered by |
|---|---|
| Root `Makefile`: no change | — |
| `backend/Makefile` `test-fast`: from "skip the ingest file" to `-m "not slow"` | Scaffold change inside the test lanes; the marker is declared in `backend/pyproject.toml` ("slow by nature; run by the full gate only"). Not a gate-table row; the full gate still runs every test |
| New `scripts/load/` (load-test tooling: seed, run, remove, stub profile) | H1, H2, H5 |
| `scripts/prune_unlinked_snapshots.py` moved to `backend/src/policy_atlas/ops/prune_snapshots.py` (run by the scheduled function) | K1 / the scheduled function |
| `scripts/prompt_hashes.json`: 60 prompt files re-pinned | The owner's addition of 9 December (model call sites use the Responses vocabulary, 44bebf65; this reshaped the synthesis tool schema in `section_prompt.py`) and the E5 output caps (owner ruling of 10 December; the caps live in hash-pinned prompt files) |
| `infra/infra/naming.py` and a name prefix through every stack (empty in both environments) | OD17 (a load-test copy in the same account) |
| New stacks `migrate_stack.py`, `bedrock_identities_stack.py`; components `alerts.py`, `monitoring.py`, `scheduled_jobs.py`, `app_tags.py` | Production config row; E7; G1 to G8; K1 |

#### Wording the review must fix (not code)

1. `contract.md` § "Model route" (line 778-780): "No route or prompt change … the prompt hashes
   do not move." 60 prompt hashes moved (the owner-added Responses rename and the E5 caps).
2. Plan Decision 9 does not name the shortlist note route; it was converted as a J1 route
   in the gap work (`601c880dc411`, frames `shortlist.note_written`/`note_failed`).

## Review handoff (step-7/8 inputs)

- **Executor provenance** (all Claude; Codex is at its spend cap, so the second-family review is owed):
  - Phase 0 proofs: `builder` agents; P9, P10 and P18 by the lead.
  - Phase 10 commit group 1 (`infra/` on `task/074-config`): `deep-reasoner`.
  - The rename to the Responses vocabulary (123 files): `deep-reasoner`. Proof that no provider request changed: 153 tests with 295 captured calls equal before and after; 112 of 112 HTTP request bodies equal (one for each route step and variant). 60 prompt files were re-pinned for a changed import, type or docstring that the model does not see; the list is in the scratch folder of the build and the two captures are the evidence that no prompt text moved. One model-facing docstring (`section_prompt.py`, `CaseStudyClaimWire`) was left with the old word on purpose, because changing it would change the schema the model sees.
  - Phase 1 (50 files): `deep-reasoner`. It also edited `api/app.py` (the lifespan uses `build_runtime`; a middleware marks a request as "a person is waiting"), which the plan gives to the lead for wiring; the lead read and accepted it.
  - Phase 10 group 2, both halves (`infra/`, `scripts/deploy.sh`, the deploy workflows, `backend/Dockerfile`): `deep-reasoner`.
  - Phase 2 (the migration, run models, `make openapi-sync` and one frontend line, delegated by the lead for this phase): `deep-reasoner`.
  - Phase 9 part one (`frontend/`, on `task/074-frontend`): `frontend-designer`. It could not load the skill `review-animations` (that skill refuses agent calls); no motion was touched.
  - Phase 3 (queue, lease, fencing, worker loop, every start surface): `deep-reasoner`, with one Opus helper agent that moved 14 test files to the new helpers.
  - **For the review to rule on:** in Phase 3 the timings of `test_an_option_walk_queued_for_the_shared_pool_is_not_failed_for_time` were widened (sleep 4 to 8 s, limit 8 to 18 s), because each option walk took about 8.5 s on the loaded laptop. It checks the same behaviour. It is the timing test that failed under load in every earlier gate.
  - Phase 4 (stop flag, cancel, follow-ons, the three deploy commands): `deep-reasoner`.
  - Phase 5a (`runtime/step_io.py`, `runner.py`, `harness.py`, `option_search.py`, `assessment.py`, the shared Evidence search steps, `core/embeddings.py`, `synthesis_tools.py`, `tests/runtime/step_checks.py`): `deep-reasoner`. Tests whose meaning changed: `test_nothing_updates_a_run_row_between_its_claim_and_its_end` now leaves `run_state` out of the comparison; the extract write-order test checks one transaction and one lock for each document; the fan-out-raise and queued-child tests were renamed to what they now show.
  - Phase 8 part one (`api/streams.py`, `core/tick_store.py`, `core/liveness.py`, `api/routers/sse.py`, `api/app.py`, `conversations.py`, the generated API types, on `task/074-api`): `deep-reasoner`. It changed the meaning of several tick tests in `test_sse.py` (each now starts a live run and writes the hub to the store; two were renamed; none deleted or skipped).
  - Phase 8 part two (`api/model_jobs.py`, `api/turn_lock.py`, `api/turn_text.py`, `api/continuation.py`, the task-agent, check-in, plan and review routes, `routers/sse.py`, the generated API types; one getter in `core/events.py`; on `task/074-5b-j1`, one commit 9d500764): `deep-reasoner`.
  - Phase 5b Evidence search lane (`characterise.py`, `select.py`, `group.py`, `synthesise.py`, `live_citations.py`; 3473ba38, ed30e43f on `task/074-5b-es`): `deep-reasoner`. Narrow gate: `tests/evidence_search tests/runtime` 2,648 passed; mypy, ruff and prompt-guard clean. Tests whose meaning changed: `test_the_summaries_pass_runs_bound_to_the_task_and_the_walk` (patches the pass inside synthesise), `test_each_section_start_publishes_its_number_title_and_sections_done` (keeps only lines that name a section).
  - Phase 5b read queries (`api/read_models/repository.py`, `routers/tasks.py`, `routers/common.py`, `chat_turns.py`, revision `b7d41e0c9a15`; 49a618a7, a00861e6, 1ae8eed2, 6226af7c, 24d211fa on `task/074-5b-reads`): `deep-reasoner`. Narrow gate: `tests/api` 1,319 passed, 3 SSE timing tests failed under load and pass alone; migration and schema tests 173 passed; mypy, ruff, drift-check clean. Commits were not each gated; the final tree was.
  - Phase 5b Theory of change lane (`theory_of_change/draft.py`, `report.py`, `seminal.py`, `check/*`; a855b236, bf8dd5ba on `task/074-5b-toc`): `deep-reasoner`. Narrow gate: `tests/theory_of_change tests/runtime` 1,100 passed; mypy, ruff and prompt-guard clean. No prompt, schema or computed result changed. The agent checked its new connection test against the old `merge.py`: it failed there. No test changed its meaning.
  - Phase 5b Options scoping lane (`options_scoping/**` steps, `reads/*`, `_mark_added_status` in `api/longlist_actions.py`; af70cd2b, 0c84eca2 on `task/074-5b-os`): `deep-reasoner`. Narrow gate on the final tree: `tests/options_scoping tests/runtime` and four `tests/api` files, 1,726 passed, 3 failed under a load average of 200 to 300 (the two option-walk timing tests and `test_component_started_commits_before_the_component_transaction`); the 3 pass alone; mypy, ruff, prompt-guard, eval-check, rules-check, audit-paths clean. The connection tests of steps with parallel workers run one worker at a time, because the checker counts every connection the engine has out.
  - The client for the four 202 routes (`frontend/`: `api/frameBus.ts`, `mutations.ts`, `useRunStream.tsx`, the mock, fixtures; 585e0165 on the task branch): `frontend-designer`. `make frontend-verify-fast`: type check and lint clean; 2,288 tests passed, 28 failed in 17 files, all time-outs under a load average of 230 to 300; each failed file passes alone; drift-check OK. Not seen in a browser. Give-up timers: 3 minutes with no frame for a Task Agent turn, a plan edit and a check-in compile (the compile then reads its result once).
  - Phase 8 part three (the options and Theory of change upload routes, revision `9ec018bbe334`, the label, `job_id` and `message` additions, the caller-only test for live reply text; 386faf3e to d1520dd3 on `task/074-routes3`): `deep-reasoner`. Lane gate: `tests/api tests/core tests/options_scoping tests/theory_of_change` and the ingest schema file, 2,900 passed, 6 failed, all 6 pass alone; mypy, ruff, drift-check, prompt-guard clean. Not proven: why `test_the_round_trip_drops_everything_and_ends_queued_walks` failed once in that run (the new downgrade refuses while a job of a new kind is pending; a job left by another test on the same worker would do it).
  - The client for the last two 202 routes, the reply's step label, `job_id` and failure messages (`frontend/`; d46ff701 on the task branch): `frontend-designer`. `make frontend-verify-fast` green: 2,327 tests in 167 files, type check clean; drift-check OK. Screenshots of the label in mock mode only (fallback fonts). Not run against the real backend.
  - A test-only root cause (91c6993a, `deep-reasoner`): the Theory of change rerun test compared two tasks whose stub documents ranked differently (random titles, hash vectors), so one step picked 19 or 20 documents; the test's embedder now gives one vector. It was unstable before the join (4 of 6 runs on the lane's own branch). The same commit leaves `live_tick` out of `task_rows` (the lead's change).
  - The lead changed the downgrade of revision `9ec018bbe334` (4117c66a, 46520481): it drops the jobs of the two new kinds, pending ones too, and no longer refuses. **Correction:** the lead made this change on a wrong reading of the join's gate (5,953 passed, 11 failed): the ten failing migration round-trip tests did not fail on this revision. The log's message, read in full after the next gate (5,994 passed, 12 failed, the same ten), is `refusing to downgrade 9127f849697f: 1 task row(s) … carry 'theory_of_change'`: a test leaves a Theory of change task behind, and the older revision's downgrade refuses. The change to `9ec018bbe334` stays (a pending job could block a round trip in the same way), but it fixed none of the ten; the leaking test is in repair.
  - Phase 9 part two, the visible states (`frontend/`; 7e636608, 06531998, e9721d49, 0cb34e82, 7e8a49eb, d322d9b2 on `task/074-fe2`, joined as 856b530e): `frontend-designer`, with its own polish round in mock mode (screenshots at 1280 and 400 wide in the scratch folder; the annex's Polish log). `make frontend-verify-fast` under a load average of about 290: type check clean, 2,351 passed, 2 failed: one ops-view time-out, and `ArtefactView.publicView.test` "renders the theory from the public reads only", which the agent says also fails at its base commit (to check at the join's gate). Commits 3 to 5 were gated on one snapshot of the tree. Built: states 1 to 6, 8 (but the Theory of change review), 9 to 14, 16's status word; nothing to build for 15 and 17. **Not built: state 7, and states 4 and 5 after a reload or in a second tab**: the run read does not carry the stop flag or the end reason (Phase 6 adds `stop_requested` and `end_reason`); the lost review (its end frame carries no code).
  - The leaking test (22be239b, `deep-reasoner`): `test_upload_toc_theory_write_grade_colleague_403_outsider_404` (new in this task) seeded a Theory of change task and never deleted it; the refused upload makes no run, and the downgrade of `9127f849697f` refuses while such a task exists, so the ten migration round-trip tests on the same test worker failed. Reproduced with that one test before a migration test. The sibling `test_add_option_write_grade_…` left an Options scoping task in the same way; both now delete their task. A scan of `tests/api`, `tests/stubs`, `tests/scripts` and the rerun files on one database left no other such row. Not scanned: `tests/runtime`, `tests/ops`, most of `tests/options_scoping` and `tests/theory_of_change`.
  - **Open, stream tests:** `test_sse_source_notes_stream_and_a_reconnect_gets_them` timed out once in a full gate; cause not found (notices are off there; no worker; no failed tick write logged; a write dropped for a lost fence is logged at INFO only and was not ruled out). In a one-database scan three more failed: two `test_sse.py` time-outs of the same kind, and `test_streams.py::test_a_new_event_reaches_a_stream_after_its_notice_and_nothing_is_read_between`, where a read of the Task Agent's pending reply text happened between notices. The last may be a real cost of the live reply text (a read on each stream wake-up) against "a stream reads only on a notice"; to examine before the exit gate.
  - Three timing tests rewritten, on the owner's word (c2691a63, `deep-reasoner`; test code only, no seam in product code): the two "option walk queued … is not failed" tests now set the waiting child's stored start time back and wait until the join has checked once (a spy counts the join's reads; nothing sleeps for a result); the width test counts searches inside the stubbed call and releases them by an event. This removes the Phase 3 widening (sleep 8 s, limit 18 s) that was flagged for review. Proof: 20 of 20 alone and 5 of 5 under 16 load processes, for each; each fails when the product rule is broken on purpose (the child's start not reset at open; a waiting child timed; a pool one too wide). Not caught by them: a deadline kept in the join's own clock (that needs a clock seam). Still on real time in the same files, listed for a later test-suite task: `test_a_child_that_waited_past_its_deadline_in_the_pool…` (1 s sleeps against 1.6 s), `test_the_join_timeout_marks_stragglers_interrupted`, `test_a_walk_that_ends_before_its_join_interrupts_its_children`, `test_the_classify_slots_bound_every_walk_together`, and two that wait on a 1 s limit.
  - Phase 7 (`core/limits.py`, `core/token_day.py`, `core/output_caps.py`, `core/tracing.py`, `core/openai_client.py`, the pacers, `runtime/walk_pool.py`, `runtime/process.py`, one function in `runtime/worker.py`, one branch in `api/run_queue.py`): `deep-reasoner`.
  - Phase 6 (`runtime/runner.py`, `continuation_state.py`, `step_io.py`, `worker.py`, `option_search.py`, `assessment.py`, `api/run_queue.py`, `core/db.py`, the run read models, `tests/runtime/resume_harness.py`): `deep-reasoner`. Tests whose meaning changed: the resume-on case of the old take-over test is gone (that run now resumes); the test is `test_with_resume_off_a_run_whose_worker_died_is_interrupted_by_the_claim`.
  - The client for the stop, the end reason and the resume label (`frontend/`; b42f4314, 71f5b39a, 06941df6): `frontend-designer`. Lead rulings: the sentence for a run interrupted too often also shows in the run's trace on the Agent tab (the annex's banner is on the Result tab, which the app locks for an interrupted run, so nobody would see it); "You stopped this run." shows to the owner only. Open: a tab already open learns of a stop only at its next refresh of the task (the server sends no frame when a stop is asked). **The screenshots of the states no longer exist** (the lead removed the lane's worktree with its gitignored folder, and the first set was in a scratch folder that is gone); to make again before the owner's polish pass.
  - Phase 11 (`core/metrics.py`, `core/otel.py`, `core/logging.py`, `core/events.py`, `core/tracing.py`, a few lines in `api/run_queue.py`, `api/app.py`, `runtime/worker.py`, `process.py`, `runner.py`, `worker.py`): `deep-reasoner`. No new dependency (the OpenTelemetry packages were already installed).
  - Phase 10 app side (`runtime/worker.py`, `runtime/stops.py`, `api/run_queue.py`, `policy_atlas/worker.py`, `ops/scheduled.py`, `ops/prune_snapshots.py`, `infra/`, `scripts/deploy.sh`, `backend/Dockerfile`): `deep-reasoner`.
  - The follow-up to Phases 7, 10 and 11 (`core/otel.py`, `core/tracing.py`, `core/openai_client.py`, `core/metrics.py`, `core/events.py`, `core/limits.py`, `runtime/walk_pool.py`, `runtime/worker.py`, `api/run_queue.py`, `tests/ops/support.py`; on `task/074-obs2`): `deep-reasoner`. It also made the two `pa_ops` test files unable to collide (a lock in the server's shared database; 20 of 20 runs green).
  - The measurement of output sizes for E5 (`research/e5/`, gitignored): `builder`. 1,451 read requests to our Langfuse; numbers only, no trace text written. The lead set the caps from it (`research/e5/proposed_caps.json`); a `deep-reasoner` applies them.
  - The accepted spec changes SC1 to SC10 with a line in `docs/specs/log.md`, as-built amendments at the end of ADRs 0054 to 0058, and four fixed entries removed from `docs/deferred.md` (3c22bfec, ccd1b34b, 4ceda6fd on `task/074-specs`): `deep-reasoner`. `make okf-validate`: 217 concepts, 0 violations. Each spec sentence was checked against the code; no test was run.
  - The merge of `dev` and the fit of in-app feedback to the new architecture (`task/074-devmerge`): `deep-reasoner`.
  - Four feedback pieces moved to the new architecture, on the owner's word (183e1861, 11980522, 07d6fbbc, e966bc74 on `task/074-fb`): `deep-reasoner`. (1) The missing-paper lookup is a stored job (`paper_lookup`, revision `1b51b9fd11ee`, compatible; downgrade drops its jobs): the route still answers 201 with the record (one route serves every feedback kind) plus a `job_id`; frames `feedback.paper_resolved` and `feedback.paper_failed` carry ids only and the reporter reads the answer with `GET /feedback/{id}`; the thread pool, the 1.5 s wait, the browser's 2 s poll and 30 s give-up are deleted; a failed lookup is now a failure frame, and the record stays pending as before. (2) The follow-up read takes one task and runs one fixed set of queries; the every-task form is deleted; the one-task form stays because the output page calls it; the "shown" mark's body is now `{task_id}`. (3) The problem report stores, emails and shows the end reason and whether a stop was asked. (4) The analytics client is built at each process's start and installed (`posthog_ai.install`), flushed on the stop path; the lazy start from the environment is deleted; the local CLI now has no analytics client. Gate under a load average of about 245: backend `tests/api tests/core tests/ops` 2,463 passed, 1 stream time-out that passes alone; mypy, ruff, prompt-guard, audit-paths, drift-check clean; frontend type check and lint clean, tests not green in one run (34 time-outs; in batches all pass but 4 `PeopleView` time-outs in an untouched view). Also fixed: feedback's test clean-up left screening rows that broke two migration round-trips. Not seen in a browser.
  - Step 5c: four reviewers (`deep-reasoner`, read-only). Fixes: the frontend clean-up (`frontend-designer`, 6 commits on `task/074-s2`: one table of run statuses keyed by the generated union, `awaitJob`, the generated user-stream frame, `noteRefusal`; and a real fault: the Theory of change result view hid the report of a run handed back to `queued`). One retry loop and one run end (`deep-reasoner`, 7 commits on `task/074-s1`; only the first commit and the final tree were tested, the commits between were cut from one tree). The event number at commit (`deep-reasoner`, after a read-only study with a prototype by another `deep-reasoner`).
  - Phase 12 (`backend/src/policy_atlas/stubs/`, `scripts/load/`, two lines in `api/deps.py`, on `task/074-load`): `deep-reasoner`.
  - After the first rubric evidence check (11 and 12 December), all Claude: the queue, resume and deploy tests with two product fixes (`task/074-x1`), the cut-and-run-again tests, the restored assertions and the hub's dead coalescing removed (`task/074-x2`), the shortlist note job and the review's failure signal (`task/074-x3`), the Bedrock key from the task role (`task/074-key`), fair walk pools, the token counters' words and the run-row check (`task/074-f1`), the second merge of `dev` and the step signatures (`task/074-dev2`), the last tests, the frontier floor, the declared metric dimensions, the runbook's signal map and the ADR amendments (`task/074-g2`), the accepted spec sentences (`task/074-specs2`): `deep-reasoner`. The Agent tab's wait reason, the removed Result-tab sentence and the unavailable view (`task/074-fe4`): `frontend-designer`. The two rubric evidence passes, the link-label join investigation and the local end-to-end run: `deep-reasoner`, read-only. The index plans: `builder`. By the lead: the task filter of `child_acquired_total`, the `Team` tag, the budget, production's tracing config and its test, the `stream_limit` spec line, the screen reader's waiting line, the load script's reconnect with its test, the deployment guide's section on model-call limits, the nine output caps, and this record.
- **Actions by hand that the build needs** (each a named exception of the contract unless marked):
  - Store the alarm address in Parameter Store (`/policy_atlas_v3/alerts/email`) in each account before the config deploy; without it the network stack's deploy fails. Then confirm the subscription email and send a test alarm.
  - Make one Bedrock key for each developer identity and for the evaluation identity on staging (`create-service-specific-credential`, 90 days). The staging and production SERVICES need no key made by hand: each makes its own short-term key from its task role (owner's ruling, 11 December). Order at the deploys: deploy staging; see `bedrock_key.renewed` at the first model call of each process and then a second one (a renewal, up to 12 hours later) with model calls still answering; only then deploy production. To switch one environment back: check that its secret still holds a valid `AWS_BEARER_TOKEN_BEDROCK`, remove `bedrock_key_source` from its block in `infra/pa_config.json`, deploy that environment.
  - Reboot staging's writer once, so its new parameter group applies.
  - The DevOps engineer adds rights to the GitHub deploy role: application autoscaling (register and describe scalable targets), reads of ECS service deployments and tasks, `ecs:RunTask` on the migration task definition with `iam:PassRole` for its roles, and a read of the new Parameter Store name. The list is in `infra/DEPLOYMENT.md` § 4.
  - Before the load test on the copy (Phase 14): a counts file with production's row counts in the shape of `scripts/load/seed_counts.example.json`; the copy's sign-in pool with `sign_in.mfa: "off"` and an app client that allows `ALLOW_ADMIN_USER_PASSWORD_AUTH` (copy only); a database or server name that carries the copy's prefix (through the tunnel it does not, so the seed script refuses); a documents bucket that carries the prefix and that the ingest function can read through the network's S3 endpoint (a bucket policy, not yet in `infra/`).
  - Production traces with prompt and answer text (owner's ruling, 11 December). Before production's first deploy with tracing on, in the production account: turn Transaction Search on (`aws xray update-trace-segment-destination --destination CloudWatchLogs`), set the retention of the log group `aws/spans`, and check who can read it. The check of the privacy notice and the data protection record for the stored text is the owner's.
  - Convert the five Averta font files to `woff2` and upload them to each environment's fonts bucket (the owner confirmed the licence covers web use).
  - When a model-call limit is set for a tier: at least the tier's floor times the largest number of processes (`infra/DEPLOYMENT.md`, "The limits on model calls").
  - Not in the contract's list: three log groups of CDK helper functions in each account have no retention period, and no stack owns them. Set by hand, or leave (a few KB).
- **Flagged deviations** (each resolved inside the plan's own decision; none changes a contract shape):
  - Decision 4 (P1): `run_state` also holds the "run unattended" switch and the walk's current plan id and version. `build` reads the plan from the stored id, because the row's `plan_id` is never updated after an amendment.
  - Decision 6 (P15): the limiter's order is "the task with the fewest places held first, then turn order", not turn order alone.
  - Decision 2 (P12, P20): the claim re-judges the 90 s rule just before its commit; its lease test is a `NOT EXISTS` subquery; the claim and the cancel lock the run row `FOR NO KEY UPDATE`; a cancel takes the task row before the run row; the heartbeat reconnects on a fresh connection and the rule counts completion times.
  - Decision 8 (P4): the notice is sent inside the event insert statement; the listener's ping has its own timeout and drops the connection when it passes.
  - Decision 7 (P19): the retry layer also classes a throttle that arrives inside a stream (`openai.APIError` with a rate-limit code, or a rate-limited `response.failed`) and retries it when no text has reached a user.
  - Decision 10 and Phase 8 (P16): stream routes end on a process-wide shutdown event set at the stop signal; the graceful limit stays as the backstop.
  - Annex § 1.3, `toc_judge`: counted hashes are written for each link, not at the end.
  - Phase 8: the 5 s lock wait is set on every connection a request takes (`lock_timeout`), not on the event append alone, because a request first waits on the task-row lock. The user stream's `run.status` frame is its own model (`UserRunStatusFrame`, no `sequence`), outside the frame union. A user stream with no active run sends `: replay.done` at once. Gzip is applied to `application/json` only, so the chat and agent streams are not held back. Ticks reach a browser every 0.5 s (the store's write period), not every 0.1 s as today. A crashed worker's tick rows stay until its run ends; the reader hides them. The chat-cancel test simulates the second process in one process.
  - Decision 2 against Decision 3 (Phase 5a): Decision 2 says nothing updates the run row between claim and end; Decision 3 keeps the slot counts in `run_state` on that row. As built, the walk's own step ends write `run_state`; nothing else writes the row.
  - Annex § 4.2 against C4 (Phase 5a): the assessment ceiling is counted from each child's own start, not from the parent's stage start, so a child that waits for its pool is never timed out.
  - Phase 5a: a converted step saves its items after its calls return, not as each call finishes (a write while other calls are in flight would hold a connection). Ingest adopts rows an earlier try sent out only when the queue is outside the process. `RUN_STATE_VERSION` is 1. A new timing test, `test_an_option_walk_queued_past_the_whole_wait_then_run_inside_it_is_not_failed`, is sensitive to machine load like the existing one.
  - Decision 9 (Phase 8 part two): the Task Agent turn lock is keyed by the task, as the decision says, not by the conversation. The reply text so far is kept in the pending transcript row's `reply` column, written at most every 0.25 s with an ids-only notice; each `agent_turn.delta` frame carries the whole text so far and goes to the caller only. Jobs run on their own pool of 16 threads in each API process. A lost job is failed with code `lost` by a sweep in every API process. A lost Theory of change review sends only `reviewing: false`. If a process dies between the end of a turn's row and its `agent_turn.completed` event, no frame is sent; the browser's own timer covers it.
  - Annex § 1.1 (Evidence search lane): the whole report (artefact, blocks, citations, result) is one item write when the report calls have returned, before the summary pass, not at the step's end; the summaries are the end write. So a cut during the summaries does not pay for the report again, and the rerun reuses the saved report. "Skip by walk" for characterise, select and group is left out: their result commits with the slot's close, so a later try is always a new slot. After a cut that follows the saved report, the rerun's usage totals count only the summary calls. To do at the join, in `runtime/runner.py` and `harness.py` (frame files the lane could not edit): delete the now dead `_write_synthesis_summaries` branch and the `blocks_written` failure payload.
  - D9 as built: findings page 6 queries (7 with a group filter), paged in SQL over both finding tables; task list a fixed number of statements (was 23 for 5 tasks and 75 for 20). Indexes kept, from laptop plans: `ix_iof_task_created` and `ix_icf_task_created` on (task_id, created_at, finding_id): page 1 from 1,425 buffers to 326, index-only scans. Dropped: the candidate on `capability_run` (never used by the plan). The archive route's deadlock of `deferred.md` no longer exists (the queue removed the dispatch lock); a test pins the lock order. `options_scoping/assess/store.py` `shortlist_awaits_review` has no caller now: delete at the join if the Options lane did not.
  - Annex § 1.3 (Theory of change lane), lead rulings: (1) the judge keeps one change event for each step, written at the step's end, not one for each link; Undo works on user edits only and History shows one line a step; a cut loses the before-states of links saved before it. (2) The judge and the figures step save each item in its own short transaction as its call returns, while other calls are in flight, because the canvas colours each link as it is judged; no connection is held across a call. (3) A step that finds its work saved returns a summary with fewer counts. (4) A write handed to the step's end that fails goes to the runner's backstop, not to the caught-failure path. Not tested: a cut after the Crossref abstracts are saved (live mode only; the write is safe to repeat).
  - Annex § 1.2 (Options scoping lane): steps that save at their end have no "skip if saved" check (a cut before the end commit saves nothing; after it the slot is closed); steps that save before their end (longlist, longlist_status, constrain, shortlist, measures_ledger, the reads and the analyst papers) skip saved work on a rerun. The report writer builds the artefact in memory and hands it to the step's end, after the summary-judge calls. Open after this lane, for the frame's owner: **D5** (a retry after a lost deadlock in the frame's short write: `StepIO.write` has none; the step end has one through `retry_transaction`, with 5 tries, not 3); `inherit` still runs on one transaction (no slow work; its wrapper is in `harness.py`); the shortlist note refresh route in `api/routers/longlist.py` still holds a row lock through its model call (the lane split `write_shortlist_note` so the route can be converted).
  - The client for the 202 routes, open: the step label under a Task Agent reply (for example "Drafting the plan") is gone, because the new frames carry none (a visible regression; the backend adds a `label` to `agent_turn.delta`, in work). The first `plan.updated` after a 202 is taken as that edit's result until the frame carries its `job_id` (in work). Failure frames carry a code only, so some failures show generic words (the backend adds the old message, in work). A `lost` job shows each surface's existing generic failure; words of its own are in the design annex, which the owner has not seen. A retry of an old failed turn in the first 2 seconds after opening a task could be ended by the old failure frame in the replay (not guarded).
  - Decision 9, the last two routes: `POST /options` answers 202 `{job_id}`; frames `option.designed {job_id, option_id}` and `option.design_failed {job_id, code, message}` (the plan gave the failure frame an `option_id`; no option exists when a design fails). The upload answers 202 `{job_id, upload_id}`; frames `toc.upload_read` and `toc.upload_failed`. Revision `9ec018bbe334` widens the job kinds to `option_design` and `upload`; its downgrade refuses while such a job is pending and deletes ended ones. The reply's step label is worked out by the stream from the task's capability (no column) and sent with empty text before the first text. Failure frames carry the old error's message, null for `lost`; a compile failure now carries `already_answered` or `confirm_expired` where it carried `model_failed`.
  - The client, proposals not built: the upload's planner turn is sent by the browser after the read frame, so a tab the stream cannot reach for 3 minutes shows `lost` though the diagram was read (the server could send the turn itself); `option.designed` carries only the id, so each add costs one more read; an add the client gave up on may still land later.
  - Decision 6 as built (Phase 7): the limiter (`FairLimiter`) is in `core/limits.py`, not `runtime/walk_pool.py` (`core` cannot import `runtime`). It gates at the shared call seams (`traced_attempts`, `with_model_place` for streams, a fallback in the Responses request, the embedding requests), not through one `fan_out` helper, so a thread that waits for a place is held. A call keeps its place across its attempts and throttle waits; the chat and Task Agent streams hold it for each attempt only. A process's share is the limit divided by the live processes (API and worker both counted), never below the widest call site of the tier (the plan's rule; contract B6 says 1). The widest sites are a hand-kept table (`fast` 48, `standard` 16, `frontier` 16 as a guess, `embed` 8; since the gap work `embed` reads the route's pool width, 12 on Bedrock, and `frontier` is 1). The plan's start check against the largest worker count is not built (the app has no setting for it). Decision 13: the guard opens when there is no cap, no row for today, or a figure older than 20 minutes; else while the day's weighted tokens are at or below cap × 0.85. Stub run alone, laptop: 1.65 s with the limiter off, 1.69 s on (Phase 0 baseline 10.8 s; the drop is from earlier phases).
  - Decision 4 as built (Phase 6): `run_state` version 1 holds `slots`, `retries`, `outcomes`, `flags`, `completed`, `follow_on`, `agent`, `unattended`, `plan`, `joins`, `boundary` (the after-step boundary still to run; a run taken over with one runs it first) and `parked`. The stored plan is used only while the walk is not paused; a paused walk goes on with the task's latest approved plan, because an answer can amend it. Child lists are read from each fan-out's record, not from the child rows alone (rows cannot tell the three Theory of change fan-outs apart). A run past three take-overs ends `interrupted` with reason `resume_limit` (contract A10), read as `end_reason: resumes_exhausted`. The parity test kills the holder just after each step's end commits, for every boundary of five chains with their children, and compares the built state and the final rows; left out: `scope_context` beyond the keys the walk opened with, and the counts of `run.resumed` and of `run.opened` for a walk opened again.
  - Resume faults found and fixed in Phase 6: a deadlock between a reopened run and its children (the reopen no longer updates the run row); the second and third Theory of change fan-outs found nothing to do on resume; tries used by an earlier worker in the same slot were not counted; `run.resumed` could lack a stage.
  - D5 as built: `StepIO.write_item(fn)`, a callable short write that is tried again on a deadlock or a serialisation conflict (3 tries, random wait). Only the Theory of change figures save uses it; the other 21 item writes keep the `with` form, which cannot repeat its body. The step-opening write has no retry. So D5 holds for one site and for the step ends (5 tries), not for every short write.
  - D7 as built: connect 10 s, lock 60 s (5 s for a request), idle in a transaction 10 minutes. The contract fixes only the 10 minutes; the other two are the builder's values.
  - Phase 11 as built: metrics are one JSON line each on standard output (CloudWatch's Embedded Metric Format), only when `METRICS_NAMESPACE` is set. `RunsFinished` is published from the one event append, on commit, for every way a parentless run can end; the publish fires just before the database commits, so a commit that itself fails is still counted (marked as a shortcut in the code). `RunsWaiting` and `RunsPerLiveWorker` are published by every process from one query of the whole deployment; the alarms read Maximum and Average, so copies do not add up. The trace id of a run is its run id, so nothing is stored for it and a resumed run writes into the same trace; the start request's own trace is not linked to it. Prompt and reply text go on model-call spans only, only with `TRACE_MODEL_IO`, and only when Langfuse is on (the text is copied from what Langfuse is given), cut at 60,000 characters. The spans use a private provider, so Langfuse's own traces are unchanged. No model-call span for embeddings and `traced_call` sites. G7 parity (note in `research/G7-parity.md`): carried: a trace for each run, model, tokens, user id, prompt version, text with the setting; missing: cost, scores, sessions, the shared call id across retries, cached and reasoning token counts, error messages. Not checked: a real exporter; that the tracing service accepts a run id as a trace id; that CloudWatch takes the lines in.
  - Decision 10 as built (Phase 10 app side). **Before any stop signal:** every 10 s a worker looks for a live worker of a higher release; when it finds one it stops claiming, marks itself draining, and keeps its ECS task protected until the drain time ends (1,800 s production, 300 s staging); then it flags its runs for the deploy and lets protection lapse; with no newer release for 60 s it claims again. This detection was in the decision but built nowhere before. **On the stop signal:** the worker claims nothing, flags its runs, keeps its heartbeat and waits up to 90 s (the builder's value; the container has 120 s) for each walk to reach its step end; a walk that sees the flag hands its run back to the queue whole (resume on) or ends it interrupted (resume off); children leave their rows as they are and the next worker takes them as found; a run still inside a step after 90 s is given up at once, and another worker takes it as a crash resume, so that step and its model calls repeat. The API image runs with a 100 s graceful shutdown. A deadlock between handing a run back and a child that ends its step was found and fixed (append the event first, update the run row last); the cancel and interrupt paths are being checked for the same order.
  - Decision 13 as built: the scheduled job reads `AWS/Bedrock` token metrics for the account from midnight UTC, weights them (input + cache write + 10 × output) and writes today's row; the guard is on from the first deploy, and a missing or stale row lets runs start. Staging's cap in the config (600 million) is larger than production's (310 million): as the config holds them; for the owner to confirm.
  - G3 and G5 completed by the follow-up. New metrics, none on the dashboard or in an alarm yet: `provider.call_seconds`, `WeightedTokens` (by tier), `pool.wait_seconds`, `pool.held`, `RunsStarted`, `RunsRunning`, `RunsResumed`, `model.calls_at_cap`. The token weights have one home (`core/token_day.py`); embedding calls do not add to `WeightedTokens`. The start line is `run.claimed` and a new end line is `run.ended`; both carry the run, the task, the opaque user id (`started_by`), the capability and the entry point. A call that ends at its output cap already failed as a cut answer in one place for every seam; it is now also logged and counted there. The trace flush has 5 s at shutdown, after the worker's 90 s.
  - Lock orders, checked with two-connection probes, no code change: under the task lock (`FOR UPDATE` on the task row) a parent that ends a tree and a child that ends its step can deadlock through the task row and the event number, in a small window; Postgres detects it in about 1 s, the victim is the child's write, and that write is tried again. The earlier fix in `release_for_deploy` narrowed the window and did not close it. `_finish_run` for a parent with live children has the run-row cycle too, with the same outcome. A real fix changes the task lock to `FOR NO KEY UPDATE`, a lock every API write takes: owner item 28.
  - Step 5c, one retry loop (`runtime/fencing.py`): errors are classed by SQLSTATE: a deadlock or serialisation failure is a conflict (tried again at once, at most 3 tries, the contract's number: it was 5 until the gap work); a lock time-out is tried again at most 3 times; a lost or refused connection is "unreachable" (waited out up to 900 s); anything else is raised. Before, a deadlock was classed as unreachable. Every item write of a step is the callable `io.write_item` (22 sites converted; the `with` form is deleted); bodies that changed Python state were made safe to run twice. This closes owner item 24. Not converted: `fenced_connect` and the ingest and embedding code behind it (`with connect()` blocks; about 170 sites), and `StepIO.ingest_connect`. A unique violation left over from the old event-number loop is now raised at once (the event-number change removes that case).
  - Step 5c, one run end (`api/run_end.py::end_run`): every end path calls it (the runner's finish, cancel, the interrupt of a tree, the resume limit, take-over, the cut of a child, the confirm-plan and abort ends). It updates the row only while it is active, appends the end event, fails an assessment walk's unfinished rows, closes the Task Agent conversation where the rule says, runs the follow-on, queues the waiting checks, and after commit ends the live-progress hub's memory. Intended change: a run that ends by cancel, interrupt, the resume limit or take-over ends its live progress at once (in the process that ends it). The long-transaction step path is deleted (`appraise` is one item write); `mark_interrupted_best_effort` is deleted.
  - Step 5c, the event number at commit (`core/events.py`): `append` buffers the event on its transaction; one `commit` listener on every engine locks the task and run rows the events point at (`FOR KEY SHARE`), takes a per-task advisory lock, numbers the events in one block, inserts them with their notices, and then, if there are after-commit callbacks, issues COMMIT itself and runs them (Core has no event after COMMIT); a failed write rolls the connection back itself. Savepoints cut the buffer back. `events.read` and `read_for_run` include the transaction's own unwritten events; a raw query on `event_log` in the same transaction does not. Proof from the study: with this week's three site fixes reverted, the old scheme deadlocks again and the new one does not; about 30 two- and three-connection cases; a stress run (old scheme: 9 of 12 writers died after 32 tries; new: 932 events, no gap, no skip). Deleted: the 32-try loop, its metric, its settings. Behaviour changes: an event's reference error shows at commit, not at `append`; numbers follow commit order and `occurred_at` is the commit time; a task rename is no longer blocked by a walk's open transaction; the 5 s request lock wait now covers the task lock only. The task lock stays `FOR NO KEY UPDATE` (a second deadlock, through the event's foreign key to the task row, is independent of the number). Closes owner item 28 and the entry at about line 1079 of `docs/deferred.md` (not yet removed). Product readers changed to count unwritten events: `theory_of_change/store.py::next_code`, `review.py::report_stale`, the runner's failure backstop, the take-over's cut stages. **Not checked: raw `event_log` reads after an append in one transaction on paths no test runs** (found by a logging plugin over the fast suite only); a static audit is in the clean-up brief. `docs/knowledge/event-log-sequence.md` still describes the retry scheme (step 8 rewrites it).
  - Step 5c, the backend clean-up, things to know: the person's chat-turn lock key changed (a namespaced key); during a rolling deploy an old and a new process do not exclude each other on it, so a person's cap of pending chat turns could be passed by one for that window. A job's work now runs in a copy of the request's context, so its trace spans are children of the request's span, and the plan-patch and paper-lookup jobs gain the trace user id. A run status notice names the owner only for a parentless run, and wakes the workers only on `run.queued`, `run.finished` and `run.interrupted` (a child's end still wakes them: it can free capacity). The walk runtime closes itself in reverse order of start-up (share-refresh thread, tick writer after a last flush, the flushes, the engine); the old walk thread pool is gone (`RUN_EXECUTOR_MAX` stays: the worker cap and ceiling default read it). Every advisory lock key comes from `core/advisory_locks.py`, which states the lock order once; run statuses are grouped once in `core/run_status.py` with a drift test against the table's check; "runs held under a live lease" is one definition in `core/claims.py`. Left as found: task and item markers in the docstrings of `runtime/scoping_plan.py` (they may reach a model as schema text; changing them would be a prompt change). Found and not acted on: the hub's coalescing and flush machinery has no effect now that the tick store writes the held tick at once; `tests/ops/test_ops_environment.py` failed 5 tests once beside `tests/api` and passes alone and in both full gates.
  - Decision 6 and 7: the model tiers are the route file's names (`fast`, `standard`, `frontier`) plus `embed`, not the plan's `mid` and `deep`.
  - Decision 7: the throttle budget of 90 s is not shortened by a step's request timeout (`timeout_s` in the route file is the limit of one request). The plan's sentence "where a step's timeout is shorter than 90 s the wait ends with it" would have given most steps 60 s, under the contract's "at least 90 s".
  - Phase 1 left as they are: the fetch cap (set in `infra/`, read by no app code); the Bedrock embedding throttle loops; the clustering repair's resend of a failed batch; the Theory of change review's budget (it becomes a job in Phase 8).
  - Decision 10: every deploy rolls the workers (owner item 13). In worker mode `in_process` the worker service keeps a template count of 0 and the API deploys stop-then-start; the API's pool stays 15 + 10 until the load test sets it.
  - The contract between the deploy script and the backend: `python -m policy_atlas.worker` and `--healthy`; `python -m policy_atlas.ops.deploy_stop --wait <seconds>`, `deploy_resume`, `takeover`, each run in the migration task's container with only the database settings; `compatible_with_previous` in each migration file; a session-level advisory lock in `backend/alembic/env.py`; the metric `RunsPerLiveWorker` published also when it is 0.
  - § S3: the firewall's 429 answer uses the existing error envelope with a new code, `rate_limited`, and `Retry-After: 300`.
  - K1: the "snapshot pruning" is the existing script that prunes unlinked document-store rows after 90 days, not database snapshots. The scheduled function runs from the backend image (it needs the Postgres driver), with its handler in `policy_atlas/ops/scheduled.py`.
  - G6: Transaction Search and the Omni space stay hand actions on staging: both exist there already, made by hand, and a CloudFormation create would collide (one for each account and region). The CloudWatch agent's config uses the long-standing OTLP form.
  - G2: the alarm "API has no tasks" fires during every full-stop deploy.
  - Plan § 3: `live_tick` and `model_job` delete with their walk or task (ON DELETE CASCADE), because the two task-removal scripts delete those rows and do not know the new tables. The revision adds 14 indexes: P13's 12, the unique rule and the claim scan.
  - Decision 10: the migration lock is a session-level advisory lock in `backend/alembic/env.py`, not a transaction lock: each revision runs in its own transaction, which would release a transaction lock between revisions.
  - Access triggers: on `task` for `owner_user_id`, `org_id`, `visibility`, `is_public` and `status`; on `app_user` for `org_id`, `is_admin` and `deactivated_at`. No other table decides who may read a task. No access check reads `deactivated_at` today.
  - Until Phase 3 lands, a start that races another start answers 500, not 409: the database now refuses the second run and the start route does not catch it yet.
  - Until the browser states are built, a `queued` run shows the word "Not started" (the status word falls through).
  - Phase 9: a public task view has no stream, and data under a task is now fresh until the stream marks it stale, so a public view no longer refreshes on focus. The reload for a newer release is blocked by any editable field that holds text, a filled search box included (it leans safe).
  - Phase 3: the settings are `WORKER_MODE` (`in_process`), `RUN_RESUME` (0), `LEASE_SECONDS` (60), `HEARTBEAT_SECONDS` (10), `CLAIM_SCAN_SECONDS` (15), `CLAIM_STREAK_SECONDS` (90), `RUN_EXECUTOR_MAX` (2; now the cap for one worker), `RUN_CEILING` (the worker cap by default), `STEP_END_WRITE_WAIT_SECONDS` (900), `RELEASE` (0), `DRAIN_SECONDS` (300).
  - Phase 3: a lost fence raises `FenceLost`, a `BaseException`, so a walk's own `except Exception` cannot swallow it.
  - Phase 3, open until later phases: follow-ons are queued after the walk before ends, not yet in the same transaction (Phase 4); a step's own transaction still wraps its slow work, so during an outage the step fails and only its end writes wait (Phase 5); the chat verb *add* now runs through the general walk body; a lost run's `queued` or `paused` children are not ended by the interrupt helper (Phase 4 and 5a).
  - Phase 4: child rows of a walk are written `queued` at the fan-out (the plan put this in Phase 5a; the stop flag needed it). The Theory of change Stop now calls the cancel; its own event and check are gone. `deploy_stop` flags parentless runs only; children stop with their root. A walk that raises outside the runner still ends only its own row (an existing test asserts it); lost and cancelled runs end the whole tree. The three commands read only `DATABASE_URL`. The "confirm plan and build longlist" path opens the longlist from the route as a user start, not as a follow-on.
  - Faults in today's resume path that Phase 6 must fix, found by P1: a resumed walk always gets the watch agent, even when it started without one; resume never sets `scope_context` (a resumed Theory of change walk would raise at `runner.py:1072`); a child's parent id is not rebuilt, so a resumed option walk would skip its cut-off check; `follow_on` is dropped on resume.
- **Knowledge candidates:**
  - A notice sent as its own statement costs about 40% of a small transaction; inside the insert statement about 5%. Postgres takes one database-wide lock for notices at commit.
  - A `FOR UPDATE` on a parent row waits behind a child insert's foreign-key lock; `FOR NO KEY UPDATE` does not, and still conflicts with `FOR SHARE`.
  - A claim that joins to the worker table with `FOR UPDATE` locks worker rows and stalls heartbeats; use a `NOT EXISTS` subquery.
  - Langfuse registers the global OpenTelemetry tracer provider; any exporter added later receives prompt text unless Langfuse gets its own provider.
  - uvicorn runs the lifespan's shutdown only after connections close, so open event streams block it until the graceful limit.
  - A throttle inside a stream arrives as a plain `openai.APIError`, not `RateLimitError`.
  - The local Postgres allows 100 connections by default; parallel suites and agents need more (raised to 400 on this laptop on 10 December).
  - `log_lock_waits` and `deadlock_timeout` are instance parameters on Aurora PostgreSQL 17, not cluster parameters.
  - `aws ecs wait services-stable` hangs while a protected task drains; `runningCount` reads 0 while a stopping task still runs.
  - `docs/knowledge/child-walks-outlive-their-parent.md` names the removed constant `ASSESS_WIDTH`; step 8 updates it.
  - The commit hook that blocks commits on `dev` reads the branch of the session's folder, so it blocks commits in every worktree while that folder is on `dev`.
  - A wait loop of the form `until ! pgrep -f "<text>"` never ends when `<text>` is in the loop's own command line: `pgrep -f` matches the shell that runs the loop. Four agent wait loops hung this way for hours.
  - `git stash` is one list for the whole repository, not one for each worktree: two lanes swapped uncommitted work. Lanes commit on their own branch instead.
  - `make reset-test-db` and the make test targets read `TEST_DATABASE_URL`, not `DATABASE_URL`; with only `DATABASE_URL` set they act on the default test database.
  - Several full suites at once on one machine give false timing failures and once a 48-minute hang; lanes gate with their own area and the lead runs one full suite at a join.
  - `alembic downgrade -1` fails with "Ambiguous walk" when the head is a merge revision; step down to a named parent. A downgrade to a revision on one branch of a merge also removes the other branch's revisions.
  - The task event stream takes its place from `?cursor=`; it does not read the `Last-Event-ID` header. A client that reconnects with the header gets the whole history again.
  - uvicorn exits with code 143 after a complete, clean shutdown on SIGTERM: it re-raises the signal. The code alone does not mean a failed stop.
  - Two workers on one host share a worker id unless each has its own `ECS_CONTAINER_METADATA_URI_V4`.
  - A cap tuned to twice the largest output of a short trace window was below an output seen earlier (classify: cap 3,500, an older measured maximum of 3,610). Hidden reasoning tokens count toward the cap. Caps are loose safety limits (owner, 12 December).
  - The stored extraction memo key includes the output cap, so changing an extraction cap makes every stored document be extracted again.
  - A floor table kept by hand drifted in both directions (`embed` too low, `frontier` too high); a test that checks only "at least" cannot see a floor that is too high.
  - The frontend tests need `NODE_OPTIONS=--no-experimental-webstorage` on a local Node whose built-in web storage is inert; CI does not.
  - A new worker waits its 90 s claim streak before it may judge another worker lost, so a take-over by a freshly started worker takes about 100 s, not the 60 s lease.
  - Single-file `mypy` reports errors that the whole-tree run does not; run it on `src tests`.
- **Deferred candidates:**
  - *For step 8 (the close-out writes `docs/deferred.md` against the final code; the build phase may not write that file, so rubric Core 7 closes there). Each line below is a candidate entry:*
  - The evidence (Sources) page is not paged in SQL (item 20); offered by the owner to task 075.
  - Raise the two output caps where answers were already cut at the cap, the baseline analyst and the first read (item 30); offered by the owner to task 075. Three approved caps were not lowered (the two extract sites, search query generation): open ruling R2.
  - A waiting child walk holds an idle thread in the fair walk pools (plan Decision 6): bound the threads if waiting walks reach the thousands.
  - The limit can be passed by more than one share when a tier's limit divided by the processes is below its floor; the plan's start check against the largest worker count is not built (open ruling R5). A process that makes a model call before its first recount of live workers sizes itself as if alone (no test).
  - With one stored draft, the last streamed text of a report section is not shown live when the next section's card arrives in the same tick-writer pass.
  - Two workers on one host share a worker id unless each has its own container metadata address (local set-ups only).
  - Production's switch to the role-made Bedrock key and to tracing with prompt text is proven only by the first staging deploy and one key renewal; the privacy notice and data protection record check for the trace text is the owner's.
  - ADR 0053 decision 1 (a longlist that works while its searches run) stays unbuilt; the append race that blocked it is gone, so it could be reopened with a staging measurement.
  - `token_day.weighted_tokens(prompt=, completion=)` keeps the older words; stored and public usage names keep them by design.
  - `SET lock_timeout` flipped on shared pool checkouts; the tick read margin of 5 s; about ten idle background queries for each process every 10 s; the turn lock's unpooled connection; the worker's test seams; `core/output_caps.py` read only by a test (all from the simplify step, see "Simplification").
  - From the index plans: the claim sorts every queued and running top-level run (its order starts with an expression no index holds); `ix_capr_claim_scan` and `uq_capr_one_active` overlap for reads; the stream's first tick read scans `capability_run` in its join. Decide after the load test.
  - Whether the runner's second run of a failed step also applies after a cut answer (`AnswerCutOff`): it would very probably hit the same cap again. Not checked.
  - If quota throttling shows in the load test, lower a cap with measured output as evidence (the full measured list is `research/e5/proposed_caps_all30.json`).
  - The link-label join's row estimate (fine at this size; watch the statement's time on staging).
  - The Codex second-family review is owed (Codex was at its spend cap during the build).
  - About 50 leftover worktrees `policy_atlas-074-*` and their `*_074_*_test` databases on the build machine.
  - `tests/ops/test_pa_ops_login.py` and `tests/ops/test_db_role.py` both switch the login right of the one `pa_ops` role of the database server; in different test workers they can collide (seen once in a full gate). Not from this task.
  - Two timing tests fail under machine load and pass alone (`test_an_option_walk_queued_for_the_shared_pool_is_not_failed_for_time`, `test_option_searches_run_at_the_configured_width`). They fail the same way on the commit before this task. They make a full `make verify` stop early on a loaded laptop.

## Review findings (step 7)

The review ran on 12 December 2026 in a fresh conversation. The lead of the review did not
write the code; it adjudicated what the reviewers found. Words used: a **lane** is one
reviewer with one job. **Adopted** means fixed in this review. **For the owner** means the
item is in the table "Items for the owner's ruling from the review" below.

### Gates

| When | Head | Result |
|---|---|---|
| Before any lane | e0eec49a | **Red**: backend 6,439 passed, 1 failed (`test_with_more_tasks_than_places_none_waits_behind_two_turns_of_another[option-search]`). It also failed alone, 3 runs of 25 |
| After the walk pool fix | 8dfa0792 | Green, one run: backend 6,440 passed; mypy clean on 801 files; drift-check OK; frontend 2,526 tests in 191 files; exit 0. The fairness test file: 40 runs of 40 pass |
| After the round 1 fixes | f9e64c57 | Green, one run: backend 6,471 passed (13 min 16 s); mypy clean on 806 files; infra tests; drift-check OK; frontend 2,546 tests in 191 files; exit 0 |
| After the round 2 fixes and the durable records | 8fc8961c | Green, one run: `okf-validate` 222 concepts, 0 violations; backend 6,475 passed (15 min 2 s); mypy clean on 806 files; drift-check OK; frontend 2,547 tests in 191 files; exit 0 |
| After the round 3 fixes, first run | (tree before the commit below) | **Red**: backend 6,474 passed, 1 failed: `test_a_cancel_of_a_run_given_back_ends_it_aborted`. A fault of the test: with a thread for each run, the run failed and was handed back so fast that the same scan claimed it twice, and the helper expected one claim. The helper now holds the run's thread until the scan returns (15 runs of 15 pass) |
| After the round 3 fixes | the commit "Third round of review fixes" | Green, one run: `okf-validate` 222 concepts, 0 violations; backend 6,475 passed (13 min 8 s); mypy clean on 806 files; infra 245 passed; drift-check OK; frontend 2,549 tests in 192 files; exit 0 |

Command, as in the build: `NODE_OPTIONS=--no-experimental-webstorage COMPOSE_PROJECT_NAME=policy_atlas make verify TEST_DATABASE_URL=…/policy_atlas_074_test`.

**The red gate's cause** (a product fault, found by the lead): Python's `ThreadPoolExecutor`
can count one idle thread twice, so a submitted child walk could be left with no thread,
outside the fair queue, until another walk ended. No run was lost, but fairness between tasks
(contract C5) was not kept for that walk. Fix (8dfa0792): each submitted walk has a thread of
its own, which ends with the walk (`runtime/walk_pool.py`). Contract verifier 2 checked the
change against its callers and found no regression.

### Lanes that ran

| Lane | Reviewer | Scope | Result |
|---|---|---|---|
| Contract verifier 1 | `contract-verifier` | Core 1 to 8, S1 to S8, hard gates, removed tests, rulings, specs and ADRs | No major finding; 9 minor or nit |
| Contract verifier 2 | `contract-verifier` | Groups A to D, the cut-point table, the walk pool fix | No major finding; 10 minor or nit |
| Contract verifier 3 | `contract-verifier` | Groups E to L, caps, fan-outs, alarms, tracing, config | 3 major, 6 minor or nit |
| Security | `agent-skills:security-auditor` | Access, injection, secrets, tracing text, limits, deploy scripts | 1 major, 3 minor, 2 nit |
| Adversarial | `deep-reasoner`, **standing in for Codex** | Claim, lease, fencing, resume, run end, events at commit, model jobs, deploy | 1 blocker, 5 major, 3 minor |
| `/code-review medium` | its own finders, a scoped diff for each angle | Correctness | 5 findings |
| Design | `frontend-designer`, read-only | Built states against the design annex | 4 major, 5 minor, 1 nit |
| `ponytail-review` | Opus agent with the skill | Unneeded code, dead branches, load | 1 major, the rest clean-up |
| Anomalies | `deep-reasoner` | Seven items the build or the gate left without a root cause | 3 real defects, 2 test faults, 2 not faults |

Not run, with the reason (rubric Core 8):
- **The Codex adversarial review.** Codex was probed at the start of the review and answered
  "You hit your spend cap set by the owner of your workspace". The whole build was written by
  Claude agents, so the second-family review of this slice is **still owed**. A Claude reader
  in a fresh context stood in; it found the blocker and four majors that no other lane found.
- **The live-trace content review.** The build made no real provider call after the Phase 0
  proofs; every run was in stub mode. Real traces come with the staging runs of Phase 14.

**Cost.** About 2.44 million subagent tokens for the nine review lanes and the Codex probe,
and about 1.29 million for the six fix lanes: far above the usual budget for a slice review.
The reason is the size of the diff (714 files, about 22,000 added lines in `backend/src`).
The yield: 1 blocker, 13 majors and the 5 findings that `/code-review` rated important;
the table below names the lane or lanes that found each.

### Findings and what was decided

Convergent findings (two lanes, so high confidence): the token guard (contract verifier 3 and
adversarial); provider error text shown to people (security and design); the missing run
ceiling setting (ponytail and contract verifier 3); the deployment guide's missing hand
actions (contract verifiers 1 and 3).

| Finding | Lane | Severity | Decision |
|---|---|---|---|
| A second deploy after a failed full stop took the rolling path and never cleared "no claims": every run stayed waiting | Adversarial | Blocker | Adopted: the path check answers full stop while "no claims" is set; a deploy test fails on the old code; the guide's recovery section is rewritten |
| The day's token guard held back every claim (a run that continues after a check-in, a deploy hand-back, a crash resume), not only new starts | Contract 3, Adversarial | Major | Adopted: the rule is inside the claim statement; the waiting reason follows the same rule in every caller |
| A run whose walk failed and whose end write also failed stayed `running` under a live worker for ever; a cancel could not end it | Adversarial | Major | Adopted: the worker gives the row back under its fence, so the next claim ends or resumes it |
| The lost-job sweep could fail live jobs after a database outage longer than the lease; a late finish then contradicted the failure | Adversarial | Major | Adopted for turns and for the sweep's rule (it runs only on an unbroken heartbeat streak, never on its own jobs; a swept turn cannot be completed). The late **model job** case is for the owner |
| A healthy worker could lose its lease when the pool was full: the heartbeat shared a thread with the claim and the drain check | Adversarial (plausible) | Major | Adopted: the heartbeat has its own thread |
| A write whose connection breaks during COMMIT is run again though the commit may have landed | Adversarial (plausible) | Major | For the owner (recommended: defer) |
| A failure frame could carry the model provider's raw error text (a role name, an account id) to every reader, and store it | Security, Design | Major | Adopted: a code and message only from the API's own errors written for a person; else `model_failed` and no message; the browser shows its own sentence |
| The dashboard lacked most of the new metrics and showed no 95th or 99th percentile | Contract 3 | Major | Adopted: every metric the backend declares is on it; a test reads the backend's list |
| The end-to-end trace of rubric G6 cannot exist: the fetch function writes no span and the start request's trace is not linked | Contract 3 | Major | For the owner |
| Adding workers added no run capacity: the deployment's run ceiling had no config path and defaulted to one worker's cap | Ponytail, Contract 3 | Major | Adopted for the code path and the guide; the **value** is for the owner |
| A reload for a newer release could lose unsaved plan edits | Design | Major | Adopted |
| A stop asked in one tab did not reach other tabs until the step ended | Design | Major | Adopted: a new internal event, sent as the existing `task.updated` frame; not in History |
| A waiting run with steps showed "Still working on this step" under "Waiting to start"; a screen reader did not hear that it waits | Design | Major (2) | Adopted |
| The worker's timer thread spun without sleeping in a process that runs no walks | `/code-review` | Important | Adopted (the old code made about 385,000 loop passes in 0.3 s in the new test) |
| A Theory of change check queued behind a walk was lost at a deploy hand-back | `/code-review` | Important | Adopted |
| After a hand-back the task list kept saying "Waiting to start" while the run ran | `/code-review` | Important | Adopted, with the user-stream index's condition (see the owner table, item 2) |
| Calls of no task could be starved by the fair limiter | `/code-review` | Important | Adopted |
| On the stop signal, held runs were flagged only after the model jobs ended | `/code-review` | Important | Adopted |
| No limit on stored model jobs for one person or task | Security | Minor | For the owner |
| An unfinished Task Agent reply showed in the conversation list preview | Security | Minor | Adopted |
| The load-test guard accepted the real database for the prefix `policy` | Security | Minor | Adopted |
| A deactivated person's open stream is not ended | Security | Nit | For the owner (an access-rule change) |
| The tracing sidecar image is pinned by tag, not digest | Security | Nit | For the owner |
| The write that fails assessment rows had no fence; a failed drain flag was never tried again; a run given up at the stop signal kept calling models | Adversarial, Contract 2 | Minor (3) | Adopted |
| The run ceiling is overshot while heartbeats stall | Adversarial | Minor | Declined: the owner's ruling A6 accepts it |
| The "change the plan" answer ended its run outside the one run-end function | Contract 2 | Minor | Adopted |
| The chat grounding judge could run twice at once | Contract 3 | Minor | Adopted (confirmed real: request timeout 80 to 120 s against a 45 s wait) |
| A hidden tab still polled, and the user stream never closed on a hidden tab | Contract 3 | Minor | Adopted |
| Six lease and ceiling settings had no config path (contract P1) | Contract 3 | Minor | Adopted |
| The record says `model.calls_at_cap` has an alarm; none exists | Contract 3 | Minor | The record is corrected below; the alarm is a deferred entry |
| The guide lacked the font step, the helper log groups and a rollback entry; it named the removed boot sweep | Contract 1 and 3 | Minor | Adopted |
| The run strip, focus after a stop, the unknown status word, the missing-paper notices, the finish alert for a stopped run | Design | Minor (5), nit | Adopted |
| A retry pressed during the first replay was ended by the old failure frame | Anomalies | Minor | Adopted |
| A cut answer is sent again 2 to 4 times | Anomalies | Minor | For the owner (not new in this task) |
| Background threads can write to standard output at exit | Anomalies (plausible) | Nit | For the owner |
| Two tests could not fail (A3 "only on a fence"; B6 shares) | Contract 2 | Minor | Adopted: both rewritten on the real path |
| A weakened test: held text before the next card (`tests/core/test_liveness.py`) | Contract 1 | Minor | For the owner. The anomaly lane traced it: a gap in the live display only; the finished section arrives through its own event and a reconnect rebuilds from stored events |
| About 230 lines of product code that only tests called; orphaned comments; small leftovers | Ponytail | Minor | Adopted, except one unused parameter (two test files assert on its value) and the worker's `wait_idle` test seam (about 15 helpers use it) |
| No guard that the per-step test lists name every step | Contract 2 | Nit | Adopted. The new guard found a real gap: the intervention-profile step had no "holds no connection during its calls" test; added, passes |
| A deadlock is tried 3 times in all; the contract reads as 3 retries | Contract 2 | Minor | For the owner (wording or one number) |
| Stale text in this record and in ADRs 0054, 0057, 0058 | Contract 1 and 2 | Minor | ADRs corrected (92c210b0); this record: see "Corrections" below |

### The anomalies the build flagged for the review

| Anomaly | Root cause | Kind |
|---|---|---|
| A stream read between notices (`test_streams.py`) | The old test waited a fixed 0.2 s for the listener; a late listener rang every stream. Fixed in the build (b93b924d); 30 runs of 30 pass. At head a stream reads the reply text only on its own reply notice, on the listener's reconnect and on the slow timer | Test fault, closed |
| Raw `event_log` reads that could miss their own event | Audit of 63 functions: no production site reads raw after an append in one transaction. The two named sites can only do so in the one-connection mode of tests | Not a fault |
| Does the runner run a step again after a cut answer? | Yes: 2 calls for most steps, 4 for the options-scoping steps that use `call_with_retry`. The same on `dev` | Real, for the owner |
| `test_ops_environment.py` failing beside `tests/api` | Its helper did not clear `follow_up_shown`, which has a foreign key to `app_user` with no cascade. Reproduced and fixed. Not the `pa_ops` role: that lock covers the whole server | Test fault, fixed |
| The last streamed section text not shown live | One stored draft for each task; a gap in the live display that heals with the section's own event | Not a data fault; for the owner as a weakened test |
| A retry ended by an old failure frame | Real: the first connection's replay handed stored frames to waiting requests. Fixed | Real, fixed |
| `Fatal Python error: _enter_buffered_busy` at the end of one test worker | Background threads that write to standard output while the interpreter exits. Low chance in production | Plausible, for the owner |

### Flagged deviations of the build: confirmed or contested

The contract verifiers checked the "Flagged deviations" of the Review handoff against the code.
Confirmed as written: Decisions 2, 4, 6 (limiter order), 7, 9, 10, 13; Phases 3, 4, 6; D7; the
one retry loop's classing; the event number at commit; the lock orders. **Contested as
worded** (the code is right; the sentence was not):
- "The notice is sent inside the event insert statement" (Decision 8): as built it is one
  separate `pg_notify` statement for each commit, after the insert. The load test should
  measure this shape.
- "The walk's own step ends write `run_state`; nothing else writes the row": joins, boundaries
  and pauses also store it (`store_walk_state`), and `stop_reason` is written by a cancel, by
  the worker's own drain and by `ops/deploy_stop.py`. The contract's S6 is reworded to match.
- "A waiting child holds an idle thread, and idle threads stay after a burst": replaced by the
  walk pool fix above.
- D5 "the contract's number": 3 tries in all, which is 2 retries (owner table, item 9).

### Tests removed, weakened or changed (rubric Core 5): confirmed by the review

Contract verifier 1 derived the removed test names again from the diff: 73 backend and infra
names, the same as the record, and opened the covers. No `skip`, `xfail`, `.only` or `.todo`
was added. The one deleted test the record called "not covered" (child walks never count
against the run limit) **has covers now**: `tests/api/test_run_queue.py`
`test_a_persons_child_walks_do_not_count_toward_their_run_limit` and
`tests/runtime/test_worker.py` `test_child_walks_do_not_count_toward_the_ceiling`.

Tests whose meaning changed **in this review**, each on purpose:
- `test_a_compile_whose_model_call_fails_sends_the_failure_frame` and
  `test_a_theory_review_that_fails_ends_with_its_code`: the message is now null, not
  "internal server error".
- `test_judge_timeout_is_terminal_unchecked_after_one_retry_with_no_second_call`: one judge
  call, where it asserted two.
- `frontend/src/api/mutations.test.ts`, the lost plan-patch case: an empty message, not
  "Something went wrong".
- `test_a_search_reads_through_the_connection_it_is_lent_and_keeps_it_open` (renamed; it no
  longer claims that synthesis lends its connection).
- `test_a_worker_stops_a_run_only_when_a_fence_check_fails` and two tests in
  `tests/runtime/test_shares.py`: rewritten so that each can fail.
- The tests of the removed wrappers now call what production runs
  (`queue_follow_on_assessment`, `follow_draft`, `dispatch_option_searches`, `add_option`).

One weakened test stays open for the owner: the held text before the next section's card.

### Measured changes (rubric box "Measured changes")

Every figure is a **laptop figure** and says nothing about staging or production.

| Change | Before | After | Kept |
|---|---|---|---|
| Findings page order indexes (`ix_iof_task_created`, `ix_icf_task_created`) | page 1 read 1,425 buffers | 326 buffers, index-only scans | Yes |
| User-stream indexes (`ix_event_log_run_status`, `ix_task_owner`), 350,000 seeded events | parallel scan, 8,171 buffers, 34.6 ms | index scans, 62 buffers, 1.0 ms | Yes |
| Task list statements | 23 for 5 tasks, 75 for 20 | a fixed number for a page | Yes |
| The model-call limiter, one stub run alone | 1.65 s with it off | 1.69 s with it on | Yes |
| One stub run alone, start to end | 10.8 s (Phase 0 baseline) | 1.65 s | Yes |
| The event number taken at commit, stress run | 9 of 12 writers died after 32 tries | 932 events, no gap, no skip | Yes |
| The link-label join | 8,275 buffers (a plan the planner no longer picks) | about 700 buffers for 50 documents, 2,800 for 400, 0.5 to 2 ms | No change made |
| Test lanes | full suite 35 min 16 s (under load), 25 min 40 s (quiet); fast suite 889 s | full suite 13 to 15 min; fast suite 518 s | Yes |
| Candidate index on `capability_run` | — | never used by the plan | Dropped |

No figure exists for: the task filter of `child_acquired_total` (not measured again); fair
turns on the walk pools and the walk pool's thread for each walk; conflict tries 5 to 3; the
slow timer 15 s to 60 s; the output caps (loose limits by ruling, not a speed change).

### Corrections to this record

These lines above are out of date; this section stands in their place.
- Progress log, row "13 join, simplify, exit": done. The exit gate of the build was green on
  357d932d, and the gates of the review are in the table at the top of this section.
- "Diff summary" item 16 and "Known unverified items" ("nine sites got lower measured caps"):
  replaced by the owner's final ruling of 12 December (caps are loose safety limits).
- "Tests removed or changed", § 2.1 and the Core 5 row ("deleted, not covered"): covered now.
- The J1 route table's gap list (no held review test, no plan-patch sweep test, no compile
  model-failure test): all three exist (`tests/api/test_model_jobs.py`).
- "Hard-gate changes", "NOT COVERED" (the shortlist note frames; `code` and `message` on
  `toc.review_changed`): covered by the owner's ruling R1 of 12 December. The same tables list
  config keys only; these gated infra changes sit in the same gate rows and are added here:
  the engine pin 17.7 to 17.9 (K3), the writer's parameter group with the Postgres log
  export, the firewall's 429 answer, and the cross-origin cache time of 7,200 s with exposed
  headers.
- The floor table and its summary ("frontier 16"): `frontier` is 1 and the test checks
  equality.
- The walk pool text (a `ThreadPoolExecutor` with no bound; idle threads stay) and the
  deferred candidates that repeat it: see the walk pool fix.
- "A call that ends at its cap is logged and counted (`model.calls_at_cap`, with its alarm)":
  it is logged and counted; it has no alarm.
- Deferred candidates that call R2 and R5 "open": both were ruled on 12 December.
- The A9 table says three cuts are untested (`toc_select` after the Crossref abstracts,
  `toc_search_new` during its pick, `measures_ledger` between its last part and the merge):
  all three are tested. Still true: the Theory of change item-search fan-outs have no cut
  test of their own; the option-assessment fan-out cut runs in the slow lane only.
- The "Actions by hand" list: the font files and the helper log groups are now steps in
  `infra/DEPLOYMENT.md`.

### Round 2: a second read of the fixes

Two reviewers who did not write the fixes read only the fix diff (`92c210b0..f9e64c57`): one
the backend, one the frontend, the deploy script and the infra. Most fixes were confirmed
sound, among them every re-run path of the full-stop deploy. What they found:

| Finding | Severity | Decision |
|---|---|---|
| The new hand-back had no limit: an end write that fails every time was tried again in a loop with no pause | Major | Adopted (44c72985): a run past the crash-resume limit is not given back again; a test fails without the bound |
| If the first deploy failed between two of its migrations, the next run took the rolling path and skipped the take-over | Major | Adopted (8fc8961c): the take-over writes the one `deploy_state` row as its last step; the path check takes the first-deploy path while the row is missing; the stop and resume commands never create the row. This changes this task's own migration `216c9b734c10`, which has never been deployed |
| The fix for the retry of a Task Agent turn held back every frame of the first replay, so a job's result stored while the stream could not connect was dropped | Major | Adopted (bd790a93): only an old `agent_turn.failed` is held back |
| Two recovery steps of the guide had no runnable command | Minor | Adopted: `deploy.sh resume`; the by-hand take-over is no longer needed |
| The run ceiling rule was written but not enforced | Minor | Adopted: the stack refuses worker mode `service` with more than one worker and no `run_ceiling`. No config value changed |
| The load-test seed step could not pass its guard through a tunnel | Minor | Adopted: on a local host the guard asks the server which instance it is |
| The refuse-own-walks gate is never removed; a wake could be lost in a narrow window; the lease setting did not reach the migration task; the dashboard test checked names only | Minor and nits | Adopted (the gate keeps a `shortcut:` comment: the process is about to exit) |
| Focus moved to a line that is also in the live region may be read twice | Nit (plausible) | Declined: not shown with a screen reader; the owner's polish pass can judge it |
| A run started on another device and finished while a hidden tab's stream was closed raises no alert in that tab | Nit | Accepted as the cost of closing idle streams |

Found while the records were written, and adopted (8fc8961c): the worker's own thread pool
had the fault the walk pools had, so a claimed run could wait with no thread until another
run ended. Each claimed run now has a thread of its own; the cap is kept by the claim.

Tests whose meaning changed in round 2, on purpose: the set-up of
`tests/ops/test_deploy_commands.py` writes the `deploy_state` row (it stands for "after the
take-over"); the round trip in `tests/core/test_migration_run_queue.py` asserts that the
migration leaves no row.

Not tested, only read: a rolling re-run of the deploy before the worker service exists.

### Round 3: the last read (of the round 2 changes only)

One reviewer who did not write them read `f9e64c57..8fc8961c`. Confirmed sound: the
`deploy_state` row as the record of the take-over (every reader and writer with no row; the
take-over run twice; the migration's round trip), `deploy.sh resume`, the lease setting in
the migration task, a thread for each claimed run, the bounded hand-back, the load-test
guard. What it found:

| Finding | Severity | Decision |
|---|---|---|
| With the narrower replay rule of round 2, an old failed Theory of change review in a task's history showed "The review did not finish. Run it again." on every load: the page's own listener reacted to replayed frames. The build behaved this way too; round 1 had hidden it by accident | Major | Adopted: a frame of the first replay reaches listeners marked as history; requests that wait for their own result take it, and the one passive listener (the Theory of change editor) ignores it. Every listener of the stream was listed: seven request waiters, one passive listener |
| A run past the hand-back limit rests as `running` under a live worker and keeps one place of the run ceiling, with no alarm | Minor | Accepted as the quiet state; deferred entry written (a metric and an alarm) |
| A first deploy that failed after its take-over, followed by a newer release whose migration needs a full stop, fails at the worker service's range on every run | Minor | Adopted in the guide: deploy the same release again |
| The log said "handed back" when no row was given back | Nit | Adopted |
| The run ceiling guard accepted 0 or a negative number | Nit | Adopted: a whole number above 0 |

**These round 3 fixes have had no independent second read.** The review rules allow three
rounds of fix and re-review, and this was the third. The fixes passed their own tests (each
new test seen failing first) and the full gate. Whether one more read is wanted is the
owner's call (owner table, item 20).

Not settled by the review, outside the diff it read: what Application Auto Scaling does when
a first deploy on an empty database stops the API by count while its range has a smallest
count of 1; CloudFormation's own rollback after a failed `cdk deploy` on the first deploy.
Both belong to the first staging deploy.

### Public safety of the review's changes

Every line the review added (`git diff e0eec49a..HEAD`) was scanned for email addresses, AWS
keys, tokens, account ids, ARNs, IP addresses and the owner's name. Hits: test values only
(a made-up role `arn:aws:iam::123456789012:role/policy-atlas-task` in the test that proves
provider text is not sent; made-up database hosts in the load-guard tests; `127.0.0.1`).

### Rubric boxes whose status changed in the review

Against "Rubric status (second evidence pass)". This is not a new count of all 121 boxes; the
three contract verifiers' tables are the basis.

- **Now met:** Core 5 (confirmed by the review; one weakened test is in the owner table),
  Core 6, Core 7 (`docs/deferred.md` written), A3 and B6 (their tests can now fail; the share
  refresh loop is driven), A9 and D3 (a guard test holds the step lists to the registry; the
  one step it found without a held-connection test has one), D9, E10 (the guard holds back
  only new starts), S4, J1, J2, "Measured changes" (the table above), Specs and ADR (the
  ADR amendments match the code).
- **Met as ruled, with new rows for the owner:** Core 3 (owner table, items 1 to 4).
- **Core 8:** the Tier 4 review stack ran, with two justified skips; the second-family
  review is still owed (owner table, item 19).
- **Now "needs staging" only:** G3 (the dashboard shows every declared metric; what is left
  is to see it during the load test), P1 (every setting has a config path;
  `STEP_END_WRITE_WAIT_SECONDS` has no test with a valid value).
- **Still partly:** G6 (owner table, item 10), G7 (no answer from Omni for each feature; the
  monthly cost needs staging traces), Core 1 (it follows the boxes above).
- **Unchanged:** every box that waits for staging, the load test, a person's action or the
  owner (E8, G9, I1 to I6, the soak).

### Durable records (step 8)

Written against the final code, in this pull request (3003fb03):
- `docs/deferred.md`: 9 entries removed because this task built them, 9 corrected, and the
  seams this task leaves open added under the part of the system each concerns.
- `docs/knowledge/`: every knowledge candidate of the Review handoff (25) and 8 from the
  review was adjudicated: 5 new concepts, 12 corrected or extended, the rest declined with a
  reason (a laptop figure, a process lesson, already recorded, or enforced by a test).
  `make okf-validate`: 222 concepts, 0 violations.
- `docs/agentic-ops/environment.md` and `readiness.md`: the worker, the queue and stream
  settings, the test lanes, the load scripts; `DESIGN.md`, `README.md`, `backend/README.md`
  and `harness.md` where this task made a sentence false. ADR 0056 says how notices are sent
  as built.
- No file under `docs/specs/` was edited in the review. Eleven spec sentences that the fixes
  made incomplete are proposals in the owner table.

### Items for the owner's ruling from the review

The lead recommends; the owner rules. Nothing in this table is built unless the row says so.

| # | Item | Recommendation |
|---|---|---|
| 1 | **Built in the review, touches a gated surface:** the condition of the user-stream index `ix_event_log_run_status` gains `run.resumed` (migration `ad1f84ef6d8b`, approved as item 31, never deployed), so the fixed read still uses the index | Accept |
| 2 | **Built in the review:** a new internal event type, `run.stop_requested`, written when a person stops a running run; the stream sends it as the existing `task.updated` frame. No new frame or field; not shown in History | Accept |
| 3 | **Built in the review, changes this task's own migration:** `216c9b734c10` no longer inserts the `deploy_state` row; the take-over writes it | Accept |
| 4 | **Built in the review, production config code (no value):** six settings (`run_ceiling`, the lease, heartbeat, claim scan and claim streak times, the step-end write wait) can be set in `infra/pa_config.json`; the stack refuses more than one worker in `service` mode without `run_ceiling` | Accept. The **value** of `run_ceiling` is yours, from the load test, before `worker_mode` goes to `service` |
| 5 | A write whose connection breaks during COMMIT is run again, though the commit may have landed (a duplicate event, or a step opening recorded as failed). Plausible, not reproduced | Defer (entry in `docs/deferred.md`); watch for duplicates in the load test's writer restart |
| 6 | No limit on stored model jobs for one person or one task (the job pool is 16 threads for each API process, with an unbounded queue) | Build a small cap in a later task; it adds a refusal, which is a public answer |
| 7 | A model job that the sweep failed, whose work then finishes, keeps its failure while its writes land (a plan edit shows "failed", then the new plan) | Defer: it needs an outage longer than the lease; closing it touches every job body |
| 8 | A deactivated person's open stream is not ended (the access check does not read `deactivated_at`) | Yours to rule: an access-rule change. Deactivation is rare and the token ends within the hour |
| 9 | The tracing sidecar image is pinned by tag, not by digest | Pin the digest at the first staging deploy, when the digest in use is known |
| 10 | Rubric G6 asks for one trace from the start request through a worker, a model call and a fetch. As built the fetch function writes no span and the start request's trace is not linked | Reword G6 to what exists (the run's trace covers worker, steps and model calls; the fetch function logs the run's trace id) and defer the fetch span |
| 11 | A model answer cut at its output cap is sent again: twice for most steps, four times for the options-scoping steps (the same on `dev`) | Defer; rare while caps are loose. It fits the task that raises the two cut caps |
| 12 | The image does not set `PYTHONUNBUFFERED`; background threads can write to standard output while the process exits (exit code 134, the last buffered lines lost). Plausible | Set it in `backend/Dockerfile` (one line) with the first staging deploy |
| 13 | One weakened test: the last streamed text of a report section is not shown live when the next section's card arrives in the same write. It heals with the section's own event | Accept; deferred entry written |
| 14 | A lost deadlock is tried 3 times in all; contract D5 reads "retried up to 3 times" | Accept 3 tries and reword D5 |
| 15 | `docs/specs/log.md` attributes the shortlist-note frames and the `code` and `message` of `toc.review_changed` to "(owner, 11 December)"; you accepted them as R1 on 12 December | Correct the date |
| 16 | Eleven spec proposals from the review's fixes (`web-api.md`: `confirm_expired`, the stored compile, `run.resumed`, `stop_requested`, the cancel and `task.updated`, the failure frames' code and message, the lost-job sweep, the preview snippet, the hidden tab; `data-flow-queued-ingest.md`: "the process that walks the run"; `execution-orchestration.md`: the token guard holds back only a new start). The full text of each is under "Spec proposals" below | Accept all eleven; each was checked against the code |
| 17 | The feedback follow-ups request changed shape (`task_id` required; `FollowUpShownIn` takes `task_id`): the record cites "the owner's direction on feedback" of 10 December with no quoted ruling | Confirm, so the ruling is on record |
| 18 | A second polish round (frontend-heavy slice): the review's frontend fixes changed behaviour only; no layout, colour, motion or copy changed, and no screenshot differs | Rule that no second pass is needed, or look at the live app once more |
| 19 | The second-family (Codex) review of this slice is still owed; a Claude reader stood in | Run `/codex:adversarial-review` when the spend cap allows, before or after merge, as you prefer |
| 20 | The round 3 fixes (the history mark on replayed frames, the hand-back log line, the run ceiling guard, one guide line) have had no independent second read: the rules stop at three rounds | Accept; they are small, each has a test seen failing first, and the full gate is green. Or ask for one more read |

### Spec proposals from the review (not applied; owner table item 16)

Each was checked against the code. File names are under `docs/specs/system/`.

1. `web-api.md`, the `confirm_expired` code. Now: "a check-in confirmation arrived after its
   window". Proposed: "`confirm_expired` (no stored compile of this check-in holds the
   confirmation token: it was never compiled, or it was already used; compile again)".
2. `web-api.md`, the confirm token. Now: "A confirm token lost to restart/eviction → 409
   `confirm_expired` (recompile to proceed)." Proposed: "The compiled preview and its confirm
   token are stored in the database with the compile's job, so a confirm works on any API
   process and survives a restart. The token is used once. A token that no stored compile
   holds → 409 `confirm_expired` (compile again)."
3. `web-api.md`, the `run.resumed` row. Proposed: "a run goes on from its last finished step
   on another worker, after its worker was lost or after a deploy handed it back; `stage`
   names the step that runs again, null when the run goes on from a pause. On the user stream
   it reads as `run.status` `running`."
4. `web-api.md`, `stop_requested`. Proposed: "a running run carries `stop_requested` once a
   person asks it to stop (a deploy's stop does not set it)".
5. `web-api.md`, the cancel bullet and the `task.updated` row. Add to the cancel: "The cancel
   of a running run writes a `run.stop_requested` event. The task stream sends it as
   `task.updated`, so the task's other open views read the run again and show it stopping."
   The `task.updated` source becomes: "lifecycle audit events; a stop asked for a running run".
6. `data-flow-queued-ingest.md`: "the process that walks the run (a worker, or the API where
   runs are walked inside it)" in place of "the web server" throughout.
7. `execution-orchestration.md`, the token guard. Add: "Only a new start waits: a run that
   goes on after a check-in answer, a deploy hand-back or a lost worker is still taken."
8. `web-api.md`, the `*_failed` frame rows. Add: "`code` is one of the API's own error codes,
   or `model_failed` with an empty message. A model provider's error text is never sent or
   stored."
9. `web-api.md`, the lost-job sweep. Add: "A process runs the sweep only while its own
   heartbeat has run without a gap, and never on its own jobs. A turn the sweep failed is not
   completed later."
10. `web-api.md`, `latest_turn_preview`. Add: "the reply snippet shows only for a completed
    turn."
11. `web-api.md`, the user stream. Add: "A tab hidden for five minutes with no run in progress
    closes its streams and opens them again when shown; a hidden tab sends no timed request."

### The owner's rulings on the review's items (12 December)

The owner ruled: "I accept your recommendations", with three rulings of their own: item 8
"fine", item 18 "not needed", item 19 "not needed". Pull request #174 was opened on the
owner's word ("Open the PR") before these rulings.

| # | Ruled | What was done |
|---|---|---|
| 1 to 4 | Accepted | Nothing more to build. The value of `run_ceiling` is set from the load test, before `worker_mode` goes to `service` |
| 5 | Deferred | Entry in `docs/deferred.md`; watch for duplicate events when the load test restarts the writer |
| 6 | A later task | Entry in `docs/deferred.md` |
| 7 | Deferred | Entry in `docs/deferred.md` |
| 8 | "Fine": left as it is | A deactivated person's open stream is not ended; entry in `docs/deferred.md` |
| 9 | At the first staging deploy | Pin the sidecar image's digest then; entry in `docs/deferred.md` |
| 10 | Accepted | Rubric G6 reworded; the fetch span stays in `docs/deferred.md` |
| 11 | Deferred | Entry in `docs/deferred.md` |
| 12 | Accepted | `ENV PYTHONUNBUFFERED=1` in `backend/Dockerfile`, so it goes out with the first staging deploy; its deferred entry is removed |
| 13 | Accepted | The weakened test stands; entry in `docs/deferred.md` |
| 14 | Accepted | Contract D5 reworded: 3 tries in all |
| 15 | Accepted | The attribution in `docs/specs/log.md` is corrected |
| 16 | Accepted, all eleven | Applied in `docs/specs/system/` (`web-api.md`, `data-flow-queued-ingest.md`, `execution-orchestration.md`), each with a line in `docs/specs/log.md` |
| 17 | Confirmed | The feedback follow-ups request takes one `task_id`, by the owner's direction of 10 December, confirmed on 12 December |
| 18 | Not needed | No second polish round: the review's frontend fixes changed behaviour only |
| 19 | Not needed | No Codex review of this slice; its deferred entry is removed. Rubric Core 8 holds with that skip, justified in writing here |
| 20 | Accepted | The round 3 fixes stand without a further read |

`ENV PYTHONUNBUFFERED=1` was added after the last full gate. It changes no code path that a
test runs: the checks after it were `okf-validate`, `audit-paths` and `rules-check`, and
the pull request's CI builds the tree.

### The pull request's CI: the browser journey tests (12 December)

The first CI run on pull request #174 failed its `mock-journey` job: 3 of 44 browser journey
tests (`cd frontend && pnpm e2e`). `make verify` does not run that job, so neither the
build's gates nor the review's saw it. All three failed already on the build's head
(e0eec49a) and pass on `dev`; none came from a review fix.

| Test | Cause | Fix |
|---|---|---|
| "plan through run, results, sources and history" and "keyboard: the ended trace's chevron…" | The test's helper took "any button in the trace header" for the fold. The owner's Stop button is in that header while a run is live, as the annex places it (commit 06531998) | The helper names the fold button exactly; both tests now also assert that Stop is there while the run is live, and gone when it has ended |
| "chat: ask about the evidence base…" | The mock sent the chat's title after the stream's last event; the server never does, and the client stops reading there. The test had passed only because every stream frame re-read the whole task; the targeted re-read of this task (commit 0131b658) ended that | The mock sends the title before the last event, as the server does |

A product fault showed under the third: a chat title that lands after its turn's stream
closed was never shown until a reload, because this task marks all task data as fresh until
the task stream says otherwise, and no stream carries chat lists. The chats list is now
fresh for 30 seconds only, so opening the library or returning to the window reads it again
(a unit test fails without it).

After the fix: `pnpm e2e` 44 of 44, twice in a row; `make frontend-verify-fast` 2,550 tests
in 192 files, type check clean.

**A gap in the gate, for a later chore:** `make verify` does not run the browser journey
tests, so a change can be green locally and red in CI.
