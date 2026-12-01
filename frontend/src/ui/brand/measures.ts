/*
 * The words for what is already in place, defined once: a measure's state,
 * the groups of the baseline's "What is already changing", a date the
 * documents do not confirm, the reader's own corrections, and an option's
 * status against the measures in place. The baseline's grouped rows, its
 * download and the longlist's rows and card import them; a view-level copy
 * is a defect (DESIGN.md, Defined once).
 */

import type { components } from "../../api/gen/types";
import { formatPartialDate } from "../../lib/dates";
import { formatCount } from "../../lib/format";
import { countOf } from "../../lib/vocabulary";
import { withFullStop } from "./reference";

export type MeasureState = NonNullable<components["schemas"]["BaselineMeasureOut"]["state"]>;
type OptionSummary = components["schemas"]["OptionSummaryOut"];

/** A measure's states in the order the edit form offers them, each with its word. */
export const MEASURE_STATES: ReadonlyArray<{ value: MeasureState; label: string }> = [
  { value: "in_force", label: "In force" },
  { value: "announced", label: "Announced" },
  { value: "consulted_on", label: "Consulted on" },
  { value: "paused_or_delayed", label: "Paused or delayed" },
  { value: "ended", label: "Ended" },
  { value: "not_clear", label: "Not clear" },
];

/** A state's word ("In force"); a state outside the vocabulary reads "Not clear". */
export function measureStateWord(state: string | null | undefined): string {
  return MEASURE_STATES.find((entry) => entry.value === state)?.label ?? "Not clear";
}

/** The groups of "What is already changing", in order, by the state each holds. */
export const CHANGE_GROUPS: ReadonlyArray<{ state: MeasureState; title: string }> = [
  { state: "announced", title: "Announced" },
  { state: "consulted_on", title: "Being consulted on" },
  { state: "paused_or_delayed", title: "Delayed or paused" },
  { state: "ended", title: "Dropped" },
  // shortcut: the design names no group for a measure whose state is not
  // clear; it takes the state's own word until it does.
  { state: "not_clear", title: "Not clear" },
];

/** The heading over the measures in force, and the groups' fallbacks. */
export const MEASURES_IN_FORCE = "Measures in force";
export const LOCAL_MEASURES = "Local measures";
export const OTHER_MEASURES = "Other measures";

/** "8 measures", "1 measure". */
export function measureCount(n: number): string {
  return countOf(n, "measure", "measures");
}

/** "3 changes", "1 change". */
export function changeCount(n: number): string {
  return countOf(n, "change", "changes");
}

/** A date cell the documents do not confirm. */
export const NOT_CONFIRMED = "Not confirmed";

/**
 * Why a measure in force reads "Not confirmed": the planned date the
 * documents give, or that they give none.
 *
 * Args:
 *   planned: The planned date in words, or null.
 *
 * Returns:
 *   The sentence.
 */
export function notStartedHint(planned: string | null): string {
  return planned === null
    ? "The documents do not show when it started."
    : `The documents give a planned date of ${planned} and do not show that it started.`;
}

/** Why a change has no date. */
export const NO_DATE_HINT = "The documents do not give a date for it.";

/** The reader's own corrections, and the hover that names what was there. */
export const CHANGED_BY_YOU = "Changed by you";
export const ADDED_BY_YOU = "Added by you";
export const REMOVED_BY_YOU = "Removed by you";
export const CHANGES_ARE_USED = "Your changes are used in the longlist and in every assessment.";

/** "Was: In force." from the values before the reader's change. */
export function wasWords(values: readonly string[]): string {
  return `Was: ${values.join(", ")}.`;
}

/** The edit controls' words. */
export const EDIT_MEASURE = "Edit this measure";
export const ADD_MEASURE = "Add a measure";
export const REMOVE_MEASURE = "Remove this measure";

/**
 * What the baseline rests on, in one line.
 *
 * Args:
 *   basis: The documents read, and how many of them in full or as abstract only.
 *
 * Returns:
 *   "297 documents read: 118 in full, 179 as abstract only."
 */
export function basisLine(basis: components["schemas"]["BaselineBasisOut"]): string {
  return `${countOf(basis.documents_read, "document", "documents")} read: ${formatCount(basis.in_full)} in full, ${formatCount(basis.abstract_only)} as abstract only.`;
}

/** One line of an option's status: its lead words (set apart) and the rest. */
export interface StatusLine {
  lead: string | null;
  text: string;
  /** The status says nothing was found: the line is quiet. */
  quiet?: boolean;
}

function listWords(items: readonly string[]): string {
  return items.length <= 1 ? (items[0] ?? "") : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/**
 * An option's status against the measures in place, as the longlist row and
 * the option card show it: the status line, then what would be new, then
 * where else it is in place. Plain words, never a verdict on the option.
 *
 * Args:
 *   option: The option's summary or card.
 *
 * Returns:
 *   The lines in order; none before the option is marked.
 */
export function optionStatusLines(
  option: Pick<OptionSummary, "status" | "status_basis" | "status_also_in" | "would_be_new">,
): StatusLine[] {
  const status = option.status ?? null;
  if (status === null) return [];
  const basis = option.status_basis ?? null;
  const where = basis?.where ?? basis?.home_government ?? null;
  const date = basis?.date != null && basis.date !== "" ? formatPartialDate(basis.date) : null;
  const phrase = basis?.phrase != null && basis.phrase.trim() !== "" ? basis.phrase.trim().replace(/\.$/, "") : null;
  const lines: StatusLine[] = [];
  if (status === "in_place") {
    const head = where === null ? "In place" : `In place in ${where}`;
    lines.push({ lead: null, text: date === null ? `${head}.` : `${head} since ${date}.` });
  } else if (status === "in_place_in_part") {
    lines.push({ lead: "In place in part", text: phrase === null ? "" : `${phrase}.` });
  } else if (status === "announced") {
    const what = [phrase, date].filter((part): part is string => part !== null).join(", ");
    lines.push({ lead: where === null ? "Announced" : `Announced for ${where}`, text: what === "" ? "" : `${what}.` });
  } else if (status === "ended") {
    const head = where === null ? "Was in place" : `Was in place in ${where}`;
    lines.push({ lead: null, text: date === null ? `${head}.` : `${head} until ${date}.` });
  } else {
    lines.push({ lead: null, text: "No existing measure found.", quiet: true });
  }
  const added = option.would_be_new?.trim() ?? "";
  if (status !== "none_found" && added !== "") lines.push({ lead: "Would be new", text: withFullStop(added) });
  const elsewhere = (option.status_also_in ?? []).filter((place) => place.trim() !== "");
  if (elsewhere.length > 0) lines.push({ lead: null, text: `Also in place in ${listWords(elsewhere)}.` });
  return lines;
}

/** The longlist's group of options already in place, at its foot. */
export const ALREADY_IN_PLACE = "Already in place here";
