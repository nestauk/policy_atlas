/*
 * The baseline's stored measures as the page and its download show them:
 * "Measures in force" grouped by the driver each acts on, "What is already
 * changing" grouped by where each stands, a row's date cell, and the
 * reader's corrections. The words are `ui/brand/measures.ts`'s.
 */

import type { components } from "../../api/gen/types";
import { formatPartialDate } from "../../lib/dates";
import {
  ADDED_BY_YOU,
  CHANGE_GROUPS,
  CHANGED_BY_YOU,
  LOCAL_MEASURES,
  MEASURES_IN_FORCE,
  measureStateWord,
  NO_DATE_HINT,
  NOT_CONFIRMED,
  notStartedHint,
  OTHER_MEASURES,
  REMOVED_BY_YOU,
  wasWords,
  type MeasureState,
} from "../../ui/brand/measures";

export type Measure = components["schemas"]["BaselineMeasureOut"];
export type Baseline = components["schemas"]["BaselineOut"];
type MeasureEvent = components["schemas"]["MeasureEventIO"];

/** One group of rows: its heading, its rows in order, and whether it opens
 *  at first. */
export interface MeasureGroup {
  key: string;
  title: string;
  rows: Measure[];
  defaultOpen: boolean;
}

/** Which list a measure is shown in. */
export type MeasureList = "in_force" | "changing";

const CHANGING: ReadonlySet<string> = new Set(["announced", "consulted_on", "paused_or_delayed"]);

/** The event each change's own state marks, for its date when no start is planned. */
const STATE_MARK: Partial<Record<MeasureState, MeasureEvent["marks"]>> = {
  announced: "announced",
  consulted_on: "consulted_on",
  ended: "ended",
};

/** The state a model row had before the reader's first change, if any. */
function stateBefore(measure: Measure): string | null {
  const before = measure.changed_from?.state;
  return typeof before === "string" ? before : null;
}

/**
 * Where a measure is shown. In force: under "Measures in force". Announced,
 * consulted on or paused: under "What is already changing". Ended or not
 * clear: a change ("Dropped", "Not clear"), unless the reader took it out of
 * force, when it stays among the measures, struck through.
 */
export function measureList(measure: Measure): MeasureList {
  const state = measure.state ?? "not_clear";
  if (state === "in_force") return "in_force";
  if (CHANGING.has(state)) return "changing";
  return stateBefore(measure) === "in_force" ? "in_force" : "changing";
}

/** Whether the row reads struck through: removed, or taken out of force. */
export function isStruck(measure: Measure): boolean {
  return measure.removed || (measureList(measure) === "in_force" && measure.state !== "in_force");
}

// shortcut: the tier is the ledger's free text ("local", "a named council");
// a word match finds the single places' measures until the ledger stores a level code.
const LOCAL_TIER = /\b(local|council|borough|municipal|city|county|district|combined authority)\b/i;

function isLocal(measure: Measure): boolean {
  return LOCAL_TIER.test(measure.tier ?? "");
}

/**
 * The measures in force, grouped by the first driver each acts on, in the
 * drivers' order; measures no driver names after them; the measures of
 * single councils or places last, as "Local measures". Each group keeps the
 * ledger's order (home government first). Only the first group opens at
 * first.
 *
 * Args:
 *   baseline: The stored baseline.
 *
 * Returns:
 *   The groups that hold a row.
 */
export function inForceGroups(baseline: Baseline): MeasureGroup[] {
  const rows = baseline.measures.filter((measure) => measureList(measure) === "in_force");
  const driverOf = new Map<string, string>();
  for (const driver of baseline.drivers) {
    for (const id of driver.measure_ids ?? []) if (!driverOf.has(id)) driverOf.set(id, driver.driver_id);
  }
  const groups: MeasureGroup[] = [
    ...baseline.drivers.map((driver) => ({
      key: driver.driver_id,
      title: driver.name,
      rows: rows.filter((row) => !isLocal(row) && driverOf.get(row.measure_id) === driver.driver_id),
      defaultOpen: false,
    })),
    {
      key: "other",
      title: OTHER_MEASURES,
      rows: rows.filter((row) => !isLocal(row) && !driverOf.has(row.measure_id)),
      defaultOpen: false,
    },
    { key: "local", title: LOCAL_MEASURES, rows: rows.filter(isLocal), defaultOpen: false },
  ].filter((group) => group.rows.length > 0);
  if (groups.length > 0 && groups[0].key !== "local") groups[0].defaultOpen = true;
  return groups;
}

