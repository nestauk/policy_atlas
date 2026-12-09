---
type: Capability spec
title: Options Scoping — component skeleton
description: The OS components — the Evidence search spine reused as is at longlist depth, three OS variations, two new components, and the named compositions (baseline, assess, full run) that give the three depths.
tags: [capability, options-scoping, components]
timestamp: 2026-12-08
---

# Options Scoping — component skeleton

The components, their origin in the Evidence search (ES), their declared I/O, realisation and
gating. Distilled from
[options-scoping-concept.md](../../sources/options-scoping/options-scoping-concept.md) (§ Shape,
§ Architecture stance, rulings 2–6, 9, 11, 12, 14, the review-round rulings 15–44). Shared tools
and the findings schema are owned by
[../../system/execution-orchestration.md](../../system/execution-orchestration.md) and
[../../system/data-model.md](../../system/data-model.md); the ES components referenced below are
specified in [../evidence-search/components.md](../evidence-search/components.md).

**Reuse rule (owner, 2026-09-07).** Components are discrete so they can be shared across
capabilities and combined into gradations of one
([vocabulary.md § Components](../../vocabulary.md)). Every OS component is marked **is ES** (an
Evidence search component, possibly parameterised), **ES modified** (a variation: a new object,
template or field set) or **new**, and every "new" is justified. The ES's mandatory spine —
acquire, screen, classify, appraise — runs **as is** at longlist depth, **without ingest**: the
longlist is built from titles and abstracts, and task 3 fetches full text for shortlisted options
([task 046 contract](../../../tasks/046-longlist-refinement/contract.md), R13; owner: "remove ingest, full text fetched in task 3"). OS adds four
variations (plan slots, `longlist`, `constrain`, `theme`) and, up to the shortlist, three new
components (`inherit`, `option_profile`, `shortlist`), with its own reading chain for the
baseline and the assessment (§ 9–11); `inherit` is now **shared**, the Evidence search having adopted it for the reverse direction (ruling 48).
The three depths of ruling 3 are **compositions** of these components, not components themselves.
Honesty about what "reuse" means (pass-3 review): by the execution contract's I/O test, `longlist`,
`constrain` and `theme` are OS components in their own right, **built on the shared ES engines** (the
two-stage grouping engine and deterministic coverage utilities; the per-item judgment fan-out) —
nothing is mirrored, but their I/O is new. Reuse of the spine also asks **declared changes to
ES interfaces** (ruling 43): `extract` registers the **intervention profile**, run
over every screened-in document ("abstract profile" until task 045, owner naming D3). The baseline,
the assessment pages and the report are **not** written by the ES's `synthesise`: OS has its
own reading chain, one set of components serving the baseline and the options — the **first
read**, a **ledger** (measures for the baseline, schemes for an option), **analysts with
tools**, and **one writer** (§ 9–11). Stages are fixed; inside a stage the model decides under
guidance in the prompt, and no stage has a coded rule for what the model must conclude. The
**screen is unchanged**: it screens for relevance only. The execution contract was amended
2026-09-07 to say components are shared across capabilities (ruling 40).

```
[0 inherit] ─▶ 1 plan ──▶ ⟨baseline⟩ ══gate: confirm plan against baseline══▶
   suggest ─▶ 2 acquire: broad search + option searches (child walks, acquire only) ∥ 3–5, 10 on held documents
     ─▶ join ─▶ 3 screen ─▶ 4 classify ─▶ 5 appraise ─▶ 10 extract(interventions) on new documents
     ─▶ 6 longlist ─▶ 6a option_profile ─▶ 7 constrain ─▶ 7a theme ─▶ 8 shortlist
                                       (the ES spine as is, then the longlist; runs over every option)
     (the shortlist walk runs `shortlist` alone, on an appetite change or Suggest more)
   ══gate: "Assess these N"══▶ ⟨assess⟩ per shortlisted option, in parallel ─▶ 11 report ─▶ export (Share seam)
                                     └──▶ ⏸ ⟨full run⟩ per option = the whole ES chain as a child task (user-triggered)
```

- ✅ **Two gates are structural, not discretionary.** Nothing after the baseline runs until the
  user confirms the plan against it; nothing after `shortlist` runs until the user says assess
  (rulings 2, 3). *(Owner ruling 2026-09-09, task 044: structural in every attended mode; under
  **unattended** both gates pass on standing defaults, recorded and flagged, and unattended is
  never the default — [capability.md § Check-in points](capability.md).)* Re-runs after a plan change apply deltas (❓ granularity, concept open
  question 7).
- ✅ **The spine runs over every option; ⟨assess⟩ runs over the shortlist only.** This is the cost
  model: everything before the second gate is the ES's cheap per-document envelope work plus
  clustering; everything after it is per-option full-text reading, paid for only on options the
  user kept.
- ✅ **Classify and appraise run at longlist depth** (owner, 2026-09-07), so every option carries
  a **source-quality profile** of its mentioning documents before assessment — never called "how
  sure" (ruling 33). For the baseline and at assessment depth, full text is fetched and parsed
  with line numbers, and not embedded, each source carrying `text_basis` (full text | abstract
  only) — the label ruling 16 needs; at longlist depth every source is *abstract only* (task
  046, R13).

## Components

**Universal core, ambient to every component:** `search`, `retrieve`, `lookup`, `appraise`,
`produce-grounded-block`, `escalate`, `clarify`.

