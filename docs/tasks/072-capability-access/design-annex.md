# Design annex: 072-capability-access

The script for the ops pages' new Features tab and the Manage features page. The contract
cites this file by version. Looks live here, not in the contract.

> **Version:** 3 (version 2 plus the cohort line of 2026-12-03; direction settled by the owner, 2026-12-02; the order control is new in this version) · Mock: <https://claude.ai/artifact/Cn6cZT8ctD9iM4u9s1HbNM>
> (source: [mock.html](mock.html)) · Frozen: 2026-12-02 · Polish
> rounds: _log below_

## Rules for this slice

- The pages use the ops pages' existing parts from `frontend/src/ops/ui.tsx` (page header,
  table, row menu, dialog, form header, panel, toast) and the product's `OutlineSwitch`. No
  new look, and no new component.
- The Manage features page is the quota page (`QuotaView`) with other fields: same route
  shape, same layout, same buttons, same outcomes.
- The word on the pages is **feature**, never "flag". "Capability" appears once, as the
  example in the line under the Features title (owner's wording in the review).
- A state is a mark and a word: a filled square and "On", an empty square and "Off". A
  row with no setting shows a grey "Inherit" (owner ruling in the review; a dash read as "off").
- Every count comes from the server.
- A page has at most one primary button. The Features tab has none.
- A menu item that opens a page or a dialog ends in "…". A button does not.
- Nothing changes in the look of the product's own pages (§ The product's New page).

## Fixed example data

The example is production: Evidence search on by default, the other two off. 25 people
have an account and are not deactivated.

| Name | Kind | People | Evidence search | Theory of change | Options scoping |
|---|---|---|---|---|---|
| Nesta | Organisation | 4 | — | — | On |
| Spring pilot | Cohort | 18 | — | On | On |
| Mara Okafor (`mara.okafor@nesta.org.uk`, Nesta, no cohort) | Person | — | — | On | — |
| Tom Ellis (`tom.ellis@nesta.org.uk`, Nesta) | Person | — | — | — | Off |

People with access: Evidence search 25 of 25 · Theory of change 19 of 25 · Options scoping
21 of 25.

Mara Okafor's access: Evidence search on, from the default · Theory of change on, from
this person · Options scoping on, from Nesta.

## Surfaces and states

### The top bar

- A new section **Features** sits between Cohorts and Emails: People · Organisations ·
  Cohorts · Features · Emails · Waitlist. Route `/features`.

### Features tab (`/features`)

- **Title:** "Features".
- **Line under the title:** "A feature is a part of Policy Atlas (eg, a capability) that is
  on or off for each person. Personalised settings for an individual overrides their cohort
  settings, which overrides their organisation settings, which overrides the defaults."
- **Section "Defaults".** Line: "What a person gets when no setting applies to them. The
  order of the rows is the order on the product’s New page." A table, one row for each feature, in that order:
  Feature · Default (On or Off) · People with access ("19 of 25") · row menu.
  - Row menu: "Turn on by default…" when the default is off, "Turn off by default…"
    when it is on; then "Move up" and "Move down". The first row has no "Move up" and
    the last row no "Move down".
  - A move saves at once, with no confirm: the row moves and a toast says "Order
    saved". On failure the row goes back and the failed dialog says "Could not save the
    order."
- **Section "Settings".** Line: "Every person, cohort and organisation with a setting of
  its own. To add one, open People, Cohorts or Organisations and choose Manage features in
  the row’s menu." A search field "Find a person, cohort or organisation". A table: Name
  (a person also shows the email) · Kind (Person, Cohort or Organisation) · People (the
  member count; "—" for a person) · one column for each feature (On, Off or a grey "Inherit") · row
  menu.
  - Row menu, one item: "Manage features…". It opens that row's Manage features page.
  - Sorted by kind (organisations, cohorts, people), then by name. 50 rows, then "Show
    more", as in every ops table.