function firstEvent(measure: Measure, marks: MeasureEvent["marks"]): MeasureEvent | undefined {
  return (measure.events ?? []).find((event) => event.marks === marks);
}

/** The event a change's "When" reads: the planned start, else the event its
 *  state marks. */
function whenEvent(measure: Measure): MeasureEvent | undefined {
  const own = STATE_MARK[measure.state ?? "not_clear"];
  return firstEvent(measure, "due_to_start") ?? (own === undefined ? undefined : firstEvent(measure, own));
}

/**
 * What is already changing, grouped by where each change stands ("Announced",
 * "Being consulted on", "Delayed or paused", "Dropped"), soonest date first
 * inside a group and undated last. Only the first group opens at first.
 */
export function changeGroups(baseline: Baseline): MeasureGroup[] {
  const rows = baseline.measures.filter((measure) => measureList(measure) === "changing");
  const groups = CHANGE_GROUPS.map(({ state, title }) => ({
    key: state,
    title,
    rows: rows
      .filter((row) => (row.state ?? "not_clear") === state)
      .map((row, index) => ({ row, index, date: whenEvent(row)?.date ?? null }))
      // Stored dates sort as text (`2025` before `2025-04`); ties keep the ledger's order.
      .sort((a, b) => (a.date === b.date ? a.index - b.index : a.date === null ? 1 : b.date === null ? -1 : a.date.localeCompare(b.date)))
      .map(({ row }) => row),
    defaultOpen: false,
  })).filter((group) => group.rows.length > 0);
  if (groups.length > 0) groups[0].defaultOpen = true;
  return groups;
}

/** A row's date cell: the date in words, or "Not confirmed" with why. */
export interface DateCell {
  text: string;
  hint: string | null;
}

/**
 * A measure in force's "Since": its start when a later document confirms it;
 * otherwise "Not confirmed", with the planned date the documents give.
 */
export function sinceCell(measure: Measure): DateCell {
  const started = firstEvent(measure, "started");
  if (started?.confirmed === true) return { text: formatPartialDate(started.date), hint: null };
  const planned = started ?? firstEvent(measure, "due_to_start");
  return { text: NOT_CONFIRMED, hint: notStartedHint(planned === undefined ? null : formatPartialDate(planned.date)) };
}

/** A change's "When": its planned start or the date its state marks;
 *  "Not confirmed" when the documents give none. */
export function whenCell(measure: Measure): DateCell {
  const event = whenEvent(measure);
  return event === undefined ? { text: NOT_CONFIRMED, hint: NO_DATE_HINT } : { text: formatPartialDate(event.date), hint: null };
}

/** The date cell for the list a measure is in. */
export function dateCell(measure: Measure): DateCell {
  return measureList(measure) === "in_force" ? sinceCell(measure) : whenCell(measure);
}

/**
 * The reader's mark on a corrected row: "Changed by you" with the values it
 * had ("Was: In force."), "Added by you" on a row the reader added, or
 * "Removed by you" with its state before; null for a row the reader has not
 * touched.
 */
export function correctionNote(measure: Measure): { label: string; was: string | null } | null {
  const before = measure.changed_from ?? null;
  if (measure.removed) {
    const state = before === null ? measure.state : stateBefore(measure);
    return { label: REMOVED_BY_YOU, was: wasWords([measureStateWord(state)]) };
  }
  if (measure.origin === "user") return { label: ADDED_BY_YOU, was: null };
  if (before === null) return null;
  const was: string[] = [];
  if (before.state !== measure.state) was.push(measureStateWord(stateBefore(measure)));
  if ((before.applies_in ?? null) !== (measure.applies_in ?? null) && typeof before.applies_in === "string") {
    was.push(before.applies_in);
  }
  if (JSON.stringify(before.events ?? []) !== JSON.stringify(measure.events ?? [])) {
    was.push(dateCell({ ...measure, state: (stateBefore(measure) ?? measure.state) as Measure["state"], events: (before.events ?? []) as MeasureEvent[] }).text);
  }
  if (typeof before.name === "string" && before.name !== measure.name) was.push(before.name);
  return { label: CHANGED_BY_YOU, was: was.length > 0 ? wasWords(was) : null };
}

