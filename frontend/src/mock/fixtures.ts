import type { components } from "../api/gen/types";
import { TASK } from "../lib/vocabulary";

export const MOCK_TASK_ID = "0d91c2e7-9b9b-4f4d-bd20-1f6819fb3425";
export const MOCK_RUN_ID = "7b40cc12-c3a7-4457-92fc-23d15a26d433";
export const MOCK_CHECK_IN_ID = "4c1acbe7-c4a1-4e0b-8d5a-bb25ea2ef634";
export const MOCK_PLAN_ID = "80000000-0000-4000-8000-000000000001";
export const MOCK_TASK_AGENT_CONVERSATION_ID = "50000000-0000-4000-8000-000000000001";
export const MOCK_PROJECT_ID = "60000000-0000-4000-8000-000000000001";
const MOCK_ORGANISATION_ID = "90000000-0000-4000-8000-000000000001";

const now = "2026-07-21T09:30:00Z";

type StageKey = components["schemas"]["StageStartedFrame"]["stage"];

/**
 * The server's stage copy, copied from `api/stage_vocabulary.py`
 * (`STAGE_PRESENTATION`, `STAGE_ROW`). There is no runtime import across the
 * boundary, so a change there is made here by hand.
 */
export const STAGE_PRESENTATION: Record<StageKey, readonly [label: string, blurb: string]> = {
  acquire: ["Searching", "Querying the databases and collecting candidates."],
  screen: ["Screening", "Reading each abstract against the question."],
  classify: ["Classifying", "Labelling each source by its evidence type."],
  appraise: ["Classifying", "Scoring how much weight each source can bear."],
  ingest: ["Collecting the full texts", "Fetching each full text and making it searchable."],
  characterise: ["Mapping", "What the evidence covers, and where it is thin."],
  select: ["Shortlisting", "The strongest, most varied set for close reading."],
  extract: ["Extracting findings", "Each finding is pulled out with its exact quote."],
  group: ["Grouping findings", "Findings that answer the same question, together."],
  synthesise: ["Writing", "A cited report, checked claim by claim."],
  inherit: ["Reading the linked search", "Its documents and report join this task."],
  suggest: ["Suggesting options", "From your plan, the baseline and any linked report."],
  option_searches: ["Searching for each option", "One search per option."],
  extract_interventions: ["Reading the abstracts", "Which interventions each source covers."],
  longlist: ["Clustering into options", "Sources grouped into options. Options may be combined or added."],
  longlist_status: ["Checking what is in place", "Each option against the measures already in place."],
  option_profile: ["Estimating what each option would take", "Cost, time, workforce and who decides, for each option."],
  constrain: ["Applying your constraints", "Each option checked against the plan's limits."],
  theme: ["Grouping into themes", "Included options grouped into themes."],
  shortlist: ["Shortlisting", "Proposing options for close reading."],
  baseline_search_plan: ["Planning the searches", "Searches for each department, nation and tier of government."],
  first_read: ["Reading the documents", "Notes on every document that passed the screen."],
  measures_ledger: ["Listing the measures", "What governments have done, decided or announced, with dates."],
  baseline_analysts: ["Analysing", "The problem, its causes, what is in place and what is contested."],
  baseline_write: ["Writing the baseline", "Each sentence checked against its source."],
  toc_draft: ["Drafting the theory", "Boxes, connections and pathways from the plan."],
  toc_read: ["Reading your diagram", "Boxes, connections and pathways from your diagram."],
  toc_item_searches: ["Searching for each connection", "One search per connection."],
  toc_select: ["Screening", "Reading each abstract against its connection."],
  toc_discover: ["Looking for other routes", "Routes in the evidence the theory does not show."],
  toc_merge: ["Merging similar steps", "Boxes and pathways that say the same thing, folded together."],
  toc_search_new: ["Searching for the new connections", "One search per connection that discovery added."],
  toc_new_link_searches: ["Searching for the new connections", "One search per connection that discovery added."],
  toc_judge: ["Judging the evidence", "Each document against its connection."],
  toc_search_again: ["Searching again for thin connections", "A second search, in the words of the research."],
  toc_retry_searches: ["Searching again for thin connections", "A second search, in the words of the research."],
  toc_figures: ["Finding the size of change", "The figures each document reports."],
  toc_choose: ["Choosing pathways", "The best-evidenced routes kept."],
  toc_summarise: ["Writing titles and summaries", "Plain titles and one sentence per connection."],
  toc_report: ["Writing the report", "The report, as it is written."],
  option_assessments: ["Assessing each option", "One close reading for each option, a few at a time."],
  assess_options: ["Assessing each option", "One close reading for each option, a few at a time."],
  scoping_report: ["Writing the report", "The assessed options compared."],
  option_search_plan: ["Planning the searches", "Searches for the option's effects, schemes, setting, delivery, critics and relatives."],
  option_screen: ["Screening", "Reading each abstract against the option."],
  scheme_ledger: ["Listing the schemes", "Each place and period where the option or a relative was tried."],
  option_map: ["Mapping the evidence", "What the option's documents cover."],
  option_analysts: ["Analysing", "Six questions about the option, each answered from the documents."],
  option_claims: ["Weighing each step", "Each step of how the option would work, against the evidence."],
  page_write: ["Writing the page", "Each sentence checked against its source."],
  option_preferences: ["Checking your preferences", "The option against each preference in the plan."],
};

/** The server's `STAGE_COUNTS`: the done row's counts, each
 *  with its noun, copied here so the mock's frames carry what the server's do. */
export const STAGE_COUNTS: Record<StageKey, ReadonlyArray<readonly [string, string]>> = {
  acquire: [["acquired", "found"]],
  screen: [["relevant", "relevant"]],
  classify: [["classified", "classified"]],
  appraise: [],
  ingest: [["ingested", "collected"]],
  characterise: [["theme_count", "themes"]],
  select: [["selected_count", "selected"]],
  extract: [["finding_count", "findings"]],
  group: [["group_count", "groups"]],
  synthesise: [["section_count", "sections"]],
  inherit: [["documents", "documents"]],
  suggest: [["suggested", "suggested"]],
  option_searches: [["total", "searches"], ["sources", "sources"]],
  extract_interventions: [["documents", "abstracts"]],
  longlist: [["options", "options"]],
  longlist_status: [["marked", "marked"]],
  option_profile: [["profiled", "profiled"]],
  constrain: [["excluded", "excluded"]],
  theme: [["themes", "themes"]],
  shortlist: [["shortlisted", "shortlisted"]],
  baseline_search_plan: [["queries", "searches"]],
  first_read: [["read", "read"]],
  measures_ledger: [["measures", "measures"]],
  baseline_analysts: [["papers", "papers"]],
  baseline_write: [["section_count", "sections"]],
  toc_draft: [["boxes", "boxes"], ["links", "connections"], ["pathways", "pathways"]],
  toc_read: [["boxes", "boxes"], ["links", "connections"], ["pathways", "pathways"]],
  toc_item_searches: [["total", "searches"], ["sources", "found"]],
  toc_select: [["screened", "read"], ["relevant", "relevant"]],
  toc_discover: [["accepted", "routes found"]],
  toc_merge: [["merged", "merged"]],
  toc_search_new: [["links", "connections"]],
  toc_new_link_searches: [["total", "searches"], ["sources", "found"]],
  toc_judge: [["judgements", "judged"], ["test_them", "test them"]],
  toc_search_again: [["links", "connections"], ["judgements", "judged"]],
  toc_retry_searches: [["total", "searches"], ["sources", "found"]],
  toc_figures: [["figures", "figures"]],
  toc_choose: [["kept", "kept"], ["set_aside", "set aside"]],
  toc_summarise: [],
  toc_report: [],
  option_assessments: [["total", "options"]],
  assess_options: [["assessed", "assessed"], ["failed", "failed"]],
  scoping_report: [["written", "written"]],
  option_search_plan: [["queries", "searches"]],
  option_screen: [["relevant", "relevant"]],
  scheme_ledger: [["schemes", "schemes"]],
  option_map: [["themes", "themes"]],
  option_analysts: [["papers", "papers"]],
  option_claims: [["claims", "claims"]],
  page_write: [["section_count", "sections"]],
  option_preferences: [["checked", "checked"]],
};

/** The card row each stage belongs to: classify and appraise share one row;
 *  search and screen are two rows. */
export const STAGE_ROW: Record<StageKey, string> = {
  acquire: "search",
  screen: "screen",
  classify: "categorise",
  appraise: "categorise",
  ingest: "ingest",
  characterise: "characterise",
  select: "select",
  extract: "extract",
  group: "group",
  synthesise: "synthesise",
  inherit: "inherit",
  suggest: "suggest",
  option_searches: "option_searches",
  extract_interventions: "extract_interventions",
  longlist: "longlist",
  longlist_status: "longlist_status",
  option_profile: "option_profile",
  constrain: "constrain",
  theme: "theme",
  shortlist: "shortlist",
  baseline_search_plan: "baseline_search_plan",
  first_read: "first_read",
  measures_ledger: "measures_ledger",
  baseline_analysts: "baseline_analysts",
  baseline_write: "baseline_write",
  toc_draft: "toc_draft",
  toc_read: "toc_read",
  toc_item_searches: "toc_item_searches",
  toc_select: "toc_select",
  toc_discover: "toc_discover",
  toc_merge: "toc_merge",
  toc_search_new: "toc_search_new",
  toc_new_link_searches: "toc_search_new",
  toc_judge: "toc_judge",
  toc_search_again: "toc_search_again",
  toc_retry_searches: "toc_search_again",
  toc_figures: "toc_figures",
  toc_choose: "toc_choose",
  toc_summarise: "toc_summarise",
  toc_report: "toc_report",
  option_assessments: "assess_options",
  assess_options: "assess_options",
  scoping_report: "scoping_report",
  option_search_plan: "option_search_plan",
  option_screen: "option_screen",
  scheme_ledger: "scheme_ledger",
  option_map: "option_map",
  option_analysts: "option_analysts",
  option_claims: "option_claims",
  page_write: "page_write",
  option_preferences: "option_preferences",
};

/** One plan step in the server's words: its label, blurb and row. */
function planStep(stage: StageKey): components["schemas"]["PlanStep"] {
  const [label, blurb] = STAGE_PRESENTATION[stage];
  return { stage, label, blurb, row: STAGE_ROW[stage] };
}

// The mock task starts with NO run (`latest_run: null`): the 027 journey
// begins at the plan pane, not mid-analysis. `mock/api.ts` mutates
// `latest_run` in place once a run actually starts, so every read of this
// object stays consistent with the scripted run state.
export const mockTask: components["schemas"]["TaskOut"] = {
  task_id: MOCK_TASK_ID,
  name: "Healthier childhoods in Tower Hamlets",
  question: "Which local policy approaches reduce childhood obesity for primary-school children, and under what conditions?",
  status: "active",
  created_at: "2026-07-18T09:00:00Z",
  updated_at: now,
  archived_at: null,
  latest_run: null,
  // The mock signs in as the row's owner, so `is_owner` is
  // true and every affordance stays live; the org journeys the switcher needs
  // arrive with the mock's `/me` and project routes.
  visibility: "org",
  is_owner: true,
  owner_display: "Ada Lovelace",
  // Public sharing: the mock's task starts unshared, read at the
  // full grade — mock mode signs in as the owner.
  is_public: false,
  access: "full",
  // Assigned to `mockProject` below so `GET /tasks?project_id=` has a
  // real member to return (membership is a list, ADR 0032).
  project_ids: [MOCK_PROJECT_ID],
  // The kind of work. The mock's task is an Evidence search; a
  // scoping task is created through the mock's `POST /tasks`.
  capability: "evidence_search",
  links: [],
  // What exists and what is active. No walk, no longlist yet.
  active_run: null,
  has_longlist: false,
  awaiting_shortlist_review: false,
};

/**
 * The rest of the mock's task list, so the Tasks page has
 * more than one page (50 a page) and "Show more" shows. Fifty-five are the
 * signed-in owner's, six a colleague's (Organisation only), three archived
 * (the archived filter). All older than `mockTask`, which stays first. Only
 * their rows are served: opening one reads its row and nothing else.
 */
const OTHER_TASK_TOPICS = [
  "School streets and air quality",
  "Free school meals auto-enrolment",
  "Holiday activities and food",
  "Sugar levy reinvestment",
  "Healthy start voucher uptake",
  "Takeaway planning restrictions",
  "Family hubs and early years",
  "Active travel to secondary school",
];
export const mockOtherTasks: components["schemas"]["TaskOut"][] = Array.from({ length: 64 }, (_, index) => {
  const colleague = index >= 55 && index < 61;
  const archived = index >= 61;
  const day = new Date(Date.UTC(2026, 6, 17) - index * 86_400_000).toISOString();
  return {
    task_id: `20000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`,
    name: `${OTHER_TASK_TOPICS[index % OTHER_TASK_TOPICS.length]} ${Math.floor(index / OTHER_TASK_TOPICS.length) + 1}`,
    question: null,
    status: archived ? "archived" : "active",
    created_at: day,
    updated_at: day,
    archived_at: archived ? day : null,
    latest_run: null,
    visibility: "org",
    is_owner: !colleague,
    owner_display: colleague ? "Grace Hopper" : "Ada Lovelace",
    is_public: false,
    access: "full",
    project_ids: [],
    capability: "evidence_search",
    links: [],
    active_run: null,
    has_longlist: false,
    awaiting_shortlist_review: false,
  };
});

/** A finished Evidence search in the mock project: the New page's
 *  "Evidence search to start from" offers only these, so the scoping journey
 *  can link one. Listed with the other tasks and readable by id. */
export const MOCK_LINKABLE_SEARCH_ID = "30000000-0000-4000-8000-000000000001";
export const MOCK_LINKABLE_SEARCH_NAME = "Youth employment programmes: what works";
mockOtherTasks.unshift({
  task_id: MOCK_LINKABLE_SEARCH_ID,
  name: MOCK_LINKABLE_SEARCH_NAME,
  question: "Which programmes help young people not in education, employment or training into work?",
  status: "active",
  created_at: "2026-07-16T09:00:00Z",
  updated_at: "2026-07-16T11:30:00Z",
  archived_at: null,
  latest_run: {
    capability_run_id: "30000000-0000-4000-8000-0000000000a1",
    status: "succeeded",
    started_at: "2026-07-16T09:05:00Z",
    ended_at: "2026-07-16T11:30:00Z",
    first_claimed_at: "2026-07-16T09:05:00Z",
    stage: null,
    stage_label: null,
    waiting_reason: null,
    end_reason: null,
  },
  visibility: "org",
  is_owner: true,
  owner_display: "Ada Lovelace",
  is_public: false,
  access: "full",
  project_ids: [MOCK_PROJECT_ID],
  capability: "evidence_search",
  links: [],
  active_run: null,
  has_longlist: false,
  awaiting_shortlist_review: false,
});

/** The one project the mock serves. `task_count`
 *  mirrors the real read model's own derivation (never cached on the row) —
 *  it counts `mockTask` and the finished search a scoping task can start
 *  from. */
export const mockProject: components["schemas"]["ProjectOut"] = {
  project_id: MOCK_PROJECT_ID,
  name: "Child health, Tower Hamlets",
  description: `${TASK.many} assessing childhood health policy levers for the borough.`,
  created_at: "2026-07-15T09:00:00Z",
  task_count: 2,
  visibility: "org",
  is_owner: true,
  owner_display: "Ada Lovelace",
  archived_at: null,
  // Its newest member's update, or its own creation.
  last_activity_at: "2026-07-15T09:00:00Z",
  // Its tasks in no other project, which archiving it archives;
  // the mock serves the live count.
  solo_task_count: 2,
};

/**
 * `GET /api/v1/me` fixtures. `mockMeUnenrolled` is the
 * mock's default identity — dark launch: an unenrolled caller (`organisation:
 * null`) so the switcher and every org-scoped affordance stay hidden and
 * a mock journey sees no organisation until a test opts into
 * `mockMeEnrolled` via `setMockMe` (`mock/api.ts`). Both have every feature
 * on, so the mock journeys can start each kind of task.
 */
const mockFeaturesAllOn: components["schemas"]["FeatureOut"][] = [
  { key: "evidence_search", enabled: true },
  { key: "options_scoping", enabled: true },
  { key: "theory_of_change", enabled: true },
];

export const mockMeUnenrolled: components["schemas"]["MeOut"] = {
  user_id: "mock-policy-lead",
  display_name: "Ada Lovelace",
  email: null,
  organisation: null,
  is_admin: false,
  task_quota: { used: 3, limit: 50 },
  features: mockFeaturesAllOn,
  labs: false,
};

export const mockMeEnrolled: components["schemas"]["MeOut"] = {
  user_id: "mock-policy-lead",
  display_name: "Ada Lovelace",
  email: "ada.lovelace@example.gov.uk",
  organisation: { org_id: MOCK_ORGANISATION_ID, name: "Department for Local Growth" },
  is_admin: false,
  task_quota: { used: 3, limit: 50 },
  features: mockFeaturesAllOn,
  labs: false,
};

export const mockFunnel: components["schemas"]["FunnelOut"] = {
  found: 128,
  screened_out: 82,
  relevant: 46,
  quality_checked: 31,
  read_in_full: 29,
  selected: 18,
  findings: 34,
  // The report's three references (`mockArtefact.references`), so the
  // method's Cited row, the facts line and the References agree.
  cited: 3,
};

export const MOCK_THEME_ID_SCHOOL_FOOD = "30000000-0000-4000-8000-000000000001";
export const MOCK_THEME_ID_ACTIVE_TRAVEL = "30000000-0000-4000-8000-000000000002";
export const MOCK_THEME_ID_HIGH_STREETS = "30000000-0000-4000-8000-000000000003";

/** Every landscape distribution totals 46: the screened-in, not found, count.
 *  "Family support" carries no `theme_id` on purpose — a legacy
 *  characterisation predating 028 strand 8, which the sources theme filter
 *  must omit rather than offer a selection that can never round-trip. */
