import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApiClient } from "../../../api/queries";
import { raise, type LabsObject } from "../labsApi";

/** One New-page chat: the chat row, its messages and runs, both oldest first. */
export interface HomeChat {
  chat: LabsObject;
  messages: LabsObject[];
  runs: LabsObject[];
}

const homeChatKeys = {
  all: ["labs", "chats"] as const,
  one: (chatId: string) => ["labs", "chats", chatId] as const,
};

/** `GET /api/v1/labs/chats` — the person's New-page chats, newest first. */
export function useHomeChats() {
  const client = useApiClient();
  return useQuery({
    queryKey: homeChatKeys.all,
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/labs/chats");
      if (data === undefined) raise(error);
      return data;
    },
  });
}

/** `GET /api/v1/labs/chats/{chat_id}` — one chat; polls while the agent's turn runs. */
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
    refetchInterval: (query) => (query.state.data?.runs.at(-1)?.status === "running" ? 1500 : false),
  });
}

/**
 * `POST /api/v1/labs/chats` (a new chat, `chatId` null) or `…/{chat_id}/messages`
 * (the next message). Either starts the agent's turn; the chat refetches after.
 */
export function useSendHomeChat(chatId: string | null) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (text: string) => {
      const { data, error } =
        chatId === null
          ? await client.POST("/api/v1/labs/chats", { body: { text } })
          : await client.POST("/api/v1/labs/chats/{chat_id}/messages", {
              params: { path: { chat_id: chatId } },
              body: { text },
            });
      if (data === undefined) raise(error);
      return data as unknown as { chat: LabsObject; message: LabsObject; run: LabsObject };
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: homeChatKeys.all }),
  });
}
