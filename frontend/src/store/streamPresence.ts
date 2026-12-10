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
