---
type: Convention
title: A mutation that commits and then waits for async work never errors after the commit — it returns what it made
description: The verb add once committed the option, then waited for its option search's walk row and raised on timeout, a 500 for a mutation that had happened; the chat's pending action stayed pending, so confirming again minted a second option and search. As built, the option and its queued search are one transaction and the pending action is consumed inside it.
tags: [api, idempotency, two-phase, longlist, chat, task-045, convention]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: "backend/src/policy_atlas/api/longlist_actions.py"
    title: "`add_option` (one transaction, `queue_run`), `admit_longlist_action`"
  - resource: "backend/src/policy_atlas/api/longlist_turns.py"
    title: "`backend/src/policy_atlas/api/longlist_turns.py` (`complete_in_commit`)"
  - resource: "../tasks/045-scoping-longlist/verification.md"
    title: "[045 verification.md](../tasks/045-scoping-longlist/verification.md) \u00a7 Review findings (A4, deviation 48)"
---

# Rule

Once a mutation's transaction has committed, nothing after it may turn the response into an
error. A wait for follow-on async work (a walk row appearing, a job starting) degrades to "made,
still queued" — the response names what was made and says the follow-on is pending.

And anything that marks the request as done (a chat's pending action, an idempotency record) is
written **in the same transaction as the thing made**, never after it.

As built (`api/longlist_actions.py`, `add_option`): the option, its History event, the
search's intent record and the search itself (a `queued` run, `queue_run`) are written in one
transaction, so there is nothing left to wait for after the commit; it returns
`OptionAdded(option_id, capability_run_id)`. The chat path passes `in_commit`, so the pending
action is completed inside the option's commit.

# Why

Found by three lanes of the 045 review stack (code-review A4, adversarial, contract deviation 48).
The failure compounds: a post-commit 500 tells the caller nothing was done, and a retry path that
reads "still pending" makes the duplicate certain.

# Watch out

- The queued search fences by itself: it is a parentless run, so a second add while it is
  `queued` or `running` is refused `run_active` (`admit_longlist_action` reads
  `active_parentless_walk`, whose statuses include `queued`).
- Same family: [db-row-is-the-single-flight-authority](db-row-is-the-single-flight-authority.md).
