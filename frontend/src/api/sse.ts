import { retryAfterMs } from "../lib/errors";
import { narrowSseFrame, type SseFrame } from "./sseFrame";
import { noteResponse } from "./networkBlocked";

/** Default API base: same-origin — the events path below already carries
 * the full /api/v1 prefix (matches the REST client convention). */
const DEFAULT_BASE_URL = "";

/** The SSE comment the server sends once after a connection's backlog. */
export const REPLAY_DONE_COMMENT = "replay.done";

/** Minimum reconnect backoff, per web-api.md's fetch-stream reconnect posture. */
const MIN_BACKOFF_MS = 1000;
/** Maximum reconnect backoff. */
const MAX_BACKOFF_MS = 30000;
/** The first reconnect after a drop waits somewhere up to this long, so the
 *  clients of a process that stopped do not all come back in the same second. */
const FIRST_RECONNECT_SPREAD_MS = 5000;
/** A connection that lived this long was healthy: the wait starts again from
 *  the first step. One that closed sooner (a process that accepts and then
 *  stops) keeps growing the wait. */
export const HEALTHY_CONNECTION_MS = 30_000;
/**
 * How long the stream may go without a single byte before the client treats
 * the connection as dead, drops it and reconnects at its cursor.
 * The server sends a keep-alive comment every 15 s and repeats the
 * current tick every 10 s while a model call runs, so 45 s of silence means
 * the connection is gone even if the browser has not noticed.
 */
export const READ_INACTIVITY_MS = 45_000;

/** Display-only frames: never replayed, so they never move the cursor. */
const EPHEMERAL_FRAME_TYPES: ReadonlySet<SseFrame["type"]> = new Set([
  "tick",
  "artefact.section_delta",
  "artefact.section_revising",
  "artefact.section_sources",
  "artefact.section_claim",
  "artefact.section_card",
  "artefact.source_note",
  "search.query",
  "characterise.themes",
  "toc.sketch",
] satisfies SseFrame["type"][]);

interface ConnectEventStreamOptions {
  /** Task whose event stream to open, from its cursor. */
  taskId?: string;
  /** A stream with no cursor to open in place of a task's (`/api/v1/me/events`). */
  path?: string;
  /** API base URL. Defaults to `VITE_API_BASE_URL`, falling back to same-origin. */
  baseUrl?: string;
  /** Starting cursor (last-seen `event_log` sequence). Defaults to 0 (full replay). */
  cursor?: number;
  /** Resolve the current bearer token; `forceRefresh` requests a silent refresh. */
  getAccessToken: (forceRefresh?: boolean) => Promise<string | null>;
  /** Called for every parsed frame, in arrival order. */
  onFrame: (frame: SseFrame) => void;
  /** Called each time the cursor moves, so a caller can reopen at its place. */
  onCursor?: (cursor: number) => void;
  /** Called once per connection when the server says its backlog is sent. */
  onReplayDone?: () => void;
  /** Called when the firewall answers 429: the client is blocked for a while.
   *  The client backs off by `Retry-After` and reconnects by itself. */
  onBlocked?: () => void;
  /** Called when the API refuses the stream because the user holds too many
   *  (429 `stream_limit`). The client tries again after `Retry-After`. */
  onStreamLimit?: () => void;
  /** Called once if a 401 survives a forced-refresh retry — the stream stops. */
  onUnauthenticated?: () => void;
  /** Called once if a connect or reconnect attempt gets a 403 or 404 — e.g.
   *  the task's access was revoked or it no longer exists. The backend
   *  ends an active stream cleanly on revocation, so this fires on the
   *  reconnect that follows rather than mid-stream; like `onUnauthenticated`,
   *  it is terminal — retrying a 403/404 forever would just poll a state
   *  that will never clear itself. */
  onAccessEnded?: () => void;
  /** Called after the server accepts an SSE connection. */
  onConnected?: () => void;
  /** Called when an accepted stream ends and a reconnect is about to start. */
  onDisconnected?: () => void;
  /** Called for connection/stream errors that trigger a backoff-and-retry. */
  onError?: (error: unknown) => void;
  /** External abort signal (in addition to the `close()` returned below). */
  signal?: AbortSignal;
  /** Injectable for tests. Defaults to `globalThis.fetch`. */
  fetchImpl?: typeof fetch;
  /** Injectable for tests. Defaults to a real `setTimeout`-based sleep. */
  sleepImpl?: (ms: number, signal?: AbortSignal) => Promise<void>;
  /** Injectable for tests — overrides the 1s floor. */
  minBackoffMs?: number;
  /** Injectable for tests — overrides the 30s cap. */
  maxBackoffMs?: number;
  /** Injectable for tests — overrides the 45 s read-inactivity watchdog. */
  readInactivityMs?: number;
  /** Injectable for tests. Defaults to `Math.random`. */
  random?: () => number;
  /** Injectable for tests. Defaults to `Date.now`. */
  now?: () => number;
}

