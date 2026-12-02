# Rubric: 059-scoping-assessment

Draft with contract revision 3.4. Terms and ids are in [contract.md](contract.md). The task is
done only if every box holds.

1. [ ] Implementation satisfies [contract.md](contract.md).
2. [ ] `make verify` passes; the declared manual and eval checks pass (A1 to A7).
3. [ ] No approval-gated change beyond the contract's: schema (§ Constraints), egress
       (OpenAlex, Overton, full-text fetches, `bedrock` only), public interface (the routes of
       § Constraints).
4. [ ] No generated files or secrets edited by hand.
5. [ ] No test deleted, skipped or weakened unless its behaviour stays covered and the review
       confirmed it. No Theory of change test changes what it asserts (A3).
6. [ ] Verification evidence recorded in [verification.md](verification.md).
7. [ ] Known gaps and deferred seams listed in [docs/deferred.md](../../deferred.md).
8. [ ] Required review stack ran for Tier 4, or a skip is justified in writing.

Slice-specific:

9. [ ] BL2: every document that passed the baseline screen has a first read; no baseline
       document is embedded; no acquisition target is keyed on depth.
10. [ ] BL3, BL6: the measures ledger, the drivers and the powers are stored rows; each
        measure has a state and the date of its newest support.
11. [ ] BL5: the baseline has the sections of BL5 and no "Key assumption" section; the code
        that read that section is gone.
12. [ ] BL7: the longlist steps and the Task Agent read the short form; no reader cuts the
        full baseline text.
13. [ ] BL8: a user's correction of a measure is stored as the user's and reaches the
        longlist status and the assessments.
14. [ ] LS1 to LS3: every longlist option has a status and a "what would be new" sentence;
        an `in_place` option is grouped apart and can still be shortlisted.
15. [ ] B1: a second "Assess" runs only options with no finished assessment; a failed option
        runs again; a start during another walk is refused. The action is off while the shortlist holds more than 10;
        an option taken off keeps its assessment.
16. [ ] B3, B4: one option's failure leaves the others assessed; each option's state is
        readable; the report is written last.
17. [ ] B5, B6: the stored search plan has six lanes and a mechanism sentence; no assessment
        document is embedded; a document with no full text is kept and marked abstract only.
18. [ ] B10: each analyst runs as a tool loop with reasoning on; the four first papers run
        side by side.
19. [ ] B11, T3, T3b: the stored chain is built from Theory of change's graph types, passes
        its graph check as drawn, and loads as its import form; the balance comes from
        `link_verdict` unchanged.
20. [ ] B12, R1: one writer call for each page and one for the report; every sentence
        carries its kind.
21. [ ] R2 to R4: the table's first row is "Current policy continues"; no order of options,
        no fused number, no sort; the report is marked out of date when its set of options
        changes. With one assessed option there is no report (R5).
22. [ ] D1 to D3: every first read and analyst read is a `document_read` row; each read
        document has a card; no read crosses tasks.
23. [ ] No migration touches a Theory of change table.
24. [ ] A3: the Theory of change tests pass with no assertion changed.
25. [ ] Q1 to Q4: failed quotes are removed and counted; failed claims and unfound numbers
        are flagged and visible.
26. [ ] Q5: the evaluation set is committed with answer keys and links, with no unlicensed
        copied text; its script runs and records.
27. [ ] Q7: each new prompt has a refinement-loop record against the quality criteria below.
28. [ ] Q8: step times measured on staging, medians with stalls apart.
29. [ ] Every new model call site has its own route step; prompts are hash-pinned; no effort
        literal in code; no document text is filled in as template text.
30. [ ] Accepted spec changes applied, each with a line in the spec bundle's `log.md`; none
        applied without the owner's word. The Theory of change spec is not edited.
31. [ ] ADR 0051 accepted, with the rollback plan.
32. [ ] Q6: the owner's hand check is recorded with what changed after it.

Screens ([design-annex.md](design-annex.md) version 6; tested on rendered components and the
mock journey, never on a style class name):

