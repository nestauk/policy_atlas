# Open questions for the owner

Collected from the research notes and the roadmap. Each question has my recommendation, so a
short "yes" or "no" is enough. The source note is in brackets.

## Cross-cutting

1. **The direction itself.** Do you agree with "one operation layer, several front doors" (web
   app, in-app Policy Agent, MCP) as the organising idea for 2027? *Recommendation: yes.*
   (roadmap §2)
2. **Foundations inside programmes.** Build the foundations (change log, stable IDs, job queue,
   chats) as part of the first programme that needs them, not as a separate platform project
   first? *Recommendation: yes.* (roadmap §4.0)
3. **Spec flow-back.** May I draft the spec and ADR changes in roadmap §7 (product scope, ADR 0029,
   options-scoping VfM scope, vocabulary)? *Recommendation: yes, one ADR per programme as it
   starts.*
4. **Durable job queue.** Move runs out of the API process into a Postgres-backed queue and a
   separate worker service before MCP opens to outside users? It touches production config and
   the scaffold. *Recommendation: yes, in Q1–Q2.* (00 §8 item 5)
5. **New capability = migration.** Keep the CHECK constraint on `task.capability` (one migration
   per capability), or validate against the registry in code? *Recommendation: keep the
   constraint; it is simple and explicit.* (00 §8 item 2)
6. **Proposals by default.** After a result's first run, should every agent change be a proposal
   that a person accepts, even for small things? *Recommendation: yes for content a person has
   edited; direct apply for untouched machine output.* (06 §7)

## Value for money

7. **Unit of analysis.** A value model is a separate result derived from a pinned ToC revision
   (not numbers written onto the ToC itself). Agreed? *Recommendation: yes.* (01 §12 Q1, roadmap §3)
8. **Name.** "Value model" for the result, "Value for money" for the capability?
9. **Template or free-form.** Start with one fixed template chain (reach × take-up × effect ×
   additionality × persistence × value − cost) that the LLM fills, with free-form steps later?
   *Recommendation: yes.* (01 Q6, 03 §7 item 3)
10. **How deep into the Green Book in V1?** Recommendation: discounting (2026 schedule), NPSV, BCR,
    who gains, transfers, deadweight and displacement as explicit fields, switching values. Later:
    price-year conversion, optimism bias on costs, distributional weights, WELLBY. (01 Q4)
11. **Money-value library.** Build a curated, quote-checked library of money values (QALY, WELLBY,
    unit costs)? Who curates it? GMCA's unit cost database has no stated reuse licence: should
    we ask GMCA? (01 Q3, 03 §7 item 7)
12. **Reproduce a published figure.** Require a model to reproduce a published appraisal when one
    exists? *Recommendation: show it when available, do not require it.* (01 Q10)
13. **Backtest set.** Which published UK impact assessments or evaluations should form the test
    set? Nesta's Blueprint models are one candidate. (01 Q11)
14. **Engine.** Python as the source of truth plus a TypeScript mirror for sliders, checked by
    shared golden cases, with no new maths library. Agreed? *Recommendation: yes.* (03 §3)
15. **Discount rate.** The research found HM Treasury cut the rate to 3.00% (years 1–30) on
    28 October 2026 and dropped the 1.5% health rate. Please confirm this matches your
    understanding; it is newer than my own knowledge. (03 §1)
16. **"Design a ToC from an option."** Build this bridge as part of value-for-money V1?
    *Recommendation: yes.* (00 §3.3)
17. **Spreadsheet export.** Practitioners audit models in Excel. Is an export with live formulas
    a V2 or a V3 need?

## Policy Agent and MCP

18. **Name and place.** "Policy Agent" replaces "meta-analysis"; it lives at project level; each
    chat is its own object listing the runs it started. Agreed?
19. **What the agent may do without asking.** Read: always. Start a run that spends budget: ask
    first. Edit a person's content: proposal only. Agreed?
20. **Auth.** Use Cognito as the OAuth server for MCP clients (an auth hard gate)? It needs a live
    test of the metadata first. *Recommendation: yes, test in Q1.* (04 §4)
21. **Who pays for MCP-started runs?** They spend our model and search budget. Same per-user caps
    as the web app (3 concurrent, 50 tasks a year), or a separate MCP quota?
22. **Which hosts to support first?** *Recommendation: Claude Code and Claude Desktop for the
    internal pilot (they support the Tasks extension), then claude.ai, ChatGPT, Codex, Cursor.*
