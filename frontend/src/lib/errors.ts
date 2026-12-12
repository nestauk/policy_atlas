import { PROJECT, TASK } from "./vocabulary";

/** Machine-readable conflict conditions surfaced by the API (the real
 *  `ApiConflict` codes raised by the backend — see `runs.py`,
 *  `task_agent.py`, `check_ins.py`). */
type ConflictCode =
  | "run_active"
  | "task_agent_turn_in_progress"
  | "stale_turn"
  | "already_answered"
  | "plan_stale"
  | "no_completed_run"
  | "chat_turn_in_progress"
  | "chat_capacity"
  | "visibility_conflict"
  | "link_project_mismatch"
  | "link_source_unfinished"
  | "link_source_capability"
  | "nothing_to_propose"
  | "not_included"
  | "too_many_options"
  | "nothing_to_assess"
  | "nothing_to_rewrite"
  | "options_not_assessed"
  | "user_capacity"
  | "task_quota"
  | "confirm_expired"
  | "check_in_not_open"
  | "capability_not_enabled";

/** Human-readable, trigger-local conflict copy — the one place this
 *  copy lives; call sites wire it in rather than inlining their own. */
export const conflictSentences: Record<ConflictCode, string> = {
  run_active: `A run is already active for this ${TASK.lower}. Refresh to see its current progress.`,
  task_agent_turn_in_progress: "That Task Agent turn is still being prepared. Refresh to see the completed turn.",
  stale_turn: "That Task Agent turn is no longer the latest one. Refresh the Task Agent conversation and try again.",
  already_answered: "This check-in has already been answered. Refresh to see the recorded decision.",
  plan_stale:
    "The plan predates your latest Task Agent message. Review the updated plan, then start.",
  no_completed_run: `This ${TASK.lower} needs a completed run before you can chat about the evidence.`,
  chat_turn_in_progress: "A chat turn is already running. Refresh to see it finish.",
  chat_capacity: "Chat is at capacity right now. Try again shortly.",
  // A Task's own
  // visibility can't diverge from the Project it belongs to.
  visibility_conflict:
    `This ${TASK.one} is in a ${PROJECT.one}. Change the ${PROJECT.one}'s visibility, or leave the ${TASK.one} out of the ${PROJECT.one}.`,
  // The two rules a Link must satisfy when it is written.
  link_project_mismatch: `That Evidence search is in a different ${PROJECT.one}. Put both in the same ${PROJECT.one} first.`,
  link_source_unfinished: "That Evidence search has not finished a run yet. Wait for it, then try again.",
  link_source_capability: "A task can only start from an Evidence search task.",
  // The shortlist's refusals.
  nothing_to_propose: "Every included option already has a place or was set aside. There is nothing left to propose.",
  not_included: "Only an included option can be on the shortlist.",
  // Assess's refusals.
  // The shortlist says how many to take off (`assessLimitLine`); this is the line without the number.
  too_many_options: "You can assess up to 10 options. Take some off the shortlist.",
  nothing_to_assess: "Every shortlisted option is already assessed.",
  // The report's rewrite.
  nothing_to_rewrite: "A report needs two assessed options on the shortlist.",
  options_not_assessed: "Some shortlisted options have no assessment yet. Assess them first.",
  // Per-user caps and the check-in confirmation window.
  // No numbers here: the limits are server settings (RUNS_PER_USER,
  // TASK_QUOTA_PER_YEAR) and the quota banner reads its number from `/me`.
  user_capacity: "You already have the maximum number of runs in progress. Wait for one to finish.",
  task_quota: "You have reached your usage quota of tasks. Contact your Policy Atlas administrator to request more.",
  confirm_expired: "This confirmation has expired. Review the latest check-in and confirm again.",
  // The baseline's measures, after its check-in is answered (the server's own words).
  check_in_not_open: "The list of measures can be changed only while the baseline check-in is open.",
  // A create refused because the feature is off for the person (a 422, not a conflict).
  capability_not_enabled: "This kind of task is not available to you now.",
};

/**
 * Type guard: does `code` name one of the API's known conflict codes?
 *
 * Args:
 *   code: A `error.code` value pulled off a thrown query/mutation error.
 *
 * Returns:
 *   Whether `code` is a key of `conflictSentences`.
 */
export function isConflictCode(code: string | undefined | null): code is ConflictCode {
  return code !== undefined && code !== null && code in conflictSentences;
}

/** Suggest more's own words for a shared code: there, `plan_stale` means
 *  the longlist predates a changed plan input. */
export const suggestConflictSentences: Partial<Record<ConflictCode, string>> = {
  plan_stale: "The plan has changed since the longlist was built. Rebuild the longlist first.",
};

/** An action the server was too busy for (503 `busy`). The control stays enabled. */
export const BUSY_NOTICE = "Policy Atlas is busy. Try again in a moment.";
/** An action the firewall blocked (a 429 with none of the API's own codes). */
export const BLOCKED_NOTICE = "Too many requests from your network. Try again in a minute.";

/** A Theory of change review that failed, or was lost when the server stopped. */
export const TOC_REVIEW_NOT_FINISHED = "The review did not finish. Run it again.";

/** The plan change whose result never came (`lost`). */
export const PLAN_CHANGE_LOST = "The plan change did not finish. Try again.";

/**
 * The notice for an action the server was busy for, or the firewall blocked.
 *
 * Args:
 *   error: What the action threw.
 *
 * Returns:
 *   The busy or blocked sentence, or null for any other failure.
 */
