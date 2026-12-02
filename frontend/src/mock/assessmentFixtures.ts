/**
 * The mock's assessments and report, shaped exactly as `OptionAssessmentOut`
 * and `ScopingReportOut`, from the feasibility rounds' real output
 * (`assessmentData`): the boiler ban (task B, in depth, with schemes of its
 * own) and the untried AI licensing option ("Comparable policies"), and the
 * home-heating report reshaped to the options paper's sections.
 *
 * Made up for the mock, because the rounds have no such data yet: each
 * chain's boxes and steps (from the pages' own words), every placement on
 * the evidence plot and its verdict, the count by scheme, the boiler ban's
 * "What it would take" lines, the two preferences, the report's
 * background, cross-cutting issues and next steps, and the comparison rows
 * beyond the first three.
 */
import type { components } from "../api/gen/types";
import { assessmentData } from "./assessmentData";
import { mockWrittenBlock, type MockParagraph } from "./fixtures";

type AssessmentOut = components["schemas"]["OptionAssessmentOut"];
type ArtefactOut = components["schemas"]["ArtefactOut"];
type PageSectionOut = components["schemas"]["PageSectionOut"];
type ChainStepOut = components["schemas"]["ChainStepOut"];
type ScopingReportOut = components["schemas"]["ScopingReportOut"];
type Page = (typeof assessmentData)["boiler"];
type Source = Page["sources"][number];

const RATING_KEYS = [
  "potential_impact",
  "how_sure",
  "tried",
  "in_place_now",
  "cost",
  "main_condition",
] as const;

/** A written page as an artefact and its keyed sections; `flag` marks one sentence that failed its check. */
function writtenPage(
  idPrefix: string,
  title: string,
  sections: {
    key: string;
    heading: string;
    summary: string | null;
    items: MockParagraph[];
  }[],
  sources: readonly Source[],
  paragraphs: Record<string, (string | null)[]> = {},
): { page: ArtefactOut; sections: PageSectionOut[] } {
  const blockId = (index: number) =>
    `${idPrefix}${String(index + 1).padStart(9, "0")}000`;
  return {
    page: {
      artefact_id: `${idPrefix}000000000001`,
      title,
      question: title,
      template: "option_page",
      created_at: "2026-11-30T12:00:00Z",
      coverage_snapshot: {
        source_count: sources.length,
        included: sources.length,
      },
      sections: sections.map((section, index) => ({
        title: section.heading,
        role: section.key === "key_findings" ? "key_findings" : "standard",
        summary: section.summary,
        summary_status: section.summary === null ? null : "verified",
        blocks: [mockWrittenBlock(blockId(index), section.items, sources)],
      })),
      references: sources.map((source, index) => ({
        n: index + 1,
        source_id: source.source_id,
        title: source.title,
        year: source.year,
        venue: source.venue,
        url: null,
      })),
    } as ArtefactOut,
    sections: sections.map((section, index) => ({
      key: section.key,
      heading: section.heading,
      summary: section.summary,
      block_id: blockId(index),
      paragraphs: (paragraphs[section.key] ?? []).map((step, at) => ({
        index: at,
        step,
      })),
    })),
  };
}

/** Made-up placements for a step: `support` words in order, each a document of the page; its quality (1 to 3) is made up from its number. */
function placements(
  sources: readonly Source[],
  picks: [number, string, number][],
): ChainStepOut["placements"] {
  return picks.map(([n, support, relevance]) => ({
    document_id: sources[n - 1].source_id,
    document: `D${String(n).padStart(3, "0")}`,
    title: sources[n - 1].title,
    support,
    relevance,
    quote: null,
    relevance_reason: null,
    weight: ((1 + (n % 3)) * relevance) / 9,
  }));
}

function verdict(
  verdict: string,
  label: string,
  n: number,
): ChainStepOut["verdict"] {
  return {
    verdict,
    label,
    near_threshold: false,
    total_weight: n,
    mean_support: 0.4,
    refute_share: 0.1,
    n_documents: n,
  };
}

