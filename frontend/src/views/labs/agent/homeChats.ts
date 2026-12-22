import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApiClient, useProject, useTask } from "../../../api/queries";
import { raise, type LabsObject } from "../labsApi";

/** One New-page chat: the chat row, its messages and runs, both oldest first. */
export interface HomeChat {
  chat: LabsObject;
  messages: LabsObject[];
  runs: LabsObject[];
}

/** The chats' query keys. */
export const homeChatKeys = {
  all: ["labs", "chats"] as const,
  one: (chatId: string) => ["labs", "chats", chatId] as const,
};

/** What a chat is called where it is listed, and a chat's name until it has a title. */
export const CHAT_LABEL = "Policy Agent chat";

/**
 * `GET /api/v1/labs/chats` — the person's New-page chats, newest first (at
 * most 50).
 *
 * Args:
 *   enabled: Whether to ask at all (false while Labs is off).
 */
export function useHomeChats(enabled = true) {
  const client = useApiClient();
  return useQuery({
    queryKey: homeChatKeys.all,
    enabled,
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/labs/chats");
      if (data === undefined) raise(error);
      return data;
    },
  });
}

/**
 * `GET /api/v1/labs/chats/{chat_id}` — one chat; polls while the agent's turn
 * runs. The server adds a message as a task of the chat's project starts or
 * finishes when the chat is read, so it is read again whenever the page shows
 * it: on opening, on coming back to the window.
 */
export function useHomeChat(chatId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: homeChatKeys.one(chatId),
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/labs/chats/{chat_id}", {
        params: { path: { chat_id: chatId } },
      });
      if (data === undefined) raise(error);
      return data as unknown as HomeChat;
    },
    enabled: chatId !== "",
    staleTime: 0,
    refetchOnWindowFocus: true,
    refetchInterval: (query) => (query.state.data?.runs.at(-1)?.status === "running" ? 1500 : false),
  });
}

/**
 * `POST /api/v1/labs/chats` (a new chat, `chatId` null) or `…/{chat_id}/messages`
 * (the next message). Either starts the agent's turn; the chat refetches after.
 *
 * Args:
 *   chatId: The chat, or null to start one.
 *   viewingTaskId: The task whose page the chat sits beside, so the agent
 *     knows what "this model" means.
 */
export function useSendHomeChat(chatId: string | null, viewingTaskId?: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (text: string) => {
      const body = viewingTaskId ? { text, viewing_task_id: viewingTaskId } : { text };
      const { data, error } =
        chatId === null
          ? await client.POST("/api/v1/labs/chats", { body })
          : await client.POST("/api/v1/labs/chats/{chat_id}/messages", {
              params: { path: { chat_id: chatId } },
              body,
            });
      if (data === undefined) raise(error);
      return data as unknown as { chat: LabsObject; message: LabsObject; run: LabsObject };
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: homeChatKeys.all }),
  });
}

/** `PATCH /api/v1/labs/chats/{chat_id}` — how the agent's changes land in this chat. */
export function useSetHomeChatEdits(chatId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (edits: "accept" | "auto") => {
      const { data, error } = await client.PATCH("/api/v1/labs/chats/{chat_id}", {
        params: { path: { chat_id: chatId } },
        body: { edits },
      });
      if (data === undefined) raise(error);
      return data;
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: homeChatKeys.one(chatId) }),
  });
}

/**
 * The Policy Agent chat a task belongs to: the chat that made the task's
 * project (a task started from a chat is in that project).
 *
 * Returns:
 *   The chat's id; null when the task has none; undefined while it is read.
 */
export function useTaskHomeChat(taskId: string): string | null | undefined {
  const task = useTask(taskId);
  // ponytail: a task's first project only; a task in several projects rarely has a chat in a later one.
  const projectId = task.data?.project_ids?.[0] ?? "";
  const project = useProject(projectId);
  if (task.data === undefined) return task.isError ? null : undefined;
  if (projectId === "") return null;
  if (project.data === undefined) return project.isError ? null : undefined;
  return project.data.chat_id ?? null;
}
