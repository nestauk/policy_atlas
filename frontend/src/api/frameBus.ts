import { createContext, useContext } from "react";

import type { SseFrame } from "./sseFrame";

/** Listen to the task stream's new frames (never a replay of one already seen); returns the unsubscribe. */
export type SubscribeFrames = (listener: (frame: SseFrame) => void) => () => void;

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
  const stop = subscribe((frame) => {
    held.push(frame);
    wake?.();
  });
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