function ratings(page: Page): AssessmentOut["ratings"] {
  return Object.fromEntries(
    RATING_KEYS.map((key, index) => [key, page.ratings[index]?.words ?? ""]),
  ) as AssessmentOut["ratings"];
}

const STATE_HERE: Record<
  string,
  components["schemas"]["ConditionRowOut"]["state_here"]
> = {
  in: "in_place",
  could: "could_be_arranged",
  absent: "absent",
};
function stateHere(
  words: string,
): components["schemas"]["ConditionRowOut"]["state_here"] {
  const lower = words.toLowerCase();
  if (lower.startsWith("in place")) return STATE_HERE.in;
  if (lower.startsWith("could")) return STATE_HERE.could;
  if (lower.startsWith("absent")) return STATE_HERE.absent;
  return "not_known";
}

function rowCite(
  page: Page,
  row: { cite: number | null; cite_raw: string | null },
): components["schemas"]["RowCiteOut"][] {
  if (row.cite === null) return [];
  const lines = /L(\d+)-(\d+)/.exec(row.cite_raw ?? "");
  return [
    {
      document: `D${String(row.cite).padStart(3, "0")}`,
      line_from: lines ? Number(lines[1]) : 1,
      line_to: lines ? Number(lines[2]) : 1,
      task_source_snapshot_id: page.sources[row.cite - 1].source_id,
    },
  ];
}

function conditions(page: Page): AssessmentOut["conditions"] {
  return (page.tables.here?.rows ?? []).map((row) => ({
    condition: row.cells[0],
    state_here: stateHere(row.cells[1]),
    basis: row.cells[2],
    cites: rowCite(page, row),
  }));
}

// --- The boiler ban, in depth ---

const boiler = assessmentData.boiler;
// One sourced sentence keeps its place, flagged: a figure not found in the cited lines.
const boilerSections = boiler.sections.map((section) =>
  section.key !== "impact"
    ? section
    : {
        ...section,
        items: section.items.map((item, index) =>
          index === 0 && Array.isArray(item)
            ? item.map((sentence, at) =>
                at === 1 && sentence.cites !== undefined
                  ? { ...sentence, flagged: "numbers" as const }
                  : sentence,
              )
            : item,
        ),
      },
);
const BOILER_SCHEMES = [
  "New Build Heat Standard",
  "Ban on oil heating",
  "Ban on oil and gas boilers",
  "Cantonal energy laws",
];
const boilerWritten = writtenPage(
  "d1000000-0000-4000-8000-",
  "Ban on fossil-fuel boilers in new and replacement installations",
  boilerSections,
  boiler.sources,
  {
    evidence: ["s2", "s2", "s3", "s4"],
  },
);
const boilerSources = boiler.sources;

