import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient, type Query } from "@tanstack/react-query";

import { queryKeys } from "../api/queries";
import { connectEventStream } from "../api/sse";
import { useAuth } from "../auth";
import { createInitialRunStreamState } from "./types";
import { isOtherRunsStage, reduceRunStreamFrame } from "./reducer";
import { keyId, staleKeysOf, TOC_GRAPH, type TaskKey } from "./staleKeys";
import type { RunStreamState } from "./types";

/**
 * Trailing window for collapsing bursty `stage.completed` / `run.status`
 * invalidations — especially the full-history replay on a cold connect —
 * into one read-model refresh instead of one per frame.
 */
export const RUN_STREAM_INVALIDATE_DEBOUNCE_MS = 300;

/**
 * Trailing window for refreshing the Sources list and the Landscape while
 * the full texts are read: at most one refresh per window, however many
 * `ingest` ticks arrive.
 */
export const INGEST_REFRESH_THROTTLE_MS = 5_000;

/**
 * How long after a connection is accepted its frames count as the backlog
 * when the server sends no end-of-backlog comment (a server from before it).
 */
export const BACKLOG_WAIT_MS = 2_000;

interface RunStreamContextValue {
  taskId: string;
  state: RunStreamState;
}

const RunStreamContext = createContext<RunStreamContextValue | null>(null);

/**
 * Own the task's SSE connection at the task shell so Plan / Results /
 * Sources / History / Share share one replay-then-tail stream instead of
 * each leaf remount reconnecting from `cursor=0` (and storming read-model
 * invalidations mid-replay).
 *
 * Args:
 *   taskId: The open task. Changing it resets the reducer and opens a
 *     fresh connection for the new task.
 *   connect: Whether to open the SSE connection at all. `false` for the
 *     public task view: the events route is not on the public
 *     read surface, so the provider stays mounted (the views' `useRunStream`
 *     calls keep working) but holds the idle initial state and never
 *     issues a request.
 *   children: Shell chrome and the routed task view.
 */
export function RunStreamProvider({
  taskId,
  connect = true,
  children,
}: {
  taskId: string;
  connect?: boolean;
  children: ReactNode;
}) {
  const state = useRunStreamConnection(taskId, connect);
  return (
    <RunStreamContext.Provider value={{ taskId, state }}>
      {children}
    </RunStreamContext.Provider>
  );
}

/**
 * Read the shell-owned run stream for this task.
 *
 * Args:
 *   taskId: Must match the surrounding `RunStreamProvider`.
 *
 * Returns:
 *   The live reducer state for the task's event stream.
 *
 * Raises:
 *   Error when called outside a provider, or for a different task id.
 */
export function useRunStream(taskId: string): RunStreamState {
  const ctx = useContext(RunStreamContext);
  if (ctx === null) {
    throw new Error("useRunStream must be used within a RunStreamProvider");
  }
  if (ctx.taskId !== taskId) {
    throw new Error(
      `useRunStream(${taskId}) does not match RunStreamProvider(${ctx.taskId})`,
    );
  }
  return ctx.state;
}

/**
 * Open one authed SSE connection, fold frames through the pure reducer, and
 * refresh the read models the frames make stale (`staleKeysOf`):
 *
 * - each stored frame names the queries its stage or event changes; a child
 *   walk's (an option search's or an option assessment's) frames change the
 *   options queries and the longlist only. Live frames are folded into one
 *   refresh per `RUN_STREAM_INVALIDATE_DEBOUNCE_MS` window;
 * - the frames of a connection's backlog (its history, before the server's
 *   end-of-backlog comment) do not each refresh: when the backlog is done,
 *   what they touched is read again once, and only where the data on hand
 *   is older than the connection, so opening a task reads each query once;
 * - a `task.updated` frame (a rename) changes the task and the task lists;
 * - an `ingest` tick: the Sources list and the Landscape, at most once per
 *   `INGEST_REFRESH_THROTTLE_MS`. No other tick refreshes anything.
 *
 * A fresh mount always starts from `cursor=0` — the reducer's replay
 * idempotence is what makes that safe.
 */
