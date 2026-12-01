/**
 * An option's assessment, in words: its state on the progress card, the
 * shortlist's Assess action and its limit, the failure line, and the run's
 * closing lines. One home; the shortlist, the longlist and the Report tab
 * import them.
 */
import type { components } from "../../api/gen/types";
import { formatCount } from "../../lib/format";
import { countOf } from "../../lib/vocabulary";
import { withFullStop } from "./reference";

type AssessmentStateOut = components["schemas"]["OptionAssessmentStateOut"];
export type AssessmentState = AssessmentStateOut["state"];

/** The most options one assessment run takes (the server's limit). */
export const ASSESS_LIMIT = 10;

/** The states of an assessment still being made. */
const IN_FLIGHT: ReadonlySet<AssessmentState> = new Set<AssessmentState>(["queued", "searching", "reading", "analysing", "writing"]);

/** Whether an assessment is still being made. */
export function isAssessing(assessment: AssessmentStateOut | null | undefined): boolean {
  return assessment != null && IN_FLIGHT.has(assessment.state);
}

/** Whether an option is assessed at its current design (a failed or out-of-date one is not). */
export function isAssessedNow(assessment: AssessmentStateOut | null | undefined): boolean {
  return assessment?.state === "assessed" && assessment.current;
}

const STATE_WORD: Record<AssessmentState, string> = {
  queued: "Waiting",
  searching: "Searching",
  reading: "Reading",
  analysing: "Analysing",
  writing: "Writing",
  assessed: "Ready",
  failed: "Did not finish",
};

/** An option's state on the progress card; while reading, the documents it holds when known. */
export function assessmentStateWord(state: AssessmentState, held: number | null = null): string {
  if (state === "reading" && held !== null && held > 0) return `Reading ${countOf(held, "document", "documents")}`;
  return STATE_WORD[state];
}

/** A shortlist or longlist row's word for an option with an assessment, and the way to it. */
export const ASSESSED_WORD = "Assessed";
export const READ_ASSESSMENT = "Read the assessment";

/** A failed assessment's line, with the server's plain-words reason. */
export function assessmentFailedLine(reason: string | null | undefined): string {
  const why = (reason ?? "").trim().replace(/\.$/, "");
  return why === "" ? "The assessment did not finish." : withFullStop(`The assessment did not finish: ${why}`);
}

/** The Assess button: the first run takes the whole shortlist, a later one the rest. */
export function assessLabel(first: boolean, n: number): string {
  return first ? `Assess these ${formatCount(n)}` : `Assess ${formatCount(n)} more`;
}

/** The Assess button while its run works. */
export const ASSESSING_WORD = "Assessing";

/** Why Assess is off above the limit: how many to take off. */
export function assessLimitLine(over: number): string {
  return `You can assess up to ${ASSESS_LIMIT} options. Take ${formatCount(over)} off the shortlist.`;
}

/** The progress card's heading. */
export function assessingHeading(n: number): string {
  return `Assessing ${countOf(n, "option", "options")}`;
}

/** The progress card's last line, and its states. */
export const REPORT_LINE = "Report";
export const REPORT_STATE_WORD = { waiting: "Waiting for the options", writing: "Writing", ready: "Ready" } as const;

