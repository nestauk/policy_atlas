/**
 * A page event for product analytics (in-app feedback).
 *
 * `TrackEvent` sends one PostHog event when a page opens, and adds nothing to
 * the page. With PostHog off, `track` does nothing (`lib/analytics.ts`).
 */
import { useEffect } from "react";

import { track } from "../../lib/analytics";

/**
 * Send one page event when the page opens, once for each task.
 *
 * Args:
 *   event: The event name, in the API's style: `object_verb`, past tense.
 *   taskId: The task that the page shows.
 */
export function TrackEvent({ event, taskId }: { event: string; taskId: string }) {
  useEffect(() => {
    track(event, { task_id: taskId });
  }, [event, taskId]);
  return null;
}