function useRunStreamConnection(taskId: string, connect: boolean): RunStreamState {
  const auth = useAuth();
  const queryClient = useQueryClient();

  const [state, setState] = useState<RunStreamState>(createInitialRunStreamState);

  // Reset the store when `taskId` changes, following React's documented
  // "adjust state during render" pattern rather than an effect — this runs
  // synchronously during render (before paint) exactly when the state on
  // hand no longer belongs to the current task.
  const [stateTaskId, setStateTaskId] = useState(taskId);
  if (stateTaskId !== taskId) {
    setStateTaskId(taskId);
    setState(createInitialRunStreamState());
  }

  useEffect(() => {
    if (!connect) return undefined;
    // Guards against a frame from THIS effect's connection landing after
    // its cleanup has run but before the closure is torn down — without
    // this, such a frame would fold into the next task's already-reset
    // state (a stale-connection race at the task-switch boundary).
    let closed = false;
    let invalidateTimer: ReturnType<typeof setTimeout> | null = null;
    let ingestTimer: ReturnType<typeof setTimeout> | null = null;
    let backlogTimer: ReturnType<typeof setTimeout> | null = null;
    // This connection's frames folded on their own, so a frame can be told
    // apart as a child walk's (a longlist's option search) as it lands.
    let folded = createInitialRunStreamState();
    // What the frames touched, live (the debounce window) and in the backlog.
    const live = new Map<string, TaskKey>();
    const backlog = new Map<string, TaskKey>();
    let liveListsStale = false;
    let backlogListsStale = false;
    let inBacklog = false;
    // Data read since the first request of this mount already holds the
    // backlog's events; on a reconnect, data read since the reconnect does.
    // shortcut: an event committed between a query's read and the stream's
    // backlog read, within one round trip, waits for the next frame of its stage.
    let connectionStart = Date.now();
    let firstConnection = true;

    const invalidate = (keys: Iterable<TaskKey>, lists: boolean, olderThan?: number) => {
      const predicate =
        olderThan === undefined ? undefined : (query: Query) => query.state.dataUpdatedAt < olderThan;
      for (const key of keys) {
        void queryClient.invalidateQueries({
          queryKey: [...queryKeys.taskRoot(taskId), ...key],
          exact: key.length === 1 && key[0] === TOC_GRAPH[0],
          predicate,
        });
      }
      if (lists) void queryClient.invalidateQueries({ queryKey: ["tasks", "list"], predicate });
    };

    const flushLive = () => {
      invalidateTimer = null;
      invalidate([...live.values()], liveListsStale);
      live.clear();
      liveListsStale = false;
    };

    const endBacklog = () => {
      if (backlogTimer !== null) clearTimeout(backlogTimer);
      backlogTimer = null;
      if (!inBacklog) return;
      inBacklog = false;
      invalidate([...backlog.values()], backlogListsStale, connectionStart);
      backlog.clear();
      backlogListsStale = false;
    };

    const note = (keys: readonly TaskKey[], lists = false) => {
      if (keys.length === 0 && !lists) return;
      const into = inBacklog ? backlog : live;
      for (const key of keys) into.set(keyId(key), key);
      if (inBacklog) {
        backlogListsStale ||= lists;
        return;
      }
      liveListsStale ||= lists;
      if (invalidateTimer !== null) clearTimeout(invalidateTimer);
      invalidateTimer = setTimeout(flushLive, RUN_STREAM_INVALIDATE_DEBOUNCE_MS);
    };

    const flushIngestRefresh = () => {
      ingestTimer = null;
      void queryClient.invalidateQueries({ queryKey: [...queryKeys.taskRoot(taskId), "evidence"] });
      void queryClient.invalidateQueries({ queryKey: [...queryKeys.taskRoot(taskId), "landscape"] });
    };

    // Trailing throttle: the first ingest tick opens a window; later ticks
    // inside it are folded into the one refresh at its end.
    const scheduleIngestRefresh = () => {
      if (ingestTimer === null) ingestTimer = setTimeout(flushIngestRefresh, INGEST_REFRESH_THROTTLE_MS);
    };

    const connection = connectEventStream({
      taskId,
      getAccessToken: (forceRefresh) => auth.getAccessToken(forceRefresh),
      onUnauthenticated: () => auth.onUnauthenticated(),
      // The task is gone or no longer shared: its read answers so, and the
      // page shows what a reload would.
      onAccessEnded: () => {
        if (closed) return;
        void queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
      },
      onReplayDone: () => {
        if (closed) return;
        endBacklog();
        setState((previous) => (previous.backlogDone ? previous : { ...previous, backlogDone: true }));
      },
      onConnected: () => {
        if (closed) return;
        if (!firstConnection) connectionStart = Date.now();
        firstConnection = false;
        inBacklog = true;
        // A server that sends no end-of-backlog comment sends its backlog at once.
        backlogTimer = setTimeout(endBacklog, BACKLOG_WAIT_MS);
        setState((previous) => ({ ...previous, connectionStatus: "connected" }));
      },
      onDisconnected: () => {
        if (closed) return;
        endBacklog();
        setState((previous) => ({ ...previous, connectionStatus: "reconnecting" }));
      },
      onError: () => {
        if (closed) return;
        endBacklog();
        setState((previous) => ({ ...previous, connectionStatus: "reconnecting" }));
      },
      onPendingFrame: (frame) => {
        if (closed) return;
        note(staleKeysOf(frame, false));
      },
      onFrame: (frame) => {
        if (closed) return;
        folded = reduceRunStreamFrame(folded, frame);
        setState((previous) => reduceRunStreamFrame(previous, frame));
        if (frame.type === "stage.completed" || frame.type === "run.status") {
          note(staleKeysOf(frame, isOtherRunsStage(folded, frame.capability_run_id)));
        } else if (frame.type === "task.updated") {
          note([["detail"]], true);
        } else if (frame.type === "tick" && frame.stage === "ingest") {
          scheduleIngestRefresh();
        } else {
          note(staleKeysOf(frame, false));
        }
      },
    });

    return () => {
      closed = true;
      if (invalidateTimer !== null) clearTimeout(invalidateTimer);
      if (ingestTimer !== null) clearTimeout(ingestTimer);
      if (backlogTimer !== null) clearTimeout(backlogTimer);
      connection.close();
    };
  }, [taskId, auth, queryClient, connect]);

  return state;
}
