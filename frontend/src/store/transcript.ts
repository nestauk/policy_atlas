import { useCallback, useEffect, useReducer } from "react";

import { useTaskAgentTurn } from "../api/mutations";
import { useTaskAgentTurns } from "../api/queries";
import { apiErrorInfo, errorCode } from "../lib/errors";
import type { components } from "../api/gen/types";

export type TaskAgentTranscriptTurn = components["schemas"]["TaskAgentTranscriptTurnOut"];

/** A local composer row which exists before the durable transcript query can
 * return the corresponding server row. */
export interface OptimisticTaskAgentTurn {
  clientTurnId: string;
  userMessage: string;
  createdAt: string;
  /** `pending` while the reply arrives; `failed` on a refusal or a failed turn. */
  status: "pending" | "failed";
  /** The reply so far, as the stream last sent it whole. */
  reply?: string;
  /** The step the Task Agent is on ("Drafting the plan"), from the stream. */
  progressLabel?: string;
  errorMessage?: string;
  /** The API's machine-readable conflict code, when the failure carried one. */
  errorCode?: string;
  /** The failure's HTTP status, when it had one (busy and blocked are told apart by it). */
  errorStatus?: number;
}

interface OptimisticTranscriptState {
  turns: OptimisticTaskAgentTurn[];
}

type OptimisticTranscriptAction =
  | { type: "submitted"; turn: OptimisticTaskAgentTurn }
  | { type: "progress"; clientTurnId: string; label: string }
  | { type: "delta"; clientTurnId: string; text: string }
  | { type: "reconciled"; clientTurnId: string }
  | { type: "failed"; clientTurnId: string; errorMessage: string; errorCode?: string; errorStatus?: number }
  | { type: "discarded"; clientTurnId: string };

export const initialOptimisticTranscriptState: OptimisticTranscriptState = { turns: [] };

/**
 * Fold local composer transitions without changing the durable transcript.
 *
 * Args:
 *   state: Current local optimistic rows.
 *   action: Submission, durable reconciliation, or failed-send transition.
 *
 * Returns:
 *   The next local optimistic state. A reconciliation removes its temporary
 *   row because the mutation invalidates the durable transcript query.
 */
export function reduceOptimisticTranscript(
  state: OptimisticTranscriptState,
  action: OptimisticTranscriptAction,
): OptimisticTranscriptState {
  switch (action.type) {
    case "submitted":
      return {
        ...state,
        turns: state.turns.some((turn) => turn.clientTurnId === action.turn.clientTurnId)
          ? state.turns.map((turn) =>
              turn.clientTurnId === action.turn.clientTurnId ? action.turn : turn,
            )
          : [...state.turns, action.turn],
      };
    case "progress":
      return updateTurn(state, action.clientTurnId, (turn) => ({ ...turn, progressLabel: action.label }));
    case "delta":
      // Each frame carries the whole text so far: it replaces the last.
      return updateTurn(state, action.clientTurnId, (turn) => ({ ...turn, reply: action.text }));
    case "reconciled":
    case "discarded":
      return {
        ...state,
        turns: state.turns.filter((turn) => turn.clientTurnId !== action.clientTurnId),
      };
    case "failed":
      return {
        ...state,
        turns: state.turns.map((turn) =>
          turn.clientTurnId === action.clientTurnId
            ? {
                ...turn,
                status: "failed",
                errorMessage: action.errorMessage,
                errorCode: action.errorCode,
                errorStatus: action.errorStatus,
              }
            : turn,
        ),
      };
    default:
      return assertNever(action);
  }
}

function updateTurn(
  state: OptimisticTranscriptState,
  clientTurnId: string,
  update: (turn: OptimisticTaskAgentTurn) => OptimisticTaskAgentTurn,
): OptimisticTranscriptState {
  return {
    ...state,
    turns: state.turns.map((turn) => (turn.clientTurnId === clientTurnId ? update(turn) : turn)),
  };
}

/**
 * Get the retry payload for an incomplete optimistic turn.
 *
 * Args:
 *   state: Current local optimistic rows.
 *   clientTurnId: The caller-minted id of the failed logical turn.
 *
 * Returns:
 *   The original message and the same id, or null when the row is not a
 *   retryable failed turn.
 */