export const MOCK_BOILER_ASSESSMENT: AssessmentOut = {
  option_assessment_id: "e1000000-0000-4000-8000-000000000001",
  option_id: "",
  state: "assessed",
  failure_reason: null,
  generation: 1,
  design_version: 1,
  current: true,
  artefact_id: boilerWritten.page.artefact_id,
  headline: boiler.headline,
  ratings: ratings(boiler),
  basis: {
    searches_planned: 34,
    searches_run: 34,
    documents_found: 412,
    held: 140,
    read_in_full: 38,
    abstract_only: 102,
    lanes: assessmentData.boiler_lanes,
  },
  chain: {
    boxes: [
      {
        key: "A1",
        layer: "input",
        text: "Ban on fossil-fuel boilers in new and replacement installations",
      },
      {
        key: "P1",
        layer: "output",
        text: "Gas and oil boiler installations prohibited within the policy's defined scope",
      },
      {
        key: "S1",
        layer: "outcome_short",
        text: "More compliant heating systems installed at new-build and replacement decisions",
      },
      {
        key: "L1",
        layer: "outcome_long",
        text: "A smaller share of home heating supplied by gas and oil boilers over time",
      },
      {
        key: "I1",
        layer: "impact",
        text: "Lower UK carbon emissions from home heating than under the baseline",
      },
    ],
    steps: [
      {
        key: "s1",
        source: "A1",
        target: "P1",
        sentence: "The ban prohibits gas and oil boiler installations.",
        known: "",
        conditions: ["Clear legal coverage and enforceable duties"],
        critical: false,
        verdict: verdict("not_sure_insufficient", "Not enough evidence", 0),
        by_scheme: { supporting: 0, mixed: 0, refuting: 0, no_scheme: 0 },
        placements: [],
      },
      {
        key: "s2",
        source: "P1",
        target: "S1",
        sentence: "Prohibited installations are replaced by compliant systems.",
        known:
          "Restrictions appear to redirect replacement choices, but the best observed shares come from officials' estimates rather than verified before-and-after monitoring.",
        conditions: [
          "Technically feasible replacement",
          "Affordable investment and running costs",
        ],
        critical: false,
        verdict: verdict("leaning_supports", "Leaning supports", 7),
        by_scheme: { supporting: 3, mixed: 1, refuting: 0, no_scheme: 2 },
        placements: placements(boilerSources, [
          [3, "strong", 3],
          [4, "strong", 2],
          [5, "weak", 3],
          [6, "weak", 2],
          [7, "weak", 2],
          [8, "mixed", 2],
        ]),
      },
      {
        key: "s3",
        source: "S1",
        target: "L1",
        sentence: "Fewer homes keep fossil heating over time.",
        known:
          "Lower fossil use can yield substantial emissions reductions, but operational performance and electricity generation remain decisive.",
        conditions: ["Installer capacity and quality"],
        critical: false,
        verdict: verdict("not_sure_mixed", "Mixed", 5),
        by_scheme: { supporting: 1, mixed: 1, refuting: 1, no_scheme: 1 },
        placements: placements(boilerSources, [
          [5, "strong", 2],
          [9, "weak", 2],
          [10, "mixed", 3],
          [11, "refutes", 2],
        ]),
      },
      {
        key: "s4",
        source: "L1",
        target: "I1",
        sentence: "Less fossil heating lowers emissions beyond the baseline.",
        known:
          "The largest evidential leap is from changed installations to additional net UK emissions savings over time.",
        conditions: ["Low-carbon electricity supply"],
        critical: true,
        verdict: verdict("not_sure_insufficient", "Not enough evidence", 2),
        by_scheme: { supporting: 1, mixed: 0, refuting: 0, no_scheme: 1 },
        placements: placements(boilerSources, [
          [12, "weak", 2],
          [13, "weak", 1],
        ]),
      },
    ],
    leap: "s4",
    leap_why:
      "No identified scheme measured emissions before and after its restriction, so the saving beyond what grants and standards already achieve is not shown.",
    form_problems: [],
  },
  preference_checks: [
    {
      id: "p1",
      preference: "Prefer options that can start within two years",
      result: "not_met",
      reason:
        "A lead-in for law, guidance and the supply chain of about five years was proposed in England.",
    },
    {
      id: "p2",
      preference: "Avoid options that add costs for low-income households",
      result: "cannot_check",
      reason:
        "No scheme reported who paid for replacements by household income.",
    },
  ],
  page: boilerWritten.page,
  sections: boilerWritten.sections,
  schemes: (boiler.tables.tried?.rows ?? []).map((row, index) => ({
    scheme: BOILER_SCHEMES[index] ?? row.cells[0],
    place: row.cells[0],
    period: row.cells[1],
    what_was_done: row.cells[2],
    state_now: row.cells[3],
    evaluated_by: row.cells[4],
    comparable_because: null,
    cites: rowCite(boiler, row),
  })),
  conditions: conditions(boiler),
  takes: [
    ["cost", "Substantial household investment; national total unknown"],
    ["time_to_set_up", "About five years of lead-in, as England proposed"],
    ["time_to_effect", "Grows with each replacement cycle, over 15 years"],
    ["workforce", "Many more trained heat-pump installers"],
    ["who_decides", "Each UK government for its own building rules"],
    ["dependencies", "Grants, finance and electricity prices"],
    ["coordination", "Four nations, networks and installers"],
    ["delivery_complexity", "High: emergency replacements must still work"],
  ].map(([line, words]) => ({ line, words, cites: [] })),
};

