import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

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

/** `GET …/labs/objects` — the task's Labs objects, newest first, optionally of one kind. */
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
    refetchInterval: (query) => (query.state.data?.status === "running" ? 2000 : false),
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
    onSettled: () => queryClient.invalidateQueries({ queryKey: labsKeys.root(taskId) }),
  });
}

/** The operation that starts each Labs task kind's work, with its input. */
export function labsStartOp(kind: LabsCapabilityKey, question: string): { name: string; args: Record<string, unknown> } {
  if (kind === "critical_review") return { name: "review.start", args: { text: question } };
  if (kind === "stakeholder_mapping") return { name: "experts.build", args: { enrich: false } };
  return { name: "vfm.draft_from_toc", args: {} };
}
