---
type: Capability spec
title: Options Scoping — trust rules
description: OS's instance of the trust contract — generation is free, interpretation is labelled, assessment is grounded; the effect and transferability cells report and never compute.
tags: [capability, options-scoping, provenance, honest-absence, no-composite]
timestamp: 2026-11-30
---

# Options Scoping — trust rules

OS's most consequential outputs are **judgments about options** — how big, how sure, does it
transfer, would it work here — made early, on a shallow pass, in domains the corpus may cover
thinly. The design must make it structurally impossible for a suggestion, a guess or a shallow
pass to masquerade as an assessed fact, and for a fused number to stand in for a judgment. This
file is OS's instance of the system trust contract
([../../system/provenance-grounding.md](../../system/provenance-grounding.md)); distilled from
[options-scoping-concept.md](../../sources/options-scoping/options-scoping-concept.md) § Trust
principle, § Effect cell, § Transferability cell, rulings 3, 4, 12, 13, 14, and the review-round
rulings 15–23, 26 (which win where they differ). The review's central correction: the trust
boundary runs between **propositions**, not between cells or sections — a labelled row is not a
supported sentence, and the sentence is what gets copied into advice.

## The principle: generation is free, interpretation is labelled, assessment is grounded

- ✅ **Generation is free.** Suggesting an option needs no source. A suggestion is a labelled
  hypothesis ("suggested by Policy Atlas", "added by you") and enters the same funnel as
  evidence-derived options. This is how structural and thin-evidence options get in at all.
- ✅ **Interpretation is labelled.** Mechanism sentences, failure modes, assumptions and the
  **ambition tag** (assigned at longlist depth before any evidence is read, relative to the list —
  Smaller · Middle · Bigger — by `option_profile`, task 046 R40, R65; a tier-4 reasoning
  claim, ruling 20; the option card no longer carries the words "as described, not measured" —
  owner 2026-09-24, task 045 D33: "D33 wins, amend trust.md") and the nine lines of "What it
  would take" (an estimate before assessment, task 046 amendment 2; the ninth, Potential impact,
  is the model's reasoning, labelled like the legal-change line) reuse the ES's claim-type and
  grounding-tier machinery rather than a new scheme: tier-2/3 inferences
  where the literature supports them; capped, visibly labelled *reasoning* claims (tier 4,
  "reasoning, not evidence", which must not smuggle findings) where they are the model's own
  analysis. The full evidence search is what upgrades interpretive claims toward cited tiers.
- ✅ **Assessment is grounded.** What an assessment reports about an option — what happened
  where it was tried, effects, costs, views — is a **sourced** sentence that cites its documents,
  with line ranges where read. A **counted** sentence gives a count of schemes or documents. The
  model may also reason beyond the documents and use what it knows, in any section; such a
  sentence is its **own**, and in options scoping a sentence with no citation is the model's own
  — the absence of a citation is its label, and no label is written into the prose
  ([../../system/provenance-grounding.md](../../system/provenance-grounding.md)). A labelled
  **conditional** magnitude ("large if it works"), bound to a pathway and a reach, is permitted
  on the card and in a shortlist reason; an unconditional magnitude, a probability, a number or
  a forecast of what will happen is not. Unassessed options show honest empty states: "not yet
  searched" or "no credible evidence found", never a hedged guess. Before assessment an option shows what the screened set holds — the **evidence signal**
  and the **source-quality profile** of its documents (by role, evidence type and appraisal
  tier), where it has been evaluated, the plan outcomes with an evaluation — plus its labelled
  reasoned guesses, its ambition and its estimate of what it would take, and says so;
  it never shows "how sure" (ruling 33). After assessment, **"how sure" is the analyst's
  judgement in words**; the computed balance of the evidence for each step of the chain is a
  cross-check shown beside it, and where the two differ the page says why. The units counted are
  **schemes**, not documents, so several papers on one scheme count once.
