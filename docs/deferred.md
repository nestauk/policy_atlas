# Deferred work

This file lists work that Policy Atlas put off on purpose. It is ordered by part of the system:
read the section for the part you are about to change. Each entry says what is not built (or what
the limit is), why, and the condition that would make someone build it. Remove an entry when its
work is built.

The first release has live runtime egress: the product calls model providers, search services and
document hosts ([environment.md](agentic-ops/environment.md) § Network policy). "Zero runtime
egress" in a task document is a build-stage rule (a slice that adds egress needs approval), not a
statement of product scope.

Inside a section, entries sit under up to three sub-headings: decisions put off, limits in the
code, and work to do. A work item starts with **Now** (small and safe, for a cleanup chore) or
**Planned** (it belongs to the named planned work). Items proposed for removal and measured facts
sit in the last two sections. A code path with no top folder is under `backend/src/policy_atlas/`.

## Contents

- [Product and future capabilities](#product-and-future-capabilities): Capabilities not built yet, the workspace cluster, sharing and export, the report's shape.
- [Evidence search: search and acquisition](#evidence-search-search-and-acquisition): Search backends, queries, filters, the pool and the coverage record (`evidence_search/sourcing/`).
- [Evidence search: full-text ingest and embedding](#evidence-search-full-text-ingest-and-embedding): Fetch, parse, chunk and embed; the queued ingest function (`evidence_search/sourcing/`, `core/embeddings.py`).
- [Evidence search: screening, classification and appraisal](#evidence-search-screening-classification-and-appraisal): Screen, classify, appraise and the source/evidence policy (`evidence_search/assess/`).
- [Evidence search: selection](#evidence-search-selection): The select component and ranking (`evidence_search/corpus/select.py`, `ranking.py`).
- [Evidence search: extraction](#evidence-search-extraction): Finding schemas, extraction and the vetter (`evidence_search/extract/`).
- [Evidence search: grouping and themes](#evidence-search-grouping-and-themes): Characterise, group and the clustering engine (`evidence_search/group/`, `evidence_search/corpus/`, `core/clustering_engine.py`).
- [Evidence search: synthesis and retrieval](#evidence-search-synthesis-and-retrieval): The writer, the grounding judge, repair, summaries and chunk retrieval (`evidence_search/synthesis/`).
- [Options scoping](#options-scoping): Baseline, longlist, option profile, constrain, themes and shortlist (`options_scoping/`).
- [Theory of change](#theory-of-change): The theory of change task kind (`theory_of_change/`).
- [Task Agent, plans and steering](#task-agent-plans-and-steering): Planning turns, the plan, steer points, the router and the agent watch (`runtime/task_agent*.py`, `runtime/steering*.py`).
- [Chat](#chat): Chat conversations and turns (`runtime/chat_*.py`, `api/chat_*.py`).
- [Runner, harness and walks](#runner-harness-and-walks): The capability runner, the harness, events and walks (`runtime/runner.py`, `runtime/harness.py`, `core/events.py`).
- [Model routes and model calls](#model-routes-and-model-calls): The route file, providers, keys, caching and call wrappers (`model_routes.toml`, `core/model_routes.py`, `core/tracing.py`).
- [Data model](#data-model): Tables, keys, migrations and stored history (`core/schema.py`, `backend/alembic/`).
- [API (application programming interface)](#api-application-programming-interface): Routes, read models, live streams and locks (`api/`).
- [Frontend](#frontend): Views and shared components (`frontend/src/`).
- [Accounts, organisations and administration](#accounts-organisations-and-administration): Cognito, organisations, quotas, the admin read, the ops CLI and the ops service with its pages (`api/auth.py`, `ops/`, `api/routers/ops.py`, `frontend/src/ops/`).
- [Infrastructure and deployment](#infrastructure-and-deployment): AWS stacks, the firewall, deploys, alarms, analytics and operations (`infra/`, `scripts/deploy.sh`, `infra/DEPLOYMENT.md`).
- [Observability (Langfuse)](#observability-langfuse): Traces, scores, costs and trace access (`core/tracing.py`, `core/usage.py`, `scripts/` cost tools).
- [Evaluations](#evaluations): Eval datasets, scripts and measures (`scripts/evals/`).
- [Test suite](#test-suite): Backend and frontend tests (`backend/tests/`, `frontend/src/**/*.test.*`).
- [Agent harness and repository tooling](#agent-harness-and-repository-tooling): Prompt pins, scripts and type checks (`scripts/`, `.claude/`).
- [Proposed for removal](#proposed-for-removal): work items to drop unless the owner keeps them.
- [Measured facts (to move to the knowledge bundle)](#measured-facts-to-move-to-the-knowledge-bundle): figures kept so they are not lost.

## Product and future capabilities

### Decisions put off

- Capabilities not built: Impact, Transferability, Value for Money, Risk, Scrutinise (red team) and
  map stakeholders. Each needs its own capability contract. See
  [evidence-search/capability.md](specs/capabilities/evidence-search/capability.md) (the ⏸ consumers
  of the findings layer). Condition: the owner picks the next capability.
- An orientation (domain primer) capability for people new to a policy area: see
  [options-scoping/capability.md](specs/capabilities/options-scoping/capability.md) (ruling 24).
  Condition: the owner picks the next capability.
- Question shapes with no home yet: stakeholder views and public opinion, and statistics or fact
  finding. Evidence search must still give a useful answer to these, but its prompts and evals are
  not tuned for them. Condition: a stakeholder or baseline-analysis capability is chosen.
- The report's shape stays intent-led. Recommendations, stakeholder views, impact framing and cost
  comparisons belong to future capabilities (options assessment, stakeholders, impact, value for
  money), not to the Evidence search report. `section_role` is the extension point. Condition: one
  of those capability contracts is drafted.
- Companion documents for Transferability: 76% of process evaluations are published apart from their
  trial results, a median of 15.5 months later. The capability's search should look for them.
  Condition: the Transferability contract is drafted.
- The workspace cluster is not built: an artefact gallery, a capability picker, several artefacts
  per task, "Cited in" per artefact, run-scoped decision views, and plan, run and artefact moved
  under the task. Open design inputs: reuse of classify labels across questions in one task,
  appraisal reuse keyed on `rubric_version`, and screening cost that grows with each question (the
  screen re-runs over the whole pool). Condition: the workspace-cluster contract is drafted.
- Sharing and export beyond the public task link (ADR 0035): project-level public sharing, a public
  gallery, export formats other than the print style sheet, deep links pinned to a version, and
  summary export. Condition: none recorded.
- Cross-artefact tracing, body-level coherence checks, chart view-types and the editing user
  interface: see [data-model.md](specs/system/data-model.md) (the ⏸ items). Condition: as the spec
  says.
- Summaries as a retrieval-routing signal and support-direction relations (supports, caveats,
  contradicts): see [provenance-grounding.md](specs/system/provenance-grounding.md). Condition: as
  the spec says.
- No artefact-level confidence badge and no aggregate confidence score across sources. The report
  uses descriptive metadata and finding-strength words instead. Condition: none recorded.
- Curated collections (`Library`), departmental-repository ingest (`Connected`), document versioning
  beyond the `supersedes` link, cross-task finding reuse and per-item sensitivity labels: see
  [data-model.md](specs/system/data-model.md). Condition: as the spec says.
- Formal sign-off (clearance) workflow and full role-based access control: see
  [product.md](specs/product.md) § In / out of scope. Condition: as the spec says.
- In-app feedback, an email for the three-week follow-up: the question "Did you use this in your
  work?" is asked only in the app (`api/follow_up.py`: no scheduler, a follow-up is due when a read
  says so), so it reaches only owners who come back between 21 and 60 days. Condition: the response
  rate (`follow_up_shown` against the eligible outputs) shows that too few owners come back.
- In-app feedback, a use-intent question on the Options scoping longlist: the question is asked on
  an Evidence search report, a theory of change and an Options scoping comparison report only.
  Condition: the owner wants a use signal before the assessment.
- In-app feedback, a rating row on search queries, themes and a source's appraisal: the action row
  (`views/feedback/OutputRating.tsx`, `RATING_RULES` in `api/routers/feedback.py`) is on a claim, a
  chat answer, a report section, a finding, a theory-of-change link, an assessment and a source's pane (one rating of the whole
  pane) only.
  Condition: the owner wants a rating of one of these three outputs.
- In-app feedback, a rating row on a Task Agent answer: the Task Agent stores no trace id with its
  answer, so its rating would join to no trace. Condition: the Task Agent stores its trace id.
- In-app feedback, a copy score in Langfuse: Copy sends the PostHog event `output_copied` only.
  Condition: a copy is wanted as a quality signal beside the ratings on a trace.
- In-app feedback, PostHog clipboard capture (`capture_copied_text`): it sends the copied text, and
  no setting removes the text. Parked by Rosie on 2026-12-09. Condition: the owner approves it and
  the privacy notice covers it.
- In-app feedback, correction scores without a stored trace: a suggested edit from the review or
  from chat, and a baseline measure that the analysts step changed after the ledger step
  (`api/correction_scores.py`, `PROPOSAL_STEPS` and the `ponytail:` comment in
  `_baseline_measure`). Condition: these steps store which run wrote the row.

## Evidence search: search and acquisition

### Decisions put off

- Document identity (issue #75): one document from two backends, or in two versions, is two
  snapshots and counts twice in coverage, selection and counts (one Cochrane review was five
  snapshots; 6 to 27 duplicate titles per run have no digital object identifier, DOI). The first
  rule is DOI-only. Open: dedupe at acquire or at ingest, and before or after the chunk index.
  Options scoping groups by DOI where it counts. Condition: its own Evidence search slice after the
  options scoping build (owner ruling).
- A third search backend: a Semantic Scholar snippet search or Consensus. The snippet arm leans to
  open-access papers, gives about 550 unique papers per 1,000 snippets and needs a DOI lookup. Price
  Consensus per request sized to the cap. Condition: a decision on the recall baselines (see the
  measured facts).
- Search stays inside `evidence_search/sourcing/` and is not a shared tool layer. Condition: a
  web-search capability or a new data source lands (the theory of change web search is the first
  candidate).
- Filter vocabularies not built: OpenAlex topic, keyword, venue and funder name-to-id lookup; an
  Overton `source_region` code table; a COFOG (Classification of the Functions of Government) table;
  Overton open topics and document types; the country groups "Very high human development", APAC
  (Asia-Pacific) and "all but UK"; OpenAlex `is_global_south`. Condition: a user asks for a filter
  the vocabulary lacks.
- No citation floor: recall comes first. If a floor is wanted, make it a steerable directive, never
  a silent filter in the transport. Condition: a user asks for a citation floor.
- Author-country geography is not offered: `_geography` reads the publisher's country only. The
  stored authorships keep author countries, so a separate, labelled dimension needs no migration.
  Condition: users ask where the authors are based.
- A calibrated recall estimate on the coverage record ("about N% of relevant documents found") and
  compression of abstracts before the screen. Condition: a recall estimate method holds on the
  search ground truth; compression only if screen tokens set the wall time.
- Similarity damping of the policy ranking, `(specificity + 0.5) × (similarity + 0.2)`, agreed in
  principle. It costs about 5 embedding calls, and a document with no excerpt scores on its title
  alone (fix untested). Condition: a measured policy-recall gain with that fix.
- The reformulation pass for the Broadest scope gave +3.9 points of recall at the ceiling. The
  prompt builders and wires stay in the tree, tested and unreachable; the orchestration is at the
  tag `search-round-loop-last` ([ADR 0038](adr/0038-single-pass-search-and-adaptive-screen.md)).
  Build it as one more pass after the screen. Condition: Broadest recall must go up.
- `source_country` is not a plan option. The directive `source_country_post_filter` exists; exposing
  it is a plan-vocabulary change. Condition: users ask for a source-country filter.
- Option searches send three query forms. The review and trial forms nearly always return nothing,
  and Overton gets the whole design paragraph as its query. A fallback ladder would cut calls.
  Condition: a review of search cost.
- The option-search loop and allocation by corpus size need a stop condition in the search loop.
  Condition: none recorded.
- An open-web search backend (untrusted trust class) behind the same `search` verb, with mandatory
  injection screening, ingested as frozen chunks: see
  [execution-orchestration.md](specs/system/execution-orchestration.md). Condition: as the spec
  says.
- Saturation-based stopping (a `saturated` stop value): see
  [evidence-search/provenance.md](specs/capabilities/evidence-search/provenance.md). Condition: as
  the spec says.
- Injection screening of third-party text (titles, abstracts, full text, Overton's model-written
  descriptions). The posture: third-party text is data, and `llm_description` text is stored
  visibly. Not built: a distinct flag on claims that rest on `llm_description` text, and a decision
  on enforcement now that the screen, classify and synthesis models read this text. Condition: due
  now; the model readers it waited for have shipped.

### Limits in the code

- `evidence_search/sourcing/acquire.py`: `acquire_sources`: a backend counts as failed only when
  every call fails. One failed call beside good ones leaves `completed` and `adequate`, visible only
  on its `search.executed` row. Fix: a partial status in the coverage vocabulary. Condition: the
  coverage vocabulary changes next.
- `evidence_search/sourcing/search_loop.py`: Landmarks fetched by id are checked against
  `source_country_post_filter` only, so a dated or publisher-typed plan can admit a landmark outside
  its range. Fix: apply the plan's Overton filters locally. Condition: none recorded.
- `search_live.py`: Overton has `has_snowball=False`. The edges if it opens: `plain_dois_cited`,
  `generate_id_set.php`, `open_cited_institution_authors`. Condition: none recorded.
- `evidence_search/sourcing/acquire.py`: `source_tag` rows accrete on re-runs and are never merged;
  `_provider_tags` dispatches by backend name and gives no tags for an unknown name (`_MAPPERS` is a
  separate structure). Condition: a third backend, or tag fragmentation blocks a feature such as tag
  boosts.
- `evidence_search/sourcing/acquire.py`: Acquire dedup preloads the task's records in memory, so two
  acquire runs in one task at the same time can insert one document twice. This was seen: two
  option walks that ran together each stored the same works as separate document rows, each with
  its own first read. A database guard is a schema change. Condition: concurrent acquire runs in
  one task become routine.
- `evidence_search/sourcing/search_live.py`: Each process has one pacer for each search provider
  (`shared_pacer`), and its gap between requests is the provider's gap times the live processes.
  A 429 (too many requests) pause is kept by that process's pacer only, so the other processes
  keep sending until they get their own 429. Condition: provider throttling is seen with more than
  one worker; then a pause shared through the database.
- `evidence_search/sourcing/search_live.py`: Overton's counts for each call (`last_pages`,
  `last_post_filter_excluded`) are state kept for each thread on the backend object. `search()`
  should return them with its records, which is a change to the search backend interface.
  Condition: the next change to that interface.
- `runtime/scoping_plan.py`: `ScopeConstraints` has no language filter. Scoping stores a language
  restriction and shows "not yet applied at retrieval". Condition: none recorded.
- `evidence_search/sourcing/acquire.py`: Non-English documents: title selection prefers English;
  nothing else handles other languages. Condition: none recorded.
- `fetch_live.py` and `search_live.py` duplicate the retryable-status set and the backoff shape.
  Condition: a third live HTTP (hypertext transfer protocol) client.
- `evidence_search/sourcing/acquire.py`: Overton snapshots acquired before author names were kept
  show the publishing body as a corporate author. Backfill means re-acquisition. Condition: readers
  ask for named authors on old policy documents.

### Work to do

- **Now** Overton's `published_on` becomes the document year, but for grey literature it is often
  Overton's indexing date. Fix in the Overton adapter: prefer the document's own date, and show no
  year rather than a wrong one. Condition: the next cleanup chore.
- **Now** Overton placeholder titles ("[THIS TITLE IS BROKEN AND HAS BEEN REMOVED]" on 114
  snapshots, also "Untitled" and file names) reach screening and option cards. Drop or flag them in
  the mapper. Condition: the next cleanup chore.

## Evidence search: full-text ingest and embedding

### Decisions put off

- Layout-model parsing (docling) for heading-light PDFs (portable document format files) that
  collapse into 2 or 3 huge chunks: see [ADR
  0004](adr/0004-parse-profile-per-snapshot-pymupdf4llm.md). Docling on a CPU (central processing
  unit) takes about 5 to 20 minutes per 100 documents, so GPU (graphics processing unit) sizing is
  part of it; the pymupdf-layout tier is licence-blocked (PolyForm Noncommercial). Condition:
  parse-quality evals.
- Depth and time-budget gradation: the agent would compile a user's time or quality preference into
  per-component budgets (search, screen, parser tier, fetch volume, select budget, synthesis caps).
  `parse_profile` per snapshot is the hook for the parser choice. Today depth is a fixed table.
  Condition: users ask to trade time for quality.
- Embedding-unit research: contextual retrieval, late chunking, exact token budgets, semantic
  re-chunking of oversized sections. `embedding_unit_policy_v1` is versioned, so each lands as a new
  policy. Condition: retrieval evals in synthesis refinement.
- `lxml` and `trafilatura` read untrusted HTML (hypertext markup language) and have version floors
  but no ceilings. A major upgrade on a lock regeneration changes behaviour on hostile input
  silently. Condition: a dependency decision (dependency changes need approval).
- A richer content peek for poor-metadata grey literature: see
  [evidence-search/components.md](specs/capabilities/evidence-search/components.md) (tiered content
  peek). Condition: windowed full-text screening proves too weak.

### Limits in the code

- `evidence_search/sourcing/ingest_full_text.py`: No second parser for PDFs that fail or have no
  text layer (OCR, optical character recognition; Textract; Bedrock Data Automation). The signals
  exist: `parse_failed` counts by reason and thin-text guard hits. Condition: a measured share of
  failures that a second parser could recover.
- `evidence_search/sourcing/ingest_full_text.py`: Parse profile v2 is the markup rule only. The
  header, page-number and footnote rules recovered 5 of 941 quotes together and nothing alone.
  Condition: a quote-failure measurement blames page furniture.
- `ingest_full_text.py`: when landing-page HTML parses above the thin threshold and a
  `citation_pdf_url` exists, the cascade keeps the HTML, so a verbose landing page ingests as
  boilerplate. Condition: content-quality evals show boilerplate ingest.
- `evidence_search/sourcing/acquire.py`: Overton records with several PDFs: ingest reads the primary
  `pdf_url` only (`grouped_pdf_ids_in_result` is kept). Condition: none recorded.
- `fetch_live.py`: The fetcher asks hosts for gzip or deflate only and refuses an answer in any
  other format or in stacked layers, but the HTTP library still expands each network chunk of a
  gzip answer before the 25 MB check. gzip expands at most about 1,000 times, so one 64 KB chunk
  can become about 66 MB in memory. Condition: a later security slice; then the fetcher
  reads raw bytes and expands them itself with an output limit.
- `evidence_search/sourcing/ingest_full_text.py`: a failed fetch counts as lasting (not queued
  again on a rerun) only for "no such file" and "no address" (`LASTING_FETCH_FAILURE_REASONS`).
  A second rule, "a host refused every address of the document", is not built: the reason for
  each address is not stored, and storing it needs a column. A row stored as "no such file"
  before open copies (other addresses of a work that OpenAlex lists) were collected is never
  tried again. The count of documents fetched from an open copy is a floor, because a PDF found
  from an open copy's landing page is recorded under the route `pdf`. Condition: failed fetches
  with an untried open copy show in the staging counts.
- `evidence_search/sourcing/ingest_full_text.py` (`_empty_html_reason`): any HTML page with no
  readable text that holds a script tag or a stub marker is labelled as refused by the host
  (`blocked_by_host`, then `paywall` when the record is not open access), not only one
  publisher's stub page. The label feeds counts only; such a row is still tried again.
  Condition: the refusal counts are used to decide something.
- `fetch_live.py`: `getaddrinfo` runs outside the 30-second request timeout. Condition: telemetry
  shows DNS (domain name system) resolver stalls tying up fetch workers.
- `fetch_live.py`: the SSRF (server-side request forgery) guard allows any port on a public address.
  A port 80/443 allowlist would block port probing. Condition: live-corpus telemetry on ports, or a
  security review.
- `infra/infra/components/ingest_worker.py`: The ingest functions (up to 20 at once) do not share
  the per-host limit (2 at once, 1 second apart). `Retry-After` and queue redelivery cover it today.
  Condition: 429 (too many requests) errors rise on staging; then use a per-host FIFO (first in,
  first out) message group.
- `evidence_search/sourcing/ingest_full_text.py`: `set_forkserver_preload` acts only before the
  forkserver starts. Ingest is the only forkserver user in `backend/src`. Condition: a second,
  earlier forkserver user.
- `core/embeddings.py`: The batch split (`_embed_units_with_isolation`) catches a configuration
  error (a missing credential, region or profile) and reports it as failed texts; it does not raise
  it. The knowledge note `isolation-belts-reraise-config-errors` says such errors must be raised.
  Condition: the next change to the embedding pass.
- `core/embeddings.py`: The batch split stops when both halves of a failed batch fail with an
  outage-type error. Two texts that each reliably cause such an error (a timeout, a server error or
  an invalid vector), one in each half, therefore fail the whole batch on every pass, where the
  full split isolated them. No such text is known. Condition: the log event
  `embedding.outage_split_stopped` repeats for the same texts across passes; then count a text's
  failed passes and send repeat failures through the full split.
- `core/embeddings.py`: A stop for an outage records the texts as failed, where a throttled batch
  is deferred, and the OpenAI backend still retries up to 4 times inside each of the 3 calls.
  Condition: an outage inflates a run's failure count or stalls ingest on the OpenAI route; then
  the split raises one outage signal that the worker pool waits on.
- `core/embeddings.py`: Embedding batch slices share one database connection, so they run in
  sequence. Condition: embedding wall time sets the ingest stage time.
- `evidence_search/sourcing/ingest_upload.py`: `ingest_upload` runs its embed pass outside any trace
  span, so its batches show as separate root traces, and uploads have no audit event. Only the dev
  CLI (command-line interface) reaches it today. Condition: a product upload surface uses
  `ingest_upload`.

### Work to do

- **Now** `FixtureFetcher`'s path-traversal guard is an `assert`, which `python -O` removes. Make it
  a `ValueError`. Condition: the next cleanup chore.

## Evidence search: screening, classification and appraisal

### Decisions put off

- A "Narrative review" evidence type at score 2 (now such reviews land in "Expert opinion and
  commentary", score 1). It is shared by Evidence search, Options scoping and theory of change, so
  it needs its own decision: a new `EVIDENCE_TYPES` member, a `DEFAULT_RUBRIC` row, the classify
  prompt, a migration and a re-classify note. Condition: an owner decision.
- The source/evidence policy object: corpus view against evidence view coverage, a policy that
  compiles into directive boosts for select and synthesis, below-policy citations flagged, and the
  "policy unmeetable" trigger. See
  [evidence-search/components.md](specs/capabilities/evidence-search/components.md) (dual-view
  coverage). Condition: its own data-model design.
- The full-text second appraisal pass, the relative-to-feasible tier and modifier-tag dimensions:
  see [provenance-grounding.md](specs/system/provenance-grounding.md) and
  [evidence-search/components.md](specs/capabilities/evidence-search/components.md). The same pass
  would add v2's small-sample penalty (it needs sample size) and read the retracted flag. Condition:
  as the spec says.
- Splitting the grey-literature evidence types, and resolving `Unknown` on full text: see
  [evidence-search/components.md](specs/capabilities/evidence-search/components.md). Condition: as
  the spec says.
- A steer point can override the appraisal rubric (D1), but the agent does not compile an evidence
  hierarchy into the plan before the run, and nothing checks that a stored `rubric_version` names a
  real rubric. Condition: users need a different hierarchy at plan time.
- Uploaded documents might skip the screen (acquired documents always screen). That is why there is
  no foreign key from classification results to screening results. The spec says classify runs on
  the screened-in set, so this needs a spec change first. Condition: an upload flow into Evidence
  search is designed.
- Classify runs one call per document; screen uses 3-call consensus. Condition: a measure of
  classify's single-call errors shows a need.
- A screening ensemble across model families. Bedrock routes now exist ([ADR
  0041](adr/0041-bedrock-inference-route-and-model-route-file.md)), so the prerequisite is met.
  Condition: a screen-quality eval to compare with 3 calls to one model.
- Classify confidence is stored only in event payloads; no gate acts on it. Condition: a first
  consumer of the confidence.
- The add walk's screen loads the task's whole pool and judges it against the option's design; there
  is no screen memo across scopes. Condition: the screening cost of add walks matters.

### Limits in the code

- `core/schema.py`: `uq_sar_scope_source` allows one appraisal per scope and source. A re-appraisal
  under a new rubric needs `rubric_version` in the key and a fix to `already_appraised` counting.
  Condition: re-appraisal is wanted.
- `evidence_search/assess/screen.py`: `effective_screen_rows` excludes failed rows, so a document
  whose new re-screen failed keeps the old generation's verdict with no marker. Condition: effective
  rows span generations in a real run.
- `evidence_search/assess/screen.py`: The screen's stage-row insert (NOT EXISTS plus a partial
  unique index) assumes one screen run per scope at a time. Condition: concurrent screen runs of one
  scope.
- `screen.py` `_load_stage2_docs` streams one query per snapshot to bound memory. A single
  window-function query would cut round trips. Condition: stage-2 telemetry shows database round
  trips dominate.

## Evidence search: selection

### Decisions put off

- The selection budget is a fixed ceiling per depth (`ANALYSIS_DEPTH_TABLE`, 25 at deep). It could
  depend on the corpus (screened and full-text counts, strata, question breadth). Condition: eval
  evidence for the conditioning function.
- Select's ranking as a shared purpose-fit tool other components could call. Condition: a second
  component needs purpose-fit ranking.
- No embedding relevance in select: the screen and the strata already use the semantic signal.
  Condition: rerank evals show the deterministic composite needs a semantic leg.
- Selection diversity by publication country and by study geography or population. The spec marks
  them rough. Condition: post-extraction dimensions exist.
- Only two select strategies exist and the registry checks exactly those. Condition: another
  capability (for example Transferability) needs its own strategy.

## Evidence search: extraction

### Decisions put off

- New finding schemas: the generic container and runtime custom extraction stay declined ([ADR
  0017](adr/0017-icf-second-finding-schema.md)). Named candidates: `reported_statistic`,
  `case_example`, `intervention_specification` and perhaps `reported_problem`. The first reader is a
  baseline-analysis capability. Additive schemas never invalidate eval baselines. Condition: that
  capability's contract commits the profile, with eval evidence per category.
- Hybrid indexing of finding dimensions (`intervention`, `outcome`, ICF (implementation context
  finding) fields): see [data-model.md](specs/system/data-model.md) (behind the promotion gate for
  all dimensions). Condition: observed query behaviour.
- The extraction service and dataset snapshots: profile resolution against existing records,
  per-source task objects, capability commits that declare profiles, and pinned datasets. Today
  extraction is a per-document record with a memo key. Condition: a capability needs a pinned
  point-in-time dataset.
- A second extraction pass for recall on long documents (`pass_count` already records 1). A claim
  that spans two window-filling chunks is never seen whole. Condition: extraction ground truth.
- Retrieval-augmented extraction (targeted in-document retrieval to repair or join windows).
  Condition: extraction evals show a field gap on multi-window documents.
- Extraction remedies held for evals: draft-then-constrain, one call per intervention, and a bounded
  fuzzy quote fallback that can flag but never verify. Condition: extraction evals show the matching
  error.
- A retrieval-based findings layer for rapid and standard runs, which skip the extract chain. It
  needs its own coverage-base rung and honest absence semantics. Condition: evals show synthesis
  from envelopes is too weak at those depths.

### Limits in the code

- `runtime/task_plan.py`: `extract_profiles` must include `iof`; ICF-only extraction cannot be
  expressed. Condition: a plan needs ICF alone.
- `evidence_search/extract/extract.py`: The IOF (intervention-outcome finding) and ICF profiles run
  in sequence, about twice the extract wall time, because they share one connection for memo reads
  and writes. Condition: extract wall time matters.
- `evidence_search/extract/`: The ICF build copied the IOF plumbing (backends, vetter, dedup,
  per-kind literals). Condition: a third finding schema; then budget a consolidation (a profile
  registry).
- `evidence_search/extract/extract.py`: `claim_basis` coverage cannot tell "indeterminate after
  reading" from "not attempted": every null lands as `not_extracted`. Condition: extraction ground
  truth.
- `evidence_search/extract/extract.py`: The memo keys on task, basis snapshot and fingerprint, not
  on evidence type. Condition: plans that extract before they classify.
- `evidence_search/extract/extract.py`: The call budget scales with document length; there is no
  absolute per-run window ceiling. Condition: arbitrary corpora reach extract.
- `evidence_search/extract/extract.py`: Windows are independent; only exact claim-key dedup
  collapses duplicates across the 1-chunk overlap. Condition: near-duplicate findings are seen.
- `evidence_search/extract/extract.py`: The `thin_extraction` flag has no definition and is not
  computed. Condition: a consumer needs it.
- `evidence_search/extract/iof_prompt.py`: `study_geography` keeps the source's raw place strings
  with no normalisation to country codes. Condition: a consumer must group findings by country.
- `extract/quote_verify.py` holds the generic matcher that synthesis also imports. Condition: a
  third consumer; then move the matcher to `core/`.

### Work to do

- **Now** Extraction and vetter output is scrubbed of NUL characters only. Extend the scrub to C0
  and C1 control characters (except newline and tab); `prompt_fields.scrub_nul` and
  `extract._scrub_nul` must change together. Condition: the next cleanup chore.
- **Now** No length cap on free-text finding fields between model output and storage. One bound in
  `validate_record` covers the class (needs an `iof_rules` version bump). Condition: the next
  cleanup chore.

## Evidence search: grouping and themes

### Decisions put off

- Grouping input beyond `FACET_VALUE_CAP` (400): sampling or embedding-based clustering for
  discovery, and characterise's all-titles read. See
  [evidence-search/components.md](specs/capabilities/evidence-search/components.md). Condition: real
  corpora exceed the cap.
- Promoting facet themes past run-local, and graph-structured synthesis, both gated on
  entity-resolution quality: see [data-model.md](specs/system/data-model.md). Condition: as the spec
  says.
- Grouping ideas held for evals: topic merge and split, quote-verified assignment, provider topics
  as hints, characterise themes as facet hints, and per-document open tags. Condition:
  grouping-quality evals.

### Limits in the code

- `evidence_search/group/group.py`: ICF facet grouping covers barriers, enablers and mechanisms
  only. The other four `context_type` values are a config addition on the same engine. Condition: a
  reader wants that lens.
- `evidence_search/group/group.py`: The five facet pipelines in `group` run in sequence; claim-theme
  facets share one connection that is not thread-safe. Condition: deep-run wall time hurts.
- `core/clustering_engine.py`: Discovery can emit themes that assignment gives no members; they
  persist with `size: 0`. Condition: grouping-quality evals decide on pruning.

## Evidence search: synthesis and retrieval

### Decisions put off

- The weighted verdict ("the evidence supports X at strength Y"): see
  [evidence-search/components.md](specs/capabilities/evidence-search/components.md) (consensus
  seam). When built: unsupported, mis-cited and tier-4 reasoning claims never count for; weakly
  grounded claims count at a discount; gap claims never count. Condition: the aggregate roll-up is
  designed.
- A slimmer emit payload: claims anchored by position in the prose and chunk citations by record id
  plus a short anchor. About 70% of the write turn's output is claim structure; this would halve the
  write turn. It changes the grounding contract ([ADR
  0015](adr/0015-prose-first-synthesis-with-span-anchored-claims.md) § 4). Condition: synthesis
  refinement.
- After one repair pass, a claim the judge still marks unsupported stays in the prose, flagged.
  Options: a second bounded repair round, hedge-or-delete by default, a visible marker in the prose,
  or re-gather repair (tool turns inside repair). Each changes the grounding contract. Condition:
  synthesis refinement, with a judged set of sections.
- Route the gather (tool-selection) turns to a cheaper model: they were about 43% of writer input
  tokens, an estimated 20 to 30% run-cost saving. A weaker gatherer can fetch worse evidence.
  Condition: synthesis refinement, with evals as the regression net.
- Unappraised documents are readable but not citable. Open: do they take top-k slots and prime prose
  nothing can cite? Measure first; a default down-weight is the fallback. An appraised-only boundary
  was rejected (a wrong `Unknown` would silently remove a document). Condition: synthesis
  refinement.
- Envelope A/B tests: `effect_basis` in the judge envelope, and writer metadata (author
  institutions, FWCI, field-weighted citation impact). Run each A/B on its own baseline, one after
  another. Options scoping's judge calls now carry each document's title, year and publisher under
  their own envelope version (`scoping_envelope_v1`); the Evidence search judge request is
  unchanged. A replay of stored claims with the new fields flipped 22 failures to passes, 4 of
  them wrongly (one reason leaned on the title), against a judge that changes 10% of failures
  between two runs; whether the scoping judge needs a line saying that these fields name the
  document and are not evidence is open. Condition: synthesis refinement.
- `search_chunks` scope filters exist; the writer prompt has no guidance on when to scope. Prompt
  work is lead-only. Condition: synthesis refinement.
- `SELECTION_PRIOR_BOOST` is a flat 2.0 multiplier on the fused score. Citations record their
  origin, so the effect can be measured. Condition: synthesis refinement.
- The section ledger is sent in the task message from the first turn, so it overlaps the read
  context; removing it needs a prompt-shape change. Condition: synthesis refinement.
- Report composition conventions (block order, summary and key-findings rules, citation numbers by
  first appearance) and block versioning (supersede and lock-on-advance; blocks ship at
  `version=1`). Condition: blocks regenerate or reports need versions.
- Structure discovery for sections (recon-informed proposal, mismatch signals, a revision
  checkpoint). Condition: one-shot sectioning proves a problem on live corpora.
- A coherence pass when blocks regenerate. Condition: blocks regenerate.
- Cross-corpus pattern claims are refused because nothing can verify them. Condition: a
  deterministic validator or a judge lane for them.
- Retrieval over unscreened content and corpus-scale retrieval: see
  [evidence-search/components.md](specs/capabilities/evidence-search/components.md). Condition: as
  the spec says.
- The section proposal stays inside synthesise, so headings appear when writing starts: see [ADR
  0044](adr/0044-live-activity-streamed-sections-one-copy-source.md). Condition: none recorded.

### Limits in the code

- `synthesis_tools.py` `search_chunks` returns the top 8 chunks with no per-document spread, and
  `SYNTH_CHUNK_CHAR_BUDGET` (24,000) is spent on the first read turn. Reports cite about 12 of about
  55 relevant documents (see the measured facts). Condition: synthesis refinement.
- `evidence_search/synthesis/synthesis_tools.py`: The SQL (structured query language) retriever's
  word leg scores word overlap, not BM25 (rarity weighting, frequency saturation, length
  normalisation). Condition: synthesis refinement; measure on the 88 recorded queries and the
  citation funnel first.
- `evidence_search/synthesis/synthesis_tools.py`: `ChunkRerankerBackend` passes chunks through
  (`reranker: "none"`). Its stated trigger, the Bedrock route, has shipped; a cross-encoder reranker
  on Bedrock is possible. Condition: synthesis refinement measures retrieval.
- `evidence_search/synthesis/synthesise.py`: Judge and repair take 19% to 37% of write time. Levers:
  a smaller judge envelope (the cited chunks only), judging section N while N+1 reads (about 25
  seconds per baseline), and a quote bound of about 120 characters (about 20 seconds). Condition:
  synthesis refinement.
- `model_routes.toml`: `judge_grounding` runs at `low` effort on the Bedrock route: half the wall
  time, but more lenient than `medium` (see the measured facts). Condition: synthesis refinement
  re-judges a labelled set of disputed claims.
- `evidence_search/synthesis/synthesise.py`: `unspanned_assertions == 0` can mean "not scanned": a
  block whose final prose no judge call scanned mints unscanned. Readers must check
  `unspanned_lane_skipped`. Condition: synthesis refinement decides on a judge call for that lane.
- `api/contract/read_models.py`: `SectionOut.summary` projects a one-block section only; a
  multi-block section shows no summary. The artefact summary has a staleness marker but no
  machinery. Condition: sections hold several blocks, or blocks regenerate.
- `evidence_search/synthesis/synthesis_backend.py`: `_first_named_tool_call` keeps the first
  `emit_section` or `emit_repairs` call and counts the rest in `extra_tool_calls_ignored` (0 of 434
  calls). Condition: the count goes above zero; then merge or retry.
- `evidence_search/synthesis/synthesis_tools.py`: The synthesis `lookup` tool's vocabulary has no
  screening rows. Condition: a consumer wants them.
- `evidence_search/synthesis/synthesis_tools.py`: Retrieval is exact cosine over the scope's units,
  about 300 ms a search under load. Condition: per-search latency matters as scopes grow; then add
  an HNSW (hierarchical navigable small world) index on `chunk_embedding.embedding`.

### Work to do

- **Planned** (synthesis refinement) Synthesis, judge and retrieval quality evals: judge
  calibration, prose quality, retrieval quality, and the constants `SECTION_CAP`,
  `SECTION_TURN_CAP`, `SYNTH_CHUNK_TOP_K`, `SYNTH_CHUNK_CHAR_BUDGET`, `EMISSION_CLAIMS_MAX`,
  `CLAIM_TEXT_MAX`, the boost weights, the `lookup` vocabulary and the one-pass repair cap. Add
  cases: unjudged pattern, theme and gap claim text, and a chunk that tells the judge how to rule.
  Condition: synthesis refinement.
- **Planned** (synthesis refinement) Summary retries can repeat word for word:
  `_write_and_judge_summary` carries only the latest failed attempt, and a regenerate resends the
  same seed. Carry every failed attempt in both summariser prompts (a re-pin). Also: `writer_calls`
  misses the attempt that raised. Condition: synthesis refinement.
- **Planned** (synthesis refinement) `block.summary_status` says `failed` but the judge's reason
  lives only in logs and traces. Add a `summary_reason` column (a schema change). Condition:
  synthesis refinement.
- **Planned** (synthesis refinement) A check of the model's own sentences for facts stated without
  a source. The grounding judge checks a claim against a cited source, so a sentence the writer
  marks as its own judgement is not checked at all; this is a new kind of check. In Options scoping
  (`options_scoping/reads/write.py`) a sentence that fails its check and comes back from repair as
  the model's own judgement keeps a flag only when it still states a figure; otherwise it is shown
  as reasoning, unchecked. Condition: synthesis refinement.

## Options scoping

### Decisions put off

- Deep depth for scoping, the applicability capability and critical review: see
  [options-scoping/capability.md](specs/capabilities/options-scoping/capability.md) (⏸ Deferred).
  Condition: as the spec says.
- "Assess all kept options" beside "Assess these N": see
  [options-scoping/capability.md](specs/capabilities/options-scoping/capability.md) (ruling 19).
  Condition: live runs show what a standard run costs.
- "Assess an option I describe": a second way into Options scoping for a user who already has
  one option in mind (plan, baseline, the stated option, its assessment; no longlist and no
  report). It needs a place to describe the option and a step that makes the same option record
  the longlist makes. It would also let a user state a novel option, or an extension of a measure
  already in place. Condition: the options scoping assessment is merged.
- A report written from the longlist alone: the report comes from the assessment, so before it the
  Result is the longlist
  ([options-scoping/capability.md](specs/capabilities/options-scoping/capability.md), ruling 50).
  Condition: live use shows people hand over unassessed longlists.
- "Search further" at the baseline gate: an additive re-acquire that rewrites the sections that
  gained sources (build it once for the longlist too). Today a request in words is refused as not
  yet available. Condition: none recorded.
- Baseline latency lever not taken: start the longlist's retrieval while the user reads the
  baseline (wastes some egress when the plan changes). The baseline is written by one call from
  the analysts' papers, so there are no sections to write side by side or to rebuild alone.
  Condition: none recorded.
- The longlist does not work on the documents it already holds while its option searches run.
  The design ran the broad search as one more child walk and added a pass over the held documents
  before the join ([ADR 0053](adr/0053-options-scoping-overlapping-work-shared-cache-start-flags-without-pauses.md) decision 1). It was
  stopped because event-log appends raced; that race is gone (an event's number is now taken at
  commit, `core/events.py`). Condition: the design is reopened, with a staging measurement.
- The shared cached start (a prompt start that sibling calls share, marked with a cache
  breakpoint) is built for the analyst steps only. The search plan, page, profile line and
  constrain steps also carry the baseline block and do not share it: at most 0.31 US dollars a
  task. Condition: cost reduction is picked up.
- What makes a setting comparable (income level, health system, federal structure) is not defined
  as a rule; `tried_only` and the maturity rung compare by country only, and an assessment's `here`
  paper reasons about it in words. Condition: none recorded.
- Linked searches are inlined whole (plan, report body, coverage) on every Task Agent turn. Options
  for many links: a digest plus a read tool, or retrieval over the linked tasks' chunks and blocks.
  `runtime/inherit.py::linked_context` is the one seam. Condition: meta-analysis is contracted, or a
  real task links more than a handful of searches; read quality first.
- The loop budgets (target size, ceiling, residual passes, records-per-document cap) are constants
  the user cannot see or set. Condition: none recorded.
- The not-stated flag sits on 76 to 96% of memberships. Condition: an owner decision on its future.
- On lists that mix rules and programmes, about two thirds of options carry a cost mark. A cap would
  be a quota. Condition: the owner reads the built screen.
- An instance-of relation (a two-level longlist: a class of option and its implementations).
  Condition: evidence from live use.
- The option search takes the design only, with no `guidance` argument; the queries did not miss
  what the designs meant. Condition: option queries miss the design's meaning.
- The chat can add an option and start the assessment. Remove and Suggest more are buttons only. A
  chat verb needs the same opener and refusals as the routes. Condition: none recorded.
- The appetite is never inferred from the plan's words. A later slice could propose one as a guess
  for the user to confirm. Condition: none recorded.
- The rung words ("Evaluated" and so on) carry no "in the documents we found" qualifier. Condition:
  a reader takes the rung as a fact about the world.
- The constrain reason on the "Who decides" row is served but not shown. Condition: the owner wants
  it back.
- The template sentence says "studies" ("3 moderate observational studies"), the one place the
  card's copy uses the word. Condition: an owner ruling.
- Cost of a scoping task: the first staging runs cost 15.50 US dollars on average for a task with
  five options (the Langfuse session total at list prices). This is a floor, because token counts
  are lost on some error paths. They took 53 to 68 minutes of machine time. The analysts are still
  the largest part. Three levers are not taken: fewer analysts for an option, a cheaper model for
  the tool turns, and a smaller document limit (`BASELINE_READ_LIMIT`, 1,000;
  `OPTION_DOCUMENT_LIMIT`, 300). Condition: cost reduction is picked up.
- The count by scheme beside a chain step's balance (`options_scoping/assess/claims.py`,
  `by_scheme`) counts a document under every scheme it names, so the count can run above the
  documents placed: one weak placement on a document that names four schemes reads "4
  supporting". The fix belongs in the shared balance rule that Theory of change also uses, with
  the owner's word. Condition: the owner rules on the shared rule.
- Considerations in the plan (cost, time, workforce) are not checked against an assessed option;
  only preferences are (`option_preferences`). Condition: people ask whether an option fits their
  limits.
- "Rewrite the report" (`POST /tasks/{id}/report/rewrite`) has no cooldown and runs even when
  nothing changed since the last report. Only a person who can edit the task can start it, and it
  is one bounded walk. Condition: misuse, or cost per task is capped.
- On a public task, a reader who is not signed in sees the plan's preferences in words
  (`preference_checks`) and the search queries (`basis.lanes`) on an option's assessment, as the
  longlist already shows the plan. Hiding them on the public read is a product choice. Condition:
  the owner decides what a public scoping task shows.
- An option page can be rewritten from stored evidence (`options_scoping/assess/page.py`,
  `rewrite_page`, with a test), but no route calls it; the live checks used it from scripts.
  Condition: people want a page rewritten without assessing the option again.
- A compact encoding of the baseline writer's output (short keys, to save output tokens) was
  considered and declined: streaming the writer's answer removed the need. Condition: the writer
  call becomes too slow or too long again.

### Limits in the code

- `options_scoping/option_profile/`: Folding calls: on the mini model the tail fails, and folds vary
  more between runs than between rounds. Two guards stand (a slash-joined kind is cut; a catch-all
  over half the words retries once). A third-of-the-words catch-all or a twenty-word kind passes.
  Levers: the judgment model on long lists, a share threshold tied to the target unit, a word-count
  guard. Condition: none recorded.
- `evidence_search/extract/interventions_prompt.py`: `extract_interventions` on the mini model: 13
  to 32% of programme names are the study's or provider's name, and a body's own name reaches
  `study_geography` (61 of 223 records). The next lever is the model tier, not the wording.
  Condition: none recorded.
- `options_scoping/option_profile/`: Place sentences: 4 of 56 fall back to the template. A
  `max_length` on the wire fails the whole call; a second call per long sentence costs one more
  call. Condition: none recorded.
- `options_scoping/longlist/longlist.py`: The records-per-document cap of 8 removes 15 to 116
  records per run where a review names many interventions. Condition: a review-aware rule is
  designed.
- `options_scoping/longlist/where_tried.py`: A setting that names a place moves or drops as a whole
  ("primary schools in England" is not kept as "primary schools"). Condition: none recorded.
- `runtime/option_search.py`: A child search that the join timeout cut off can still acquire; its
  documents have no screen row until the next build. Condition: none recorded.
- `evidence_search/extract/extract.py`: The profile memo key holds the prompt version, not the
  prompt text, so a text change without a version bump reuses old records. Condition: none recorded.
- `options_scoping/theme/theme.py`: From the end of `longlist` to the end of `theme`, and to the end
  of `option_profile`, the list shows options without groups or profile lines (20 to 77 seconds).
  Themes go stale after a user's own exclusion; `theme` can run alone. Condition: none recorded.
- `api/longlist_actions.py`: An added option has no lever type, ambition, lines or setting until the
  next Rebuild. Condition: none recorded.
- `api/read_models/repository.py`: "Studied in" per document: the setting words are stored but have
  no read-model field. Condition: none recorded.
- `options_scoping/longlist/longlist.py`: A merged pair: the lines were written with the duplicate
  on the list; the kept option keeps its own lines. Condition: none recorded.
- `options_scoping/suggest/suggest.py`: Rebuild matches options by `(origin, name)`, so an own
  option that later gains a design under another name mints a second row (only after a failed design
  proposal). Condition: such a duplicate is seen.
- `runtime/inherit.py`: Inherited rows carry no provider `source_tag`, so classify has no provider
  priors for them. Condition: none recorded.
- `evidence_search/extract/extract.py`: The intervention profile memo is keyed by task, so an
  inherited document is profiled again. Condition: an Evidence search task runs the profile.
- `runtime/inherit.py`: Inherit re-checks that the owner can still read a linked source, but an
  uploaded document of a readable source is still inherited, so a public scoping task shows it.
  Condition: public sharing of scoping tasks widens.
- `options_scoping/option_profile/option_profile.py`: After a design edit whose typing batch fails,
  the card keeps the old design's lever: lever columns key by option id only, not by `(option_id,
  design_version)`. Condition: `typing_invalid` appears live (0 so far).
- `api/read_models/repository.py`: The read models take the newest `longlist_result` whatever the
  walk's status. Condition: a walk fails after `longlist`; then select the last completed walk.
- `api/routers/sse.py`: The shortlist has its own stage key, not `select` with an override.
  Condition: the owner wants the override (four call sites in `api/routers/sse.py` and
  `checkin_read`).
- `options_scoping/option_profile/option_profile.py`: Potential impact length: the prompt targets
  about 300 characters, over 400 warns, over 600 fails. Condition: the model keeps writing over 400;
  then lower the prompt target first.
- `options_scoping/shortlist/cards.py`: `option_cards()` calls `repository.option_out` once per
  option, several hundred queries before one model call (9 to 27 seconds per proposal). Condition:
  proposal wall time becomes visible to users; then a batch reader.
- `api/routers/task_agent.py`: Each appetite change opens a full shortlist walk (about USD 0.15).
  Condition: the price envelope is decided; then a per-task cap.
- `runtime/option_search.py`: No per-option reading counts before clustering: the option-search
  children do not publish document counts. Condition: none recorded.
- `options_scoping/reads/tools.py`, `options_scoping/baseline/ledger.py`: The analysts' tools do
  more database work than they need. `resolve_sources` runs one query for each document handle;
  `read_lines` loads the whole document again on every call; one `search_text` call can load up to
  200 whole documents (`SEARCH_DOCUMENT_LIMIT`). Levers: resolve handles in memory when the list of
  held documents is already known, and a document cache for the life of one tool loop. Condition:
  the tool calls show up in a step's time or in database load.
- `options_scoping/baseline/analysts.py`, `options_scoping/assess/analysts.py`: The walk fails
  when the analysts step fails after its retries (for example connection errors after timeouts). A
  rerun reuses the papers already stored, but a person must start it. Condition: such failures are
  seen on staging.
- `options_scoping/assess/limits.py`: An option walk may run 90 minutes (`ASSESS_WALK_LIMIT_S`)
  and a run waits at most eight of those for all its options (`ASSESS_WAIT_CEILING_S`). Both are
  starting values, not measured. A cut-off walk stops before its next step; model calls already in
  flight still finish and are paid for. Condition: staging timings of real assessments.
- A cut-off option walk can, in a narrow race, store its own general failure reason before the
  parent stores the time-limit reason (the in-memory "abandoned" mark is set before the walk row is
  ended). And a failed step of a cut-off walk is still tried again, with its model calls, before
  the check at commit rolls it back. Drop the in-memory shortcut from the check at commit, and
  check for the cut-off before a retry. Condition: a wrong reason is seen, or the wasted calls
  show in cost.
- The option page's writer does not receive each working paper's list of what the analyst looked
  for and did not find; about two gaps for each paper do not reach the page. A blind test of pages
  written with the lists marked them a little better (21 heads against 15, 36 the same), from one
  marker with no measure of its own variation. Condition: synthesis refinement, with a test that
  measures the marker's variation.
- `runtime/walk_pool.py`: Options are assessed `assess_width` at a time in each process (a
  setting in `core/limits.py`, default 5; `infra/pa_config.json` sets 4 on staging and 5 on
  production), against the process's database connection pool. Each option walk can hold one step connection and up to four tool connections (its
  four first analysts run side by side), so peak connections at these widths are not measured.
  Until they are, the width is the lever. Condition: before production; measure on staging (the
  load test).
- `options_scoping/reads/first_read.py`: Option walks that run at the same time can each pay for a
  first read of the same document: the check for an existing read runs before the model call, and
  only the store is ordered by the document's row lock, so the row is kept once but the call is
  made twice. The overlap is now larger: the option screen also takes the baseline's documents
  held in full, and the first read starts while the fetch stage runs. A related case: two option
  walks of one task share the task's document rows. When one walk's fetch stage queues again a
  row that another walk's early reader already read on its abstract, the full text that arrives
  later gets no first read, because "already read" is keyed by task. Claim the document before
  the call. Condition: duplicate first-read calls show in cost.
- `options_scoping/reads/first_read.py` (`LandedFirstReader`, the early first read): when the
  fetch stage fails, the model usage of the reads already made is not added to any run's totals.
  A failure in the stage's set-up before its main block leaves the reader's thread waiting for the
  life of the process. Two simplifications wait too: the early reader and the stage embedder
  (`evidence_search/sourcing/ingest_full_text.py`, `_StageEmbedder`) share a thread-and-inbox
  set-up that one base helper could hold; and the `first_read` step learns which early reads
  failed from the fetch stage's completion event, where a row would be sturdier (a schema
  change). Condition: unexplained first-read cost after failed stages, or the next change to
  either reader.
- `options_scoping/reads/analyst.py`: a follower paper waits at most 30 seconds
  (`FOLLOWER_WAIT_S`) for its leader's first turn, then starts anyway. If a leader's first turn
  takes longer, the followers pay the uncached price and the wave is 30 seconds slower.
  Condition: the staging check shows first turns near or above 30 seconds.
- `options_scoping/reads/write.py`: the number check on written sentences skips some real
  figures. A count from 1900 to 2099 written with no comma reads as a year ("2000 pupils"); a
  ratio whose first part has two digits reads as a clock time ("12:30"); a count after "aged 5
  and" reads as part of an age. The grounding judge still reads these sentences. Condition: a
  wrong figure of one of these shapes reaches a page.
- Analyst tools: the tool description of `document_notes`
  (`options_scoping/reads/analyst_prompt.py`, `ANALYST_TOOL_DESCRIPTIONS`) is shared with the
  chat (`api/answer_core.py`) and still names the card, which analysts no longer receive. The
  `also_at` key of merged search windows (`options_scoping/reads/tools.py`) is named in no
  description. Prompt-bearing, so lead work. Condition: an analyst misreads a notes result.
- `evidence_search/sourcing/acquire.py`: a document that an option search finds again (the task
  already holds it) is not counted as found. `source.seen_again` is written only for Theory of
  change, while the option screen's docstring (`options_scoping/assess/screen.py`) says such
  documents are screened. Condition: an option walk that holds few documents because the
  baseline found them first.
- Shortlist card and status: the count of documents an option holds from the baseline
  (`held_from_baseline`) is stored but not in the API. The home government shows only when the
  status names no place. The status bar and the browser title do not know the shortlist-review
  state. The option status sentences exist twice (server `api/read_models/card_text.py`, and the
  client) and could be rendered once by the server. The task list makes one query for each
  finished scoping task to compute `awaiting_shortlist_review` (`api/routers/common.py`); a batch
  query would do. Condition: none recorded.
- `options_scoping/assess/claims.py`: An option's chain is checked by Theory of change's
  `check_graph` "as drawn"; the stricter form problems are stored with the chain, not enforced.
  Condition: the theory of change built from an option needs the stricter form.
- `options_scoping/assess/report.py`: The report's scope line (which options it compares, and what
  was not assessed) is written by the model and not checked. Condition: a scope line is seen that
  names the wrong options; then build it in code.
- `options_scoping/reads/first_read.py`: A document whose first read fails twice is counted
  (`failed`, with its title) and the walk goes on; there is no automatic second pass. The baseline's
  basis counts only documents actually read, so the counts stay honest. Condition: failed reads
  become common.
- `options_scoping/reads/first_read_prompt.py`: A scheme named by a first read (`NamedScheme`)
  carries no quote, yet it feeds the measures ledger. The `in_place` analyst corrects the ledger by
  reading the documents' lines, which covers most of the risk. A quote on each scheme needs a change
  to the first-read prompt (lead work). Condition: a ledger row is seen that rests on a named scheme
  no line supports.
- `options_scoping/baseline/ledger.py`: The ledger's `unsure` clause (why the model is not sure of a
  row) is not stored on the measure: `baseline_measure` has no column for it. Only the part ledgers
  kept for a rerun hold it. Condition: a reader or a later step wants it.
- `options_scoping/baseline/measures.py`: There is no limit on how many measures a person adds at
  the baseline check-in. Only a person who can edit the task can add one, at their own cost.
  Condition: misuse, or a ledger too long for the later prompts.
- `api/routers/baseline.py`: After a measure is added or changed, the route reads the whole baseline
  again to return one row. Condition: the check-in feels slow on a long ledger; then a one-row read.

### Work to do

- **Now** At the ceiling a suggested seed cannot fold into a new broader option, because room is
  computed before folds. Apply accepted folds first. Condition: the next cleanup chore.
- **Now** A duplicate chain (A to B, B to C) drops B and says A has no duplicate. Follow the chain
  (with a visited set) or give A `cannot_check`. Condition: the next cleanup chore.
- **Now** Scoping wires: free-text fields (`MarkedLineWire.answer`, `AmbitionWire.reason`,
  `SettingWire.*`, `LeverTypingWire.lever_reason`, `ConstraintJudgementWire.reason`,
  `AuthorityWire.*`, `FoldingResponse.kinds[]`) have no `max_length` and no control-character strip
  before storage; the trace check is lexical. One pass sets ceilings. Condition: the next cleanup
  chore.
- **Now** `_constraint_lists` and `_checks` build one list by undoing each other; a user requirement
  whose id matches a screen id is dropped silently. Build the list once. Condition: the next cleanup
  chore.
- **Now** The planning step can store a wish about what the option achieves as a consideration, not
  a preference. Seen on a live plan: "Prefer options that can show results within five years" was
  stored as a consideration on time to effect. A consideration is never checked as met or not met,
  so the assessment page gives no answer to it and the preference lines stay empty. Not fixed
  because the plan prompt serves every scoping task and a wording fix can mistype other
  constraints. Condition: the next change to the scoping plan prompt, with a check of constraint
  kinds on several real questions.
- **Now** `theme.py` imports private names from `longlist.py` (`_engine_stats`, `_forbidden_label`,
  `_key`). Make them public or move them. Condition: the next cleanup chore.
- **Now** Template sentences are not length-checked (238 and 334 characters seen). Add a ceiling on
  the template's clauses. Condition: the next cleanup chore.
- **Now** `suggest` writes its token use to a log line only, not to its summary. Condition: the next
  cleanup chore.
- **Now** One admission path for the three walk openers (`api/assessment_start.py`,
  `api/longlist_start.py`, `api/toc_start.py`): the assessment opener repeats the longlist
  opener's admission steps. Condition: the next change to one of them.

## Theory of change

### Decisions put off

- Increments not built: web search (the Responses call, Mantle on Bedrock, the web cap on grades), a
  stress-test conversation kind, "Design from an option", PowerPoint and Google Slides export. See
  [ADR 0042](adr/0042-theory-of-change-task-kind.md) § Amendment 2026-11-05. Condition: each is its
  own slice; web search follows the Responses API move.
- Full-text depth on a link and links to Evidence search tasks: see
  [theory-of-change/capability.md](specs/capabilities/theory-of-change/capability.md) (⏸ items).
  Other contract seams: findings reuse, the cross-task duplicate gap, the Miro API,
  an upload retention rule, and how an older theory signals it may be out of date.
  Condition: none recorded.
- `pa_changed` and `prior_version` are stored and never shown. Not built: Undo per automatic change,
  Undo all, Keep mine, Restore for a set-aside pathway, and the plan-change choice (Redraft or Keep
  the canvas). One change list in the detail panel would read the stored flags. Condition: none
  recorded.
- Annex and build disagree: Restore for set-aside pathways, "Your original" from the Result page,
  Stop on the chat's progress line, and the History list position. An unchecked connection draws as
  a faint solid line. Condition: an owner ruling.

### Limits in the code

- If the first-content watchdog fires while a streamed request is still waiting for its response
  headers, there is no stream to close yet, so the abandoned request runs on, and is billed,
  beside the fallback. Condition: its owner's next change to the stream path.
- `core/schema.py`: `toc_proposal`, `task_upload` and `toc_figure` have no `UNIQUE(id, task_id)`.
  Condition: a foreign key needs the pair.
- `frontend/src/views/toc/`: on the canvas, a link's verdict and its pending, unchecked, suggested
  and hover-preview states exist only as style classes (`toc-edge--*`, `border-dashed`), and the
  folded rows of the assumptions table are hidden with a class and not the `hidden` attribute.
  Assistive technology cannot read these states, and a test can see them only by the class name.
  Condition: an accessibility pass, or the next change to the canvas.

### Work to do

- **Now** When a draft lands and `admit_and_mint` refuses the follow-on check (`run_active`,
  `no_plan`), only a log line records it and `check_status` reads "checking". Persist the refusal as
  an event and tell the chat. Condition: the next cleanup chore.
- **Now** The draw.io export has not been opened in diagrams.net or Miro. Condition: the next
  cleanup chore.

## Task Agent, plans and steering

### Decisions put off

- The Evidence-search expert agent: it would author each component's directive (select, group and
  others) just in time from upstream outputs. Its slot is `runner.py::leg_directive`; the sockets
  exist (author-blind compile, `authored_by` and `decided_by`, the authoring protocol). Authority
  order stays user, then declared rules, then agent. Condition: evals can measure directive quality.
- The Task Agent as the control surface for an Evidence search, and any chat able to plan, edit
  artefacts and answer with citations. Routed turns hang on the turn, not the conversation kind, so
  `task_agent` would become a "pinned first" flag. See also [vocabulary.md](specs/vocabulary.md) §
  Future direction. Condition: an Evidence search slice adopts routed turns.
- Mid-component pauses and steering need a resume engine: checkpointed state plus an idempotency key
  written before any interruption, so a resumed action runs once. Pauses are at component boundaries
  only ([ADR 0025](adr/0025-parked-pauses-boundary-continuation.md)). Condition: a pause inside a
  component is needed.
- Free-text replanning (adding or removing components mid-run) is out; the router and the watch work
  inside the composed chain: see [ADR 0014](adr/0014-thin-v1-orchestrator.md). Condition: planner
  re-entry is designed.
- Global writing guidance ("write for a technical audience") is held, so two voice levers do not
  fight before the audience-framing design. Condition: the router's refusals of global-voice
  requests rise.
- Tag boosts: the boost grammar accepts tags but nothing offers or authors them, because the open
  tag layer is fragmented. Condition: tag consolidation plus hybrid matching over open tags.
- The agent watch's tool reads: `read_tools=None` at both fallback-deliberation call sites in
  `runner.py`, so the `lookup` and `query_findings` loop has no live executor; routine-boundary
  triage has no tools. Condition: insufficient-context escalations rise.
- Not built: a narration voice and rules that suppress a mode mid-run. Condition: none recorded.
- Key findings and conclusions are display-only on the report-plan card. Steering those blocks is a
  new design, not an extension of `edit_sections`. Condition: none recorded.
- The router mis-compiled about 3 of 6 free-text steers in the pinned live runs; each failure was
  caught fail-closed. Condition: an eval that measures compile fidelity.
- The Evidence search Task Agent prompt defaults to unattended ("check-ins are requested, not
  offered"); the execution contract names moderate. Decide which is right. Condition: the next edit
  of that prompt (prompt work is lead-only).
- A time and cost estimate model: see [plan-as-object.md](specs/system/plan-as-object.md) and [ADR
  0044](adr/0044-live-activity-streamed-sections-one-copy-source.md). The planner's bands are a
  static table (`task_plan.TIME_BANDS`); the lever is a rolling window of recent walks' times per
  depth, shown as a range. Condition: the recent timing changes settle.

### Limits in the code

- `steering_triggers.py`: the classify and appraise collapse triggers read the result tables
  directly, so old rows of documents a re-screen demoted still count. Condition: classify and
  appraise gain generation semantics ([ADR 0022](adr/0022-screen-generation-supersession.md)); then
  join through `effective_screen_rows`.
- `runtime/runner.py`: `_run_plan_segment_reentry` calls `_handle_after_component_boundary` with no
  agent, so that re-presentation gets no watch judgement. Condition: none recorded.
- `runtime/steering.py`: A repeat D3 refresh has the same deterministic fingerprint as the first, so
  it is a no-op. Condition: a second refresh is wanted; then follow the `screen_generation` pattern.
- `runtime/task_plan.py`: Turning stage-2 full-text screening on or off mid-run is a composition
  change the plan grammar cannot express. Condition: none recorded.
- `runtime/steering_bundles.py`: P3's selection preview can name counts for a dropped stratum but
  not theme names, which need a join through the theme-membership table. Condition: none recorded.
- `runtime/steering.py`: Theme renames work at P2 only: strata are keyed by name downstream.
  Condition: a rename after selection or grouping is wanted; then key strata by id.
- `runtime/steering_bundles.py`: `p1_bundle.sample_titles` takes the five newest snapshots for the
  whole task, while counts are per scope. Condition: tasks with several questions.
- `evidence_search/corpus/select.py`: A steer-point reselect's plan version row carries attribution
  but no pointer to the directive that caused it (the substance is in
  `selection_result.selection_provenance`). Condition: none recorded.
- `runtime/task_plan.py`: `publisher_source: "apo"` is a test mod (Australian Policy Online).
  Removal touches `task_plan.py`, the plan drafts and wires, the Overton allowlists and filters in
  `search_live.py` and `search_loop.py`, `planning.py`, `agent.py`, `scopeChips` and the
  `planner_v11` rule (a re-pin). Stored plans with the field then fail validation unless tolerated.
  Condition: the APO test ends.
- `runtime/steering.py`: `SteeringAdjustmentError` wraps pydantic `ValidationError`, `ValueError`
  and `TypeError` text, and `safe_error` treats it as product text, so library wording reaches the
  event log. It most likely echoes the person's own steering input, not SQL or host names.
  Condition: none recorded.
- `api/longlist_turns.py`: the longlist chat's confirm applies whatever action is pending at that
  moment; the confirm names no proposal. A confirm from a stale view can apply a newer proposal.
  The sort model's reading of "the user agrees" can also apply the pending action, which for
  "assess" starts paid work (bounded by the same admission as the button). Fix: a proposal id in
  the confirm, and for "assess" only the button's confirm. Condition: before production, or
  shared editing of one task becomes common.

### Work to do

- **Now** The watch's fallback tool loop still accepts the legacy JSON-in-`needs` shape beside the
  structured `needs_tool` fields (`agent_backend.py`). Delete the legacy path. Condition: the next
  cleanup chore.
- **Now** The watch's `choose_option` id is never checked against the menu; a delta-less choice
  proceeds silently. Resolve the id. Condition: the next cleanup chore.
- **Now** Event-payload display strings are stored NUL-scrubbed only. Use `sanitize_prompt_field` on
  model-written display strings. Condition: the next cleanup chore.
- **Now** `no_primary_parts` in the capability profile (`runtime/capability_registry.py`, read in
  `api/routers/task_agent.py`) is dead configuration: no profile sets it since depth left the
  scoping plan. Delete it. Condition: the next cleanup chore.

## Chat

### Decisions put off

- Closed planning conversations never list, so "Earlier plan" is unreachable in production and an
  old `?chat=<planning id>` link reads as an ordinary chat. Decide whether closed planning rows list
  (a backend filter change). Condition: an owner call.
- Chat context is the conversation's own turns under a ceiling; there is no recall layer, and a
  re-plan's reasons do not carry to the successor conversation. Condition: none recorded.
- A chat answer never becomes artefact content, because blocks need the full appraisal bar.
  Condition: none recorded.
- The "evidence not held" hand-off links to the planning conversation; it does not become a
  structured search request. Condition: none recorded.
- Not built: search within or across conversations, task-level standing chat instructions, and
  "Continue generating" on a stopped turn. Condition: none recorded.
- Regenerate, edit and branching need the turn-pair row split into one row per message. Condition:
  none recorded.

### Limits in the code

- Every chat answer forces five tool turns (`tool_choice="required"`), so chat runs with no
  reasoning: at effort `low` one live answer in two failed and the other took 118 seconds to its
  first words, with about 5,000 reasoning tokens on each of the late turns. Option: let the model
  say it is ready, as the section writer does, then raise the effort. Condition: chat is to
  reason.
- A chat tool call whose arguments are malformed or cut at the output limit is read as `{}`. For
  `search_chunks` and `lookup` that is a tool error the model can correct; `query_findings` accepts
  `{}` and runs an unfiltered read the model did not ask for. Option: hand the loop a rejected
  exchange that says the call was cut off. Condition: a cut-off chat tool turn is seen in traces.
- The chat reply and the final parse send no `tools`, so they read nothing from the tool turns'
  cached prompt start and each writes the whole prompt (about 27,000 tokens) to the cache again.
  Option: send the tools with `tool_choice="none"` on both, as the section emit does. Condition:
  chat cost is looked at, or the chat loop is reworked.
- `api/chat_scope.py`: All chat read tools are bounded to the terminal completed run, so on a re-run
  task earlier runs' text is not searchable from chat. Condition: the workspace cluster widens the
  read models.
- `chat_turns.py` refuses chat turns while a walk is paused (409 `run_active`). Condition: reading a
  paused run becomes a real workflow.
- `api/routers/conversations.py`: A client that reconnects mid-stream re-reads the chat or planner
  turn once it lands; only the section stream resumes. Condition: none recorded.

### Work to do

- **Now** Chat turn citations still carry a per-citation verdict; the report moved it to the claim.
  Make the same move with the chat renderer. Condition: the next cleanup chore.

## Runner, harness and walks

### Decisions put off

- Branch-level parallelism inside a run and a durable workflow engine: see
  [execution-orchestration.md](specs/system/execution-orchestration.md). Condition: as the spec
  says.
- Stopping inside a step: a walk reads its stop flag (`runtime/stops.py`) before each step and
  at each look of a join, so a stopped run ends at its next step end; a model call already sent
  runs to its end (closing the HTTP client does not stop a Bedrock call). Stopping sooner needs a
  check between turns and chunks. See [ADR
  0044](adr/0044-live-activity-streamed-sections-one-copy-source.md). Condition: its own slice.
- Consumers take one upstream run per kind (grouping already fans out per facet inside one run). No
  durable object says "this capability run is characterise once, group twice, synthesise once".
  Condition: a plan needs two runs of one component feeding one consumer.

### Limits in the code

- `runtime/harness.py`: `run_harness`'s generic component handler appends the failure event on the
  component's own transaction, so a database error reads as an aborted transaction. The runner path
  rolls back first. Condition: none recorded.
- `runtime/harness.py`: `safe_error` trusts every exception class under the `policy_atlas.`
  namespace. `SearchTransportError` puts the search backend's host name in its message; that host is
  a public API's, not a secret, but the rule is by namespace, not by class. Condition: a product
  exception carries a secret.
- `runtime/runner.py`: A model-calling step that fails can cost four calls: the component re-asks
  once, then the runner retries once. This includes an answer cut at its output cap
  (`AnswerCutOff`), which will very probably stop at the same cap again: it is sent twice for most
  steps, and four times for the options scoping steps that use `call_with_retry`
  (`options_scoping/model_calls.py`). The person sees only a generic step failure. Condition:
  none recorded; the lever is a per-step "no runner retry" flag, and no retry after a cut answer.
- `runtime/runner.py`: `component.started` commits before the component transaction, so a hard kill
  in that gap leaves the pair open on the `runs` row (the walk is still marked interrupted).
  Condition: that trail must be self-consistent.
- `runtime/walk_pool.py`: Each child walk that waits for a place in a walk pool holds a thread
  of its own (no place, connection or model call). Condition: waiting walks reach the thousands;
  then bound the threads.
- `runtime/fencing.py`: A write whose connection breaks during COMMIT is classed "database
  unreachable" and run again, though the commit may have landed. The result can be a duplicate
  `run.queued` or `component.completed` event, or a step opening recorded as failed. Closing it
  needs a marker the transaction wrote, checked before the re-run. Condition: such a duplicate is
  seen.
- A run whose end write fails every time is given back to the queue only up to the
  crash-resume limit. After that it rests as `running` under a live worker, holds one place
  of the run ceiling until that process stops, and nothing but log lines
  (`run.interrupt_failed`, `run.hand_back_refused`) says so. A metric and an alarm on those
  lines are not built. Condition: one such run is seen, or the load test shows a place lost.
- `runtime/fencing.py`: A write that loses a deadlock or another conflict is tried 3 times in all
  (`CONFLICT_TRIES`), that is 2 retries. Condition: conflicts use up the tries on staging.
- `api/run_queue.py`: A run handed back that goes on from a pause (a check-in) writes `run.resumed`
  but is not counted in the `RunsResumed` metric; a run that goes on from its stored state is.
  Condition: the metric is used to judge resumes.
- `runtime/harness.py`: `_run_scope_component`, `_run_characterise` and `_run_synthesise` share
  about 30 lines of bookkeeping. Condition: a fourth node of this shape; then add a failure-payload
  hook.
- `evidence_search/extract/extract.py, assess/screen.py, assess/classify.py`: Extract, both screens
  and classify each hand-roll the submit, wait, collect and retry fan-out. Condition: one of the
  four changes for a product reason; then share one helper.

### Work to do

- **Now** Small leftovers: `Worker.wait_idle` exists for tests only (`runtime/worker.py`); `TickHub._fan_out` keeps a `message`
  parameter it does not use (two Theory of change stream test files assert on it,
  `core/liveness.py`); `token_day.weighted_tokens(prompt=, completion=)` keeps the older words
  (stored and public usage names keep them by design). Condition: the next change to each module.
- **Now** `run_harness(provider=…)` has no component readers. Its removal waited for the Bedrock
  route, which has shipped. Condition: the next cleanup chore.

## Model routes and model calls

### Decisions put off

- Older projects keep vectors under the old embedding profile. Re-embed them under the Cohere
  profile, or do not offer chat retrieval on them: a cost decision. Condition: a user needs chat
  retrieval on an older project.
- Model quality on the routes is partly unmeasured: Terra for the two agents, Cohere vectors for
  grouping and retrieval, and the inactive Claude route for query generation. Compare with an
  overlay route file per experiment (`POLICY_ATLAS_MODEL_ROUTE_FILE`). Condition: synthesis
  refinement for the writer and judge; none recorded for the rest.
- Model calls from a laptop stall (4 to 6% of calls wait until the client timeout, then succeed on
  a retry); the deployed apps do not. The delay sits on the laptop's side of the path; where
  exactly is not known ([bedrock-route-facts](knowledge/bedrock-route-facts.md)). No remedy is
  built. Bedrock invocation logging would show the provider side, but it stores request bodies.
  Condition: a stall is seen on a deployed app, or the DPIA (data protection impact assessment)
  allows stored bodies.
- Account-level zero data retention on Bedrock is not set: with the setting on, Bedrock refused
  every GPT-6 call, and AWS grants it for these models to an account on request. Every request
  sends `store=false` instead. Option: ask AWS for the grant, then set the account's retention
  mode and test it on one call first (one account serves production, staging and laptops).
  Condition: an owner decision, or the DPIA asks for an account-level control.
- Five options scoping judgement steps (`longlist_constrain`, `longlist_distinct`,
  `longlist_authority`, `option_profile_potential_impact`, `option_profile_ambition`) were raised
  from no reasoning to `low` with no prompt change and no live comparison, as an accepted exception
  to [prompting.md](specs/system/prompting.md). Run the comparison (answers and cost at `none`
  against `low`, on a judged set). Condition: none recorded (the assessment did not rework
  these steps).
- `extract_interventions` has a 35-second timeout on the `bedrock` route; on staging one answer
  genuinely needed longer and failed all its attempts (2 timeouts in 10,367 calls over 14 days).
  Re-size it by the rule of [ADR 0043](adr/0043-queued-ingest-document-store-sql-retrieval-step-timeouts.md)
  (twice the healthy 99th percentile) from staging traces. Condition: the timeout re-sizing after
  a week of staging data on the Responses endpoint.
- The app's internal request language is still the Chat Completions shape (messages, `tools`,
  `response_format`), and `core/openai_client.py` translates it to the Responses endpoint at the
  edge. It is a stop-gap: it kept the prompt files untouched and made the endpoint move
  provable, but features of Responses that the old shape cannot express need a special case
  each (carried reasoning is the first). Option: the app's own request types for messages, tool
  calls and results, built by every call site, with the module translating them. Condition:
  after the assessment's analyst is built, or when a second special case is needed.

### Limits in the code

- A connection dropped while a stream is being read surfaces as a raw `httpx` error, which the
  retry rule does not accept, so the "try again before the first text" rule of the chat reply and
  the planning stream covers a failure at request open only. The fix is to turn those errors into
  the SDK's connection and timeout errors in `core/openai_client.py`'s stream reader; it needs an
  `httpx` import there, which the zero-egress guard (`test_acquire_module_has_no_http_client`)
  forbids. The options scoping writer resends its own call by matching the error's class name
  (`options_scoping/reads/write.py::_stream_went_silent`); see
  [stream-silence-is-a-raw-transport-error](knowledge/stream-silence-is-a-raw-transport-error.md).
  Condition: the owner allows that module to name `httpx` exception classes.
- A tool loop has no second try with rebuilt history when the provider rejects a request that
  carries earlier turns (a 400 is not retried, so the section or chat answer fails, and the trace
  shows the rebuilt messages, not what was sent). No request was rejected in the probes or the live
  runs. Condition: a carried request is rejected on staging, or a model or route changes.
- Token counts are lost on four error paths: a section turn that ends as a malformed emission is
  logged but not added to the loop's totals; an attempt that ends cut off or refused under
  `traced_attempts` has no usage on its trace generation; a stream the provider fails
  (`response.failed`) raises an error that carries no usage; and a case-studies or introduction
  stream that completes but does not parse is logged but not added to its fallback's usage.
  Condition: run costs are reconciled against the bill.
- The one-way-in test (`tests/core/test_one_way_in.py`) checks attribute names (`.responses`,
  `.chat.completions`). Dynamic access, the SDK's generic `post`, and other SDK resources that keep
  state at the provider would pass it; nothing in the tree uses any of them. Condition: a second
  SDK surface is used, or a review finds a bypass.
- The request capture holds no request with carried turns; their
  wire form is pinned by module tests on SDK-built objects and by the live probe only. Condition: a
  carried request is rejected, or the SDK is upgraded.
- The raised steps other than the two section steps keep the timeouts they had with reasoning off
  (60 or 120 seconds on `bedrock`). Re-size each by the rule of
  [ADR 0043](adr/0043-queued-ingest-document-store-sql-retrieval-step-timeouts.md). Condition: a
  week of staging traces at the new efforts.
- The OpenAI client can raise an `AttributeError` about `__pydantic_core_schema__` on its first
  use from several threads at once; the product does not retry it. Condition: seen on staging.
- `core/limits.py`: A tier's model-call limit (`model_calls_*` in `backend.limits`) can be passed:
  each process takes the limit divided by the live processes, but never less than the tier's floor,
  and the start check against the largest process count is not built (the rule is in
  [DEPLOYMENT.md](../infra/DEPLOYMENT.md) § The limits on model calls). A process that makes a model
  call before its first count of live processes sizes itself as if alone. Condition: a limit is
  set in config; then a start check.
- `core/limits.py` (`FairLimiter`): the limiter wakes every waiting thread on each change. With ten
  runs in classify in one process that is about 430 waiting threads. Condition: the load test
  shows the process's CPU (processor) use; then one condition for each task.
- `core/output_caps.py` is read only by tests: it is kept as the one documented table of output
  caps, while the call sites' values sit in hash-pinned prompt files. Condition: the table drifts
  from the prompt files.
- `core/model_routes.py`: overlay routes may name only the two committed key variables
  (`API_KEY_ENVS`). Condition: an experiment needs a third provider.
- `evidence_search/sourcing/search_generation.py`: There is one Claude backend; the shared Converse
  plumbing stays with it. Condition: a third call site moves to Claude; then move the plumbing into
  `core/`.
- `synthesis/cache_modes.py` is a second per-step table beside the route file, imported by five
  packages; a test keeps it in step with `[steps]`. Condition: the route file's step schema changes
  next; then a `prompt_cache` key per step.
- `evidence_search/sourcing/search_generation.py`: A second cache breakpoint after run-stable
  user-message blocks is not measured; the `bedrock-claude` route's breakpoint is unmeasured; the
  Claude-direct search path reads only `cacheReadInputTokens`. Condition: a route selects a Claude
  path.

### Work to do

- Two output caps already cut answers in the measured trace window: the analyst
  (`ANALYST_MAX_OUTPUT_TOKENS`, 16,000; two baseline analyst calls cut, largest whole answer
  14,985) and the first read (`FIRST_READ_MAX_OUTPUT_TOKENS`, 24,000; one call cut). Raise both,
  with the measurement repeated. Output caps are loose safety limits: lower one only with measured
  quota evidence. Both values sit in hash-pinned prompt files, so this is deliberate prompt work.
  Condition: the next prompt task for options scoping.
- Tool-loop tidy-up: keep the carried turns inside `run_tool_loop` beside the transcript and return
  them beside the turn (the `carried` key in the turn dictionaries, `CarriedHistory` and its count
  matching then go); one helper for the two "try again before the first text" loops; one helper
  for the seven hand-opened trace generations, so request ids are recorded in one place; a neutral
  home for the loop that chat, the section writer and the options scoping analysts share
  (`run_tool_loop`), which sits in the section writer's module
  (`evidence_search/synthesis/synthesis_tools.py`). Condition: the next change to the tool loop.
- `stream_options` is a dead request key (the send module drops it; six sites still pass it).
  Removing it changes the Theory of change request builder. Condition: its owner's next change.
- Two comments in hash-pinned prompt files (`classify_prompt.py`, `iof_prompt.py`) name the SDK's
  `LengthFinishReasonError`, which no longer exists on this path (the error is `AnswerCutOff`).
  Condition: the next deliberate edit of either file.
- **Now** The `boto3` region for Cohere and Claude comes from `AWS_REGION` alone (default
  `eu-west-2`), so a shell with another region sends the EU (European Union) profiles to the wrong
  region. Read the region from the route file. Condition: the next cleanup chore.
- **Now** `scoping_backend._call` turns the trace name into the route step (`longlist:discover` to
  `longlist_discover`), so a trace rename fails at call time. Pass an explicit `step=`. Condition:
  the next cleanup chore.
- **Now** The one `Retry-After` parser (`fetch_live.retry_after_seconds`) lives in Evidence
  search, and `core/tracing.py` (`retry_after_s`) imports it from there, so a core module depends
  on a capability. Move the parser into `core`. Condition: the next cleanup chore.
- **Now** Three evaluation scripts are broken and were left so when the scripts moved to the
  shared model-call module: `scripts/evals/search/experiments/snowball_recall.py` raises when a
  reasoning effort is set; `scripts/evals/screening/checks/run_screen.py` ignores its effort
  override; `scripts/feasibility_checks/options_scoping/run_checks_2_3.py` and
  `run_extra_checks.py` pass `timeout=` and `max_retries=` to `resolve_openai_client`, which takes
  neither. Also `scripts/feasibility_checks/options_scoping/run_check_7_writing_mode.py` imports
  the old baseline prompt module, which is deleted. Fix or delete each. Condition: the next use of
  one of them.
- **Now** Dependency direction: `core/tracing.py` imports Evidence search modules for its
  `*_score_summary` renderers (about 400 lines); the options scoping and API read models import each
  other. Move the renderers into their phase modules. Condition: the next cleanup chore.

## Data model

### Decisions put off

- A `supersedes` link from a corrected re-upload to its predecessor: see
  [data-model.md](specs/system/data-model.md). Condition: the re-upload user experience is scoped.

### Limits in the code

- `evidence_search/synthesis/synthesise.py`: A quote that spans chunks writes one citation row per
  chunk. Condition: none recorded; the seam is a `citation_chunk` join table.
- `core/schema.py`: `summary_status="pending"` is allowed but never written, so "in flight" and
  "never summarised" look the same. Condition: a consumer needs the difference.
- `runtime/scoping_plan.py`: Every approved scoping plan version writes an `evidence_scope` row with
  `purpose = baseline`, also versions that never run. Condition: a retention rule is written; it
  must know these rows.
- `core/schema.py`: `task_link` is unique per task pair. Condition: the options scoping full run
  links two tasks twice.
- `evidence_search/synthesis/synthesise.py`: `synthesis_result.synthesis_provenance`,
  `counts.groups_unsectioned_by_facet` and `event_log` payloads keep the old facet key `population`
  as history. Condition: a reader of stored history needs the new key.
- `backend/alembic/`: Migrations: the next revision that changes `finding_reference_union` must
  freeze a copy of the view's SQL (structured query language) in `f1b6d3a8c2e5`, as `c7e2a9f4b1d8`
  does. Condition: that revision.

## API (application programming interface)

### Decisions put off

- Hard purge (rows, snapshots, event history): delete is an idempotent archive. See [ADR
  0024](adr/0024-web-app-architecture.md). Condition: its own gated slice.
- A task's name comes from its question at creation and never from the planner's `plan.title`.
  Writing it back is new behaviour (which write wins, and when). Condition: none recorded.
- Per-component progress is not durable: ticks are ephemeral by design. Condition: none recorded.
- Resuming a paused walk after a check-in has no per-user run-cap check. The cap applies at the
  three start surfaces, and the person's decision is already committed when the resume runs.
  Condition: none recorded.

### Limits in the code

- `api/contract/baseline.py`: The contract package imports the ledger's state and event values
  from an options scoping prompt module (`ledger_prompt.py`), against the package's own note that
  it depends on nothing but `pydantic` and the standard library (`api/contract/toc.py` already
  imports from `theory_of_change`). Condition: a change to either module; then move the values to
  a module both import.
- `api/routers/tasks.py, api/routers/projects.py`: Tasks and projects page by offset over an order
  that moves while runs write, so a row can be skipped. See [web-api.md](specs/system/web-api.md)
  (the opaque `cursor` path). Condition: cross-task listings, or a skipped row is reported.
- `api/routers/sse.py`: With event notices off (`events_notify: false` in both environments'
  config), each open event stream reads the database and checks access again every 0.4 seconds
  (`SSE_POLL_INTERVAL_SECONDS`); with them on, it reads when a notice names its task and once a
  minute. Condition: the rollout that turns notices on (see Infrastructure and deployment).
- `api/model_jobs.py`: A stored model job has no limit on how many one person or one task may have
  pending. The chat and Task Agent turns have caps; the check-in compile, plan patch, option
  design, upload, shortlist note, review and missing-paper lookup do not. The job pool is 16
  threads for each API process (`WORKERS`) with an unbounded queue. Condition: one person's jobs
  are seen to hold up others'; then a cap for each person and task.
- `api/model_jobs.py`: A model job that the lost-job sweep failed, and whose work then finishes,
  keeps its failure frame while its writes land (for example a plan edit that is saved), so the
  person sees a failure and then the result. Closing it needs each job body to check that its job
  is still pending inside its own write. Condition: seen on staging.
- `api/routers/access.py` (`may_read_task`): A deactivated person's open event stream is not ended.
  The access notice fires when `deactivated_at` changes, but the access check does not read it.
  Condition: a deactivation must take effect on open tabs at once.
- `api/app.py`: Each pooled connection has its `lock_timeout` set again (`SET lock_timeout`) when a
  checkout wants a different value than the last one. About ten idle background queries run in
  each process every 10 seconds, and the Task Agent turn lock opens a connection outside the pool
  for each turn (`api/turn_lock.py`). Condition: the load test shows connection or query pressure;
  measure first, and count the turn lock's connections in the pool budget.
- `core/tick_store.py`: A stream re-reads the ticks of the last 5 seconds on every read
  (`READ_MARGIN`), so a section's whole draft is read about ten times. Condition: tuning after the
  load test.
- `core/liveness.py`: The hub's lists (`search_queries`, `source_notes`, `claims`, `cards`) grow
  with the run, not to a cap. Condition: a run publishes thousands of items.
- `api/read_models/repository.py`: `_source_reason_maps` reads the whole task event log per request.
  Condition: event logs grow; then payload-filtered SQL.
- `api/read_models/repository.py`: Evidence and findings pages build the full task collection per
  request for a true `total_items`. The evidence (Sources) page is not paged in SQL: its title
  sort, country filter, inherited labels and status ladder are computed in Python, and the page is
  cut from the whole list (`evidence_page`). Condition: task corpora grow tenfold.
- `api/contract/read_models.py`: `DecisionOut.detail` passes the raw event payload; the client
  renders only allowlisted keys. Condition: a second consumer appears.
- `api/contract/check_ins.py`: `CheckInOut.bundle` is an open `dict`, so the generated client has no
  shape and `CheckInBundle.tsx` parses by hand. Condition: the bundle grammar settles; then a
  discriminated union per point.
- `api/body_limit.py`: The theory of change upload path allows a 15,000,000-byte body, and the
  framework reads and parses a body before the sign-in check. A request with no sign-in can
  therefore make the API hold up to about 90 MB for a moment (the firewall's rate rule limits how
  many). Condition: abuse of the path is seen, or the API's memory is cut; then a tighter firewall
  rate rule for the path, or a token check in the limiter.
- `api/contract/`: Four free-text fields have no maximum length: the task question, the project
  description, the chat title and the free-text answer at a check-in. The request size limit
  (`api/body_limit.py`, 1,000,000 bytes) bounds them. Proposed limits were 10,000, 4,000, 200 and
  10,000 characters. Condition: a check of the longest stored values in production, and a decision
  on a limit in the input boxes.
- `api/routers/runs.py, api/longlist_start.py`: The `user_capacity` refusal says "you", but the cap
  counts the task's owner ([ADR 0045](adr/0045-per-user-run-cap-task-quota-offboarding.md) § As
  built). Only the owner can start a run today. Condition: collaborators gain Start.
- `api/contract/tasks.py`: `TaskCreate.from_task_ids` allows ten links; each linked report can add
  up to 60,000 characters to every Task Agent turn. Condition: a real task needs more links; measure
  the prompt size.

### Work to do

- `api/routers/sse.py`: A `cursor=0` reconnect replays and maps the whole durable log. Open
  streams are capped at 10 for each person on each API process (`api/streams.py`,
  `STREAMS_PER_USER`), not across the deployment. Condition: event logs grow long enough that a
  replay is slow; then cap the replay.
- **Now** The planner turn takes its lock before authorisation, so a user who cannot read a task
  gets 409 or 404 depending on the owner's activity. Resolve `accessible_task(write=True)` first.
  Condition: the next cleanup chore.
- **Now** Plan-patch routes in `api/routers/task_agent.py` return `detail=str(exc)` on a 422
  (unprocessable entity), which echoes the caller's values and model names. Use the plain
  `validation_error` shape. Condition: the next cleanup chore.
- **Now** The projects list computes last activity three times (a correlated subquery, then
  `_task_counts` twice). Use one grouped CTE (common table expression). Condition: the next cleanup
  chore.
- **Now** The 409 (conflict) code lists drifted: [web-api.md](specs/system/web-api.md) omits
  `link_*`, `nothing_to_propose`, `not_included` and `toc_*`, and `frontend/src/lib/errors.ts` lacks
  `toc_*`. Add them (the spec edit goes to the owner). Condition: the next cleanup chore.
- **Now** `ReferenceOut` has no `source_id`, so the References list opens dossiers by title and can
  miss. Add the field at the read model and run `make openapi-sync`. Condition: the next cleanup
  chore.

## Frontend

### Decisions put off

- Mobile: the chat panel is hidden below the md breakpoint with no stand-in; a `?chat=` link on a
  phone shows nothing. Condition: none recorded.
- The report's reference list shows names only; institutions appear in the citation sheet and the
  dossier. Condition: readers ask for them.
- Shortlist view: the route can turn a pick into "Added by you", but the view offers only Remove on
  a pick. A "Keep" control would expose it. Condition: an owner design call.
- No leave-and-return telemetry (PostHog is the later answer) and no notification channel: the
  application sends no email by itself (notifications, receipts). Email goes out only when a person
  acts: Cognito, through SES (Simple Email Service), sends invitations and codes, and an operator
  writes and sends an email on the ops pages ([ADR
  0051](adr/0051-announcement-email-from-the-ops-server.md)). See [ADR
  0044](adr/0044-live-activity-streamed-sections-one-copy-source.md). Condition: a later task, or
  the product needs mail of its own (notifications, receipts).

### Limits in the code

- `core/tick_store.py`: The tick store keeps one draft row for each walk: the report section being
  written now. When the next section's card arrives in the same write, the last streamed text of the
  section before is not shown live; the finished section still arrives through its own event
  (`artefact.section_completed`). Condition: people notice the jump; then keep the held text until
  the next card.
- `frontend/src/api/frameBus.ts`: A Task Agent turn sent before the task stream first connects,
  which then fails before it connects, shows as "did not finish" after up to 3 minutes
  (`STREAM_RESULT_GIVE_UP_MS`) instead of its failure: the stream's first replay holds back an
  old `agent_turn.failed` frame, because a Retry reuses the turn's id. Condition: seen in use.
- `frontend/src/store/userStream.ts`: The user stream keeps a run "active" in its own map when the
  run ended while the stream was down, so that tab's stream does not close when hidden. It errs
  open. Condition: open streams per process become a cost.
- When the baseline's measure form closes while an unrelated reread of the baseline is under way,
  focus can return to the row's pencil after the user has moved on. Restore focus only when it
  rests on the page body or inside the list. Condition: a report of lost or stolen focus.
- `frontend/src/views/longlist/assessmentPresentation.ts`: An option page's Markdown export writes
  all schemes as one table (with a "Comparable because" column when there are relatives), with no
  separate "Comparable policies" part as the page shows. The scoping report and the baseline share
  one Show all / Hide all state for the task (`frontend/src/views/ArtefactOutline.tsx`). Condition:
  the owner's polish pass.
- `frontend/src/ui/brand/ChoiceRow.tsx`: a radio group built from `ChoiceRow` does not move the
  choice with the arrow keys; each choice is its own button reached with Tab. Condition: an
  accessibility pass on radio groups.
- `frontend/src/views/ArtefactView.tsx`: The "Most relevant sources" cards have an authors slot, but
  citations carry no authorships on the wire. Condition: the cards need bylines; then join the
  reference list's authorships.
- `frontend/src/views/workspace/PlanDocument.tsx`: Plan document: mid-year scope dates show as bare
  years, so the day can be neither seen nor reset. Condition: this bites; then compare against the
  stored ISO date.
- `planOverlay.ts` lists the overlay keys in three places; a new plan field must go in all three.
  Condition: a fourth list appears; then consolidate.
- A state that a user perceives is shown only through a style class in six places, so
  assistive technology cannot read it and a test can see it only by the class name:
  `AnnotatedProse` (a span is a claim only by its `citation-marker` class, and a gap bullet
  differs from an evidence bullet only by colour); `RankedBars` on the landscape view (a pending
  row has only its placeholder bar; the table has `aria-busy`, a row has nothing); `ThemesView`
  (an excluded option is shown only by grey text); `PartCard` (the settled block is the user's
  answer only by its side and rule, and the folded stepper is hidden only by classes); `RunTrace`
  (a step that still gets updates is shown only by its breathing classes). A sixth case is the
  navigation: on a page under `/tasks/<id>` the Tasks item looks current but has no `aria-current`,
  because `NavItem` (`frontend/src/ui/brand/Nav.tsx`) draws its active rule from the item's own
  `match` function and the router sets `aria-current` without it. The accessibility
  target is WCAG (Web Content Accessibility Guidelines) 2.2 AA, which does not allow a state
  shown by colour alone. The fix for each is an attribute that states the condition (for example
  `aria-busy`, `hidden`, or a `data-` state attribute), with the test moved to that attribute.
  Condition: an accessibility pass, or the next change to one of these components.
- `frontend/src/views/splash/WaitlistForm.tsx`: A person whose browser blocks `awswaf.com` cannot
  join the waitlist: the form says "The sign-up check did not load" and keeps submit disabled.
  Condition: the privacy notice gains a contact address to show next to that message (Data
  Protection Officer work).

### Work to do

- **Now** Re-run defect (seen once, not re-checked): when a re-run surfaces a new plan for review,
  the plan editor stays locked as during a run. Unlock it at the review step. Condition: the next
  cleanup chore.
- **Now** Re-run defect (seen once, not re-checked): after a re-run fails, the Result tab no longer
  reaches the earlier run's good artefact, which is intact in the database. Serve the last succeeded
  artefact when the latest run failed. Condition: the next cleanup chore.
- **Now** `GET /me` returns `task_quota.used` and `limit`, but the frontend shows only a banner at
  the limit (`QuotaBanner.tsx`). Add a running count on the new-task page or in the account menu.
  Condition: the next cleanup chore.
- **Now** Result outline: the publisher-country list cuts to the top 8 (`ArtefactOutline.tsx`), so
  the bars can sum below the total and "Not reported" takes a slot. Add a "+N more" row. Condition:
  the next cleanup chore.
- **Now** `PublicTaskShell` and `AppShell`'s public branch each build the two-tab chrome by hand.
  Extract one task nav bar. Condition: the next cleanup chore.
- **Now** Mobile pass: list pages, the splash and the Sources sub-tab strip have none ("All sources"
  clips at 390 px); the task bar is tight at exactly 768 px. Condition: the next cleanup chore.
- **Now** The popover listbox is hand-rolled in three places (`FilterSelect`, `ProjectPicker`, the
  plan document pickers); only `FilterSelect` has the keyboard model and none has type-ahead. Make
  one `frontend/src/ui/` listbox. Condition: the next cleanup chore.
- **Now** Check the bottom bar's `env(safe-area-inset-bottom)` padding on real iOS Safari (tested in
  Chromium emulation only). Condition: the next cleanup chore.
- **Now** Eyebrow labels drift in weight and size; `artefactPresentation.ts` still hard-codes
  `tracking-[0.06em]` though `tracking-label` exists. One label component or class. Condition: the
  next cleanup chore.
- **Now** A theme heading's summary overflows at 390 px when every option sits under "No theme". Add
  `min-w-0` or wrap. Condition: the next cleanup chore.
- **Now** History view: every child walk's stage events sit beside the user's own actions. Add a
  filter. Condition: the next cleanup chore.
- **Now** Shortlist view: the "could not propose" notice stays until the next walk, even after the
  user changes places by hand. Keep the walk id in the view's state. Condition: the next cleanup
  chore.
- **Now** Result: a case study's result sentence turns bold only when the committed report lands.
  Carry `result_claim_id` on `artefact.section_card`. Condition: the next cleanup chore.
- **Now** Design leftovers: the Findings table keeps its own quote fallback; the Sources table draws
  its own tick and cross icons (`CitedMark`, `VerdictMark`);
  `frontend/src/auth/DevTokenLoginPanel.tsx` keeps two raw colours (auth changes need approval).
  Condition: the next cleanup chore.
- **Now** `finishAlerts.ts` misses a run that starts and ends between two polls (`before === null`).
  Alert on the latest run's identity. Condition: the next cleanup chore.
- **Now** `hasToc` means both "a theory of change task" and "a populated, checked theory"
  (`taskResult.ts`). Use two names. Condition: the next cleanup chore.
- **Now** After a sign-in round trip the URL can show the deep link while the landing route renders
  (`history.replaceState` is invisible to the router). Navigate in `onSigninCallback` (auth changes
  need approval). Condition: the next cleanup chore.

## Accounts, organisations and administration

### Decisions put off

- Part of the admin audit trail has no durable sink. Writes through the ops pages and the
  self-signup sweep, and quota changes from the ops CLI, leave an `ops_action` row ([ADR
  0046](adr/0046-ops-service-ops-pages-self-signup-and-ops-database-login.md)). Other ops CLI
  changes (`admin grant`, enrol, `rows assign`) and the in-app admin read trace exist only in logs
  with one-month retention or in the operator's terminal. Options: a log subscription filter to long
  retention, or an `ops_action` row from every CLI command. Condition: none recorded (raised with
  the DPIA, data protection impact assessment).
- There is no user deletion and no ownership transfer; they ship together. `user deactivate` ([ADR
  0045](adr/0045-per-user-run-cap-task-quota-offboarding.md); it replaced `user offboard` in task
  066) is the removal lever: it disables the Cognito account, revokes its refresh tokens, clears the
  roles, marks the person deactivated and switches off their public task links. The person keeps
  their organisation and work (owner ruling, 2026-11-19). Two gaps stay open. An access token
  already issued works for up to 60 minutes, and since the organisation is kept it can also read
  the organisation's shared work in that window; an open progress stream stays open until its run
  ends. A `deactivated_at IS NULL` check where the public API loads the caller would close this at
  the cost of one database read per request. Erasure is two-part: the database keeps
  `email` and `display_name`, and the Cognito account is disabled, not deleted. Condition: a real
  user asks for erasure, or the 60-minute window becomes unacceptable.
- The privacy notice disagrees with the product: § 7 promises permanent deletion (database
  backups stay 7 days on staging and 35 days on production), § 3 calls the email the only
  identifier (the `sub` is one too), and § 6 does not mention the admin read. Condition: the
  notice's owner reviews it; privacy notice, erasure and data export are later work in the
  [security programme](tasks/064-security-hardening/programme.md).
- `app_user.is_admin` is a global read grade, and there are no per-organisation roles. The ops
  pages, on their own address-gated service ([ADR
  0046](adr/0046-ops-service-ops-pages-self-signup-and-ops-database-login.md)), are the operations
  surface; they give no per-organisation powers. Condition: the first need for per-organisation
  admin; that is a roles slice.
- The task quota limits how many tasks a person creates, not what a task costs. There are no spend
  caps and no per-user chat or planner turn limits. The next step is a usage table with spend per
  user ([ADR 0045](adr/0045-per-user-run-cap-task-quota-offboarding.md) § Alternatives). Condition:
  the task quota has run for a while.
- Self-signup without an operator has two ways in: a listed email domain (one today,
  `nesta.org.uk`; every address of the domain gets an account) and an invite link (one
  organisation, its cohorts and 1 to 10 email domains, for a pilot where only some people of a
  domain get access). Both work only where self-signup is on: the switch on the ops
  "Self-signup" page, or `self_signup.enabled` until an operator has used that switch
  (production starts true and staging false). Condition for another listed domain: an
  organisation wants every address to get in; an operator adds it on that page, not a deploy.
- An invite link always has a domain rule; there is no link that any address can use, and the
  public form has no visible code field. Condition: a pilot group has no common email domain.
- The domains of an invite link do not change after it is made; an operator revokes the link and
  makes a new one. Condition: operators do this often.
- A people file gives every person the same organisation and cohorts; there is no column for
  them. Condition: an operator must add people of several organisations in one go.
- A listed domain has no default cohort; an operator adds the people to a cohort by hand.
  Condition: every self-signup of a domain should land in one cohort.
- Operators get no email when a request needs a check; they look at the Waitlist page.
  Condition: requests wait too long because no one looks.
- A made-up invite code can replace a valid one on a waiting request, because the public route
  never reads a link ([ADR 0046](adr/0046-ops-service-ops-pages-self-signup-and-ops-database-login.md),
  the invite-link amendment). A request in an unlisted domain then waits until an operator
  approves it. Options: keep the first code only (a person whose link expired then cannot use a
  new one), or let the sweep remember the last code that matched a link. Condition: it happens,
  or links go to a group where this kind of mischief is likely.
- The Invite links page does not say when self-signup is off (the Self-signup and Waitlist
  pages do). With it off, an operator can still make an invite link, and a request that
  carries its code shows "waiting for the next run" for good. Condition: operators make
  links while it is off and are confused; then that page and the request's line say so.
- The self-signup switch on the ops pages replaces `self_signup.enabled` for good once an
  operator has used it; there is no "back to the configured value". The page lets an operator
  list any domain: the shape is checked and about twenty public email providers are refused,
  but not who owns the domain. Condition: an operator lists a public provider that is not on
  the list,
  or the two sources of the switch confuse a deploy.
- A request the sweep refused for good (another organisation, deactivated, refused by Cognito) is
  never tried again, also when the person sends a new, valid invite code. It shows as Check with
  no invite line, and an operator decides. Condition: operators miss such requests.
- A request from a listed domain that carries a dead code shows the link's reason ("revoked",
  "expired") on the Waitlist page for the minute before the sweep gives it the listed-domain
  account. Condition: it confuses an operator.
- Delete organisation removes the organisation's invite links only when they are revoked and
  have no uses. A link with a use is never deleted, because the request row points at it, so an
  organisation whose link made an account cannot be deleted even after its people are gone.
  Condition: an operator must delete such an organisation; then the request rows lose their link
  reference first.
- The domain table is edited from the ops CLI only (`org domain add` and `remove`), not from the
  ops pages: edits are rare and are a tenancy decision. Condition: the edits become routine.
- The ops pages do not show the `ops_action` log; an operator queries the table. Condition:
  operators ask for a page.
- Announcement email ([ADR 0051](adr/0051-announcement-email-from-the-ops-server.md)) is kept
  small: one email, sent now, to people who have an account. Not built: a send at a later time,
  saved templates, attachments, more than one picture, open and click tracking, email to people
  without an account (the waitlist), "Send an email" in the People, Cohorts and Organisations row
  menus, and a "What's new" panel in the product. Condition: operators ask for one of them; each
  is its own change.
- Bounces and complaints come only from the SES suppression list; there is no event stream for
  bounces, deliveries and temporary failures, so "Sent" means SES accepted the email. Condition:
  operators need delivery status, or the suppression list grows large (see the limit below).
- Replies to an announcement go to a shared team inbox named as Reply-To, because no address at
  the product domain receives email (see Infrastructure and deployment). Nobody replies from the
  product's own addresses. Condition: the receiving part is approved and built.
- A mail program without one-click unsubscribe may open the `List-Unsubscribe` address with a GET.
  The public route (`api/routers/email_preferences.py`) accepts only POST, so it answers 405
  (method not allowed). Not built: a GET that changes nothing and sends the browser on to the
  `/unsubscribe` page. Condition: reports of people who could not unsubscribe from their mail
  program.

### Limits in the code

- `ops/sweep.py` (`_candidates`): the query that picks requests reads every waiting request on
  each run and applies the domain, link and retry tests to all of them; no index serves the
  waiting state or the email domain. It is fast for thousands of rows. Condition: the waitlist
  holds tens of thousands of waiting requests, or a run takes seconds; then build the candidates
  from the link branch and the listed-domain branch separately, with an index for each.
- `ops/sweep.py` (`_candidates`) and `ops/commands.py` (`invite_request_reason`): the rule for
  "this request can be redeemed" exists in SQL and in Python, and `api/routers/ops.py` holds a
  third copy of "failed in the last 15 minutes" for the reason on the Waitlist page. A change to
  one must change the others. Condition: the retry rule or the link rule changes.
- `api/routers/ops.py` (`check_people_file`): the file check lives in the route module, so the
  ops CLI cannot use it. Condition: a CLI import of people is wanted.
- `api/routers/ops.py` (`create_person`): each person of a file run gets a full person answer
  that the page does not read (a few small queries for each of up to 500 people). Condition: a
  file run is slow.
- `ops/commands.py` and the `invite_link` checks: the label length and the domain count are
  plain numbers in the database checks and named constants in the commands. Condition: a limit
  changes; then change both.
- `ops/commands.py` (`create_invite_link`): a database error on the insert could carry the code
  in its message and so reach a log line. Every check runs before the insert and a code clash has
  a chance of about 1 in 31 to the power 12, so nothing reaches it today. Condition: a new
  constraint on `invite_link`; then catch the integrity error and answer without detail.
- `api/settings.py` (`public_site_url_from_env`): `PUBLIC_SITE_URL` is checked for its scheme
  only, not its host or port. The infrastructure code is its only source. Condition: a person
  sets it by hand.
- `frontend/src/ops/views/InviteLinksView.tsx`: a domain refusal is recognised by the word
  "domain" in the server's message, to mark and focus the field. Condition: the refusal words
  change; then the server sends an error code for it.
- `frontend/src/ops/OpsShell.tsx`: on a phone the tab row scrolls, but the active tab is not
  scrolled into view. Condition: operators use the pages on a phone.
- `backend/tests/ops/test_pa_ops_login.py` turns the cluster-wide `pa_ops` login on and off, so
  two of its tests on different workers can fail with "tuple concurrently updated". It passes
  alone and in most whole runs. Condition: it fails a CI run; then one worker group for the file.
- `ops/commands.py` (`reissue_temporary_password`): `user reissue` on an account that has
  signed in replaces the password but does not end sessions that are already open (a refresh
  token lasts 30 days), and it writes no row in the ops action log; the operator's AWS identity
  is in the command trace only. The command exists for addresses with no mailbox, where the
  operator and the account holder work together. Condition: a reissue is used after a suspected
  password leak, or an audit asks who reset whom; then one `AdminUserGlobalSignOut` call, as
  `user reset-app` makes, and a log row.
- `ops/cli.py` (`main`): the command line turns an `OpsError` into a `refused:` line, but a
  Cognito error from the read that checks whether an account is enabled (`_is_enabled`, used by
  `user create`, `user reset-app` and `user reissue`) reaches the operator as a Python
  traceback. Nothing is changed in that case; the message is only hard to read. Condition: an
  operator meets one; then one catch of the Cognito client error in `main`.
- Shared test accounts have an address with no mailbox, so "Forgot password" cannot work for
  them and an operator resets their password. An alias that forwards to a real mailbox would
  remove the operator. Condition: these resets become frequent.
- `runtime/inherit.py`, `options_scoping/longlist/longlist.py`, the label resolver and
  `api/read_models/repository.py`: only inherit and suggest check again that the owner can still
  read a linked source Task (`_sources_owner_reads`). The longlist build, the Task Agent context,
  the label resolver and the option-card read use every link. Material from a source that the owner
  can no longer read therefore stays in use, and readers of the linking Task see what was built from
  it. [ADR 0037](adr/0037-options-scoping-task-kind-links-and-baseline-gate.md) and [ADR
  0039](adr/0039-options-scoping-longlist-option-searches-and-option-records.md) ask for the check
  at every build. The fix is the same filter in the four readers, with one test for each that
  removes the access. Condition: before Options scoping is turned on in production, or before a
  linking Task is shared more widely than its sources.
- `api/identity.py`: Tasks from before ownership have `owner_user_id NULL`: the owner-scoped API
  cannot reach them, the admin listing shows them with no owner or organisation, and recovery is a
  manual database UPDATE. Condition: none recorded.
- `api/routers/tasks.py`: Membership moves race task creation (`creator_org_id` is a non-locking
  read); the runbook rule is to re-confirm row visibility after a move. Condition: enrolment becomes
  frequent; then a database trigger.
- `ops/commands.py`: `admin grant` refuses a subject with no organisation, so every admin is
  enrolled somewhere. Condition: an organisation-less admin is wanted; then an org-less enrol mode.
- `api/routers/sse.py`: An idle admin event stream writes one trace line each time it checks
  access: every 0.4 seconds while event notices are off, once a minute with them on. Condition: log
  cost bites; then widen the read, never drop the grain.
- `api/auth.py`: When the key cache expires, every authenticated request waits on the refresh lock
  while one thread fetches the key set (up to the 5-second HTTP timeout), at most once per 30
  seconds. Serving the cached key during the fetch would remove the wait (an auth change needs
  approval). Condition: none recorded.
- `api/routers/tasks.py`: `create_task` stamps `created_at` from the API host's clock, but the task
  quota counts by the database clock. The skew is seconds at a 365-day boundary; a database default
  would remove it (a schema change). Condition: none recorded.
- `frontend/src/ops/views/QuotaView.tsx`: The quota page finds one person by reading the whole
  people list. Condition: the list is long enough to slow the page, or a second page needs one
  person; then a single-person read route on the ops host.
- `frontend/src/ops/views/QuotaView.tsx`: The pages show the settings default ("default · n") by
  inferring it from a person with no override (`inferDefaults`). If every person has an override,
  no default shows. Condition: a page must show the default on its own, or the defaults change
  often; then a route that reports them.
- `api/routers/ops.py`: `list_people` resolves `effective_limits` once per person, and each call
  reads the person's cohorts: about three queries per person. Condition: the list reaches a few
  hundred people; then resolve the limits for the whole list in one or two grouped queries.
- `frontend/src/ops/views/RequestsView.tsx`: Bulk approve sends one request per row, and each one
  reloads every ops list. Condition: operators handle tens of requests at a time; then a
  server-side bulk route (like `people/*`), or one reload after the loop.
- `ops/announcements.py`: the sender is one background thread for each announcement, inside the
  one ops process. One lock keeps all of them together at about 10 emails a second. There is no
  supervisor and no shutdown hook. A database error ends the thread, and the rows still waiting
  stay until the operator clicks "Send to the N still waiting" or the server restarts (start-up
  resumes them). A stop during a send can leave one row "Not confirmed". The ceiling is about
  1,000 recipients and one ops task. Condition: larger lists or a second ops task; then a queue
  and a separate worker.
- `ops/announcements.py`, `api/routers/ops_announcements.py`: the test send does not take the
  10-a-second lock. It sends one email for each click of a trusted operator. Condition: the test
  send is ever automated.
- `ops/mail.py` (`SesMailer.suppressed`): the whole SES suppression list is read on every
  recipient preview, every send and every result page. AWS allows that call once a second for the
  account. Condition: thousands of entries, or several operators at once; then cache the list or
  follow the SES event stream.
- `api/routers/ops_announcements.py` (`list_announcements`): the list route returns every
  announcement with its full text and has no paging; the compose page also calls it to read the
  sender address. Condition: the history grows to hundreds of emails.
- `ops/mail.py` and `frontend/src/ops/views/announcementParts.tsx`: the text-mark rules (bold,
  italic, links) exist twice, in the server and in the preview. Tests on the same inputs keep them
  in step, not one shared file of cases. Condition: a mark is added or a rule changes.
- `ops/mail.py` (`_check`): the picture rule checks that the address starts with the site's
  `/email-images/`, not that the upload route returned that exact address. The operator is
  trusted and the text is escaped. Condition: the ops pages are opened to people who are not
  trusted operators.
- `frontend/src/ops/views/AnnouncementsView.tsx`, `AnnouncementView.tsx`: "You" in the Emails
  tables is matched by display name, because the list answers carry a name and no user id. Two
  operators with the same name both read "You". Condition: operators share a name; then add the
  user id to the answers.
- `core/uploads.py` and `api/app.py`: two places choose between an S3 bucket and the local
  folder, `store_from_env` for task uploads and the ops start-up for announcement pictures. One
  factory that takes the bucket name would serve both. Condition: a third bucket.
- `pa_ops` holds a table-wide INSERT on `app_user` (from an older migration). It can therefore
  create a new account that is already unsubscribed, or that has a chosen unsubscribe token. It
  cannot change an existing person's choice. Condition: a pass that tightens the ops login's
  grants.
- Locally there is no stand-in mailer: an ops server without the sender settings answers 503 on
  the routes that need SES (recipient preview, test, send, retry). The pages are tried against
  the frontend mock instead. Condition: someone needs the real routes locally; then a mailer that
  writes each email to a folder.
- `frontend/src/ops/ui.tsx` (`TABLE_CLASS`): the ops tables are wider than a phone screen and
  scroll sideways, so the last column starts off screen. Condition: operators use the ops pages
  on a phone.
- `api/routers/common.py`: the access rule for features (`feature_access_for`) and the quota rule
  (`effective_limits`) sit in a module that describes itself as display helpers.
  `ops/features.py` imports the rule from that router module, and `api/routers/ops_features.py`
  imports helpers with a leading underscore from `api/routers/ops.py` and calls the route function
  `list_organisations` as a helper. One module for the two rules, beside the other `api/*.py`
  helpers, would fix the first two. Condition: the next change to either rule, or a third ops
  router.
- The feature keys are plain text (`str`) in the API contracts, so the frontend's lists of keys
  are not type-checked against the backend; a test compares the display names with the keys in
  `frontend/openapi-ops.json`. Typing the keys changes the generated types. Condition: a fourth
  feature.
- `frontend/src/ops/api.ts` (`inheritedFeature`): the Manage features page works out in the
  browser what "Inherit" gives a person who has a setting of their own. It repeats the server's
  rule, and it orders cohort names by the browser's rules while the server uses the database's,
  so with two cohorts that both say on the page can name another cohort than the Current access
  panel. The value is always the same. Condition: the rule changes, or an operator reports the
  difference; then the server sends the inherited value (a new field).
- `/me` reads `feature_default` twice and the Features page three times, and the Manage features
  pages load the whole `GET /api/v1/ops/features` answer for the defaults and the order.
  `set_features` (`ops/features.py`) deletes and inserts for each changed key, and repeats the
  subject lookup and lock of `commands.set_quota`. Condition: `/me` shows in a latency measurement,
  or settings for many people at once are built.
- A save on the Manage features page or a quota page sends every field and has no version
  check. When two operators have the same subject open, the second save puts back the first
  operator's old values for the fields the second did not touch. The stored state and the
  `ops_action` rows are correct and show it. Condition: operators outside the engineering team
  work on the same subjects.
- A save that changes nothing still writes an `ops_action` row ("on → on"), for features as for
  quotas. Condition: the `ops_action` log gets a page and such rows get in the way.
- `api/routers/ops.py` (`_bulk`): the bulk routes other than the features route run a user id
  twice when the body repeats it, and no bulk route limits the length of an id (a very long
  one fails the whole request at the audit index). Only operators can send these bodies.
  Condition: a pass over the bulk routes.
- `frontend/src/ops/views/QuotaView.tsx`: a field changed while a save runs is overwritten when
  the save succeeds. The Manage features page keeps such a change. Condition: the quota page
  is next changed.
- The ops pages set features for one person, cohort or organisation at a time. Not built:
  settings for several ticked people at once, and a Features column on the People table.
  Condition: operators ask.
- The starting defaults (`features_on` in `infra/pa_config.json`) are checked when the services
  start, not when the stack is synthesised: a wrong key stops both services at deploy time. An
  infra test pins both lists. The configuration also cannot say "nothing on". Condition: the list
  is edited often, or an environment must start with every feature off.

### Work to do

- **Planned** (production release of the sign-in change, [ADR
  0049](adr/0049-authenticator-app-mfa-branded-sign-in-page-own-sign-in-address.md)) Staging requires
  an authenticator-app code (MFA, multi-factor authentication) and has the branded sign-in page on
  `auth.v3.policyatlas.uk`. The `prod` config has the same `sign_in` block (on
  `auth.policyatlas.uk`), and production gets it at its next release. Until that release an admin
  account there still reads every organisation's rows behind a password alone, an accepted risk
  ([ADR 0033](adr/0033-organisation-tenancy-and-global-admin-read.md)). Before the release: record
  the staging live checks in `docs/tasks/064d-mfa/verification.md` and send the user warning at
  least one working day ahead. Steps: `infra/DEPLOYMENT.md` § Sign-in. Condition: the next
  production release.
- **Planned** (the rest of review finding M-13) Cognito threat protection: a leaked-password block
  and risk-based sign-in checks. It needs the Plus plan (about $0.02 per monthly active user, no
  free tier). Condition: a separate approval; the app codes already stop a stolen password alone.
- The sign-in page's wording is Cognito's ("Sign in to your account."): managed login cannot change
  text. Only a sign-in page built in our app could say "Sign in to your Policy Atlas account."; it
  would put password and code handling in our code and needs a new library. Condition: the owner
  decides the wording matters enough.
- Ops commands that change Cognito (`user deactivate`, `user reactivate`, `user reset-app`) act in
  Cognito first and write their database record after; if the database write fails, the Cognito
  change stands with no audit row. Condition: an audit requirement that every operator action is
  recorded even on failure; then write a pending row first and update it.
- `user reset-app` (a lost authenticator phone) is a command-line tool only; the ops pages have no
  button for it. Condition: operators other than the engineering team handle sign-in support.
- The `amazoncognito.com` sign-in address stays beside `auth.<domain_name>`. Condition: nothing
  links to it any more (check the CSP and the SSM parameter `/policy_atlas_v3/auth/hosted_domain`);
  then remove it in its own change.
- **Planned** (the cohort follow-on task) Cohorts are built, and so is a feature that is on or off for a person, cohort
  or organisation ([ADR 0052](adr/0052-feature-access-for-people-cohorts-and-organisations.md)).
  Their follow-ons are not: versions of a feature per organisation or cohort, numbers per person and cohort (with Metabase and PostHog
  links), CSV (comma-separated values) import of a pilot with cohorts, and onboarding answers. The
  design is in the owner's explainer. Condition: that task starts.
- **Now** Confirm on staging that `AdminUserGlobalSignOut` succeeds on an account that is already
  disabled; a rerun of `user deactivate` assumes it. Condition: the next staging session.

## Infrastructure and deployment

### Decisions put off

- Bedrock uses a long-term API key owned by an IAM (identity and access management) user; AWS says
  such keys are for exploration. Replace it with short-term keys or SigV4 signing. Condition: its
  own approval-gated task.
- The VPC (virtual private cloud) runs three NAT (network address translation) instances, one per
  availability zone, not the single instance the network stack's comment describes. Condition: an
  owner call on cost against zone resilience.
- No formal SLO or SLA (service-level objective or agreement), incident process, canary deploys,
  live drift monitors or product analytics. Condition: none recorded.
- Metabase on staging has no Policy Atlas data source: direct table access would bypass the API's
  owner scoping. A follow-up needs curated views or row-level controls and a least-privilege read
  role. Condition: an approved analytics need.
- Metabase uses its own accounts (no single sign-on or embedding), and `deploy_analytics` is
  fail-closed outside staging. Condition: an authentication and product decision; production needs a
  capacity, backup and ownership review.
- The firewall log and its samples hold client addresses for one month in the account; the report
  prints them only with `--addresses`. Redacting `httpRequest.clientIp` would lose the field the
  count week needs. Condition: none recorded.
- The Content Security Policy allows `'unsafe-inline'` in `style-src`: Radix (dialogs, sheets) adds
  a `<style>` element whose content changes at run time, and a static CloudFront header cannot carry
  a nonce (a one-time value per response). Inline styles cannot run code. Condition: a Radix version
  without run-time `<style>`, or the HTML served by something other than S3 so a nonce is possible.
- The Content Security Policy has no report collector (`report-to`), so after enforce a violation is
  seen only if someone opens the browser console. Condition: a violation is missed in production;
  then `report-to` and a small endpoint that stores the reports.
- No automated browser check of the Content Security Policy (owner ruling, [ADR
  0048](adr/0048-content-security-policy-and-security-headers-on-cloudfront.md)). A Playwright test
  that serves the built app with the real header and fails on any CSP console line would catch a
  library that breaks the policy; it needs the policy string shared between infra and the frontend
  test, about half a day. Until then [DEPLOYMENT.md](../infra/DEPLOYMENT.md) § Security headers asks
  whoever adds a third-party library to rerun the manual pass. Condition: a library change breaks
  the policy unseen.
- The API's own responses carry no Content Security Policy: the backend serves them through the
  load balancer, not CloudFront. They are JSON, from which no page is built. Condition: the API
  serves a page.
- Sign-in tokens stay in `sessionStorage` with a 30-day refresh token (owner ruling, ADR 0048). A
  shorter refresh-token lifetime changes how often people sign in, which is a product decision;
  moving tokens out of `sessionStorage` is a larger change to the sign-in flow. Condition: a product
  decision on sign-in frequency.
- No address at the product domain receives email. Receiving (an MX record, the DNS entry that
  says which server takes a domain's mail; an SES receipt rule; a forwarder to the team) is
  designed in the announcements task's contract but not approved or built. Until then a reply to
  an announcement goes to the shared team inbox named as Reply-To. Condition: the owner approves
  the receiving part.
- The DMARC record (`infra/infra/components/email.py`; DMARC tells other mail servers what to do
  with email that falsely claims to come from the domain) is `p=none` with no report address: it
  blocks nothing and nobody receives reports. Condition: announcement email has run for a while
  with no delivery problems; then a report address, and later `quarantine` or `reject`.
- Announcement pictures that were added but never sent stay in the picture bucket: a sent email
  must keep its picture, and the ops role may only add objects. An unsent picture is under 1 MB.
  Condition: the bucket's size matters; then a clean-up of objects no announcement names.

### Limits in the code

- `infra/infra/components/waf.py`: one general rate rule counts an address across the API, the
  ops pages and Metabase together, and one `waf.mode` switch moves all three to block. A busy
  Metabase dashboard from one office address uses the same allowance as the product, and a
  managed rule that wrongly matches a Metabase query can only be undone by returning all three
  hosts to count. The limit was measured on API traffic only. Condition: the count week shows
  ops or Metabase traffic near the limit or matching a managed rule; then a rate rule, or a
  mode, for each host.
- `api/app.py`: the ops pages send a Content Security Policy but no `Referrer-Policy` or
  `Permissions-Policy` header (the website gets both from CloudFront). The ops host is limited
  to allowlisted addresses. Condition: the ops pages leave the allowlist.
- `.github/workflows/deploy-production.yml`: Actions runs are serialised per environment, but a
  local recovery or bootstrap can still interleave with them (parallel Alembic runs). The runbook
  asks for human coordination. Condition: unattended local operations or a second deploy system;
  then a lease and an Alembic advisory lock.
- `infra/infra/components/ingest_worker.py` sets `MAX_CONCURRENCY = 20`: embedding binds the stage
  while the Bedrock embedding quota is about 650,000 tokens a minute, and each copy holds a
  connection on the `db.t3.medium` writer. Condition: AWS raises the quota; measure queue waits and
  free connections, then raise the cap.
- `infra/infra/components/waf.py`: The WAF (web application firewall) rule exclusion list
  `COMMON_RULES_ALWAYS_COUNTED` holds one name (`SizeRestrictions_BODY`) in code. Condition: a count
  week finds a second name, or the environments need different lists; then a config key.
- `infra/infra/components/waf.py`: `GENERAL_RATE_LIMIT = 6000` comes from the busiest 5-minute
  window of all traffic, not from one address, because staging logged the load balancer's address
  until the trusted-proxy fix deployed. Condition: re-measure per address on staging (the query is
  in the firewall slice's verification record); the change is one line and a deploy.
- `scripts/deploy.sh`: A deploy does not re-attach the web ACL (access control list) after an
  emergency `disassociate-web-acl`, because CloudFormation does not see the drift; the firewall
  stays off until `associate-web-acl` is run by hand. Condition: the next change to the deploy
  script (it needs approval); then a postcondition (`aws wafv2 get-web-acl-for-resource` when
  `waf.enabled`) with a stubbed test.
- `scripts/deploy.sh`: After each deploy the script calls `/readyz` from a GitHub runner address.
  The managed rule groups skip the health paths; in block mode only the general rate rule could
  refuse the call, if the runner's address sent over 6,000 requests in 5 minutes. Condition: a
  deploy fails on that check.
- `scripts/waf_report.sh`: The firewall report reads at most 10,000 matched requests per run (the
  Logs Insights ceiling per query). Condition: a count week reaches it; then page by day.
- `ops/takeover.py` is a one-time step of the first deploy of the run queue (it moves the old
  release's waiting work into the queue and writes the `deploy_state` row). Condition: production
  has taken that release; then delete the module and its tests.
- `infra/infra/policy_atlas_stack.py`: The tracing sidecar image (`TRACING_AGENT_IMAGE`, the
  CloudWatch agent) is pinned by tag, not by digest, so a re-pushed tag changes what runs.
  Condition: the next change to the sidecar; then pin the digest.
- `worker.py`: A worker's id is its container metadata address
  (`ECS_CONTAINER_METADATA_URI_V4`), or the host name where there is none, so two workers on one
  host with no such address share an id (local set-ups only). Condition: two local workers are
  run side by side.
- Unchecked until the first staging deploy: that Bedrock accepts the key made from the task role,
  and one renewal of it; that a quoted `Environment` term in the dashboard's `SEARCH` expressions
  (`infra/infra/components/monitoring.py`) matches exactly; and a rolling deploy when the worker
  service does not exist yet. Condition: the first staging deploy with this release.

### Work to do

- **Planned** (the rollout of the run queue, [DEPLOYMENT.md](../infra/DEPLOYMENT.md) § 4) The
  new run shape ships switched off: both environments' `infra/pa_config.json` hold
  `worker_mode: in_process` (the API walks the runs; the worker service is held at 0),
  `run_resume: false` and `events_notify: false`. Until each is turned on, a restart or deploy
  ends a running walk as `interrupted` and a person must start it again, and every open event
  stream reads the database every 0.4 seconds. Before a worker service runs more than one worker,
  set `backend.limits.run_ceiling` (the stack refuses worker mode `service` with a
  `worker.max_count` above 1 and no ceiling): with no value it equals one worker's cap
  (`run_executor_max`), so a second worker would add no room. The value needs the load test
  (production's `worker.max_count` waits for it too). Condition: the staging rollout, then production.
- **Planned** (the load test) From the index plans, read on a laptop: the claim sorts every
  queued and running top-level run (its order starts with an expression no index holds);
  `ix_capr_claim_scan` and `uq_capr_one_active` overlap for reads; the user stream's first tick
  read scans `capability_run` in its join; the link-label join's row estimate is off (fine at
  today's size). Condition: decide after the load test on staging.

- **Planned** (the firewall's block switch on production, [ADR
  0047](adr/0047-waf-on-the-load-balancer-and-waitlist-captcha.md)) Staging blocks (`waf.mode:
  block`). The `prod` config also sets `waf.mode: block`, so production's first release with the
  firewall blocks at once, without a count week of its own: it relies on staging's. Do the
  deliberate pass right after that release, and keep the emergency off switch at hand
  ([DEPLOYMENT.md](../infra/DEPLOYMENT.md) § The firewall). The waitlist CAPTCHA goes on in the
  same release (`waf.captcha: true`): submit the waitlist form once in that pass, with the puzzle
  and its audio option. Condition: the staging pass in block mode shows no refused normal request.
- **Planned** (the Content Security Policy's enforce switch on production, [ADR
  0048](adr/0048-content-security-policy-and-security-headers-on-cloudfront.md)) Staging enforces
  the policy (`csp_mode: "enforce"`), on the website and the ops pages. The `prod` config also
  sets `csp_mode: "enforce"`, so production's first release with the policy enforces it at once,
  without a report-only pass of its own: it relies on staging's. Do the manual pass on the website
  and the ops pages right after that release; the rollback is `csp_mode: "report-only"` and a
  deploy ([DEPLOYMENT.md](../infra/DEPLOYMENT.md) § Security headers). Condition: the staging
  pass in enforce mode shows no Content Security Policy line apart from the deliberate one.
- **Now** The firewall has no alarms. Add an alarm on `BlockedRequests`, sent to the alarm topic
  (`infra/infra/components/alerts.py`), for the general rate rule and the managed
  groups (an infra change needs approval). Condition: the next cleanup chore.
- `infra/infra/components/alerts.py`: Alarms and cost alerts go to one email address in each
  environment, read from one Parameter Store value (`/policy_atlas_v3/alerts/email`). The topic
  makes one email subscription from it, so a list of addresses does not work, and only the
  person behind that address sees an alarm. Not built: a shared place the team can see, such as a
  Slack channel (the alarm topic can send to one through AWS's chat service, or the address can
  be a group mailbox), and more than one subscriber. Condition: more than one person is on
  call, or an alarm is missed because its one reader was away.
- **Now** The staging inspection secret's password no longer matches the database. Rotate it and
  update the secret. Condition: the next staging session.
- **Now** Owner checks after deploy: parse wall time on staging (2 CPUs), chunk quality of the XML
  route on live documents, the 60-second timeout on the long extraction and vetter steps, and saved
  Metabase questions and Langfuse filters that the renames broke (a saved Langfuse view on a
  `run:<component>` trace name now needs the `component:<component>` observation: one trace per
  run, ADR 0038 amendment). Condition: the next staging session.

## Observability (Langfuse)

### Decisions put off

- Langfuse follow-ons: prompt-registry deployment (labels, environments), retention, sampling,
  masking and access policies, and promoting traces to eval datasets. Condition: none recorded.
- Traces hold full input and output, including fabricated quotes the domain model later excludes.
  Condition: trace access widens beyond the operator; then a redaction policy.

### Limits in the code

- `runtime/agent.py`: The dev agent CLI (command-line interface) groups its traces by conversation
  id, because it mints the conversation before the task exists. Condition: CLI traces must group
  with a task.
- `core/tracing.py`: A streamed turn cut by the between-chunks timeout records no usage; Langfuse
  shows an error generation with no tokens. Condition: none recorded.
- `ops/ingest_worker.py`: The fetch function writes no OpenTelemetry span of its own (it puts the
  run's trace id on its log lines; Lambda's active tracing records each invocation in a trace of
  its own). AWS documents three ways for a function built from a container image, each a new
  package: the X-Ray SDK (`aws-xray-sdk`), Powertools for AWS Lambda, or the ADOT SDK
  (`aws-opentelemetry-distro`); the ADOT layer is for zip functions only. Condition: the owner
  approves one of them; then one span per document under the run's trace (`otel.run_trace_id`).
- `core/otel.py`: The request that starts a run and the run's root span point at each other (an
  attribute and a span link, `link_to_current`), and a child walk links to its parent's step, but
  no AWS page says whether Omni's trace view follows a span link. Condition: check on staging; if Omni does not show it, the attribute is
  the way across.
- `core/otel.py`: The span metrics come from `cloudwatch-plugin-otel` in the app. The CloudWatch
  agent can make the same kind of figures itself (`span_metrics_enabled` in its `otlp` source),
  which Omni's ECS page does not use; turning both on would count each span twice. The plugin's
  always-record sampler is not installed, because no span is sampled out. Condition: sampling is
  turned on; then wrap the sampler (`AlwaysRecordSampler`).
- `scripts/test_omni_setup.sh` (the set-up script's check against a stubbed AWS CLI) is not run
  by any `make` target or CI job. Condition: the next change to `scripts/omni_setup.sh`; then
  chain it beside `waf-report-test`.
- `infra/infra/policy_atlas_stack.py`: The API and worker task roles hold `AWSXrayWriteOnlyAccess`
  and `cloudwatch:PutMetricData` for the agent beside them, not the agent's managed policy that
  Omni's ECS page gives (`CloudWatchAgentServerPolicy`, which adds log, EC2 and Parameter Store
  rights). That the agent sends traces and metrics with these alone is not yet seen. Condition:
  the first deploy; the agent's log (stream prefix `CloudWatchAgent`) shows no `AccessDenied`.
- `core/otel.py`: One run is one trace in both Langfuse and CloudWatch, and a deep Evidence
  search run makes about 1,600 to 1,750 model calls. Neither tool documents how it shows a trace
  that size; X-Ray's own trace document limit is 100 to 500 KB. Child walks are their own traces,
  which keeps an options-scoping run's trace small. Condition: check one large run in both tools
  on staging; then decide whether a step should be a trace of its own again.
- `core/otel.py`: CloudWatch's OTLP traces endpoint refuses spans older than 14 days, so a run
  paused at a check-in for longer and then resumed writes spans that start in a trace begun more
  than 14 days before; whether Omni joins them is not known. Condition: a run resumed after 14 days.
- `core/otel.py`: Web request spans go to CloudWatch only. A model call made inside a web request
  (not in a run or a turn) therefore has no parent in Langfuse, which marks it an app root.
  Condition: none recorded.
- `core/otel.py`: With Langfuse off and CloudWatch on (the load-test copy), a model call is a
  client span with its name, step, attempt and error, but no model or tokens: Langfuse's
  generation carries those. Condition: CloudWatch-only tracing is used with real models.
- `core/feedback.py`: A feedback or correction score on a trace stored before one trace per run
  goes on that (per-step) trace, with no observation; one on a newer trace names the step
  (`step_observation`). Scores written after a trace ends reach Langfuse only, never CloudWatch.
  Condition: none recorded.
- `core/otel.py`: A run another worker takes over shows the stopped process's finished spans
  without a parent (its root and unfinished step were never sent); the new root is marked
  `policy_atlas.resumed`. Condition: none recorded.
- `model.calls_at_cap` (answers stopped at their output cap) is counted, logged and drawn on the
  dashboard, but has no alarm. Condition: cut answers are seen to cause failures; then an alarm
  on it.

### Work to do

- **Now** The theory of change consolidate call routes as `toc_merge` but its tokens land in the
  `toc_discover` component, so the walk's cost under-reports. One component per model call.
  Condition: the next cleanup chore.
- **Now** `cost_per_run.py` pages every trace to resolve a session prefix (about 40 seconds a
  session). Filter by `sessionId`. Condition: the next cleanup chore.

## Evaluations

### Work to do

- **Planned** (search ground-truth expansion) The search ground truth has 34 references with no DOI
  (digital object identifier) and no Overton id, so every recall number is scholarly recall only.
  Label `overton_id` (the gap-map rows hold about 9,500 grey-literature studies), then add the
  `overton` arm. Condition: the owner's ground-truth expansion.
- Shortlist recall as an eval measure (was the best option on the shortlist?) is not built: the
  report compares options and names no best one, so there is nothing to recall. Condition: the
  report ranks options.
- The options scoping evaluation set (`scripts/evals/options_scoping/`) covers one policy field
  (UK childhood obesity) and two options, and has run only on a laptop. Add answer keys in more
  fields, and run it on staging. Condition: the next change to the baseline or assessment prompts.
- **Now** The replay tool: running `suggest --fresh` before `longlist --fresh` on a clone makes the
  clone's options count as seeds. Reset the clone per round for the option stages. Condition: the
  next cleanup chore.

## Test suite

### Limits in the code

- `backend/tests/core/test_embeddings.py`: The pool convergence test measures the fake's timing
  (`_QuotaFakeBackend` holds 0.2 seconds). Condition: the pool changes next; then a virtual clock.
- `delete_task_data` (`tests/helpers.py`) deletes snapshots another task still references, so
  `test_longlist_routes` builds its add fixture without the link. Condition: a test needs a shared
  snapshot.
- Some tests still wait on real time, so they can fail on a loaded machine:
  `test_a_child_that_waited_past_its_deadline_in_the_pool_then_ran_inside_it_is_not_failed`
  (`tests/runtime/test_child_joins.py`, 1-second sleeps against a 1.6-second limit);
  `test_the_join_timeout_marks_stragglers_interrupted`,
  `test_a_walk_that_ends_before_its_join_interrupts_its_children` and
  `test_the_classify_slots_bound_every_walk_together` (`tests/runtime/test_option_search.py`);
  and two that wait on a 1-second limit. Condition: one fails on CI (continuous integration); then
  a clock the test controls.
- Cut-and-run-again tests (a walk cut at a named point, then run again, must match a run never
  cut): the Theory of change item-search fan-outs have no cut test of their own; the option
  assessment fan-out cut runs only in the full gate (marked `slow`); and the matrices that cut a
  step "in its calls" do not count model calls. Condition: a resume fault is found in one of these
  places.
- A migration round trip below the ops-role revision (`c6d4e2f1a9b8`) runs `DROP ROLE pa_ops`. On
  a fresh database server shared with a second test suite, that can break the other suite.
  Condition: it is seen.
- `backend/tests/api/test_longlist_turns.py`:
  `test_other_with_nothing_pending_says_what_the_chat_can_do` sends "Assess the options for me"
  with a stubbed "other" sort. It passes, but the chat can now assess, so the test's message no
  longer matches what the chat can do. Condition: the next change to that file.

### Work to do

- `scripts/fixed_questions.py` has no test against the Task Agent route's streamed reply; it went
  stale once without notice. Condition: the script is next changed, or it fails again.
- **Now** `test_option_search.py`: a thread-join test stalls at 0% CPU under load and has cost
  40-minute CI (continuous integration) runs. Put a timeout on that join, and capture a stack dump
  (`pytest -o faulthandler_timeout=110`) if it recurs. Condition: the next cleanup chore.
- **Now** Older migration round-trip tests (`test_screen_step_rename_migration`,
  `test_search_migration`, `test_synthesis_refinement_migration`, `test_schema`'s downgrade) still
  churn columns on a long-lived database. Move them to the scratch-database pattern. Condition: the
  next cleanup chore.
- **Now** Worker test databases (`policy_atlas_test_gw<N>_<pid>`) survive a hard kill. Sweep names
  whose process is dead at suite start. Condition: the next cleanup chore.
- **Now** Test helpers: an IOF record factory beside `make_icf_wire_record`, one shared fake
  Langfuse, and a `capturing_fetch` factory. Condition: the next cleanup chore.
- **Now** Add a race test: Start against an older approved plan while a newer planning turn is
  pending (Start is disabled while a turn streams). Condition: the next cleanup chore.
- **Now** A router replacement can ask for a same-generation `screen_full` re-screen, which halts
  the batch (`ScreenSupersessionError`). Pin a test and decide the partial-batch rule. Condition:
  the next cleanup chore.
- **Now** The frontend mirrors the screening caps (`SCREENING_CRITERION_MAX` and others) with no
  cross-language test. Add one. Condition: the next cleanup chore.
- **Now** Theory of change write and upload routes lack the same-organisation colleague case. One
  parametrised matrix over the router's write routes. Condition: the next cleanup chore.
- **Now** Six test files pin the number of tables (`test_embeddings`, `test_appraise`,
  `test_classify`, `test_screen`, `test_acquire`, `test_ingest_full_text`), and the fast lane
  leaves the last one out. One shared count, or one test. Condition: the next cleanup chore.
- **Now** `tests/api/test_tasks_router.py`: several tests commit runs and scopes and do not
  remove them. Only the screening rows have caused a failure in another file so far (and are
  now removed). Condition: the next cleanup chore.
- **Now** `scripts/ops_e2e_local.sh` has no feature section (a default, a setting on a cohort,
  a refused and an accepted creation, the audit rows). Condition: the next cleanup chore.
- The ops mock (`frontend/src/ops/mock`) gives fixed "people with access" counts that follow
  only the default, so no frontend test sees a count change after a setting. The backend route
  test covers the counts. Condition: the Features page gains logic that depends on the counts.
- **Now** The mock API (`frontend/src/mock/api.ts`) has no public mode and covers project mutations
  only in part. Condition: the next cleanup chore.

## Agent harness and repository tooling

### Work to do

- **Now** Repository-root `scripts/*.py` are outside mypy (`backend/pyproject.toml` checks `src` and
  `tests`). Add `scripts/` or move long-lived scripts under `backend/src/policy_atlas/ops/`.
  Condition: the next cleanup chore.
- **Now** Stale text in pinned prompt files: `agent_prompt.py`'s docstring cites `planner_prompt.py`
  and `planner_v5`; `task_agent_toc_prompt.py` says "Suggestions, above the canvas". Condition:
  the next deliberate re-pin (lead-only).

## Proposed for removal

The owner rules on each. Delete an entry here when the owner agrees; move it back to its section if the owner keeps it.

- **Drop?** Evidence search: search and acquisition — Acquired sources do not record which query
  found them, so relevance per query cannot be derived. Fix in acquire (a set of queries per source;
  a schema change). Condition: search tuning work starts.
- **Drop?** Evidence search: screening, classification and appraisal — No automatic sweep re-runs
  failed screen or extract rows; a new run retries them. Condition: failure rates make manual
  re-runs a burden.
- **Drop?** Evidence search: grouping and themes — Grouping-quality evals: quality bars, adversarial
  corpora, negative-rule adherence, `FACET_VALUE_CAP` calibration and a two-scopes-one-task coverage
  fixture. Condition: none recorded.
- **Drop?** Task Agent, plans and steering — A refactor of about 12 duplicated sites in `runner.py`,
  `steering.py` and `steering_triggers.py` (retry loops, state rebuilds, boundary-handler twins,
  trigger ladders) that must change in lockstep. Condition: none recorded.
- **Drop?** Task Agent, plans and steering — The dev CLI (command-line interface) re-prints the
  stale check-in line on every re-presentation. Condition: none recorded.
- **Drop?** Frontend — The bottom bar's last tab sits flush against the 390 px edge on first paint
  (declined as cosmetic). Condition: none recorded.
- **Drop?** Accounts, organisations and administration — Nothing detects an email changed in
  Cognito; `user resync --email` is manual. Condition: none recorded.
- **Drop?** Evaluations — Rerank-quality evals (deterministic against model reranking; listwise
  ordering). Select runs only at standard and deep depth. Condition: none recorded.
- **Drop?** Evaluations — Extraction-quality evals (finding-level ground truth) and a probe of
  planner narrowing across phrasings. No stored run had extraction. Condition: none recorded.
- **Drop?** Evaluations — Measure the survivorship skew: abstract-only documents cannot be ejected
  after stage 1. Condition: none recorded.
- **Drop?** Evaluations — Thumbs feedback as Langfuse scores (the gold-set seam). Condition: none
  recorded.
- **Drop?** Evaluations — Gate sort checks: mixed utterances against the gate sort. Condition:
  none recorded.
- **Drop?** Evaluations — Read the feature rule on the whole tuning set with a from-scratch replay
  (a clone with its option rows dropped). Condition: none recorded.
- **Drop?** Evaluations — Upload `scripts/evals/search/results/cache/` (about 25 MB) to S3; today
  `--refresh` is the only recovery and Consensus bills every call. Condition: the results are cited.
- **Drop?** Evaluations — A ranking-stability test (about USD 0.50 per review per repeat).
  Condition: a recall difference of a point or two must be told from noise.
- **Drop?** Evaluations — Seminal-decile recall as a Langfuse score. Condition: the ground truth
  carries citation counts per reference.
- **Drop?** Evaluations — Theory of change evals E1, E2 and E6 did not run (the ground-truth and
  plausibility evals did). Condition: none recorded.
- **Drop?** Test suite — Race tests with barriers for the theory of change compare-and-apply
  (row-revision unit tests cover it). Condition: none recorded.
- **Drop?** Test suite —
  `test_admin_leg.py::test_administrator_reads_a_null_organisation_row_and_an_ownerless_one` failed
  once on a polluted baseline. Condition: it recurs.
- **Drop?** Test suite — An OS-level (operating system) CI egress guard such as `unshare -n`; the
  socket-deny guard and the import guard stand. Condition: none recorded.

## Measured facts (to move to the knowledge bundle)

- Evidence search: search and acquisition — Search recall baselines: one Semantic Scholar snippet
  search reached 18.1% recall at the 1,000-result ceiling, above the pipeline's deep depth (15.3%).
  One plain Consensus search beat the rapid depth; one plain OpenAlex search fell below it.
- Evidence search: search and acquisition — Provider-written abstracts: 32 to 52% of "abstracts" are
  machine summaries. OpenAlex returned nothing for 27 to 47 of 50 to 60 generated option-search
  queries.
- Evidence search: grouping and themes — Grouping on live corpora: a 206-document corpus hit an
  `APITimeoutError` batch failure and an 85-document corpus failed discovery twice
  (`InvalidDiscoveryOutput`) before a 60-document pass worked. Retry caps and batch sizes are
  calibration targets.
- Evidence search: synthesis and retrieval — Synthesis timing on one 9-section baseline: 180 seconds
  wall, 170 in model calls (write turns 110, judge 30, read 22, proposal and repairs 7). Only about
  30% of emitted output is prose. Rapid baselines cited 2 to 15 sources.
- Evidence search: synthesis and retrieval — Citation funnel on one report run: 100 candidates, 59
  screened relevant, 53 appraised, 17 ever returned to the writer, 12 cited. Other runs cite 7 to 12
  documents whatever the corpus (36 to 81 relevant). The writer stopped after 2 of its 6 turns on
  every section; select is not the cause. Query recipe: `synthesis_result.blocks → block →
  annotation → citation → chunk → task_source_snapshot`.
- Evidence search: synthesis and retrieval — Per-claim judge filtering (experiment E9):
  deterministic quote, number and negation checks catch 8 of 26 unsupported claims with 82 false
  flags; skipping whole judge calls saves 8% of tokens; per-claim filtering removes about 41% of
  chunk text at 2% false passes; two judges disagree on 13% of claims.
- Evidence search: synthesis and retrieval — Low-effort judge (experiment E3): half the wall per
  call (11.5 to 5.4 seconds) at 0.8 times the cost; 91.7% agreement with the medium judge (8% of
  claims flip run to run); 26 claims marked unsupported against 33 and 28 for two medium runs; 3
  real attribution catches missed in 157 claims.
- Evidence search: synthesis and retrieval — `unspanned_assertions` counts from before and after the
  span-map precision fixes are not comparable; re-baseline the metric.
- Options scoping — Of 210 generated option-search queries on three tasks, none names a country, but
  27 (13%) use UK institution words from the designs ("local authority", "NHS", "DWP"). Look again
  if option searches read too UK-heavy.
- Options scoping — The authority label is doubtful where a council has a part but not the whole
  (NHS commissioning, school food enforcement).
- Task Agent, plans and steering — Prompt caching on Task Agent turns: from the third turn on, 8,960
  of about 10,700 prompt tokens were served from the provider's cache (the system prompt and linked
  block).
- Model routes and model calls — Stalled model calls are a laptop-side effect. From a laptop, 4 to
  6% of calls returned nothing until the client timeout (both endpoints alike: 6, 7 and 4 stalls
  in 300 calls for each arm); Bedrock had finished each stalled call in 2 to 8 seconds, and the
  stalls came in bursts across every open connection. Over 14 days production had 0 timeouts in
  7,919 calls and staging 2 in 10,367. An earlier entry here blamed the provider; that was wrong.
- Evaluations — Screening eval seed: the V2 baseline (13,740 documents; recall 0.836, precision
  0.634, work saved over sampling at 95% recall 0.187; recall 0.400 on hard corpora). Every deep run
  stores stage-1 and stage-2 label pairs. First calibration question: should a no-information
  document sit at the corpus base rate instead of 0.5?
- Evaluations — Search eval sources to reuse: PaperFindingBench, SYNERGY, CODEC policy topics, a
  Campbell, 3ie and EPPI golden dataset, OpenAlex `sample` with `seed`, AstaBench cost-normalised
  scoring and MetaSyn stage-attributed metrics. The screen judge's quality is the search's biggest
  unmeasured dependency ([ADR 0012](adr/0012-depth-graded-agentic-search.md)).
