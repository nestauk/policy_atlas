/**
 * In-app feedback: the API hooks.
 *
 * In a file of its own, not in `queries.ts` and `mutations.ts`, so that each
 * feedback element stays one small unit behind its feature flag.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";

import { useTaskFrames, watchFrames } from "./frameBus";
import type { components, paths } from "./gen/types";
import { useApiClient } from "./queries";
import type { SseFrame } from "./sseFrame";

export type FeedbackRecord = components["schemas"]["FeedbackOut"];
export type FeedbackKind = FeedbackRecord["kind"];
/** The body of a submit: one of the per-kind models, selected by `kind`. */
export type FeedbackBody =
  paths["/api/v1/feedback"]["post"]["requestBody"]["content"]["application/json"];

export type UserProfile = components["schemas"]["UserProfileOut"];
export type UserProfileAnswers = components["schemas"]["UserProfileIn"];

const PROFILE_KEY = ["me", "profile"] as const;

/**
 * Throw an API error body as an `Error`, so a caller can show one message.
 *
 * Args:
 *   error: The error envelope from the API client.
 */
function raise(error: unknown): never {
  const body = error as { error?: { message?: string } } | undefined;
  throw new Error(body?.error?.message ?? "Something went wrong");
}

/**
 * `GET /api/v1/me/profile`: the caller's onboarding profile.
 *
 * Args:
 *   enabled: False when the onboarding element is off, so no request is made.
 *
 * Returns:
 *   The query. Its data has `completed_at: null` until the form is completed.
 */
export function useProfile(enabled = true) {
  const client = useApiClient();
  return useQuery({
    queryKey: PROFILE_KEY,
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/me/profile");
      if (error) raise(error);
      return data;
    },
    enabled,
    // Changes only when this user saves or skips, and both write the cache.
    staleTime: Infinity,
  });
}

/** `PUT /api/v1/me/profile`: complete the profile, or edit a completed one. */
export function useSaveProfile() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (answers: UserProfileAnswers) => {
      const { data, error } = await client.PUT("/api/v1/me/profile", { body: answers });
      if (error) raise(error);
      return data;
    },
    onSuccess: (profile) => queryClient.setQueryData(PROFILE_KEY, profile),
  });
}

/** `POST /api/v1/me/profile/skip`: record the one "Skip for now". */
export function useSkipProfile() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { data, error } = await client.POST("/api/v1/me/profile/skip");
      if (error) raise(error);
      return data;
    },
    onSuccess: (profile) => queryClient.setQueryData(PROFILE_KEY, profile),
  });
}

const feedbackKey = (taskId: string, kind: FeedbackKind) => ["feedback", taskId, kind] as const;

/**
 * `GET /api/v1/feedback`: the caller's active records of one kind on a task.
 * A flag shows again after a reload because of this read.
 *
 * Args:
 *   taskId: The task.
 *   kind: The feedback kind.
 *   enabled: False when the kind's element is off, so no request is made.
 *
 * Returns:
 *   The query. Its data is the list of records that are not retracted.
 */
export function useFeedback(taskId: string, kind: FeedbackKind, enabled = true) {
  const client = useApiClient();
  return useQuery({
    queryKey: feedbackKey(taskId, kind),
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/feedback", {
        params: { query: { task_id: taskId, kind } },
      });
      if (error) raise(error);
      return data.data;
    },
    enabled: enabled && taskId !== "",
  });
}

type MissingPaperBody = Extract<FeedbackBody, { kind: "missing_paper" }>;
type PaperFrame = Extract<SseFrame, { type: "feedback.paper_resolved" | "feedback.paper_failed" }>;

/**
 * `POST /api/v1/feedback` for a missing paper, then the answer of its lookup.
 *
 * The route answers at once with the pending record and the lookup's job.
 * The lookup's end arrives on the task's stream (`feedback.paper_resolved`
 * or `feedback.paper_failed`); the answer is then read from
 * `GET /api/v1/feedback/{id}`, because it is for the reporter alone.
 *
 * Args:
 *   taskId: The task, whose stream carries the lookup's end.
 *
 * Returns:
 *   The mutation, with `stored`: the pending record as soon as the route
 *   answers. The mutation's data is the record with its answer. It fails when
 *   the lookup failed, or when no word of it came for
 *   `STREAM_RESULT_GIVE_UP_MS`; the report is saved either way.
 */
