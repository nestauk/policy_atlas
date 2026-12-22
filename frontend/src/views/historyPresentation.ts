import { formatDate } from "../lib/dates";
import { actorLabel } from "./labs/collab/labsRead";
import { friendlyDecisionDetails } from "./decisionsPresentation";
import { confirmTarget } from "./workspace/PartCard";
import { formatElapsed } from "./workspace/runProgress";

/** A detail line under a row, shown when the reader opens it. */
type HistoryDetail = { label: string; value: string };

/** One thing that happened, already reduced to what a reader sees. */
export type HistoryEntry = {
  kind: "entry";
  /** Stable list key, never rendered. */
  id: string;
  /** ISO timestamp the row is ordered and grouped by. */
  at: string;
  /** One plain sentence with its subject ("You chose “Standard depth”."). */
  sentence: string;
  /** A scope edit's own lines, one per change, under the sentence. */
  lines?: string[];
  /** A failure: the row carries the red status mark before its sentence,
   *  and the sentence says what failed (the Word Beside the Colour Rule). */
  failed: boolean;
  /** What the row opens to, when the source carries anything. */
  details?: HistoryDetail[];
  /** A theory-of-change edit the reader may undo: its event id. */
  undoEventId?: string;
};

/** One run, folded to its outcome line, its steps behind "Show steps". */
export type HistoryRun = {
  kind: "run";
  id: string;
  at: string;
  /** The outcome and the run's time ("Ran the evidence search · 36 min"). */
  sentence: string;
  failed: boolean;
  steps: HistoryEntry[];
};

export type HistoryItem = HistoryEntry | HistoryRun;

/** One day of the history, under its heading. */
export type HistoryDay = {
  /** The local calendar day, `YYYY-MM-DD`; the list key. */
  key: string;
  /** "Today", "Yesterday", else "Tuesday 3 November 2026". */
  heading: string;
  items: HistoryItem[];
};

/**
 * Who is reading, so the Task Agent turns say "You" only for the reader's own
 * words. The decision log's sentences arrive with their subject already
 * resolved for this reader by the server, and are shown as given.
 */
export type HistoryViewer = {
  /** The reader owns the task: its Task Agent turns are theirs. */
  isOwner: boolean;
  /** The owner's display name, for a colleague reading the owner's task. */
  ownerName: string | null;
  /** The task's capability, which names its runs. */
  capability?: string;
};

/** One theory-of-change edit, as `GET .../toc/history` gives it. */
type EditLike = {
  event_id: string;
  at: string;
  who: string;
  what: string;
  undoable: boolean;
};

type DecisionLike = {
  sequence: number;
  occurred_at: string;
  kind: string;
  summary: string;
  decided_by?: string | null;
  detail?: Record<string, unknown> | null;
  capability_run_id?: string | null;
  /** The person who acted, by name, when the server knows them. */
  actor_display?: string | null;
  /** The person who acted is the reader. */
  actor_is_viewer?: boolean | null;
};

type TurnLike = {
  turn_index: number;
  created_at: string;
  user_message: string;
  reply?: string | null;
  status: "pending" | "completed" | "failed";
};

/** The subject for an owner whose name is unknown: the server's word. */
const OWNERLESS_SUBJECT = "Someone";

/**
 * The run's own events: folded under the run's one line. Everything else (a
 * check-in answer, a plan approval, a rename, a longlist change) is a
 * decision a reader audits, and stays a row of its own.
 */
const STEP_KINDS = new Set([
  "run.opened",
  "run.parked",
  "run.finished",
  "run.interrupted",
  "component.completed",
  "component.failed",
  "component.skipped",
  "search.executed",
  "steering.pause",
]);

/** What a run is called in its line, by the task's capability. */
const RUN_NOUN: Record<string, string> = {
  evidence_search: "the evidence search",
  options_scoping: "the options scoping",
};

/** What a Labs event (`labs.<kind>.<verb>`) is about, in words. A kind not
 *  listed (a chat's messages, the runs behind the work) is the work's own
 *  plumbing and stays out of the record. */
const LABS_THING: Record<string, string> = {
  value_model: "cost-benefit model",
  review: "critical review",
  expert_map: "expert map",
  proposal: "proposal",
  comment: "comment",
};