// --- AI licensing, untried: comparable policies ---

const licensing = assessmentData.licensing;
const LICENSING_SCHEMES = [
  "Autonomous vehicle permits",
  "EU AI Act",
  "EU AI Act in Northern Ireland",
];
const LICENSING_COMPARABLE = [
  "it grants permission before deployment and can suspend it, as a licence would.",
  "it sets duties for the most capable general-purpose models, though without prior permission.",
  "it shows how the EU rules reach part of the UK.",
];
const licensingWritten = writtenPage(
  "d2000000-0000-4000-8000-",
  "Licensing regime for developers of the most advanced AI models",
  licensing.sections,
  licensing.sources,
  {
    evidence: ["l1", "l2", "l3", "l4", "l5"],
  },
);
const ls = licensing.sources;

export const MOCK_LICENSING_ASSESSMENT: AssessmentOut = {
  ...MOCK_BOILER_ASSESSMENT,
  option_assessment_id: "e2000000-0000-4000-8000-000000000001",
  artefact_id: licensingWritten.page.artefact_id,
  headline: licensing.headline,
  ratings: ratings(licensing),
  basis: {
    ...MOCK_BOILER_ASSESSMENT.basis!,
    held: 96,
    read_in_full: 29,
    abstract_only: 67,
    searches_run: 30,
    searches_planned: 30,
    lanes: [],
  },
  chain: {
    boxes: [
      {
        key: "A1",
        layer: "input",
        text: "Licence required to develop or deploy the most advanced AI models",
      },
      {
        key: "P1",
        layer: "output",
        text: "Covered developers found and evidence obtained",
      },
      {
        key: "P2",
        layer: "output",
        text: "Models tested against licence conditions",
      },
      {
        key: "S1",
        layer: "outcome_short",
        text: "Licence decisions set effective controls",
      },
      {
        key: "L1",
        layer: "outcome_long",
        text: "Controls kept in place as models change",
      },
      {
        key: "I1",
        layer: "impact",
        text: "Fewer serious harms from advanced AI in the UK",
      },
    ],
    steps: [
      [
        "l1",
        "A1",
        "P1",
        "Administrative mechanisms for finding covered activity are demonstrated; additional UK access is unmeasured.",
      ],
      [
        "l2",
        "P1",
        "P2",
        "Experiments reliably show that testing methods matter, not that a universal safety pass mark exists.",
      ],
      [
        "l3",
        "P2",
        "S1",
        "Mitigations can work in experiments, but how often licence decisions would be wrong is unquantified.",
      ],
      [
        "l4",
        "S1",
        "L1",
        "Continuing supervision is procedurally feasible; its additional safety effect is unknown.",
      ],
      [
        "l5",
        "L1",
        "I1",
        "No measured licensing effect links evidence, decisions and controls to fewer incidents.",
      ],
    ].map(([key, source, target, known], index) => ({
      key,
      source,
      target,
      sentence: known,
      known,
      conditions: [],
      critical: key === "l5",
      verdict: verdict(
        index < 2 ? "leaning_supports" : "not_sure_insufficient",
        index < 2 ? "Leaning supports" : "Not enough evidence",
        3,
      ),
      by_scheme: {
        supporting: index < 2 ? 2 : 0,
        mixed: 1,
        refuting: 0,
        no_scheme: 1,
      },
      placements: placements(ls, [
        [index + 1, "weak", 3],
        [index + 6, index < 2 ? "strong" : "mixed", 2],
        [index + 11, "weak", 1],
      ]),
    })),
    leap: "l5",
    leap_why:
      "No licensing regime for these models has run long enough, or been evaluated, to show fewer serious harms.",
    form_problems: [],
  },
  page: licensingWritten.page,
  sections: licensingWritten.sections,
  schemes: (licensing.tables.tried?.rows ?? []).map((row, index) => ({
    scheme: LICENSING_SCHEMES[index] ?? row.cells[0],
    place: row.cells[0],
    period: row.cells[1],
    what_was_done: row.cells[2],
    state_now: row.cells[3],
    evaluated_by: row.cells[4],
    comparable_because: LICENSING_COMPARABLE[index] ?? null,
    cites: rowCite(licensing, row),
  })),
  conditions: conditions(licensing),
  takes: (licensing.tables.takes?.rows ?? []).map((row, index) => ({
    line:
      [
        "cost",
        "time_to_set_up",
        "time_to_effect",
        "workforce",
        "who_decides",
        "dependencies",
        "coordination",
        "delivery_complexity",
      ][index] ?? "cost",
    words: row.cells[1],
    cites: [],
  })),
};

