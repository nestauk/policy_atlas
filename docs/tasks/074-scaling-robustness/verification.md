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
| 5b three lanes | In work, each in its own worktree from dddb8266: Evidence search (`task/074-5b-es`), Options scoping with D5 and one D11 entry (`task/074-5b-os`), Theory of change (`task/074-5b-toc`). Beside them: Phase 8 part two, the J1 routes and the compile half of B5 (`task/074-5b-j1`). D9 and the other two D11 entries: in work (`task/074-5b-reads`, from 04f9e72c) | | | |
| 6 stored state, resume | Not started | | | |
| 7 limiter, pacers, caps | Not started | | | |
| 8 notices, ticks, streams, jobs | Part one built on `task/074-api` (from 0292a0be), not yet merged into the task branch: the listener and streams that read on notice (B2, S7), `: replay.done`, the tick store (B3), access notices (B4), the user stream `/me/events` (S5), J3, 503 `busy` and the 5 s lock wait for requests (D2, D4, S3), L6, L8, `X-Release`, the release test, the chat-cancel half of B5. **Not built: J1 (all six routes, `model_job`, the job executor and sweep, the J1 frames) and the compile half of B5**; they need `api/continuation.py`, which the API lane could not touch | 4eb0d96a, 239a7255 | `make verify-fast` under a load average of 90 to 230, never green in one run: 5,710 passed and 4 failed before the first commit; 5,709 passed and 11 failed before the second (one run in between hung, see Known unverified items). All failing files pass alone (84 tests); typecheck, lint, eval-check clean. No timing widened. The join's gate decides | Part two (9d500764 on `task/074-5b-j1`, not yet joined): four of six J1 routes answer 202 (Task Agent turn, check-in free text with the stored compile and its owner-only read, Theory of change review, plan patch), the job store, the lost-job sweep, the turn lock; narrow gate `tests/api` 1,323 passed, 1 load failure that passes alone. **Still open: `POST /options` and the Theory of change upload**: both need `model_job.kind` widened (a small migration) so that a lost job can be reported; a third agent does them after the read-queries lane's migration is joined |
| 9 the browser | Part one built on `task/074-frontend` (not yet merged into the task branch): the mock frames, the stream client, the read policy, refetching by stage, the 22 timers, the hidden-tab close, the section-text rule, the agent pane's error code, unknown status and the reload on a newer release, loading. Part two (the visible states of the design annex, the J1 routes on the client) waits for the owner's view of the annex | 2c90ad6d to 6852d129 (10 commits) | `make frontend-verify` on 6852d129: typecheck, lint, 2,307 tests in 167 files, build. Under machine load some gate runs lost one to three tests of the ops app to a 5 s timeout; they pass alone | Annex questions 1 to 3 |
| 10 infrastructure and deploy | Infra side built on two branches, not yet merged into the task branch: group 1 on `task/074-config` (off `dev`, for its own pull request); group 2 on `task/074-infra` (on top of group 1). The app side (worker entry point, drain, protection calls, the scheduled handler, the three one-off commands, tracing set-up) belongs to the backend phases | Group 1: 7b2737b1 to 4227574f (6). Group 2: 183e78f1 to 7f1d04c0 (13) | On 7f1d04c0: `make -C infra test` 229 passed; deploy shell tests, `audit-paths`, `rules-check` pass. Staging `cdk diff` saved for each group in `research/proofs/` | Owner items 7 to 10, 13, 14 |
| 11 metrics, logs, tracing, runbooks | Runbooks written (21 alarms and a README in `docs/runbooks/`, on `task/074-infra`); metrics, log lines and tracing not started | 82cfd527 | infra tests 229 passed; `audit-paths`, `rules-check` clean | The lead's read of the runbooks is owed |
| 12 load-test tooling | Built on `task/074-load` (from 0292a0be), not yet merged into the task branch | fbf07c72 (stubs that take real time, report token counts and inject faults; the profile), 2b987a4c (the load scripts, their tests, the README) | On 2b987a4c under a load average of 120 to 250: typecheck, lint, build, `eval-check`, `audit-paths`, `rules-check`, `prompt-guard` pass; backend tests 5,757 passed, 5 failed, and all 5 pass alone (two known timing tests; the SSE backlog test; `test_task_first_partition_returns_the_same_rows`; `test_workers_claiming_at_once_never_pass_the_ceiling_or_share_a_run`, which is the test of the hang). No timing widened. Not yet green in one run: the join's full gate decides | The profile's token counts, `search.openalex` and `fetch` are placeholders until real runs replace them. The local end-to-end run (4 runs, then 6 at a hold of 3, all succeeded) is a laptop figure |
| 13 join, simplify, exit | Not started | | | |
| 14 staging | Not started | | | |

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