23. **Agent framework.** A thin loop we own, perhaps with Pydantic AI, independent of the model
    provider? *Recommendation: yes; avoid the Claude Agent SDK for the product, as it is Claude-only
    and runs a separate program.* (04 §5)
24. **Data egress.** Results returned over MCP go to an assistant the user chose. Does this need a
    privacy notice and DPIA (data protection impact assessment) update, and an organisation-level
    switch to turn MCP off? *Recommendation: yes to both.* (00 §8 item 14)
25. **MCP Apps.** Is showing a ToC canvas or value-model chart inside Claude or ChatGPT worth doing
    in 2027, or is a link back to Policy Atlas enough? *Recommendation: links first, one app view
    in Q3.*
26a. **Accepting proposals from outside.** The prototype lets only a person accept a proposal, never
    an agent. Should outside assistants see the `accept_proposal` tool at all (the person would
    accept through Claude), or only in the Policy Atlas web app? *Recommendation: web app only in
    the pilot; it keeps the tool list short and the decision visible.* (prototypes/agent_mcp)

## Iterative editing

26. **First target.** After the value model, is the evidence search report (remove or add sources,
    another search round, re-write only the affected sections) the right next target?
    *Recommendation: yes.*
27. **Versions.** Do users need named versions ("v2 for the minister") in 2027, or is History with
    Undo enough?

## Critical review

28. **Input.** Paste text and upload PDF or Word in V1? It needs a new upload kind (schema change).
29. **Verdict wording.** Three-way stance per source ("supports", "contradicts", "does not settle
    it") with no automatic certainty grade. Agreed? (05 Part A)
30. **Self-review.** Should critical review also run on Policy Atlas's own reports?

## Expert map

31. **"Competent" and "overlooked".** Recommendation: competent = topic-matched works + FWCI +
    recency; overlooked = high relevance with few Overton policy citations, with optional lenses
    (early career, less usual institutions, bridging). These are value judgements: who signs them
    off? (02 Q1–Q2, 05 Part B)
32. **Starting point.** Start from the authors of the papers an evidence search found (cheap, already
    scoped), not from a separate topic search? *Recommendation: yes.* (02 Q3)
33. **Keep author IDs now.** Store OpenAlex author IDs and ORCIDs at acquire from Q1 (a small
    schema change on shared stored metadata)? *Recommendation: yes.* (00 §8 item 13)
34. **Privacy review.** Who runs the legitimate interests assessment, Article 14 notice and DPIA
    with the Data Protection Officer, and when? (02 §9, 05 Part B5)
35. **Non-research sectors.** Government, civil society and funders: keep web search for them, use
    Overton author data, or leave them out of V1? (02 Q5)
36. **Network view.** Is a co-authorship or policy-citation network view wanted? It means a graph
    library and a design annex. (02 Q7)
37. **Semantic Scholar.** Add it as a second author source (needs a key)? (02 Q9)

## Collaboration

38. **Roles.** Viewer, commenter, editor per task or project. Is that enough, or do you need an
    "approver" role for sign-off?
39. **Live co-typing.** Defer real-time co-editing (CRDT) until users ask for it? *Recommendation:
    yes.* (06 §7)
40. **One driver.** The architecture reference says one person "drives" (starts runs) at a time
    and others comment. Keep that rule once editors exist? *Recommendation: keep it for runs, not
    for edits.*

## From the Labs prototypes

41. **Agents starting work.** In Labs, the Policy Agent and MCP clients can start a run (a review,
    an expert map, a value-model draft) without a person accepting it first. Only changes to
    existing results become proposals. Starts are capped at 3 running per person, and only the
    task owner can start them. The Codex review flagged this as a gap. Keep it, or make every
    start an agent asks for wait for a click? *Recommendation: keep it in Labs. For the pilot,
    show a cost estimate and ask for a click when a start would cost more than a set amount.*
42. ~~**Another round over edited sources.**~~ Settled 2026-12-21: the owner removed the source
    editing prototype; iterative editing will be built another way.
43. **Agent chats outside a task.** The Policy Agent box on New is a free chat: it can read all
    of the person's tasks, propose changes on any of them and suggest a new task, which the
    person starts with a click. Its chats belong to the person alone and are not shareable.
    Should a chat later become shareable, or move into the task it ends up starting?
    *Recommendation: keep chats private in Labs; once a suggested task starts, link the chat
    from that task's History.*