// --- The report ---

const report = assessmentData.report;
const own = (text: string): MockParagraph => [{ text }];
const REPORT_SECTIONS: {
  key: string;
  heading: string;
  summary: string | null;
  items: MockParagraph[];
}[] = [
  {
    key: "key_findings",
    heading: "Key findings",
    summary: null,
    items: report.sections["Summary"] ?? [],
  },
  {
    key: "background",
    heading: "Background: current policy",
    summary:
      "Home heating relies on grants, advice and building rules that differ by nation.",
    items: [
      own(
        "Home heating relies on grants, advice and building rules that differ by nation. Scotland restricts direct-emissions heating in specified new buildings; no UK-wide rule ends gas or oil boiler replacement.",
      ),
    ],
  },
  {
    key: "options",
    heading: "Options considered",
    summary: "Two options were assessed in depth.",
    items: (report.sections["The options side by side"] ?? []).slice(0, 1),
  },
  {
    key: "comparison",
    heading: "Comparison of options",
    summary: "The table sets each option beside current policy.",
    items: [
      own(
        "Each row sets an option beside current policy on the five things a decision turns on.",
      ),
    ],
  },
  {
    key: "differences",
    heading: "Key differences between the options",
    summary: null,
    items: report.sections["How the options differ"] ?? [],
  },
  {
    key: "cross_cutting",
    heading: "Cross-cutting issues",
    summary: "Both options depend on installers, finance and reliable ratings.",
    items: [
      own(
        "Both options depend on enough trained installers, on finance for households that cannot pay up front, and on ratings that can be trusted.",
      ),
    ],
  },
  {
    key: "trade_offs",
    heading: "Trade-offs",
    summary: null,
    items: report.sections["If one thing matters most"] ?? [],
  },
  {
    key: "interactions",
    heading: "Interactions between options",
    summary: null,
    items: report.sections["Together or instead"] ?? [],
  },
  {
    key: "risks",
    heading: "Risks and uncertainties",
    summary: null,
    items: report.sections["What is not known"] ?? [],
  },
  {
    key: "next_steps",
    heading: "Next steps",
    summary:
      "A pilot with an evaluation for the ban; a full appraisal for standards at sale.",
    items: [
      {
        bullets: [
          [
            {
              text: "Boiler ban: a time-limited mandatory pilot with an evaluation, because no scheme has measured the ban's own effect.",
            },
          ],
          [
            {
              text: "Standards at sale: a full appraisal, because the price response is measured and the carbon effect can be modelled from it.",
            },
          ],
        ],
      },
    ],
  },
  {
    key: "questions",
    heading: "Questions for decision makers",
    summary: null,
    items: report.sections["Questions for the decision"] ?? [],
  },
];
const reportWritten = writtenPage(
  "d3000000-0000-4000-8000-",
  "How can the UK cut carbon emissions from home heating?",
  REPORT_SECTIONS.map((section) => ({
    ...section,
    summary:
      section.summary ??
      (Array.isArray(section.items[0])
        ? (section.items[0][0]?.text ?? null)
        : null),
  })),
  report.sources,
);

