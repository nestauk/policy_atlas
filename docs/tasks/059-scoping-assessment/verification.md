# Verification: 059-scoping-assessment

Evidence for the build of both pull requests. Filled as the build goes; sections marked
"to fill" are not yet done. Terms and ids are in [contract.md](contract.md) and
[plan.md](plan.md).

## Commands run

| When | Command | Result | Notes |
|---|---|---:|---|
| Build open (Phase 0), `790ceca2` | `make verify` | pass | The base was green before any change |
| Phase 1 (schema revision 1), `7508b768` | `make verify` | pass | 4,996 backend tests, 2,025 frontend tests |
| Phase 2 (reads), `19aa8e81` | `make verify` | pass | 5,012 backend tests |
| Phase 3, first half (baseline chain), `adb402cb` | `make verify` | pass, then one red commit | The agent's tree passed (5,018 backend tests). The lead then moved one line of prompt text and committed before reading the type check, which failed on a test import. Fixed in the next commit, `803adb24` (type check and lint pass). A lead error: the commit command did not stop on the failed check |
| Phase 3, second half (old path deleted, chat tools, no vectors), `82ff638a` | `make verify` | pass | 4,999 backend tests, 2,024 frontend tests |
| Phase 4 (short form, status, routes, no depth), `a7d6ad0a` | `make verify` | pass | 5,008 backend tests |
| Basis counts on the baseline read, `439a7f6f` | `make verify-fast`, `make frontend-verify-fast` | one red commit | One assertion the lead wrote expected no documents read; the test's walk reads two. Fixed in `3d700e9b`. The same lead error as above (a piped check before the commit); the lead now runs the check and the commit as separate commands |

## Phase 0: facts proved at build open

The scripts and result files are in the task's `research/build/` folder (gitignored); the
full report is `research/build/facts-f1-f3.md`.

| Fact | Result | What it changed |
|---|---|---|
| F1. Joined in order, a document's chunks give back its text | Holds, with conditions. All 6,068 local full-text documents (248,576 chunks) have unbroken sequences and their stored hash matches the joined chunks; chunks do not overlap. Headings are held only in the chunk's locator (411 of 450 sampled headings are not in the text). About a third of HTML and JATS lines are longer than 200 characters. Quotes need the shared quote matcher: it found 126 of 128 feasibility quotes on the 11 documents where the database holds the same document; a plain substring search found far fewer | The line rule adds a locator heading as its own line, wraps a line above 200 characters and gives blank lines no number. The chunk set is chosen by link, not assumed |
| F2. The longlist and baseline documents without vectors | No longlist step searches by vector. The shared acquire step embeds every unembedded document of the whole task as a side effect, and embeds nothing at all once the backlog passes 20,000 units (about 250 full texts), with only a log line | The owner ruled in the build that no scope of a scoping task writes a vector (contract BL11), so the pass does not run on a scoping task |
| F3. A later Evidence search embeds a stored, unembedded document | Holds, if the earlier scope wrote no embedding row at all. A stub vector cannot be told from a real one by any column | The switch writes no row; there is no stub fallback |
| F4. `GET /tasks/{id}/artefact` on a scoping task picks the baseline | Holds: the read model follows the task's latest `synthesis_result` (`api/read_models/repository.py::artefact_out`), and pages and the report write none (plan P3) | None |
| F5. A turn function for a tool loop with reasoning on | `run_tool_loop` (`evidence_search/synthesis/synthesis_tools.py`) is generic over a turn function; chat (`api/answer_core.py`) and the section writer each pass their own | The analyst passes its own turn function |
| F6. `link_verdict` takes plain values | Holds: it takes judgements and a mapping of document appraisals (`theory_of_change/check/grade.py`) | None |
| F7. Two longlist walks at once against the database pool, read from staging | **Not measured.** It needs staging. `ASSESS_WIDTH` starts at 5 as the owner approved | To measure when pull request 1 is on staging |

## Owner rulings during the build

