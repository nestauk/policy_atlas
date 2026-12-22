import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Link, useParams } from "react-router";

import type { components } from "../../../api/gen/types";
import { useCreateTask } from "../../../api/mutations";
import { useApiClient, useTasks } from "../../../api/queries";
import { capabilityLabel, isLabsKind, type SelectableCapabilityKey } from "../../../lib/capabilities";
import { useDocumentTitle } from "../../../lib/title";
import { Button } from "../../../ui/brand/Button";
import { Card, StatusMark } from "../../../ui/brand/Card";
import { cn } from "../../../ui/brand/cn";
import { LINK_CLASS, QUIET_CONTROL_CLASS } from "../../../ui/brand/inlineActions";
import { ListError } from "../../../ui/brand/list/ListStates";
import { hasResult, READY_WORDS, taskStatusTone, taskStatusWord } from "../../../ui/brand/taskStatus";
import { Arrival } from "../../../ui/motion/arrivals";
import { LIFECYCLE_PAGE_CLASS } from "../../listPageChrome";
import { statusRun } from "../../scopingActivity";
import { JumpToEnd } from "../../workspace/chat/JumpToEnd";
import { usePinToBottom } from "../../workspace/chat/usePinToBottom";
import { resultHref } from "../../workspace/runProgress";
import { raise, startLabsWork, useLabsProgress, type LabsObject } from "../labsApi";
import { Runs } from "./AgentPanel";
import {
  AgentComposer,
  ChatThread,
  EditsSwitch,
  editsOf,
  EventLine,
  kindInSentence,
  readyWalk,
  ToolLine,
  ToolStep,
  type MessagePayload,
} from "./ChatThread";
import { CHAT_LABEL, homeChatKeys, useHomeChat, useSendHomeChat, useSetHomeChatEdits } from "./homeChats";
import { LooseProposals, ProposalStep, touchedProposals } from "./ProposalCard";
import { hasTaskAgent, TaskInChat } from "./TaskInChat";

type Task = components["schemas"]["TaskOut"];
type Suggestion = NonNullable<MessagePayload["suggestion"]>;

/** A task's status as the task list reads it: its run's, or a Labs task's work. */
const statusOf = (task: Task) => statusRun(task)?.status ?? task.labs_status ?? null;

/**
 * The task each suggestion started: among the project's tasks, one of the
 * same kind created after the suggestion, each task taken by one suggestion
 * at most. A task asking the suggestion's question word for word is taken
 * first, so a repeated suggestion never takes the task another one started;
 * then the earliest task left goes to the earliest suggestion left.
 *
 * Args:
 *   messages: The chat's messages, oldest first.
 *   tasks: The project's tasks.
 *
 * Returns:
 *   Suggestion message id → its task.
 */
export function startedTasks(messages: readonly LabsObject[], tasks: readonly Task[]): Map<string, Task> {
  const suggestions = messages.flatMap((row) => {
    const suggestion = (row.payload as MessagePayload).suggestion;
    return (row.payload as MessagePayload).operation === "suggest_task" && suggestion ? [{ row, suggestion }] : [];
  });
  const byAge = [...tasks].sort((a, b) => a.created_at.localeCompare(b.created_at));
  const found = new Map<string, Task>();
  const taken = new Set<string>();
  const claim = (exact: boolean) => {
    for (const { row, suggestion } of suggestions) {
      if (found.has(row.id)) continue;
      const task = byAge.find(
        (candidate) =>
          !taken.has(candidate.task_id) &&
          candidate.capability === suggestion.capability &&
          Date.parse(candidate.created_at) > Date.parse(row.created_at) &&
          (!exact || candidate.question?.trim() === suggestion.question.trim()),
      );
      if (task === undefined) continue;
      found.set(row.id, task);
      taken.add(task.task_id);
    }
  };
  claim(true);
  claim(false);
  return found;
}