export function retryInputForOptimisticTurn(
  state: OptimisticTranscriptState,
  clientTurnId: string,
): { message: string; clientTurnId: string } | null {
  const turn = state.turns.find((candidate) => candidate.clientTurnId === clientTurnId);
  if (turn === undefined || turn.status !== "failed") return null;
  return { message: turn.userMessage, clientTurnId: turn.clientTurnId };
}

/**
 * Combine the durable transcript page and local composer rows for a view.
 *
 * Args:
 *   durableTurns: Rows returned by the task-agent-turns query.
 *   optimisticTurns: Locally pending or failed turns awaiting reconciliation.
 *
 * Returns:
 *   Durable rows in their server-defined turn order followed by local rows;
 *   pending rows have no durable `turn_index` until the query refetches.
 */
export function transcriptRows(
  durableTurns: TaskAgentTranscriptTurn[],
  optimisticTurns: OptimisticTaskAgentTurn[],
): Array<TaskAgentTranscriptTurn | OptimisticTaskAgentTurn> {
  return [...durableTurns, ...optimisticTurns];
}

/**
 * Query the durable task_agent transcript and expose optimistic composer
 * transitions. The UI owns id minting for a new logical message; retrying
 * always resends the original `client_turn_id`.
 *
 * Args:
 *   taskId: Project whose single task_agent conversation is active.
 *   query: Optional transcript page parameters.
 *
 * Returns:
 *   Query state, merged rows, and submit/retry actions for the composer.
 */
export function useTaskAgentTranscript(
  taskId: string,
  query?: { page?: number; page_size?: number },
) {
  const transcript = useTaskAgentTurns(taskId, query);
  const taskAgentTurn = useTaskAgentTurn(taskId);
  const [optimistic, dispatch] = useReducer(reduceOptimisticTranscript, initialOptimisticTranscriptState);

  const send = useCallback(
    async (input: { message: string; clientTurnId: string }) => {
      dispatch({
        type: "submitted",
        turn: {
          clientTurnId: input.clientTurnId,
          userMessage: input.message,
          createdAt: new Date().toISOString(),
          status: "pending",
        },
      });
      try {
        // The mutation re-reads the transcript before it resolves, so the
        // durable turn replaces the streamed one with no gap between them.
        const result = await taskAgentTurn.mutateAsync({
          ...input,
          onLabel: (label) => dispatch({ type: "progress", clientTurnId: input.clientTurnId, label }),
          onText: (text) => dispatch({ type: "delta", clientTurnId: input.clientTurnId, text }),
        });
        dispatch({ type: "reconciled", clientTurnId: input.clientTurnId });
        return result;
      } catch (error) {
        dispatch({
          type: "failed",
          clientTurnId: input.clientTurnId,
          errorMessage: error instanceof Error ? error.message : "That turn couldn't be processed.",
          errorCode: errorCode(error),
          errorStatus: apiErrorInfo(error).status,
        });
        throw error;
      }
    },
    [taskAgentTurn],
  );

  // A turn given up on that finished after all gives way to its stored row.
  const durable = transcript.data?.data;
  useEffect(() => {
    for (const turn of optimistic.turns) {
      const landed = durable?.find((row) => row.client_turn_id === turn.clientTurnId);
      if (turn.status === "failed" && landed?.status === "completed") {
        dispatch({ type: "reconciled", clientTurnId: turn.clientTurnId });
      }
    }
  }, [durable, optimistic.turns]);

  const retry = useCallback(
    async (clientTurnId: string) => {
      const input = retryInputForOptimisticTurn(optimistic, clientTurnId);
      if (input === null) return null;
      return send(input);
    },
    [optimistic, send],
  );

  const discard = useCallback(
    (clientTurnId: string) => {
      // For a stale_turn conflict the same id can never succeed again —
      // drop the local row and re-read the durable conversation instead.
      dispatch({ type: "discarded", clientTurnId });
      void transcript.refetch();
    },
    [transcript],
  );

  return {
    ...transcript,
    optimisticTurns: optimistic.turns,
    rows: transcriptRows(transcript.data?.data ?? [], optimistic.turns),
    send,
    retry,
    discard,
    /** True while a turn's reply is on its way. */
    isSubmitting: taskAgentTurn.isPending,
  };
}

function assertNever(value: never): never {
  throw new Error(`Unhandled optimistic transcript action: ${JSON.stringify(value)}`);
}
