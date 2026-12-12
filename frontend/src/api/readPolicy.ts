import { QueryClient, type Query } from "@tanstack/react-query";

import { apiErrorInfo } from "../lib/errors";

/** A failed read is tried again at most this many times. */
export const MAX_READ_RETRIES = 2;
const RETRY_BASE_MS = 1000;
const RETRY_CAP_MS = 30_000;
/** A timer whose read fails waits at most this long between reads. */
const SLOWEST_INTERVAL_MS = 5 * 60_000;

/**
 * Whether a failed read is tried again: never on a 4xx answer, which says
 * the same thing every time, except 429, which ends; at most twice on a
 * 429, a 5xx or a network failure.
 *
 * Args:
 *   failureCount: The retries made so far.
 *   error: What the read threw.
 *
 * Returns:
 *   Whether to try again.
 */
export function shouldRetryRead(failureCount: number, error: unknown): boolean {
  if (failureCount >= MAX_READ_RETRIES) return false;
  const { status } = apiErrorInfo(error);
  return status === undefined || status === 429 || status >= 500;
}

/**
 * How long to wait before trying a read again: the server's `Retry-After`
 * when it sent one, else a random wait up to a doubling cap, so many tabs
 * that failed together do not come back together.
 *
 * Args:
 *   failureCount: The retries made so far (0 before the first).
 *   error: What the read threw.
 *   random: Injectable for tests.
 *
 * Returns:
 *   The wait in milliseconds.
 */
export function readRetryDelayMs(failureCount: number, error: unknown, random: () => number = Math.random): number {
  const asked = apiErrorInfo(error).retryAfterMs;
  if (asked !== undefined) return asked;
  return Math.round(random() * Math.min(RETRY_CAP_MS, RETRY_BASE_MS * 2 ** (failureCount + 1)));
}

/**
 * A timed read's interval, longer while its last read failed: doubled for
 * each failed attempt of that read, up to five minutes.
 *
 * Args:
 *   intervalMs: The interval while reads succeed.
 *   query: The timed query.
 *
 * Returns:
 *   The interval to wait.
 */
export function slowWhileFailing(intervalMs: number, query: Pick<Query, "state">): number {
  const failures = query.state.fetchFailureCount;
  return failures === 0 ? intervalMs : Math.min(intervalMs * 2 ** failures, SLOWEST_INTERVAL_MS);
}

/**
 * The app's one read policy.
 *
 * - Retries and waits as `shouldRetryRead` and `readRetryDelayMs` say.
 * - A task's data is fed by its event stream, which says what changed, so
 *   it is read again only when the stream (or an action) marks it stale:
 *   never just because the tab got focus or a view mounted. (Data the
 *   stream marked stale while the tab was hidden is read when it shows.)
 * - Task lists are patched by the user stream and read again on mount
 *   after 30 s, since tasks shared by others do not arrive on it.
 * - A task's chats lists are fresh for 30 s (`useConversations`), since no
 *   stream carries their changes.
 * - Other data is fresh for 30 s, then read again on focus or mount.
 * - Nothing is read again on a network reconnect: the streams reconnect
 *   at their place and bring what was missed.
 *
 * Returns:
 *   A new query client.
 */
export function createQueryClient(): QueryClient {
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        retry: shouldRetryRead,
        retryDelay: (failureCount, error) => readRetryDelayMs(failureCount, error),
        staleTime: 30_000,
        refetchOnReconnect: false,
      },
    },
  });
  client.setQueryDefaults(["tasks"], { staleTime: Infinity });
  client.setQueryDefaults(["tasks", "list"], { staleTime: 30_000, refetchOnWindowFocus: false });
  return client;
}
