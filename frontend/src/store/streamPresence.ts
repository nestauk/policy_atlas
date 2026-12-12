import { useSyncExternalStore } from "react";

/**
 * Which event streams are open now: each open task's stream and the user's
 * own. A timed read asks here, so it runs only while the stream that would
 * tell it about changes is not connected. Kept apart from the providers so
 * the read hooks can ask without importing them.
 */

/** The user stream's state: `blocked` when the server refused it (too many open streams). */
export type UserStreamStatus = "off" | "connected" | "blocked";

const connectedTasks = new Set<string>();
let userStream: UserStreamStatus = "off";
const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function notify() {
  for (const listener of listeners) listener();
}

/** Record whether a task's stream is connected. */
export function setTaskStreamConnected(taskId: string, connected: boolean): void {
  if (connectedTasks.has(taskId) === connected) return;
  if (connected) connectedTasks.add(taskId);
  else connectedTasks.delete(taskId);
  notify();
}

/** Record the user stream's state. */
export function setUserStreamStatus(status: UserStreamStatus): void {
  if (userStream === status) return;
  userStream = status;
  notify();
}

/** Whether the task's own stream is connected now. */
export function useTaskStreamConnected(taskId: string): boolean {
  return useSyncExternalStore(subscribe, () => connectedTasks.has(taskId));
}

/** The user stream's state now. */
export function useUserStreamStatus(): UserStreamStatus {
  return useSyncExternalStore(subscribe, () => userStream);
}

/** A stream closes after its tab was hidden this long with no run in progress. */
export const HIDDEN_STREAM_CLOSE_MS = 5 * 60_000;

/**
 * Keep a stream open while its tab needs it: a tab hidden for
 * `HIDDEN_STREAM_CLOSE_MS` with no run in progress closes it, and it
 * reopens when the tab shows again. The task streams and the user stream
 * share this rule.
 *
 * Args:
 *   open: Opens the stream; called now and on each reopen.
 *   busy: Whether a run is in progress, so the stream must stay.
 *   onClosed: Called when the hidden tab closes the stream.
 *
 * Returns:
 *   `closeIfIdle`, to call when a run may have ended; and `close`, which
 *   ends the stream and the rule (on unmount).
 */
export function keepStreamWhileNeeded(
  open: () => { close: () => void },
  busy: () => boolean,
  onClosed: () => void,
): { closeIfIdle: () => void; close: () => void } {
  let connection: { close: () => void } | null = open();
  let hiddenSince: number | null = document.visibilityState === "hidden" ? Date.now() : null;
  let idleTimer: ReturnType<typeof setTimeout> | null = null;
  const closeIfIdle = () => {
    if (connection === null || hiddenSince === null) return;
    if (Date.now() - hiddenSince < HIDDEN_STREAM_CLOSE_MS || busy()) return;
    connection.close();
    connection = null;
    onClosed();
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
  return {
    closeIfIdle,
    close: () => {
      document.removeEventListener("visibilitychange", onVisibility);
      if (idleTimer !== null) clearTimeout(idleTimer);
      connection?.close();
      connection = null;
    },
  };
}
