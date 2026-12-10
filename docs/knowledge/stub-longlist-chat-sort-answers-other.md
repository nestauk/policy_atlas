---
type: Testing rule
title: On stub backends the longlist chat's sort always answers "other", so no chat verb can be driven
description: "`StubAgentBackend.sort_longlist_turn` answers `other` unless a test queues a sort, so a stub run (`PA_BACKEND_MODE=stub`) cannot add, remove or assess through the longlist chat. Drive those verbs through their route tests, or through the buttons' routes in a stub run."
tags: [options-scoping, chat, stub, testing, task-agent]
generated:
  by: claude-opus/5.5
  at: 2026-12-09
sources:
  - resource: backend/src/policy_atlas/runtime/agent_backend.py
    title: "`StubAgentBackend.sort_longlist_turn`, `_longlist_other`"
  - resource: backend/src/policy_atlas/api/longlist_turns.py
    title: "the longlist chat turn and its verbs"
  - resource: backend/tests/api/test_longlist_turns.py
    title: "route tests that queue a sort"
---

# Rule

The longlist chat sorts each message with a model call (`sort_longlist_turn`) before it acts.
The stub backend answers that call from a queue that tests fill, and falls back to `other`
when the queue is empty. A stub run of the product has an empty queue, so every message is
`other`: the chat never proposes an add, a removal or an assessment, and its confirm has
nothing to apply.

# How to apply

- To check a chat verb without paid calls, use the route tests in
  `backend/tests/api/test_longlist_turns.py`, which queue the sort they need.
- In a stub run from end to end, start the same work through the button's route (for example
  the assessment's start route).
- Only a live run shows the verb with the real sort model.

The product's stub mode also has no search backend: a stub run that must find documents needs
a search double of its own.
