import { useQuery } from "@tanstack/react-query";
import { useRef } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { useApiClient, useTask } from "../../../api/queries";
import type { RunStatus, StageEntry } from "../../../store";
import { cn } from "../../../ui/brand/cn";
import { LINK_CLASS } from "../../../ui/brand/inlineActions";
import { ListError } from "../../../ui/brand/list/ListStates";
import { Select } from "../../../ui/brand/Select";
import { Arrival, ArrivalProvider, useFirstPaintDone } from "../../../ui/motion/arrivals";
import { LIFECYCLE_PAGE_CLASS } from "../../listPageChrome";
import { ChatEmptyState } from "../../workspace/chat/ChatEmptyState";
import { UserBubble } from "../../workspace/chat/ChatMessages";
import { JumpToEnd } from "../../workspace/chat/JumpToEnd";
import { DRAFT_CHAT_ID } from "../../workspace/chat/conversationState";
import { usePinToBottom } from "../../workspace/chat/usePinToBottom";
import { RunTrace, TraceCard } from "../../workspace/RunTrace";
import { labsKeys, useLabsObjects, useLabsOp, useLabsProgress, type LabsObject } from "../labsApi";
import { AgentComposer, ChatThread, EditsSwitch, editsOf, ToolLine, ToolStep, type MessagePayload } from "./ChatThread";
import { LooseProposals, ProposalStep, touchedProposals } from "./ProposalCard";

/** One chat's messages (oldest first) and its newest turn; polls while a turn runs. Idle with no chat. */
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
    enabled: chatId !== "",
    refetchInterval: (query) => (query.state.data?.turn?.status === "running" ? 1500 : false),
  });
}

/** Whether a chat is the task's Progress chat, where its runs post their updates. */
export const isProgress = (chat: LabsObject | undefined) => (chat?.payload as { updates?: boolean } | undefined)?.updates === true;

/**
 * The Policy Agent on this task, as one conversation in the Task Agent's
 * layout: the task's question in the person's bubble, each run of its work as
 * the Task Agent's run card (its updates as the steps), then the person's chat
 * with the agent, in one reading column that opens at its end, and the
 * composer pinned under it. The first message starts the chat.
 * A task with several chats switches between them from the composer's bar.
 *
 * Args:
 *   inSidebar: The panel is the chat sidebar beside another tab, so a link
 *     to the Result tab keeps the sidebar open on this chat.
 */
