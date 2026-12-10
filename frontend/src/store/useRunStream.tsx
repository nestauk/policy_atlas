import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient, type Query } from "@tanstack/react-query";

import { FrameBusContext, type SubscribeFrames } from "../api/frameBus";
import { queryKeys } from "../api/queries";
import { connectEventStream } from "../api/sse";
import { useAuth } from "../auth";
import { createInitialRunStreamState } from "./types";
import { isOtherRunsStage, reduceRunStreamFrame } from "./reducer";
import { keyId, staleKeysOf, TOC_GRAPH, type TaskKey } from "./staleKeys";
import { setTaskStreamConnected } from "./streamPresence";
import type { RunStreamState } from "./types";

/**
 * Trailing window for collapsing bursty `stage.completed` / `run.status`
 * invalidations — especially the full-history replay on a cold connect —
 * into one read-model refresh instead of one per frame.
 */
export const RUN_STREAM_INVALIDATE_DEBOUNCE_MS = 300;

/**
 * Trailing window for refreshing what a stage writes as it goes (the
 * Sources list and the Landscape while sources are found, screened and
 * read; the theory's evidence while its links are judged): at most one
 * refresh per window, however many of the stage's ticks arrive.
 */
export const INGEST_REFRESH_THROTTLE_MS = 5_000;

/** The stages whose rows land on the Sources tab as they run, and the
 *  theory of change stages that judge links one at a time. */
const TICK_REFRESH: Record<string, TaskKey[]> = {
  ...Object.fromEntries(
    ["acquire", "screen", "classify", "appraise", "ingest", "characterise", "extract", "group"].map((stage) => [
      stage,
      [["evidence"], ["landscape"], ["funnel"]],
    ]),
  ),
  toc_judge: [["toc", "evidence"]],
  toc_search_again: [["toc", "evidence"]],
};

/**
 * How long after a connection is accepted its frames count as the backlog
 * when the server sends no end-of-backlog comment (a server from before it).
 */
export const BACKLOG_WAIT_MS = 2_000;

/** A stream closes after its tab was hidden this long with no run in progress. */
export const HIDDEN_STREAM_CLOSE_MS = 5 * 60_000;

/** Whether the task's tracked run waits, runs or waits on a person. */
function runInProgress(state: RunStreamState): boolean {
  const status = state.run?.status;
  return status !== undefined && !RUN_ENDED_STATUSES.has(status);
}

