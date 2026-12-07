---
type: Frontend rule
title: Reading a query again in an error handler can unmount the form that shows the error
description: "When a page decides from a query whether to show a form, an error handler that invalidates that query can remove the form, with the person's text and the error notice, in the same moment. Keep what is already open, and let the new answer apply to the next choice."
tags: [frontend, tanstack-query, forms, features]
generated:
  by: claude-fable/5.2
  at: 2026-12-03
sources:
  - resource: frontend/src/views/NewTaskView.tsx
    title: "NewTaskView: the opened capability stays while the URL names it"
  - resource: frontend/src/api/mutations.ts
    title: "useCreateTask onError"
  - resource: frontend/src/views/NewTaskView.test.tsx
    title: "keeps the form, the typed question and a notice when the feature was switched off before Start"
---

# Rule

If a query's answer decides whether a form is on the page, do not let a refetch of that
query take away a form the person is filling in. Remember what was opened and keep it
while the address still names it. The new answer applies when the person goes back to the
choice.

# Why

Task creation answers `capability_not_enabled` when an operator switched the feature off
after the page loaded. The error handler read `/me` again so that the picker would show
"Coming soon". The New page chose between picker and form from the same `/me` answer, so
the form went away with the typed question and the failure notice, and the person saw the
picker with no explanation. `/code-review` found it; no test had covered the path.

# Evidence

- `NewTaskView.tsx`: the `opened` state. The page test named in the sources.