/**
 * The suggestions a newer one replaced: one that started no task, where a
 * later suggestion of the same kind, made in a later turn (the person wrote
 * between the two), did. Two suggestions of one turn never replace each
 * other: both may run.
 *
 * Args:
 *   messages: The chat's messages, oldest first.
 *   started: `startedTasks` of the same messages.
 *
 * Returns:
 *   Suggestion message id → the task the newer suggestion started.
 */
function replacedSuggestions(messages: readonly LabsObject[], started: ReadonlyMap<string, Task>): Map<string, Task> {
  const found = new Map<string, Task>();
  messages.forEach((row, at) => {
    const kind = (row.payload as MessagePayload).suggestion?.capability;
    if ((row.payload as MessagePayload).operation !== "suggest_task" || kind === undefined || started.has(row.id)) return;
    let laterTurn = false;
    for (const next of messages.slice(at + 1)) {
      const payload = next.payload as MessagePayload;
      if (payload.role === "user") laterTurn = true;
      const task = started.get(next.id);
      if (laterTurn && task !== undefined && payload.suggestion?.capability === kind) {
        found.set(row.id, task);
        return;
      }
    }
  });
  return found;
}

/**
 * The tasks started from this chat (its project's members), newest first,
 * and the way to the project. Nothing while the project holds no task.
 */
function ChatTasks({ projectId, tasks }: { projectId: string; tasks: readonly Task[] }) {
  const rows = [...tasks].sort((a, b) => b.created_at.localeCompare(a.created_at));
  if (rows.length === 0) return null;
  return (
    <section aria-labelledby="chat-tasks" className="border-b border-line pb-3">
      <h2 id="chat-tasks" className="text-meta font-semibold text-navy">
        Tasks from this chat
      </h2>
      <ul className="mt-2">
        {rows.map((task) => (
          <li key={task.task_id} className="flex min-w-0 items-baseline gap-x-3 py-0.5 max-md:flex-col max-md:py-1">
            <span className="w-36 shrink-0 truncate text-meta text-grey max-md:w-auto">{capabilityLabel(task.capability)}</span>
            <Link
              to={`/tasks/${task.task_id}`}
              className="min-w-0 truncate text-body font-semibold text-navy underline-offset-[3px] hover:underline max-md:max-w-full"
            >
              {task.name}
            </Link>
          </li>
        ))}
      </ul>
      <Link to={`/projects/${projectId}`} className={`${QUIET_CONTROL_CLASS} mt-2 inline-block text-meta`}>
        Open the project
      </Link>
    </section>
  );
}

/** A suggestion's context tasks: its list, or the one an older suggestion carries. */
const fromIds = (suggestion: Suggestion) => suggestion.from_task_ids ?? (suggestion.from_task_id ? [suggestion.from_task_id] : []);

/**
 * The suggestions whose start is on its way, by message id, held outside the
 * card so a re-render or a remount between the press and the task showing
 * cannot start a second task. Cleared once the start settles and the task
 * list has been read again.
 */
const startingSuggestions = new Set<string>();

/**
 * Start a suggested task where the person is: create it as the New form
 * would (question, project, context tasks, option), then begin its first
 * step as the New form's start does: a Labs kind's work, or for a Task Agent
 * kind the opening turn, the question, which the Task Agent plans from. The
 * task list and the chat are read again after, so the card follows the task.
 */
