# Labs editing: the product-code change that would wire "Run another round"

The Labs prototype records source edits (`labs/editing/ops.py`, one `source_edit` object per
task: exclusions with reasons, DOIs added, who did each). `edit.run_round` refuses with
`labs_not_wired`, because no existing mechanism lets the pipeline use the edited set without a
change to product code.

## Why the existing paths do not work

- **A new walk** (`POST /tasks/{id}/runs`, `api/routers/runs.py:create_run`) runs the whole
  approved plan again: it searches afresh, so excluded sources come back and the cost is a full
  walk. The select step does have `exclude_ids` / `must_include_ids`
  (`evidence_search/corpus/select.py:_parse_directive`), but they reach select only as a
  mid-walk steering overlay (`runtime/runner.py:_extend_overlays`, `pending_overlays`); at walk
  start the compiled plan writes `{"selection": {"budget": …}}` over the scope context
  (`runtime/runner.py:_apply_directive`), and select only runs at deeper analysis depths.
- **Synthesise alone** (`evidence_search/synthesis/synthesise.py:synthesise_scope`) takes its
  source set from the scope's effective screened-in rows (`_load_screened_chunks`,
  `_load_corpus_profile`, both through `effective_screen_rows()`), with no exclusion input, and
  there is no runner entry that runs one component outside a walk.

## The smallest change that would wire it

1. **Synthesise honours an exclusion list** (about 10 lines). In `synthesise_scope`, read
   `context.context.get("source_edits", {}).get("exclude_tss_ids", [])` and drop those
   `task_source_snapshot_id`s in `_load_screened_chunks` and `_load_corpus_profile`
   (one `.where(... .notin_(excluded))` each).
2. **A "re-synthesise" walk** (about 100 to 150 lines in `runtime/runner.py`, plus one route or a
   Labs `start_run` caller). It opens a `capability_run` on the last successful walk's evidence
   scope, reuses that walk's upstream run references (as `REPLACEMENT_RERUNS` already does
   mid-walk), merges `{"source_edits": {...}}` into the synthesise directive and runs only
   `synthesise`. The result is a new artefact; the old one stays.
3. **Added DOIs** reuse the existing DOI-only acquire: `search_loop.py` acquires exactly the DOIs
   in scope context key `lookup_dois` (`USER_DOIS_KEY`), as the theory of change's study
   searches do. The re-synthesise walk would run `acquire → screen_abstract → classify →
   appraise → ingest_full_text` for those DOIs first, then synthesise over the edited set.

Steps 1 and 2 alone give "remove sources and rebuild"; step 3 adds "add by DOI".
Once wired, `edit.run_round` calls it through `start_run` with
`depends_on=[{"kind": "source_edit", "id": …, "revision": …}]`, so a later edit marks the round
stale.