| # | Component | Origin | What OS uses it for | Realisation | Gating |
|---|---|---|---|---|---|
| 0 | inherit | **shared** — new in OS, adopted by the Evidence search (ruling 48); a thin procedure over Links, authored once, what crosses depends on the source task's kind | seed the plan, the pool, the longlist and — from a deep search — the extracted findings, from a linked Evidence search task | procedure | optional; user chooses the task |
| 1 | plan | system plan-as-object instance (the ES plan UI), OS slots | the scaffolded Task Agent conversation → plan object: target unit, setting and Where as three slots, four constraint kinds (boundary · consideration · preference · evidence restriction), entry branch, risk appetite | agent (lead-authored prompt) | mandatory; gate: confirm |
| 2 | acquire | is ES (no ingest at longlist depth — task 046, R13) | `search` with intent = the plan, an option or a variant; source policy for the baseline; seed corpus from `inherit` | procedure | mandatory |
| 3 | screen | is ES, stage 1 only, **unchanged** | title-and-abstract consensus screen for relevance, plan as intent (compiled to carry the target unit read wide and the outcomes, no setting; for the baseline, the place explicitly; in the longlist intent the place in the plan's words is the user's place, not a criterion, by a rule in words — task 045 D20; task 046, R15, R74); an **evidence restriction** (ruling 23) is the search directive's country-group, year and language filters applied at retrieval — never here (owner ruling on decision-sheet row C1, 2026-09-09) | per-doc fan-out | mandatory; **no stage 2 in OS** |
| 4 | classify | is ES | primary evidence type + open tags per screened-in document; Unknown and Non-evidence shown as their own buckets in an option's source-quality profile (a non-evidence document counts as a mention, never as evidence); Unknown is not resolved within scoping (ruling 43) | per-doc fan-out | mandatory |
| 5 | appraise | is ES | quality tier per document under the versioned rubric; the per-option roll-up happens in `longlist` | per-doc fan-out | mandatory |
| 6 | longlist | ES characterise, **modified** — unit = intervention profile record (or finding), many-to-many | the first characterise machine at option grain: cluster **intervention profile records** (or extracted findings where a deep search was inherited) into options — a document may support several options *(the second machine, options into themes, is `theme`, § 7a)*; per-option coverage (documents by role, evidence type and tier; where tried in two levels; the folded *tried on* and *measures* kinds; example programme names; counts by plan outcome); entrants without documents; option schema (specified design, relations, *also found as*); the lever type and the ambition are written by `option_profile` (§ 6a); once the list is built, each option's **status** against the baseline's measures ledger (§ 6) | procedure + agent | mandatory; ✅ shown to work at option grain by check 3 (task 045) |
| 6a | option_profile | **new** — nothing in the ES judges an option against a baseline | per option: the lever type (primary and secondary, with a reason), the ambition, the nine lines of "What it would take" (the ninth is Potential impact), the setting; per list: the two folding calls (*tried on*, *measures*); per option: one generated sentence per place its evaluating documents name, trace-checked, with a template fallback (task 046 amendments 2–4; R37, R55, R80) | one call per line over the whole list (judgment model); the folds and the sentences on the mini model | mandatory; **a spine step**: a failure fails the walk; runs before `constrain`, so an excluded option has its profile |
| 7 | constrain | ES screen, **modified** — object = option, criteria = the plan's constraints | the plan's boundaries and the three default screens, judged on the specified design as a kind of action; the authority label when the plan holds a who-can-act consideration; reasoned guesses for preferences | per-option fan-out (LLM judgment, checkable, cited when corpus-based) | mandatory; every exclusion carries its constraint |
| 7a | theme | ES characterise, **modified** — unit = option, after `constrain` | groups the **included** options into generated themes, each with a one-line "what it does"; an excluded or merged option is in no theme | procedure + agent | runs on every longlist; **not a spine step**: a failure degrades the walk and the options show under "No theme" |
| 8 | shortlist | **new** — an allocation of reading effort over options has no ES analogue | one model call over the full card text of every included option, the plan, the baseline and the risk appetite: about five places, one reason each, and a note on what the set leaves out; code checks only the hard things | agent + code checks | mandatory; user adds/removes on top; re-run alone as the shortlist walk |
| 9 | first read | **new** — the ES reads chunks, not whole documents | one read of each held document: notes in its own words, each with an exact quote and its line numbers, an outline, and a card of one or two sentences; stored, never changed; serves the baseline and the assessment | per-document fan-out | every held document, for the baseline and inside ⟨assess⟩ |
| 10 | extract | is ES, **one new profile** | **intervention profile** over every screened-in document at longlist depth, with no `select` step (the interventions each abstract covers, each with its role and stated design features; setting, study geography and study country, unit, outcome, programme name; three tags against the plan — unit, outcome, object; reused by memo; task 046, R3, R63, R72, R73) — the source of `intervention_profile_record` rows (ruling 43; task 045 D3, D24); inherited findings reused at finding grain (ruling 35). Not used inside ⟨assess⟩ | per-source fan-out | intervention profile mandatory |
| 11 | ledger · analysts · writer | **new** — one pattern for the baseline and the options | a **ledger** built from the first reads (measures for the baseline; schemes for an option); **analysts** as a tool loop over the held texts (a document's notes, a word search, a read of a line range), one working paper per question; **one writer** per output (the baseline, an assessment page, the report) | agent-loop | per composition |

**Named compositions** (the three depths, ruling 3; not components):

| Composition | Made of | Runs |
|---|---|---|
| ⟨baseline⟩ | acquire (searches planned across the lead department, the other departments that bear on the problem, and each nation or tier with relevant powers; Overton and OpenAlex only in v1; the coverage statement names live official statistics and departmental pages as not searched — ruling 43) → screen → fetch and parse full text with line numbers, no embedding, with a **first read** of every document that passed, which starts as the document's text lands → **measures ledger** (in batches, then merged) → **analysts** (the problem now and the gap to any target; the drivers and their sizes; what is in place, what is changing and who holds the powers, which checks and corrects the ledger; how well current measures work, the trend and the cost of inaction — side by side; then what is contested, which receives them) → **one writer**; stores the drivers, the corrected ledger and the powers by level beside the text | once, after plan confirmation; the run pauses after it |
| ⟨longlist depth⟩ | suggest → the broad search and an **option search** per entrant (child walks, acquire only, in parallel), while screen → classify → appraise → extract(**intervention profile**) run over the documents the task already holds → *join* → the same steps over the new documents only, so every screened-in document passes once → longlist → option_profile → constrain → theme → shortlist (task 045, deliverable 3; task 046, R13, R18, R28, R37) | over every option; the Result is the longlist until assessment (ruling 50) |
| ⟨assess⟩ | **plan the searches** in six lanes → **option search** → screen → fetch and parse full text, no embedding, with a **first read** of every held document, which starts as the document's text lands → **scheme ledger** → orientation for the analysts → **six working papers** → the chain's claims, their placements and the computed balance → **one writer** writes the page → the preference checks; then, after every option, the **report**. "How sure" = the analyst's judgement in words, with the computed balance as a cross-check; schemes are counted, not documents | per shortlisted option, at most ten, in parallel, on "Assess these N" |
| ⏸ ⟨full run⟩ (deferred) | the whole ES chain (incl. classify, select, stage-2, full extract, group) as a **child Evidence search task**, opened by the child's `inherit` from the scoping task (the option's design, documents, light findings, user context and evidence scope — ruling 48) with the profile template; its report **is** the option profile, shown in place in the scoping task (ruling 47) | per option, user-triggered (ruling 9) |
| export | the Share/export seam (arch §10; no contract yet), not a component | user-triggered |