function useStartSuggestion(chatId: string) {
  const create = useCreateTask();
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ suggestion }: { id: string; suggestion: Suggestion }) => {
      const from = fromIds(suggestion);
      const task = await create.mutateAsync({
        question: suggestion.question,
        projectId: suggestion.project_id ?? null,
        // The server checks the kind, as it does the New form's.
        capability: suggestion.capability as SelectableCapabilityKey,
        fromTaskIds: from,
        fromOptionId: from.length > 0 ? (suggestion.option_id ?? undefined) : undefined,
      });
      const kind = suggestion.capability;
      const { data, error } = isLabsKind(kind)
        ? await startLabsWork(client, task.task_id, kind)
        : await client.POST("/api/v1/tasks/{task_id}/task-agent-turns", {
            params: { path: { task_id: task.task_id } },
            body: { message: suggestion.question.trim(), client_turn_id: crypto.randomUUID() },
          });
      if (data === undefined) raise(error);
      return task;
    },
    onSettled: async (_task, _error, { id }) => {
      await queryClient.invalidateQueries({ queryKey: ["tasks"] });
      await queryClient.invalidateQueries({ queryKey: homeChatKeys.one(chatId) });
      startingSuggestions.delete(id);
    },
  });
}

/**
 * A suggestion's task with the task list's words: in progress (or "Started",
 * before a Task Agent task has a status) with the way to the task, ready
 * with the way to its result, or failed with the way to the task.
 */
function SuggestedTaskLine({ task, className = "mt-3" }: { task: Task; className?: string }) {
  const status = statusOf(task);
  const ready = hasResult(status);
  return (
    <p className={cn("flex flex-wrap items-center gap-x-2 text-meta", className)}>
      {/* The task list's mark: breathing while the work runs. */}
      <StatusMark tone={taskStatusTone(status)} breathing />
      <span className="font-semibold text-navy">
        {ready ? READY_WORDS[readyWalk(task.capability)] : status === null ? "Started" : taskStatusWord(status)}
      </span>
      <span aria-hidden="true" className="text-grey">
        ·
      </span>
      {ready ? (
        <Link to={resultHref(task.task_id, readyWalk(task.capability))} className={`${LINK_CLASS} whitespace-nowrap`}>
          Read it →
        </Link>
      ) : (
        <Link to={`/tasks/${task.task_id}`} className={`${LINK_CLASS} whitespace-nowrap`}>
          Open the task
        </Link>
      )}
    </p>
  );
}

/**
 * A task the agent suggests: its kind, its question and, until a task is
 * started from it, its start button, which starts it here, the person
 * staying in the chat. Once started, the card follows the task. A card a
 * newer suggestion replaced has no button: it follows the newer one's task.
 */
function SuggestionCard({
  id,
  chatId,
  suggestion,
  task,
  replacedBy,
}: {
  id: string;
  chatId: string;
  suggestion: Suggestion;
  task: Task | undefined;
  replacedBy: Task | undefined;
}) {
  const name = capabilityLabel(suggestion.capability);
  const start = useStartSuggestion(chatId);
  // Busy until the task list holding the new task has been read.
  const starting = start.isPending || startingSuggestions.has(id);
  return (
    <Card className="mr-8 px-4 py-3">
      <p className="text-meta font-semibold text-navy">{name}</p>
      <p className="mt-1 max-w-[44em] text-body text-ink">{suggestion.question}</p>
      {task !== undefined ? (
        <SuggestedTaskLine task={task} />
      ) : replacedBy !== undefined ? (
        <>
          <p className="mt-3 text-meta text-grey">Replaced by a newer suggestion</p>
          <SuggestedTaskLine task={replacedBy} className="mt-1" />
        </>
      ) : (
        <>
          <Button
            size="sm"
            className="mt-3"
            disabled={starting}
            onClick={() => {
              if (startingSuggestions.has(id)) return;
              startingSuggestions.add(id);
              start.mutate({ id, suggestion });
            }}
          >
            {starting ? "Starting…" : `Start ${kindInSentence(suggestion.capability)}`}
          </Button>
          {start.error !== null && (
            <p role="alert" className="mt-2 text-body text-red-deep">
              {start.error.message}
            </p>
          )}
        </>
      )}
    </Card>
  );
}

/**
 * Read the chat again whenever a task of its project appears or its work
 * starts or ends: the chat's messages say so, and the server adds them as
 * the chat is read.
 */
