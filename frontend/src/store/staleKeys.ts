import type { SseFrame } from "../api/sseFrame";
import type { PendingFrame } from "../api/streamFrames";

/**
 * A query key under `["tasks", taskId]`, without that prefix. It matches
 * every key it begins, except `["toc"]`, which names the graph alone (its
 * evidence, history, proposals and uploads have keys of their own).
 */
export type TaskKey = readonly string[];

/** The keys under a task that only the graph read uses. */
export const TOC_GRAPH: TaskKey = ["toc"];

const SOURCES: TaskKey[] = [["funnel"], ["landscape"], ["evidence"], ["coverage"], ["source-dossier"]];
const OPTIONS: TaskKey[] = [["longlist"], ["options"]];
const TOC_EVIDENCE: TaskKey = ["toc", "evidence"];
const TOC_HISTORY: TaskKey = ["toc", "history"];

/**
 * What each stage writes, by the read models that show it. Every stage of
 * the tracked run also moves the task's own row (its stage line), its runs
 * (their step rows) and the steering history (`STAGE_BASE`).
 */
const STAGE_KEYS: Record<string, TaskKey[]> = {
  acquire: SOURCES,
  screen: [...SOURCES, ["baseline"]],
  option_screen: [...SOURCES, ["baseline"], ["options"]],
  classify: [["landscape"], ["evidence"], ["source-dossier"], ["artefact"], ...OPTIONS, TOC_GRAPH, TOC_EVIDENCE],
  appraise: [...SOURCES, ["artefact"], ...OPTIONS, TOC_GRAPH, TOC_EVIDENCE],
  ingest: SOURCES,
  characterise: [["landscape"], ["artefact"]],
  select: [["funnel"], ["evidence"], ["coverage"], ["source-dossier"]],
  extract: [...SOURCES, ["findings"], ["artefact"]],
  group: [["groups"], ["findings"], ["artefact"]],
  synthesise: [...SOURCES, ["artefact"]],
  inherit: SOURCES,
  extract_interventions: [["source-records"], ...OPTIONS],
  suggest: OPTIONS,
  option_searches: [...OPTIONS, ...SOURCES],
  longlist: [...OPTIONS, ["source-records"], ["evidence"]],
  option_profile: [...OPTIONS, ["source-records"], ["evidence"]],
  constrain: [...OPTIONS, ["source-records"], ["evidence"]],
  theme: [...OPTIONS, ["source-records"], ["evidence"]],
  shortlist: [...OPTIONS, ["source-records"], ["evidence"]],
  longlist_status: [...OPTIONS, ["source-records"], ["evidence"]],
  baseline_search_plan: [["baseline"]],
  first_read: [["baseline"]],
  measures_ledger: [["baseline"], ...OPTIONS],
  baseline_analysts: [["baseline"], ...OPTIONS],
  baseline_write: [["baseline"], ["artefact"], ...SOURCES],
  option_search_plan: [...OPTIONS, ["report"]],
  scheme_ledger: [...OPTIONS, ["report"]],
  option_map: [...OPTIONS, ["report"]],
  option_analysts: [...OPTIONS, ["report"]],
  option_claims: [...OPTIONS, ["report"]],
  page_write: [...OPTIONS, ["report"]],
  option_preferences: [...OPTIONS, ["report"]],
  option_assessments: [...OPTIONS, ["report"]],
  assess_options: [...OPTIONS, ["report"]],
  scoping_report: [["report"]],
  toc_draft: [TOC_GRAPH, TOC_HISTORY],
  toc_read: [TOC_GRAPH, TOC_HISTORY, ["toc", "uploads"]],
  toc_item_searches: [TOC_GRAPH, ["evidence"]],
  toc_new_link_searches: [TOC_GRAPH, ["evidence"]],
  toc_retry_searches: [TOC_GRAPH, ["evidence"]],
  toc_select: [TOC_GRAPH, ["evidence"], ["funnel"]],
  toc_search_new: [TOC_GRAPH, ["evidence"], ["funnel"]],
  toc_discover: [TOC_GRAPH, ["toc", "proposals"], TOC_HISTORY],
  toc_merge: [TOC_GRAPH, TOC_HISTORY],
  toc_choose: [TOC_GRAPH, TOC_HISTORY],
  toc_summarise: [TOC_GRAPH, TOC_HISTORY],
  toc_judge: [TOC_GRAPH, TOC_EVIDENCE, TOC_HISTORY],
  toc_search_again: [TOC_GRAPH, TOC_EVIDENCE, TOC_HISTORY],
  toc_figures: [TOC_GRAPH, TOC_EVIDENCE],
  toc_report: [TOC_GRAPH],
};

const STAGE_BASE: TaskKey[] = [["detail"], ["runs"], ["decisions"]];

/** What any stage whose keys are not listed above may have written: all of the task. */
const UNKNOWN_STAGE: TaskKey[] = [[]];

/** A run that waits, starts, pauses or carries on. */
const RUN_MOVED: TaskKey[] = [["detail"], ["runs"], ["decisions"], ["check-ins"]];

/** A run that ended: its outputs are final, and its plan may be open again. */
const RUN_ENDED: TaskKey[] = [
  ...RUN_MOVED,
  ["plan"],
  ["artefact"],
  ["report"],
  ["baseline"],
  ...OPTIONS,
  ...SOURCES,
  TOC_GRAPH,
  TOC_EVIDENCE,
];

const ENDED = new Set(["succeeded", "degraded", "failed", "aborted", "interrupted"]);

/**
 * The task's read models a stored frame makes stale.
 *
 * Args:
 *   frame: A frame of the task's stream.
 *   fromChild: Whether it is a child walk's (an option search or an
 *     option's assessment), which moves the options and the longlist only.
 *
 * Returns:
 *   The keys to read again; empty when the frame changes nothing read.
 */
export function staleKeysOf(frame: SseFrame | PendingFrame, fromChild: boolean): TaskKey[] {
  switch (frame.type) {
    case "stage.completed":
      if (fromChild) return OPTIONS;
      return [...STAGE_BASE, ...(STAGE_KEYS[frame.stage] ?? UNKNOWN_STAGE)];
    case "run.status":
      if (fromChild) return OPTIONS;
      return ENDED.has(frame.status) ? RUN_ENDED : RUN_MOVED;
    case "run.resumed":
    case "stage.restarted":
      return [["detail"], ["runs"]];
    case "checkin.pending":
    case "checkin.resolved":
      return [["check-ins"], ["decisions"]];
    case "agent_turn.completed":
    case "agent_turn.failed":
      return [["task-agent-turns"]];
    case "option.designed":
    case "option.design_failed":
      return OPTIONS;
    case "toc.review_changed":
      return frame.reviewing ? [TOC_GRAPH] : [TOC_GRAPH, ["toc", "proposals"], TOC_HISTORY];
    case "toc.upload_read":
    case "toc.upload_failed":
      return [TOC_GRAPH, ["toc", "uploads"], ["toc", "upload"]];
    default:
      return [];
  }
}

/** A stable text for a key, to collect keys in a set. */
export function keyId(key: TaskKey): string {
  return JSON.stringify(key);
}
