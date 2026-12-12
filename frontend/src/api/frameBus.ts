import { createContext, useContext } from "react";

import type { SseFrame } from "./sseFrame";

/**
 * Listen to the task stream's new frames (never a replay of one already
 * seen); returns the unsubscribe. `history` is true for a frame of the
 * first connection's backlog: the task's past, from before this page
 * opened. A request waiting for its own result (`watchFrames`) takes it; a
 * listener that reacts to what happens now ignores it.
 */
export type SubscribeFrames = (listener: (frame: SseFrame, history?: boolean) => void) => () => void;

/** The open task's stream, for a request whose result arrives on it. Outside a
 *  task shell no frame arrives, so such a request waits until it gives up. */
export const FrameBusContext = createContext<SubscribeFrames>(() => () => {});

/** The open task's frame subscription. */
export function useTaskFrames(): SubscribeFrames {
  return useContext(FrameBusContext);
}

/** How long a request waits with no frame about its job before it gives up.
 *  The server ends a lost job with a failure frame, so this only fires when
 *  the frames cannot reach the tab. */
export const STREAM_RESULT_GIVE_UP_MS = 3 * 60_000;

let openWatches = 0;

/** Whether a request of this tab still waits for its result on the stream: a reload would lose it. */
export function awaitingStreamResult(): boolean {
  return openWatches > 0;
}

/**
 * Hold the stream's frames from now on, so a frame that lands before the
 * request's answer is read is not missed.
 *
 * Args:
 *   subscribe: The task's frame subscription.
 *
 * Returns:
 *   `next`, which resolves with the first frame `match` accepts (frames held
 *   before it that it does not accept are dropped), or `null` after
 *   `giveUpMs` with none; and `stop`, which ends the hold.
 */
export function watchFrames(subscribe: SubscribeFrames) {
  const held: SseFrame[] = [];
  let wake: (() => void) | null = null;
  const unsubscribe = subscribe((frame) => {
    held.push(frame);
    wake?.();
  });
  openWatches += 1;
  let stopped = false;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    openWatches -= 1;
    unsubscribe();
  };
  const next = <T extends SseFrame>(
    match: (frame: SseFrame) => frame is T,
    giveUpMs = STREAM_RESULT_GIVE_UP_MS,
  ): Promise<T | null> =>
    new Promise((resolve) => {
      const timer = setTimeout(() => {
        wake = null;
        resolve(null);
      }, giveUpMs);
      wake = () => {
        const at = held.findIndex(match);
        const taken = held.splice(0, at === -1 ? held.length : at + 1);
        if (at === -1) return;
        clearTimeout(timer);
        wake = null;
        resolve(taken[at] as T);
      };
      wake();
    });
  return { next, stop };
}

type JobFrame = Extract<SseFrame, { job_id: string | null }>;
type FrameOf<T extends SseFrame["type"]> = Extract<SseFrame, { type: T }>;

/** A request's error, the shape `error.code` callers map: the code, and the
 *  server's message when it sent one (else an empty message, so the surface
 *  says its own sentence: `refusalMessage`). */
function jobError(code: string, message?: string | null): Error {
  return Object.assign(new Error(message ?? ""), { code, status: undefined });
}

/**
 * Wait for the end of a job the server answered 202 with: the frame of type
 * `doneType` or `failedType` that carries `jobId`.
 *
 * Args:
 *   watch: The hold started before the request (`watchFrames`); the caller stops it.
 *   jobId: The job the route answered with.
 *   doneType: The frame that ends the job well.
 *   failedType: The frame that ends it badly.
 *
 * Returns:
 *   The done frame.
 *
 * Raises:
 *   Error: with the failure frame's `code` (and its message), or `code: "lost"`
 *     when no frame of the job came for `STREAM_RESULT_GIVE_UP_MS`.
 */
export async function awaitJob<D extends JobFrame["type"], F extends Extract<JobFrame, { code: string }>["type"]>(
  watch: ReturnType<typeof watchFrames>,
  jobId: string,
  doneType: D,
  failedType: F,
): Promise<FrameOf<D>> {
  const frame = await watch.next(
    (candidate): candidate is JobFrame =>
      (candidate.type === doneType || candidate.type === failedType) && (candidate as JobFrame).job_id === jobId,
  );
  if (frame === null) throw jobError("lost");
  if (frame.type === failedType) {
    const failed = frame as Extract<JobFrame, { code: string; message: string | null }>;
    throw jobError(failed.code, failed.message);
  }
  return frame as FrameOf<D>;
}