function useChatFollowsTasks(chatId: string, tasks: readonly Task[] | undefined) {
  const queryClient = useQueryClient();
  const states = tasks === undefined ? null : tasks.map((task) => `${task.task_id}:${statusOf(task) ?? ""}`).sort().join(",");
  const last = useRef(states);
  useEffect(() => {
    if (states === null || states === last.current) return;
    last.current = states;
    void queryClient.invalidateQueries({ queryKey: homeChatKeys.one(chatId) });
  }, [states, chatId, queryClient]);
}

/**
 * A Labs task's place in the chat, at its first event: that event's line,
 * naming the task, over its runs as the Agent tab's run cards, live with
 * their steps. Its later events take no room while the cards show.
 */
function TaskRunEvent({ payload, id, first, own }: { payload: MessagePayload; id: string; first: boolean; own: boolean }) {
  const taskId = payload.task_id ?? "";
  const progress = useLabsProgress(taskId);
  if (progress.runs.length === 0) return <EventLine payload={payload} id={id} first={first} />;
  if (!own) return null;
  return (
    <div className="flex flex-col gap-2">
      <EventLine payload={payload} id={id} first />
      <Runs taskId={taskId} />
    </div>
  );
}

/**
 * A Policy Agent chat's conversation, scrolling in the reading column (it
 * opens at its end), and its composer pinned at the foot with the edits
 * switch: on its own page, and beside a task it made (the sidebar and the
 * Agent tab). The tasks it started are listed at the top, but not in the
 * sidebar; a suggestion starts its task in place; under a task's "Started"
 * line, its run card and, for a Task Agent kind, what it waits on the
 * person for, to answer here; a change the agent proposed is its card, with
 * Accept and Dismiss.
 *
 * Args:
 *   chatId: The chat.
 *   viewingTaskId: The task the chat sits beside: the agent is told, and
 *     the task's proposals no step made wait at the thread's end.
 *   inSidebar: The chat is the narrow sidebar beside a task.
 */