## 0 — inherit (optional; ruling 22; shared, ruling 48)

Authored once and used by both capabilities: the input is a Link, and **what crosses depends on the
source task's kind**. This section is the scoping direction (from an Evidence search task); the
Evidence search direction (from a scoping task, the child full run's normal case) is
[../evidence-search/components.md § 0](../evidence-search/components.md).


- **In:** one or more linked Evidence search tasks (links are many-to-many; owner amendment
  2026-09-09 on decision-sheet row A6 — where several feed one, the plan takes the user's own ask
  and the linked questions are context, the pool is the union, each suggestion carries its
  task). **Out:** a draft plan seeded from its question; its
  screened documents queued into the pool, flagged *inherited* for re-screening against the
  scoping plan; its report's body handed to `suggest`, whose options drawn from it are labelled
  "from your evidence search" with the report section named — the report is an input to
  `suggest`, **never a source of records** ([task 045 contract](../../../tasks/045-scoping-longlist/contract.md), finding A15; owner: "the source would be
  the AI written synthesis"); its documents' **intervention-profile records** where they exist
  (the memo is task-keyed, so an inherited document is profiled again in the receiving task; a
  cross-task memo is a recorded seam, A22); and, **when the linked task ran the deep chain, its
  extracted findings** (`intervention_outcome_finding` / `implementation_context_finding`, at
  finding grain with the intervention named) — the best possible input to `longlist`, since a
  finding already isolates one intervention from a document that may discuss several (owner,
  2026-09-07). ⟨assess⟩ reuses those findings **at finding grain**: it skips only the extraction
  requirements a finding satisfies for the specified option and the same source snapshot, fills
  or labels the rest, and reconciles profile, version and coverage before counting (ruling 35).
- ✅ Nothing inherited is trusted because it was found before: inherited documents are
  re-screened; their classification and appraisal are **read from the linked task's pinned run**
  through `task_link` and shown as inherited, never copied, and a re-run in the scoping task is a
  plan setting or a user action (owner ruling 2026-09-09 on decision-sheet rows A6 and A7, closing
  the earlier 🟡; [data-model.md § Links between tasks](../../system/data-model.md)); inherited
  rows take the fait-accompli path like any suggestion. (Task 045, A3 and D23: an inherited
  row keeps its **origin** — OpenAlex or Overton as acquired — and is inherited because the inherit
  step created it (owner: "origin stays the original source; inherited = created by the inherit
  step"); classification and appraisal are **read across through one resolver** that returns, per
  document, the evidence type and quality tier with their provenance (this task's own scope, or a
  linked task's pinned run) and an explicit *absent*; a tier under a different rubric version is
  re-appraised rather than mixed. Owner: "I think it would make sense to have documents be able to
  be read across tasks rather than just copying them over … laying the groundwork for [a
  meta-analysis capability]". No general cross-task layer is built.) Acquired source snapshots cross with the Link. Uploaded
  snapshots (task-private in the data model; no upload feature exists yet) do **not** cross
  automatically — the inherit contract of the day uploads ship decides the mechanism (ruling 43).
  ✅ The run acquires beyond the inherited set; the
  Sources tab states inherited versus added. Fallback if a contract must trim: question and
  documents only. Kept as its own component so the inherited-versus-added accounting has one
  owner (owner, 2026-09-07).

## 1 — plan

- **In:** the user's question (or, in the sense-check branch, a named option); the conversation.
  **Out:** the plan object — question · what we are trying to change · who or what should change
  (target unit) · where · setting (optional) · outcomes · constraints (each tagged *from your
  question* / *assumed* / *your call*), of four kinds: **boundary** (what the option is or must
  not be; can exclude at the longlist; shown as "requirement"), **consideration** (what the
  adopter has or lacks, who can act, or how far evidence from elsewhere applies; it names the
  line of "What it would take" it speaks of and whether the user stated a limit; it never
  excludes; read at the shortlist and the assessment), **preference** (what the option achieves;
  checked at assessment) and **evidence restriction** (where evidence may come from). A
  statement of who can act is a consideration on the line "who decides"; there is no plan slot
  for it ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md) amendment 2, R34, R53; owner: "Yes these 5 kinds feel right." ·
  "Maybe we should just have it sit in consideration rather than necessitating a who decide
  slot?") · plan steps · check-ins (rulings 1, 12, 23, 25). The user's words for what they want
  are the intended change; the Task Agent proposes outcomes that evidence can be read against,
  tagged *assumed* (A5). When Where is below national level the Task Agent asks once who can act
  and stores the answer as a consideration on "who decides" (R38).
- ✅ **Target unit, setting and place are kept apart** (task 046, R19). The target unit says who
  or what should change and holds no place and no setting; the place is Where; a setting is
  either a requirement or, when the user states it without requiring it, an entry in Your
  context. Owner: "We should separate the target unit (who/what the intervention is for), from
  the target intervention setting and geography. But they are still important context of what
  the user wants, and will feed into things like transferability assessment."
- ✅ Branches on the two jobs: *explore the option space* vs *sense-check one option* (ruling 25:
  the latter seeds the working set with one option as added by you with its specified design, and
  the agent infers problem, target unit, outcome and place for the user to confirm). There is no depth setting for now. ✅ A plan object in the system sense
  ([plan-as-object](../../system/plan-as-object.md)), compiled to the run configuration; ❓ the
  scaffolding chat as a shared component with ES (open question 8). ✅ Prompt-bearing:
  lead-authored under [prompting.md](../../system/prompting.md).
- ✅ **Options you already have in mind** ([task 045 contract](../../../tasks/045-scoping-longlist/contract.md), D19, accepted by the owner as a spec
  addition): an optional plan slot, asked once, holding the options the user named in their own
  words, each with a specified design the Task Agent proposes back; every named option is an
  entrant, *added by you*, with its own option search in the longlist walk, and holds an *added
  by you* place on the shortlist. ✅ **"Transferable to
  *Where*" is a default preference** on every scoping plan (D22; owner: "Should be a default
  preference"): kind preference, origin *assumed*, its text following Where until the user edits
  it, removable, checked at assessment, with no reasoned guess before it.
- ✅ **Risk appetite** is one plan field with three answers in words — *Only options tried
  elsewhere* · *Mostly tried, one or two new* · *Include the biggest ideas, even untested* — the
  middle by default. The Task Agent offers it once in the planning conversation,
  and never infers it from the plan's wording; the user changes it later from the plan document
  or the shortlist view. It sets the mix of tried and untried places on the shortlist, never an
  order, and a change of appetite alone does not make the longlist stale.

## 2 — acquire · 3 — screen · 4 — classify · 5 — appraise (the ES spine, as is) · extract(intervention profile)

- **In:** the plan (or an option / variant as intent; or the baseline's source policy). **Out:**
  the screened-in document set with, per document: evidence type and tags (classify), quality tier
  under the rubric version (appraise), `text_basis`, and — from **extract's intervention profile**
  (ruling 43; named by the owner in task 045, D3) — the interventions the abstract covers (none /
  one / several), each with its role, its stated design features, setting, study geography and
  study country, unit (who or what it was delivered to: people, organisations, sites or
  things), outcome and programme name, and three **tags against the plan** — unit (*on target ·
  adjacent · other*), outcome (a plan outcome, or *other*) and object (*the plan's object ·
  option · neither*) — so the screens in `constrain` run on abstracts and `longlist` clusters
  the records. The profile receives the plan's target unit, outcomes and intended change as
  reference for the tags only; what it records from the abstract does not change. Tags sort;
  they never drop a record ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md), R3, R63, R72, R73). **Setting** is the kind of
  place where the recipient meets the intervention (school, home, workplace, primary care);
  never a country, a region or a named body; empty for a system-level instrument. A **place**
  is a country, a region, a city or a named area; never an organisation, a person, a programme,
  a document or a date; the study country is the country of the stated place, every country
  named, as its short English name, "multiple" for a group (R72, R87). **A document with a
  title and no abstract is not profiled**; it stays in Sources and in the counts. Non-evidence
  documents are profiled (R17). Study geography and study country are read from the abstract
  text, never inferred from publication metadata.
- ✅ **The longlist intent is PICO-shaped, without Where and without setting** (task 045 D20;
  [task 046 contract](../../../tasks/046-longlist-refinement/contract.md), R15, R19, which reopens D21): the target unit, **read wide** — the plan's
  population or a wider or adjacent one passes — (P), the intervention left open (I) and the
  plan's outcomes (O); no comparison before assessment. The screen's error cannot be seen or
  reversed, so it is wide; `constrain` judges the option, where an error is visible and
  reversible. Owner: "we shouldn't let that stop potentially transferable evidence not getting in
  at the screen step". A setting requirement is checked by `constrain`. **Where is never a filter
  in retrieval** — not query generation, not the screen, not acquisition ranking (owner: "Directly
  saying Z in the search scope may constrain the results too much"; "maybe the where is more
  useful for screening or ranking, probably not as much for query generation" — screening and
  ranking were then ruled out for the same narrowing reason). **The place in the plan's words is
  the user's place, not a criterion**: every prompt that reads the plan carries the rule in words
  ("judge as if the question named no place"), and no code strips the place (task 046, R74;
  the strip deleted on the owner's ruling, 2026-10-12). Where is shown on the way out as **where
  tried**, in two levels from the record: the country the study names (`study_country`; a
  country · "multiple countries" · "other" for a stated place with no country · "not stated")
  and the place as written beneath it; no fallback to publisher, journal or publication country;
  no grouping against Where (the *United Kingdom · comparable systems (OECD) · other* groups of
  task 045 are gone — task 046, R59, R72; owner: "that OECD rule feels weak"); never a filter,
  never a verdict; it returns at transferability (task 3).
- ✅ `acquire` is ES acquire with `search` as the only egress verb; at longlist depth no full text
  is fetched: the longlist is built from titles and abstracts, and task 3 fetches full text for
  shortlisted options (task 046, R13; owner: "remove ingest, full text fetched in task 3").
  ✅ `screen` is ES stage 1 with the plan as the id-keyed
  intent record; **no stage-2 full-text confirmation in OS** (ruling 3). ✅ An **evidence restriction**
  (ruling 23; "evidence-scope constraint" in the frozen source) is the Evidence search's search
  directive — country group, years, languages — applied at retrieval, never on options and never
  in the screen; the Sources statement says it filters by where a source was published, not where
  a study was done (owner ruling on decision-sheet row C1, 2026-09-09). ✅ Suggested,
  inherited and user-added options — and every **variant** (ruling 15), whose
  intent is its specified design — get their own **option search**, so
  every entrant is treated the same (concept § Shape 2). (Task 045, D6, D25, D26: the option
  search is a tool that takes the specified design as its only input and runs as a **child walk**
  under its own targeted intent record. In a longlist walk the child **only acquires**, and the
  longlist's broad search is a child walk too; their documents join the pool. The longlist walk
  screens, classifies, appraises and profiles the documents it already holds while the searches
  run, then the rest after the join, so it processes the whole pool **once**, against the plan
  (task 046, R18). The entrant is a seed in the
  clustering. The option search that *Add an option* starts keeps the full chain, without
  ingest, and screens the documents it acquired (R16). Owner: "We should have targeted acquire at the longlist stage … if we don't do top-down searches
  at the longlist stage we could omit options that the user might be interested in"; "I was
  thinking the mini evidence searches function as essentially a tool which the task agent runs";
  "let's go with option search". The spec's **mini evidence search** stays the assessment-depth
  term — [capability.md § Depths and modes](capability.md).)

## 6 — longlist (characterise, modified)

- **In:** the screened-in set with its per-document columns; the plan; the baseline; a **corpus
  digest** (the distinct intervention names with their record counts by role); the
  entrants (`suggest`'s options and the plan's own); inherited, user and ministerial additions.
  **Out:** the longlist — options (name, one-sentence description, **specified design**,
  constituent interventions with their documents, stated outcomes served, relations *variant of*
  / *part of*, *also found as* for merged duplicates and folded seeds) with **per-option
  coverage** (documents by role, evidence type and quality tier; where tried in two levels; the
  folded *tried on* and *measures* kinds; example programme names; counts by plan outcome) —
  the longlist metadata, shown as a **source-quality profile**, never as "how sure" (ruling
  33). `longlist` makes the list: the options, their documents and their coverage. It writes no
  lever type and no ambition; `option_profile` does ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md) amendment 2, R37; owner: "I
  think it is its own step. But then what does the longlist step do?" · "Doesn't the lever
  type also conceptually belong more in profile?"). The themes are made by `theme` (§ 7a),
  after `constrain`.
- ✅ **The ES characterise machines, at option grain, in two components**: in `longlist`, the
  bounded two-stage LLM grouping (discover, then assign, code-enforced exhaustiveness, an explicit
  unclustered bucket) discovers *options* rather than landscape themes, and the deterministic
  coverage/patterns run per option instead of per run; in `theme` (§ 7a), the same grouping groups
  the included options into themes. **Different, and why it will not work off
  the shelf** (owner, 2026-09-07): characterise assigns each *document* to one theme, and **a
  document is not an option**. Documents discuss bundles, name several interventions, and —
  systematic reviews especially — cover many intervention types. So the **unit of assignment is
  the intervention profile record**, not the document: at longlist depth the records come from
  `extract`'s intervention profile (the interventions the abstract covers); where a deep search was
  inherited, the unit is the extracted finding. Assignment is **many-to-many**: one document may
  support several options and counts once per option it covers; a review's contribution is
  visible as such ("3 of 12 documents are reviews spanning several options"); a bundle is one
  option, and its components are named on its card; discovery mints no package (task 046, item
  4) — *part of* stays for the user's actions and task 3. The output is an option schema with a
  specified design, generation-free entrants and relations. The second grouping level is `theme`'s
  output. Named for what
  it produces. ✅ **Shown to work at option grain** by [check 3](../../../tasks/035-options-scoping/checks/check-3-option-grain.md) (827 records from 295
  documents → 29 options, residual 26 %; 128 inherited findings → 22 options, residual 6 %); the
  🟡 closes with task 045.
- ✅ **Suggest first, then seeded clustering** ([task 045 contract](../../../tasks/045-scoping-longlist/contract.md)). The longlist step opens with
  **suggest** (new: nothing in the ES proposes options): the judgment model proposes options from
  the plan, the baseline and the linked report's body, each with a specified design, free, with the
  lever-type list as a breadth checklist and no quota per type (D7; owner: "we should ask for the
  LLMs suggestions at the start of the longlist step, so that we can do both bottom up and top down
  longlist generation"; on lever types: "free with the checklist"; A15: the report's options are
  labelled *from your evidence search*). The entrants — and, on a rebuild, the existing options —
  are supplied to the clustering as options to assign against. **An option is named at reader
  grain: one kind of action a government can take.** A named programme, a trial's version and a
  delivery form are never rows; the evidence shows them as example programme names and as *also
  found as* on the option's card ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md), R2, R63). The longlist has a **target size of
  20 and a hard ceiling of 25**, seeds included; discovery adds no option once the list holds 25,
  and the user's own options can take the list above it (task 046, R1, AM9; this replaces
  `clamp(ceil(N/4), 8, 40)`). Owner: "even 40 feels like a lot of options to expect the user to
  decide on". Discovery reads the plan, the baseline, the seeds and the **corpus digest**, never
  the unit records; the baseline is the reference for discovery, typing and `constrain` (task
  046, item 9). Suggestions are named at reader grain too, and discovery may **fold** a suggested
  option into a wider one; the folded option shows as *also found as*. An option the user named
  is never folded or renamed (task 046, R14; owner: "user options aren't folded"). One option
  per record; two counted buckets, **unclustered** and **not an option**, shown as numbers. The
  unclustered records get **one residual pass** (one more discovery and assignment over them
  only), then they are counted (task 046, R9). Each membership row carries its assignment reason
  and a **`design_feature_not_stated`** flag — the document covers this kind of action but its
  abstract does not state one of the option's defining features; the full text may say —
  counted and shown, never dropped; no stability marker (D11, accepted).
- ✅ **Status against the measures ledger** (after the longlist is built; the longlist's own
  build does not change). One call marks each option against the baseline's measures and
  powers: its status for the home government (*in place* · *in place in part* · *announced* ·
  *ended* · *none found*), the other parts of the Where in which it exists, and one sentence on
  what choosing it could still add. The model judges which government is the home government
  from the stored powers, and never marks an option in place from memory alone. The status
  groups the list (an option fully in place sits under "Already in place here") and never
  excludes; for an option in place in part the assessment covers what would be new
  ([capability.md](capability.md) § Pipeline and gates).
- ✅ Top-down: the **small, curated, versioned list of about ten domain-agnostic lever types**
  (regulate, subsidise, tax or charge, inform, provide a service, enforce existing powers, devolve,
  change who runs the system) prompts suggestions and checks coverage. Under `lever_types_v2`
  (task 046, item 7), *provide a service* is direct delivery by the state's own bodies; funding a
  provider is *subsidise*; buying from a provider is *procure or commission*. The typing runs in
  `option_profile` (§ 6a): it reads the plan and the baseline, and the card's lever line names
  the primary lever, the secondary levers and its reason (R62). Themes are never a fixed
  list (ruling 11). ✅ A user modification of an option's design mints a new option linked *variant
  of* its parent (ruling 15; which edits count is the agent's judgement, stated); a substantive
  edit suspends inherited claims until the variant's own assessment; support binds to a finding
  and a specified design, not to a document (ruling 36); packages and ingredients are linked
  *part of* and shown together. ✅ Generation is free: a suggested option
  needs no source and is labelled ([trust.md](trust.md)). ✅ Target longlist size: 20, ceiling
  25 (task 046, R1; closes open question 4). ✅ **One versioned lever-type list for every domain** (task 045, D8): it names
  the instrument the state uses, not the subject; it is a versioned constant in code; every option
  records the taxonomy version it was typed under; the typing pass may answer **none fits** with a
  reason, counted and shown, so the list can be revised on evidence. Accepted by the owner with
  those two additions after asking whether one list makes sense across domains; this closes open
  question 5.

## 6a — option_profile (new)

- **In:** every option of the list that is not merged (included or not), each with its specified
  design and at most five of its records by role; the plan (Where reaches the line "who decides"
  only); the baseline; the list's coverage. **Out:** per option the **lever type** (primary and
  secondary, with a reason; the typing of § 6 moved here), the **ambition** (how big a proposal
  the option is against what the baseline says is in place: one sentence and a relative mark),
  the nine lines of **"What it would take"** (cost · time to set up · time to effect · workforce
  requirements · who decides · dependencies · coordination requirements · delivery complexity ·
  potential impact; one plain sentence each, and on seven of them a relative mark — the lower
  word, Middle or the higher word; who decides and dependencies carry no mark), and the **setting** (one main kind
  of place and at most one more, empty for a system-level instrument). Per list, the two
  **folding calls**: the record's `unit` words → *tried on* kinds and the record's `outcome`
  words → *measures* kinds, one call each over the list's distinct words, in the field's words,
  the plan's words where they match, few kinds, no fixed list (at most 12 kinds per facet per
  list); the maps are stored at list level and applied whenever coverage is computed (R55, R86).
  Per option, one generated **place sentence** per place its evaluating documents name (R80;
  § Output structure in [capability.md](capability.md)). Example programme names fold by code,
  no model (R88).
- ✅ **One call per line over the whole list**, the ambition call and the setting call at one
  time, on the judgment model, so the same words mean the same thing across the list. No fixed
  bands, no fixed list of answers, no anchor examples, no "cannot judge" value, no basis mark
  ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md) amendment 2, R36, R37; owner: "Again a fixed list, what you've outlined feels too
  rigid" · "Won't it be biased towards the domains that we name"). The folds, the sentences and
  the typing's place-sentence call run on the mini model; a sentence's length ceiling is checked
  in code.
