---
type: Invariant (verified)
title: A version check on a shared row guards every write that replaces or removes it, not only the save
description: "On a row several people edit (a shared draft), a version number that guards only the save still lets a stale copy send or delete the row over a newer save. Every destructive write (save, send-and-delete, delete) carries the version and refuses on a mismatch; the page does not start a destructive step when its own last save failed."
tags: [api, concurrency, optimistic-locking, ops, frontend]
generated:
  by: claude-opus/5.5
  at: 2026-12-01
sources:
  - resource: backend/src/policy_atlas/api/routers/ops_announcements.py
    title: "`_delete_draft`, `save_draft`, `send_announcement`, `delete_draft`"
  - resource: backend/tests/api/test_ops_announcements_router.py
    title: the draft_changed and draft_gone tests for save, send and delete
  - resource: frontend/src/ops/views/ComposeAnnouncementView.tsx
    title: "`onSend` awaits `saver.flush()`; `deleteDraft` passes `saver.version()`"
---

# Rule

A draft email on the ops pages is one row that every operator can open and change. It has
a version number that each save raises by one.

1. **Guard every write that replaces or removes the row, not only the save.** If only the
   save checks the version, an operator holding an old copy can still send the draft (the
   send deletes it) or delete it, and a colleague's newer save is lost without a word. Here
   the save, the send and the delete all carry the version the page last saw. A mismatch
   answers 409 `draft_changed` and changes nothing; a row that is gone answers
   `draft_gone` on the send.
2. **Do the check in the write itself.** `_delete_draft` deletes `WHERE draft_id = … AND
   version = …`. A concurrent save, send or delete of the same row makes it wait for the
   row lock and then see the outcome, so a stale copy never removes a newer save. When no
   row is deleted, a second read tells "changed" (the row is there) from "gone".
3. **The page does not start a destructive step after a failed save.** Before a send the
   page saves the latest text and sends only when that save succeeded. A save that found a
   newer version, found the row gone or failed shows its own dialog or line, and nothing
   is sent.

# Evidence

- `backend/src/policy_atlas/api/routers/ops_announcements.py`: `_delete_draft` (used by
  `send_announcement` and `delete_draft`); `save_draft` locks the row and compares the
  version.
- `frontend/src/ops/views/ComposeAnnouncementView.tsx`: the confirm dialog's `onSend` returns
  early when `saver.flush()` is not `"saved"`; the send passes `draft_version`, the delete
  passes `saver.version()`.
- Related: [db-row-is-the-single-flight-authority](db-row-is-the-single-flight-authority.md).