export function HomeChatPane({ chatId, viewingTaskId, inSidebar = false }: { chatId: string; viewingTaskId?: string; inSidebar?: boolean }) {
  const chat = useHomeChat(chatId);
  const send = useSendHomeChat(chatId, viewingTaskId);
  const setEdits = useSetHomeChatEdits(chatId);
  const projectId = chat.data?.chat.payload.project_id;
  const hasProject = typeof projectId === "string" && projectId !== "";
  const tasks = useTasks({ project_id: hasProject ? projectId : undefined }, { enabled: hasProject });
  const projectTasks = hasProject ? tasks.data?.data : undefined;
  useChatFollowsTasks(chatId, projectTasks);
  const messages = chat.data?.messages ?? [];
  const started = startedTasks(messages, projectTasks ?? []);
  const replaced = replacedSuggestions(messages, started);
  const taskById = new Map((projectTasks ?? []).map((task) => [task.task_id, task]));
  // Each task's run card goes at its first event.
  const firstEvent = new Map<string, string>();
  for (const row of messages) {
    const taskId = (row.payload as MessagePayload).task_id;
    if ((row.payload as MessagePayload).role === "event" && taskId && !firstEvent.has(taskId)) firstEvent.set(taskId, row.id);
  }

  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const pin = usePinToBottom(scrollRef, contentRef, chatId);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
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
            {chat.isPending ? (
              <p role="status" className="anim-breathe text-body text-grey">
                Loading…
              </p>
            ) : chat.isError ? (
              <ListError actionLabel="Try again" onRetry={() => void chat.refetch()}>
                The chat couldn't be loaded.
              </ListError>
            ) : (
              <>
                {hasProject && !inSidebar && <ChatTasks projectId={projectId} tasks={projectTasks ?? []} />}
                <ChatThread
                  chatId={chatId}
                  messages={chat.data.messages}
                  turn={chat.data.runs.at(-1)}
                  error={send.error ?? setEdits.error}
                  renderTool={(payload, id, first) => {
                    if (payload.operation === "suggest_task" && payload.suggestion)
                      return (
                        <Arrival arrivalId={id}>
                          <SuggestionCard
                            id={id}
                            chatId={chatId}
                            suggestion={payload.suggestion}
                            task={started.get(id)}
                            replacedBy={replaced.get(id)}
                          />
                        </Arrival>
                      );
                    // A proposal lives on the task the step named.
                    const onTask = payload.arguments?.task_id;
                    if (payload.touched?.kind === "proposal" && typeof onTask === "string" && onTask !== "")
                      return (
                        <ProposalStep
                          taskId={onTask}
                          payload={payload}
                          id={id}
                          first={first}
                          resultLink={`/tasks/${onTask}/result?chat=${encodeURIComponent(chatId)}`}
                        />
                      );
                    return (
                      <ToolStep id={id} first={first}>
                        <ToolLine payload={payload} />
                      </ToolStep>
                    );
                  }}
                  renderEvent={(payload, id, first) => {
                    if (!payload.task_id) return undefined;
                    const own = firstEvent.get(payload.task_id) === id;
                    if (isLabsKind(payload.capability)) return <TaskRunEvent payload={payload} id={id} first={first} own={own} />;
                    const task = taskById.get(payload.task_id);
                    if (task === undefined || !hasTaskAgent(task.capability)) return undefined;
                    // Its later events take no room: the run card says them.
                    if (!own) return null;
                    return (
                      <div className="flex flex-col gap-2">
                        <EventLine payload={payload} id={id} first />
                        <TaskInChat task={task} compact={inSidebar} />
                      </div>
                    );
                  }}
                />
                {viewingTaskId !== undefined && <LooseProposals taskId={viewingTaskId} shown={touchedProposals(chat.data.messages)} />}
              </>
            )}
          </div>
        </div>
        <JumpToEnd visible={!pin.atEnd} onClick={pin.jumpToEnd} />
      </div>
      <div className="shrink-0 border-t border-line">
        <div className={cn("py-3", LIFECYCLE_PAGE_CLASS)}>
          {chat.data !== undefined && (
            <div className="mb-2 flex">
              <div className="ml-auto">
                <EditsSwitch
                  value={setEdits.isPending && setEdits.variables !== undefined ? setEdits.variables : editsOf(chat.data.chat)}
                  disabled={setEdits.isPending}
                  onChange={(edits) => setEdits.mutate(edits)}
                />
              </div>
            </div>
          )}
          <AgentComposer
            id={`agent-message-${chatId}`}
            busy={chat.data === undefined || send.isPending || chat.data.runs.at(-1)?.status === "running"}
            onSend={(text, clear) => send.mutate(text, { onSuccess: clear })}
          />
        </div>
      </div>
    </div>
  );
}

/**
 * A Policy Agent chat started on the New page, on the Agent tab's paper: its
 * title at the top, then the conversation and its composer.
 */
export function ChatView() {
  const { chatId = "" } = useParams();
  const chat = useHomeChat(chatId);
  useDocumentTitle(chat.data?.chat.title, "Policy Agent");

  return (
    <main aria-labelledby="chat-heading" className="flex h-full min-h-0 flex-col bg-paper">
      {/* The thread's scrollbar gutter, kept here too, so the title starts where the thread does. */}
      <div className="shrink-0 overflow-hidden border-b border-line [scrollbar-gutter:stable]">
        <div className={cn("py-3", LIFECYCLE_PAGE_CLASS)}>
          <h1 id="chat-heading" className="truncate text-heading font-bold text-navy max-md:text-lead max-md:font-bold">
            {chat.data?.chat.title ?? "Policy Agent"}
          </h1>
          <p className="text-meta leading-tight text-grey">{CHAT_LABEL}</p>
        </div>
      </div>
      <HomeChatPane chatId={chatId} />
    </main>
  );
}
