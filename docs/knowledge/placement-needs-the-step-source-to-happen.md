---
type: Behaviour
title: A chain step is supported only by a document in which the step's source happened, so final steps often read "Not enough evidence"
description: "Option placements use the Theory of change judge's support words, which judge what happened to a step's result once its cause happened. A whole-option outcome trial is therefore \"not about\" a final step whose source is an intermediate state (\"healthier patterns persist\"), and that step's balance reads \"Not enough evidence\" while the analyst's words carry the trials. Seen on all three options of a live run."
tags: [options-scoping, assessment, theory-of-change, placements, judge, behaviour]
generated:
  by: claude-opus/5.5
  at: 2026-12-02
sources:
  - resource: backend/src/policy_atlas/options_scoping/assess/placement_prompt.py
    title: "`Placement.support`, the guideline on final outcomes"
  - resource: backend/src/policy_atlas/theory_of_change/check/judge_prompt.py
    title: "§ Support: check first that the source happened"
  - resource: backend/src/policy_atlas/options_scoping/assess/claims.py
    title: the balance by `link_verdict`
  - resource: ../tasks/059-scoping-assessment/verification.md
    title: "§ Live check 5 (five options)"
---

# Rule

- An option's chain is a list of steps, each "if this (the source) happens, then that (the
  result) follows". The placement call judges each document against one step with the support
  words of Theory of change's judge: what happened to the result **once its cause happened**.
  The judge states the rule outright ("Check first that the source happened in the document; if
  it did not, the answer is not_about"); the placement prompt carries it in the `support` field
  and adds that a document showing the option's final outcome moved does not show that this step
  is why.
- So a trial of the whole option (for example, a programme and children's BMI) supports a final
  step only if the step's source is something the trial shows. When the chain puts an
  intermediate state before the outcome ("If healthier patterns persist, then childhood obesity
  falls"), the trial did not show that state, and every placement on the last step is
  `not_about`.
- The balance on that step then reads "Not enough evidence", while the analyst's words for the
  same step cite the outcome trials. Expect this on any chain with a persistence or reach box
  before the outcome; it is the rule working, not a fault.
- Do not loosen it in the placement prompt alone: the support words would then mean two things
  across the two capabilities, and the shared balance rule weighs them as one.

# Why

Live check 5 (three options): the last step of each chain (sources "healthier patterns
persist", "sustained improvements reach enough eligible children", "children sustain an overall
dietary change") had only `not_about` placements and "Not enough evidence", beside analyst
summaries that named the trials. A replay of one step's input gave the same placements, with
the trials' notes in front of the model; on an earlier step whose source the trials did show,
the same null trial was placed as `refutes`.