export function useReportMissingPaper(taskId: string) {
  const client = useApiClient();
  const frames = useTaskFrames();
  const queryClient = useQueryClient();
  const [stored, setStored] = useState<FeedbackRecord>();
  const mutation = useMutation({
    mutationFn: async (body: MissingPaperBody): Promise<FeedbackRecord> => {
      const watch = watchFrames(frames);
      try {
        const { data, error } = await client.POST("/api/v1/feedback", { body });
        if (error) raise(error);
        setStored(data);
        const jobId = data.job_id;
        // A repeat of a report that already has its answer starts no lookup.
        if (jobId == null) return data;
        const outcome = await watch.next(
          (frame): frame is PaperFrame =>
            (frame.type === "feedback.paper_resolved" || frame.type === "feedback.paper_failed") &&
            frame.job_id === jobId,
        );
        if (outcome === null) raise({ error: { message: "lost" } });
        if (outcome.type === "feedback.paper_failed") raise({ error: { message: outcome.message ?? outcome.code } });
        const read = await client.GET("/api/v1/feedback/{feedback_event_id}", {
          params: { path: { feedback_event_id: data.feedback_event_id } },
        });
        if (read.error) raise(read.error);
        return read.data;
      } finally {
        watch.stop();
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: feedbackKey(taskId, "missing_paper") }),
  });
  const { reset } = mutation;
  return {
    ...mutation,
    stored,
    reset: useCallback(() => {
      setStored(undefined);
      reset();
    }, [reset]),
  };
}

/**
 * `POST /api/v1/feedback`: store one feedback record.
 *
 * Args:
 *   taskId: The task whose list of records to refresh, when there is one.
 */
export function useSubmitFeedback(taskId?: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: FeedbackBody) => {
      const { data, error } = await client.POST("/api/v1/feedback", { body });
      if (error) raise(error);
      return data;
    },
    onSuccess: (record) =>
      taskId === undefined
        ? undefined
        : queryClient.invalidateQueries({ queryKey: feedbackKey(taskId, record.kind) }),
  });
}

/**
 * `DELETE /api/v1/feedback/{id}`: retract one record. The row is kept.
 *
 * Args:
 *   taskId: The task whose list of records to refresh.
 *   kind: The kind of the record.
 */
export function useRetractFeedback(taskId: string, kind: FeedbackKind) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (feedbackEventId: string) => {
      const { error } = await client.DELETE("/api/v1/feedback/{feedback_event_id}", {
        params: { path: { feedback_event_id: feedbackEventId } },
      });
      if (error) raise(error);
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: feedbackKey(taskId, kind) }),
  });
}

/** One follow-up question that is due for the caller. */
export type FollowUp = components["schemas"]["FollowUpOut"];

/**
 * `GET /api/v1/feedback/follow-ups`: the follow-up question ("Did you use
 * this in your work?") of one task, for its output page. It is returned while
 * it is due, answered or not.
 *
 * Args:
 *   taskId: The task.
 *
 * Returns:
 *   The query. Its data is the due follow-up as a list of one row, or empty.
 */
export function useFollowUps(taskId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: ["follow-ups", taskId] as const,
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/feedback/follow-ups", {
        params: { query: { task_id: taskId } },
      });
      if (error) raise(error);
      return data.data;
    },
  });
}

/**
 * `POST /api/v1/feedback/follow-ups/shown`: store that a task's follow-up
 * question was shown. The API keeps the first show. A failure is not shown to
 * the user: the answer stores its own show.
 */
export function useMarkFollowUpsShown() {
  const client = useApiClient();
  return useMutation({
    mutationFn: async (taskId: string) => {
      const { error } = await client.POST("/api/v1/feedback/follow-ups/shown", {
        body: { task_id: taskId },
      });
      if (error) raise(error);
    },
  });
}