export function AgentPanel({ inSidebar = false }: { inSidebar?: boolean }) {
  const taskId = useParams().taskId ?? "";
  const [params, setParams] = useSearchParams();
  const chats = useLabsObjects(taskId, "chat");
  const own = (chats.data ?? []).filter((row) => !isProgress(row));
  // `?chat=new` is the sidebar opened before any chat exists: the first message starts one.
  const wanted = params.get("chat") === DRAFT_CHAT_ID ? null : params.get("chat");
  // The chat in the address (one just started may not be listed yet), else the newest.
  const chatId = (wanted !== null && !isProgress(chats.data?.find((row) => row.id === wanted)) ? wanted : own[0]?.id) ?? "";
  const row = own.find((chat) => chat.id === chatId);
  const chat = useChat(taskId, chatId);
  const progress = useLabsProgress(taskId);
  const question = useTask(taskId).data?.question?.trim() ?? "";
  const create = useLabsOp(taskId, "agent.chat_create");
  const send = useLabsOp(taskId, "agent.send");
  const setEdits = useLabsOp(taskId, "agent.set_edits");

  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const pin = usePinToBottom(scrollRef, contentRef, chatId);

  const hasProgress = progress.runs.length > 0;
  const busy = create.isPending || send.isPending || chat.data?.turn?.status === "running";
  const edits = setEdits.isPending ? (setEdits.variables as { edits: "accept" | "auto" }).edits : editsOf(row);
  // Only `chat` changes, so the tab's own address (a sidebar's view) holds.
  const showChat = (id: string, replace = false) =>
    setParams((current) => {
      const next = new URLSearchParams(current);
      next.set("chat", id);
      return next;
    }, { replace });
  const onSend = (text: string, clear: () => void) => {
    if (chatId !== "") return send.mutate({ chat_id: chatId, text }, { onSuccess: clear });
    create.mutate(
      {},
      {
        onSuccess: (data) => {
          const id = (data as { object: LabsObject }).object.id;
          showChat(id, true);
          send.mutate({ chat_id: id, text }, { onSuccess: clear });
        },
      },
    );
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* `relative` for the jump-to-end button, which floats over the region's bottom edge. */}
      <div className="relative flex min-h-0 flex-1 flex-col">
        <div
          ref={scrollRef}
          onScroll={pin.onScroll}
          className="flex min-h-0 flex-1 flex-col overflow-y-auto py-4 [overflow-anchor:none] [scrollbar-gutter:stable]"
        >
          {/* Bottom-anchor: a short thread sits by the composer. */}
          <div aria-hidden="true" className="mt-auto" />
          <div ref={contentRef} className={cn("space-y-6", LIFECYCLE_PAGE_CLASS)}>
            {chats.isPending ? (
              <p role="status" className="anim-breathe text-body text-grey">
                Loading…
              </p>
            ) : chats.isError ? (
              <ListError actionLabel="Try again" onRetry={() => void chats.refetch()}>
                Chats couldn't be loaded.
              </ListError>
            ) : (
              <>
                {/* The question the task was started with, as the Task Agent shows the person's first message. */}
                {question !== "" && <UserBubble text={question} />}
                {hasProgress && <Runs taskId={taskId} />}
                {chatId !== "" &&
                  (chat.isPending ? (
                    <p role="status" className="anim-breathe text-body text-grey">
                      Loading…
                    </p>
                  ) : chat.isError ? (
                    <ListError actionLabel="Try again" onRetry={() => void chat.refetch()}>
                      The chat couldn't be loaded.
                    </ListError>
                  ) : (
                    <AgentThread
                      key={chatId}
                      taskId={taskId}
                      chatId={chatId}
                      messages={chat.data.messages}
                      turn={chat.data.turn}
                      error={create.error ?? send.error ?? setEdits.error}
                      resultLink={inSidebar ? `/tasks/${taskId}/result?chat=${encodeURIComponent(chatId)}` : `/tasks/${taskId}/result`}
                    />
                  ))}
                {/* Proposals no step of this chat made wait at its end. */}
                {(chatId === "" || chat.data !== undefined) && (
                  <LooseProposals taskId={taskId} shown={touchedProposals(chat.data?.messages ?? [])} />
                )}
                {!hasProgress && chatId === "" && (
                  <ChatEmptyState message="Start a chat to ask the Policy Agent." questions={[]} onAsk={() => undefined} />
                )}
                {/* Before the chat exists, a failure to start it shows here; after, under the thread. */}
                {chatId === "" && create.error !== null && (
                  <p role="alert" className="text-body text-red-deep">
                    {create.error.message}
                  </p>
                )}
              </>
            )}
          </div>
        </div>
        <JumpToEnd visible={!pin.atEnd} onClick={pin.jumpToEnd} />
      </div>
      <div className="shrink-0 border-t border-line">
        <div className={cn("py-3", LIFECYCLE_PAGE_CLASS)}>
          {(own.length > 1 || chatId !== "") && (
            <div className="mb-2 flex flex-wrap items-center gap-3">
              {own.length > 1 && (
                <Select
                  label="Chats"
                  size={32}
                  value={chatId}
                  options={own.map((option) => ({ value: option.id, label: option.title ?? "New chat" }))}
                  onChange={(id) => showChat(id)}
                  className="w-64 max-w-full"
                />
              )}
              {chatId !== "" && (
                <div className="ml-auto">
                  <EditsSwitch value={edits} disabled={setEdits.isPending} onChange={(value) => setEdits.mutate({ chat_id: chatId, edits: value })} />
                </div>
              )}
            </div>
          )}
          <AgentComposer id={`agent-message-${chatId || taskId}`} busy={busy} onSend={onSend} />
        </div>
      </div>
    </div>
  );
}