/** A Labs verb an actor did, in words; a verb not listed reads as itself. */
const LABS_DID: Record<string, string> = { created: "created", updated: "changed" };

/** A Labs verb that is the work's own state, with no one behind it. */
const LABS_STATE: Record<string, string> = { succeeded: "is ready", failed: "failed", stale: "is out of date" };

/**
 * A Labs event as a History sentence naming who acted: an agent by its name
 * ("Policy Agent created the cost-benefit model “Reception classes”."), a person as
 * the log names them ("You accepted the proposal."), or the work itself
 * ("The critical review “Budget speech” is ready."). `null` for the plumbing.
 */
function labsSentence(decision: DecisionLike): { sentence: string; failed: boolean } | null {
  const [, kind = "", verb = ""] = decision.kind.split(".");
  const thing = LABS_THING[kind];
  if (thing === undefined) return null;
  const title = stringField(decision.detail, "title");
  const named = `the ${thing}${title === null ? "" : ` “${title}”`}`;
  const state = LABS_STATE[verb];
  if (state !== undefined) {
    return { sentence: `${named[0].toUpperCase()}${named.slice(1)} ${state}.`, failed: verb === "failed" };
  }
  const actor = decision.detail?.actor as { agent?: string | null } | undefined;
  const agent = typeof actor?.agent === "string" && actor.agent !== "" ? actor.agent : null;
  const who =
    agent !== null
      ? actorLabel(agent)
      : decision.actor_is_viewer === true
        ? "You"
        : (decision.actor_display ?? OWNERLESS_SUBJECT);
  return { sentence: `${who} ${LABS_DID[verb] ?? verb} ${named}.`, failed: false };
}

