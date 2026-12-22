import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { useApiClient } from "../../api/queries";
import type { components } from "../../api/gen/types";
import type { LabsCapabilityKey } from "../../lib/capabilities";

export type LabsObject = components["schemas"]["LabsObjectOut"];

/** Query keys for Labs, all under the task so a task-wide invalidation reaches them. */
export const labsKeys = {
  root: (taskId: string) => ["tasks", taskId, "labs"] as const,
  objects: (taskId: string, kind?: string) => ["tasks", taskId, "labs", "objects", kind] as const,
  object: (taskId: string, id: string) => ["tasks", taskId, "labs", "object", id] as const,
};

/** Throw the response's error envelope so callers can read `code` and `message`. */
export function raise(error: unknown): never {
  const body = error as { error?: { code?: string; message?: string } } | undefined;
  throw Object.assign(new Error(body?.error?.message ?? "Something went wrong"), {
    code: body?.error?.code ?? "internal",
  });
}

/** While work runs, Labs reads poll at this pace. */
const POLL_MS = 2000;

const anyRunning = (rows: readonly LabsObject[] | undefined) => (rows ?? []).some((row) => row.status === "running");

/**
 * `GET …/labs/objects` — the task's Labs objects, newest first, optionally of
 * one kind. Polls every 2 s while one of them is running.
 */
export function useLabsObjects(taskId: string, kind?: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: labsKeys.objects(taskId, kind),
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/tasks/{task_id}/labs/objects", {
        params: { path: { task_id: taskId }, query: kind === undefined ? {} : { kind } },
      });
      if (data === undefined) raise(error);
      return data;
    },
    refetchInterval: (query) => (anyRunning(query.state.data) ? POLL_MS : false),
  });
}

/** `GET …/labs/objects/{id}` — one object; polls every 2 s while it is a running run. */
export function useLabsObject(taskId: string, id: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: labsKeys.object(taskId, id),
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/tasks/{task_id}/labs/objects/{object_id}", {
        params: { path: { task_id: taskId, object_id: id } },
      });
      if (data === undefined) raise(error);
      return data;
    },
    refetchInterval: (query) => (query.state.data?.status === "running" ? POLL_MS : false),
  });
}

/** `POST …/labs/operations/{name}` — run one operation; every Labs read refetches after. */
export function useLabsOp(taskId: string, name: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (args: Record<string, unknown>) => {
      const { data, error } = await client.POST("/api/v1/tasks/{task_id}/labs/operations/{name}", {
        params: { path: { task_id: taskId, name } },
        body: args,
      });
      if (data === undefined) raise(error);
      return data;
    },
    onSettled: () => {
      // The History tab lists what Labs operations did (a comment, an accepted proposal).
      void queryClient.invalidateQueries({ queryKey: ["tasks", taskId, "decisions"] });
      return queryClient.invalidateQueries({ queryKey: labsKeys.root(taskId) });
    },
  });
}

/**
 * The operation that starts each Labs task kind's work, with its input. Each
 * reads the task's question and its context tasks itself.
 */
export function labsStartOp(kind: LabsCapabilityKey): { name: string; args: Record<string, unknown> } {
  if (kind === "critical_review") return { name: "review.start", args: {} };
  if (kind === "stakeholder_mapping") return { name: "experts.build", args: { lookup: true } };
  return { name: "vfm.draft", args: {} };
}

/**
 * Start a new Labs task's work: its kind's start operation. The New form and
 * a Policy Agent suggestion both start a task this way.
 *
 * Args:
 *   client: The API client.
 *   taskId: The task just created.
 *   kind: Its Labs kind.
 *
 * Returns:
 *   The response, `data` undefined when the start was refused.
 */
export function startLabsWork(client: ReturnType<typeof useApiClient>, taskId: string, kind: LabsCapabilityKey) {
  const op = labsStartOp(kind);
  return client.POST("/api/v1/tasks/{task_id}/labs/operations/{name}", {
    params: { path: { task_id: taskId, name: op.name } },
    body: op.args,
  });
}

/** The task's Progress chat: the updates its runs post as they work. */
export interface LabsProgress {
  /** The Progress chat, once a run has made it. */
  chat: LabsObject | undefined;
  /** The updates, oldest first. */
  updates: LabsObject[];
  /** True while a run of the task's own work (not a chat's turn) is running. */
  running: boolean;
  /** True when the newest run of the task's own work failed. */
  failed: boolean;
  /** The newest update's words since the newest run started, or null. */
  latest: string | null;
  /** The runs of the task's own work (not a chat's turns), newest first. */
  runs: LabsObject[];
}

/**
 * The task's Progress chat and whether its work runs. The updates poll every
 * 2 s while it does. As it stops every Labs read refetches: a run posts its
 * last update, and writes what it made, just before it ends.
 */
export function useLabsProgress(taskId: string): LabsProgress {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const chats = useLabsObjects(taskId, "chat");
  const runs = useLabsObjects(taskId, "run");
  const chat = chats.data?.find((row) => (row.payload as { updates?: boolean }).updates === true);
  const chatIds = new Set((chats.data ?? []).map((row) => row.id));
  const own = (runs.data ?? []).filter((run) => !chatIds.has(run.parent_id ?? ""));
  const running = own.some((run) => run.status === "running");
  const chatId = chat?.id ?? "";
  const updates = useQuery({
    queryKey: [...labsKeys.root(taskId), "progress", chatId],
    queryFn: async () => {
      const { data, error } = await client.POST("/api/v1/tasks/{task_id}/labs/operations/{name}", {
        params: { path: { task_id: taskId, name: "list_objects" } },
        body: { kind: "message", parent_id: chatId },
      });
      if (data === undefined) raise(error);
      return [...(data as { objects: LabsObject[] }).objects].reverse();
    },
    enabled: chatId !== "",
    refetchInterval: running ? POLL_MS : false,
  });
  // A run makes the Progress chat a moment after it starts: look for it until it is there.
  const waiting = running && chat === undefined;
  const refetchChats = chats.refetch;
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => void refetchChats(), POLL_MS);
    return () => clearInterval(timer);
  }, [waiting, refetchChats]);
  const wasRunning = useRef(running);
  useEffect(() => {
    if (wasRunning.current && !running) void queryClient.invalidateQueries({ queryKey: labsKeys.root(taskId) });
    wasRunning.current = running;
  }, [running, queryClient, taskId]);
  const rows = updates.data ?? [];
  // A run just started has said nothing yet: an older run's last words are not its own.
  const since = own[0]?.created_at ?? "";
  const newest = rows.at(-1);
  const text = newest !== undefined && newest.created_at >= since ? (newest.payload as { text?: string }).text : undefined;
  return { chat, updates: rows, running, failed: own[0]?.status === "failed", latest: text ?? null, runs: own };
}