const NUMBER_WORDS = ["One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];

/**
 * The progress card once every option is done; how many failed is a word up
 * to ten. "The report is ready." only when `reportReady` (two or more options
 * assessed at their current design).
 */
export function assessedLine(assessed: number, total: number, failed: number, reportReady: boolean): string {
  if (failed === 0) return `${countOf(total, "option", "options")} assessed.${reportReady ? " The report is ready." : ""}`;
  return `${formatCount(assessed)} of ${countOf(total, "option", "options")} assessed. ${NUMBER_WORDS[failed - 1] ?? formatCount(failed)} did not finish.`;
}

export const OPEN_REPORT = "Open the report";

/** The Report tab with one assessed option: no report, and the way to the one assessment. */
export const REPORT_NEEDS_TWO = "A report compares two or more assessed options.";
export function readAssessmentOf(name: string): string {
  return `Read the assessment of ${name}`;
}

// --- The assessment page ---

type AssessmentOut = components["schemas"]["OptionAssessmentOut"];
type RatingKey = keyof components["schemas"]["OptionRatingsOut"];

/** The ratings line's six entries, in order; "In {where} now" names the place. */
export const RATING_KEYS: readonly RatingKey[] = ["potential_impact", "how_sure", "tried", "in_place_now", "cost", "main_condition"];
export function ratingLabel(key: RatingKey, where: string | null): string {
  const labels: Record<RatingKey, string> = {
    potential_impact: "Potential impact",
    how_sure: "How sure",
    tried: "Tried",
    in_place_now: `In ${where ?? "the place"} now`,
    cost: "Cost",
    main_condition: "Main condition",
  };
  return labels[key];
}

/** A condition's state in the place, in words. */
export const STATE_HERE_WORD: Record<components["schemas"]["ConditionRowOut"]["state_here"], string> = {
  in_place: "In place",
  could_be_arranged: "Could be arranged",
  absent: "Absent",
  not_known: "Not known",
};

/** A preference's result, in words. */
export const PREFERENCE_WORD: Record<components["schemas"]["PreferenceCheckOut"]["result"], string> = {
  met: "Met",
  not_met: "Not met",
  cannot_check: "Cannot be checked",
};

/** The search plan's lanes, in order, by name; "In {where}" names the place. */
export const LANE_KEYS = ["effects", "schemes", "here", "delivery", "against", "relatives"] as const;
export function laneWord(lane: string, where: string | null): string {
  const words: Record<string, string> = {
    effects: "Effects",
    schemes: "Schemes",
    here: `In ${where ?? "the place"}`,
    delivery: "Delivery",
    against: "The case against",
    relatives: "Related schemes",
  };
  return words[lane] ?? lane;
}

/** "What it would take": its eight lines, in order, with their labels. */
export const TAKES_LABEL: Record<string, string> = {
  cost: "Cost",
  time_to_set_up: "Time to set up",
  time_to_effect: "Time to effect",
  workforce: "Workforce",
  who_decides: "Who decides",
  dependencies: "Dependencies",
  coordination: "Coordination",
  delivery_complexity: "Delivery complexity",
};

/** The section of schemes: "Where it has been tried" unless only relatives were. */
export const TRIED_HEADING = "Where it has been tried";
export const RELATIVES_HEADING = "Comparable policies";

/** The chain's link to a step's paragraph, the conditions' heading, the preferences' heading. */
export const EVIDENCE_FOR_STEP = "Evidence for this step";
export const CONDITIONS_HEADING = "Conditions";
export const PREFERENCES_HEADING = "Your preferences";

/** A step's documents counted by scheme, in words: "3 schemes support it, 1 is mixed". Null with no scheme. */
export function schemeCountWords(counts: components["schemas"]["SchemeCountOut"]): string | null {
  const parts: string[] = [];
  const add = (n: number, one: string, many: string) => {
    if (n === 0) return;
    const noun = parts.length === 0 ? (n === 1 ? " scheme" : " schemes") : "";
    parts.push(`${formatCount(n)}${noun} ${n === 1 ? one : many}`);
  };
  add(counts.supporting, "supports it", "support it");
  add(counts.mixed, "is mixed", "are mixed");
  add(counts.refuting, "refutes it", "refute it");
  return parts.length === 0 ? null : parts.join(", ");
}

/** The page's basis at its foot, and the way into its search plan. */
export function assessmentBasisLine(basis: NonNullable<AssessmentOut["basis"]>): string {
  return `${countOf(basis.held, "document", "documents")}: ${formatCount(basis.read_in_full)} read in full, ${formatCount(basis.abstract_only)} as abstract only. ${countOf(basis.searches_run, "search", "searches")}.`;
}
export const SEARCH_PLAN_WORDS = "What we searched for";

/** An assessment made before the option's design last changed. */
export const NOT_CURRENT_LINE = "This assessment was made before the option's design last changed.";

// --- The report ---

/** The comparison table's first row, and its five columns in order. */
export const CURRENT_POLICY_ROW = "Current policy continues";
export const COMPARISON_COLUMNS = [
  ["potential_impact", "Potential impact"],
  ["strength_of_evidence", "Strength of evidence"],
  ["cost", "Cost"],
  ["deliverability_and_timescale", "Deliverability and timescale"],
  ["main_risk", "Main risk"],
] as const;

/** The line over an out-of-date report. */
export function outOfDateLine(names: string[]): string {
  return `This report covers ${joinNames(names)}. Your shortlist has changed since.`;
}
function joinNames(names: string[]): string {
  return names.length <= 1 ? (names[0] ?? "") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}
export const REWRITE_REPORT = "Rewrite the report";
export const REPORT_NOT_WRITTEN = "The report was not written.";
export const READ_BASELINE = "Read the full baseline";