export const mockLandscape: components["schemas"]["LandscapeOut"] = {
  evidence_types: {
    "Systematic Review and Meta-Analysis": 20,
    "Observational Research Studies": 14,
    "Policy Syntheses & Guidance Documents": 12,
  },
  years: { "2019": 6, "2020": 7, "2021": 9, "2022": 10, "2023": 8, "2024": 6 },
  themes: [
    { name: "School food environments", size: 19, description: "Meal standards, free breakfast, and food access.", theme_id: MOCK_THEME_ID_SCHOOL_FOOD },
    { name: "Active travel", size: 15, description: "Safer walking and cycling for the school journey.", theme_id: MOCK_THEME_ID_ACTIVE_TRAVEL },
    { name: "Family support", size: 6, description: "Affordable cooking and community referral support." },
    // The four themes the live `characterise.themes`
    // frame names, in its order, so the handover neither reorders nor drops one.
    { name: "Healthy high streets", size: 6, description: "Food outlets and advertising around schools.", theme_id: MOCK_THEME_ID_HIGH_STREETS },
  ],
  // Publisher countries by the one name the server gives them:
  // each row links to All sources filtered by that value, and the
  // mock sources carry the same countries.
  geographies: { "United Kingdom": 30, "United States": 8, Netherlands: 3, "Not reported": 5 },
};

export const mockEvidence: components["schemas"]["EvidenceItemOut"][] = [
  { source_id: "10000000-0000-4000-8000-000000000001", title: "Childhood obesity prevention in urban primary schools", year: 2024, venue: "Public Health Nutrition", origin: "OpenAlex", status: "found", cited: false, read_in_full: false, abstract: "A cluster trial of classroom activity and school-meal changes in urban primary schools, measuring BMI z-score over two years.", abstract_source: "provider", full_text_status: "not_attempted", country: "United States" },
  { source_id: "10000000-0000-4000-8000-000000000002", title: "Borough food strategy consultation", year: 2023, venue: "Tower Hamlets Council", origin: "Overton", status: "screened_out", screen_status: "excluded_retracted", screen_confidence: 1, status_reason: "The record was retracted", cited: false, read_in_full: false, abstract: "The council's consultation on a borough food strategy, covering school food, takeaways near schools and community growing.", abstract_source: "provider", full_text_status: "not_attempted", country: "United Kingdom" },
  { source_id: "10000000-0000-4000-8000-000000000003", title: "Universal breakfast clubs and diet quality", year: 2022, venue: "BMJ Open", origin: "OpenAlex", status: "relevant", evidence_type: "Cohort study", appraisal_tier: "Moderate confidence", screen_status: "relevant", screen_confidence: 0.91, screen_basis: "title_abstract", screen_stage: 2, screen_reason: "Universal breakfast provision is a primary-school food-environment exposure in scope.", classification_reason: "Prospective cohort following ten schools over two academic years.", url: "https://example.org/universal-breakfast", cited: false, read_in_full: false, abstract: "A cohort study of universal breakfast provision and regular breakfast consumption.", abstract_source: "provider", full_text_status: "queued", country: "United Kingdom" },
  { source_id: "10000000-0000-4000-8000-000000000004", title: "Healthy High Streets programme review", year: 2023, venue: "London Assembly", origin: "Overton", status: "not_selected", status_reason: "Lower transferability", evidence_type: "Unknown / Insufficient information", appraisal_tier: "Unrated", screen_status: "relevant", screen_confidence: 0.72, screen_reason: "Covers food-environment levers around schools, though at borough rather than school level.", cited: false, read_in_full: false, abstract: "A review of the Healthy High Streets programme: food outlets near schools, signage and local planning levers.", abstract_source: "provider", full_text_status: "not_attempted", country: "United Kingdom" },
  { source_id: "10000000-0000-4000-8000-000000000005", title: "School meals and child weight outcomes", year: 2021, venue: "The Lancet Child & Adolescent Health", origin: "OpenAlex", status: "selected", evidence_type: "Systematic review", screen_status: "relevant", screen_confidence: 0.88, screen_reason: "Directly evaluates school-meal policies against child weight outcomes.", classification_reason: "Explicit systematic search and synthesis across 42 trials.", cited: false, read_in_full: false, abstract: "A systematic review of 42 trials of school-meal standards and their effect on child weight.", abstract_source: "provider", full_text_status: "not_attempted", country: "United Kingdom" },
  { source_id: "10000000-0000-4000-8000-000000000006", title: "Neighbourhood food access and family choices", year: 2020, venue: "Health & Place", origin: "OpenAlex", status: "read_in_full", evidence_type: "Qualitative study", screen_status: "relevant", screen_confidence: 0.81, screen_reason: "Family food-choice mechanisms around primary schools are in scope.", cited: false, read_in_full: true, full_text_url: "https://example.org/neighbourhood-food-access.pdf", abstract: "Interviews with families on how food outlets near primary schools shape everyday food choices.", abstract_source: "provider", full_text_status: "ingested", country: "Netherlands" },
  { source_id: "10000000-0000-4000-8000-000000000007", title: "Active travel incentives: implementation findings", year: 2024, venue: "Local Government Studies", origin: "OpenAlex", status: "findings_extracted", evidence_type: "Mixed methods", screen_status: "relevant", screen_confidence: 0.86, screen_reason: "Implementation evidence for an in-scope active-travel lever.", cited: false, read_in_full: true, full_text_url: "https://europepmc.org/article/PMC/PMC1234567", abstract: "A mixed-methods study of how councils implemented active-travel incentives for school journeys.", abstract_source: "provider", full_text_status: "ingested", country: "United Kingdom" },
  { source_id: "10000000-0000-4000-8000-000000000008", title: "Making healthy choices easier near schools", year: 2023, venue: "Nesta", origin: "Uploaded", status: "cited", evidence_type: "Policy analysis", appraisal_tier: "Moderate", screen_status: "relevant", screen_confidence: 0.95, screen_reason: "Uploaded by the task owner; directly addresses the question.", classification_reason: "Argument-led policy analysis rather than primary data collection.", cited: true, read_in_full: true, abstract: "An AI-generated summary: measures near the school gate that make the healthy choice the easy choice.", abstract_source: "llm_description", full_text_status: "ingested", country: "United Kingdom" },
  { source_id: "10000000-0000-4000-8000-000000000009", title: "Children's food environment survey", year: null, venue: null, origin: "Uploaded", status: "unavailable", status_reason: "Full text could not be obtained", screen_status: "relevant", screen_confidence: 0.79, screen_reason: "Survey coverage of children's food environments matches the scope.", cited: false, read_in_full: false, full_text_status: "fetch_failed", country: null },
];

/** Theme membership for the mock evidence rows, keyed by theme id — the
 *  real `EvidenceItemOut` carries no theme field (the server joins against
 *  `source_tag` internally), so the sources-view theme filter has nothing
 *  to key off in mock mode without this. `mock/api.ts`'s evidence handler
 *  reads this to honour the `theme` query param honestly. */
export const mockEvidenceThemeIds: Record<string, string[]> = {
  [mockEvidence[2].source_id]: [MOCK_THEME_ID_SCHOOL_FOOD],
  [mockEvidence[4].source_id]: [MOCK_THEME_ID_SCHOOL_FOOD],
  [mockEvidence[7].source_id]: [MOCK_THEME_ID_SCHOOL_FOOD],
  [mockEvidence[6].source_id]: [MOCK_THEME_ID_ACTIVE_TRAVEL],
  [mockEvidence[3].source_id]: [MOCK_THEME_ID_HIGH_STREETS],
};

/** What each coverage row's search returned, by its `query_id`:
 *  the mock's `GET /evidence?query=` keeps these rows. A key not listed
 *  stands for a search from before the ids were kept: an empty page. */
export const mockEvidenceByQuery: Record<number, string[]> = {
  101: [mockEvidence[0].source_id, mockEvidence[4].source_id],
  102: [mockEvidence[2].source_id, mockEvidence[5].source_id],
  103: [mockEvidence[6].source_id],
  104: [mockEvidence[1].source_id],
  105: [mockEvidence[3].source_id],
  110: [mockEvidence[2].source_id, mockEvidence[4].source_id, mockEvidence[6].source_id],
};

/** Shared + distinct institutions: markers 1, 1-2.
 *  One copy feeds the dossier, the reference list and both chunk-context
 *  handlers so the surfaces can never silently disagree. */
export const mockAuthorships: components["schemas"]["AuthorshipOut"][] = [
  { name: "Alex Sampleton", institutions: ["University of Exampleshire"] },
  { name: "Casey Mockford", institutions: ["University of Exampleshire", "Institute of Fictional Studies"] },
];

export const mockSourceDossiers: Record<string, components["schemas"]["SourceDossierOut"]> = {
  [mockEvidence[2].source_id]: {
    ...mockEvidence[2],
    authorships: mockAuthorships,
    abstract: "A cohort study of universal breakfast provision and regular breakfast consumption.",
    abstract_source: "provider",
    publisher: "BMJ",
    record_type: "Journal article",
    language: "English",
    doi: "10.0000/example.breakfast",
    cited_by_count: 14,
    fwci: 1.2,
    tags: [
      { tag: "School food", tag_type: "topic", asserted_by: "OpenAlex" },
      { tag: "Cohort study", tag_type: "method", asserted_by: "OpenAlex" },
      { tag: "School food", tag_type: "topic", asserted_by: "Analyst" },
    ],
    cited_in: [{ claim: "Universal breakfast provision can support consistent breakfast consumption.", quote: "Breakfast participation increased when provision was universal.", section_title: "What appears to help" }],
  },
  // A second dossier exercising an LLM-produced abstract (never presented as
  // document prose) and tags asserted by more than two distinct parties —
  // the "grouped by asserter, never merged" rendering (contract strand 7).
  [mockEvidence[7].source_id]: {
    ...mockEvidence[7],
    // Corporate author: one name, no institutions, no markers.
    authorships: [{ name: "Example Policy Institute" }],
    abstract: "An AI-generated summary: measures near the school gate that make the healthy choice the easy choice.",
    abstract_source: "llm_description",
    publisher: null,
    record_type: "Policy brief",
    language: "English",
    doi: null,
    cited_by_count: null,
    fwci: null,
    tags: [
      { tag: "Food environment", tag_type: "topic", asserted_by: "Analyst" },
      { tag: "School gate", tag_type: "topic", asserted_by: "Analyst" },
      { tag: "Policy analysis", tag_type: "method", asserted_by: "Nesta" },
    ],
    cited_in: [{ claim: "Pair school food action with safer active-travel routes and practical family support, while monitoring local reach.", quote: "Making the healthy choice the easy choice near the school gate.", section_title: "Implications for local action" }],
  },
};

export const mockFindings: components["schemas"]["FindingOut"][] = [
  {
    finding_id: "20000000-0000-4000-8000-000000000001",
    statement: "Universal breakfast provision was associated with more consistent breakfast consumption where schools paired it with non-stigmatising access.",
    source_id: mockEvidence[2].source_id,
    source_title: mockEvidence[2].title,
    profile: "iof",
    relevance: "priority",
    intervention: "Universal breakfast provision",
    outcome: "Breakfast consumption",
    effect_direction: "increase",
    statistics: {
      effect_size: 0.34,
      effect_size_type: "Cohen's d",
      ci_lower: 0.12,
      ci_upper: 0.56,
      standard_error: 0.11,
      p_value: 0.01,
      n: 412,
      k: 3,
      i_squared: 22.5,
      tau2: 0.02,
    },
    comparator: "No universal provision (opt-in only)",
    estimate_level: "pooled",
    causality_by_design: "plausibly_causal",
    effect_basis: "observed",
    study_geography: "United Kingdom",
    unit: "Primary-school children, ages 5-11",
    setting: "State primary schools",
    study_design: "Cohort study",
    is_primary: true,
    stratum_qualifiers: [{ "Age band": "5-7" }, { Deprivation: "IMD quintile 1-2" }],
    quote: "Breakfast participation increased when provision was universal, particularly where uptake carried no separate sign-up.",
    quote_verified: true,
    chunk_id: "70000000-0000-4000-8000-000000000001",
    groups: { "Intervention type": "Universal breakfast provision" },
  },
  {
    finding_id: "20000000-0000-4000-8000-000000000002",
    statement: "Active-travel offers were more durable when routes felt safe to families and schools coordinated arrival routines.",
    source_id: mockEvidence[6].source_id,
    source_title: mockEvidence[6].title,
    profile: "icf",
    relevance: "normal",
    context_type: "implementation_condition",
    claim: "Active-travel offers were more durable when routes felt safe to families and schools coordinated arrival routines.",
    intervention: "Active-travel offers",
    context_label: "Perceived route safety and school-coordinated arrival",
    level: "provider",
    claim_level: "study",
    claim_basis: "studied",
    unit: "Primary-school families",
    setting: "Urban local authority",
    study_geography: "London, United Kingdom",
    study_design: "Mixed methods",
    resource_requirements: "Crossing patrols and signed routes",
    workforce_requirements: "School travel coordinator time",
    quote: "Where routes felt safe and arrival was coordinated with the school day, participation held up over the term.",
    quote_verified: false,
    chunk_id: null,
    groups: { "Intervention type": "Active-travel offers" },
  },
];

export const mockGroups: components["schemas"]["GroupsOut"] = {
  facets: [
    {
      facet: "Intervention type",
      ungrouped: 2,
      groups: [
        { label: "Universal breakfast provision", description: "School-based universal breakfast schemes.", size: 9 },
        { label: "Active-travel offers", description: "Safer walking and cycling initiatives for the school journey.", size: 6 },
        { label: "Family support programmes", description: "Affordable cooking and referral support for families.", size: 4 },
      ],
    },
  ],
};

/**
 * The History read model as the server writes it: each
 * line says what happened, to what, and who did it. The mock signs in as the
 * owner, so the owner's acts read "You"; Policy Atlas's acts name it; a
 * step's line needs no subject. A run's searches are one row whose detail
 * lists every query. Newest first, as the server pages it.
 */