33. [ ] Baseline: "Key findings" first; a closed section shows its summary; measures and
        changes are grouped with counts; a row opens to "Responsible body" and "Sources"; a
        correction shows "Changed by you" and its old value.
34. [ ] Longlist card: status and "Would be new" lines; `in_place` options in "Already in
        place here", still shortlistable.
35. [ ] Assess: off with its line above ten options; "Assess {m} more"; a failed option shows
        its reason; the progress card shows each option's state and no percent or time.
36. [ ] Assessment page: the section is "Where it has been tried" or "Comparable policies" by
        the evidence; the chain is stacked, with a sentence and "Evidence for this step"
        beside every step and the mark on one link; sourced sentences show citations and no
        text explains unsourced ones; a flagged claim stays visible with its flag.
37. [ ] Report: scope line; options-paper headings; the table has options as rows, "Current
        policy continues" first, five columns; out of date with "Rewrite the report"; no
        report for one option.
38. [ ] The box, layer names, critical mark and evidence plot are one shared component each;
        the Theory of change screens look and behave as before.

Added after the contract-stage review:

39. [ ] BL1, BL4: the stored baseline search plan names each department and tier it covers;
        five baseline papers are stored.
40. [ ] B2: an unattended run assesses at most 10. B3: a rerun of a failed option makes no
        search or first read that is already stored.
41. [ ] B8, B9, B13, B14: the scheme ledger, the map and the preference checks are stored; a
        rewrite of a page or the report makes no search.
42. [ ] LS3: an `in_place_in_part` option's page says what exists.
43. [ ] R6: a page, the baseline and the report export as PDF and Markdown with scope, basis
        and citations.
44. [ ] A3b, A3c, A4 recorded in verification.md.
45. [ ] BL8: a measure cannot be edited after the baseline check-in is answered.
46. [ ] BL9: chat on a scoping task answers a question from a baseline document's text with
        no embedded chunk in the task.
48. [ ] BL10: a new scoping plan is ready without a depth; no plan screen shows one; the
        longlist runs at its standard target.
47. [ ] Each of the two pull requests passes `make verify` on its own.

## Quality criteria (for the refinement loops of Q7 and the hand check)

Each comes from a fault seen in feasibility rounds 10 to 12b. They are judged by reading, and
recorded; they are not coded rules.

- **C1. About the world, not the process.** No "papers", "records", "the documents held",
  "not verified here", counts of documents read, or the search. An absence is "We found
  no ...".
- **C2. Depth.** A reader learns how the option works, what happened where it was done and
  why the open questions are open. A case is told: what was done, how it was designed, what
  happened and why.
- **C3. Comparators a senior official would accept.** Same mechanism, recent, from the Where
  or a similar state, with a clause on why it is comparable and what does not carry over. No
  case chosen only because it has an evaluation. The Where's own regimes are looked for
  first.
- **C4. Tested and promising kept apart.** An untried option is not written off. The page
  names the step that is the leap, says why it has not been tried when the documents show
  why, and gives the smallest fair test.
- **C5. Potential impact is reasoned in the open.** The size of the driver, the reach, the
  effect and any existing estimate, each with its source or "not found"; then a judgement in
  plain words with its assumptions and how far it could be wrong. A fact that one option's
  page has is not "not established" on another's.
- **C6. Kind of evidence is exact.** "Measured" is used only where an effect was measured;
  schemes that exist without an evaluation are called that.
- **C7. Own sentences are own.** A sentence that restates cited documents is `sourced`. An
  `own` sentence is a judgement, an inference, a planning assumption or general knowledge.
- **C8. The baseline is right about what exists.** Measures from every department and tier;
  in force kept apart from announced, consulted on and ended; a date that is not confirmed
  is said to be not confirmed.
- **C9. Counts match the page.** A count of schemes covers the schemes the page uses.
- **C10. Numbers carry their meaning.** Place, period, comparison, price year for money, and
  measured, forecast or modelled. Figures in different units are not multiplied or added.
- **C11. Stable enough.** Two runs of the same option give the same status in the Where, the
  same rating word for "Tried", and the same next step in the report.