/** Whether any row carries the reader's correction. */
export function hasCorrections(measures: readonly Measure[]): boolean {
  return measures.some((measure) => correctionNote(measure) !== null);
}

/**
 * The events to store after the reader edits a row's date: the date the row
 * shows takes the new value (and the reader's word confirms it); with no such
 * date, a new event of the kind the state marks.
 *
 * Args:
 *   measure: The row as stored.
 *   state: The state the reader chose.
 *   date: The stored form of the reader's date, or null to leave the date out.
 *
 * Returns:
 *   The full list of events, to replace the stored one.
 */
export function eventsWithDate(measure: Measure, state: MeasureState, date: string | null): MeasureEvent[] {
  const events = [...(measure.events ?? [])];
  const marks: MeasureEvent["marks"] = state === "in_force" || state === "not_clear" ? "started" : (STATE_MARK[state] ?? "due_to_start");
  const shown = state === "in_force" ? (firstEvent(measure, "started") ?? firstEvent(measure, "due_to_start")) : whenEvent({ ...measure, state });
  const without = events.filter((event) => event !== shown);
  if (date === null) return without;
  return [...without, { date, marks: shown?.marks ?? marks, confirmed: true }];
}

/** The stored date a row's edit field starts from ("" when it has none). */
export function editableDate(measure: Measure): string {
  const shown = measureList(measure) === "in_force"
    ? (firstEvent(measure, "started") ?? firstEvent(measure, "due_to_start"))
    : whenEvent(measure);
  return shown === undefined ? "" : formatPartialDate(shown.date);
}

/**
 * One of the two lists as Markdown, for the download: a heading for the
 * measures in force, then each group's name and its rows as a list, a row's
 * place and date as its facts, and the reader's correction after them.
 *
 * Args:
 *   baseline: The stored baseline.
 *   list: Which list.
 *
 * Returns:
 *   The lines, ending in a blank one; none when the list is empty.
 */
export function measuresMarkdown(baseline: Baseline, list: MeasureList): string[] {
  const groups = list === "in_force" ? inForceGroups(baseline) : changeGroups(baseline);
  if (groups.length === 0) return [];
  const dateLabel = list === "in_force" ? "Since" : "When";
  const lines: string[] = list === "in_force" ? [`### ${MEASURES_IN_FORCE}`, ""] : [];
  const level = list === "in_force" ? "####" : "###";
  for (const group of groups) {
    lines.push(`${level} ${group.title}`, "");
    for (const measure of group.rows) {
      const name = isStruck(measure) ? `~~${measure.name}~~` : `**${measure.name}**`;
      const note = correctionNote(measure);
      const facts = [
        measure.applies_in?.trim() ? `Applies in ${measure.applies_in.trim()}` : null,
        `${dateLabel} ${dateCell(measure).text}`,
        note === null ? null : note.was === null ? note.label : `${note.label} (${note.was})`,
      ].filter((fact): fact is string => fact !== null);
      lines.push(`- ${name} · ${facts.join(" · ")}`);
    }
    lines.push("");
  }
  return lines;
}

/** The baseline's sections that hold a list after their prose, by the
 *  heading the baseline writer gives them. */
const LIST_SECTIONS: Readonly<Record<string, MeasureList>> = {
  "What is in place": "in_force",
  "What is already changing": "changing",
};

/** Which list a baseline section shows after its prose, or null. */
export function sectionList(title: string): MeasureList | null {
  return LIST_SECTIONS[title.trim()] ?? null;
}

/** The line under the baseline's title. */
export function baselineDateLine(date: string): string {
  return `Current policy and where things stand, at ${date}.`;
}
