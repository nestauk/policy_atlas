---
type: Capability spec
title: Options Scoping (OS)
description: The declarative options-scoping spec — the second v3.0 capability, an instance of the capability framework that reuses the Evidence search's machinery in its own pipeline.
tags: [capability, options-scoping, compile-target]
timestamp: 2026-12-08
---

# Capability spec — Options Scoping (OS)

**The declarative spec.** Distilled from
[options-scoping-concept.md](../../sources/options-scoping/options-scoping-concept.md) (the
owner-agreed concept of 2026-09-01/02, the wireframe-round rulings of 2026-09-03 and the
review-round rulings of 2026-09-07, hereafter "concept § Shape", "concept ruling N"; the
review-round rulings 15–44 win where they differ), reopened in PR #63 for the review round; this spec + `docs/adr/` are canonical
([ADR 0002](../../../adr/0002-spec-governance.md)). OS is an **instance** of the capability
framework: the Tier-0 substrate, the retrieval contract, the findings layer, the grounding tiers
and the plan object are owned by the system contracts and only **referenced** here; the
Evidence search's components are **reused** where named, never re-derived. This spec holds what is
**specific to OS**.

Companion files: [components.md](components.md) (the skeleton) · [trust.md](trust.md) (OS's
instance of the trust contract). System contracts:
[../../system/data-model.md](../../system/data-model.md) ·
[../../system/provenance-grounding.md](../../system/provenance-grounding.md) ·
[../../system/execution-orchestration.md](../../system/execution-orchestration.md) ·
[../../system/plan-as-object.md](../../system/plan-as-object.md) ·
[../../system/prompting.md](../../system/prompting.md). Sibling capability:
[../evidence-search/](../evidence-search/capability.md).

Status legend: ✅ settled · 🟡 leaning · ❓ open · ⏸ deferred.

## Artefact & scope

- ✅ **Outcome.** A user asks a scoping-shaped policy question and gets a transparently screened
  **longlist** of intervention options, a **shortlist** that covers the decision space, and, for
  the shortlisted options, an in-depth **assessment** of each (what the option is, its potential
  impact, where it or comparable policies have been tried and what happened, where views differ,
  whether it would work in the Where, and what it would take), then one **report** that compares
  the assessed options with current policy continuing — as a first version to work from, not a
  finished document (concept § Intent, § Shape 6). An option that has not been tried anywhere
  gets the same care as one that has.
- ✅ **Users and jobs.** Analysts and policy officials building the options case early
  (departmental longlist work), and senior officials and decision makers choosing between
  options or sense-checking one named option. The two jobs carry equal weight (a
  primary-author / senior-reader hierarchy was rejected, ruling 29). They are one pipeline with
  two **entry branches**: *explore the option space* and *sense-check one option* (ruling 25;
  § Sense-check below). Users also differ, independently of role, in how well they know the
  domain (ruling 24) and in whether they arrive with an Evidence search already run (ruling 22).
- ✅ **"Scoping", not appraisal.** Full Green Book appraisal is a future composition of several
  capabilities; OS strikes at the early longlist moment where real appraisals fail (narrow
  option sets, missing counterfactuals, post-hoc justification) (concept § Intent).
- ✅ **Generalisation is a v1 requirement**, not a nice-to-have: good outputs across unrelated
  policy domains (concept § Intent). The lever-type taxonomy is domain-agnostic by design;
  themes are generated per problem (concept ruling 11).
- ✅ **Conversation-first.** The dialogue is the spine; the plan, baseline, longlist, shortlist
  and profiles are living artefacts the conversation produces and updates. Both controls write
  the same state: a chat instruction and a direct manipulation are equivalent, and a direct
  manipulation is logged as the user's turn (concept § Shape; ruling 1). The user **resumes
  from the current analysis, never by replaying the chat** (ruling 21).
- ✅ **Vocabulary.** Themes (the higher level) → Options (the actionable level) → constituent
  interventions and their documents. An option has a **specified design**; options relate as
  **variant of** and **part of** (ruling 15). An option is named at **reader grain**: one kind of
  action a government can take ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md), R2). Every option has one **primary lever type** and may
  touch others; coverage is counted over primary lever types, not over themes (ruling 20). Green Book words in the product: longlist, shortlist, do
  nothing, do minimum. "Lever family", "annex", "thread", "pin", "set aside", "promote", "frame"
  never appear user-facing (concept § Vocabulary; rulings 5, 8, 13; the plan lives in the "Agent"
  tab, ruling 40).
- ✅ **Rigidity:** structured — a fixed stage order with two hard gates (below), user
  iteration on top of every stage.
- ✅ **Dependencies.** Upstream: optional. A scoping task may **start from an Evidence search
  task** (a Link, ruling 22): its question seeds the plan, its screened documents enter the
  pool and are re-screened against the scoping plan, its report's interventions enter the
  longlist as labelled suggestions, and — when the search ran the deep chain — its **extracted
  findings** are inherited too, so clustering works at finding grain (ruling 31); the run still
  retrieves beyond the inherited set and the
  Sources tab states inherited versus added. Otherwise OS assembles its own pool with the ES's
  acquire and screen components inside its own pipeline; it never orchestrates full ES runs per
  option (concept § Architecture stance). Downstream: an assessment stores the option's chain as
  an **early theory of change** that the Theory of change capability can later build on (the
  storage is recorded by ADR); ⏸ a shortlisted option spawning an ES task (the full evidence
  search, ruling 9) is deferred to a later task. ⏸ Meta-analysis across several corpora stays
  deferred.

**Scope boundaries** (concept § Boundaries, § Out of scope):
- ⏸ Cross-capability triage is the product shell's job: OS assumes it receives scoping-shaped
  questions and defines only its internal branch.
- ⏸ **Critical review** of an existing artefact (draft submission, business case) is a separate
  future capability; the input-type line is *question or idea in a sentence* → OS, *existing
  artefact* → critical review. They share the assumptions vocabulary, coverage machinery and the
  three-legs transferability argument by design.
