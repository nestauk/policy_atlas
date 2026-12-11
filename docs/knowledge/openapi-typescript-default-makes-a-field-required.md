---
type: Convention
title: A response field with a plain default becomes required in the generated TypeScript
description: "openapi-typescript turns a response property that has a default into a required field. For a field that an older server may leave out, declare it with Field(default_factory=...), which keeps it optional in the generated type."
tags: [api, openapi, frontend, pydantic, generated-types]
generated:
  by: claude-fable/5.2
  at: 2026-12-03
sources:
  - resource: backend/src/policy_atlas/api/contract/tenancy.py
    title: "MeOut.features"
  - resource: frontend/src/api/gen/types.ts
    title: "MeOut: features is optional"
---

# Rule

`make openapi-sync` writes the frontend's types from the API's schema. A Pydantic field
written as `features: list[FeatureOut] = []` puts a `default` in the schema, and the
generator then makes the TypeScript property **required**: the server always sends it.
`Field(default_factory=list)` puts no `default` in the schema, and the property stays
**optional** (`features?:`).

Use the default factory when the web app must cope with an answer that does not have the
field, for example a new web app that talks to the previous server for a few minutes during
a deploy. The optional type then makes the compiler ask for that case.

Because a plain default makes the property required, a new field on a read model (for example
`awaiting_shortlist_review: bool = False` on the task read) breaks the frontend's mock fixtures
and test data until each of them carries the field. Budget for that edit when you add one.

# Evidence

- `MeOut.features` in `backend/src/policy_atlas/api/contract/tenancy.py` and its type in
  `frontend/src/api/gen/types.ts`.
- `frontend/src/lib/capabilities.ts` (`capabilityRows`) handles the missing field.