/** A connect the server refused with a status that may clear: retried after a wait. */
class StreamRefused extends Error {
  readonly status: number;
  readonly retryAfterMs: number | null;

  constructor(status: number, retryAfterMs: number | null) {
    super(`SSE connect failed with status ${status}`);
    this.status = status;
    this.retryAfterMs = retryAfterMs;
  }
}

interface EventStreamConnection {
  /** Abort the stream and stop reconnecting. */
  close: () => void;
}

/**
 * Open the durable replay-then-tail SSE stream for one task
 * (`GET /api/v1/tasks/{id}/events?cursor=`), authenticating via the
 * bearer header (never a query-string token) and reconnecting on drop with
 * exponential backoff + jitter. On a 401, attempts exactly one silent
 * refresh and retries at the same cursor before surfacing
 * `onUnauthenticated` — cursor semantics mean a reconnect never loses or
 * duplicates events.
 */
export function connectEventStream(options: ConnectEventStreamOptions): EventStreamConnection {
  const {
    taskId,
    path,
    baseUrl = import.meta.env.VITE_API_BASE_URL ?? DEFAULT_BASE_URL,
    cursor: initialCursor = 0,
    getAccessToken,
    onFrame,
    onReplayDone,
    onCursor,
    onBlocked,
    onStreamLimit,
    onUnauthenticated,
    onAccessEnded,
    onError,
    onConnected,
    onDisconnected,
    fetchImpl = fetch,
    sleepImpl = defaultSleep,
    minBackoffMs = MIN_BACKOFF_MS,
    maxBackoffMs = MAX_BACKOFF_MS,
    readInactivityMs = READ_INACTIVITY_MS,
    random = Math.random,
    now = Date.now,
  } = options;

  const controller = new AbortController();
  if (options.signal) {
    if (options.signal.aborted) controller.abort();
    else options.signal.addEventListener("abort", () => controller.abort(), { once: true });
  }

  let cursor = initialCursor;
  /** When the current connection was accepted; `null` between connections. */
  let connectedAt: number | null = null;

  function buildUrl(): string {
    if (path !== undefined) return `${baseUrl}${path}`;
    return `${baseUrl}/api/v1/tasks/${taskId}/events?cursor=${cursor}`;
  }

  async function fetchWithToken(token: string | null, signal: AbortSignal): Promise<Response> {
    const headers: Record<string, string> = { Accept: "text/event-stream" };
    if (token) headers.Authorization = `Bearer ${token}`;
    return fetchImpl(buildUrl(), { headers, signal });
  }

  /** One connect attempt (with the single 401-refresh-retry), consuming the
   *  stream to completion. Returns why the attempt ended. Each attempt has
   *  its own abort controller, chained to the outer one, so a dead
   *  connection can be dropped without closing the whole stream. */
  async function connectOnce(): Promise<"stream-ended" | "unauthenticated" | "access-ended"> {
    const attempt = new AbortController();
    const abortAttempt = () => attempt.abort();
    controller.signal.addEventListener("abort", abortAttempt, { once: true });
    try {
      const token = await getAccessToken();
      let response = await fetchWithToken(token, attempt.signal);

      if (response.status === 401) {
        const refreshed = await getAccessToken(true);
        if (refreshed === null) return "unauthenticated";
        response = await fetchWithToken(refreshed, attempt.signal);
        if (response.status === 401) return "unauthenticated";
      }

      // A revoked or gone task: the backend ends an active stream cleanly
      // on revocation, and any reconnect after that gets a 403/404 — a state
      // no amount of backoff-and-retry will ever clear.
      if (response.status === 403 || response.status === 404) return "access-ended";

      if (!response.ok || !response.body) {
        if (response.status === 429) {
          const code = await response
            .json()
            .then((body: { error?: { code?: unknown } } | null) => body?.error?.code)
            .catch(() => undefined);
          noteResponse(429, typeof code === "string" ? code : undefined);
          if (code === "stream_limit") onStreamLimit?.();
          else onBlocked?.();
        }
        throw new StreamRefused(response.status, retryAfterMs(response.headers.get("Retry-After")));
      }

      connectedAt = now();
      noteResponse(response.status, undefined);
      onConnected?.();
      // The place is kept frame by frame, so a read that throws midway
      // reconnects after the last frame seen, not where this connection began.
      await consumeEventStream(response.body, cursor, onFrame, attempt.signal, readInactivityMs, {
        onCursor: (next) => {
          cursor = next;
          onCursor?.(next);
        },
        onReplayDone,
      });
      return "stream-ended";
    } finally {
      // Tears down this attempt's request, whether it ended cleanly, went
      // silent past the watchdog, or failed.
      controller.signal.removeEventListener("abort", abortAttempt);
      attempt.abort();
    }
  }

  void (async () => {
    let attempt = 0;
    while (!controller.signal.aborted) {
      let waitAtLeast = 0;
      try {
        const outcome = await connectOnce();
        if (outcome === "unauthenticated") {
          onUnauthenticated?.();
          return;
        }
        if (outcome === "access-ended") {
          onAccessEnded?.();
          return;
        }
        if (controller.signal.aborted) return;
        onDisconnected?.();
      } catch (error) {
        if (controller.signal.aborted) return;
        // A refused connect waits at least as long as the server asked. A
        // network failure (also a blocked permission request, which the
        // browser cannot read) backs off like any drop.
        if (error instanceof StreamRefused && error.retryAfterMs !== null) waitAtLeast = error.retryAfterMs;
        onError?.(error);
      }
      if (controller.signal.aborted) return;
      if (connectedAt !== null && now() - connectedAt >= HEALTHY_CONNECTION_MS) attempt = 0;
      connectedAt = null;
      const delay = Math.max(waitAtLeast, nextBackoffDelayMs(attempt++, random, minBackoffMs, maxBackoffMs));
      await sleepImpl(delay, controller.signal);
    }
  })().catch((error: unknown) => {
    if (!controller.signal.aborted) onError?.(error);
  });

  return { close: () => controller.abort() };
}