- ✅ **Ambition** is how big a proposal the option is: how much it sets out to change, compared
  with what the baseline says is in place now, judged on the kind of action as if adopted in
  full. It is relative to the list (Smaller · Middle · Bigger) and never the size of the studies
  or whether the option works. No option is called "do minimum" at the longlist (R40, R65;
  owner: "I think relative levels are quite good, it would make a better grid view"). The Green
  Book compares versions of one option; Policy Atlas compares kinds of action on one list.
- ✅ **Potential impact** is the ninth line: one conditional sentence on how big a difference the
  option could make to the user's outcomes if it works ("large if it works"), reasoned from the
  mechanism against the drivers the baseline names, from the reach (who it would apply to in the
  user's setting, against who it has been tried on) and from the scale of the change, with its
  evidence footing in one clause. Its call also receives the plan's outcomes as written, the
  target unit and Where, and per option the units it was tried on and the countries of its
  evaluations. For an untried option it is the model's own reasoning, labelled as such; it is
  never an unconditional magnitude, a probability or a number. Its mark (Lower · Middle ·
  Higher) compares the options of the list on their conditional potential. It feeds the
  shortlist pick.
- ✅ **A spine step**, the same form as `theme`. A failure fails the walk. It runs before
  `constrain`, on the whole list, so an excluded option has its profile (owner: "Why don't we
  just run profile before constrain").
- ✅ **The marks are not added, weighted or ranked.** The list does not sort by a line; the grid,
  whose columns the reader chooses, is the comparison (R43).
- ✅ **"Who decides" agrees with the authority label** (R89): when the plan holds a who-can-act
  constraint, the line receives its texts as context and names the one body whose decision the
  option cannot go ahead without, in the constraint's own name for it.
- ✅ **Known limits.** The list shows no lever type, ambition or lines from the end of `longlist`
  to the end of `option_profile`; an added option has none until the next rebuild; the marks of
  a merged pair are the kept option's own, and a merge remakes the kept option's place sentences
  from the template until the next rebuild.
- **Why new:** nothing in the ES judges an option against a baseline or writes an estimate
  before any evidence is read; the folding calls reuse the ES's per-item judgment fan-out only.

## 7 — constrain (screen, modified)

- **In:** the longlist with coverage, specified designs and profiles; the plan's constraints.
  **Out:** each option marked *included* or *excluded: breaks "<constraint>"* (the plan's
  boundaries only, ruling 23), or *no in-scope evidence*, plus a labelled **reasoned guess** per
  preference; the three default screens (relevant to outcomes · distinct · in scope) applied and
  cited like any other; **the distinct screen reads the whole list in one judgement** (task 046,
  item 5) — the *distinct* screen never excludes a variant or a part-of relation
  (ruling 36). A *distinct* breach **merges** rather than excludes: the duplicate folds into the
  option kept (the user's and the evidence search's first, then the earliest), its documents move
  to the kept option and its name shows there as *also found as*; a user-held option is never
  merged away (task 045 review; owner, 2026-09-24: "If there are duplicate options, then
  shouldn't they be merged instead of one being excluded? If we exclude one of the options then
  the user loses visibility into some of the evidence that backs the options"). After assessment, a failed or uncheckable effect/cost constraint is shown on the
  option ("breaks: low cost (assessed)" / "unresolved: cost not comparable"); the option stays and
  the user decides (ruling 40).
- ✅ The ES screen's per-item judgment with the object changed: an option judged against
  constraints instead of a document against an intent. Runs on coverage and the specified design
  as options complete; never on analysis. ✅ Thin evidence is noted, never a reason to exclude.
  ✅ Screens judge the option as a **kind of action**, on its specified design ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md),
  R21): silence about the target unit or the setting passes; *cannot check* is for a real
  unknown; a setting requirement excludes only a kind of action that cannot be delivered through
  the required setting, and evidence from another setting stays attached. A finding about the
  parent's typical implementations is not a finding against a variant (ruling 15). ✅ **Place
  never reaches `constrain`** and is never the reason for an exclusion (task 045 D20; task 046,
  R4). A requirement in which the user names a place is judged on the kind of action. ✅ **A
  wider or adjacent population never excludes.** ✅ The *relevant* screen also passes an outcome
  on a stated pathway to a plan outcome. ✅ Corpus-based screen findings are cited by
  coverage denominator. ✅ Fallible by design, so every judgment is shown and reversible (*Include
  again*), and every exclusion is kept with its reason as institutional memory; the user's own
  exclusion takes a reason when given and never requires one (task 045 review; owner,
  2026-09-24: "Also allow empty reasons via the button"). ✅ Reasoned guesses
  are capped reasoning claims: a flag and a user-requested sort, never a screen; as labelled conditionals on the card
  they may inform the shortlist pick, which reads the card (rulings 12, 19 as amended;
  [trust.md](trust.md)).
- ✅ **No in-scope evidence is a deterministic check** ([task 045 contract](../../../tasks/045-scoping-longlist/contract.md), D9; owner: "the ruling
  stands, deterministic check"): an option none of whose documents pass the plan's evidence
  restriction — country group and years read from publication metadata, the fields retrieval
  filtered on; language not applied — is marked so, stays included (rulings 23, 49), and its card
  names the restriction. Retrieval already applies the restriction, so only inherited documents
  and documents acquired under an earlier plan version's restriction can fall outside it (A12).
  ✅ The default preference **"Transferable to *Where*"** gets **no reasoned guess** before
  assessment (D22; ruling 29) and no line on the card (task 046, R66).
- ✅ **The authority label** ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md) amendment 2, R38, R58, R70). When the plan holds a
  consideration on "who decides", `constrain` compares each option's line "who decides" with
  it and labels the option *within your power* · *needs action by <body>* · *unclear*, judging
  whether the user's body could adopt this kind of action by itself. The label never excludes;
  it shows beside the "Who decides" line of the card; with no such consideration there is no
  label (owner: "authority would sort and label, and exclude only when the user says so." ·
  "Yes leave as is"). This is the one exception to "place never reaches constrain": the line
  names the body and the country it assumes. **A consideration never changes an option's
  state.** A consideration about cost, time or staff gets no reasoned guess: the profile answers
  it (B8). A user constraint an option fails shows as a callout on its card; the built-in checks
  never show on the card (R78).