- **Empty:** "No settings yet." and, under it, "Everyone gets the defaults." No search field.
- **Search with no match:** "No settings match."
- **Loading and failure:** `Loading…`; "Could not load the features." with "Try again".
- **Never:** a switch that saves on click in a table. Every change to access has a Save
  button or a confirm dialog. (A move changes no one's access.)

### Change a default (dialog)

- **Title:** "Turn on Theory of change by default?" (or "Turn off … by default?").
- **Text, turning on:** "Everyone gets Theory of change, unless a setting on the person,
  their cohort or their organisation says off. Today 19 of 25 people have it."
- **Text, turning off:** "Only people with a setting that says on keep Theory of change.
  Their tasks stay; they cannot create new ones. Today 25 of 25 people have it."
- **Buttons:** "Cancel" (ghost) and "Turn on" or "Turn off" (primary).
- **Done:** the dialog closes, the row and the counts update, a toast says "Theory of
  change is on by default" (or "is off by default").
- **Failed:** the existing failed dialog: "Could not change the default." and, under it,
  "The table shows what is saved now. Try again, or close.", with "Close" and "Try again".
  The failed dialog for a move has the same second sentence.

### Row menus on People, Organisations and Cohorts

- People: "Manage features…" after "Set quota…".
- Organisations: "Manage features…" after "Set quota defaults…".
- Cohorts: "Manage features…" after "Set quota…".
- Each opens the Manage features page: `/people/:userId/features`,
  `/organisations/:orgId/features`, `/cohorts/:cohortId/features`.

### Manage features page

- **Back link:** "People", "Organisations" or "Cohorts".
- **Title:** "Features for {name}".
- **Line under the title:**
  - Person: "{Organisation, or not enrolled} · {in Spring pilot, Priority panel | in no cohort}".
  - Cohort: "Applies to everyone in {cohort} who doesn’t have their own setting, before
    their organisation’s. If someone is in several cohorts with a setting, on wins."
  - The cohort **quota** page (existing) changes its last sentence to match: "If
    someone is in several cohorts with a quota, the most generous one applies."
  - Organisation: "Applies to everyone in {organisation} who doesn’t have their own
    setting or a cohort’s."
- **Form card.** One field for each feature: the name, one grey sentence, and a
  three-part control **Inherit · On · Off**.
  - Evidence search: "Find and weigh the research and policy documents on a question."
  - Theory of change: "Build and check a theory of change for a policy."
  - Options scoping: "Compare policy options against a baseline."
  - With Inherit chosen, a grey line under the control says where the value comes from:
    "Inherits the default · on", "Inherits Nesta · on", "Inherits Spring pilot · on". For
    a cohort, where members can differ: "Inherits the organisation or default".
  - Buttons: "Clear and inherit" (ghost; sets every feature to Inherit and saves) and
    "Save features" (primary). Both are off while a save runs. No confirm step.
- **Panel "Current access"** (a person only): one line for each feature, from the saved
  state: "Theory of change: on · from this person", "Options scoping: on · from Nesta",
  "Evidence search: on · from the default". It updates after a save, not while the
  operator clicks.
- **Saved:** toast "Features saved". **Cleared:** toast "Features cleared".
- **Refused:** a red line with the server's message, as a sentence. **Network or server error:** "Could
  not save the features." with "Try again". **Load failure:** "Could not load this
  person’s features." (or "this organisation’s", "this cohort’s").

### The product's New page (no new look)

- A feature that is on for the person is a row the person can choose, as today.
- A feature that is off for the person is the grey "Coming soon" row, as today.
- The feature rows follow the order set on the Features tab, for everyone. A row that is
  not a feature (Mapping stakeholders) comes after them.
- Until the first answer from the server, only Evidence search can be chosen.
- When the server refuses a new task because the feature is off for the person, the form
  stays open with the person's text and a notice: "This kind of task is not available to
  you now." The picker shows the row as "Coming soon" when the person goes back.

## Scenes (mock)

1. **Features tab.** Defaults, then the four settings rows. The menu on Theory of change
   changes its default or moves it.
2. **Change a default.** The confirm dialog for Theory of change.
3. **Row menu.** People, with the menu open on Mara Okafor.
4. **A person.** Features for Mara Okafor, with the Current access panel.
5. **A cohort.** Features for Spring pilot.
6. **An organisation.** Features for Nesta.
7. **No settings.** The Features tab with the empty Settings section.

## Owner rulings

- 2026-12-02: the wireframes are good (direction settled on version 1).
- 2026-12-02: the Defaults section also sets the order of the features on the product's
  New page. New in version 2.
- 2026-12-03: in several cohorts, the most generous value wins (features and quotas).
  Replaces "the one they joined last applies" on both cohort pages. Version 3.
- 2026-12-02: a feature that is off shows as "Coming soon". Evidence search can be
  switched off like the others.

## Polish log

| Round | Phase | Date | Notes applied | Sign-off |
|---|---|---|---|---|
| 1 | build, agent pass | 2026-12-03 | The "Inherits …" line shows only under Inherit (no blank line under On or Off). The line under a form title is capped at the reading width, which also applies to the quota pages. The People column in the Settings table is wider. Proposals left for the owner: the failed dialog's second sentence; the example table's row order (the build lists organisations first, as the rule says); refusal text as a sentence. | lead |
| 2 | build, owner pass | | | owner |
| 3 | review, agent pass | 2026-12-03 | Owner rulings in the review: the example table lists organisations, then cohorts, then people, as the built sort does; a refusal shows as a sentence; the failed dialogs get "The table shows what is saved now. Try again, or close."; a refused creation keeps the form open with a notice; a feature with no setting shows "Inherit" in the Settings table, not a dash; the owner rewrote the line under the Features title and removed "Staging and production keep their own defaults." Design lane fixes: the Feature column takes the spare width, so the row menu lines up with the other ops tables; the Inherit · On · Off control is described by its help sentence and its "Inherits …" line for a screen reader; a switch changed while a save runs is kept; a move cannot start while another saves; the Current access panel's rows match the quota page's panel; curly apostrophes in the cohort quota line. | lead |
| 4 | review, owner pass | | | owner |

## Deferred polish

- Manage features for several ticked people at once (the People selection bar). Not in
  this slice.
- A Features column on the People table. Not in this slice; the Features tab and the
  Current access panel answer the question.