/**
 * Read one SSE body to completion, parsing `id:`/`event:`/`data:` fields
 * (comment lines and blank heartbeats are ignored) and dispatching one
 * frame per blank-line-terminated event. Tolerant of chunk boundaries that
 * split a line in the middle. Returns the last frame `id:` seen (the new
 * reconnect cursor) — the ephemeral frames (`tick`, the section deltas and
 * revising marks) carry no `id:` and never advance it.
 *
 * Args:
 *   body: The response body to read.
 *   startCursor: The cursor to return if no frame with an `id:` arrives.
 *   onFrame: Called for every parsed frame, in arrival order.
 *   signal: Stops reading when aborted.
 *   readInactivityMs: The watchdog. When set, reading stops
 *     and the function returns the cursor so far if no bytes at all (frames,
 *     ticks or keep-alive comments) arrive for this long. The caller then
 *     reconnects at that cursor as for any ended stream.
 *   hooks: `onCursor` hears each new cursor as it moves, so a caller keeps
 *     its place when a read throws; `onReplayDone` hears the server's
 *     end-of-backlog comment.
 *
 * Returns:
 *   The last frame `id:` seen, or `startCursor`.
 */
export async function consumeEventStream(
  body: ReadableStream<Uint8Array>,
  startCursor: number,
  onFrame: (frame: SseFrame) => void,
  signal?: AbortSignal,
  readInactivityMs?: number,
  hooks: {
    onCursor?: (cursor: number) => void;
    onReplayDone?: () => void;
  } = {},
): Promise<number> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let cursor = startCursor;

  let eventId: string | undefined;
  let dataLines: string[] = [];
  let sawField = false;

  function dispatchPendingEvent() {
    if (!sawField) return;
    const dataText = dataLines.join("\n");
    const pendingId = eventId;
    eventId = undefined;
    dataLines = [];
    sawField = false;

    if (!dataText) return;
    let payload: unknown;
    try {
      payload = JSON.parse(dataText);
    } catch {
      return; // malformed payload — drop rather than crash the stream
    }
    const frame = narrowSseFrame(payload);
    if (frame === null) return;
    // Ephemeral frames carry no `id:`; a stored one moves the cursor.
    if (!EPHEMERAL_FRAME_TYPES.has(frame.type) && pendingId !== undefined) {
      const parsed = Number(pendingId);
      if (Number.isFinite(parsed)) {
        cursor = parsed;
        hooks.onCursor?.(cursor);
      }
    }
    onFrame(frame);
  }

  // Resolves when reading should stop without more bytes: the watchdog ran
  // out (no bytes for `readInactivityMs`) or the caller aborted. A new
  // timer starts for every read, so every chunk resets it.
  let stopTimer: ReturnType<typeof setTimeout> | undefined;
  let removeAbortListener: (() => void) | undefined;
  function stopSignal(): Promise<"stop"> {
    return new Promise((resolve) => {
      const stop = () => resolve("stop");
      if (readInactivityMs !== undefined) stopTimer = setTimeout(stop, readInactivityMs);
      if (signal) {
        signal.addEventListener("abort", stop, { once: true });
        removeAbortListener = () => signal.removeEventListener("abort", stop);
      }
    });
  }
  function clearStopSignal() {
    if (stopTimer !== undefined) clearTimeout(stopTimer);
    stopTimer = undefined;
    removeAbortListener?.();
    removeAbortListener = undefined;
  }

  let stopped = false;
  try {
    while (true) {
      if (signal?.aborted) break;
      const result = await Promise.race([reader.read(), stopSignal()]);
      clearStopSignal();
      if (result === "stop") {
        stopped = true;
        break;
      }
      const { value, done } = result;
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let newlineIndex: number;
      while ((newlineIndex = buffer.indexOf("\n")) >= 0) {
        let line = buffer.slice(0, newlineIndex);
        buffer = buffer.slice(newlineIndex + 1);
        if (line.endsWith("\r")) line = line.slice(0, -1);

        if (line === "") {
          dispatchPendingEvent();
          continue;
        }
        if (line.startsWith(":")) {
          // A comment: the 15 s heartbeat, or the end of the backlog.
          if (line.slice(1).trim() === REPLAY_DONE_COMMENT) hooks.onReplayDone?.();
          continue;
        }

        const colonIndex = line.indexOf(":");
        const field = colonIndex === -1 ? line : line.slice(0, colonIndex);
        let fieldValue = colonIndex === -1 ? "" : line.slice(colonIndex + 1);
        if (fieldValue.startsWith(" ")) fieldValue = fieldValue.slice(1);

        if (field === "id") {
          eventId = fieldValue;
          sawField = true;
        } else if (field === "data") {
          dataLines.push(fieldValue);
          sawField = true;
        } else if (field === "event") {
          sawField = true; // frame type also travels in the JSON `.type`; the
          // `event:` line itself isn't consumed separately.
        }
      }
    }
  } finally {
    clearStopSignal();
    if (stopped) {
      // A read is still pending; cancelling ends it and frees the body.
      // Nothing to do if the stream has already gone away.
      await reader.cancel().catch(() => undefined);
    }
    reader.releaseLock();
  }

  return cursor;
}

/**
 * Exponential backoff with jitter, capped: the window is `[0.5, 1.0) *
 * min(max(base * 2^attempt, 5 s), max)`, and the first (attempt 0) starts at
 * half the base, so many clients dropped at once come back over several
 * seconds. Exported standalone so the cap/growth can be tested without
 * driving the full reconnect loop.
 */
export function nextBackoffDelayMs(
  attempt: number,
  random: () => number = Math.random,
  minMs: number = MIN_BACKOFF_MS,
  maxMs: number = MAX_BACKOFF_MS,
): number {
  const upper = Math.min(Math.max(minMs * 2 ** attempt, FIRST_RECONNECT_SPREAD_MS), maxMs);
  const lower = attempt === 0 ? Math.min(minMs * 0.5, upper) : upper * 0.5;
  return Math.round(lower + random() * (upper - lower));
}

function defaultSleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}
