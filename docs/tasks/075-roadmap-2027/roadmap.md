# Policy Atlas technical roadmap, 2027

Status: draft for the owner, 2026-12-19. This is planning, not a contract. Each programme below
still goes through the task cycle (contract, rubric, plan) when it starts.

Evidence for every statement is in `research/`:

| Note | Topic |
|---|---|
| [00-current-state.md](research/00-current-state.md) | What Policy Atlas has today, with file references |
| [01-vfm-policy-builder.md](research/01-vfm-policy-builder.md) | The `policy_builder` value-for-money prototype |
| [02-stakeholder-atlas.md](research/02-stakeholder-atlas.md) | The `stakeholder_atlas` prototype |
| [03-vfm-external.md](research/03-vfm-external.md) | Cost-benefit practice (Green Book 2026, WSIPP, EEF, GiveWell), engines, editing models in React |
| [04-agent-mcp-external.md](research/04-agent-mcp-external.md) | MCP (Model Context Protocol) as of revision 2026-07-28, agent design, auth |
| [05-review-and-experts-external.md](research/05-review-and-experts-external.md) | Claim checking and expert finding |
| [06-collab-external.md](research/06-collab-external.md) | Iterative editing, collaboration, audit, "multi-player AI" |

Open questions for the owner are collected in [open-questions.md](open-questions.md).

---

## 1. Where we are

Policy Atlas has three capabilities: evidence search, options scoping and theory of change (ToC).
Each one is a **fixed pipeline** that produces one rich result. Around them:

- **Chat is read-only and limited to one task** (ADR 0029). It answers with citations. It cannot
  start runs, edit results or look across tasks.
- **Only the owner can write.** Colleagues can read and watch the live stream.
- **The ToC has the best editing pattern in the codebase.** Each row has a revision number, and an
  edit is refused if the revision is old. Each edit writes one event with the state before it, so
  Undo works. Policy Atlas can also *propose* edits (`toc_proposal`) that the user accepts or
  rejects. The evidence search report has none of this: no source removal, no partial re-run.
- **Runs execute in a thread pool inside the one API process.** There is no separate worker or
  job queue (except for full-text fetching).
- **Auth accepts only Cognito tokens from our own web app.** There are no API keys and no
  outside clients, and no MCP code exists.
- **No numbers for money anywhere.** The ToC stores effect sizes with confidence intervals per
  link (`toc_figure`), which is the closest thing to a model input. Options scoping has only a
  relative cost word (Cheaper · Middle · Costlier).
- **Author IDs are thrown away** when a paper is stored (names, institutions and countries only).

## 2. Where we are going

One sentence: **Policy Atlas becomes a shared workspace where people and AI agents work on the
same versioned results, through one set of operations, from our app or from the user's own AI
assistant.**

That is what "multi-player AI" means in practice. It rests on five ideas, and every capability
follows them:

1. **One operation layer, several front doors.** Each capability is a set of *operations* (start,
   get, refine, edit) on typed results. Our web pages, the in-app Policy Agent and the MCP server
   all call the same operations. Nothing is built twice.
2. **Every result is a durable object with an ID and a web address.** Chats and outside assistants
   *point at* results; the results live in Policy Atlas. So a user can start in Claude or ChatGPT
   and finish in Policy Atlas, or come back next week.
