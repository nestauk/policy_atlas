import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router";

import { useApiClient } from "../../../api/queries";
import { Button } from "../../../ui/brand/Button";
import { cn } from "../../../ui/brand/cn";
import { ListEmpty, ListError } from "../../../ui/brand/list/ListStates";
import { labsKeys, useLabsObjects, useLabsOp, type LabsObject } from "../labsApi";
import { ChatThread, ToolLine } from "./ChatThread";

/** One chat's messages (oldest first) and its newest turn; polls while a turn runs. */
function useChat(taskId: string, chatId: string) {
  const client = useApiClient();
  const list = async (args: Record<string, unknown>): Promise<LabsObject[]> => {
    const { data } = await client.POST("/api/v1/tasks/{task_id}/labs/operations/{name}", {
      params: { path: { task_id: taskId, name: "list_objects" } },
      body: args,
    });
    if (data === undefined) throw new Error("The chat couldn't be loaded.");
    return (data as { objects: LabsObject[] }).objects;
  };
  return useQuery({
    queryKey: [...labsKeys.root(taskId), "chat", chatId],
    queryFn: async () => {
      const [messages, runs] = await Promise.all([
        list({ kind: "message", parent_id: chatId }),
        list({ kind: "run", parent_id: chatId }),
      ]);
      return { messages: [...messages].reverse(), turn: runs[0] as LabsObject | undefined };
    },
    refetchInterval: (query) => (query.state.data?.turn?.status === "running" ? 1500 : false),
  });
}

/** The Policy Agent: chats on this task, each a thread of messages and the agent's tool calls. */
export function AgentPanel() {
  const taskId = useParams().taskId ?? "";
  const [params, setParams] = useSearchParams();
  const chats = useLabsObjects(taskId, "chat");
  const create = useLabsOp(taskId, "agent.chat_create");
  const chatId = params.get("chat") ?? chats.data?.[0]?.id ?? "";
  const open = (id: string) => setParams({ chat: id });

  if (chats.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (chats.isError) return <ListError actionLabel="Try again" onRetry={() => void chats.refetch()}>Chats couldn't be loaded.</ListError>;
  return (
    <div className="flex gap-6 max-md:flex-col">
      <aside aria-label="Chats" className="w-48 shrink-0">
        <Button
          size="sm"
          disabled={create.isPending}
          onClick={() => create.mutate({}, { onSuccess: (data) => open((data as { object: LabsObject }).object.id) })}
        >
          New chat
        </Button>
        <ul className="mt-3 flex flex-col gap-1">
          {chats.data.map((chat) => (
            <li key={chat.id}>
              <button
                type="button"
                aria-current={chat.id === chatId ? "true" : undefined}
                onClick={() => open(chat.id)}
                className={cn("w-full truncate px-2 py-1 text-left text-meta", chat.id === chatId ? "bg-hover-fill font-semibold text-navy" : "text-grey hover:text-navy")}
              >
                {chat.title ?? "New chat"}
              </button>
            </li>
          ))}
        </ul>
      </aside>
      <div className="min-w-0 flex-1">
        {chatId === "" ? <ListEmpty label="Start a chat to ask the Policy Agent." /> : <Thread key={chatId} taskId={taskId} chatId={chatId} />}
      </div>
    </div>
  );
}

function Thread({ taskId, chatId }: { taskId: string; chatId: string }) {
  const chat = useChat(taskId, chatId);
  const proposals = useLabsObjects(taskId, "proposal");
  const send = useLabsOp(taskId, "agent.send");
  const accept = useLabsOp(taskId, "accept_proposal");
  const dismiss = useLabsOp(taskId, "dismiss_proposal");

  if (chat.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (chat.isError) return <ListError actionLabel="Try again" onRetry={() => void chat.refetch()}>The chat couldn't be loaded.</ListError>;
  const byId = new Map((proposals.data ?? []).map((row) => [row.id, row]));
  const busy = accept.isPending || dismiss.isPending;

  return (
    <ChatThread
      chatId={chatId}
      messages={chat.data.messages}
      turn={chat.data.turn}
      sending={send.isPending}
      error={send.error ?? accept.error ?? dismiss.error}
      onSend={(text, clear) => send.mutate({ chat_id: chatId, text }, { onSuccess: clear })}
      renderTool={(payload) => {
        const touched = payload.touched;
        const proposal = touched?.kind === "proposal" ? byId.get(touched.id) : undefined;
        return (
          <ToolLine payload={payload}>
            {touched != null && (
              <>
                {" · "}
                {/* Proposals and the kind's objects live on the Result tab. */}
                <Link to={`/tasks/${taskId}/result`} className="underline">
                  {touched.kind.replaceAll("_", " ")} {touched.id}
                </Link>
              </>
            )}
            {proposal?.status === "pending" && (
              <span className="ml-3 inline-flex gap-2">
                <Button size="sm" disabled={busy} onClick={() => accept.mutate({ id: proposal.id })}>
                  Accept
                </Button>
                <Button size="sm" variant="secondary" disabled={busy} onClick={() => dismiss.mutate({ id: proposal.id })}>
                  Dismiss
                </Button>
              </span>
            )}
            {proposal !== undefined && proposal.status !== "pending" && <span> · {proposal.status}</span>}
          </ToolLine>
        );
      }}
    />
  );
}