const RUN_ENDED_STATUSES: ReadonlySet<string> = new Set(["succeeded", "degraded", "failed", "aborted", "interrupted"]);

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
  const [listeners] = useState(() => new Set<Parameters<SubscribeFrames>[0]>());
  const [subscribe] = useState(() => {
    const add: SubscribeFrames = (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    };
    return add;
  });
  const state = useRunStreamConnection(taskId, connect, listeners);
  return (
    <RunStreamContext.Provider value={{ taskId, state }}>
      <FrameBusContext.Provider value={subscribe}>{children}</FrameBusContext.Provider>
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
 * - a tick of a stage that writes as it goes (`TICK_REFRESH`): what it
 *   writes, at most once per `INGEST_REFRESH_THROTTLE_MS`. No other tick
 *   refreshes anything.
 *
 * In a hidden tab the stale data is only marked, and read when the tab
 * shows again. The connection's state is published (`streamPresence`), so
 * the views' timers run only while it is not connected.
 *
 * A fresh mount always starts from `cursor=0` — the reducer's replay
 * idempotence is what makes that safe.
 */
function useRunStreamConnection(
  taskId: string,
  connect: boolean,
  listeners: ReadonlySet<Parameters<SubscribeFrames>[0]>,
): RunStreamState {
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
      // A hidden tab reads nothing: the marked data is read when it shows.
      const refetchType = document.visibilityState === "hidden" ? "none" : "active";
      for (const key of keys) {
        void queryClient.invalidateQueries({
          queryKey: [...queryKeys.taskRoot(taskId), ...key],
          exact: key.length === 1 && key[0] === TOC_GRAPH[0],
          predicate,
          refetchType,
        });
      }
      if (lists) void queryClient.invalidateQueries({ queryKey: ["tasks", "list"], predicate, refetchType });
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

    const ticked = new Map<string, TaskKey>();
    const flushTickRefresh = () => {
      ingestTimer = null;
      invalidate([...ticked.values()], false);
      ticked.clear();
    };

    // Trailing throttle: the first tick opens a window; later ticks inside
    // it are folded into the one refresh at its end.
    const scheduleTickRefresh = (keys: readonly TaskKey[]) => {
      for (const key of keys) ticked.set(keyId(key), key);
      if (ingestTimer === null) ingestTimer = setTimeout(flushTickRefresh, INGEST_REFRESH_THROTTLE_MS);
    };

    // The place in the task's history, kept so a stream closed while the tab
    // was hidden reopens where it stopped.
    let cursor = 0;
    // Over the user's stream limit the tab reads on its timers and says
    // nothing: the stream is not reconnecting, it waits its turn.
    let limited = false;
    const open = () => connectEventStream({
      taskId,
      cursor,
      onCursor: (next) => {
        cursor = next;
      },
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
      onStreamLimit: () => {
        limited = true;
      },
      onConnected: () => {
        if (closed) return;
        limited = false;
        if (!firstConnection) connectionStart = Date.now();
        firstConnection = false;
        inBacklog = true;
        // A server that sends no end-of-backlog comment sends its backlog at once.
        backlogTimer = setTimeout(endBacklog, BACKLOG_WAIT_MS);
        setTaskStreamConnected(taskId, true);
        setState((previous) => ({ ...previous, connectionStatus: "connected" }));
      },
      onDisconnected: () => {
        if (closed) return;
        endBacklog();
        setTaskStreamConnected(taskId, false);
        setState((previous) => ({ ...previous, connectionStatus: "reconnecting" }));
      },
      onError: () => {
        if (closed) return;
        endBacklog();
        setTaskStreamConnected(taskId, false);
        setState((previous) => ({ ...previous, connectionStatus: limited ? "connecting" : "reconnecting" }));
      },
      onFrame: (frame) => {
        if (closed) return;
        // A stored frame this connection already folded is a replay: the
        // requests waiting on the stream have had it.
        const replayed =
          "sequence" in frame &&
          (frame.sequence < folded.lastSequence ||
            (frame.sequence === folded.lastSequence && folded.appliedTypesAtLastSequence.includes(frame.type)));
        folded = reduceRunStreamFrame(folded, frame);
        setState((previous) => reduceRunStreamFrame(previous, frame));
        if (!replayed) for (const listener of listeners) listener(frame);
        if (frame.type === "stage.completed" || frame.type === "run.status") {
          note(staleKeysOf(frame, isOtherRunsStage(folded, frame.capability_run_id)));
          if (frame.type === "run.status") closeIfIdle();
        } else if (frame.type === "task.updated") {
          note([["detail"]], true);
        } else if (frame.type === "tick") {
          const keys = frame.stage === null ? undefined : TICK_REFRESH[frame.stage];
          if (keys !== undefined) scheduleTickRefresh(keys);
        } else {
          note(staleKeysOf(frame, false));
        }
      },
    });

    let connection: { close: () => void } | null = open();

    // A tab hidden for a while with no run in progress needs no stream: it
    // closes, and reopens at its place when the tab shows again.
    let hiddenSince: number | null = document.visibilityState === "hidden" ? Date.now() : null;
    let idleTimer: ReturnType<typeof setTimeout> | null = null;
    const closeIfIdle = () => {
      if (connection === null || hiddenSince === null) return;
      if (Date.now() - hiddenSince < HIDDEN_STREAM_CLOSE_MS || runInProgress(folded)) return;
      connection.close();
      connection = null;
      endBacklog();
      setTaskStreamConnected(taskId, false);
      setState((previous) => ({ ...previous, connectionStatus: "connecting" }));
    };
    const onVisibility = () => {
      if (idleTimer !== null) clearTimeout(idleTimer);
      idleTimer = null;
      if (document.visibilityState === "hidden") {
        hiddenSince = Date.now();
        idleTimer = setTimeout(closeIfIdle, HIDDEN_STREAM_CLOSE_MS);
        return;
      }
      hiddenSince = null;
      connection ??= open();
    };
    document.addEventListener("visibilitychange", onVisibility);
    if (hiddenSince !== null) idleTimer = setTimeout(closeIfIdle, HIDDEN_STREAM_CLOSE_MS);

    return () => {
      closed = true;
      document.removeEventListener("visibilitychange", onVisibility);
      if (idleTimer !== null) clearTimeout(idleTimer);
      if (invalidateTimer !== null) clearTimeout(invalidateTimer);
      if (ingestTimer !== null) clearTimeout(ingestTimer);
      if (backlogTimer !== null) clearTimeout(backlogTimer);
      setTaskStreamConnected(taskId, false);
      connection?.close();
    };
  }, [taskId, auth, queryClient, connect, listeners]);

  return state;
}