- 2026-11-30: "Turn off the longlist's embedding too. The idea is to get rid of embeddings
  altogether in future tasks." Recorded as contract BL11 and in plan P6. Chat's word search
  and line read cover every document the task holds. The spec wording for chat (SC17 says
  the baseline's documents) is to be brought to the owner as a numbered spec item.

## Checks beyond the build

To fill.

## End-to-end command

To fill.

## Diff summary

To fill. Deviations flagged so far:

- The analyst has a fourth tool, `catalogue` (the list of held documents with their cards).
  Plan P5 names three tools; contract B9 says the catalogue is "on request by tool".
- The corrected measures ledger and the powers come from the `in_place` analyst's emission
  (as corrections to ledger rows), and the drivers from the `drivers` analyst's; the writer
  returns only the text and which measures act on which driver. The feasibility writer
  returned all of them; a text of several thousand words plus fifty measure rows in one
  structured answer was judged too fragile.
- `option.status_basis` (JSON: where, date, phrase, home government, matched measures) is
  a column beyond plan P10's list. The design annex's status lines ("In place in England
  since 2022") need it. It was added to the same schema revision, which is not merged.
- `GET /baseline` also returns `correctable` and the basis counts, for the screens.
- The "add an option" verb waits for the status call on its one option (one more model
  call inside the request).
- Stage keys were added for the new baseline steps and `longlist_status`, so progress
  shows during a long baseline. This widens a public list in the API.
- The Evidence search section roll-up lost the key `reasoning_label_missing`, which was
  always false outside the deleted baseline branch and has no reader. For the review to
  confirm against "Evidence search outputs do not change".
- `tests/runtime/test_capability_branch_sites.py` gained one entry: the chat answer's new
  scoping branch, recorded as "a Theory of change task's chat keeps passage search". No
  Theory of change behaviour or test assertion changed. For the review to confirm.
- The baseline acquires up to 400 documents for each source (the read limit); the two
  depth-keyed targets are gone.
- A writer's citation is a document and a line range; the stored quote is the text of the
  cited lines, cut by code, so a writer's quote cannot be wrong. The quote matcher (Q1)
  checks the quotes that models write: first-read notes and placements.

## Simplification (build step 5c)

To fill.

## Intent & assumptions

To fill.

## Known unverified items

- F7 (above).

## Public safety

To fill.

## Review handoff (step-7/8 inputs)

**Executor provenance**

| Part | Executor |
|---|---|
| Every prompt module (`*_prompt.py` under `options_scoping/reads/` and `options_scoping/baseline/`) | lead |
| Schema revision 1, its declarations and migration test | deep-reasoner |
| Facts F1 to F3 | builder |
| The reads module (`options_scoping/reads/` except prompts), the embedding switch | deep-reasoner |
| The baseline chain (`options_scoping/baseline/` except prompts), `reads/analyst.py`, `reads/write.py`, planned queries in `search_loop.py` | deep-reasoner |
| Deletion of the old baseline path, chat's document tools, the no-embedding switch on every scoping scope, durable papers | deep-reasoner |
| Short form and its five readers, longlist status step, baseline routes, removal of depth in code and screens | deep-reasoner |
| The Task Agent prompt edit (version 8, no depth), the status prompt, the chat tools note, basis counts on the baseline read | lead |
| Stage wording for the new baseline stages (`api/stage_vocabulary.py`) | deep-reasoner, one blurb reworded by the lead |

**Knowledge candidates**

- Chunk rows join back to the parsed text exactly, but headings live only in the locator.
- The shared acquire step embeds for the whole task, and silently embeds nothing above
  20,000 pending units.
- Any `chunk_embedding` row under the active profile counts as embedded for ever; a stub
  vector cannot be told from a real one.
- One document can have many full-text snapshots across tasks, so a line range means
  something only with its snapshot id.
- A document handle is `D` plus eight hex digits of the task's document row id, not a rank:
  several walks insert document rows at once, so a rank by creation order can shift.
- `runtime/task_plan.py` is hash-pinned as a whole file, so adding a step name to its step
  list needs a re-pin although no prompt text changes.
- A new route step must be added in six places beside `model_routes.toml` (cache modes,
  stage vocabulary, two test registries, the request capture and `scripts/step_timeouts.py`).
- The ledger wire's `unsure` clause is not stored (no column).
- A paper stored before its code part (ledger corrections, drivers, powers) is applied is
  marked by `meta.applied`; a rerun applies it once. No focused test covers that branch.
- A security warning from the harness on the Phase 4 agent ("test removal") was checked:
  the removed tests are the depth tests and the "baseline is cut at N characters" tests,
  each replaced or made void by the contract; no access, tenancy or injection test went.
- The contract package imports the ledger's state and mark values from an options-scoping
  prompt module, against that package's "no runtime imports" note (Theory of change's
  contract already does the same).
- A year or a month as a measure's newest support is stored as its first day.

**Deferred candidates**

- None yet.

## Deferred work

Seams left open → [docs/deferred.md](../../deferred.md).