/** An update's words. */
const updateText = (row: LabsObject) => String((row.payload as { text?: string }).text ?? "");

/**
 * A run's updates as the run card's steps, each timed to the one after it
 * (the last to the run's end). While the run works its newest update is the
 * step in progress; a failed run stopped at its last.
 */
function runSteps(run: LabsObject, updates: readonly LabsObject[], until: string | undefined): StageEntry[] {
  const own = updates.filter((row) => updateText(row) !== "" && row.created_at >= run.created_at && (until === undefined || row.created_at < until));
  const ended = run.status !== "running";
  return own.map((row, at) => {
    const last = at === own.length - 1;
    const next = own[at + 1]?.created_at ?? (ended ? run.updated_at : undefined);
    return {
      // A step's key: the trace reads it as the row's id, never as a stage it knows.
      stage: row.id as StageEntry["stage"],
      label: updateText(row),
      status: !last ? "completed" : !ended ? "started" : run.status === "failed" ? "failed" : "completed",
      startedAt: row.created_at,
      seconds: next === undefined ? null : Math.max(0, (Date.parse(next) - Date.parse(row.created_at)) / 1000),
    };
  });
}

/**
 * The task's runs, oldest first, each the Task Agent's run card: live, its
 * updates are the steps and the newest runs with the way to the Result tab;
 * ended, the finish words ("Review ready"), its time and "Read it", the steps
 * folded behind "Show steps". The newest run is the one the tab follows.
 */
export function Runs({ taskId }: { taskId: string }) {
  const progress = useLabsProgress(taskId);
  const capability = useTask(taskId).data?.capability;
  const settled = useFirstPaintDone(true, taskId);
  const runs = [...progress.runs].reverse();
  return (
    <ArrivalProvider settled={settled} scopeKey={`runs:${taskId}`}>
      <div className="space-y-6">
        {runs.map((run, at) => {
          const props = {
            taskId,
            status: (run.status ?? "running") as RunStatus,
            stages: runSteps(run, progress.updates, runs[at + 1]?.created_at),
            plan: null,
            startedAt: run.created_at,
            endedAt: run.status === "running" ? undefined : run.updated_at,
            hasFindings: false,
            capability,
            isOwner: true,
          };
          return (
            <Arrival key={run.id} arrivalId={`run:${run.id}`}>
              {at === runs.length - 1 ? <RunTrace {...props} /> : <TraceCard past {...props} />}
            </Arrival>
          );
        })}
      </div>
    </ArrivalProvider>
  );
}

/** The person's chat, its tool steps linked to what they touched and a pending proposal as its card. */
function AgentThread({
  taskId,
  chatId,
  messages,
  turn,
  error,
  resultLink,
}: {
  taskId: string;
  chatId: string;
  messages: readonly LabsObject[];
  turn: LabsObject | undefined;
  error: Error | null;
  resultLink: string;
}) {
  const renderTool = (payload: MessagePayload, id: string, first: boolean) => {
    const touched = payload.touched;
    if (touched?.kind === "proposal")
      return <ProposalStep taskId={taskId} payload={payload} id={id} first={first} resultLink={resultLink} />;
    return (
      <ToolStep id={id} first={first}>
        <ToolLine payload={payload}>
          {touched != null && (
            <>
              {" · "}
              {/* The kind's objects live on the Result tab. */}
              <Link to={resultLink} className={LINK_CLASS}>
                {touched.kind.replaceAll("_", " ")} {touched.id}
              </Link>
            </>
          )}
        </ToolLine>
      </ToolStep>
    );
  };
  return <ChatThread chatId={chatId} messages={messages} turn={turn} error={error} renderTool={renderTool} />;
}
