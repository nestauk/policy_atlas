# Rubric: 073-scoping-cost-latency-quality

The task is **done only if every box holds**. Ids and terms are those of
[contract.md](contract.md) (revision 2); this file does not restate them. An item that
stopped under the contract's stop conditions counts as held for rows 9 to 27 when row 10 holds
for it.

## Core

1. [ ] The implementation satisfies [contract.md](contract.md).
2. [ ] `make verify` passes (A1); the declared measured and judged
       checks ran (A3 to A9), at the widths the quota allowed.
3. [ ] No approval-gated change went in unapproved: schema, auth, egress, dependencies, CI,
       production config, public interfaces, scaffold. The approved ones are exactly those of
       the contract's gate table: M1; F1; L2's two stream changes; the card fields of D8; a
       shortlist-review field for U3 only if the client could not derive the state; the
       "assess" chat verb of U4.
4. [ ] No generated file or secret was edited by hand; `make drift-check` passes.
5. [ ] No test was deleted, skipped or weakened unless another test covers the behaviour and
       the review confirmed it.
6. [ ] Verification evidence is recorded in [verification.md](verification.md).
7. [ ] Known gaps and deferred seams are listed, each with its entry in
       [docs/deferred.md](../../deferred.md).
8. [ ] The Tier 4 review stack ran:
       contract verifier, code review, security lane, adversarial review, simplification,
       human deep review. Findings are in `verification.md`.

## Behaviours

9. [ ] Each behaviour id that landed has one focused test at a public boundary (A2), except
       the pure width constants of L4, L6 and L8. No test asserts a style class name.
10. [ ] Each behaviour id that did not land is named in `verification.md` with its reason
        (stopped, moved by the owner, or waiting for the quota raise), has a `deferred.md`
        entry, and any spec change that described it is put back.

## Content is kept

11. [ ] The cache check ran before C1, C2 and C5 were built, with a fresh prefix for each
        block and the request the product sends. Its four results are recorded for each call
        name (A3). Each C1(b) step landed only if it showed a net saving.
12. [ ] The content check ran on three stored options and one stored baseline, against a pass
        rule that the plan fixed in numbers before the run, and it passed (A4).
13. [ ] No analyst reads less than before: six option papers and five baseline papers (unless
        the owner accepted T1a), the same model and reasoning setting, the quotes in notes
        results, and a read limit that is not lower than 150.
14. [ ] In the live check, every held document of a walk has exactly one screen, classify and
        first-read result, and every screened-in longlist document has one extract result
        (L1, L2).
15. [ ] In L2, two passes never ran at the same time on one scope; no extract run failed on
        the memo key; the event log lost no append (the append-retry count is recorded).
16. [ ] The first-read replay shows no fewer notes kept, and the share of sampled notes whose
        lines do not support the note is recorded and was shown to the owner (D3, A4b).

## Measured outcome

17. [ ] `verification.md` holds the before and after table for each stage and for the whole
        task on the two staging questions (A7): time, cost, calls, cache share for each call
        name, documents fetched and read, peak database connections, fast-tier tokens for each
        minute. It states the cost basis (Langfuse session total at list prices).
18. [ ] In the live check, the fast-tier use for each minute stayed inside the granted quota,
        and any call that its timeout cut is counted, with the step named.

## Quality

19. [ ] In the live check (A8): no trigger paused a walk and fired triggers showed as flags
        (K1); scoping's own pauses fired; the option named at planning held a place and the
        option added at the review showed at once without removing a pick (S1, S2); the card
        showed the three fields (D8); the status said "Paused · waiting on you" at the
        shortlist review and "Complete" after the report (U3); an assessment started from the
        chat only after a confirming turn (U4); no screen text named a walk (U1); the report's
        first table row opened the baseline (U2).
20. [ ] In the live check, the number check raised no repair for a year, an age band or a
        clock time, and no page sentence was emptied by a repair of a baseline citation
        (D1, D2). The counts for D7, V1, F1 and D3 of A8 are recorded.
21. [ ] The judge replay is recorded, with every flipped verdict read; scoping stores its own
        envelope version; the test that the Evidence search judge request is byte-identical
        passes (D5, A5).
22. [ ] T1 and T2 pairs went to the owner as § T says, the decision is recorded, and only an
        accepted variant (T1a, T2a) is in the code, with its test (A6).

## Model, prompts and records

23. [ ] The GPT-6.2 Sol probe passed for structured output, streaming, the explicit cache
        body and tools (where a strong-tier step sends them) before M1 landed; every file the
        contract lists for M1 holds the new id or price; one Theory of change run and one
        Evidence search run completed on staging and were read for a fault of form (A9).
24. [ ] Every prompt edit is re-pinned (`make prompt-guard` passes) and its diff is recorded.
25. [ ] The ADR is written and accepted; ADR 0042 carries the amendment line for the strong tier.
26. [ ] Only the spec changes the owner accepted are in `docs/specs/`, each with a line in the
        bundle's `log.md`.
27. [ ] Logs added by L9 and F3 hold no query text, key, cookie or token value.
28. [ ] R1 is a rename only: no behaviour changed, and no import of the old module name is left.