## 7a — theme (characterise, modified)

- **In:** the options that `constrain` left **included** (not excluded, not merged), each with its
  name, one-sentence description, specified design and outcomes served. **Out:** the generated
  themes — each with a name in the problem's own words, a one-line "what it does", and its options —
  and the count of options in no theme.
- ✅ **A component of its own, after `constrain`** ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md), R28;
  [ADR 0040](../../../adr/0040-options-scoping-longlist-refinement.md) decision 5). Until task 046
  the themes were made inside `longlist`, before `constrain`, and an excluded option stayed in a
  theme that was written for it. Owner, 2026-09-28: "why don't we filter the excluded options before
  the theme generation?"; on theming inside `constrain`: "I don't think it makes sense for constrain
  to contain theming"; on one component that runs at two points: "wouldn't that just be two
  components then?"
- ✅ **The ES characterise theme machine with the unit changed**: the bounded two-stage LLM grouping
  (discover, then assign, code-enforced exhaustiveness) over options instead of documents,
  unseeded, on the shared clustering engine with no change. Themes are generated for each problem
  and are never a fixed list (ruling 11). A theme groups the list and labels the grid; it never
  earns a shortlist place (ruling 20).
- ✅ **Not a spine step.** If `theme` fails, the walk ends *degraded*: the options and their
  verdicts stand, and the options show under "No theme". Thin or absent themes never hide an
  option.
