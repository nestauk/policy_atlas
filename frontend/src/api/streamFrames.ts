/**
 * Stream frames the server is gaining, typed here until the generated contract
 * carries them. When `make openapi-sync` brings a frame into `gen/types.ts`,
 * delete it from this file: the generated type replaces it, and its name and
 * fields must match these exactly.
 */
import type { components } from "./gen/types";

type RunStatus = components["schemas"]["RunStatusFrame"]["status"];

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
