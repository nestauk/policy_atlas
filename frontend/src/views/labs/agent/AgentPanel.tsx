import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { useApiClient } from "../../../api/queries";
import { Button } from "../../../ui/brand/Button";
import { cn } from "../../../ui/brand/cn";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../../ui/brand/list/ListStates";
import { labsKeys, useLabsObjects, useLabsOp, type LabsObject } from "../labsApi";

type Payload = {
  role?: "user" | "assistant" | "tool";
  text?: string;
  operation?: string;
  touched?: { id: string; kind: string } | null;
};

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

function objectLink(taskId: string, kind: string): string {
  return `/tasks/${taskId}/labs/${kind === "proposal" ? "proposals" : "objects"}`;
}

function Thread({ taskId, chatId }: { taskId: string; chatId: string }) {
  const chat = useChat(taskId, chatId);
  const proposals = useLabsObjects(taskId, "proposal");
  const send = useLabsOp(taskId, "agent.send");
  const accept = useLabsOp(taskId, "accept_proposal");
  const dismiss = useLabsOp(taskId, "dismiss_proposal");
  const [text, setText] = useState("");

  if (chat.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (chat.isError) return <ListError actionLabel="Try again" onRetry={() => void chat.refetch()}>The chat couldn't be loaded.</ListError>;
  const { messages, turn } = chat.data;
  const running = turn?.status === "running" || send.isPending;
  const byId = new Map((proposals.data ?? []).map((row) => [row.id, row]));
  const failed = send.error ?? accept.error ?? dismiss.error;
  const submit = () => {
    if (text.trim() === "" || running) return;
    send.mutate({ chat_id: chatId, text }, { onSuccess: () => setText("") });
  };

  return (
    <>
      <ol aria-label="Messages" className={cn(LIST_FRAME_CLASS, "flex flex-col")}>
        {messages.length === 0 && <li className="px-3 py-2 text-meta text-grey">No messages yet.</li>}
        {messages.map((row) => {
          const payload = row.payload as Payload;
          if (payload.role === "tool") {
            const touched = payload.touched;
            const proposal = touched?.kind === "proposal" ? byId.get(touched.id) : undefined;
            return (
              <li key={row.id} className="border-b border-line px-3 py-1.5 text-meta text-grey last:border-b-0">
                Used <code>{payload.operation}</code>
                {touched != null && (
                  <>
                    {" · "}
                    <Link to={objectLink(taskId, touched.kind)} className="underline">
                      {touched.kind.replaceAll("_", " ")} {touched.id}
                    </Link>
                  </>
                )}
                {proposal?.status === "pending" && (
                  <span className="ml-3 inline-flex gap-2">
                    <Button size="sm" disabled={accept.isPending || dismiss.isPending} onClick={() => accept.mutate({ id: proposal.id })}>
                      Accept
                    </Button>
                    <Button size="sm" variant="secondary" disabled={accept.isPending || dismiss.isPending} onClick={() => dismiss.mutate({ id: proposal.id })}>
                      Dismiss
                    </Button>
                  </span>
                )}
                {proposal !== undefined && proposal.status !== "pending" && <span> · {proposal.status}</span>}
              </li>
            );
          }
          return (
            <li key={row.id} className="border-b border-line px-3 py-2 last:border-b-0">
              <p className="text-meta font-semibold text-navy">{payload.role === "user" ? "You" : "Policy Agent"}</p>
              <p className="whitespace-pre-wrap text-body text-ink">{payload.text || "(no answer)"}</p>
            </li>
          );
        })}
        {turn?.status === "running" && <li className="px-3 py-2 text-meta text-grey">The agent is working…</li>}
      </ol>
      {turn?.status === "failed" && (
        <p role="alert" className="mt-2 text-body text-red-deep">
          The agent stopped: {String((turn.payload as { error?: string }).error ?? "unknown error")}
        </p>
      )}
      {failed !== null && (
        <p role="alert" className="mt-2 text-body text-red-deep">
          {failed.message}
        </p>
      )}
      <form
        className="mt-3 flex items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <label htmlFor="agent-message" className="sr-only">
          Message the Policy Agent
        </label>
        <textarea
          id="agent-message"
          rows={2}
          value={text}
          disabled={running}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              submit();
            }
          }}
          className="block w-full resize-y border border-line bg-transparent p-2 text-body text-ink"
        />
        <Button size="sm" type="submit" disabled={running || text.trim() === ""}>
          Send
        </Button>
      </form>
    </>
  );
}
