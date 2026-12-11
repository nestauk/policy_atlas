import { useEffect, useRef } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { awaitJob, useTaskFrames, watchFrames } from "../../api/frameBus";
import { raise } from "../../api/mutations";
import { queryKeys, useApiClient } from "../../api/queries";

/** How long the shortlist page waits after the last change before it asks
 *  for a fresh "Not covered" note. */
export const NOTE_REFRESH_PAUSE_MS = 3000;

/** The working line while the note is rewritten. */
export const NOTE_REVIEWING_WORDS = "Reviewing the shortlist for gaps";

/** `POST .../shortlist/note`: answers 202 with a job; the not-covered note
 *  is rewritten when stale, and its job's end arrives on the task stream.
 *  The longlist read then carries the new note. */
export function useRefreshShortlistNote(taskId: string) {
  const client = useApiClient();
  const frames = useTaskFrames();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const watch = watchFrames(frames);
      try {
        const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/shortlist/note", {
          params: { path: { task_id: taskId } },
        });
        if (data === undefined) raise(error, response.status);
        await awaitJob(watch, data.job_id, "shortlist.note_written", "shortlist.note_failed");
      } finally {
        watch.stop();
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: [...queryKeys.taskRoot(taskId), "longlist"] }),
  });
}

/**
 * Keep the shortlist's note current without a call per change:
 * on opening, a stale note is rewritten once; after a change
 * on the page, one timer waits `NOTE_REFRESH_PAUSE_MS` after the last change
 * and rewrites it once if it is still stale. Unmounting cancels the timer.
 * Off on the public link. The longlist never calls it.
 *
 * Args:
 *   refresh: Starts the rewrite (the mutation's `mutate`).
 *   stale: Whether the read says the note is stale.
 *   changes: The shortlist's places as one string; a new value is a change.
 *   enabled: False on the public link.
 */
export function useNoteRefresh(refresh: () => void, stale: boolean, changes: string, enabled: boolean) {
  const latest = useRef({ refresh, stale });
  const opened = useRef(false);
  useEffect(() => {
    latest.current = { refresh, stale };
  });
  useEffect(() => {
    if (!enabled) return;
    if (!opened.current) {
      opened.current = true;
      if (latest.current.stale) latest.current.refresh();
      return;
    }
    const timer = window.setTimeout(() => {
      if (latest.current.stale) latest.current.refresh();
    }, NOTE_REFRESH_PAUSE_MS);
    return () => window.clearTimeout(timer);
  }, [changes, enabled]);
}
