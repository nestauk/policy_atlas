import { useEffect } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";

import type { components } from "../api/gen/types";
import { queryKeys } from "../api/queries";
import { connectEventStream } from "../api/sse";
import { useAuth } from "../auth";
import { isActiveStatus } from "../ui/brand/taskStatus";
import { keepStreamWhileNeeded, setUserStreamStatus } from "./streamPresence";

type TaskOut = components["schemas"]["TaskOut"];
type UserRunStatusFrame = components["schemas"]["UserRunStatusFrame"];
type RunStatus = UserRunStatusFrame["status"];

/** Collapses the burst of a connect (one frame per active run) into one list read. */
const LIST_REFRESH_DEBOUNCE_MS = 300;

/** A task row with this run's new status, or the row as it is when the run is not on it. */
function patchTask(task: TaskOut, frame: UserRunStatusFrame): TaskOut {
  if (task.task_id !== frame.task_id) return task;
  const { latest_run: latest, active_run: active } = task;
  const next = { ...task };
  if (latest != null && latest.capability_run_id === frame.capability_run_id) {
    next.latest_run = { ...latest, status: frame.status };
  }
  if (active != null && active.capability_run_id === frame.capability_run_id) {
    next.active_run = isActiveStatus(frame.status) ? { ...active, status: frame.status } : null;
  }
  return next;
}

/**
 * Patch a run's status into every cached task list (plain and paged) and
 * the task's own row, in place.
 *
 * Returns:
 *   Whether any cached list holds the task.
 */
export function patchRunStatus(queryClient: QueryClient, frame: UserRunStatusFrame): boolean {
  let found = false;
  const patchRows = (rows: TaskOut[]) =>
    rows.map((task) => {
      if (task.task_id !== frame.task_id) return task;
      found = true;
      return patchTask(task, frame);
    });
  queryClient.setQueriesData<unknown>({ queryKey: ["tasks", "list"] }, (data: unknown) => {
    if (data === undefined || data === null || typeof data !== "object") return data;
    if ("pages" in data && Array.isArray(data.pages)) {
      const paged = data as { pages: { data: TaskOut[] }[] };
      return { ...paged, pages: paged.pages.map((page) => ({ ...page, data: patchRows(page.data) })) };
    }
    if ("data" in data && Array.isArray(data.data)) {
      const page = data as { data: TaskOut[] };
      return { ...page, data: patchRows(page.data) };
    }
    return data;
  });
  queryClient.setQueryData<TaskOut>(queryKeys.task(frame.task_id), (task) =>
    task === undefined ? task : patchTask(task, frame),
  );
  return found;
}

/**
 * Open the user's own stream (`GET /me/events`) while signed in: the status
 * of each run of the user's tasks, on connect and as it changes. It keeps
 * the task lists and the finish alerts current with no timer: each status
 * is patched into the cached lists in place; the lists are read again once
 * when a run starts or ends (a new run's row and stage line are not in the
 * frame), and once for a task no cached list holds. When the server refuses
 * the stream (too many open), the lists fall back to a slow timer
 * (`streamPresence`), and the stream tries again after the server's wait.
 * A tab hidden for a while with none of the user's runs in progress closes
 * it, as a task's stream does, and reopens it when it shows again (the
 * finish alerts' list is read once then: `useTasks`).
 *
 * Args:
 *   enabled: Whether to open it (a signed-in person).
 */
export function useUserStream(enabled: boolean): void {
  const auth = useAuth();
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!enabled) return undefined;
    let closed = false;
    let blocked = false;
    let listTimer: ReturnType<typeof setTimeout> | null = null;
    const statusOf = new Map<string, RunStatus>();
    const listedOnce = new Set<string>();

    const refreshLists = () => {
      if (listTimer !== null) clearTimeout(listTimer);
      listTimer = setTimeout(() => {
        listTimer = null;
        void queryClient.invalidateQueries({ queryKey: ["tasks", "list"] });
      }, LIST_REFRESH_DEBOUNCE_MS);
    };

    const lost = () => {
      if (!closed) setUserStreamStatus(blocked ? "blocked" : "off");
    };

    const open = () => connectEventStream({
      path: "/api/v1/me/events",
      getAccessToken: (forceRefresh) => auth.getAccessToken(forceRefresh),
      onUnauthenticated: () => setUserStreamStatus("off"),
      onBlocked: () => {
        blocked = true;
      },
      onStreamLimit: () => {
        blocked = true;
      },
      onConnected: () => {
        if (closed) return;
        blocked = false;
        setUserStreamStatus("connected");
      },
      onDisconnected: lost,
      onError: lost,
      onFrame: (raw) => {
        if (closed) return;
        const frame = raw as unknown as UserRunStatusFrame;
        if (frame.type !== "run.status" || typeof frame.task_id !== "string") return;
        const before = statusOf.get(frame.capability_run_id);
        statusOf.set(frame.capability_run_id, frame.status);
        const listed = patchRunStatus(queryClient, frame);
        const started = before === undefined && isActiveStatus(frame.status);
        const ended = before !== undefined && isActiveStatus(before) && !isActiveStatus(frame.status);
        const unknown = !listed && !listedOnce.has(frame.task_id);
        if (unknown) listedOnce.add(frame.task_id);
        if (started || ended || unknown) refreshLists();
        if (ended) stream.closeIfIdle();
      },
    });

    const stream = keepStreamWhileNeeded(
      open,
      () => [...statusOf.values()].some(isActiveStatus),
      () => setUserStreamStatus("off"),
    );

    return () => {
      closed = true;
      if (listTimer !== null) clearTimeout(listTimer);
      stream.close();
      setUserStreamStatus("off");
    };
  }, [enabled, auth, queryClient]);
}