3. **People and agents are both actors.** Every change records who made it (a person, our agent,
   or an outside assistant on a person's behalf), when, and what it replaced. That one change log
   gives the audit trail, Undo, version history and, later, "what changed since you were here".
4. **Agents propose; people decide.** When an agent wants to change something a person owns or
   has edited, it makes a proposal (the ToC pattern, made general). A first run can apply its own
   output directly; later changes become proposals.
5. **Results know what they depend on.** A claim depends on its sources; a model step depends on
   its parameters and its ToC link. Removing a source marks only the things that depend on it as
   out of date ("stale"). The user then chooses what to re-run.

```
   People (web app)      Policy Agent (in-app chat)      Outside assistants (Claude, ChatGPT, Codex)
          \                        |                                 /  MCP
           \                       |                                /
            +----------------  Operation layer  ------------------+
            |  start · get · list · refine · edit · propose · accept |
            +--------------------------------------------------------+
               |            |             |             |           |
          Evidence     Options       Theory of      Value       Critical review,
          search       scoping       change         model       Expert map
               \____________ change log · proposals · staleness ____________/
                          Postgres · durable job queue · workers
```

## 3. How the capabilities connect

The capabilities form a chain, and each link in the chain is a stored reference, not a copy:

```
question ─► Evidence search ─► Options scoping ─► Theory of change ─► Value model ─► Package
                 │                    (option)        (per option)     (per option)   (several options)
                 ├─► Expert map (authors of the evidence found)
                 └─► Critical review (checks any text against the evidence)
```

- **Value model attaches to a ToC, which attaches to an option.** The ToC already describes the
  causal chain (inputs → outputs → outcomes → impact) and its assumptions. A value model is
  **a separate result derived from a pinned ToC revision**, which adds numbers: reach, take-up,
  effect size, persistence, deadweight, money value per outcome, costs. It is separate because a
  ToC edit must not silently change a value-for-money answer. When the ToC changes, the model is
  marked stale and Policy Atlas proposes the matching model change.
- The **missing bridge** is "design a ToC from an option" (ADR 0042 decision 8, not built). It
  belongs to the value-for-money programme, because without it the chain option → ToC → model
  breaks.
- **Critical review** reuses the evidence-search machinery for each claim, and it can also run on
  Policy Atlas's own reports.
- **Expert map** starts from the papers an evidence search already found, grouped by author.

## 4. The programmes

Priority order from the owner: value for money, then Policy Agent and MCP, then iterative editing;
critical review and expert mapping are smaller; collaboration is a bigger lift, later, but it
shapes the data model now.

### 4.0 Foundations (built inside the first programmes, not as a separate project)

A big "platform first" project would delay everything. Instead, each foundation is built as part
of the first programme that needs it:

| Foundation | What it is | Built with | Hard gate |
|---|---|---|---|
| F1 Operation layer | A registry of operations: name, input schema, cost class (free or spends budget), writes or not, handler. REST, agent and MCP call it. | Policy Agent and MCP (wrap existing starts and reads first) | Public interface |
| F2 General change log and proposals | The ToC's revision + event + Undo + proposal pattern, made general and used by every new result. Actor = person, agent or outside client, plus "on behalf of". | Value model (first result built on it), then evidence search editing | Schema |
| F3 Durable job queue | Runs move from the in-process thread pool to a Postgres-backed queue (`SELECT … FOR UPDATE SKIP LOCKED`) with a separate worker service. Needed once agents and outside assistants start many runs. | Before MCP opens to outside users | Dependency or scaffold, production config |
| F4 Chats as objects | A chat that is not tied to one task, stored one row per message (including tool calls), with links to the runs it started. Revises ADR 0029. | Policy Agent | Schema |
| F5 Stable IDs, dependency edges, staleness | Every claim, citation, source, ToC box and link, and model parameter has an ID that survives a re-run. Dependencies are stored rows, not worked out on screen. | Value model, then iterative editing | Schema |

### 4.1 Value for money (top priority)

**What it does.** From a ToC for an option, Policy Atlas drafts a simple model: how many people
the intervention reaches, how many take part, what changes for them (effect size from the
evidence), how long it lasts, how much of it would have happened anyway, what it is worth in
pounds, and what it costs. The user sees the model drawn as the ToC with numbers, can change any
number with a slider, and sees the result update at once: net present social value (benefits
minus costs, in today's money), benefit-cost ratio, a range, which numbers matter most, and the
"switching value" at which the policy stops paying back. Options can be compared side by side and
combined into packages.

**Design decisions (recommended).**

- **Template first, not free-form.** A fixed chain per model: reach × take-up × fidelity × effect
  × (1 − deadweight) × (1 − displacement) × persistence × value − costs. The LLM fills the numbers;
  it does not invent the structure. Templates make models comparable and recognisably Green Book.
  Free-form steps come later, for expert users.
- **One small formula language, two evaluators.** Formulas are text in a tiny safe grammar
  (numbers, names, + − × ÷, powers, min, max, log, exp, sqrt, clip). Python is the source of truth
  (stored results); TypeScript gives instant slider feedback. A shared set of "golden" test cases
  runs in both languages in CI, so they cannot drift. No new maths dependency is needed.
  `policy_builder` proved this works (its browser page matched Python on 1,868 of 1,868 checks).
- **Every number carries its provenance**: value, low, high, unit, price year, and either a
  verbatim quote that code checks against the stored source, or the label "assumed" with a reason.
  The research says LLM extraction of numbers is still the weakest step, so code checks, not
  trust.
- **Deterministic first, ranges second.** The central figure, the "in full → likely" waterfall
  (each delivery assumption costs something), the tornado chart and switching values are exact.
  A seeded simulation (triangular ranges) adds "chance that benefits exceed costs".
- **Green Book 2026, as versioned data.** HM Treasury cut the discount rate to 3.00% for years
  1–30 on 28 October 2026 and replaced the 1.5% health rate with a 2% uprating of health effects.
  The discount schedule is stored data with its source, never a constant in code.
- **A reference library of money values** (QALY, WELLBY, unit costs) is a main asset: curated,
  quote-checked and versioned. Check licences first (the GMCA unit cost database states no reuse
  licence).
- **Packages**: combine effects on a shared outcome multiplicatively (no double counting), allow
  an optional sourced interaction factor, and show the package next to the sum of its parts.
- **Canvas**: reuse the ToC canvas (React Flow, already in the frontend). Parameters show as chips
  on boxes and links.

**Phases.**

- *V1 (Q1).* A value model from one ToC: template, parameters prefilled from `toc_figure` and
  marked "assumed" where there is no figure, user edits with the F2 change log, Python engine,
  TypeScript mirror, results panel. Includes "design a ToC from an option".
- *V2 (Q2).* Compare options and build packages; a targeted extraction step for effect sizes and
  costs with code-checked quotes; the first money-value library.
- *V3 (Q3–Q4).* Price-year conversion, optimism bias on costs, who gains and distributional
  notes, export to a spreadsheet with live formulas, a backtest set of published UK impact
  assessments.

**Prototype:** [prototypes/vfm/](prototypes/vfm/) (engine, golden cases, browser explorer).

### 4.2 Policy Agent and MCP (second priority)

**What it does.** The Policy Agent is a chat at project level (it replaces the planned
"meta-analysis"). It can start any capability or a smaller step ("mini-task"), read results,
propose edits, and compare across tasks. Each chat is its own object and keeps the runs it
started, so the user can come back. The **same operations** are offered over MCP, so a user can
work from Claude, ChatGPT, Codex or Cursor; that work also appears in Policy Atlas as a chat named
after the assistant ("From Claude, 19 Dec").

**Design decisions (recommended).**

- **Coarse tools first.** About 8–12 tools: one `start_*` per capability, `get_run`, `list_runs`,
  `list_chats`, a few refine tools (`add_sources`, `remove_sources`, `rerun_step`), and `search` and
  `fetch` over the user's results (ChatGPT deep research needs these two). Mini-tasks are
  parameters on these tools, not dozens of separate tools.
- **Never block a tool call for minutes.** Hosts give up after 60–240 seconds, and so does our
  load balancer. A `start_*` tool returns a handle at once; the client polls `get_run`. The MCP
  Tasks extension can wrap this for hosts that support it (Claude web and Claude Code today).
- **Every result links back** to its Policy Atlas page.
- **Costs are visible and capped.** Tools that spend budget are labelled; the agent asks before
  it starts one; per-user quotas apply to MCP-started runs as they do today (3 concurrent runs,
  50 tasks a year).
- **Text from outside is data, never instructions.** Paper abstracts, pasted text and web pages
  reach the model as marked, untrusted data. A write that content triggers goes through a
  proposal.
- **A thin agent loop we own**, independent of the model provider, storing each message and tool
  call in Postgres. Long work uses the "deferred tool" pattern: the tool returns a handle, and the
  run's completion posts an event into the chat. Pydantic AI or the OpenAI Agents SDK fit; the
  Claude Agent SDK does not (it runs the Claude Code program and only works with Claude).
- **Auth: Cognito as the OAuth server for MCP clients.** Since November 2026 Cognito supports the
  two ways MCP hosts register (client ID metadata documents and dynamic client registration). This
  needs a live test and is an auth hard gate.
- **MCP Apps later.** Claude, ChatGPT and Cursor can show interactive views from an MCP server. A
  ToC canvas or value-model chart inside Claude is possible, but text and structured results come
  first.

**Phases.**

- *A1 (Q1–Q2).* F1 operation layer over the existing three capabilities; MCP server with read
  tools plus `start_*` and handles; internal pilot through Claude Code and Claude Desktop
  connectors; Cognito OAuth.
- *A2 (Q2).* In-app Policy Agent: project chats, tool loop, cost confirmations, proposals,
  deferred tools. ADR revising ADR 0029 and the product spec's "no free-form tool palette".
- *A3 (Q3).* Public beta of the MCP server; Tasks extension; MCP Apps views for ToC and value model;
  connector listing.

**Prototype:** [prototypes/agent_mcp/](prototypes/agent_mcp/) (one operation registry, MCP server,
scripted agent loop, proposals and audit trail).

### 4.3 Iterative editing (important; starts in Q1 with the value model)

**What it does.** After any run, a user can remove a source, add sources (by DOI, upload or
another search round), edit text, and re-run only what is affected. Changes from Policy Atlas
after the first run arrive as proposals.

**Design decisions (recommended).**

- Generalise the ToC pattern (F2): revision numbers, one event per edit with the state before it,
  Undo, proposals. Do not invent a second pattern.
- Store dependency edges (F5): source → claim → section. Removing a source marks only those
  claims and sections stale.
- Re-run *rounds*, not whole walks: "search again for X and add what you find" becomes a small
  walk that appends to the evidence base and proposes report changes.
- Human edits are never silently overwritten: each field records whether it was generated or
  edited by a person, and a re-run proposes rather than applies when a person has edited it.
- Named versions are pointers into the change log; restoring a version is a new forward change.

**Order:** value model (built on it from day one) → evidence search (remove/add sources, another
round, re-synthesise affected sections) → options scoping (already partly there).

### 4.4 Critical review (small; Q2)

**What it does.** Paste or upload a text. Policy Atlas finds the claims, checks each one against
the literature, and shows the text with claims highlighted and a side panel with the sources,
their quotes and study types.

**Design decisions (recommended).**

- Extract sentence-level claims with context (the Claimify approach: select, clarify, split), and
  show "ambiguous" and "not checkable" openly. The user picks which claims to check.
- Retrieval matters more than the verdict model, so reuse the existing OpenAlex and Overton search
  per claim. "We did not find enough evidence" is the honest default.
- For each source give a three-way stance (supports, contradicts, does not settle it) with a
  verbatim quote and the study type. Reuse the citation side panel and the ToC evidence visuals.
  Do not compute a GRADE-style certainty label automatically (even tools reach only moderate
  agreement with people).
- A pasted text needs a new upload kind (schema change). The quote matcher and grounding judge
  are reused.
- A natural MCP tool: "check the claims in this draft" from inside Claude or Word.
- Build a small policy-domain test set of claims first (the published test sets are mostly
  biomedical).

### 4.5 Expert map (small to medium; Q3, after a privacy review)

**What it does.** For a policy question, Policy Atlas lists people with real expertise, including
**overlooked** ones: people whose work is highly relevant and well cited by researchers but rarely
cited in policy documents.

**Design decisions (recommended).**

- Start from the literature, not the web: take the papers an evidence search found, group them by
  OpenAlex author, and rank by topic-specific work, field-normalised citation impact (FWCI, the
  citation count compared with similar papers) and recency. Single OpenAlex lookups are free.
- "Overlooked" is an explained contrast (high relevance, few Overton policy citations), with
  optional lenses: early career, less usual institutions, people who bridge communities. Label it
  as partly a gap in coverage.
- Never rank by raw h-index or total citations (both favour men and long careers). Show the works
  behind every suggestion. Flag "identity not confirmed" when there is no ORCID.
- **Small early step (Q1): keep OpenAlex author IDs and ORCIDs at acquire.** It costs little and
  data accumulates from then on.
- Reuse from `stakeholder_atlas`: the stakeholder data shape, the category vocabulary, the
  "ranking with user edits kept" pattern and the verbatim-quote check. Do not reuse its storage,
  auth or jobs (it has cross-project data leaks and weak permission checks).
- **Privacy before launch**: a legitimate interests assessment, an Article 14 notice (telling
  researchers how their public data is used), a correction and opt-out route, and probably a DPIA
  (data protection impact assessment). Compute lists per run; do not store standing scores of
  people.

### 4.6 Collaboration (bigger lift; Q3–Q4, but decisions now)

**What it does.** Colleagues edit, highlight and comment on results; the agent can act on a
comment ("re-check this claim"); everyone sees who changed what.

**Phases (recommended).**

- *B1 (Q3).* Collaborators with roles (viewer, commenter, editor); comments and highlights
  anchored to stable IDs, with a quote selector inside text (the W3C Web Annotation shape);
  threads, resolve, mentions with email notifications (SES is already set up). This needs a change
  to the access rules, which today let only the owner write.
- *B2 (Q4).* The agent acts on comments (as proposals); presence and live updates through the
  existing server-sent events stream; "what changed since you were here".
- *B3 (only if users need it).* Live co-typing in free-text fields with Yjs (a conflict-free
  replicated data type, CRDT, library). Claims and citations stay as database rows. Until then,
  revision checks on save are enough.

**Decisions to make now** so collaboration is not a rewrite later: stable IDs (F5), the actor model
with "on behalf of" (F2), the change log written in the same database transaction as the change
(F2), a revision number on every editable object (F2), proposals (F2), and text stored as
structured blocks a CRDT editor could adopt later.

## 5. Sequence

```
           Q1 (Jan–Mar)              Q2 (Apr–Jun)              Q3 (Jul–Sep)             Q4 (Oct–Dec)
Value      V1 model from a ToC  ──►  V2 compare, packages, ──► V3 price years, export, backtests ───►
for money  + ToC from an option      extraction, value library
Agent/MCP  A1 operation layer,  ──►  A2 in-app Policy      ──► A3 MCP public beta,
           MCP pilot, OAuth          Agent (chats)              Tasks, MCP Apps
Editing    F2/F5 on value model ──►  Evidence search: remove/add sources, rounds, staleness ───────►
Review                               Critical review v1
Experts    keep author IDs          privacy review         ──► Expert map v1
Collab                                                         B1 comments, roles   ──► B2 agent on
                                                                                         comments, presence
Platform   F3 durable job queue (before MCP opens to outside users)
```

**Why this order.**

- Value for money goes first because it is the top priority and because it is new: a new result
  type can be built on the general change log (F2) and stable IDs (F5) from day one, with no
  migration of old data. It becomes the reference implementation for the pattern.
- The operation layer (F1) starts in Q1 by wrapping what exists, so the MCP pilot can run early
  with real users of Claude Code and Claude Desktop inside Nesta. That gives feedback on the tool
  surface before we build the in-app agent.
- The in-app Policy Agent comes in Q2, after the operation layer and the chat model exist. It is
  the largest change in direction (it reverses ADR 0029), so it needs an ADR and spec flow-back.
- Critical review is quick once the operation layer exists: it reuses search, quotes, grounding
  and the side panel.
- Expert map waits for a privacy review, but the cheap data step (keeping author IDs) starts in Q1.
- Collaboration comes last, but the Q1 data decisions make it additive.

## 6. Technical challenges and how to handle them

| # | Challenge | Why it is hard | How to handle it |
|---|---|---|---|
| 1 | Runs execute inside the one API process | Agents and outside assistants start more, longer and parallel runs; a restart kills them | F3: Postgres-backed job queue (`SKIP LOCKED`) and a separate worker service. No new broker. |
| 2 | Auth for outside clients | Today only our own web app's Cognito tokens work; MCP needs OAuth with client registration | Cognito as the authorization server (CIMD and DCR, November 2026). Live-test the metadata first; keep a fallback (a small separate auth server). Separate scopes for "read" and "spends budget". |
| 3 | Cost control | Each outside call spends our model and search budget | Cost class on every operation; confirmation before a budget-spending run; existing per-user caps; a `get_usage` tool. |
| 4 | Prompt injection through tool results | Abstracts, web pages and pasted text can carry instructions | Mark third-party text as data; writes go through proposals; no tool chains that move data out without the user. |
| 5 | LLM numbers are unreliable | Published evaluations show numeric extraction is the weak step | Code checks quotes, units and price year; "assumed" labels; reproduce a published figure where one exists; golden cases. |
| 6 | Python and TypeScript engines drift | Two evaluators of the same model | One tiny grammar; shared golden cases in CI; Python is the stored truth. |
| 7 | A model drifts from its ToC | People edit the ToC after the model is built | The model pins a ToC revision; a ToC change marks it stale and creates a proposal. |
| 8 | Knowing what a change makes out of date | Today dependencies are worked out on screen, not stored | F5: stored dependency edges; staleness as its own state. |
| 9 | Adding capabilities is a migration each time | `task.capability` has a CHECK constraint with three values | Accept one migration per capability (simple, clear) or validate against the registry instead (ADR). |
| 10 | Chat history is stored as question/answer pairs | An agent needs tool calls, regenerate and branching | F4: one row per message; migrate the old pairs. |
| 11 | Project data goes to outside assistants | The user chooses the assistant, but it is still egress of their data | Privacy notice and DPIA addendum update; MCP returns only data the user can read; org-level switch to turn MCP off. |
| 12 | Profiling researchers | UK GDPR: legitimate interest and transparency duties | Privacy review before launch; compute per run; no standing scores; correction route. |
| 13 | Evaluation of new capabilities | No test sets exist for value models, claims or experts | Build each test set at the start of its programme: published UK appraisals (value), policy-domain claims (review), a hand-labelled expert list (experts). Langfuse for traces. |
| 14 | Hash-pinned prompts | Every new prompt is deliberate slice work | Keep it: it is a feature. Budget time for it in each contract. |
| 15 | A small team moving fast | Six programmes in one year | Build foundations inside programmes; reuse the ToC patterns; delegate builds to agents; keep MCP tool count small. |

## 7. Spec and ADR flow-back needed

These current specs or decisions conflict with the roadmap. Each needs an owner ruling, then a
spec change and, where consequential, an ADR:

- `docs/specs/product.md` lists "a general-purpose agent platform / free-form tool palette" as out
  of scope. The Policy Agent changes that.
- ADR 0029: chat is read-only and limited to one task. The Policy Agent reverses both.
- `docs/specs/capabilities/options-scoping/capability.md`: value-for-money analysis is out of
  scope for v1. The value model adds it as its own capability.
- `docs/specs/vocabulary.md`: "Meta-analysis" becomes "Policy Agent"; "chat" becomes a first-class
  object; new words "value model", "proposal", "stale".
- `docs/specs/system/data-model.md`: generalise revisions, proposals and actors beyond the ToC.
- Access rules (`api/routers/access.py`): write is owner only. Collaboration needs roles.