- ✅ **It can run without `longlist`.** A change that alters only the verdicts can run `constrain`
  and then `theme`, with no new search and no new clustering of records. 🟡 The update in place of
  the longlist after a plan change uses this (task 3; owner ruling 2026-09-24, `docs/deferred.md`).
- ✅ **Known limits, stated.** From the end of `longlist` to the end of `theme` the longlist shows
  its options with no themes. A user's own *Exclude* or *Include again* does not run `theme` again,
  so a theme can hold one option more or less than its description was written for, until the next
  run.
- **Why a modification and not new:** the mechanism, the engine and the prompt shape are
  characterise's; only the unit (option) and the input filter (included only) are different.

## 8 — shortlist (new)

The shortlisting component (renamed from `propose`, owner 2026-09-07, to pair with `longlist`); its
output is still called *the proposal* — the proposed shortlist the user adds to and removes from.

- **In:** the plan (with its constraints, context and risk appetite); the baseline; every
  included option as **card text** — the same content the user sees on the card, from one shared
  builder, in a shuffled order; the user's places, marked to keep; the set-asides, marked not to
  propose; one line per excluded option; the previous proposal, so the note can say what
  changed; the number of places to fill. **Out:** the proposed shortlist — a **provisional
  allocation of reading effort**, never "representative coverage" (ruling 37) — **five places by
  default**, each with one reason that names a fact on the card, and a short **note on what the
  set leaves out** (a lever type, an ambition band, an excluded option that would have covered
  something) that replaces gap messages and warnings. Each proposal is recorded as one event,
  the shortlist assembly record.
