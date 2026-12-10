/**
 * Stream frames the server is gaining, typed here until the generated contract
 * carries them. When `make openapi-sync` brings a frame into `gen/types.ts`,
 * delete it from this file: the generated type replaces it, and its name and
 * fields must match these exactly.
 */
import type { components } from "./gen/types";

type RunStatus = components["schemas"]["RunStatusFrame"]["status"];

interface Stored {
  occurred_at: string;
  sequence: number;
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

/** Frames of the task stream that the generated contract does not have yet. */
export type PendingFrame =
  | OptionDesignedFrame
  | OptionDesignFailedFrame
  | TocUploadReadFrame
  | TocUploadFailedFrame;

// Every pending type must have an entry, as in `sseFrame.ts`.
const PENDING_FRAME_TYPE_RECORD: Record<PendingFrame["type"], true> = {
  "option.designed": true,
  "option.design_failed": true,
  "toc.upload_read": true,
  "toc.upload_failed": true,
};

export const PENDING_FRAME_TYPES: ReadonlySet<string> = new Set(Object.keys(PENDING_FRAME_TYPE_RECORD));

/** Whether a frame is one of the types the generated contract does not have yet. */
export function isPendingFrame(frame: { type: string }): frame is PendingFrame {
  return PENDING_FRAME_TYPES.has(frame.type);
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
