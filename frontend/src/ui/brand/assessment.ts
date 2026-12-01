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

/** The progress card once every option is done; how many failed is a word up to ten. */
export function assessedLine(assessed: number, total: number, failed: number): string {
  if (failed === 0) return `${countOf(total, "option", "options")} assessed. The report is ready.`;
  return `${formatCount(assessed)} of ${countOf(total, "option", "options")} assessed. ${NUMBER_WORDS[failed - 1] ?? formatCount(failed)} did not finish.`;
}

export const OPEN_REPORT = "Open the report";

/** The Report tab with one assessed option: no report, and the way to the one assessment. */
export const REPORT_NEEDS_TWO = "A report compares two or more assessed options.";
export function readAssessmentOf(name: string): string {
  return `Read the assessment of ${name}`;
}