- ✅ **Support belongs to the specified design, and binds to a finding** (rulings 15, 36): a
  document that discusses two designs may support both through distinct findings; a substantive
  edit suspends inherited claims until the variant's own assessment. Evidence for a youth guarantee with
  an obligation is not evidence for one without. A user-modified option is a variant with its
  own assessment; the parent's evidence appears on its page only as *related evidence for a
  different design*, never in the report's row for it. The unresolved difference stays in the
  main proposition ("a hypothesis, with evidence from related implementations and an unresolved
  difference"), not in a caveat beside the parent's numbers.
- ✅ **Claim depth follows reading depth** (ruling 16). Every claim carries the depth of what was
  read — abstract or full text. A section may not assert what the read material does not
  support. Abstracts are quotable anywhere. "Reasoning" never labels an empirical claim about
  the corpus: "every evaluated scheme paired the offer with an obligation" is a **corpus
  finding**, cited by its coverage denominator and the option's sources list ("12 of 12
  evaluations read"; Sources tab → by option), never by a wall of per-document citations, or it
  is not said (owner, 2026-09-07). The denominator is the **rendering**; behind it stands a
  reproducible membership set and a per-source support record, as the Evidence search's pattern
  claims already require (ruling 39).

## Provenance labels every surface carries

- ✅ **Basis on every assessed output:** an assessment page and the baseline state what they
  rest on — searches run, documents found, read in full, read as abstract only; an export
  carries it too. This replaces the *scoping pass* label. The basis describes the work done; it
  does not stand in for claim-specific support, which each claim carries itself (ruling 16).
- ✅ **Source tier per case study:** academic · Overton grey literature · verified web. A web
  case study never raises an evidence-strength rating. The baseline's skew to official
  statistics and grey literature is shown, not hidden.
- ✅ **Coverage denominators:** "3 of 5 documents", "6 of 9 evaluations" — never a bare
  adjective standing in for a count. A denominator plus the option's sources list is the
  citation form for corpus-level claims.
- ✅ **Editorial structure is unlabelled; propositions never are** (ruling 39). The report's "Next
  steps" and "Questions for decision makers", and the sense-check's "questions to put to the
  department", are scaffolding assembled from already-labelled unresolved points and carry no tier
  label of their own — but no new empirical or evaluative proposition may enter them unlabelled,
  including inside a question ("how will you scale this proven low-cost intervention?" carries
  two assessment claims). Before assessment they identify unknowns only.
- ✅ **What was searched** is stated on the Sources tab and in the Export bundle: documents
  retrieved and passed, inherited versus added (ruling 22), grey literature, web, screens
  applied, what was read at which depth, and explicitly *not searched*. Breadth is claimed;
  exhaustiveness never is.
- ✅ **The record travels** (ruling 21). The export carries the full longlist with states and
  reasons and the shortlist assembly record, so a reader outside Atlas can see what was
  considered, excluded and why.

## The effect cell: report, don't compute

- ✅ V2's 1.0–5.0 impact score is the anti-pattern (a composite of categorical LLM judgments,
  similarity weights and dampening with undefined buckets, unknown treated as a small positive,
  two competing formulas, and extracted uncertainty that never entered the score). The
  no-composite rule extends to **cells, not just rankings**.
- ✅ **Potential impact is a reasoned judgement, not a computed figure.** The assessment's
  "Potential impact" block judges how much of the problem the option could shift here,
  reasoned from the driver's size, the option's reach, its effect where it was tried and any
  existing estimate, with its assumptions stated. A figure that others modelled is reported as
  theirs and marked so.
- ✅ **Magnitude** quoted in native units with citations ("10–25% across 3 RCTs"), each with
  its own comparator, population and period, never converted across measure families, never
  pooled across contexts.
- ✅ **The comparison is in the report only** (ruling 17 as revised). One table, with "Current
  policy continues" as its first row; no table on the Shortlist view. No ordering of options, no
  number that fuses judgements, no sort; ratings are plain words. The report says which option
  is stronger on each thing that could matter most, and names an option that is clearly weaker.
  Cost comparisons only on matching bases. Scoping does not forecast.
- ✅ **Scannability** via the source's own characterisation, quoted with provenance ("a small but
  robust effect"). ✅ **No analytical banding in v1** (the ratings line on an assessment page is the analyst's
  judgement in plain words, not a band computed from scores); ❓ banding after v1 requires its own eval
  (literature-anchored or session-calibrated, concept open question 9).
