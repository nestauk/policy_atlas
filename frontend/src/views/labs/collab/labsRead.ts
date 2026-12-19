import { useQuery } from "@tanstack/react-query";

import { useApiClient } from "../../../api/queries";
import { labsKeys } from "../labsApi";

/**
 * Run a `read` Labs operation as a query. Its key sits under the task's Labs root,
 * so every `useLabsOp` mutation refetches it.
 */
export function useLabsRead<T>(taskId: string, name: string, args: Record<string, unknown> = {}) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...labsKeys.root(taskId), "read", name, args],
    queryFn: async () => {
      const { data, error } = await client.POST("/api/v1/tasks/{task_id}/labs/operations/{name}", {
        params: { path: { task_id: taskId, name } },
        body: args,
      });
      if (data === undefined) {
        const body = error as { error?: { message?: string } } | undefined;
        throw new Error(body?.error?.message ?? "Something went wrong");
      }
      return data as T;
    },
  });
}

/** Who acted, in words: a person, or the agent that acted for one. */
export function actorLabel(agent: string | null | undefined): string {
  if (agent === null || agent === undefined || agent === "") return "A person";
  if (agent === "policy_agent") return "Policy Agent";
  if (agent.startsWith("mcp:")) return `${agent.slice(4)} (outside assistant)`;
  return agent;
}
