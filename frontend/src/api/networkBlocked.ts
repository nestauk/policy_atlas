import { useSyncExternalStore } from "react";

/**
 * Whether the firewall is blocking this browser's requests now: set by a
 * 429 that carries none of the API's own codes (a read, an action or a
 * stream), cleared by the next request that succeeds. The connection
 * notice reads it.
 */

/** The API's own 429 codes: a refusal of one request, not a block. */
const API_429_CODES: ReadonlySet<string> = new Set(["chat_capacity", "resend_cooldown", "stream_limit"]);

let blocked = false;
const listeners = new Set<() => void>();

function set(next: boolean): void {
  if (blocked === next) return;
  blocked = next;
  for (const listener of listeners) listener();
}

/**
 * Record what a response says about a block.
 *
 * Args:
 *   status: The response's status.
 *   code: Its error envelope's code, when it had one.
 */
export function noteResponse(status: number, code: string | undefined): void {
  if (status === 429 && (code === undefined || !API_429_CODES.has(code))) set(true);
  else if (status >= 200 && status < 300) set(false);
}

/**
 * Record a 429 answer: its body's error code says whether it is the API's
 * own refusal or the firewall's block. The body is read, so pass a clone
 * when another reader needs it.
 *
 * Args:
 *   response: The 429 answer.
 *
 * Returns:
 *   The body's error code, when it had one.
 */
export async function noteRefusal(response: Response): Promise<string | undefined> {
  const code: unknown = await response
    .json()
    .then((body: { error?: { code?: unknown } } | null) => body?.error?.code)
    .catch(() => undefined);
  const known = typeof code === "string" ? code : undefined;
  noteResponse(429, known);
  return known;
}

/** Whether the firewall blocks this browser now. */
export function useNetworkBlocked(): boolean {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => blocked,
  );
}

/** Test helper: forget a block. */
export function resetNetworkBlocked(): void {
  set(false);
}