- ✅ **There is no impact scalar**, no rank and no number that fuses judgements. The longlist can
  be sorted by one judgement at a time when the user asks (its higher, average and lower
  groupings against the plan's requirements); the report's comparison is not sorted.

## The transferability cell: would it work here, working shown

- ✅ The *here* working paper asks whether the option would work in the Where and what the
  smallest fair test would be. The page states the **conditions** the option depends on, each
  with its state in the Where, and a **summary in words**. There is **no verdict word derived
  from rows and no ceiling rule**; the judgement is the analyst's, reasoned in the open.
- ✅ The model's general knowledge is allowed here as anywhere, as its own sentence with no
  citation. A fact about the Where that the documents give is cited; a fact at a containing
  geography is shown as context with its level and date, and is not presented as a local fact
  (ruling 34).
- ✅ The user's context is typed **stated by you** (a fact about the present) or **planned by
  you** (a commitment) — the plan's **Your context** section, with the user's verbatim words and
  turn provenance ([plan-as-object](../../system/plan-as-object.md)); "you" is rendered from the
  user id. A commitment becomes a named condition ("Conditional on: local delivery funded"). A
  stated intention never acquires the force of verified capacity.
- ✅ **No numeric fit score, no dampening, no factor fractions**; the two V2 scoring mechanisms
  do not fold in. The cell is a first-class eval axis (calibration).

## Reasoned guesses: interpretation in the shortlisting stage

- ✅ For constraints that can only be checked after assessment (cost, effect, evidence
  strength), each option carries a **reasoned guess** — a capped reasoning claim ("cost: likely
  low") — so the user can sort by it if they choose. The label that says a guess or an estimate
  is not evidence sits on the block's heading ("Policy Atlas's estimate", before assessment),
  not at the end of each sentence (task 046 amendment 2, R44; owner: "we don't need 'a guess,
  not evidence', it sounds too LLM-generated."). The default
  preference **"Transferable to *Where*"** is the exception: no guess before assessment, its row
  reading "checked at assessment" (task 045, D22; owner: "Should be a default preference"; an
  argument-only transferability cell was rejected, ruling 29).
- ✅ Guard rails: capped wording ("likely", never "is"); visibly labelled on every surface; a
  flag and a **user-requested** sort, **never a screen and never an exclusion**. Labelled
  reasoned estimates on the card **may inform the shortlist pick** when stated as conditionals
  (this amends ruling 19's "guesses must not feed the proposal"); what stays out of the pick is
  any claim of reported effect, cost-effectiveness or evidence strength, study count and quality
  tier. After assessment each plan preference is checked (*met*, *not met* or *cannot be
  checked*, with its reason; never an exclusion), with any disagreement with the earlier guess
  shown side by side ("guessed low; reported £6,500 per placement"). ✅
  Guess-versus-evidence agreement is an eval axis.

## Screening and shortlisting: judgments that are checkable, never silent

- ✅ Every exclusion cites the specific constraint it broke; the excluded option stays visible
  in its theme and can be included again. Thin evidence never excludes. LLM judgments about
  whether an option breaks a constraint are fallible and therefore shown and overridable.
- ✅ **A restriction on evidence is not a restriction on options** (ruling 23). Evidence-scope
  constraints act on retrieval and screening and can never exclude an option; an option whose
  only example is out of scope stays, marked "no in-scope evidence". The agent asks when a
  sentence is ambiguous. Screens judge the option as a kind of action, on its specified design
  (task 046, R21); screen findings that rest on the corpus are cited.
- ✅ Shortlist places carry **one reason** that names a fact on the card, limited to what is
  known at that depth; study count alone is never a reason, nor is a claim that the option
  works; thin evidence is a reason to assess (ruling 19). About five places by default, with a
  spread of lever types and ambition as a preference (this replaces ruling 20's one place per
  lever type). **Never a fused cross-list score**; weights are a political question. After
  assessment the report compares, without an order or a sort.
- ✅ **Omissions are explicit.** The report's scope line names the options compared and gives
  the number of other longlist options that were not assessed, and the export carries the full
  longlist with states and reasons, so "no ranking" cannot be defeated by silent selection
  (ruling 19 as revised).
- ✅ The report's top line is PA's reading, never a ranking, and says so; the proposal is a
  provisional allocation of reading effort, never "representative coverage" (ruling 37).

## What is structurally impossible

- A suggestion appearing with an evidence-strength rating it did not earn.
- A variant's row or the report showing evidence that was earned by a different design.
- "How sure" shown for an option before its assessment, or a source-quality tier presented as
  confidence in an effect.
- A question or closing element carrying an empirical or evaluative proposition with no support
  record behind it.
- A local transferability factor filled by an aggregate or average from a containing geography.
- A claim asserted at a depth greater than the material read for it.
- An assessment page, the baseline or the report shown or exported without its basis.
- A number or ordering that was computed by fusing judgments; a rank; a default order of
  options by merit.
- A guess that excludes an option, that reaches the shortlist pick as anything but a labelled
  conditional, or that survives the reported fact without both being shown.
- An option excluded by a restriction on evidence.
- A "your context" entry that was the user did not state.
- A cost comparison across options on non-matching denominators, price bases or scope.
- A factor count standing in for a transferability judgment.
- A case study raising the how-sure rating.
- An export from which a reader cannot see what was considered, excluded and why.