type Row = ScopingReportOut["comparison"][number];
const row = (
  option_id: string | null,
  name: string | null,
  cells: [string, string, string, string, string],
): Row => ({
  option_id,
  name,
  current_policy: name === null,
  potential_impact: cells[0],
  strength_of_evidence: cells[1],
  cost: cells[2],
  deliverability_and_timescale: cells[3],
  main_risk: cells[4],
  next_step: null,
});
const MORE_ROWS: Row[] = [
  row(null, "Heat pump grant increase", [
    "Moderate, if installers keep pace",
    "Measured in real schemes; moderate",
    "Public spending; per-home cost known",
    "Running scheme; quick to scale",
    "Grants go to those who would switch anyway",
  ]),
  row(null, "Rebalancing levies from electricity to gas", [
    "Small to moderate on running costs",
    "Modelled only; low",
    "Revenue neutral; bills shift",
    "Two to three years",
    "Higher bills for gas-heated low-income homes",
  ]),
  row(null, "Zero-emission heat zones", [
    "Large in zones that are built",
    "Argument from district schemes",
    "High public and network cost",
    "Five to ten years",
    "Zones stall without local capacity",
  ]),
  row(null, "Installer training fund", [
    "Indirect; enables the others",
    "Pilot evidence on confidence",
    "Modest public spending",
    "One to two years",
    "Trained installers leave the trade",
  ]),
  row(null, "Low-interest retrofit loans", [
    "Small alone",
    "Measured take-up, low",
    "Low public cost",
    "Running elsewhere; quick",
    "Low take-up among those who need it",
  ]),
  row(null, "Smart tariffs for heat pumps", [
    "Small to moderate",
    "Trials; moderate",
    "Low public cost",
    "Depends on smart meters",
    "Savings smaller than promised",
  ]),
  row(null, "Landlord minimum standards", [
    "Moderate in rented homes",
    "Evaluated in England; indirect",
    "Landlords pay",
    "Legislated; phased",
    "Rents rise or homes leave the market",
  ]),
  row(null, "Heat network expansion", [
    "Large where networks reach dense areas",
    "Measured in Denmark; indirect here",
    "High up-front public and private cost",
    "Ten years or more",
    "Customers tied to high network prices",
  ]),
];

/** The written report; `rows` sets how many options the comparison holds (two to ten, after current policy). */
export function mockScopingReport(
  boilerId: string,
  rows = 4,
): ScopingReportOut {
  const comparison: Row[] = [
    row(null, null, [
      "Further switching; future UK reduction not quantified",
      "Established measures; no quantified continuation outcome",
      "Existing spending and household investment",
      "Operating programmes; coverage differs",
      "Affordability leaves continued fossil installations",
    ]),
    row(boilerId, "Boiler ban", [
      "Plausibly moderate by 2050",
      "Implemented restrictions, no robust evaluation",
      "Substantial household investment",
      "Multi-year preparation",
      "Unaffordable or delayed replacements",
    ]),
    row(null, "Standards at sale", [
      "Likely small by 2035",
      "Measured price response, not carbon",
      "Compulsory assessment and improvement costs",
      "Multi-year; buyer deadlines limit reach",
      "Costs disrupt moves without carbon savings",
    ]),
    ...MORE_ROWS,
  ].slice(0, rows + 1);
  return {
    report_id: "e3000000-0000-4000-8000-000000000001",
    generation: 1,
    created_at: "2026-11-30T13:00:00Z",
    scope_line: `Compares ${comparison.length - 1} options with current policy in the United Kingdom.`,
    covers: comparison
      .filter((entry) => !entry.current_policy)
      .map((entry, index) => ({
        option_id:
          entry.option_id ?? `e4000000-0000-4000-8000-00000000000${index}`,
        name: entry.name ?? "",
        design_version: 1,
      })),
    out_of_date: false,
    comparison,
    // The writer's title, beside the question the report was written for.
    page: { ...reportWritten.page, title: "Options for cutting carbon emissions from home heating" },
    sections: reportWritten.sections,
  };
}