- ✅ **Model reasoning over every card, not a rule ladder.** The prompt carries the purpose (an
  allocation of reading effort, not a verdict), the mix for the stated appetite, a preference
  for a spread of lever types and ambition, and what to weigh (potential impact, reach, fit
  with the plan's constraints and preferences, the outcomes the option bears on). A reason
  never uses study count, quality tier or a claim that the option works, and speaks of potential
  as a conditional. **Code checks only the hard things**: the user's places kept, no set-aside
  proposed, every id an included option, the count right, every reason present. One re-ask on a
  failed check; then the walk degrades and the previous places stay. Nothing else is enforced.
- ✅ Never a top-N; never a fused score. ✅ Themes group but do not earn places. ✅ Places the
  user added are respected and worked around; PA never removes them (ruling 6); an option named
  at planning holds an *added by you* place that counts towards the five; an option added at the
  review takes a place at once, beyond the five; every *added by you* place counts towards the
  five when PA next proposes; a removed pick is
  set aside and not proposed again; a removed place is not refilled. ✅ **The proposal runs at
  the end of the longlist walk** (so a rebuild proposes again around the user's places) and **as
  a shortlist walk of its own** when the appetite changes or the user presses Suggest more
  (fill the open places up to five; at five or more, one place per press). ⏸ In the
  sense-check branch the proposal is the named option (rapid) or the named option plus its most
  similar neighbours **plus one challenger** reaching the same outcome through a different
  primary lever type, pre-ticked, each with its reason (standard) (rulings 25, 37; ❓ similarity
  measure = open question 10); deferred with the branch. ✅ No ordering of options before or
  after assessment; the comparison lives in the report.
- **Why new:** nothing in the ES selects options to read; ES `select` picks documents for
  extraction by strategy, not options for reading.

## 9 — first read · 11 — ledger, analysts and writer: the baseline and ⟨assess⟩

One set of components serves the baseline and the options. Stages are fixed; inside a stage the
model decides under guidance in the prompt, not under coded rules.

- ✅ **First read.** One read of each held document: notes in its own words,
  each pointing to a line range of the text, an outline of the text, and a **card** (one or
  two sentences on what the document is; one card per document in a task). Text is fetched and
  parsed with line numbers and is not embedded; a document with no usable full text is read
  from its abstract and stays in, labelled so. Every first read and every analyst's read of a
  line range is stored and never changed; the store is keyed by the task. Code takes each note's
  quote from its lines. A note whose range falls outside the text is removed with what rests on
  it, and counted.
- ✅ **Plan the searches** (⟨assess⟩). One call reads the option's design, the plan, the
  longlist's findings, the option's status and the baseline's short form. It states the
  option's mechanism in one sentence with the topic taken out, and plans searches in **six
  lanes**: effects · schemes · here (the Where) · delivery · against (the case against) ·
  relatives. The relatives lane has **two rings**: **near relatives** (policies in the same
  field that work through the same mechanism), then **analogues** from other fields, starting
  with the Where's own regimes. The plan is stored; the user does not edit it. The searches run
  through the option search; the screen keeps proposals and position papers and marks each
  document as about the option, a relative, or neither; documents the task already holds are
  reused. The option's document set also takes the documents the baseline found that bear on the
  option; they are not fetched or read a second time.
- ✅ **Ledger.** For the baseline, the **measures ledger** (capability § Pipeline and gates).
  For an option, the **scheme ledger**: one call groups the documents into schemes — one real
  case of the option or of a relative, with a place, a period and a state (in force · ended ·
  pilot · proposed · modelled only) — each with its documents and whether an evaluation or an
  official appraisal is held. Schemes the documents name but that were not brought in are
  listed apart. The assessment counts schemes, not documents.
- ✅ **Analysts.** Each analyst gets the counts, the ledger and a thematic map of the documents
  (themes found from the documents, core documents with reasons, where kinds of publisher
  split, what is thin), and can ask for the catalogue of cards. Each works as a **tool loop**
  over the held texts (a document's notes, a word search, a read of a line range) and writes one
  **working paper**. For an option there are six: *status* (what it is and where it stands),
  *happened* (what happened where it or a relative was done, step by step along the chain),
  *views* (the case against and where views differ), *takes* (cost, time, workforce, powers,
  dependencies, what proved hard) — side by side — then *here* (would it work in the Where; the
  smallest fair test) and *impact* (its potential impact), which receive the first four.
  Guidance, not rules: how well tested and how promising are different things; for an option
  that is little tried, take the chain one step at a time and say which step is the leap and
  why it has not been tried; choose comparators as a senior official would, and none is better
  than a weak one. The model may reason beyond the documents and use what it knows, in any
  paper, as its own sentence. Each paper ends with how sure it is, what it looked for and did
  not find, and what it read. An analyst that runs out of tool calls writes from what it has, and
  the paper says so.
- ✅ **The chain and its balance.** The *happened* paper names the steps of the option's chain
  from the first change to the final outcome and the one link that is the leap. Each step is
  one claim; each document that bears on it is placed, and code computes the **balance** with
  the Theory of change capability's own rule. The analyst's judgement comes first; the balance
  is a cross-check that the writer sees, and where the two differ the page says why. 🟡 Whether
  the balance plot shows on the page is decided on measured output. The chain, its claims and
  placements are stored as the option's early theory of change.
- ✅ **One writer** per output: the baseline from its papers, an assessment page from the six
  papers, the scheme ledger and the balances ([capability.md](capability.md) § Output
  structure), and the report after every option. The writer cites sentence by sentence; every
  sentence carries its kind (sourced, counted, or the model's own). Every sourced sentence is
  checked against its cited source; one that fails stays visible and flagged, as does a number
  that is not found in the cited lines.
- ✅ **Reads the full text of the documents it holds where it can be had; every claim carries
  the depth of what was read** (`text_basis`; ruling 16). ✅ A variant is assessed on its own
  design (ruling 15). ✅ Shortlist only, on the user's word; every page states its basis.
  ✅ Unassessed options show honest empty states. ✅ A new run of a failed option reuses its
  stored searches, reads and finished papers; a rewrite of a page or the report starts from the
  stored evidence and does not search again.
- ✅ **The report** is written last, from the page and papers of every
  shortlisted option with a finished assessment of its current design and the whole stored
  baseline (capability § Output structure). Not user-editable in v1 (ruling 14).

## ⏸ ⟨full run⟩ — the boundary with ES (ruling 9)

Deferred to a later task. The design below predates the assessment page and is revisited when
it is built. A ✅ in this section marks settled design, not something built.

- **In:** one shortlisted option and the scoping task's user context. **Out:** a new Evidence
  search task whose `inherit` (ruling 48) takes from the scoping task the option's specified design
  as its question, the user context and evidence-scope constraint, the option's mentioning
  documents (re-screened against the new plan) and the light findings ⟨assess⟩ extracted (reused at
  finding grain), then acquires beyond them; with the option-profile sections as its synthesis template;
  its report **computes the profile's judgement cells** (how sure, transferability and
  conditions, key assumption) under the OS trust rules carried by the template (ruling 41); on
  completion that report **is** the option profile, shown in place in the scoping task tagged
  *full run* (one document, two homes — ruling 47); the scoping-pass version is kept in History.
- ✅ The child task is listed under the parent, linked both ways, and shares its project and
  visibility. ✅ The user's stated context is owned by the scoping task and passed to the child as
  input, so a transferability cap caused by unstated context survives the full run until the plan
  says otherwise. ✅ Stage-2 full-text confirmation, `select` and full extraction happen here, not
  in scoping. ✅ This is the one place the Evidence search's evidence-descriptive boundary is
  widened, and only for the profile-template case (see the ES capability spec § Scope boundaries).

## Interface rulings (owner, 2026-09-07; concept ruling 43)

The six open interfaces the third review pass raised, ruled:

1. **Intervention profile records and abstract-level fields** come from `extract` with a new
   **intervention profile** over every screened-in document; the screen is unchanged. *(Task 045,
   D3: a record kind of its own, `intervention_profile_record`, on the findings pattern — not a
   subset of IOF or ICF.)*
2. **Classify at option level:** Unknown and Non-evidence documents appear as their own buckets in
   the source-quality profile; non-evidence counts as a mention, never as evidence; Unknown is
   not resolved within scoping.
3. ~~**The read set** is built by `select` with a scoping strategy~~ — superseded: the assessment
   gives a first read to every document it holds, with no selected read set.
4. **Claim kinds:** membership and countable aggregates are ES pattern claims; relations are
   reasoning claims or user actions; constraint states are records.
5. **Baseline backends:** Overton and OpenAlex only in v1; the coverage statement names live
   statistics and departmental pages as not searched; the open-web seam stays closed.
6. **Uploaded snapshots:** deferred — no upload feature exists; when it does, uploads do not cross
   automatically.

**Shared seams still recorded for the system contracts** (ruling 42): reading budget and evidence
eligibility; source-quality policy distinct from evidence-scope constraints; durable option
identity and relations across runs.

## export (Share seam)

- ✅ A page, the baseline and the report each download as PDF and Markdown, carrying the scope
  line, the basis and the citations.
- ✅ Bundles the **report** with its attachments: the assessment pages, the baseline, the
  **full longlist with states and reasons**, the **shortlist assembly record** and the Sources
  statement (inherited versus added; what was read at which depth; what was not read under the
  cap); the same complete bundle in both branches (ruling 32); claims breadth, never
  exhaustiveness (rulings 14, 21). Arch §10 seam; no export contract drafted yet.