/** The local calendar day of a timestamp, as `YYYY-MM-DD`. */
function dayKey(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/**
 * A day's heading: "Today", "Yesterday", else the long date led by its
 * weekday ("Tuesday 3 November 2026").
 */
export function dayHeading(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  const key = dayKey(date);
  if (key === dayKey(now)) return "Today";
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (key === dayKey(yesterday)) return "Yesterday";
  return formatDate(date, "long", { weekday: true });
}

/** A string field of a decision's payload, when it is one. */
function stringField(detail: DecisionLike["detail"], key: string): string | null {
  const value = detail?.[key];
  return typeof value === "string" && value.trim() !== "" ? value.trim() : null;
}

/**
 * A Task Agent turn as a sentence. A part card's press carries a machine
 * marker on its last line (`[confirm part=… option=…]`, parsed by the part
 * card's own `confirmTarget`); it reads as the choice, and a scope edit as
 * its changes, one per line.
 */
/** The full stop after a closing quote, left out when the quoted words end
 *  their own sentence (no "“Why?”."). */
function stopAfter(quoted: string): string {
  return /[.?!]$/.test(quoted) ? "" : ".";
}

function turnSentence(turn: TurnLike, subject: string): { sentence: string; lines?: string[] } {
  const message = turn.user_message.trim();
  // A code-authored line has no user message.
  if (message === "") return { sentence: "The Task Agent posted an update." };
  const failed = turn.status === "failed" ? " This didn't send." : "";
  if (confirmTarget(message) !== null) {
    const body = message.split("\n").slice(0, -1).join("\n").trim();
    const [first = "", ...rest] = body.split("\n").map((line) => line.trim()).filter((line) => line !== "");
    if (first === "Update the scope:") {
      return {
        sentence: `${subject} changed the scope:${failed}`,
        lines: rest.map((line) => line.replace(/^-\s*/, "")),
      };
    }
    return { sentence: `${subject} chose “${body}”${stopAfter(body)}${failed}` };
  }
  const verb = turn.turn_index === 0 ? "asked" : "wrote";
  return { sentence: `${subject} ${verb}: “${message}”${failed === "" ? "" : `${stopAfter(message)}${failed}`}` };
}

/** A run's search row's terms: every query it sent (the server's
 *  `detail.queries`, in the order sent), one per line. */
function searchTerms(decision: DecisionLike): HistoryDetail[] {
  const queries = decision.detail?.queries;
  const terms = Array.isArray(queries)
    ? queries.filter((term): term is string => typeof term === "string" && term.trim() !== "")
    : [];
  return terms.length === 0 ? [] : [{ label: "Search terms", value: terms.join("\n") }];
}

/**
 * A run's one line: its outcome and its time (wording P10).
 * The outcome is read from the run's own events: finished, stopped, a step
 * that failed, waiting at a check-in, or still running. The time is the time
 * the run worked: `pausedMs`, its waits at check-ins, is left out.
 */
function runLine(
  steps: readonly HistoryEntry[],
  kinds: readonly string[],
  endStatus: string | null,
  capability: string | undefined,
  pausedMs: number,
): {
  sentence: string;
  failed: boolean;
} {
  const noun = RUN_NOUN[capability ?? ""] ?? RUN_NOUN.evidence_search;
  const Noun = noun[0].toUpperCase() + noun.slice(1);
  const start = Date.parse(steps[0].at);
  const end = Date.parse(steps[steps.length - 1].at);
  const time = formatElapsed(Math.max(0, end - start - pausedMs) / 1000, { withSeconds: false });
  if (kinds.includes("run.interrupted") || endStatus === "aborted" || endStatus === "interrupted") {
    return { sentence: `${Noun} stopped · ${time}`, failed: true };
  }
  if (endStatus === "failed") return { sentence: `${Noun} didn't complete · ${time}`, failed: true };
  if (kinds.includes("run.finished")) return { sentence: `Ran ${noun} · ${time}`, failed: false };
  if (kinds.includes("component.failed")) return { sentence: `${Noun} didn't complete · ${time}`, failed: true };
  if (kinds[kinds.length - 1] === "run.parked") {
    return { sentence: `${Noun} is waiting at a check-in`, failed: false };
  }
  return { sentence: `${Noun} is running`, failed: false };
}

/**
 * The task's history: what was asked, what was agreed, and what then happened.
 *
 * The decision log alone starts at plan approval, which omits the two things
 * a reader most wants when auditing — the question that started it and the
 * negotiation that shaped the plan. Merging the Task Agent turns in by time
 * puts those first, where they happened. Each run folds to one line, its
 * steps under it. The decision log's sentences come from the server with
 * who acted already in them; the turns name the owner, "You" only for the
 * owner (H6).
 *
 * A theory of change's edits join them, so the conversation, the checks and
 * the user's changes read as one record.
 *
 * Ordering is by timestamp, with the Task Agent turn's own index and the
 * decision's sequence breaking ties, so two records written in the same
 * instant keep the order they were actually recorded in.
 *
 * Args:
 *   decisions: The task's decision log, any order.
 *   turns: The task's Task Agent turns, any order.
 *   viewer: Who is reading (defaults to the owner, unnamed).
 *   edits: A theory of change's edits, any order.
 *
 * Returns:
 *   The rows in the order they happened.
 */
export function mergeHistory(
  decisions: readonly DecisionLike[] | undefined,
  turns: readonly TurnLike[] | undefined,
  viewer: HistoryViewer = { isOwner: true, ownerName: null },
  edits: readonly EditLike[] = [],
): HistoryItem[] {
  // The tiebreak rides alongside the row rather than on it, so it cannot leak
  // into what the view renders.
  const rows: Array<{ item: HistoryItem; tiebreak: number }> = [];
  const ownerSubject = viewer.isOwner ? "You" : (viewer.ownerName ?? OWNERLESS_SUBJECT);

  for (const turn of turns ?? []) {
    const { sentence, lines } = turnSentence(turn, ownerSubject);
    rows.push({
      tiebreak: turn.turn_index,
      item: {
        kind: "entry",
        id: `turn-${turn.turn_index}`,
        at: turn.created_at,
        sentence,
        lines,
        failed: turn.status === "failed",
        details:
          turn.reply != null && turn.reply !== ""
            ? [{ label: "The Task Agent replied", value: turn.reply }]
            : undefined,
      },
    });
  }

  // The server's sentence as given; details through the client allowlist,
  // and a run's search row opens to its terms.
  const runs = new Map<
    string,
    Array<{ entry: HistoryEntry; kind: string; sequence: number; status: string | null }>
  >();
  // Everything recorded against each run, its check-in answers included: a
  // wait at a check-in ends at the next of them.
  const acts = new Map<string, DecisionLike[]>();
  for (const decision of decisions ?? []) {
    if (decision.kind.startsWith("labs.")) {
      const labs = labsSentence(decision);
      if (labs !== null) {
        rows.push({
          tiebreak: decision.sequence,
          item: { kind: "entry", id: `decision-${decision.kind}-${decision.sequence}`, at: decision.occurred_at, ...labs },
        });
      }
      continue;
    }
    const details = [
      ...friendlyDecisionDetails(decision.detail as never).map((detail) => ({
        label: detail.label,
        value: String(detail.value),
      })),
      ...(decision.kind === "search.executed" ? searchTerms(decision) : []),
    ];
    const entry: HistoryEntry = {
      kind: "entry",
      id: `decision-${decision.kind}-${decision.sequence}`,
      at: decision.occurred_at,
      sentence: decision.summary,
      failed: decision.kind === "component.failed",
      details: details.length > 0 ? details : undefined,
    };
    const runId = decision.capability_run_id;
    if (runId != null) acts.set(runId, (acts.get(runId) ?? []).concat(decision));
    if (runId != null && STEP_KINDS.has(decision.kind)) {
      const steps = runs.get(runId) ?? [];
      steps.push({
        entry,
        kind: decision.kind,
        sequence: decision.sequence,
        status: decision.kind === "run.finished" ? stringField(decision.detail, "status") : null,
      });
      runs.set(runId, steps);
    } else {
      rows.push({ tiebreak: decision.sequence, item: entry });
    }
  }

  for (const [runId, recorded] of runs) {
    recorded.sort((left, right) => left.entry.at.localeCompare(right.entry.at) || left.sequence - right.sequence);
    const steps = recorded.map((step) => step.entry);
    // A wait runs from a pause to the next record against the run (the
    // answer). It counts only once a later step shows the run carried on.
    const end = Date.parse(steps[steps.length - 1].at);
    let pausedAt: number | null = null;
    let pausedMs = 0;
    for (const act of (acts.get(runId) ?? []).sort((left, right) => left.sequence - right.sequence)) {
      const at = Date.parse(act.occurred_at);
      if (act.kind === "run.parked") pausedAt ??= at;
      else if (pausedAt !== null) {
        if (at <= end) pausedMs += Math.max(0, at - pausedAt);
        pausedAt = null;
      }
    }
    const { sentence, failed } = runLine(
      steps,
      recorded.map((step) => step.kind),
      recorded.find((step) => step.status !== null)?.status ?? null,
      viewer.capability,
      pausedMs,
    );
    rows.push({
      tiebreak: recorded[0].sequence,
      item: { kind: "run", id: `run-${runId}`, at: steps[0].at, sentence, failed, steps },
    });
  }

  // A theory of change's edits to its boxes, connections and evidence:
  // who changed what, with Undo where the server allows it.
  for (const [index, edit] of edits.entries()) {
    rows.push({
      tiebreak: index,
      item: {
        kind: "entry",
        id: `edit-${edit.event_id}`,
        at: edit.at,
        sentence: `${edit.what} (${edit.who})`,
        failed: false,
        undoEventId: edit.undoable ? edit.event_id : undefined,
      },
    });
  }

  return rows
    .sort((left, right) => left.item.at.localeCompare(right.item.at) || left.tiebreak - right.tiebreak)
    .map((row) => row.item);
}

/**
 * The history grouped by the local day it happened on, oldest first, each
 * day under its heading.
 *
 * Args:
 *   items: The merged rows, in order.
 *   now: The clock "Today" and "Yesterday" are read against.
 *
 * Returns:
 *   One group per day, in order.
 */
export function groupByDay(items: readonly HistoryItem[], now: Date = new Date()): HistoryDay[] {
  const days: HistoryDay[] = [];
  for (const item of items) {
    const key = dayKey(new Date(item.at));
    const last = days[days.length - 1];
    if (last !== undefined && last.key === key) last.items.push(item);
    else days.push({ key, heading: dayHeading(item.at, now), items: [item] });
  }
  return days;
}
