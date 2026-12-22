/*
 * A task's status words: the one place a
 * task row or a run says what state it is in. The task list's row, the run
 * trace, the run status bar and the browser title all come here, and the
 * caller adds only what is live (the step in progress, its timer).
 *
 * One separator, " · ", across the words. A paused run names who
 * it waits on: the reader ("waiting on you"), or the owner by first name, or
 * no one when it has no owner. A shortlist that waits for its owner's review
 * reads as a paused task does. An archived task reads "Archived", whatever
 * its last run.
 */

import type { components } from "../../api/gen/types";
import type { StatusTone } from "./Card";

type LatestRun = components["schemas"]["TaskOut"]["latest_run"];

/** A run's status as the wire names it (`running`, `paused`, `succeeded`,
 *  `degraded`, `failed`, `interrupted`, `aborted`), or none for a task that
 *  has not run. */
export type RunStatusLike = string | null | undefined;

/** Who a task belongs to and where it sits, for the words. */
export type StatusContext = {
  /** `TaskOut.is_owner`; a caller with no organisation owns every row, so
   *  undefined reads as the reader's own task. */
  isOwner?: boolean;
  /** `TaskOut.owner_display`, or null for an ownerless task. */
  ownerName?: string | null;
  /** `TaskOut.status === "archived"`. */
  archived?: boolean;
  /** A finished run old enough to read as stale (`isStale`). */
  stale?: boolean;
};

/** A live run, before the caller adds its step. */
export const RUNNING_WORD = "Running";

/** A run that waits for its turn to start. */
export const WAITING_WORD = "Waiting to start";

/** A run status this build does not know (a newer server's). */
export const UNKNOWN_STATUS_WORD = "In progress";

/** The first word of a display name ("Grace Hopper" → "Grace"). */
function firstName(name: string | null | undefined): string {
  return name?.trim().split(/\s+/)[0] ?? "";
}

/**
 * The status a task shows: a shortlist that waits for its owner's review
 * (`TaskOut.awaiting_shortlist_review`) shows as paused.
 *
 * Args:
 *   status: The latest run's status, or none.
 *   awaitingShortlistReview: Whether the shortlist waits for the owner.
 *
 * Returns:
 *   The status to pass to `taskStatusWord` and `taskStatusTone`.
 */
export function shownStatus(status: RunStatusLike, awaitingShortlistReview: boolean): RunStatusLike {
  return awaitingShortlistReview ? "paused" : status;
}

/**
 * The status word for a task row or a run.
 *
 * Args:
 *   status: The latest run's status, or none.
 *   context: Whose task it is, whether it is archived, whether it is stale.
 *
 * Returns:
 *   "Waiting to start", "Running", "Paused · waiting on you", "Paused · waiting on <first
 *   name>", "Paused", "Complete", "Complete · with gaps", "Stale", "Failed",
 *   "Stopped", "Archived", "Not started", or "In progress" for a status this
 *   build does not know.
 */
export function taskStatusWord(status: RunStatusLike, context: StatusContext = {}): string {
  if (context.archived === true) return "Archived";
  if (status === null || status === undefined) return "Not started";
  switch (status) {
    case "queued":
      return WAITING_WORD;
    case "running":
      return RUNNING_WORD;
    case "paused": {
      if (context.isOwner !== false) return "Paused · waiting on you";
      const owner = firstName(context.ownerName);
      return owner !== "" ? `Paused · waiting on ${owner}` : "Paused";
    }
    case "succeeded":
      return context.stale === true ? "Stale" : "Complete";
    case "degraded":
      return "Complete · with gaps";
    case "failed":
      return "Failed";
    case "interrupted":
    case "aborted":
      return "Stopped";
    default:
      return UNKNOWN_STATUS_WORD;
  }
}

type RunStatus = components["schemas"]["LatestRun"]["status"];

/** Whether each status the contract names has ended: a new status is a type error here. */
const ENDED: Record<RunStatus, boolean> = {
  queued: false,
  running: false,
  paused: false,
  succeeded: true,
  degraded: true,
  failed: true,
  aborted: true,
  interrupted: true,
};

/**
 * Whether a run has ended: succeeded, degraded, failed, aborted or
 * interrupted. A status this build does not know has not.
 *
 * Args:
 *   status: The run's status, or none.
 *
 * Returns:
 *   Whether the run has ended.
 */
export function isEnded(status: RunStatusLike): boolean {
  return status != null && Object.hasOwn(ENDED, status) && ENDED[status as RunStatus];
}

/** Whether each status the contract names ended with something to read: a new status is a type error here. */
const HAS_RESULT: Record<RunStatus, boolean> = {
  queued: false,
  running: false,
  paused: false,
  succeeded: true,
  degraded: true,
  failed: false,
  aborted: false,
  interrupted: false,
};

/**
 * Whether a run ended with something to read: succeeded, or degraded (which
 * opens its result like succeeded). A status this build does not know has not.
 *
 * Args:
 *   status: The run's status, or none.
 *
 * Returns:
 *   Whether the run has a result.
 */