- ⏸ Jurisdiction-specific "will it work for you" analysis (the future applicability
  capability): the interactive factor-resolution loop, constraint-tolerance and local-resource
  analysis, political machinery, any numeric fit score.
- ✅ Out of v1: costing or value-for-money **analysis** (reported costs with provenance are in);
  political viability or appetite in any form; full baseline analysis; equality impact
  assessment (reported distributional effects only); composite scores or rankings;
  collaborative rating (single-user v1; the data model anticipates multiple raters);
  organisation-level institutional memory (workspace-level v1); a visual Theory-of-Change
  editor; deep mode; meta-analysis over ES corpora; meeting-speed latency; free-text editing of
  the summary (ruling 14); a whole-longlist "Assess all kept options" action (ruling 19,
  inference cost); an orientation / domain-primer capability for newcomers (ruling 24; see
  `docs/deferred.md`).
- ✅ **No composite scores or rankings is a product boundary**, justified by the incentive
  findings of the Green Book Review 2020 and by [trust.md](trust.md); the Green Book 2026
  recommends rather than mandates the options framework and permits facilitated MCDA at longlist
  stage (not the simple weight-and-score MCA it recommends against), so this is not a Treasury
  prohibition (concept § Intent, corrected 2026-09-07).

## Depths and modes

- ✅ **Three depths of evidence work, one gate between the cheap and the expensive**
  (concept ruling 3):
  1. *Longlist depth* — the ES's mandatory spine as is (acquire, title-and-abstract screen,
     classify, appraise; no full-text ingest — task 046, R13) once at the plan level, then
     clustering into options with per-option coverage: documents by role, evidence type and
     **quality tier**, where tried, the folded *tried on* and *measures* kinds, counts by plan
     outcome; then the **option profile** (lever type, ambition, the nine lines of "What it
     would take", the place sentences) (owner, 2026-09-07: classify and appraise always run on
     acquired documents, so a **source-quality profile** of the documents that mention an option
     exists before assessment — shown on the option card and as a user-requested sort, never a
     place reason, and **never called "how sure"**, ruling 33). Runs over every option. No
     per-option reading.
  2. *Assessment depth* — the **mini evidence search**, run on the **shortlist only**, at most
     ten options at a time, and only when the user says so ("Assess these N"). Per option: searches planned for the option, screened, and fetched as full text
     where it can be had (an abstract where not; nothing is embedded); the documents the baseline
     found that bear on the option join them, and are not fetched or read a
     second time; a **first read** of every held document; analysts with tools write working papers over the held texts; one writer
     writes the **assessment page** (§ Output structure). Every page states its **basis**:
     searches run, documents found, read in full, read as abstract only.
  3. ⏸ *Full evidence search* — the complete ES pipeline for **one option**, user-triggered, which
     mints its own ES task (ruling 9). Deferred to a later task.
- ✅ **Claim depth follows reading depth** (ruling 16). Screening stays title-and-abstract; no
  stage-2 confirmation in scoping (that is one of the things "full run" buys). Every claim
  carries the depth of what was read; a section may not assert what the read material does not
  support; abstracts are quotable anywhere; a document with no obtainable full text supports
  abstract-level claims and is labelled so. An assessment page and the baseline state their
  **basis** (searches run, documents found, read in full, read as abstract only); this replaces
  the *scoping pass* label on assessed content.