## Diff summary

## Simplification (build step 5c)

## Intent & assumptions

## Known unverified items

- **The hang under load: cause found, a test fault.** On 10 December two gates each stopped for 48 minutes. A `deep-reasoner` reproduced the cycle on e6d5a7bb with the real code: a test cleans up with `delete_task_data` while its walk still runs; the walk's step transaction (after the artefact insert in synthesis) holds a key-share lock on the run row; the cleanup's `DELETE FROM capability_run` waits for it; the walk's own event insert, on a second connection, waits on the deleted `runs` row. One side is in Python, so Postgres never breaks it. Fixes, test code only: `delete_task_data` sets a 60 s lock wait; three tests wait for their walk before cleanup; the claim test's workers heartbeat. The claim count of 3 against 2 was also the test's own fault: its workers never heartbeat, so after 60 s under load their leases lapsed and their claims stopped counting. Production has no path that deletes a task's run rows, and a cancel-style writer did not close the cycle in a direct test. Not checked: the other locking sites in product code (about 50) for a writer that could close it; the database's own timeouts on Aurora. Two product facts came out of it: owner items 17 and 18.

## Public safety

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
  - Phase 12 (`backend/src/policy_atlas/stubs/`, `scripts/load/`, two lines in `api/deps.py`, on `task/074-load`): `deep-reasoner`.
- **Actions by hand that the build needs** (each a named exception of the contract unless marked):
  - Store the alarm address in Parameter Store (`/policy_atlas_v3/alerts/email`) in each account before the config deploy; without it the network stack's deploy fails. Then confirm the subscription email and send a test alarm.
  - Make one Bedrock key for each staging identity (`create-service-specific-credential`, 90 days).
  - Reboot staging's writer once, so its new parameter group applies.
  - The DevOps engineer adds rights to the GitHub deploy role: application autoscaling (register and describe scalable targets), reads of ECS service deployments and tasks, `ecs:RunTask` on the migration task definition with `iam:PassRole` for its roles, and a read of the new Parameter Store name. The list is in `infra/DEPLOYMENT.md` § 4.
  - Before the load test on the copy (Phase 14): a counts file with production's row counts in the shape of `scripts/load/seed_counts.example.json`; the copy's sign-in pool with `sign_in.mfa: "off"` and an app client that allows `ALLOW_ADMIN_USER_PASSWORD_AUTH` (copy only); a database or server name that carries the copy's prefix (through the tunnel it does not, so the seed script refuses); a documents bucket that carries the prefix and that the ingest function can read through the network's S3 endpoint (a bucket policy, not yet in `infra/`).
  - Production, when the owner turns tracing on: `aws xray update-trace-segment-destination --destination CloudWatchLogs`.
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
- **Deferred candidates:**
  - `tests/ops/test_pa_ops_login.py` and `tests/ops/test_db_role.py` both switch the login right of the one `pa_ops` role of the database server; in different test workers they can collide (seen once in a full gate). Not from this task.
  - Two timing tests fail under machine load and pass alone (`test_an_option_walk_queued_for_the_shared_pool_is_not_failed_for_time`, `test_option_searches_run_at_the_configured_width`). They fail the same way on the commit before this task. They make a full `make verify` stop early on a loaded laptop.