export function hasResult(status: RunStatusLike): boolean {
  return status != null && Object.hasOwn(HAS_RESULT, status) && HAS_RESULT[status as RunStatus];
}

/**
 * Whether a run ended with nothing to read: failed, aborted or interrupted.
 * A status this build does not know has not.
 *
 * Args:
 *   status: The run's status, or none.
 *
 * Returns:
 *   Whether the run ended without a result.
 */
export function endedWithoutResult(status: RunStatusLike): boolean {
  return isEnded(status) && !hasResult(status);
}

/**
 * Whether a run is in progress: it waits to start, runs or waits on a
 * person. A status this build does not know counts as in progress.
 *
 * Args:
 *   status: The run's status, or none.
 *
 * Returns:
 *   Whether the run has not ended.
 */
export function runInProgress(status: RunStatusLike): boolean {
  return status != null && !isEnded(status);
}

/**
 * Whether a run is one the server counts as active (`TaskOut.active_run`):
 * queued, running or paused. Unlike `runInProgress`, a status this build does
 * not know is not.
 *
 * Args:
 *   status: The run's status, or none.
 *
 * Returns:
 *   Whether the status is a known one that has not ended.
 */
export function isActiveStatus(status: RunStatusLike): boolean {
  return status != null && Object.hasOwn(ENDED, status) && !ENDED[status as RunStatus];
}

/**
 * The task row's status mark beside the word (`StatusMark`'s tone).
 *
 * Args:
 *   status: The latest run's status, or none.
 *   archived: An archived task's mark is idle, whatever its last run.
 *
 * Returns:
 *   The mark's tone.
 */
export function taskStatusTone(status: RunStatusLike, archived = false): StatusTone {
  if (archived) return "idle";
  if (status === null || status === undefined) return "idle";
  switch (status) {
    case "queued":
    case "running":
      return "running";
    case "paused":
      return "paused";
    case "succeeded":
    case "degraded":
      return "complete";
    case "failed":
    case "interrupted":
      return "failed";
    case "aborted":
      return "idle";
    default:
      return "running";
  }
}

/** A task is stale once its finished run is this old. */
const STALE_AFTER_MONTHS = 12;

/**
 * Whether a finished task is old enough to read as stale.
 *
 * Derived, never stored: staleness is a fact about the calendar, not a state
 * the run reaches, so caching it on the row would mean a task quietly staying
 * "fresh" forever. Only a succeeded run can be stale — a failed one has a
 * more important thing to say about itself.
 *
 * Args:
 *   latestRun: The task's latest run (`TaskOut.latest_run`).
 *   now: The current time; a parameter so the twelve-month boundary is
 *     testable without mocking the clock.
 *
 * Returns:
 *   True when the run succeeded more than twelve months before `now`.
 */
export function isStale(latestRun: LatestRun, now: Date = new Date()): boolean {
  if (latestRun?.status !== "succeeded") return false;
  const endedAt = latestRun.ended_at;
  if (endedAt == null) return false;
  const cutoff = new Date(now);
  cutoff.setMonth(cutoff.getMonth() - STALE_AFTER_MONTHS);
  return new Date(endedAt) < cutoff;
}

/** What kind of walk a run is: an Evidence search, a scoping
 *  task's baseline walk, its longlist walk, an added option's own search,
 *  the shortlist walk, or the assessment of the shortlisted options (its
 *  option walks and the report it writes; a report rewrite too); and a theory of change's walks: the draft,
 *  an uploaded theory's read, the evidence check and "Update the report";
 *  and a Labs kind's one run, named for its capability.
 *  A finished run's words follow it ("the evidence base is ready" is wrong
 *  for a longlist). */
export type WalkKind =
  | "evidence_search"
  | "baseline"
  | "longlist"
  | "option_search"
  | "shortlist"
  | "assessment"
  | "toc_draft"
  | "toc_read"
  | "toc_check"
  | "toc_report_update"
  | "critical_review"
  | "stakeholder_mapping"
  | "value_for_money";

/** The words a run that finished well ends with, per walk: the trace's top
 *  line and the browser title's unseen finish ("● Report ready"). A theory
 *  of change's draft and an uploaded theory's read both end "Theory
 *  drafted"; its check ends "Evidence checked". */
export const READY_WORDS: Record<WalkKind, string> = {
  evidence_search: "Report ready",
  baseline: "The baseline is ready",
  longlist: "The longlist is ready",
  option_search: "The option's search is done",
  shortlist: "The shortlist is proposed",
  assessment: "The options are assessed",
  toc_draft: "Theory drafted",
  toc_read: "Theory drafted",
  toc_check: "Evidence checked",
  toc_report_update: "Report ready",
  critical_review: "Review ready",
  stakeholder_mapping: "Expert map ready",
  value_for_money: "Cost-benefit model ready",
};

/** The run trace's second line while a finished longlist or shortlist waits
 *  for the owner's review (`TaskOut.awaiting_shortlist_review`). */
export const SHORTLIST_REVIEW_GUIDANCE = "Check the shortlist and change it if you need to. Then click Assess.";