- ✅ **How the assessment reads.** Every held document gets a **first read**: notes in the
  model's own words, each with an exact quote and its line numbers, an outline of the text, and
  a one- or two-sentence card. Analysts then work **with tools** over the held texts (a
  document's notes, a word search, a read of a line range) and write one working paper each.
  There is no selected read set, no light extraction and no embedding at assessment. Documents
  are grouped into **schemes** (one real case of the option or of a policy that works through
  the same mechanism: a place, a period and a state), and the assessment counts schemes, not
  documents, so several papers on one scheme count once. The intervention profile records stay
  the longlist's input (ruling 43; named by the owner in task 045, D3).
- ✅ **One depth for now.** Options scoping runs at one depth, the standard one, in both entry
  branches: the plan does not ask for a depth, and the baseline, the longlist and the
  assessment each have one shape. This replaces the earlier ruling that the plan asks for depth
  every time (ruling 25). ⏸ What a rapid and a deep version of the whole capability should be
  (ruling 40's rapid / standard / deep) is designed once the capability is complete, as one
  question for all its stages, not stage by stage.
- ✅ **Cost lever.** If a run is too expensive the cut is the limits on documents and on options
  assessed, not coverage of the longlist. ❓ The
  per-run price envelope (≈ N shortlisted options × one mini search) is open question 2.

## Pipeline and gates

Stage order (concept § Shape 1–6, rulings 2–6, 14):

```
plan ──confirm──▶ baseline ══PAUSE: confirm plan against baseline══▶ longlist
     ──▶ [screens, then themes of the included options] ──▶ shortlist (user adds/removes)
     ══GATE: "Assess these N"══▶ assessment (per option, in parallel) ──▶ report ──▶ export
                                     └──per option──▶ ⏸ full evidence search (ES task)
```

- ✅ **Plan.** A scaffolded conversation fills the plan: the question · what we are trying to
  change · **who or what should change** (the target unit — people, firms, places,
  organisations, systems; PICO's "population" is the special case) · where · outcomes ·
  constraints, each tagged *from your question* / *assumed* / *your call*. Presented exactly like
  the ES search plan (ruling 1; see § Product surface). *(Owner ruling 2026-09-09, with
  decision-sheet row D3.)* **Where** is the jurisdiction the policy would apply to — country, UK
  nation, region or local authority — and **defaults to the United Kingdom**; the user narrows or
  changes it, and the agent asks when the question implies a nation or place. **Setting** is where
  the **target unit** experiences the intervention — the delivery point or channel: schools,
  workplaces, primary care, an employer's payroll, the planning system — generalised from the
  finding field's people-centric wording as target unit was from population. It is **not a
  mandatory slot**: a user with a preference states it as a scope-shaped constraint (ruling 12),
  which the Task Agent conversation offers and which is checked against the specified design;
  without one the longlist spans settings. Where and setting are
  never conflated. The UK default is a candidate for the Evidence search's planning chat, not
  applied there in this ruling. *([task 045 contract](../../../tasks/045-scoping-longlist/contract.md), D20, D21.)*
  ✅ **Target unit, setting and place are kept apart** ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md), R19): the target unit says
  who or what should change and holds no place and no setting; the place is Where; a setting is
  either a requirement or, when the user states it without requiring it, an entry in Your
  context. Owner: "We should separate the target unit (who/what the intervention is for), from
  the target intervention setting and geography. But they are still important context of what
  the user wants, and will feed into things like transferability assessment." The user's words
  for what they want are the intended change; the Task Agent proposes outcomes that evidence can
  be read against, tagged *assumed*; when Where is below national level the Task Agent asks once
  who can act and stores the answer as a consideration on "who decides" (task 046 amendment 2,
  R38). The **longlist intent** is compiled PICO-shaped from the plan, without Where and without
  setting (task 046, R15, R19, which reopens D21): the target unit, **read wide** — the plan's
  population or a wider or adjacent one passes — (P), the intervention left open (I) and the
  outcomes (O); no comparison before assessment. The screen's error cannot be seen or reversed,
  so it is wide; `constrain` judges the option, where an error is visible and reversible (owner:
  "we shouldn't let that stop potentially transferable evidence not getting in at the screen
  step"); a setting requirement is checked by `constrain`. **Where is never a filter in the
  longlist's retrieval** — not query generation, not the screen, not acquisition ranking; the
  place in the plan's words is the user's place, not a criterion, by a rule in words in every
  prompt that reads the plan (task 046, R74). Owner: "The Z that will be input by users is
  usually the UK, but the idea of options appraisal is also to bring in international evidence
  that might be transferable. Directly saying Z in the search scope may constrain the results
  too much." Where is shown on the way out as **where tried** (in two levels from the record:
  the country the study names, then the place as written; no grouping against Where — task 046,
  R59) and returns at transferability. An entrant's own search is the **option search**, a
  child walk under its own intent record (D6, D25; owner: "let's go with option search"); in a
  longlist walk it only acquires, and the walk screens the pool once (task 046, R18); **mini
  evidence search** stays the assessment-depth term. Non-linear: the user revises the plan
  after seeing evidence and re-runs apply **deltas, not restarts** (concept § Shape 1; ❓ delta
  granularity and working-set versioning are open question 7).
- ✅ **Baseline, and it pauses** (rulings 2, 24). Confirming the plan builds the baseline only. The
  run stops; the user reads it, **questions it in chat**, changes the plan if needed, and
  confirms the plan before any option is generated. The baseline is a **profile of "Do
  nothing"** (structure in § Output structure): sourced sentences cite their documents, and the
  model's own sentences carry no citation ([trust.md](trust.md)). No orientation stage; the
  baseline's "what is contested" element is how newcomers are served in v1.
  ✅ **The baseline reads everything relevant.** Its searches cover the lead department, the
  other departments that bear on the problem, and each nation or tier of government with
  relevant powers. Every document that passes the screen gets a first read, from full text
  where it can be fetched and the abstract where not; nothing is embedded. There is no document
  target keyed on depth, only one high limit. From the first reads it builds a **measures
  ledger** (one row per measure a government or public body has done, decided, announced,
  consulted on or ended, with its responsible body, where it applies, its state from the newest
  document that speaks to it, and dated events). Analysts with tools then write working papers
  (the problem now, the drivers and their sizes, what is in place and who holds the powers,
  how well current measures work, what is contested); the paper on what is in place checks and
  corrects the ledger. One writer writes the baseline from the papers. Beside the text the
  baseline stores the **drivers** of the problem (with their evidence and size, or "no size
  found"), the corrected ledger, and the **powers by level**. A start date the documents do not
  confirm is stated as not confirmed. ✅ **The user corrects the measures** while the baseline
  check-in is open, and only then: a correction, addition or removal is stored as the user's,
  shown as such, and used by every later step. ✅ Chat on the baseline answers from the
  baseline's documents with the analysts' tools. ❓ Official statistics and departmental
  pages are not searched yet (open question 6). ✅ **The baseline is the
  reference for every judgement after it**: the longlist, the shortlist and the assessment judge
  an option against what the baseline says is in place (task 046, item 9; owner: "using the
  baseline more to inform judgements at longlist, shortlist, and assessment stages is especially
  important"). Later scoping steps read a **short form** of it (the key findings, the summary of
  every section, the drivers and the measures); the report reads the whole baseline.
- ✅ **Longlist.** Two directions into one funnel: bottom-up (**intervention profile records** — not
  documents — cluster into options, many-to-many, since a document may discuss a bundle or, as a
  systematic review does, many interventions; drill-down shows the constituents; ruling 31) and
  top-down (lever-type suggestions, the user's
  and ministerial additions, and a linked Evidence search report's interventions labelled "from
  your evidence search", ruling 22). Every entrant gets the same treatment — the fait-accompli
  fix (concept § Shape 2). **A user modification of an option's design becomes a new option,
  variant of its parent, with its own mini search** (ruling 15); which edits count as a design
  change is the agent's judgement, stated in the chat, with no fixed rule (owner, 2026-09-07); a
  substantive edit suspends inherited claims until the variant's own assessment; the default
  *distinct* screen never excludes a variant or a part-of relation; support binds to a finding
  and a specified design, never to a document (ruling 36); packages and ingredients are linked
  part of and shown together, and discovery mints no package (task 046, item 4). ✅ Options are
  named at reader grain, with a target size of 20 and a hard ceiling of 25; a suggested option
  may fold into a wider one and shows as *also found as*; a user's option is never folded
  ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md), R1, R2, R14; closes open question 4). ✅ clustering at option grain was shown to work by
  [check 3](../../../tasks/035-options-scoping/checks/check-3-option-grain.md) (ruling 31; the 🟡 closed with task 045).
  ✅ **Status against what is in place.** Once the longlist is built, one call marks each option
  against the baseline's measures ledger, so that a user is not offered as new something that
  already exists: its status for the **home government** (the government that holds the power
  to bring the option in for the plan's Where — for a devolved matter the nation's, for a
  reserved matter the whole Where's): *in place* · *in place in part* · *announced* · *ended* ·
  *none found* ("not in place" and "cannot tell" are one state); the other parts of the Where in
  which it exists; and one sentence on what choosing it could still add. The call never marks an
  option in place from memory alone. An option fully in place moves to a group "Already in
  place here" and can still be shortlisted; for an option in place in part, the assessment
  covers what would be new and says what exists.
- ✅ **Screening is a pipeline stage, not a user step** (ruling 4). Screens run on longlist
  metadata as options complete. Hard screens = the plan's boundaries plus three defaults
  (relevant to stated outcomes; distinct, read over the whole list in one judgement; within
  scope). The option is judged as a kind of action on its specified design; silence about the
  target unit or the setting passes; place never reaches `constrain`; a wider or adjacent
  population never excludes (task 046, R4, R21, item 5).
  Every exclusion cites the specific constraint it broke; **thin evidence never excludes an
  option, it is noted**; an excluded option stays visible, in the *Excluded options* section, and
  can be included again; it is in no theme, because the themes are made from the included options
  (task 046, R28).
- ✅ **Four kinds of constraint** (rulings 12, 23; task 046 amendment 2, R34; owner: "Yes these 5
  kinds feel right."). A **boundary** (what the option is or must not be: target group, sector,
  lever type, setting, "no X" about the option itself) is checked at the longlist against the
  option's specified design and can exclude; shown as "requirement". A **consideration** (what
  the adopter has or lacks, who can act, or how far evidence from elsewhere applies) never
  excludes; it names the line of "What it would take" it speaks of and whether the user stated a
  limit, and is read at the shortlist and the assessment; a consideration on who can act gives
  each option an **authority label** (*within your power · needs action by <body> · unclear*)
  that never excludes (R38, R58). A **preference** ("low cost", "at least moderate evidence")
  is checked after assessment; the plan says so; until then each option carries a labelled
  **reasoned guess** that is a flag and a user-requested sort only (see [trust.md](trust.md)) —
  except the default preference **"Transferable to *Where*"**, present on every scoping plan,
  which gets no guess before assessment ([task 045 contract](../../../tasks/045-scoping-longlist/contract.md), D22; owner: "Should
  be a default preference"). An **evidence restriction** ("OECD evidence only"; "evidence-scope
  constraints" in the frozen rulings) is the Evidence search's search-directive filters —
  country group, years, languages — applied at retrieval (owner ruling on decision-sheet row C1,
  2026-09-09; the Sources statement says they filter by where a source was published, not where a
  study was done) and **can never exclude a known option**; an option whose only example
  is out of scope stays, marked "no in-scope evidence" (an evidence-scope constraint can prevent
  an option from ever being discovered, so the breadth claim is bounded by the authorised scope,
  ruling 36). *(Task 045, D9; owner: "the ruling stands, deterministic check": "no in-scope
  evidence" is computed without a model call from publication country and year against the
  restriction's country group and years — language not applied — and is reachable only through
  inherited documents or an earlier plan version's restriction.)* The agent asks when a sentence is ambiguous between the kinds. Screen findings
  that rest on the corpus are cited. After assessment, an effect- or cost-shaped constraint that
  fails or cannot be checked is shown on the option ("breaks: low cost (assessed)" /
  "unresolved: cost not comparable"); the option stays and the user decides (ruling 40).
- ✅ **Shortlist assembly is separate from screening** (rulings 6, 19, 20). The proposed
  shortlist is a **provisional allocation of reading effort across the decision space, not a
  top-N** and not a certificate of representative coverage (ruling 37): **five places by
  default**, picked by model reasoning over the full card of every included option, with a
  spread of lever types and ambition as a **preference**, not a rule. Each place carries one
  reason in plain words that names a fact on the card; a reason may cite potential impact,
  reach, the outcomes the option bears on, fit with the plan and the **risk appetite** (this
  widens ruling 37). The plan's risk appetite (*Only options tried elsewhere* · *Mostly tried,
  one or two new* · *Include the biggest ideas, even untested*; the middle by default) sets the
  **mix** of tried and untried places, never an order. The profile lines, including **Potential
  impact**, feed the pick (this closes the earlier 🟡 on how the shortlist cut uses the profile).
  **Study count alone and quality-tier distribution are never reasons** (tiers are display
  only, guarding hierarchy bias — owner, 2026-09-07); a reason never claims that an option
  works; labelled conditional estimates on the card may inform the pick ([trust.md](trust.md));
  thin evidence is a reason to assess. Themes group the longlist and label the grid but do not
  earn places. In place of gap messages and warnings, the proposal carries a short **note on
  what it leaves out** and, at a re-proposal, what changed and why. A place is filled in one of
  two ways — **Policy Atlas's pick** with its reason, or **added by you**; Policy Atlas
  proposes around the user's places and never removes one. An option the user named at
  planning holds an *added by you* place, and these places count towards the five. An option the
  user adds at the review takes a place at once, beyond the five. Every *added by you* place
  counts towards the five when Policy Atlas next proposes. A pick the user removes is **set
  aside** and not proposed again; a removed place is not refilled. **Suggest more** fills the
  open places up to five, then adds one place per press. A change of appetite proposes again at
  once. There is no ordering of options, before or after assessment; the comparison lives in
  the report (§ Output structure). Fused orderings are permanently out.
- ✅ **One shortlist action, plain words** (ruling 5). *Add to shortlist* is available from the
  moment an option exists (longlist row, option page, grid); *Remove from shortlist* reverses it;
  *Exclude* and *Include again* are the user's screening actions. An option the user added keeps
  its place through re-runs; screens still run on it and their finding shows on it; assessment
  is unaffected.
- ✅ **Assessment** runs on the shortlist only, on the user's word, for every shortlisted option
  without a finished assessment of its current design. **At most ten options go to
  assessment**: the action is off while the shortlist holds more than ten, and the user takes
  one off to assess another; an assessment already made is kept and stays readable from the
  option's card. The shortlist itself has no limit. Options are assessed in parallel; a failure
  of one does not stop the others, and the failed option says why. An option's page can be read
  as soon as it is ready; the report is written last. The assessment writes the **assessment
  page** of each option (§ Output structure and [trust.md](trust.md)), checks each plan
  preference (*met*, *not met* or *cannot be checked*, with one sentence of reason; never an
  exclusion), and keeps what it found (search plan, documents, schemes, working papers), so a
  rewrite of a page or the report never searches again.
- ✅ **The report and export** (rulings 14, 17, 21, 32). The Result is the **report** (§ Output
  structure): written from the assessments; before assessment the Result is the longlist (ruling
  50). It is never a ranking: no order of options, no number that fuses judgements, no sort;
  cost comparisons only on matching bases (ruling 33). Its **Next steps** say, for each option,
  what the evidence would support considering (full appraisal, a pilot with an evaluation, only
  in some settings, wait for named evidence, or set aside) with the reason, and name no
  preferred option; a question never carries an unsupported premise (ruling 39). A page, the
  baseline and the report each download as PDF and Markdown, carrying the scope line, the basis
  and the citations, so a reader of the file can see what was considered. The fuller "editable
  first version" is delivered by **Export**, a Share concern: the report with its attachments —
  the assessment pages, the baseline, the **full longlist with states and reasons**, the
  **shortlist assembly record** (each place, its reason, who filled it) and the Sources statement
  of what was searched; it claims breadth, never exhaustiveness. The author's own steer is
  written outside Atlas.
- ⏸ **The full evidence search mints its own ES task** (rulings 9, 41) — deferred to a later
  task. The design that follows predates the assessment page and is revisited when it is built. It is seeded from the option,
  synthesis template = the option-profile sections, listed under the parent scoping task and
  linked both ways, sharing its project and visibility. The child report, written with that
  template and given the scoping task's user context as input, **computes the profile's
  judgement cells itself** (how sure, transferability and its conditions, the key assumption)
  under the OS trust rules; that report **is the option profile** after a full run, shown in
  place in the scoping task tagged "full run" with the scoping frame around it (shortlist place,
  row in the scoping report, "what changed" from History) — one document, two homes, no mirror
  (ruling 47). The scoping-pass profile is its earlier version, kept in History, and the context
  stays owned by scoping (so a cap set by unstated context survives). This widens the Evidence
  search's declared output boundary for the profile-template case only.

### ⏸ The sense-check branch (ruling 25)

Deferred to a later task; only the explore branch is built. The design below stands for when
it is: a ✅ in this section marks settled design, not something built.

- ✅ **Input:** one named option, often a minister's. The agent infers the problem it addresses,
  the target unit, the outcome and the place; the user confirms a short plan. The option enters
  as added by you with its specified design (so a variant of a known approach is recognised as
  one).
- ✅ **Baseline:** light, still paused, one beat ("is this already being done, and what is the
  trend?").
- ✅ **Neighbours at metadata depth only**, as context: parent and variants, options of the
  same lever type, and the lever types the idea does not touch. Secondary on the page.
- ✅ **Proposal through the gate.** Rapid: the named option alone. Standard: the named option
  **plus its most similar neighbours plus one challenger** — an option reaching the same stated
  outcome through a different primary lever type, when the longlist has one — pre-ticked, one
  confirmation, each comparator's reason stated (ruling 37). Each assessed at the chosen depth.
  ❓ The similarity measure is an implementation decision (open question 10).
- ✅ **Primary surface = the report opened on the named option**, with its profile as the main
  view; in standard the assessed comparison sits in "what the evidence base holds". The closing
  section carries the **"questions to put to the department"** (ruling 39 bounds them). Export =
  the same complete report and attachments as the explore branch (ruling 32); the sense-check
  bundle is its front, not a smaller record.
- ✅ The user can widen at any point (add a neighbour, assess it, switch to exploring the space)
  within the same task. Sense-check is not scrutiny of a developed proposal (⏸ critical review).

## Output structure

- ✅ **The report** (ruling 32) — the Result artefact, written as linear text in the Evidence
  search report's style with a side outline and collapsible sections, each section after the
  first carrying a summary of one or two sentences for when it is closed. It reads as an
  **options paper** and stands alone for a reader who has not opened the assessments. Under the
  title a **scope line** names the options compared, the variant of each, and how many other
  longlist options were not assessed (the report no longer lists them; this replaces ruling
  19's list). Sections: **Key findings** · **Background: current policy** (drawn from the
  baseline, adding nothing to it, with a link to it) · **Options considered** (one paragraph per
  option, carrying the detail the table leaves out) · **Comparison of options** · **Key
  differences between the options** · **Cross-cutting issues** (conditions for success, barriers
  and dependencies that several options share) · **Trade-offs** · **Interactions between
  options** · **Risks and uncertainties** · **Next steps** · **Questions for decision makers**.
  The report says which option is stronger on each thing that could matter most, names an
  option that is clearly weaker, and says so when every assessed option acts on the same
  driver. **Written after the assessments, from the page and papers of every shortlisted option
  with a finished assessment of its current design and the whole stored baseline** (an option
  that failed is named in the scope line as not assessed). When the shortlist no longer matches
  the options a report covers, the report is marked out of date; the next run rewrites it, and
  when every shortlisted option is already assessed, "Rewrite the report" does so without a new
  assessment. **With fewer than two assessed options there is no report**; the Report tab points
  to that option's assessment. Before assessment the Result tab opens on the longlist and the
  Report view is marked as available after assessment; an on-demand report from the longlist is
  deferred. Baseline, Longlist (list · grid · shortlist views) and the assessment pages are
  working views behind it.
- ✅ **Comparison is in the report only** (rulings 7, 45, as revised). One table, a row for each
  option with **"Current policy continues" as the first row**, and five columns: Potential
  impact · Strength of evidence · Cost · Deliverability and timescale · Main risk. It is not
  widened and must read well with ten options. Ratings are plain words. "Strength of evidence"
  says what kind of evidence there is (an effect measured on the final outcome, on an earlier
  step, schemes not evaluated, an argument from relatives, a proposal only) and how sure it
  leaves us. No table on the Shortlist view, no sorts, **no composite score, ever.** A
  variant's row shows only the variant's own evidence (ruling 15).
- ✅ **Baseline profile ("Do nothing")** (rulings 2, 24). Its own structure, different from an
  option's because the question is different. Sections, in this order (the problem and what it
  costs, then why, then what is being done): **Key findings** · the problem now · who is
  affected · trend if nothing changes (with what the trend assumes, and for each assumption what
  would show it to be wrong) · cost of inaction · what drives it · what is in place (the
  measures in force and who holds the powers) · what is already changing · how well current
  measures are working · **what is contested** (rival explanations of the problem;
  disagreements between sources) · what is not known. There is **no "Key assumption" section
  and no section the writer proposes**; there is **one shape**. Each section
  after the first carries a summary of one or two sentences for when it is closed. The measures
  in force and the changes under way are shown **from the stored ledger, in groups**, not from a
  table the writer writes. Sourced sentences cite their documents sentence by sentence; the
  model's own sentences carry no citation (ruling 40 as revised; [trust.md](trust.md)); the tool
  does not forecast. In v1 the baseline searches Overton and OpenAlex only, and its coverage
  statement names live official statistics and departmental pages as not searched; the user may
  supply them as stated facts (ruling 43). The source-tier skew (grey literature) is visible.
  "Do nothing" is the reference wherever options appear — a sentence with a link on the
  longlist, the fixed line "The situation today: Baseline" on the shortlist view (never a
  place), and the first row, "Current policy continues", of the report's comparison table.
- ✅ **Longlist.** The header reads "N options in M themes", with " · K excluded" only when K is
  above zero (task 046, R83). Options grouped by generated theme or by lever type (Group by; no
  facets, R84; owner: "they still feel too granular to be useful filters"); each theme carries a
  one-line "what it does"; each row carries its name, a one-sentence description, a grey line —
  lever type · origin when not clustered · relations (variant of · part of · also found as) · the
  **evidence signal** — and its state (on the shortlist · suggested · from your evidence search ·
  added by you · excluded with the constraint · no in-scope evidence). The **evidence signal** is
  one line by code, the same words on the row and the card: "17 documents evaluated it · 12 more
  describe it · Evaluated in the United Kingdom and 5 other countries · Measures 2 of your 3
  outcomes" — the countries are the distinct places of the evaluating documents, the plan's Where
  country first, resolved to one short English name each (R76, R85). Its source-quality profile
  shows unknown-type and non-evidence documents as their own buckets (ruling 43). Two views: list
  (for judging each option) and grid (**primary lever type × ambition**, for judging the set, at
  most four options a cell, R60; ambition is relative to the list — Smaller · Middle · Bigger —
  with a one-line justification, carried as a **tier-4 reasoning claim** since no evidence has
  been read when it is assigned, ruling 20; owner 2026-09-07; the words "as described, not
  measured" dropped from the card, owner 2026-09-24, task 045 D33: "D33 wins, amend trust.md").
  The grid is built **reduced** before the proposal: tiles that open the option and show its
  states, no shortlist actions, gap messages or footer (D12; owner: "reduced grid in task 2").
  A click opens the **option card**, **assembled** from the passes' outputs, not written by the
  synthesiser (an on-demand written summary at first open is a recorded seam — D15; owner:
  "Assembled in task 2, on-demand summary as a seam"). The card ([task 046 contract](../../../tasks/046-longlist-refinement/contract.md), R61–R68, R76–R82):
  the header (title, description, the grey line, Exclude, Add to shortlist or Remove from
  shortlist; no boxes and no "scoping pass" chip);
  under the description, the option's **status** in words and, unless none was found, one line
  on what would be new and one on the other parts of the Where where it is also in place (a
  status is never a verdict on the option's worth; options fully in place sit in a closed group
  "Already in place here" at the foot of the list);
  a user constraint the option fails as a callout under the description, naming the constraint
  and the reason (R78; the built-in checks never show); the evidence signal; then three sections
  in order. **How it works**: the lever line — "Lever: Subsidise, with Provide a service and
  Inform." — with its reason in grey under it; a lead-in from the option's setting kinds,
  "Delivered in schools and at home. It typically involves:", then at most six design features
  (R62, R77). **What it would take, Policy Atlas's estimate** (its heading says it is an
  estimate before assessment, R44): collapsed, Ambition and the marked lines,
  each with its level word, "Middle" for the middle group (Cheaper · Costlier, Quicker · Slower,
  Lower · Higher, Simpler · More complex); expanded, Ambition then the nine lines, each a name,
  a level word where it has one and one plain sentence; the ninth line, **Potential impact**, is
  a labelled conditional on how big a difference the option could make to the user's outcomes
  if it works, reasoned from its mechanism, its reach and the baseline's drivers, and marked
  Lower · Middle · Higher against the list; the authority label beside "Who decides" when the plan
  holds a who-can-act consideration (R65, R70). **Evidence**: an opener by code, "Evaluated in
  17 documents. 12 more describe or recommend it.", with the **maturity rung** computed from
  coverage (*Proposal only* · *Described* · *Evaluated* · *Reviewed*) and its two modifiers
  (*none in your setting*; *most recent evaluation before* a year); **Your outcomes**, one line per plan outcome
  in the plan's words with its count of evaluating documents, "none" or "not a target of this
  option" in grey (R79; the word is "targets", never "serves" or "aimed at"); **Where it has
  been evaluated**, one generated sentence per place of the evaluating documents — the plan's
  Where country first, then the other countries by count, then "No single place" — each
  trace-checked in code, with a template sentence built from the record fields when the check
  fails (R80); the **Documents** disclosure, closed by default, "▸ Documents · 29 · read from
  titles and abstracts only", two groups — "Evaluated it" and "Describe or recommend it" —
  each line the linked title, the record's programme name, place, folded *tried on* kind and
  outcome, then tier · evidence type · year, five lines then "Show all N", a click opening the
  Evidence search's source dossier with the option's records in its findings slot (R67, R81).
  Thin and empty cards keep the structure and leave out a block with nothing to say (R82). The
  words are "evaluated", "evaluations" and "documents", never "studies" in authored copy
  (R90). Before assessment the card never shows "how sure" (ruling 33), no transferability line
  (R66), no "tried on" line, no where-tried block and no examples block (their coverage keys
  stay, R80). Once the option is assessed, the card holds its assessment page.
- ✅ **Shortlist view.** A third mode of the longlist beside List and Grid. Before assessment:
  the fixed line "The situation today: Baseline", linking the baseline (never a place); the
  places, grouped *Added by you* then *Policy Atlas's picks*, alphabetical within each group so
  no order reads as a ranking, each with its lever type, ambition, maturity rung, reason and
  *Remove from shortlist*; **Suggest more**; the risk appetite as a control; the note "What this
  shortlist leaves out"; **Assess these N**; then the other included options with *Add to
  shortlist*. Each proposal is recorded as one event, the **shortlist assembly record** (each
  place, its reason, who filled it, the note and the appetite); History shows "Policy Atlas
  proposed N places". During a run a progress card shows each option's state in words and then
  the report's; after it, each assessed option reads "Assessed" with a link to its page, and the
  action offers to assess the options still without an assessment. The shortlist view shows no
  comparison table.
- ✅ **Assessment page** (on the option card; rulings 8, 13 as revised). One writer writes it
  from the working papers, the scheme ledger and the evidence balances. It replaces the verdict
  strip, the "At a glance" profile and its section list. Top: a **headline sentence** whose verb
  carries the certainty, and one line of **ratings in plain words** (Potential impact · How
  sure · Tried · In the Where now · Cost · Main condition). Then: **Key findings** · **The option
  and where it stands** · **How it is meant to work** · **Potential impact** · **Where it has
  been tried** (or **Comparable policies** when the option itself has not been brought in
  anywhere; a relative is a policy that works through the same mechanism, in the same field or
  in another) · **What the evidence shows** · **Where views differ** · **Would it work in the
  Where** · **What it would take** · **What is not known**. Key findings are short; every other
  section takes the space its substance needs, and each section after the first carries a
  summary for when it is closed. "How it is meant to work" draws the option's **chain** from the
  first change to the final outcome, stacked top to bottom with the Theory of change canvas's own
  boxes and its mark for the one link that is the leap; side effects are not steps; the
  connections carry no verdict, because checking each connection is the Theory of change
  capability's work. The chain is stored with the assessment as an early theory of change that
  the Theory of change capability can later build on. "What the evidence shows" has a paragraph
  for each step of the chain. Counts on the page cover the schemes the page uses. Each sourced
  sentence cites its documents, with line ranges where read; the model's own sentences carry no
  citation. After "Would it work in the Where", each plan **preference** reads *met*, *not met*
  or *cannot be checked*, with its reason. For an option in place in part, the page covers what
  would be new and says what exists. A **basis line** at the foot states the searches run and the
  documents found, read in full and read as abstract only. It downloads as PDF and Markdown.
  Never a score, a traffic light for the option as a whole, or a recommendation. Next steps: ⏸
  run a full evidence search · ⏸ start a theory of change ("How would this option work?"; a
  later task, which starts from the chain the assessment stores; design agreed in ADR 0042) ·
  remove from shortlist.
- ✅ **Case studies** come from three tiers typed by provenance: the academic corpus (especially
  observational and quasi-experimental implementation accounts), **Overton grey literature (the
  workhorse and the USP)**, and supplementary verified web links (gap-filler, lowest tier). A
  case study never silently raises an evidence-strength rating (concept § Case-study sourcing).
- ✅ **Sources tab = the Evidence search's Sources component** (ruling 46): By option · Landscape
  · All sources (· Findings when a deep search was inherited), the coverage header stating what
  was searched (documents retrieved and passed, inherited versus added (ruling 22), what was read
  at which depth (ruling 16), set aside under the evidence scope, not read under the cap, not
  searched), filter chips and the document table, plus scoping's statuses (*set aside: outside
  evidence scope* · *read in full* · *abstract only* · *not read under the cap*) and an Options
  column.
- ✅ **Density rule.** Never all layers at once; collapsed headers carry their takeaways; detail
  on demand. Applies to every scoping surface (concept § Option click-through).

## Product surface

Settled by the owner on the wireframes (rulings 1, 13; source
[README](../../sources/options-scoping/README.md)):

- ✅ **Navigation is the task's** (post-038 vocabulary, ruling 40): **Agent · Result · Sources ·
  Share · History**. The plan document and the planning chat live in the Agent tab. **Result is
  the report** (ruling 32), with **Baseline** and **Longlist** (list · grid · shortlist views) as
  working views reachable from it and from the run's progress. The chat is always the left
  column; the right column holds the current content and opens wide for the longlist, the grid
  and the assessment pages. ("Assessment" is a state the shortlist is in, not a place.) The grid view's
  rows are the fixed lever types (ruling 20). The boards were redrawn to rulings 15–44 on
  2026-09-07 and refined to rulings 45–50 on 2026-09-08; where a board and a ruling still differ,
  the ruling wins (source README).
- ✅ **The plan is presented exactly like the ES search plan**, in the Agent tab: the navy plan
  document beside the Task Agent conversation, with Question · What we are trying to change · Settings · Constraints
  (each with when it is checked) · Plan steps · Check-ins, an Edit action per section, and one
  start action.
- ✅ **Design language follows the ES report**: one body size, grey for secondary text, small
  uppercase labels only where necessary, as few chips and colours as possible (blue for links,
  the primary action and shortlist state; states written as words), no jargon. Outputs (baseline,
  assessment page, report) read as **linear text** with a side contents outline and collapsible sections;
  working lists (the longlist) keep the typography but stay **clickable lists** — selectable
  rows with their actions as line icons (add to shortlist · remove · exclude · include again;
  words as tooltips) and no contents sidebar.
- ✅ **The longlist exists from the first minute of its build** (task 058, S5): the Result tab
  lists the suggested options as soon as the suggest stage ends, each row with the status of its
  own search (queued · searching · searched with its count), then stage-level lines for the
  abstract reading and the clustering (options may be folded together or added), then the
  profiles, the constraint checks and the themes landing as waves, and the shortlist marks at the
  end. No qualifier word: the stage line and the moving rows say it is being built.
- ✅ Sample constraints and questions in design artefacts use plain words so the logic can be
  checked by eye (ruling 10). The design reference is the NEET question; nothing on it is a
  finding.

## Check-in points

- ✅ **Plan confirmation** (before anything runs) and **plan re-confirmation against the
  baseline** (before any option is generated; the pause is a place to question the baseline in
  chat and the only time the user can correct its list of measures) — the first gate.
- ✅ **"Assess these N"** — the second gate, the only point after the longlist where the user
  commits real time and money on options other than those they chose to keep.
- ⏸ **Full evidence search** — per option, always the user's call; deferred to a later task.
- ✅ **No Evidence search check-ins.** An Options scoping walk pauses for none of Evidence
  search's check-ins or floor triggers ([execution-orchestration](../../system/execution-orchestration.md));
  a trigger that fires is still recorded and shown as a flag. The two gates above stay its own
  pauses.
- ✅ **The two gates and the steering mode** *(owner ruling 2026-09-09, task 044 contract)*: the
  gates pause in every attended mode. In **unattended** the run passes them on standing defaults —
  the plan confirmed against the baseline as it stands, "Assess these N" with the proposed
  shortlist as it stands (the first ten in its order when it holds more) — each recorded as
  `decided_by: standing_default` and flagged in the
  end-of-run review. Owner: "allow the user to have an unattended mode where it goes all the way to
  the assessed shortlist and report without input, however this shouldn't be the default." The
  default mode is "At the key decisions". Substance is never silent: the mode moves the decider,
  never the visibility.
- ✅ Everything else is iteration on living artefacts, not a gate: add or remove from the
  shortlist, Suggest more, change the risk appetite, exclude or include again, revise the plan
  (deltas), rewrite the report.

## Evaluation (❓ shapes the build order)

Open question 1 of the concept, to be sketched before committing the longlist and assessment
contracts:
- ✅ **Primary measure: four behavioural tests on live asks** (ruling 27) — did a materially
  different option or a decisive question enter the team's next piece of advice; did the author
  and the receiving senior correctly read what was supported, inferred and unassessed; did
  source inspection sustain the exact claims used, including any variant and comparator; did the
  official return for the next revision without operator help. The live set includes an
  evidence-dense question, thin-evidence structural questions, at least one official new to the
  domain, and at least one continuation from an Evidence search. A newcomer's inclusion is not a
  success criterion: the test is whether they recognise an omission or an unsupported transfer
  after the baseline (ruling 42). User-requested sorts (guesses, tiers) are evaluated for what
  they discourage from assessment, not only for guess accuracy.
- **Option recall** against longlists in historical business cases and impact assessments — a
  floor, not a target, since those longlists are documented as narrow; expert-built reference
  longlists are needed too.
- A **domain-diverse question set seeded from the real V2 query log** (246 records, 208 distinct
  titles — dedupe first; categories are descriptions, not validated jobs): refineries,
  insolvency, regional disparities, R&D talent, digital infrastructure, waste management,
  university finances, small boats, industrial energy prices.
- **Screening-reason quality**; **guess-versus-evidence agreement** for the reasoned guesses
  (ruling 12).
- **The assessment and the baseline** are evaluated against briefings written by people: for an
  option, the share of a reference briefing's key points that the page states and of its
  references that the search found, and the points the page adds; for the baseline, the share of
  a reference list of current measures that it holds with the right state. The measures record;
  they do not pass or fail.
- ✅ **Feasibility checks before any contract, in order** (ruling 42, which calls them spikes): 1 advice and commissioning on live asks ·
  2 evidence attribution and confidence · 3 option-grain construction and selection stability ·
  4 local-condition adjudication · 5 balanced reading within a real budget · 6 a
  specification-level contract trace of one inherited question and one edited variant. Each names
  the question it answers and the result that would change the design (`pass3-answer.md` § 5 in
  the review pack).
- ✅ This spec carries **no build-order guidance** (ruling 28): slicing into tasks is a
  contract-time decision and the initial build is expected to be several tasks. A check order is
  not a build order.

## Open decisions and deferred seams

❓ Open (carried from concept § Open questions, updated by the rulings): 2 mini-search cost
envelope (the reading shape is settled: a first read of every held document, then analysts
with tools; schemes, not documents, are counted) · ~~3 rapid latency budget~~ (no depth setting for now) · ~~4 option-minting mechanics~~ (closed by task 046,
R1, R2, R14: reader grain, target 20, ceiling 25, the fold) · ~~5 taxonomy storage~~ (closed by task 045,
D8: one versioned list in code, the taxonomy version on every option, *none fits* counted and shown)
· 6 official-statistics and departmental sourcing for the baseline (the baseline's own chain
is settled) · 7 iteration mechanics and versioning ·
8 the entry point from the product's front door (the rest of the product surface is settled) ·
9 magnitude banding (requires its own eval before any band reaches users) · 10 the similarity
measure behind "most similar neighbours" in the standard sense-check (settle when that task is
contracted).

⏸ Deferred: deep mode · the applicability capability · critical review · the Theory-of-Change
session · collaborative rating · org-level memory · meta-analysis across several corpora ·
"Assess all kept options" (ruling 19) · an orientation / domain-primer capability (ruling 24) ·
a full evidence search for one option (ruling 9) · the sense-check branch (ruling 25).
Considered and rejected (ruling 29): a primary-author / senior-reader hierarchy; an
argument-only transferability cell; removing the do-nothing band; assessing every kept option
by default; evidence restrictions as plan Settings.
