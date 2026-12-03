---
type: Checklist
title: A new model route step is registered in several places beside the route file
description: "Adding a step to `[steps]` in `model_routes.toml` also means entries in the cache-mode table, the step verbs, two test registries and the step count in `test_model_routes.py`, the request capture (and its regenerated JSON), `scripts/step_timeouts.py`, and for a reads step the stub backend. Most are caught by a test; the timeout script and the stub are not."
tags: [models, routes, configuration, prompts, checklist]
generated:
  by: claude-opus/5.5
  at: 2026-12-02
sources:
  - resource: backend/src/policy_atlas/model_routes.toml
    title: "`[steps]`"
  - resource: backend/src/policy_atlas/evidence_search/synthesis/cache_modes.py
    title: "`CACHE_MODES`"
  - resource: backend/src/policy_atlas/api/stage_vocabulary.py
    title: "`STEP_VERBS`"
  - resource: backend/tests/core/test_model_routes.py
    title: "`STEP_TIER_AND_EFFORT`, `STEP_TIMEOUT_S`, `len(route.steps)`"
  - resource: backend/tests/core/capture_requests.py
    title: "`ENTRIES`; `tests/core/data/request_capture_responses.json`"
  - resource: scripts/step_timeouts.py
    title: "`Site` rows"
  - resource: backend/src/policy_atlas/options_scoping/reads/reads_backend.py
    title: "`StubReadsBackend`"
  - resource: ../tasks/059-scoping-assessment/verification.md
    title: "§ Review handoff, knowledge candidates"
---

# Rule

A new step under `[steps]` in `backend/src/policy_atlas/model_routes.toml` (see
[model-pin-per-surface](model-pin-per-surface.md): every call site has its own step) also needs:

1. its cache mode in `evidence_search/synthesis/cache_modes.py` (`CACHE_MODES`);
2. its progress verb in `api/stage_vocabulary.py` (`STEP_VERBS`);
3. its tier and effort in `STEP_TIER_AND_EFFORT` and its timeout in `STEP_TIMEOUT_S`, both in
   `backend/tests/core/test_model_routes.py`, and the step count there (`len(route.steps)`);
4. an entry in `backend/tests/core/capture_requests.py`, then the capture regenerated with
   `REQUEST_CAPTURE_UPDATE=1` (`tests/core/data/request_capture_responses.json`);
5. a `Site` row in `scripts/step_timeouts.py`, or the step's traces show as "unmapped";
6. for an options scoping reads step, a canned answer in `StubReadsBackend`
   (`options_scoping/reads/reads_backend.py`), or stub runs (`PA_BACKEND_MODE=stub`) cannot
   reach it.

Items 1 to 4 fail a test when missed; 5 and 6 do not.

A new **walk step** (a component name in `runtime/task_plan.py`, such as
`OPTIONS_SCOPING_STEPS`) is a different list. `task_plan.py` is hash-pinned as a whole file
(`scripts/prompt_hashes.json`), so adding a name there needs a re-pin although no prompt text
changes; see [prompt-hash-guard-hashes-whole-module](prompt-hash-guard-hashes-whole-module.md).

# Why

The options scoping rebuild added nine route steps and one more in its review; each needed the
same round of edits, found one failing run at a time.
