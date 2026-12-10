/**
 * Stream frames the server is gaining, typed here until the generated contract
 * carries them. When `make openapi-sync` brings a frame into `gen/types.ts`,
 * delete it from this file: the generated type replaces it, and its name and
 * fields must match these exactly.
 */
import type { components } from "./gen/types";

type RunStatus = components["schemas"]["RunStatusFrame"]["status"];
type TaskAgentTurn = components["schemas"]["TaskAgentTranscriptTurnOut"];

interface Stored {
  occurred_at: string;
  sequence: number;
}

/** A run that was stopped (a deploy, a crash) and carries on from a step. */
export interface RunResumedFrame extends Stored {
  type: "run.resumed";
  capability_run_id: string;
  stage: string;
}

/** A step cut by a stop runs again: its partial output goes. */
export interface StageRestartedFrame extends Stored {
  type: "stage.restarted";
  capability_run_id: string;
  stage: string;
}

export interface AgentTurnCompletedFrame extends Stored {
  type: "agent_turn.completed";
  client_turn_id: string;
  turn_index: number;
  turn: TaskAgentTurn;
}

export interface AgentTurnFailedFrame extends Stored {
  type: "agent_turn.failed";
  client_turn_id: string;
  turn_index: number;
  code: string;
}

/** The planner's text as it is written; sent only to the turn's author. */
export interface AgentTurnDeltaFrame {
  type: "agent_turn.delta";
  ephemeral: true;
  client_turn_id: string;
  text: string;
  occurred_at: string;
}

export interface PlanPatchFailedFrame extends Stored {
  type: "plan.patch_failed";
  job_id: string;
  code: string;
}

/** Ids only: the render and its token are read by the caller from the compile route. */
export interface CheckinCompiledFrame extends Stored {
  type: "checkin.compiled";
  check_in_id: string;
  job_id: string;
}

export interface CheckinCompileFailedFrame extends Stored {
  type: "checkin.compile_failed";
  check_in_id: string;
  job_id: string;
  code: string;
}

export interface OptionDesignedFrame extends Stored {
  type: "option.designed";
  option_id: string;
}

export interface OptionDesignFailedFrame extends Stored {
  type: "option.design_failed";
  option_id: string;
  code: string;
}

export interface TocUploadReadFrame extends Stored {
  type: "toc.upload_read";
  upload_id: string;
  answered: boolean;
  counts: Record<string, number>;
}

export interface TocUploadFailedFrame extends Stored {
  type: "toc.upload_failed";
  upload_id: string;
  code: string;
}

export interface TocReviewChangedFrame extends Stored {
  type: "toc.review_changed";
  reviewing: boolean;
}

/** Frames of the task stream that the generated contract does not have yet. */
export type PendingFrame =
  | RunResumedFrame
  | StageRestartedFrame
  | AgentTurnCompletedFrame
  | AgentTurnFailedFrame
  | AgentTurnDeltaFrame
  | PlanPatchFailedFrame
  | CheckinCompiledFrame
  | CheckinCompileFailedFrame
  | OptionDesignedFrame
  | OptionDesignFailedFrame
  | TocUploadReadFrame
  | TocUploadFailedFrame
  | TocReviewChangedFrame;

// Every pending type must have an entry, as in `sseFrame.ts`.
const PENDING_FRAME_TYPE_RECORD: Record<PendingFrame["type"], true> = {
  "run.resumed": true,
  "stage.restarted": true,
  "agent_turn.completed": true,
  "agent_turn.failed": true,
  "agent_turn.delta": true,
  "plan.patch_failed": true,
  "checkin.compiled": true,
  "checkin.compile_failed": true,
  "option.designed": true,
  "option.design_failed": true,
  "toc.upload_read": true,
  "toc.upload_failed": true,
  "toc.review_changed": true,
};

export const PENDING_FRAME_TYPES: ReadonlySet<string> = new Set(Object.keys(PENDING_FRAME_TYPE_RECORD));

/** Whether a frame is one of the types the generated contract does not have yet. */
export function isPendingFrame(frame: { type: string }): frame is PendingFrame {
  return PENDING_FRAME_TYPES.has(frame.type);
}

/**
 * Where a section delta's text sits, when the server says so. Absent on a
 * server that sends `mode` only; then the reducer folds by `mode` as before.
 */
export interface SectionDeltaPosition {
  /** The draft's restart counter: raised each time the section's step runs again. */
  attempt?: number;
  /** The character offset in that attempt's draft where `text` begins. */
  start?: number;
}

/** The one frame of the user stream (`GET /me/events`): a run of one of the user's tasks. */
export interface UserRunStatusFrame {
  type: "run.status";
  task_id: string;
  capability_run_id: string;
  capability: components["schemas"]["TaskOut"]["capability"];
  status: RunStatus;
  occurred_at?: string;
}

/** The SSE comment the server sends once after a connection's backlog. */
export const REPLAY_DONE_COMMENT = "replay.done";