export function busyOrBlockedNotice(error: unknown): string | null {
  const { status, code } = apiErrorInfo(error);
  if (status === 503 && code === "busy") return BUSY_NOTICE;
  if (status === 429 && !isConflictCode(code)) return BLOCKED_NOTICE;
  return null;
}

/** A failed action's notice: busy or blocked when the server said so
 *  (`busyOrBlockedNotice`), else the action's own sentence for the code when
 *  `overrides` has one (`lost` included), else the API's conflict sentence
 *  when the thrown error names one, else the action's own fallback. */
export function actionFailedNotice(
  error: unknown,
  fallback: string,
  overrides: Partial<Record<string, string>> = {},
): string {
  const busyOrBlocked = busyOrBlockedNotice(error);
  if (busyOrBlocked !== null) return busyOrBlocked;
  const { code } = apiErrorInfo(error);
  if (code !== undefined && overrides[code] !== undefined) return overrides[code];
  return isConflictCode(code) ? conflictSentences[code] : fallback;
}

/**
 * The server's own words on a failed request, when they are fit to show: a
 * refusal of the API's own (a conflict or a limit sentence). A job that
 * failed inside (`model_failed`) or sent no word (`lost`), or a failure with
 * no message, has none: the surface says its own sentence instead.
 *
 * Args:
 *   error: The `error` thrown by a mutation function.
 *
 * Returns:
 *   The message, or null.
 */
export function refusalMessage(error: unknown): string | null {
  const { code } = apiErrorInfo(error);
  if (code === "model_failed" || code === "lost") return null;
  const message = error instanceof Error ? error.message : "";
  return message !== "" ? message : null;
}

/** What a failed API call says, whichever shape it was thrown in. */
export interface ApiErrorInfo {
  /** The HTTP status; absent for a network failure. */
  status?: number;
  /** The envelope's machine-readable code. */
  code?: string;
  /** The server's `Retry-After`, in milliseconds. */
  retryAfterMs?: number;
}

/**
 * Build the error a read throws: an `Error` that keeps the response's
 * envelope (`error.error.code`) and adds its `status`, `code` and
 * `retryAfterMs`.
 *
 * Args:
 *   body: The parsed error body the API client returned.
 *   response: The response it came from.
 *
 * Returns:
 *   The error to throw.
 */
export function apiError(body: unknown, response: Response): Error & ApiErrorInfo {
  const envelope = isRecord(body) && isRecord(body.error) ? body.error : undefined;
  const message = typeof envelope?.message === "string" ? envelope.message : `Request failed with status ${response.status}`;
  const info: ApiErrorInfo = { status: response.status };
  if (typeof envelope?.code === "string") info.code = envelope.code;
  const wait = retryAfterMs(response.headers.get("Retry-After"));
  if (wait !== null) info.retryAfterMs = wait;
  return Object.assign(new Error(message), isRecord(body) ? body : {}, info);
}

/**
 * Read what a failed call says from either thrown shape: an action's
 * `Error{code,status}`, a read's `apiError`, or a bare envelope
 * (`{ error: { code } }`).
 *
 * Args:
 *   error: The `error` thrown by a query or mutation function.
 *
 * Returns:
 *   The status, code and wait it carries; empty for a network failure.
 */
export function apiErrorInfo(error: unknown): ApiErrorInfo {
  if (!isRecord(error)) return {};
  const info: ApiErrorInfo = {};
  if (typeof error.status === "number") info.status = error.status;
  const code = typeof error.code === "string" ? error.code : isRecord(error.error) ? error.error.code : undefined;
  if (typeof code === "string") info.code = code;
  if (typeof error.retryAfterMs === "number") info.retryAfterMs = error.retryAfterMs;
  return info;
}

/**
 * Extract the API's machine-readable error `code` from a thrown
 * query or mutation error, whichever shape it was thrown in.
 *
 * Args:
 *   error: The `error` thrown by a query or mutation function.
 *
 * Returns:
 *   The `code`, or `undefined` if the shape doesn't match.
 */
export function errorCode(error: unknown): string | undefined {
  return apiErrorInfo(error).code;
}

/**
 * Read a `Retry-After` header as a wait in milliseconds.
 *
 * Args:
 *   value: The header: whole seconds, or an HTTP date.
 *
 * Returns:
 *   The wait (0 or more), or `null` when the header is absent or unreadable.
 */
export function retryAfterMs(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value.trim() === "") return null;
  const seconds = Number(value);
  if (Number.isFinite(seconds)) return Math.max(0, seconds * 1000);
  const at = Date.parse(value);
  return Number.isNaN(at) ? null : Math.max(0, at - Date.now());
}

/** Field-indexed messages suitable for input-adjacent rendering. */
export type FieldErrorMap = Record<string, string[]>;

/**
 * Convert the API's 422 validation envelope to field-indexed messages.
 *
 * Args:
 *   envelope: Unknown response body received from the API.
 *
 * Returns:
 *   Messages keyed by the final string location segment (for example, `name`).
 */
export function fieldErrorsFromEnvelope(envelope: unknown): FieldErrorMap {
  if (!isRecord(envelope) || !Array.isArray(envelope.detail)) return {};

  return envelope.detail.reduce<FieldErrorMap>((errors, detail) => {
    if (!isRecord(detail) || !Array.isArray(detail.loc) || typeof detail.msg !== "string") return errors;
    const field = [...detail.loc].reverse().find((part): part is string => typeof part === "string");
    if (!field) return errors;
    return { ...errors, [field]: [...(errors[field] ?? []), detail.msg] };
  }, {});
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