const ADA = { actor_display: "Ada Lovelace", actor_is_viewer: true } as const;
const SYSTEM_ACT = { actor_display: null, actor_is_viewer: null } as const;
const mockSearchTerms = [
  "school food environment childhood obesity",
  "universal free school meals BMI",
  "breakfast clubs diet quality primary school",
  "active travel primary school children",
  "healthy high streets fast food outlets schools",
  "sugar-sweetened beverages school policy",
  "family cooking skills programme obesity",
  "local authority planning hot food takeaways",
  "school food standards evaluation",
  "whole-systems approach childhood obesity",
  "after-school physical activity provision",
  "children's food advertising restrictions",
];
export const mockDecisions: components["schemas"]["DecisionOut"][] = [
  { sequence: 31, occurred_at: "2026-07-21T10:12:00Z", kind: "task.renamed", summary: "You renamed the task to \u201cHealthier childhoods in Tower Hamlets\u201d.", decided_by: "user", detail: { actor: "mock-policy-lead", name_from: "Childhood obesity", name_to: "Healthier childhoods in Tower Hamlets" }, ...ADA },
  { sequence: 30, occurred_at: "2026-07-21T10:06:00Z", kind: "run.finished", summary: "Policy Atlas finished the run.", decided_by: null, detail: { status: "succeeded" }, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  { sequence: 29, occurred_at: "2026-07-21T10:05:30Z", kind: "component.completed", summary: "Writing finished: 7 sections.", decided_by: null, detail: { component: "synthesise", section_count: 7 }, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  { sequence: 27, occurred_at: "2026-07-21T09:58:00Z", kind: "component.skipped", summary: "Grouping findings skipped.", decided_by: null, detail: { component: "group" }, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  { sequence: 25, occurred_at: "2026-07-21T09:52:00Z", kind: "component.completed", summary: "Mapping finished: 7 themes.", decided_by: null, detail: { component: "characterise", theme_count: 7 }, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  { sequence: 23, occurred_at: "2026-07-21T09:47:00Z", kind: "component.completed", summary: "Collecting the full texts finished: 38 collected, 5 failed.", decided_by: null, detail: { component: "ingest_full_text", ingested: 38, fetch_failed: 4, parse_failed: 1 }, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  { sequence: 21, occurred_at: "2026-07-21T09:41:00Z", kind: "component.completed", summary: "Classifying finished: 118 sources.", decided_by: null, detail: { component: "classify", classified: 118 }, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  { sequence: 20, occurred_at: "2026-07-21T09:36:00Z", kind: "steering.decision", summary: "You chose \u201cLooks right, assess these\u201d at the check-in.", decided_by: "user", detail: { option_id: "continue", response: "continue" }, capability_run_id: MOCK_RUN_ID, ...ADA },
  { sequence: 19, occurred_at: "2026-07-21T09:34:10Z", kind: "run.parked", summary: "Policy Atlas paused for a check-in.", decided_by: null, detail: {}, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  { sequence: 18, occurred_at: "2026-07-21T09:34:00Z", kind: "component.completed", summary: "Screening finished: 118 of 312 relevant.", decided_by: null, detail: { component: "screen", screened: 312, relevant: 118, not_relevant: 194 }, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  { sequence: 17, occurred_at: "2026-07-21T09:32:30Z", kind: "component.completed", summary: "Searching finished: 312 sources found.", decided_by: null, detail: { component: "acquire", acquired: 312 }, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  {
    sequence: 5,
    occurred_at: "2026-07-21T09:31:10Z",
    kind: "search.executed",
    summary: `Searched with ${mockSearchTerms.length} queries: ${mockSearchTerms.slice(0, 5).map((term) => `\u201c${term}\u201d`).join(", ")} and ${mockSearchTerms.length - 5} more.`,
    decided_by: null,
    detail: { queries: mockSearchTerms },
    capability_run_id: MOCK_RUN_ID,
    ...SYSTEM_ACT,
  },
  { sequence: 2, occurred_at: "2026-07-21T09:30:05Z", kind: "run.opened", summary: "Policy Atlas started the run.", decided_by: null, detail: {}, capability_run_id: MOCK_RUN_ID, ...SYSTEM_ACT },
  { sequence: 1, occurred_at: "2026-07-21T09:30:00Z", kind: "plan.approved", summary: "You approved the plan.", decided_by: "user", detail: { version: 1 }, ...ADA },
];

/**
 * The Evidence search check-in after searching and screening: the real
 * `search_review` steer point (the runner pauses after `acquire` and writes
 * kind `steer_point`). Its options are the server's five, in the server's ids,
 * with the suggested one first and its reason in `why`. No floor trigger
 * fired, so `triggers` is empty, as it is on a pause the mode always takes.
 */
export const mockCheckIn: components["schemas"]["CheckInOut"] = {
  check_in_id: MOCK_CHECK_IN_ID,
  kind: "steer_point",
  boundary: "after_component",
  component: "acquire",
  stage: "acquire",
  render: "Does this look right before I assess the sources?\n312 sources · 118 relevant · 2 rounds",
  options: [
    { id: "continue", label: "Looks right, assess these", description: "Screening starts on what came back.", requires_user_input: false, suggested: true, why: "Coverage matches the plan and the second round added little.", endorsement: null },
    { id: "deepen_search", label: "Search deeper", description: "One more round on the thin themes.", requires_user_input: false, suggested: false, why: null, endorsement: null },
    { id: "rescope_filters", label: "Change the search scope", description: "Opens a line to say what to change.", requires_user_input: true, suggested: false, why: null, endorsement: null },
    { id: "guide_queries", label: "Guide the queries", description: "Tell me what to search for.", requires_user_input: true, suggested: false, why: null, endorsement: null },
    { id: "abort", label: "Stop the run", description: "Abort the remaining walk; prior component work is preserved.", requires_user_input: false, suggested: false, why: null, endorsement: null },
  ],
  triggers: [],
  bundle: {
    backends: ["openalex", "overton"],
    queries: ["free childcare take-up low-income families", "childcare entitlement outreach evaluation"],
    sample_titles: [mockEvidence[0].title, mockEvidence[1].title],
  },
  segment_reentry_allowed: true,
  rerun_component: "acquire",
  status: "pending",
  created_at: "2026-07-21T09:42:00Z",
  sequence: 42,
};

/** The sentence the judge fails in section 1, and its repaired wording: one
 *  number differs. */
const MOCK_SECTION_ONE_LEAD =
  "Pair school food action with safer active-travel routes and practical family support, while monitoring local reach.";
const MOCK_SECTION_ONE_FAILED = "Schools that added a walking bus saw 8 more children arrive on foot in every 100.";
const MOCK_SECTION_ONE_REPAIRED = "Schools that added a walking bus saw 6 more children arrive on foot in every 100.";

/** What the writer streams: section 1 as drafted, before the check. */
export const mockArtefactSectionProse: Record<number, string> = {
  0: "Universal breakfast provision can support more consistent breakfast consumption when access is non-stigmatising.",
  1: `${MOCK_SECTION_ONE_LEAD} ${MOCK_SECTION_ONE_FAILED}`,
};

/** Section 1 as stored once the repair lands: the same text with the failed
 *  sentence's number changed. */
export const mockArtefactSectionRepairedProse: Record<number, string> = {
  ...mockArtefactSectionProse,
  1: `${MOCK_SECTION_ONE_LEAD} ${MOCK_SECTION_ONE_REPAIRED}`,
};

/** The code-point span `[start, end)` of the failed sentence in the drafted
 *  section 1, as `artefact.section_revising` carries it. */
export const mockSectionOneRevisingSpan: { start: number; end: number } = (() => {
  const start = mockArtefactSectionProse[1].indexOf(MOCK_SECTION_ONE_FAILED);
  return { start, end: start + MOCK_SECTION_ONE_FAILED.length };
})();

/** The sources the writer reads for section 1, as `artefact.section_sources`
 *  carries them (evidence shown live): the first read returns two,
 *  the second adds three more. Short names where the source has an author or
 *  publisher and a year; one long title the page cuts. */
export const mockSectionOneSources: { source_id: string; title: string }[][] = [
  [
    { source_id: "00000000-0000-4000-8000-0000000051a1", title: "Smith 2023" },
    { source_id: "00000000-0000-4000-8000-0000000051a2", title: "DfE 2022" },
  ],
  [
    { source_id: "00000000-0000-4000-8000-0000000051a1", title: "Smith 2023" },
    { source_id: "00000000-0000-4000-8000-0000000051a2", title: "DfE 2022" },
    { source_id: "00000000-0000-4000-8000-0000000051a3", title: "Nesta 2021" },
    {
      source_id: "00000000-0000-4000-8000-0000000051a4",
      title: "Walking school buses and active travel to school: a mixed-methods evaluation",
    },
    { source_id: "00000000-0000-4000-8000-0000000051a5", title: "Sustrans 2020" },
  ],
];

/** The writer's own citations in the drafted section 1, as
 *  `artefact.section_claim` carries them: the lead sentence and the sentence
 *  the judge later fails, each with the sources it cites. */
export const mockSectionOneClaims: { start: number; end: number; sources: { source_id: string; title: string }[] }[] = [
  {
    start: 0,
    end: MOCK_SECTION_ONE_LEAD.length,
    sources: [
      { source_id: "00000000-0000-4000-8000-0000000051a1", title: "Smith 2023" },
      { source_id: "00000000-0000-4000-8000-0000000051a2", title: "DfE 2022" },
    ],
  },
  {
    ...mockSectionOneRevisingSpan,
    sources: [{ source_id: "00000000-0000-4000-8000-0000000051a5", title: "Sustrans 2020" }],
  },
];

/** The case-study cards the writer streams, as
 *  `artefact.section_card` carries them, and as the committed report keeps
 *  them. */
export const mockCaseStudyCards: { title: string; prose: string }[] = [
  {
    title: "Leeds — Breakfast in every primary",
    prose: "Leeds offered a free breakfast in all primary schools from 2019. More pupils ate breakfast at school in the first year.",
  },
  {
    title: "Bristol — Walking bus pilots",
    prose: "Bristol ran walking buses at twelve schools for two terms. Parents reported calmer mornings and more children arriving on foot.",
  },
];

/** The case-studies block's prose as `artefact.section_completed` carries it:
 *  each card as its bold title line and text, cards a blank line apart. */
export const mockCaseStudiesProse = mockCaseStudyCards
  .map((card) => `**${card.title}**\n${card.prose}`)
  .join("\n\n");

/** One citation claim of the mock report, with the span and reference number
 *  the live page shows before the swap. */
interface MockCitedClaim {
  claimId: string;
  text: string;
  span: [number, number];
  cites: { citationId: string; n: number; source: components["schemas"]["EvidenceItemOut"]; quote: string }[];
}

function mockSpan(prose: string, text: string): [number, number] {
  const start = prose.indexOf(text);
  if (start < 0) throw new Error(`mock span not found: ${text}`);
  return [start, start + text.length];
}

/** The streamed body section's citations: the end of the lead sentence cites
 *  reference 2; the repaired sentence cites references 2 and 3. */
const MOCK_BODY_CITED: MockCitedClaim[] = [
  {
    claimId: "40000000-0000-4000-8000-000000000003",
    text: "while monitoring local reach",
    span: mockSpan(mockArtefactSectionRepairedProse[1], "while monitoring local reach"),
    cites: [{ citationId: "50000000-0000-4000-8000-000000000002", n: 2, source: mockEvidence[4], quote: "Effects depended on how many eligible children took the meal up." }],
  },
  {
    claimId: "40000000-0000-4000-8000-000000000004",
    text: MOCK_SECTION_ONE_REPAIRED,
    span: mockSpan(mockArtefactSectionRepairedProse[1], MOCK_SECTION_ONE_REPAIRED),
    cites: [
      { citationId: "50000000-0000-4000-8000-000000000003", n: 2, source: mockEvidence[4], quote: "Walking-bus schools reported six more pupils in every hundred arriving on foot." },
      { citationId: "50000000-0000-4000-8000-000000000004", n: 3, source: mockEvidence[3], quote: "Safer routes raised the share of children walking to school." },
    ],
  },
];

/** The case studies' one citation: the first card's result cites reference 2. */
const MOCK_CASE_STUDY_RESULT = "More pupils ate breakfast at school in the first year.";
const MOCK_CASE_STUDIES_CITED: MockCitedClaim = {
  claimId: "40000000-0000-4000-8000-000000000005",
  text: MOCK_CASE_STUDY_RESULT,
  span: mockSpan(mockCaseStudiesProse, MOCK_CASE_STUDY_RESULT),
  cites: [{ citationId: "50000000-0000-4000-8000-000000000005", n: 2, source: mockEvidence[4], quote: "Breakfast uptake rose in the first year of universal provision." }],
};

/** The checker's reason the mock gives every checked claim. */
const MOCK_GROUNDING_RATIONALE = "The quote states the result the sentence reports.";

function mockClaimOut(claim: MockCitedClaim, span: [number, number] = claim.span): components["schemas"]["ClaimOut"] {
  return {
    claim_id: claim.claimId,
    claim_type: "citation",
    text: claim.text,
    span,
    citations: claim.cites.map((cite) => ({
      citation_id: cite.citationId,
      n: cite.n,
      source_id: cite.source.source_id,
      source_title: cite.source.title,
      quote: cite.quote,
    })),
    // The checker's verdict is the claim's.
    grounding_tier: "tier_2",
    grounding_rationale: MOCK_GROUNDING_RATIONALE,
  };
}

function mockLiveCitations(claims: MockCitedClaim[]): components["schemas"]["SectionCitation"][] {
  return claims.flatMap((claim) =>
    claim.cites.map((cite) => ({
      start: claim.span[0],
      end: claim.span[1],
      n: cite.n,
      source_id: cite.source.source_id,
      title: cite.source.title,
      // The committed report's ids (the mock answers the chunk
      // context for any citation id) and the checked quote; the
      // cited chunk, which the live page reads the passage by (the mock
      // answers any chunk id).
      citation_id: cite.citationId,
      claim_id: claim.claimId,
      chunk_id: "70000000-0000-4000-8000-000000000001",
      quote: cite.quote,
    })),
  );
}

/** The checked claims a completed section carries, each with its verdict
 *  (`artefact.section_completed.claims`). */
function mockLiveClaims(claims: MockCitedClaim[]): components["schemas"]["SectionClaim"][] {
  return claims.map((claim) => ({
    claim_id: claim.claimId,
    start: claim.span[0],
    end: claim.span[1],
    tier: "tier_2",
    rationale: MOCK_GROUNDING_RATIONALE,
  }));
}

/** The full report's introduction as the writer streams it into the `intro`
 *  slot and as the committed report keeps it. */
export const MOCK_FULL_REPORT_INTRO =
  "The report first sets out what local action the evidence supports, then turns to the programmes that show it working in practice.";

/** The search's queries as `search.query` carries them:
 *  the five topic queries the coverage record lists after the stage, each
 *  sent then back with its count, then one citations pass described in
 *  words. `found` is the activity line's running count once each is back. */
export const mockSearchQueries: {
  backend: "openalex" | "overton";
  query: string;
  kind: "topic" | "semantic" | "citations" | "lookup";
  results: number;
  found: number;
}[] = [
  { backend: "openalex", query: "childhood obesity school intervention UK", kind: "topic", results: 34, found: 34 },
  { backend: "openalex", query: "primary school food environment obesity", kind: "topic", results: 28, found: 62 },
  { backend: "overton", query: "Tower Hamlets school food policy", kind: "topic", results: 19, found: 81 },
  { backend: "openalex", query: "active travel school children obesity", kind: "topic", results: 24, found: 105 },
  { backend: "overton", query: "UK childhood obesity local strategy", kind: "topic", results: 23, found: 128 },
  { backend: "openalex", query: "Following citations from 50 sources", kind: "citations", results: 184, found: 312 },
];

/** The themes as `characterise.themes` carries them once found, before the
 *  sources are assigned: the saved landscape's four, in
 *  its order and with its words, so the handover to the saved themes (with
 *  their counts) neither reorders nor drops one. */
export const mockLiveThemes: { label: string; description: string | null }[] = (mockLandscape.themes ?? []).map(
  (theme) => ({ label: theme.name, description: theme.description ?? null }),
);

/** The most-relevant-source notes as `artefact.source_note` carries them, in
 *  the order written, and as the committed report keeps them. Each
 *  `short` is the source's name on the activity line. */
export const mockSourceNotes: { sourceId: string; title: string; short: string; note: string }[] = [
  {
    sourceId: mockEvidence[4].source_id,
    title: mockEvidence[4].title,
    short: "Lancet 2021",
    note: "A systematic review of 42 trials linking school-meal policies to child weight outcomes.",
  },
  {
    sourceId: mockEvidence[3].source_id,
    title: mockEvidence[3].title,
    short: "London Assembly 2023",
    note: "A borough-level review of food-environment levers around schools, including safer routes.",
  },
];

export const mockArtefact: components["schemas"]["ArtefactOut"] = {
  artefact_id: "00000000-0000-4000-8000-00000000a001",
  title: "Policy options for healthier childhoods",
  question: mockTask.question ?? "",
  created_at: "2026-07-16T11:30:00Z",
  // `source_count` is the sources the report cites, its References (the
  // server's `len(refs_out)`), never the included set.
  coverage_snapshot: { source_count: 3, included: 46, screened_out: 82, study_types: { review: 20, evaluation: 14, analysis: 12 }, year_range: [2019, 2024] },
  sections: [
    {
      title: "What appears to help",
      role: "key_findings",
      blocks: [{
        block_id: "30000000-0000-4000-8000-000000000001",
        prose: "Universal breakfast provision can support more consistent breakfast consumption when access is non-stigmatising.",
        claims: [{ claim_id: "40000000-0000-4000-8000-000000000001", claim_type: "citation", text: "support more consistent breakfast consumption", span: [34, 79], citations: [{ citation_id: "50000000-0000-4000-8000-000000000001", n: 1, source_title: mockEvidence[2].title, quote: "Breakfast participation increased when provision was universal.", appraisal_label: "moderate" }], grounding_tier: "tier_2", grounding_rationale: MOCK_GROUNDING_RATIONALE }],
        gaps: ["Few evaluations report outcomes for recently arrived families."],
      }],
    },
    {
      title: "Case studies",
      role: "case_studies",
      blocks: [{
        block_id: "30000000-0000-4000-8000-000000000003",
        prose: mockCaseStudiesProse,
        claims: [mockClaimOut(MOCK_CASE_STUDIES_CITED)],
      }],
      cards: mockCaseStudyCards.map((card, position) => ({
        card_id: `60000000-0000-4000-8000-00000000000${position + 1}`,
        title: card.title,
        prose: card.prose,
        claims:
          position === 0
            ? [mockClaimOut(MOCK_CASE_STUDIES_CITED, mockSpan(card.prose, MOCK_CASE_STUDY_RESULT))]
            : [],
        result_claim_id: position === 0 ? MOCK_CASE_STUDIES_CITED.claimId : null,
      })),
    },
    {
      title: "Implications for local action",
      role: "conclusions",
      blocks: [{
        block_id: "30000000-0000-4000-8000-000000000002",
        prose: mockArtefactSectionRepairedProse[1],
        claims: [{ claim_id: "40000000-0000-4000-8000-000000000002", claim_type: "pattern", text: "Pair school food action with safer active-travel routes", span: [0, 56], theme: { source: "grouping", base: "Co-occurrence across the screened-in corpus", items: [{ name: "Active-travel offers", description: "Route-safety and arrival-routine measures that families adopt alongside food provision.", size: 5, facet: "Intervention type", sources: [{ source_id: mockEvidence[0].source_id, title: mockEvidence[0].title }, { source_id: mockEvidence[1].source_id, title: mockEvidence[1].title }] }] } }, ...MOCK_BODY_CITED.map((claim) => mockClaimOut(claim))],
      }],
    },
  ],
  references: [{
    n: 1,
    title: mockEvidence[2].title,
    year: 2022,
    venue: "BMJ Open",
    url: null,
    authorships: mockAuthorships,
  }, {
    n: 2,
    title: mockEvidence[4].title,
    year: mockEvidence[4].year,
    venue: mockEvidence[4].venue,
    url: null,
  }, {
    n: 3,
    title: mockEvidence[3].title,
    year: mockEvidence[3].year,
    venue: mockEvidence[3].venue,
    url: null,
  }],
  full_report_intro: MOCK_FULL_REPORT_INTRO,
  most_relevant_notes: mockSourceNotes.map(({ sourceId, note }) => ({ source_id: sourceId, note })),
};

/** The live-artefact skeleton (contract strand 13), display-index ordered —
 *  same titles/prose as `mockArtefact` so the streamed and committed pages
 *  read as one continuous document. Each slot names its role; the
 *  case-studies slot follows the body sections and the introduction's slot
 *  comes last, as the server numbers them. The
 *  page shows the introduction by its role, before the body sections. */
export const mockArtefactSkeleton: components["schemas"]["ArtefactSectionSkeleton"][] = [
  { index: 0, title: "What appears to help", focus: "What the evidence shows helps, headline first.", role: "key_findings" },
  { index: 1, title: "Implications for local action", focus: "What this means for local decisions.", role: "body" },
  { index: 2, title: "Case studies", focus: "Relevant examples from the cited evidence.", role: "case_studies" },
  { index: 3, title: "Full report", focus: "", role: "intro" },
];

/** The case-studies slot's display index in the mock skeleton. */
export const MOCK_CASE_STUDIES_INDEX = 2;
/** The introduction slot's display index in the mock skeleton. */
export const MOCK_INTRO_INDEX = 3;
/** The key findings' writer's citation as `artefact.section_claim` carries it
 *  while the block streams: the span the judge later keeps. */
export const mockKeyFindingsClaim = {
  start: 34,
  end: 79,
  sources: [{ source_id: mockEvidence[2].source_id, title: "BMJ Open 2022" }],
};
/** The display index of the section the mock writer streams (its prose is
 *  `mockArtefactSectionProse[1]`). */
export const MOCK_STREAMED_SECTION_INDEX = 1;

/** Each completed section's checked citations, as `artefact.section_completed`
 *  carries them, keyed by display index. The numbers and
 *  spans match `mockArtefact`: the key findings cite reference 1; the
 *  implications cite 2, then 2 and 3; the case studies cite 2. */
export const mockSectionCitations: Record<number, components["schemas"]["SectionCitation"][]> = {
  0: [
    {
      start: 34,
      end: 79,
      n: 1,
      source_id: mockEvidence[2].source_id,
      title: mockEvidence[2].title,
      citation_id: "50000000-0000-4000-8000-000000000001",
      claim_id: "40000000-0000-4000-8000-000000000001",
      chunk_id: "70000000-0000-4000-8000-000000000001",
      quote: "Breakfast participation increased when provision was universal.",
    },
  ],
  [MOCK_STREAMED_SECTION_INDEX]: mockLiveCitations(MOCK_BODY_CITED),
  [MOCK_CASE_STUDIES_INDEX]: mockLiveCitations([MOCK_CASE_STUDIES_CITED]),
};

/** Each completed section's checked claims with their verdicts, keyed by
 *  display index like {@link mockSectionCitations}. */
export const mockSectionClaims: Record<number, components["schemas"]["SectionClaim"][]> = {
  0: [
    {
      claim_id: "40000000-0000-4000-8000-000000000001",
      start: 34,
      end: 79,
      tier: "tier_2",
      rationale: MOCK_GROUNDING_RATIONALE,
    },
  ],
  [MOCK_STREAMED_SECTION_INDEX]: mockLiveClaims(MOCK_BODY_CITED),
  [MOCK_CASE_STUDIES_INDEX]: mockLiveClaims([MOCK_CASE_STUDIES_CITED]),
};


/** The baseline's documents, as its references and its measures name them. */
const MOCK_BASELINE_SOURCES = [
  { source_id: "b1000000-0000-4000-8000-000000000001", title: "Young people not in education, employment or training (NEET), UK", year: 2025, venue: "Office for National Statistics" },
  { source_id: "b1000000-0000-4000-8000-000000000002", title: "Get Britain Working White Paper", year: 2024, venue: "Department for Work and Pensions" },
  { source_id: "b1000000-0000-4000-8000-000000000003", title: "Participation in education, training and employment age 16-18", year: 2025, venue: "Department for Education" },
  { source_id: "b1000000-0000-4000-8000-000000000004", title: "The lifetime cost of NEET: an update", year: 2023, venue: "Example Policy Institute" },
  { source_id: "b1000000-0000-4000-8000-000000000005", title: "Youth Guarantee trailblazers: delivery guidance", year: 2025, venue: "Department for Work and Pensions" },
  { source_id: "b1000000-0000-4000-8000-000000000006", title: "Evaluation of the Kickstart Scheme", year: 2023, venue: "Department for Work and Pensions" },
] as const;

/** One sentence of the mock baseline: cited by these references, or the
 *  model's own when it cites none; `flagged` when its check failed. */
export type MockSentence = { text: string; cites?: number[]; flagged?: "judge" | "numbers" };
/** A paragraph, a bullet list, or a sub-heading, as the writer lays a section out. */
export type MockParagraph = MockSentence[] | { bullets: MockSentence[][] } | { subheading: string };

/**
 * A written section's one block, laid out as the backend's writer lays it
 * (`options_scoping/reads/write.py`): paragraphs a blank line apart, a bullet
 * list one "- " line per bullet, each sentence a span carrying a citation (or
 * a reasoning annotation when it cites nothing).
 */
export function mockWrittenBlock(
  blockId: string,
  items: MockParagraph[],
  sources: readonly { source_id: string; title: string }[] = MOCK_BASELINE_SOURCES,
): components["schemas"]["BlockOut"] {
  let prose = "";
  const claims: components["schemas"]["ClaimOut"][] = [];
  const at = () => Array.from(prose).length;
  items.forEach((item, itemIndex) => {
    if (itemIndex > 0) prose += "\n\n";
    const bulleted = !Array.isArray(item) && "bullets" in item;
    const groups: MockSentence[][] = Array.isArray(item) ? [item] : "bullets" in item ? item.bullets : [[{ text: item.subheading }]];
    groups.forEach((group, groupIndex) => {
      if (bulleted) prose += `${groupIndex > 0 ? "\n" : ""}- `;
      group.forEach((sentence, sentenceIndex) => {
        if (sentenceIndex > 0) prose += " ";
        const start = at();
        prose += sentence.text;
        const claimId = `${blockId.slice(0, -4)}${String(claims.length + 1).padStart(4, "0")}`;
        const cites = sentence.cites ?? [];
        claims.push(
          cites.length === 0
            ? { claim_id: claimId, claim_type: "reasoning", text: sentence.text, span: [start, at()], citations: [] }
            : {
                claim_id: claimId,
                claim_type: "citation",
                text: sentence.text,
                span: [start, at()],
                citations: cites.map((n) => ({
                  citation_id: `${claimId.slice(0, -2)}${String(n).padStart(2, "0")}`,
                  n,
                  source_id: sources[n - 1].source_id,
                  source_title: sources[n - 1].title,
                  quote: sentence.text,
                })),
                grounding_tier: sentence.flagged ? "unsupported_mis_cited" : "tier_2",
                flags: sentence.flagged ? [sentence.flagged] : [],
                grounding_rationale:
                  sentence.flagged === "numbers"
                    ? "These figures are not in the cited lines: 1.2 million."
                    : sentence.flagged === "judge"
                      ? "The cited lines do not support it as written: the guidance describes the trailblazer areas, not the whole of England."
                      : MOCK_GROUNDING_RATIONALE,
              },
        );
      });
    });
  });
  return { block_id: blockId, prose, claims };
}

/** One written section of the mock baseline, with its closed summary. */
function mockBaselineSection(
  index: number,
  title: string,
  summary: string | null,
  items: MockParagraph[],
): components["schemas"]["SectionOut"] {
  return {
    title,
    role: index === 0 ? "key_findings" : "standard",
    summary,
    summary_status: summary === null ? null : "verified",
    blocks: [mockWrittenBlock(`31000000-0000-4000-8000-0000000${String(index + 1).padStart(2, "0")}000`, items)],
  };
}

/**
 * The options-scoping baseline the mock serves as the scoping task's Result,
 * in the backend writer's shape: "Key findings" first, then the ten sections
 * in their fixed order, each with its summary for when it is closed. Sourced
 * sentences carry citations; the rest are the writer's own; one sentence
 * failed its check and stays, flagged. "Trend if nothing changes" ends with
 * its sub-heading and a bullet list. The measures in force and the changes
 * are drawn from `mockBaseline()`, not from this text.
 */
export const mockBaselineArtefact: components["schemas"]["ArtefactOut"] = {
  artefact_id: "00000000-0000-4000-8000-00000000b001",
  title: "Getting young people into work",
  question: "How can we reduce the number of young people not in education, employment or training?",
  template: "baseline",
  depth_label: null,
  created_at: "2026-11-30T10:00:00Z",
  coverage_snapshot: {
    source_count: 6,
    included: 297,
    screened_out: 412,
    study_types: { "policy report": 180, analysis: 81, evaluation: 36 },
    year_range: [2018, 2026],
  },
  sections: [
    mockBaselineSection(0, "Key findings", null, [
      {
        bullets: [
          [{ text: "Around one young person in eight is not in education, employment or training: 987,000 people aged 16 to 24 in the UK at the end of 2024.", cites: [1] }],
          [{ text: "The number has risen since 2021, driven by young people who are inactive rather than looking for work.", cites: [1] }, { text: "Long-term sickness is the reason that has grown fastest." }],
          [{ text: "The main national response is the Youth Guarantee, which began in eight trailblazer areas in April 2025.", cites: [2, 5] }],
        ],
      },
    ]),
    mockBaselineSection(1, "The problem now", "Nearly a million young people are NEET, and the share who are inactive has grown.", [
      [
        { text: "In October to December 2024, 987,000 people aged 16 to 24 were not in education, employment or training, 13.4% of the age group.", cites: [1] },
        { text: "Just over half of them were economically inactive rather than unemployed.", cites: [1] },
      ],
      [{ text: "In England, 1.2 million 16 to 18 year olds were NEET in 2024.", cites: [3], flagged: "numbers" }],
    ]),
    mockBaselineSection(2, "Who is affected", "Young people with no level 2 qualification and those with a long-term health condition are most at risk.", [
      [
        { text: "Young people who left school without a level 2 qualification are around three times as likely to be NEET at 18.", cites: [3] },
        { text: "Those with a special educational need, and those known to children's social care, are over-represented." },
      ],
    ]),
    mockBaselineSection(3, "Trend if nothing changes", "Without new action the inactive share is likely to keep rising for some years.", [
      [
        { text: "The NEET rate for 16 to 24 year olds has risen in each year since 2021.", cites: [1] },
        { text: "If the rise in long-term sickness continues, the rate is unlikely to fall back to its 2019 level before 2030." },
      ],
      { subheading: "What this trend assumes" },
      {
        bullets: [
          [{ text: "Health-related inactivity among young adults keeps rising at its recent pace." }, { text: "It would be wrong if the rise in reported mental ill health levels off." }],
          [{ text: "The labour market for entry-level work stays as it is." }, { text: "It would be wrong if entry-level vacancies recover faster than other vacancies." }],
        ],
      },
    ]),
    mockBaselineSection(4, "Cost of inaction", "Each NEET spell carries a lasting cost to the young person and to public finances.", [
      [
        { text: "One estimate puts the lifetime public-finance cost of a sustained NEET spell at around £100,000 per person, at 2022 prices.", cites: [4] },
        { text: "No source in this set costs the status quo for a single local area." },
      ],
    ]),
    mockBaselineSection(5, "What drives it", "Low qualifications, poor health and few entry-level jobs drive the numbers, and they overlap.", [
      [
        { text: "The documents name three drivers that overlap: leaving school without level 2 qualifications, long-term health conditions, and a shortage of entry-level jobs.", cites: [1, 3] },
        { text: "None of them gives a share of the total to any one driver." },
      ],
    ]),
    mockBaselineSection(6, "What is in place", "A national guarantee, the duty to stay in learning to 18, and local support services are in force.", [
      [
        { text: "Young people in England must stay in education or training until 18, and the Youth Guarantee now offers 18 to 21 year olds a job, training or work experience.", cites: [3, 5] },
        { text: "The Youth Guarantee applies across England, not only in the trailblazer areas.", cites: [5], flagged: "judge" },
      ],
    ]),
    mockBaselineSection(7, "What is already changing", "A new skills levy and foundation apprenticeships are announced; post-16 reforms are being consulted on.", [
      [
        { text: "The Get Britain Working White Paper announced changes to apprenticeships and a new levy, and a consultation on post-16 education is open.", cites: [2] },
      ],
    ]),
    mockBaselineSection(8, "How well current measures are working", "The evidence is thin: the main schemes are new or were never evaluated against a comparison group.", [
      [
        { text: "The Kickstart Scheme's evaluation found participants were more likely to be in work a year later, but it had no comparison group.", cites: [6] },
        { text: "The Youth Guarantee is too new to have been evaluated." },
      ],
    ]),
    mockBaselineSection(9, "What is contested", "Sources disagree about whether jobs or health is the binding constraint.", [
      [
        { text: "Some sources treat the supply of entry-level jobs as the binding constraint; others point to health and support around the move into work.", cites: [2, 4] },
      ],
    ]),
    mockBaselineSection(10, "What is not known", "The documents do not show how many NEET young people the current measures reach.", [
      [{ text: "No document reports how many NEET young people the Youth Guarantee or local services reach." }],
    ]),
  ],
  references: MOCK_BASELINE_SOURCES.map((source, index) => ({
    n: index + 1,
    title: source.title,
    year: source.year,
    venue: source.venue,
    url: null,
    authorships: [{ name: source.venue }],
  })),
};

export const mockCoverage: components["schemas"]["CoverageOut"] = {
  sentence: "Coverage is adequate for school-food and family-support approaches (46 screened-in sources, 2019-2024), while local active-travel evaluation evidence remains thin.",
  base: { screened_in: 46, years: [2019, 2024] },
  backends: ["OpenAlex", "Overton"],
  backends_detail: [
    {
      // The real coverage read model serves PUBLIC backend names — the
      // fixture matches so the label mapping is exercised as shipped.
      backend: "OpenAlex",
      results: 270,
      relevant: 30,
      // `query_id`: the key `GET /evidence?query=` takes.
      queries: [
        { query: "childhood obesity school intervention UK", results: 34, query_id: 101 },
        { query: "primary school food environment obesity", results: 28, query_id: 102 },
        { query: "active travel school children obesity", results: 24, query_id: 103 },
      ],
      // The live search's citations pass, worded for a finished search:
      // the saved coverage names its passes in the order run.
      passes: [{ pass: "citations", query: "Followed citations from 50 sources", results: 184, query_id: 110 }],
    },
    {
      backend: "Overton",
      results: 42,
      relevant: 16,
      queries: [
        { query: "Tower Hamlets school food policy", results: 19, query_id: 104 },
        { query: "UK childhood obesity local strategy", results: 23, query_id: 105 },
      ],
      passes: [],
    },
  ],
};

// --- Chat conversations ------------------------
//
// The chat citation carries a durable chunk id (not the artefact citation
// table's id) — a distinct fixture id in the same 8-4-4-4-12 style, one
// prefix on from the task_agent-turn ids above.
export const MOCK_CHAT_CITATION_CHUNK_ID = "70000000-0000-4000-8000-000000000001";
export const MOCK_CHAT_CLAIM_ID = "70000000-0000-4000-8000-000000000002";

/** The quote a chat citation resolves to — the same breakfast-provision
 *  passage the artefact's own citation cites (`mockFindings[0].quote`),
 *  so `mock/api.ts`'s chunk-context handler can share one context window. */
export const MOCK_CHAT_CITATION_QUOTE = mockFindings[0].quote ?? "";

/** Two NDJSON `delta` chunks the mock chat stream emits in order; joined,
 *  they form the turn's persisted `answer` (with its `[1]` marker landing
 *  in the second chunk, so the marker itself only ever arrives whole). */
export const MOCK_CHAT_ANSWER_DELTAS = [
  "Universal breakfast provision supported more consistent uptake ",
  "when schools removed the separate sign-up step [1].",
] as const;

/** The claim-span text the mock chat turn carries over its own answer
 *  (030 fold e2e coverage): server-shape faithful to what
 *  `chat_floor.apply_citation_floor` actually persists on `claims[]` —
 *  `{text, span, citation_ns}`, with `span` the floor's own
 *  `prose.find(text)` result rather than a hand-picked offset that could
 *  silently drift from `MOCK_CHAT_ANSWER_DELTAS` above. Deliberately ends
 *  before the `[1]` marker (like a model's own claim text, which never
 *  includes the bracket) so the mock exercises the claim-span affordance and
 *  the literal-marker affordance as the two distinct, non-overlapping
 *  regions the fold's design specifies. */
export const MOCK_CHAT_CLAIM_TEXT = "Universal breakfast provision supported more consistent uptake";

export const MOCK_CHAT_PROGRESS_LABEL = "Searching the evidence…";

/**
 * A ready plan draft (contract 027 F.2 fixture item 1b): the mock task
 * represents a resumed session — the task_agent conversation already
 * happened, and its transcript persisted (`seedTaskAgentTurns`), so the
 * plan pane renders ready immediately. Demonstrates `time_band`,
 * `scope_constraints.country_group` and labelled `steps`.
 */
export const mockPlanReady: components["schemas"]["PlanDraft"] = {
  title: "Healthier childhoods in Tower Hamlets",
  question: mockTask.question ?? null,
  scoping_notes: ["Primary-school children", "Local policy levers"],
  screening_criteria: ["UK or comparable-context studies", "Published 2019 or later"],
  backend_scope: "both",
  scope_constraints: {
    published_after: "2019-01-01",
    published_before: null,
    publisher_country: null,
    publisher_source: null,
    author_affiliation_countries: null,
    country_group: { label: "United Kingdom", countries: ["GB"], authorship: "planner-proposed" },
  },
  search_effort: "rapid",
  analysis_depth: "standard",
  components: ["screen_full", "select", "extract", "group"],
  component_rationale: { screen_full: "Needed to reach a shortlist worth reading in full." },
  grouping_facets: ["intervention"],
  extract_profiles: ["iof", "icf"],
  steering_mode: "moderate",
  assumptions: ["Comparable UK cities count as transferable context."],
  expected_artefact_shape: "standard",
  time_band: "10-15 minutes",
  section_budget: null,
  // The server's order (`task_plan.py`): the full texts are collected after
  // classifying, before mapping.
  steps: (["acquire", "screen", "classify", "appraise", "ingest", "characterise", "synthesise"] as const).map(planStep),
  ready: true,
};

export const MOCK_LINK_ID = "70000000-0000-4000-8000-000000000001";
export const MOCK_LINK_SOURCE_RUN_ID = "70000000-0000-4000-8000-000000000002";

/**
 * A ready options-scoping plan, one link
 * and one of each constraint kind so every plan-document section has
 * something to render. Mirrors `mockPlanReady`'s role for the ES fixture:
 * the mock's task_agent turn transcript is scripted as already having
 * reached this shape, so mock mode and the e2e journey can show the
 * finished plan document without scripting every intermediate turn.
 */
export const mockScopingPlanReady: components["schemas"]["ScopingPlanDraft"] = {
  title: "Cutting NEET numbers in Tower Hamlets",
  question: "How can we reduce the number of young people not in education, employment or training?",
  intended_change: {
    text: "Fewer 16-24 year-olds are NEET six months after leaving school.",
    origin: "from_your_question",
  },
  target_unit: { text: "16-24 year-olds at risk of becoming NEET", origin: "assumed" },
  where: { text: "United Kingdom", origin: "assumed" },
  outcomes: [
    { text: "NEET rate at 6 months", origin: "from_your_question" },
    { text: "Sustained employment or training at 12 months", origin: "assumed" },
  ],
  constraints: [
    {
      text: "Only include options a local authority can fund directly",
      kind: "boundary",
      origin: "your_call",
      checked_at: "longlist",
      country_group: null,
      published_after: null,
      published_before: null,
      languages: null,
      setting: false,
      default: null,
      aspect: null,
      hard: false,
    },
    {
      text: "Prefer options with a lower cost per participant",
      kind: "consideration",
      origin: "your_call",
      checked_at: "assessment",
      country_group: null,
      published_after: null,
      published_before: null,
      languages: null,
      setting: false,
      default: null,
      aspect: "cost",
      hard: false,
    },
    {
      text: "Evidence from the UK and other high-income countries only",
      kind: "evidence_restriction",
      origin: "assumed",
      checked_at: "retrieval",
      country_group: { label: "United Kingdom", countries: ["GB"], authorship: "planner-proposed" },
      published_after: null,
      published_before: null,
      languages: ["English"],
      setting: false,
      default: null,
      aspect: null,
      hard: false,
    },
    {
      text: "Transferable to United Kingdom",
      kind: "preference",
      origin: "assumed",
      checked_at: "assessment",
      country_group: null,
      published_after: null,
      published_before: null,
      languages: null,
      setting: false,
      default: "transferability",
      aspect: null,
      hard: false,
    },
  ],
  your_options: [
    {
      text: "A youth guarantee, like the one Finland runs",
      design: {
        name: "Youth guarantee",
        description: "Every young person out of work for four months is offered a job, training or education.",
        design_features: [
          "an offer within four months of leaving work or education",
          "a job, apprenticeship, training or education place",
          "delivered through Jobcentre Plus",
        ],
        outcomes_served: ["NEET rate at 6 months"],
        assumed: ["delivered through Jobcentre Plus"],
        version: 1,
      },
      turn_index: 2,
    },
  ],
  your_context: [
    {
      text: "We already run a careers-advice service in every secondary school.",
      type: "present_fact",
      turn_index: 1,
      test_as_condition: false,
    },
    {
      text: "We plan to expand apprenticeship places next year.",
      type: "commitment",
      turn_index: 2,
      test_as_condition: true,
    },
  ],
  entry_branch: "explore",
  linked_task_ids: [],
  steering_mode: "moderate",
  steer_point_defaults: [],
  assumptions: ["The United Kingdom is the right jurisdiction unless you say otherwise."],
  steps: [
    {
      stage: "synthesise",
      row: "baseline",
      label: "Baseline",
      blurb:
        "What is in place, the trend, who is affected and what is contested, from Overton and OpenAlex. The run pauses for you to question it and confirm the plan.",
    },
    {
      stage: "acquire",
      row: "longlist",
      label: "Longlist",
      blurb:
        "Suggest options, search widely, read every abstract for the interventions it covers, cluster them into options, apply your constraints.",
    },
    {
      stage: "shortlist",
      row: "shortlist",
      label: "Shortlist",
      blurb:
        "Policy Atlas proposes about five places for close reading, one reason each, mixed to your risk appetite. Add, remove, ask for more.",
    },
  ],
  time_band: "10-15 minutes",
  baseline_confirmed: null,
  risk_appetite: "mostly_tried",
  ready: true,
};

const MOCK_TASK_AGENT_TURN_IDS = {
  first: "60000000-0000-4000-8000-000000000001",
  second: "60000000-0000-4000-8000-000000000002",
  failed: "60000000-0000-4000-8000-000000000003",
} as const;

/**
 * The durable task_agent transcript (contract 027 F.2 fixture item 1a): two
 * completed turns that formed the ready plan above, plus one FAILED row —
 * the honest incomplete-turn render — deliberately the latest turn so it
 * carries a Retry control. Returns a fresh array each call so
 * `resetMockScenario` can restore pristine seed state.
 */
export function seedTaskAgentTurns(): components["schemas"]["TaskAgentTranscriptTurnOut"][] {
  return [
    {
      client_turn_id: MOCK_TASK_AGENT_TURN_IDS.first,
      turn_index: 1,
      user_message: "Which local policy approaches reduce childhood obesity for primary-school children?",
      reply: "Here's how I've read your question.",
      question: "Is the question as you want it, or do you want to narrow it?",
      suggestions: ["That's my question", "Narrow it"],
      part: {
        id: "question",
        step_label: "Plan · 1 of 3 · the question",
        title: "Which local policy approaches reduce childhood obesity for primary-school children?",
        body: "Read as a policy and service-delivery question — I'll search academic and grey literature.",
        chips: null,
        options: [
          { id: "confirm", label: "That's my question", sub: null, primary: true, reason: null },
          { id: "refine", label: "Refine it", sub: null, primary: false, reason: null },
        ],
      },
      status: "completed",
      created_at: "2026-07-18T09:02:00Z",
      completed_at: "2026-07-18T09:02:04Z",
    },
    {
      client_turn_id: MOCK_TASK_AGENT_TURN_IDS.second,
      turn_index: 2,
      user_message: "That's my question\n\n[confirm part=question option=confirm]",
      reply: "What counts as in-scope? Edit any chip directly. I'll search from 2016 onward. UK as the primary setting is judged from each document.",
      question: null,
      suggestions: [],
      part: {
        id: "scope",
        step_label: "Plan · 2 of 3 · scope",
        title: "What counts as in-scope?",
        body: null,
        chips: [
          { label: "UK primary", kind: "text", value: "UK as the primary study setting" },
          { label: "Since 2016", kind: "date_range", value: '{"after": "2016-01-01", "before": null}' },
        ],
        options: [
          { id: "confirm", label: "Looks right", sub: null, primary: true, reason: null },
          { id: "change", label: "Add or change a constraint", sub: null, primary: false, reason: null },
        ],
      },
      status: "completed",
      created_at: "2026-07-18T09:03:10Z",
      completed_at: "2026-07-18T09:03:16Z",
    },
    {
      client_turn_id: MOCK_TASK_AGENT_TURN_IDS.failed,
      turn_index: 3,
      user_message: "Also fold in whether family-support programmes should be a separate lever.",
      reply: null,
      question: null,
      suggestions: [],
      part: null,
      status: "failed",
      created_at: "2026-07-21T08:58:00Z",
      completed_at: "2026-07-21T08:58:03Z",
    },
  ];
}

// --- The planner's scripted conversation ---

/** One scripted planner turn: the reply the stream types out, plus the
 *  structured part, question and quick replies the finished turn carries. */
export interface MockPlannerTurn {
  reply: string;
  question: string | null;
  suggestions: string[];
  part: components["schemas"]["PartProposalOut"] | null;
}

/**
 * The planner's reply for the nth turn of a fresh Evidence search task:
 * the question, then the scope, then the thoroughness. Any later turn is a
 * plain reply with no part. The time bands are the plan document's own.
 */
export function mockPlannerTurn(turnIndex: number): MockPlannerTurn {
  if (turnIndex <= 1) {
    const reply = "I can search for this. First, is the question as you want it, or do you want to narrow it?";
    return {
      reply,
      question: "Is the question as you want it, or do you want to narrow it?",
      suggestions: ["That's my question", "Narrow it"],
      part: {
        id: "question",
        step_label: "Plan · step 1 of 3 · Question",
        title: "Your question",
        body: mockTask.question ?? null,
        chips: null,
        options: [
          { id: "confirm", label: "That's my question", sub: null, primary: true, reason: "It names the outcome, the group and the setting." },
          { id: "refine", label: "Narrow it", sub: "Tell me what to add or leave out.", primary: false, reason: null },
        ],
      },
    };
  }
  if (turnIndex === 2) {
    return {
      reply: "Here is the scope I would use. Change any chip, or add one.",
      question: null,
      suggestions: [],
      part: {
        id: "scope",
        step_label: "Plan · step 2 of 3 · Scope",
        title: "Scope",
        body: null,
        chips: [
          { label: "Since 2016", kind: "date_range", value: '{"after": "2016-01-01", "before": null}' },
          { label: "UK", kind: "country_list", value: '["GB"]' },
          { label: "Low-income families", kind: "text", value: "Low-income families" },
        ],
        options: [
          { id: "confirm", label: "Looks right", sub: null, primary: true, reason: "These match your question and the usual evidence base." },
          { id: "change", label: "Add or change a constraint", sub: "Opens a line to type the change.", primary: false, reason: null },
        ],
      },
    };
  }
  if (turnIndex === 3) {
    return {
      reply: "How thorough should the search be?",
      question: null,
      suggestions: [],
      part: {
        id: "thoroughness",
        step_label: "Plan · step 3 of 3 · Thoroughness",
        title: "Thoroughness",
        body: null,
        chips: null,
        options: [
          { id: "rapid", label: "Rapid overview", sub: "Up to 150 documents. A short report of 3 sections. · ~5-10 min", primary: false, reason: null },
          { id: "standard", label: "Standard report", sub: "Up to 300 documents, about 15 read in full. A report of up to 8 sections. · ~10-20 min", primary: true, reason: null },
          { id: "detailed", label: "Detailed report", sub: "Up to 600 documents, about 25 read in full with their findings extracted. A report of up to 8 sections. · ~20-30 min", primary: false, reason: null },
        ],
      },
    };
  }
  return { reply: "Noted — I'll keep that in mind for the analysis.", question: null, suggestions: [], part: null };
}

// --- The options read while the longlist builds ---

type OptionProgress = components["schemas"]["OptionProgressOut"];

/** The twelve suggested options, in scene 15's order. `foldedInto` names the
 *  option (by index) the clustering stage folds this one into. */
const MOCK_OPTION_SEEDS: ReadonlyArray<{
  name: string;
  description: string;
  origin: OptionProgress["origin"];
  foldedInto?: number;
}> = [
  { name: "Youth guarantee with a job or training offer within four months", description: "Every young person out of work for four months is offered a job, training or education.", origin: "from_evidence_search" },
  { name: "Wage subsidies for employers hiring under-25s", description: "Employers are paid towards the wages of a young person they take on.", origin: "from_evidence_search" },
  { name: "Expanded apprenticeship incentives", description: "Payments that make it cheaper for employers to offer apprenticeships.", origin: "suggested" },
  { name: "Careers advice in every secondary school", description: "A named careers adviser in each school, from year 9.", origin: "suggested" },
  { name: "Sector-based work academies", description: "Short training tied to a guaranteed interview in one sector.", origin: "suggested" },
  { name: "Mental health support in job centres", description: "A trained worker on site for young people who are out of work.", origin: "suggested" },
  { name: "Transport subsidies for young job seekers", description: "Free or cheaper travel to interviews and the first weeks of work.", origin: "suggested", foldedInto: 9 },
  { name: "Intermediate labour market programmes", description: "Paid, time-limited jobs with support, run by the local authority.", origin: "suggested" },
  { name: "Digital skills bootcamps", description: "Short, intensive courses in the digital skills employers ask for.", origin: "suggested" },
  { name: "Youth hubs co-located with Jobcentre Plus", description: "One local place for advice, training and work coaching.", origin: "suggested" },
  { name: "Enterprise allowance for young founders", description: "A weekly allowance while a young person starts a business.", origin: "added_by_you" },
  { name: "Conditionality reform for under-25s", description: "Changes to what young people on benefits must do to keep them.", origin: "added_by_you" },
];

/** The two options the clustering stage adds, found in the evidence. */
const MOCK_OPTION_ADDED: ReadonlyArray<{ name: string; description: string }> = [
  { name: "Employer-led pre-apprenticeship traineeships", description: "Employers run short placements that lead to an apprenticeship offer." },
  { name: "Benefit run-ons when a young person starts work", description: "Benefits keep being paid for a few weeks after a job starts." },
];

/** How many sources each option's search finds (140 to 410). */
const MOCK_OPTION_FOUND = [312, 240, 186, 405, 148, 270, 332, 160, 215, 380, 140, 296];

export function mockOptionId(index: number): string {
  return `b0000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`;
}

/** Child search run ids, distinct from the parent walk and from each other. */
export function mockChildRunId(index: number): string {
  return `b1000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`;
}

export const MOCK_OPTION_COUNT = MOCK_OPTION_SEEDS.length;

export function mockOptionFound(index: number): number {
  return MOCK_OPTION_FOUND[index];
}

/** Fresh rows as suggest writes them: all queued, none folded. */
export function seedMockOptionRows(): OptionProgress[] {
  return MOCK_OPTION_SEEDS.map((seed, index) => ({
    option_id: mockOptionId(index),
    name: seed.name,
    description: seed.description,
    origin: seed.origin,
    state: "included",
    merged_into_option_id: null,
    search_status: "queued",
    found: null,
  }));
}

/** The clustering stage's one change: a suggestion folds into a wider option,
 *  and two options found in the evidence join the end of the list. */
export function foldMockOptionRows(rows: OptionProgress[]): OptionProgress[] {
  const folded = rows.map((row, index) => {
    const into = MOCK_OPTION_SEEDS[index]?.foldedInto;
    return into === undefined ? row : { ...row, merged_into_option_id: mockOptionId(into) };
  });
  const added = MOCK_OPTION_ADDED.map((entry, offset): OptionProgress => ({
    option_id: mockOptionId(MOCK_OPTION_SEEDS.length + offset),
    name: entry.name,
    description: entry.description,
    origin: "clustered",
    state: "included",
    merged_into_option_id: null,
    search_status: "searched",
    found: null,
  }));
  return [...folded, ...added];
}

type StatusFields = Pick<OptionSummaryOutFixture, "status" | "status_basis" | "status_also_in" | "would_be_new">;

/** Each walk option's status against the baseline's measures, by name; an
 *  option not named here has none found. */
const MOCK_WALK_STATUSES: Readonly<Record<string, StatusFields>> = {
  "Youth guarantee with a job or training offer within four months": {
    status: "in_place",
    status_basis: { where: "England", date: "2025-04", phrase: null, home_government: "UK Government", measures: ["Youth Guarantee"] },
    status_also_in: [],
    would_be_new: "The offer could start after four months out of work, not only for 18 to 21 year olds.",
  },
  "Expanded apprenticeship incentives": {
    status: "in_place_in_part",
    status_basis: { where: "England", date: null, phrase: "payments to employers for apprentices aged 16 to 21 in England", home_government: "UK Government", measures: ["Apprenticeship levy"] },
    status_also_in: ["Scotland", "Wales"],
    would_be_new: "Incentives could cover older apprentices and smaller employers.",
  },
  "Careers advice in every secondary school": {
    status: "in_place_in_part",
    status_basis: { where: "England", date: null, phrase: "careers hubs reach most secondary schools in England", home_government: "UK Government", measures: [] },
    status_also_in: [],
    would_be_new: "Each school would have a named adviser from year 9.",
  },
  "Mental health support in job centres": {
    status: "announced",
    status_basis: { where: "England", date: "2026-04", phrase: "mental health advisers in every jobcentre", home_government: "UK Government", measures: [] },
    status_also_in: [],
    would_be_new: "Support aimed at under-25s rather than at every claimant.",
  },
  "Youth hubs co-located with Jobcentre Plus": {
    status: "in_place",
    status_basis: { where: "Great Britain", date: "2021", phrase: null, home_government: "UK Government", measures: ["Jobcentre Plus Youth Offer"] },
    status_also_in: [],
    would_be_new: "Hubs could open in the places that have none.",
  },
  "Intermediate labour market programmes": {
    status: "ended",
    status_basis: { where: "Great Britain", date: "2022-03", phrase: null, home_government: "UK Government", measures: ["Kickstart Scheme"] },
    status_also_in: [],
    would_be_new: "A local, longer version of paid placements with support.",
  },
};

const MOCK_NONE_FOUND: StatusFields = { status: "none_found", status_basis: null, status_also_in: [], would_be_new: null };

/** The stages after which the longlist read gains something, in order. */
export const MOCK_WALK_LONGLIST_STAGES = ["longlist", "longlist_status", "option_profile", "constrain", "theme", "shortlist"] as const;
export type MockWalkLonglistStage = (typeof MOCK_WALK_LONGLIST_STAGES)[number];

/** Lever types handed to the walk's options in turn once they are profiled. */
const MOCK_WALK_LEVERS = ["provide a service", "subsidise", "regulate", "inform", "convene", "invest in infrastructure"];
/** Positions (among the live rows) of the two options the constrain stage excludes. */
const MOCK_WALK_EXCLUDED_AT = [5, 7];
/** Positions of the options the shortlist stage picks. */
const MOCK_WALK_SHORTLIST_AT = [0, 1, 3];

/** The documents of a walk option that evaluated it: one in eight of those
 *  its search found. */
function mockWalkEvaluatedCount(found: number): number {
  return Math.floor(found / 8);
}

/** A walk theme's distinct documents: its options' documents, which no two
 *  walk options share (`mockWalkDocuments`), so the theme counts what its
 *  cards list. */
function mockWalkThemeDocumentCount(options: readonly { document_count: number }[]): number {
  return options.reduce((total, option) => total + option.document_count, 0);
}

/** The kinds of document a walk option's card lists, in turn. */
const MOCK_WALK_DOCUMENT_KINDS = [
  { evidence_type: "Systematic review", tier: "Strong", venue: "Campbell Systematic Reviews" },
  { evidence_type: "Local evaluation", tier: "Moderate", venue: "Local Government Studies" },
  { evidence_type: "Policy analysis", tier: null, venue: null },
] as const;

/**
 * The documents behind a walk option's card (design lane review): as many as
 * its row counts, the first `evaluated` of them evaluating it, the rest
 * describing it, each with its own id, so the card, the row and the theme
 * agree.
 */
function mockWalkDocuments(
  optionId: string,
  name: string,
  count: number,
  evaluated: number,
): components["schemas"]["OptionDocumentOut"][] {
  return Array.from({ length: count }, (_, n) => {
    const kind = MOCK_WALK_DOCUMENT_KINDS[n % MOCK_WALK_DOCUMENT_KINDS.length];
    const evaluates = n < evaluated;
    return {
      task_source_snapshot_id: `mock-walk-doc-${optionId}-${n + 1}`,
      title: `${name}: ${evaluates ? "an evaluation" : "a review of practice"} (${n + 1})`,
      role: evaluates ? "evaluated" : "described",
      evidence_type: kind.evidence_type,
      tier: kind.tier,
      year: 2014 + (n % 11),
      authors: ["A. Sampleton", "C. Mockford"],
      venue: kind.venue,
      place: "United Kingdom",
      programme_name: null,
      tried_on_kind: null,
      measured: null,
      place_detail: null,
      records_count: 1,
    };
  });
}

/**
 * `GET /longlist` while the walk builds: the same option ids as the options
 * read (folded rows left out, as the API leaves them), growing stage by stage.
 * `stage` is the last stage that completed. After `longlist` each row has its
 * document count only; `option_profile` adds the lever lines; `constrain`
 * excludes two options with a one-line reason; `theme` groups the included
 * options; `shortlist` marks the picks.
 */
export function mockWalkLonglist(
  rows: readonly OptionProgress[],
  stage: MockWalkLonglistStage,
): components["schemas"]["LonglistOut"] {
  const reached = (target: MockWalkLonglistStage) =>
    MOCK_WALK_LONGLIST_STAGES.indexOf(stage) >= MOCK_WALK_LONGLIST_STAGES.indexOf(target);
  const live = rows.filter((row) => row.merged_into_option_id == null);
  const options = live.map((row, position): OptionSummaryOutFixture => {
    const excluded = reached("constrain") && MOCK_WALK_EXCLUDED_AT.includes(position);
    const picked = reached("shortlist") && !excluded && MOCK_WALK_SHORTLIST_AT.includes(position);
    const profiled = reached("option_profile");
    return {
      ...(reached("longlist_status") ? (MOCK_WALK_STATUSES[row.name] ?? MOCK_NONE_FOUND) : {}),
      option_id: row.option_id,
      name: row.name,
      description: row.description,
      outcomes_served: [],
      origin: row.origin,
      state: excluded ? "excluded" : "included",
      exclusion: excluded
        ? { by: "constrain", constraint: MOCK_LONGLIST_FUNDING_CONSTRAINT, reason: "A local authority cannot fund this directly." }
        : null,
      no_in_scope_evidence: false,
      primary_lever_type: profiled ? MOCK_WALK_LEVERS[position % MOCK_WALK_LEVERS.length] : null,
      lever_none_fits_reason: null,
      lever_reason: null,
      secondary_lever_types: [],
      ambition: profiled && position % 4 === 1 ? "more" : null,
      ambition_reason: profiled ? "Builds on what local teams already run rather than adding a new body." : null,
      profile: null,
      authority: null,
      taxonomy_version: "lever-types-v1",
      document_count: row.found ?? 0,
      evaluated_count: mockWalkEvaluatedCount(row.found ?? 0),
      relations: [],
      search_pending: false,
      evaluated_countries:
        mockWalkEvaluatedCount(row.found ?? 0) > 0
          ? [{ country: "United Kingdom", documents: mockWalkEvaluatedCount(row.found ?? 0) }]
          : [],
      outcomes_evaluated: 0,
      outcomes_total: 2,
      shortlist: picked ? { state: "proposed", reason: "Mock reason: names a fact on the card." } : null,
      maturity: null,
    };
  });
  const included = options.filter((option) => option.state === "included");
  const half = Math.ceil(included.length / 2);
  const themes = reached("theme")
    ? [
        {
          theme_id: MOCK_LONGLIST_THEME_ID_CONDITIONALITY,
          name: "Conditionality and support",
          description: "Options that attach an obligation or targeted help to the existing offer.",
          option_ids: included.slice(0, half).map((option) => option.option_id),
          document_count: mockWalkThemeDocumentCount(included.slice(0, half)),
        },
        {
          theme_id: MOCK_LONGLIST_THEME_ID_UNIVERSAL_OFFER,
          name: "A universal offer",
          description: "A single, non-conditional offer replacing today's patchwork.",
          option_ids: included.slice(half).map((option) => option.option_id),
          document_count: mockWalkThemeDocumentCount(included.slice(half)),
        },
      ]
    : [];
  const base = mockLonglist();
  return {
    ...base,
    counts: {
      options: options.length,
      themes: themes.length,
      included: included.length,
      excluded: options.length - included.length,
      no_in_scope: 0,
      none_fits: 0,
    },
    themes,
    unthemed_option_ids: reached("theme") ? [] : options.map((option) => option.option_id),
    options,
  };
}

/**
 * The finished longlist after a mock walk: the same
 * options the build showed, themed, as working cards (a card per option, so
 * the verbs and Suggest more act on them). Built from the build's last read.
 */
export function mockWalkOptionCards(
  built: components["schemas"]["LonglistOut"],
): components["schemas"]["OptionOut"][] {
  return (built.options ?? []).map((summary) => ({
    ...buildMockAddedOption(summary.name),
    ...summary,
    design: {
      name: summary.name,
      description: summary.description,
      design_features: [summary.name],
      outcomes_served: [],
      assumed: [],
      version: 1,
    },
    design_features: [summary.name],
    shortlist: summary.shortlist ?? null,
    maturity: summary.maturity ?? null,
    documents: mockWalkDocuments(summary.option_id, summary.name, summary.document_count, summary.evaluated_count),
  }));
}

// --- The options-scoping baseline gate -------------

export const MOCK_BASELINE_CHECK_IN_ID = "4c1acbe7-c4a1-4e0b-8d5a-bb25ea2ef635";

const MOCK_SCOPING_TURN_IDS = {
  plan: "60000000-0000-4000-8000-000000000011",
  answer: "60000000-0000-4000-8000-000000000012",
  decision: "60000000-0000-4000-8000-000000000013",
} as const;

/**
 * The baseline gate's check-in (`baseline_confirm`) — the one steer point on
 * the scoping lattice. Its bundle carries what the card shows: the plan
 * settings the walk ran from.
 */
export const mockBaselineGateCheckIn: components["schemas"]["CheckInOut"] = {
  check_in_id: MOCK_BASELINE_CHECK_IN_ID,
  kind: "baseline_confirm",
  boundary: "after_component",
  component: "baseline_write",
  stage: "baseline_write",
  render: [
    "Does the plan still look right now you have the baseline?",
    "Settings",
    "Target unit: 16-24 year-olds at risk of becoming NEET",
    "Where: United Kingdom",
    "Outcomes: NEET rate at 6 months; Sustained employment or training at 12 months",
    "Depth: standard",
  ].join("\n"),
  options: [
    {
      id: "confirm_plan",
      label: "Confirm plan and build longlist",
      description: "Accept the plan as it stands and go on to the longlist.",
      requires_user_input: false,
      suggested: false,
      why: null,
      endorsement: null,
    },
    {
      id: "change_plan",
      label: "Change the plan",
      description: "Stop here and edit the plan; the baseline you have read is kept.",
      requires_user_input: false,
      suggested: false,
      why: null,
      endorsement: null,
    },
  ],
  triggers: [],
  bundle: {
    settings: {
      target_unit: "16-24 year-olds at risk of becoming NEET",
      where: "United Kingdom",
      outcomes: ["NEET rate at 6 months", "Sustained employment or training at 12 months"],
      // The label the user sees, as the server sends it; the mock
      // plan's appetite is `mostly_tried`.
      risk_appetite: "Balanced: mostly evaluated, plus one or two not yet evaluated",
    },
  },
  segment_reentry_allowed: false,
  rerun_component: "synthesise",
  status: "pending",
  created_at: "2026-07-21T09:44:00Z",
  sequence: 44,
};

/** A grounded answer to a question asked at the gate: one claim, one
 *  citation, rendered by the chat's own citation renderer. */
export function mockScopingAnswerTurn(
  clientTurnId: string,
  message: string,
  turnIndex: number,
  createdAt: string,
): components["schemas"]["TaskAgentTranscriptTurnOut"] {
  const answer =
    "The baseline holds one study of school-based careers advice; it does not cover young people who have already left education [1].";
  return {
    client_turn_id: clientTurnId,
    turn_index: turnIndex,
    user_message: message,
    reply: answer,
    suggestions: [],
    part: null,
    capability: "options_scoping",
    kind: "answer",
    answer: {
      citations: [
        {
          n: 1,
          id: MOCK_CHAT_CITATION_CHUNK_ID,
          chunk_id: MOCK_CHAT_CITATION_CHUNK_ID,
          source_id: mockEvidence[0].source_id,
          source_title: mockEvidence[0].title,
          quote: MOCK_CHAT_CITATION_QUOTE,
        },
      ],
      claims: [
        {
          claim_id: MOCK_CHAT_CLAIM_ID,
          text: "The baseline holds one study of school-based careers advice",
          span: [0, 57],
          citation_ns: [1],
        },
      ],
      enrichment: null,
      handoff: null,
      warning_not_evidence_checked: false,
      stopped_before_evidence_check: false,
    },
    status: "completed",
    created_at: createdAt,
    completed_at: createdAt,
  };
}

/** The decision turn the gate's card decision leaves in the thread. */
export function mockScopingDecisionTurn(
  optionId: string,
  label: string,
  turnIndex: number,
  createdAt: string,
): components["schemas"]["TaskAgentTranscriptTurnOut"] {
  return {
    client_turn_id: MOCK_SCOPING_TURN_IDS.decision,
    turn_index: turnIndex,
    user_message: label,
    reply: null,
    suggestions: [],
    part: null,
    capability: "options_scoping",
    kind: "decision",
    decision: {
      option_id: optionId,
      label,
      check_in_id: MOCK_BASELINE_CHECK_IN_ID,
      capability_run_id: MOCK_RUN_ID,
      plan_version: 1,
      opened_run: null,
    },
    status: "completed",
    created_at: createdAt,
    completed_at: createdAt,
  };
}

// The longlist's three surfaces (list view, reduced grid, option card): a
// longlist walk on `mockScopingPlanReady`'s NEET/Tower Hamlets plan, two
// themes and four options exercising every state the views must render —
// one clustered and excluded (breaks the funding requirement, and part of
// the package below), one suggested with no in-scope evidence, one added by
// the user with zero documents (its own option search found nothing yet),
// and one package bundling the excluded option.

type OptionOutFixture = components["schemas"]["OptionOut"];
type OptionSummaryOutFixture = components["schemas"]["OptionSummaryOut"];

export const MOCK_LONGLIST_RUN_ID = "a0000000-0000-4000-8000-000000000001";
export const MOCK_LONGLIST_WALK_ID = "a0000000-0000-4000-8000-000000000002";
export const MOCK_LONGLIST_THEME_ID_CONDITIONALITY = "a0000000-0000-4000-8000-000000000020";
export const MOCK_LONGLIST_THEME_ID_UNIVERSAL_OFFER = "a0000000-0000-4000-8000-000000000021";
export const MOCK_OPTION_ID_EXCLUDED = "a0000000-0000-4000-8000-000000000010";
export const MOCK_OPTION_ID_NO_IN_SCOPE = "a0000000-0000-4000-8000-000000000011";
export const MOCK_OPTION_ID_ADDED_BY_YOU = "a0000000-0000-4000-8000-000000000012";
export const MOCK_OPTION_ID_PACKAGE = "a0000000-0000-4000-8000-000000000013";

const MOCK_LONGLIST_RESTRICTION_TEXT = "Evidence from the UK and other high-income countries only";
const MOCK_LONGLIST_FUNDING_CONSTRAINT = "Only include options a local authority can fund directly";
const MOCK_LONGLIST_COST_PREFERENCE = "Prefer options with a lower cost per participant";

type ProfileFixture = NonNullable<OptionOutFixture["profile"]>;

/** One nine-line profile for a longlist fixture: a sentence per line and a
 *  mark where the option stands out (`who_decides` and `dependencies` never
 *  carry one). */
function mockProfile(
  marks: Partial<Record<"cost" | "time_to_set_up" | "time_to_effect" | "workforce" | "coordination" | "delivery_complexity" | "potential_impact", "less" | "more">>,
  settings: string[],
  actsOn: string[] = [],
): ProfileFixture {
  const line = (key: ProfileFixture["lines"][number]["key"], sentence: string) => ({
    key,
    sentence,
    mark: key === "who_decides" || key === "dependencies" ? null : (marks[key] ?? null),
  });
  return {
    lines: [
      line("cost", "Costs are mostly staff time; no capital spend is reported."),
      line("time_to_set_up", "Local teams could start within a year using existing contracts."),
      line("time_to_effect", "Effects on the NEET rate show after about two years."),
      line("workforce", "Needs trained advisers in every area, drawn from current staff."),
      line("who_decides", "The local authority decides, with the Department for Work and Pensions consulted."),
      line("dependencies", "Depends on shared data between schools and Jobcentre Plus."),
      line("coordination", "Schools, Jobcentres and councils must agree who refers whom."),
      line("delivery_complexity", "One referral route; few moving parts once the data is shared."),
      line("potential_impact", "Moderate if it works: it targets late referral, a main driver of the baseline; would apply to 16 to 24 year olds, tried on 18 to 24 year olds; the records describe proposals only."),
    ],
    settings,
    // Whom it acts on directly, the setting call's words.
    acts_on: actsOn,
  };
}

/** One full `OptionOut` (the card) per longlist option, keyed by id — the
 *  single source both `GET /options/{id}` and the two GETs' summaries
 *  project from, and the exclude/include/add handlers mutate in place. */
export const mockLonglistOptionCards: Record<string, OptionOutFixture> = {
  [MOCK_OPTION_ID_EXCLUDED]: {
    option_id: MOCK_OPTION_ID_EXCLUDED,
    name: "National sanctions regime",
    description: "A statutory duty on the local authority to withdraw benefits from NEET young people who refuse an offer.",
    design: {
      name: "National sanctions regime",
      description: "A statutory duty on the local authority to withdraw benefits from NEET young people who refuse an offer.",
      design_features: [
        "a duty to withdraw benefits on refusal of an offer",
        "administered by the local authority",
        "applies after one missed offer",
      ],
      outcomes_served: ["NEET rate at 6 months"],
      assumed: [],
      version: 1,
    },
    design_features: ["a duty to withdraw benefits on refusal of an offer", "administered by the local authority", "applies after one missed offer"],
    outcomes_served: ["NEET rate at 6 months"],
    origin: "clustered",
    state: "excluded",
    exclusion: {
      by: "constrain",
      constraint: MOCK_LONGLIST_FUNDING_CONSTRAINT,
      reason: "A local authority cannot withdraw a national benefit directly.",
    },
    no_in_scope_evidence: false,
    primary_lever_type: "enforce existing powers",
    lever_none_fits_reason: null,
    lever_reason: "The council withholds a benefit payment when a young person refuses an offer.",
    secondary_lever_types: ["regulate"],
    ambition: "more",
    ambition_reason: "Changes who is entitled to a national benefit, not just how it is delivered.",
    profile: mockProfile({ cost: "less", time_to_effect: "more", coordination: "more", potential_impact: "more" }, ["Jobcentre", "Secondary school"], ["young jobseekers", "work coaches", "councils"]),
    authority: {
      label: "needs_action_by",
      body: "the Department for Work and Pensions",
      reason: "The benefit is set nationally, so a council cannot change it alone.",
    },
    taxonomy_version: "lever-types-v1",
    document_count: 6,
    evaluated_count: 3,
    relations: [{ kind: "part_of", other_option_id: MOCK_OPTION_ID_PACKAGE, other_name: "Universal youth offer bundle" }],
    search_pending: false,
    run_id: MOCK_LONGLIST_RUN_ID,
    capability_run_id: MOCK_LONGLIST_WALK_ID,
    plan_version: 1,
    evaluated_countries: [{ country: "United Kingdom", documents: 2 }],
    outcomes_evaluated: 1,
    outcomes_total: 2,
    place_sentences: [
      { place: "United Kingdom", sentence: "One moderate local evaluation of the Benefit sanctions pilot in England measured the NEET rate at 6 months in 18-24 year-olds.", generated: true, where: true },
      { place: "Several countries", sentence: "1 strong systematic review with 18-24 year-olds, measuring NEET rate at 6 months.", generated: false, where: false },
    ],
    evidence: {
      outcome_counts: {
        evaluating_documents: 3,
        by_outcome: [{ outcome: "NEET rate at 6 months", documents: 3, evaluated: 3 }],
      },
    },
    judgements: [
      { constraint_id: "relevant", constraint_text: "Relevant to the stated outcomes", verdict: "passes", reason: "Targets the NEET rate directly." },
      { constraint_id: "distinct", constraint_text: "Distinct from the other options", verdict: "passes", reason: "No other option on the list withdraws benefits." },
      { constraint_id: "in_scope", constraint_text: "Within scope", verdict: "passes", reason: "Its evidence is drawn from the plan's country group." },
      { constraint_id: "req-1", constraint_text: MOCK_LONGLIST_FUNDING_CONSTRAINT, verdict: "breaks", reason: "A local authority cannot withdraw a national benefit directly." },
    ],
    guesses: [
      { constraint_id: "pref-1", constraint_text: MOCK_LONGLIST_COST_PREFERENCE, guess: "likely a low cost per participant", leaning: "likely_meets" },
    ],
    in_scope: null,
    documents: [
      { task_source_snapshot_id: "mock-doc-a1", title: "Conditionality and NEET outcomes: a local authority review", role: "evaluated", evidence_type: "Local evaluation", tier: "Moderate", year: 2022, authors: ["R. Hollis", "M. Okafor"], venue: "Local Government Studies", place: "United Kingdom", programme_name: "Benefit sanctions pilot", tried_on_kind: "18-24 year-olds", measured: "NEET rate at 6 months", place_detail: "England", records_count: 1 },
      { task_source_snapshot_id: "mock-doc-a2", title: "Benefit sanctions for young jobseekers: a systematic review", role: "evaluated", evidence_type: "Systematic review", tier: "Strong", year: 2020, authors: ["J. Fenwick", "L. Garcia", "P. Shah"], venue: "Campbell Systematic Reviews", place: "multiple countries", programme_name: null, tried_on_kind: "18-24 year-olds", measured: "NEET rate at 6 months", place_detail: null, records_count: 2 },
      { task_source_snapshot_id: null, title: "National activation policy briefing", role: "mentioned", evidence_type: "Policy analysis", tier: null, year: 2023, authors: ["Department for Work and Pensions"], venue: null, place: "United Kingdom", programme_name: null, tried_on_kind: null, measured: null, place_detail: null, records_count: 0 },
    ],
  },
  [MOCK_OPTION_ID_NO_IN_SCOPE]: {
    option_id: MOCK_OPTION_ID_NO_IN_SCOPE,
    name: "School-based mentoring",
    description: "Trained mentors work one-to-one with pupils identified as at risk of becoming NEET.",
    design: {
      name: "School-based mentoring",
      description: "Trained mentors work one-to-one with pupils identified as at risk of becoming NEET.",
      design_features: ["one-to-one mentoring", "delivered in the school", "targeted at pupils flagged as at risk"],
      outcomes_served: ["NEET rate at 6 months"],
      assumed: [],
      version: 1,
    },
    design_features: ["one-to-one mentoring", "delivered in the school", "targeted at pupils flagged as at risk"],
    outcomes_served: ["NEET rate at 6 months"],
    origin: "suggested",
    state: "included",
    exclusion: null,
    no_in_scope_evidence: true,
    primary_lever_type: "provide a service",
    lever_none_fits_reason: null,
    secondary_lever_types: [],
    ambition: null,
    ambition_reason: "Adds support alongside the existing offer rather than changing who runs it.",
    profile: mockProfile({ workforce: "more", time_to_set_up: "less" }, ["Secondary school"], ["pupils", "mentors"]),
    authority: {
      label: "within_your_power",
      body: null,
      reason: "A council can commission mentors through its existing school contracts.",
    },
    taxonomy_version: "lever-types-v1",
    document_count: 4,
    evaluated_count: 2,
    evaluated_countries: [
      { country: "Australia", documents: 1 },
      { country: "Canada", documents: 1 },
    ],
    place_sentences: [
      { place: "Australia", sentence: "1 limited local evaluation with secondary school pupils in Victoria, measuring school engagement.", generated: false, where: false },
      { place: "Canada", sentence: "One moderate local evaluation in Ontario measured the NEET rate at 6 months in pupils at risk of becoming NEET.", generated: true, where: false },
    ],
    outcomes_evaluated: 1,
    outcomes_total: 2,
    relations: [],
    search_pending: false,
    run_id: MOCK_LONGLIST_RUN_ID,
    capability_run_id: MOCK_LONGLIST_WALK_ID,
    plan_version: 1,
    evidence: {
    },
    judgements: [
      { constraint_id: "relevant", constraint_text: "Relevant to the stated outcomes", verdict: "passes", reason: "Targets pupils at risk of the NEET outcome." },
      { constraint_id: "distinct", constraint_text: "Distinct from the other options", verdict: "passes", reason: "No other option delivers one-to-one mentoring." },
      { constraint_id: "in_scope", constraint_text: "Within scope", verdict: "cannot_check", reason: "None of its documents pass the plan's evidence restriction." },
      { constraint_id: "req-1", constraint_text: MOCK_LONGLIST_FUNDING_CONSTRAINT, verdict: "passes", reason: "Delivered through the school's existing budget." },
    ],
    guesses: [
      { constraint_id: "pref-1", constraint_text: MOCK_LONGLIST_COST_PREFERENCE, guess: "likely a low cost per participant", leaning: "likely_meets" },
    ],
    in_scope: { restriction: MOCK_LONGLIST_RESTRICTION_TEXT, in_scope_documents: 0, documents: 4 },
    documents: [
      { task_source_snapshot_id: "mock-doc-b1", title: "Peer mentoring for at-risk pupils in Ontario schools", role: "evaluated", evidence_type: "Local evaluation", tier: "Moderate", year: 2019, authors: ["K. Tremblay"], venue: "Canadian Journal of Education", place: "Canada", programme_name: null, tried_on_kind: "pupils at risk of becoming NEET", measured: "NEET rate at 6 months", place_detail: "Ontario", records_count: 1 },
      { task_source_snapshot_id: "mock-doc-b2", title: "School mentoring and NEET risk: an Australian cohort study", role: "evaluated", evidence_type: "Local evaluation", tier: "Limited", year: 2021, authors: ["S. Nguyen", "D. Walsh"], venue: "Journal of Adolescence", place: "Australia", programme_name: null, tried_on_kind: "secondary school pupils", measured: "school engagement", place_detail: "Victoria", records_count: 1 },
      { task_source_snapshot_id: "mock-doc-b3", title: "Mentoring programmes for disengaged youth: a scoping review", role: "described", evidence_type: "Policy analysis", tier: null, year: 2018, authors: ["H. Price"], venue: "Youth Studies Review", place: "other", programme_name: null, tried_on_kind: "young people", measured: null, place_detail: "English-speaking countries", records_count: 1 },
      { task_source_snapshot_id: "mock-doc-b4", title: "Youth mentoring outcomes: unclear geography", role: "recommended", evidence_type: "Local evaluation", tier: "Moderate", year: null, authors: [], venue: null, place: "not stated", programme_name: null, tried_on_kind: "young people", measured: null, place_detail: null, records_count: 1 },
    ],
  },
  [MOCK_OPTION_ID_ADDED_BY_YOU]: {
    option_id: MOCK_OPTION_ID_ADDED_BY_YOU,
    name: "Youth guarantee",
    description: "Every young person out of work for four months is offered a job, training or education.",
    design: {
      name: "Youth guarantee",
      description: "Every young person out of work for four months is offered a job, training or education.",
      design_features: [
        "an offer within four months of leaving work or education",
        "a job, apprenticeship, training or education place",
        "delivered through Jobcentre Plus",
      ],
      outcomes_served: ["NEET rate at 6 months"],
      assumed: ["delivered through Jobcentre Plus"],
      version: 1,
    },
    design_features: [
      "an offer within four months of leaving work or education",
      "a job, apprenticeship, training or education place",
      "delivered through Jobcentre Plus",
    ],
    outcomes_served: ["NEET rate at 6 months"],
    origin: "added_by_you",
    state: "included",
    exclusion: null,
    no_in_scope_evidence: false,
    primary_lever_type: null,
    lever_none_fits_reason: "The design bundles an offer, an obligation and a delivery channel — no single instrument fits yet.",
    secondary_lever_types: [],
    ambition: null,
    ambition_reason: null,
    profile: null,
    authority: null,
    taxonomy_version: "lever-types-v1",
    document_count: 0,
    evaluated_count: 0,
    evaluated_countries: [],
    outcomes_evaluated: 0,
    outcomes_total: 2,
    relations: [],
    search_pending: false,
    run_id: MOCK_LONGLIST_RUN_ID,
    capability_run_id: MOCK_LONGLIST_WALK_ID,
    plan_version: 1,
    evidence: {
    },
    judgements: [],
    guesses: [],
    in_scope: null,
    documents: [],
  },
  [MOCK_OPTION_ID_PACKAGE]: {
    option_id: MOCK_OPTION_ID_PACKAGE,
    name: "Universal youth offer bundle",
    description: "A single application bringing together careers advice, apprenticeships and training places under one offer.",
    design: {
      name: "Universal youth offer bundle",
      description: "A single application bringing together careers advice, apprenticeships and training places under one offer.",
      design_features: ["one application", "careers advice, apprenticeships and training places", "delivered through Jobcentre Plus"],
      outcomes_served: ["NEET rate at 6 months", "Sustained employment or training at 12 months"],
      assumed: [],
      version: 1,
    },
    design_features: ["one application", "careers advice, apprenticeships and training places", "delivered through Jobcentre Plus"],
    outcomes_served: ["NEET rate at 6 months", "Sustained employment or training at 12 months"],
    origin: "suggested",
    state: "included",
    exclusion: null,
    no_in_scope_evidence: false,
    primary_lever_type: "regulate",
    lever_none_fits_reason: null,
    secondary_lever_types: ["provide a service"],
    ambition: "less",
    ambition_reason: "Reorganises the existing offer into one application rather than adding anything new.",
    profile: mockProfile({ cost: "less", delivery_complexity: "more", time_to_set_up: "less", potential_impact: "less" }, ["Jobcentre", "Community centre"], ["young people", "employers", "councils"]),
    authority: { label: "unclear", body: null, reason: "The sources do not say who could merge the application routes." },
    taxonomy_version: "lever-types-v1",
    document_count: 9,
    evaluated_count: 5,
    evaluated_countries: [{ country: "United Kingdom", documents: 3 }],
    place_sentences: [
      { place: "United Kingdom", sentence: "One very strong systematic review of the Youth Guarantee in England measured the NEET rate at 6 months in 18-24 year-olds.", generated: true, where: true },
      { place: "Place not stated", sentence: "One strong local evaluation measured sustained employment or training at 12 months in 16-24 year-olds.", generated: true, where: false },
    ],
    outcomes_evaluated: 2,
    outcomes_total: 2,
    relations: [{ kind: "has_part", other_option_id: MOCK_OPTION_ID_EXCLUDED, other_name: "National sanctions regime" }],
    search_pending: false,
    run_id: MOCK_LONGLIST_RUN_ID,
    capability_run_id: MOCK_LONGLIST_WALK_ID,
    plan_version: 1,
    evidence: {
    },
    judgements: [
      { constraint_id: "relevant", constraint_text: "Relevant to the stated outcomes", verdict: "passes", reason: "Serves both stated outcomes." },
      { constraint_id: "distinct", constraint_text: "Distinct from the other options", verdict: "passes", reason: "The only option combining the existing offer into one application." },
      { constraint_id: "in_scope", constraint_text: "Within scope", verdict: "passes", reason: "Its evidence is drawn from the plan's country group." },
      { constraint_id: "req-1", constraint_text: MOCK_LONGLIST_FUNDING_CONSTRAINT, verdict: "passes", reason: "Delivered through the local authority's existing Jobcentre Plus partnership." },
    ],
    guesses: [
      { constraint_id: "pref-1", constraint_text: MOCK_LONGLIST_COST_PREFERENCE, guess: "cannot say on cost from the design alone", leaning: "cannot_say" },
    ],
    in_scope: null,
    documents: [
      { task_source_snapshot_id: "mock-doc-d1", title: "Single-application youth guarantees: a systematic review", role: "evaluated", evidence_type: "Systematic review", tier: "Very strong", year: 2024, authors: ["A. Brennan", "T. Iqbal"], venue: "Campbell Systematic Reviews", place: "United Kingdom", programme_name: "Youth Guarantee", tried_on_kind: "18-24 year-olds", measured: "NEET rate at 6 months", place_detail: "England", records_count: 1 },
      { task_source_snapshot_id: "mock-doc-d2", title: "Combining careers advice and apprenticeships: a local evaluation", role: "evaluated", evidence_type: "Local evaluation", tier: "Strong", year: 2021, authors: ["C. Morgan"], venue: "Learning and Work Institute", place: "multiple countries", programme_name: null, tried_on_kind: "16-24 year-olds", measured: "Sustained employment or training at 12 months", place_detail: null, records_count: 2 },
      { task_source_snapshot_id: "mock-doc-d3", title: "One-stop youth offers outside the UK: a policy analysis", role: "described", evidence_type: "Policy analysis", tier: "Moderate", year: 2017, authors: ["F. Becker", "U. Klein"], venue: null, place: "Germany", programme_name: "Jugendberufsagentur", tried_on_kind: "young people", measured: "apprenticeship starts", place_detail: "Hamburg", records_count: 1 },
    ],
  },
};

/** Project one option card down to the list/grid's summary shape (the same
 *  fields `GET /longlist` returns for each option). */
export function toLonglistOptionSummary(option: OptionOutFixture): OptionSummaryOutFixture {
  return {
    option_id: option.option_id,
    name: option.name,
    description: option.description,
    outcomes_served: option.outcomes_served,
    origin: option.origin,
    state: option.state,
    exclusion: option.exclusion,
    no_in_scope_evidence: option.no_in_scope_evidence,
    primary_lever_type: option.primary_lever_type,
    lever_none_fits_reason: option.lever_none_fits_reason,
    lever_reason: option.lever_reason,
    secondary_lever_types: option.secondary_lever_types,
    ambition: option.ambition,
    ambition_reason: option.ambition_reason,
    profile: option.profile,
    authority: option.authority,
    taxonomy_version: option.taxonomy_version,
    document_count: option.document_count,
    evaluated_count: option.evaluated_count,
    relations: option.relations,
    search_pending: option.search_pending,
    evaluated_countries: option.evaluated_countries,
    outcomes_evaluated: option.outcomes_evaluated,
    outcomes_total: option.outcomes_total,
    shortlist: option.shortlist ?? null,
    maturity: option.maturity ?? null,
    status: option.status ?? null,
    status_basis: option.status_basis ?? null,
    status_also_in: option.status_also_in ?? [],
    would_be_new: option.would_be_new ?? null,
    assessment: option.assessment ?? null,
  };
}

// Each option's status against the baseline's measures.
Object.assign(mockLonglistOptionCards[MOCK_OPTION_ID_EXCLUDED], MOCK_NONE_FOUND);
Object.assign(mockLonglistOptionCards[MOCK_OPTION_ID_NO_IN_SCOPE], {
  status: "in_place_in_part",
  status_basis: { where: "Tower Hamlets", date: null, phrase: "mentoring in some of the borough's secondary schools", home_government: "UK Government", measures: [] },
  status_also_in: ["Scotland"],
  would_be_new: "Every secondary school in the borough would offer it.",
} satisfies StatusFields);
Object.assign(mockLonglistOptionCards[MOCK_OPTION_ID_PACKAGE], {
  status: "announced",
  status_basis: { where: "England", date: "2025-08", phrase: "foundation apprenticeships for 16 to 21 year olds", home_government: "UK Government", measures: ["Foundation apprenticeships"] },
  status_also_in: [],
  would_be_new: "One offer joining the guarantee, apprenticeships and local support.",
} satisfies StatusFields);
Object.assign(mockLonglistOptionCards[MOCK_OPTION_ID_ADDED_BY_YOU], MOCK_NONE_FOUND);

/** The shortlist's in-memory state: the note, whether the
 *  proposal is stale against the plan's appetite, and the appetite the
 *  mock's plan holds. The shortlist routes in `api.ts` change it. */
export const mockShortlistState: { note: string | null; stale: boolean; inputsChanged: boolean; placesAt: string[] } = {
  note: null,
  stale: false,
  inputsChanged: false,
  // The places the note was written against: `note_stale` once
  // the places now held differ.
  placesAt: [],
};

/** The option ids holding a place now (proposed or added by you), sorted. */
export function mockCurrentPlaces(): string[] {
  return Object.values(mockLonglistOptionCards)
    .filter((card) => card.shortlist?.state === "proposed" || card.shortlist?.state === "added_by_you")
    .map((card) => card.option_id)
    .sort();
}

/** Whether the note was written against other places than these. */
export function mockNoteStale(): boolean {
  if (mockShortlistState.note == null) return false;
  const now = mockCurrentPlaces();
  const at = [...mockShortlistState.placesAt].sort();
  return now.length !== at.length || now.some((id, index) => id !== at[index]);
}

/** Places the shortlist fills up to. */
export const MOCK_SHORTLIST_PLACES_TARGET = 5;

/** Put the shortlist fixtures back to where they start: one pick with a
 *  reason (the bundle), one place added by you, one pick set aside, a
 *  maturity rung on every option and a note. Runs at load and on
 *  `resetMockScenario`. */
export function resetMockShortlist() {
  const cards = mockLonglistOptionCards;
  cards[MOCK_OPTION_ID_PACKAGE].shortlist = { state: "proposed", reason: "Mock reason: names a fact on the card." };
  cards[MOCK_OPTION_ID_ADDED_BY_YOU].shortlist = { state: "added_by_you", reason: null };
  cards[MOCK_OPTION_ID_NO_IN_SCOPE].shortlist = { state: "set_aside", reason: null };
  cards[MOCK_OPTION_ID_EXCLUDED].shortlist = null;
  cards[MOCK_OPTION_ID_EXCLUDED].maturity = {
    rung: "evaluated",
    design_mix: "1 RCT, 2 observational",
    none_in_your_setting: false,
    latest_evaluation_year: 2021,
    stale: false,
  };
  cards[MOCK_OPTION_ID_NO_IN_SCOPE].maturity = {
    rung: "evaluated",
    design_mix: "2 observational",
    none_in_your_setting: true,
    latest_evaluation_year: 2016,
    stale: true,
  };
  cards[MOCK_OPTION_ID_ADDED_BY_YOU].maturity = {
    rung: "proposal_only",
    design_mix: "",
    none_in_your_setting: false,
    latest_evaluation_year: null,
    stale: false,
  };
  cards[MOCK_OPTION_ID_PACKAGE].maturity = {
    rung: "reviewed",
    design_mix: "1 systematic review, 4 observational",
    none_in_your_setting: false,
    latest_evaluation_year: 2023,
    stale: false,
  };
  for (const id of mockLonglistExtraOptionIds) mockLonglistOptionCards[id].shortlist = null;
  mockShortlistState.note = "Mock note: nothing here tackles the wider labour market.";
  mockShortlistState.stale = false;
  mockShortlistState.inputsChanged = false;
  mockShortlistState.placesAt = mockCurrentPlaces();
}

/** Option ids added by hand or by chat verb since the walk built the four
 *  fixture options above (`POST /options`, `mockFetch`) — always unthemed,
 *  like a real rebuild's new entrants. */
export const mockLonglistExtraOptionIds: string[] = [];
resetMockShortlist();

/** Build one `OptionOut` for `POST /options` (the button's and the chat
 *  verb's shared path): minted *added by you*, zero documents, not yet
 *  typed — an option search would fill it in, which the mock does not run. */
export function buildMockAddedOption(text: string): OptionOutFixture {
  const name = text.trim().length > 0 ? text.trim() : "New option";
  return {
    option_id: crypto.randomUUID(),
    name,
    description: name,
    design: {
      name,
      description: name,
      design_features: [name],
      outcomes_served: [],
      assumed: [],
      version: 1,
    },
    design_features: [name],
    outcomes_served: [],
    origin: "added_by_you",
    state: "included",
    exclusion: null,
    no_in_scope_evidence: false,
    primary_lever_type: null,
    lever_none_fits_reason: "Not yet typed — its option search hasn't returned.",
    secondary_lever_types: [],
    ambition: null,
    ambition_reason: null,
    profile: null,
    authority: null,
    taxonomy_version: "lever-types-v1",
    document_count: 0,
    evaluated_count: 0,
    evaluated_countries: [],
    outcomes_evaluated: 0,
    outcomes_total: 2,
    relations: [],
    search_pending: false,
    run_id: MOCK_LONGLIST_RUN_ID,
    capability_run_id: MOCK_LONGLIST_WALK_ID,
    plan_version: 1,
    evidence: {
    },
    judgements: [],
    guesses: [],
    in_scope: null,
    documents: [],
  };
}

/** `GET /tasks/{id}/longlist` — two themes, four options, in themed-first
 *  order (the package's theme before "No theme"'s single added-by-you
 *  option), built from `mockLonglistOptionCards` so the summary and the
 *  card never drift apart. Any option added since (`mockLonglistExtraOptionIds`)
 *  appends unthemed, like a real rebuild's new entrants. */
/** A longlist theme's distinct documents across its options, each once,
 * as the server counts them. */
export function mockThemeDocumentCount(optionIds: string[]): number {
  return new Set(
    optionIds.flatMap((optionId) =>
      (mockLonglistOptionCards[optionId]?.documents ?? [])
        .map((document) => document.task_source_snapshot_id)
        .filter((id): id is string => id != null),
    ),
  ).size;
}

export function mockLonglist(): components["schemas"]["LonglistOut"] {
  const options = [
    MOCK_OPTION_ID_EXCLUDED,
    MOCK_OPTION_ID_NO_IN_SCOPE,
    MOCK_OPTION_ID_PACKAGE,
    MOCK_OPTION_ID_ADDED_BY_YOU,
    ...mockLonglistExtraOptionIds,
  ].map((optionId) => toLonglistOptionSummary(mockLonglistOptionCards[optionId]));
  return {
    run_id: MOCK_LONGLIST_RUN_ID,
    capability_run_id: MOCK_LONGLIST_WALK_ID,
    plan_version: 1,
    counts: {
      options: options.length,
      themes: 2,
      included: options.filter((option) => option.state === "included").length,
      excluded: options.filter((option) => option.state === "excluded").length,
      no_in_scope: options.filter((option) => option.no_in_scope_evidence).length,
      none_fits: options.filter((option) => option.primary_lever_type == null).length,
    },
    themes: [
      {
        theme_id: MOCK_LONGLIST_THEME_ID_CONDITIONALITY,
        name: "Conditionality and support",
        description: "Options that attach an obligation or targeted help to the existing offer.",
        option_ids: [MOCK_OPTION_ID_EXCLUDED, MOCK_OPTION_ID_NO_IN_SCOPE],
        document_count: mockThemeDocumentCount([MOCK_OPTION_ID_EXCLUDED, MOCK_OPTION_ID_NO_IN_SCOPE]),
      },
      {
        theme_id: MOCK_LONGLIST_THEME_ID_UNIVERSAL_OFFER,
        name: "A universal offer",
        description: "A single, non-conditional offer replacing today's patchwork.",
        option_ids: [MOCK_OPTION_ID_PACKAGE],
        document_count: mockThemeDocumentCount([MOCK_OPTION_ID_PACKAGE]),
      },
    ],
    unthemed_option_ids: [MOCK_OPTION_ID_ADDED_BY_YOU, ...mockLonglistExtraOptionIds],
    options,
    lever_types: [
      "regulate",
      "subsidise",
      "tax or charge",
      "inform",
      "provide a service",
      "enforce existing powers",
      "devolve",
      "change who runs the system",
      "invest in infrastructure",
      "convene",
    ],
    // Mirrors backend lever_types.py (LEVER_TYPES, AMBITION_DEFINITIONS);
    // update alongside it.
    lever_type_definitions: [
      { key: "regulate", definition: "set or change rules, standards, bans, licensing or planning requirements" },
      { key: "provide a service", definition: "deliver or fund a service or programme directly to people" },
    ],
    // Every taxonomy version: mirrors backend lever_types.py's
    // LEVER_TYPES (v2, current) and LEVER_TYPES_V1 — update alongside it.
    lever_type_definitions_by_version: {
      lever_types_v2: [
        { key: "regulate", definition: "set or change rules, standards, bans, licensing or planning requirements" },
        {
          key: "subsidise",
          definition:
            "pay for, grant-fund, discount or otherwise lower the price of something for people, or fund a provider to deliver it",
        },
        { key: "tax or charge", definition: "raise the price of something through a tax, levy, fee or charge" },
        { key: "inform", definition: "give information, advice, campaigns, labelling or guidance to change behaviour" },
        {
          key: "provide a service",
          definition:
            "deliver a service or programme to people directly, by the state's own bodies and staff (a public service, a facility, a scheme run by a public body)",
        },
        { key: "enforce existing powers", definition: "apply, inspect or enforce rules and duties that already exist" },
        {
          key: "devolve",
          definition: "move a decision, budget or power to a lower tier of government or a local body",
        },
        {
          key: "change who runs the system",
          definition: "reorganise institutions, commissioning, ownership or accountability for a service",
        },
        {
          key: "build or change infrastructure",
          definition: "create or alter physical environments, routes, facilities or estates",
        },
        {
          key: "procure or commission",
          definition:
            "buy a service or goods from a provider, or use public purchasing or commissioning rules to change what is bought or from whom",
        },
      ],
      lever_types_v1: [
        { key: "regulate", definition: "set or change rules, standards, bans, licensing or planning requirements" },
        {
          key: "subsidise",
          definition:
            "pay for, grant-fund, discount or otherwise lower the price of something for people or providers",
        },
        { key: "tax or charge", definition: "raise the price of something through a tax, levy, fee or charge" },
        { key: "inform", definition: "give information, advice, campaigns, labelling or guidance to change behaviour" },
        {
          key: "provide a service",
          definition: "deliver or fund a service or programme directly to people (a scheme, a programme, a facility)",
        },
        { key: "enforce existing powers", definition: "apply, inspect or enforce rules and duties that already exist" },
        {
          key: "devolve",
          definition: "move a decision, budget or power to a lower tier of government or a local body",
        },
        {
          key: "change who runs the system",
          definition: "reorganise institutions, commissioning, ownership or accountability for a service",
        },
        {
          key: "build or change infrastructure",
          definition: "create or alter physical environments, routes, facilities or estates",
        },
        {
          key: "procure or commission",
          definition: "use public purchasing or commissioning rules to change what is bought or from whom",
        },
      ],
    },
    taxonomy_version: "lever-types-v1",
    depth_label: "scoping pass",
    shortlist: {
      note: mockShortlistState.note,
      provenance: {},
      places_target: MOCK_SHORTLIST_PLACES_TARGET,
      stale: mockShortlistState.stale,
      note_stale: mockNoteStale(),
    },
    plan_inputs_changed: mockShortlistState.inputsChanged,
  };
}

type TocSketchFrame = components["schemas"]["TocSketchFrame"];
type SketchBox = components["schemas"]["SketchBox"];
type SketchLink = components["schemas"]["SketchLink"];

/** The live draft's boxes, in the order the model writes them: the same words
 *  and layers as the ToC graph fixture (`views/toc/fixture.ts`, `BOXES`), so
 *  the stored graph that replaces the sketch matches it. Keys are the model's
 *  draft keys, not stored ids. */
const MOCK_SKETCH_BOXES: SketchBox[] = [
  { key: "b1", layer: "input", text: "Ban on less healthy food ads" },
  { key: "b2", layer: "input", text: "Nutrient profiling rules, enforced by Ofcom" },
  { key: "b3", layer: "output", text: "Fewer less healthy food ads shown" },
  { key: "b4", layer: "output", text: "Some products reformulated to pass the rules" },
  { key: "b5", layer: "outcome_short", text: "Children see fewer ads for less healthy food" },
  { key: "b6", layer: "outcome_short", text: "Children ask for and pick healthier food" },
  { key: "b7", layer: "outcome_long", text: "Households buy fewer calories from less healthy food" },
  { key: "b8", layer: "impact", text: "Fewer children living with obesity at age 10 to 11" },
  { key: "b9", layer: "failure_outcome", text: "Brands shift spend to brand ads and influencers" },
  { key: "b10", layer: "failure_outcome", text: "Children's exposure barely falls" },
];

/** The live draft's connections, after every box, in the order written (the
 *  graph fixture's links 1 to 9, ends as draft keys). */
const MOCK_SKETCH_LINKS: SketchLink[] = [
  [1, 3],
  [2, 4],
  [3, 5],
  [5, 6],
  [6, 7],
  [4, 6],
  [7, 8],
  [3, 9],
  [9, 10],
].map(([source, target], i) => ({ key: `l${i + 1}`, source: `b${source}`, target: `b${target}` }));

/** Measured on Bedrock: the first box after about
 *  30 to 40 s of thinking, then a box every 1.3 s and a connection every 1.7 s. */
export const MOCK_SKETCH_PACING_MS = { firstBox: 32_000, box: 1_300, link: 1_700 } as const;

function sketchFrame(boxes: SketchBox[], links: SketchLink[], at: number): TocSketchFrame {
  return {
    type: "toc.sketch",
    ephemeral: true,
    boxes,
    links,
    occurred_at: new Date(Date.parse("2026-11-10T11:00:00Z") + at).toISOString(),
  };
}

/**
 * A scripted live draft of the theory of change (`toc.sketch`),
 * as the server sends it: one frame per closed box, then one per closed
 * connection, each carrying the whole sketch so far (each replaces the one
 * before). With `redraw`, the first draft fails its checks once it is drawn:
 * an empty frame resets the sketch, then the retry is drawn again from the
 * first box. The sketch ends when the `toc_draft` stage completes; the page
 * then reads the stored graph (`GET /toc`), which replaces it.
 *
 * Args:
 *   redraw: Include the failed first draft, the reset and the redraw.
 *
 * Returns:
 *   The frames in order, with `occurred_at` spaced by `MOCK_SKETCH_PACING_MS`.
 */
export function mockTocSketchFrames({ redraw = false }: { redraw?: boolean } = {}): TocSketchFrame[] {
  const frames: TocSketchFrame[] = [];
  let at = MOCK_SKETCH_PACING_MS.firstBox;
  const draw = () => {
    for (let n = 1; n <= MOCK_SKETCH_BOXES.length; n += 1) {
      frames.push(sketchFrame(MOCK_SKETCH_BOXES.slice(0, n), [], at));
      at += MOCK_SKETCH_PACING_MS.box;
    }
    for (let n = 1; n <= MOCK_SKETCH_LINKS.length; n += 1) {
      frames.push(sketchFrame(MOCK_SKETCH_BOXES, MOCK_SKETCH_LINKS.slice(0, n), at));
      at += MOCK_SKETCH_PACING_MS.link;
    }
  };
  draw();
  if (redraw) {
    frames.push(sketchFrame([], [], at));
    at += MOCK_SKETCH_PACING_MS.firstBox;
    draw();
  }
  return frames;
}

// --- The baseline's measures, drivers and powers (`GET /baseline`) ---

type BaselineOut = components["schemas"]["BaselineOut"];

const MOCK_MEASURE_ID_GUARANTEE = "b0000000-0000-4000-8000-000000000001";
const MOCK_MEASURE_ID_KICKSTART = "b0000000-0000-4000-8000-000000000002";

const [SRC_ONS, SRC_WHITE_PAPER, SRC_DFE, , SRC_GUARANTEE, SRC_KICKSTART] = MOCK_BASELINE_SOURCES.map(({ source_id, title }) => ({ source_id, title }));

type MockMeasure = components["schemas"]["BaselineMeasureOut"];

/** A stored measure as the ledger writes it: the model's, untouched. */
function mockMeasure(n: number, fields: Partial<MockMeasure> & Pick<MockMeasure, "name">): MockMeasure {
  return {
    measure_id: `b0000000-0000-4000-8000-0000000001${String(n).padStart(2, "0")}`,
    what_it_does: null,
    responsible_body: null,
    applies_in: null,
    tier: "national",
    state: "in_force",
    events: [],
    newest_support: null,
    sources: [],
    origin: "model",
    removed: false,
    changed_from: null,
    ...fields,
  };
}

/** A fresh baseline read, open for correction: the measures in force, the
 *  changes under way and one that ended, the drivers they act on, a power
 *  and the documents read. */
export function mockBaseline(): BaselineOut {
  const measures: MockMeasure[] = [
    mockMeasure(1, {
      measure_id: MOCK_MEASURE_ID_GUARANTEE,
      name: "Youth Guarantee",
      what_it_does: "Offers every 18 to 21 year old a job, training or work experience.",
      responsible_body: "Department for Work and Pensions",
      applies_in: "England",
      events: [{ date: "2025-04", marks: "started", confirmed: true }],
      newest_support: "2025-06-01",
      sources: [SRC_WHITE_PAPER, SRC_GUARANTEE],
    }),
    mockMeasure(2, {
      name: "Raising the participation age",
      what_it_does: "Requires young people to stay in education or training until 18.",
      responsible_body: "Department for Education",
      applies_in: "England",
      events: [{ date: "2015-06", marks: "started", confirmed: true }],
      sources: [SRC_DFE],
    }),
    mockMeasure(3, {
      name: "16 to 19 Bursary Fund",
      what_it_does: "Pays towards the costs of staying in education for 16 to 19 year olds on low incomes.",
      responsible_body: "Department for Education",
      applies_in: "England",
      events: [{ date: "2011-09", marks: "started", confirmed: true }],
      sources: [SRC_DFE],
    }),
    mockMeasure(4, {
      name: "Mental health support teams in schools",
      what_it_does: "Places mental health practitioners in schools and colleges.",
      responsible_body: "NHS England and Department for Education",
      applies_in: "England",
      events: [{ date: "2019", marks: "started", confirmed: true }],
      sources: [SRC_WHITE_PAPER],
    }),
    mockMeasure(5, {
      name: "Connect to Work",
      what_it_does: "Supported employment for disabled people and people with health conditions.",
      responsible_body: "Department for Work and Pensions, delivered by local areas",
      applies_in: "England and Wales",
      events: [{ date: "2025-04", marks: "due_to_start", confirmed: false }],
      sources: [SRC_WHITE_PAPER],
    }),
    mockMeasure(6, {
      name: "Apprenticeship levy",
      what_it_does: "Charges large employers 0.5% of their pay bill to fund apprenticeships.",
      responsible_body: "HM Treasury and Department for Education",
      applies_in: "United Kingdom",
      events: [{ date: "2017-04", marks: "started", confirmed: true }],
      sources: [SRC_WHITE_PAPER],
    }),
    mockMeasure(7, {
      name: "Jobcentre Plus Youth Offer",
      what_it_does: "Work coach support for 16 to 24 year olds claiming Universal Credit.",
      responsible_body: "Department for Work and Pensions",
      applies_in: "Great Britain",
      events: [{ date: "2021", marks: "started", confirmed: true }],
      sources: [SRC_ONS],
    }),
    mockMeasure(8, {
      name: "Tower Hamlets youth employment hub",
      what_it_does: "A drop-in service matching young residents to jobs and training.",
      responsible_body: "London Borough of Tower Hamlets",
      applies_in: "Tower Hamlets",
      tier: "local",
    }),
    mockMeasure(9, {
      name: "Supported internships at the borough's college",
      what_it_does: "Work placements with a job coach for young people with an education, health and care plan.",
      responsible_body: "Tower Hamlets College",
      applies_in: "Tower Hamlets",
      tier: "local",
      events: [{ date: "2022-09", marks: "started", confirmed: true }],
    }),
    mockMeasure(10, {
      name: "Growth and Skills Levy",
      what_it_does: "Would replace the apprenticeship levy and let employers spend part of it on shorter courses.",
      responsible_body: "Department for Education",
      applies_in: "England",
      state: "announced",
      events: [
        { date: "2024-09", marks: "announced", confirmed: true },
        { date: "2026-04", marks: "due_to_start", confirmed: false },
      ],
      sources: [SRC_WHITE_PAPER],
    }),
    mockMeasure(11, {
      name: "Foundation apprenticeships",
      what_it_does: "Would add shorter entry-level apprenticeships for 16 to 21 year olds.",
      responsible_body: "Department for Education",
      applies_in: "England",
      state: "announced",
      events: [{ date: "2025-08", marks: "due_to_start", confirmed: false }],
      sources: [SRC_WHITE_PAPER],
    }),
    mockMeasure(12, {
      name: "Jobs guarantee for long-term unemployed young people",
      what_it_does: "Would offer a paid job to 18 to 21 year olds out of work for 18 months.",
      responsible_body: "Department for Work and Pensions",
      applies_in: "Great Britain",
      state: "announced",
      sources: [SRC_WHITE_PAPER],
    }),
    mockMeasure(13, {
      name: "Post-16 education and skills reforms",
      what_it_does: "Would simplify post-16 qualifications and the routes between them.",
      responsible_body: "Department for Education",
      applies_in: "England",
      state: "consulted_on",
      events: [{ date: "2025-10", marks: "consulted_on", confirmed: true }],
      sources: [SRC_DFE],
    }),
    mockMeasure(14, {
      name: "Defunding of some level 3 qualifications",
      what_it_does: "Would remove funding from qualifications that overlap with T levels.",
      responsible_body: "Department for Education",
      applies_in: "England",
      state: "paused_or_delayed",
      sources: [SRC_DFE],
    }),
    mockMeasure(15, {
      measure_id: MOCK_MEASURE_ID_KICKSTART,
      name: "Kickstart Scheme",
      what_it_does: "Funded six-month jobs for 16 to 24 year olds on Universal Credit.",
      responsible_body: "Department for Work and Pensions",
      applies_in: "Great Britain",
      state: "ended",
      events: [
        { date: "2020-09", marks: "started", confirmed: true },
        { date: "2022-03", marks: "ended", confirmed: true },
      ],
      newest_support: "2023-05-01",
      sources: [SRC_KICKSTART],
    }),
  ];
  const id = (n: number) => measures[n - 1].measure_id;
  return {
    correctable: true,
    basis: { documents_read: 297, in_full: 118, abstract_only: 179 },
    measures,
    drivers: [
      {
        driver_id: "b0000000-0000-4000-8000-000000000010",
        name: "Leaving school without level 2 qualifications",
        evidence: "Young people without level 2 at 16 are around three times as likely to be NEET at 18.",
        size: null,
        measure_ids: [id(2), id(3)],
        sources: [SRC_DFE],
      },
      {
        driver_id: "b0000000-0000-4000-8000-000000000011",
        name: "Long-term health conditions",
        evidence: "Long-term sickness is the fastest-growing reason for inactivity among 16 to 24 year olds.",
        size: null,
        measure_ids: [id(4), id(5)],
        sources: [SRC_ONS],
      },
      {
        driver_id: "b0000000-0000-4000-8000-000000000012",
        name: "Few entry-level jobs",
        evidence: "Entry-level vacancies fell faster than other vacancies.",
        size: null,
        measure_ids: [id(1), id(6), id(9), id(10), id(11)],
        sources: [SRC_WHITE_PAPER],
      },
    ],
    powers: [
      {
        power_id: "b0000000-0000-4000-8000-000000000020",
        level: "UK",
        body: "Department for Work and Pensions",
        powers: "Employment support and benefits",
        sources: [],
      },
    ],
    search_plan: [
      {
        covers: "Department for Work and Pensions",
        need: "policy",
        searches: [
          { source: "overton", query: "youth guarantee young people not in employment", why: null },
          { source: "overton", query: "Kickstart scheme evaluation", why: null },
        ],
      },
      {
        covers: "Department for Education",
        need: "drivers",
        searches: [
          { source: "openalex", query: "level 2 qualifications at 16 and NEET at 18", why: null },
          { source: "overton", query: "post-16 participation duty England", why: null },
        ],
      },
      {
        covers: "Scotland",
        need: "tried",
        searches: [{ source: "overton", query: "Young Person's Guarantee Scotland", why: null }],
      },
    ],
  };
}
