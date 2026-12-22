import { useState, type ReactNode } from "react";
import { Link } from "react-router";

import { capabilityLabel } from "../../../lib/capabilities";
import { cn } from "../../../ui/brand/cn";
import { LINK_CLASS, PROSE_LINK_CLASS } from "../../../ui/brand/inlineActions";
import { READY_WORDS, type WalkKind } from "../../../ui/brand/taskStatus";
import { OutlineSwitch } from "../../../ui/brand/OutlineSwitch";
import { ArrivalProvider, useArrives, useFirstPaintDone } from "../../../ui/motion/arrivals";
import { ActionLine } from "../../workspace/ActionLine";
import { UserBubble } from "../../workspace/chat/ChatMessages";
import { resultHref, walkKind } from "../../workspace/runProgress";
import { Composer } from "../../workspace/TaskAgentPane";
import type { LabsObject } from "../labsApi";
import { AgentMarkdown } from "./AgentMarkdown";

/** A chat message row's payload. */
export type MessagePayload = {
  role?: "user" | "assistant" | "tool" | "event";
  text?: string;
  /** An event row's change to a task of the chat's project. */
  event?: "task_started" | "task_ready";
  /** An event row's task: its id, name and kind. */
  task_id?: string;
  name?: string;
  capability?: string;
  operation?: string;
  /** A tool step's input; a home chat's step on a task names it as `task_id`. */
  arguments?: Record<string, unknown> | null;
  touched?: { id: string; kind: string } | null;
  suggestion?: {
    capability: string;
    question: string;
    from_task_ids?: string[];
    /** Older stored suggestions carry one context task. */
    from_task_id?: string | null;
    project_id?: string | null;
    /** The option, of an options-scoping context task, the new task is about. */
    option_id?: string | null;
  } | null;
};

/** A kind's name inside a sentence ("value for money"). */
export function kindInSentence(capability: string | null | undefined): string {
  const name = capabilityLabel(capability);
  return name.charAt(0).toLowerCase() + name.slice(1);
}

/** The walk a finished task of this kind ended: its ready words and the Result view it opens on. */
export function readyWalk(capability: string | null | undefined): WalkKind {
  // A theory of change started from a chat is drafted.
  return capability === "theory_of_change" ? "toc_draft" : walkKind(capability, []);
}

/** How the agent's changes land in a chat: each one a proposal to accept, or at once. */
export type EditsMode = "accept" | "auto";

const EDITS: { key: EditsMode; label: string }[] = [
  { key: "accept", label: "Review edits" },
  { key: "auto", label: "Auto" },
];

/** A chat's edits mode, from its payload; a chat that never chose takes "accept". */
export const editsOf = (chat: LabsObject | undefined): EditsMode =>
  (chat?.payload as { edits?: EditsMode } | undefined)?.edits === "auto" ? "auto" : "accept";

/** The chat's two-way switch between "Review edits" and "Auto". */
export function EditsSwitch({ value, onChange, disabled }: { value: EditsMode; onChange: (edits: EditsMode) => void; disabled?: boolean }) {
  return <OutlineSwitch label="The agent's edits" choices={EDITS} value={value} onChange={onChange} height={32} disabled={disabled} />;
}

/** A tool step's default words: the operation the agent used. */
export function ToolLine({ payload, children }: { payload: MessagePayload; children?: ReactNode }) {
  return (
    <>
      {/* Monospace reads larger than Averta at one size: a step down keeps the name level with "Used". */}
      Used <code className="text-meta">{payload.operation}</code>
      {children}
    </>
  );
}

/** A tool step the agent took: the shared action line, its mark still and
 *  shown only on the first of a run of steps. It rises when it arrives. */
export function ToolStep({ id, first, children }: { id: string; first: boolean; children: ReactNode }) {
  return <ActionLine label={children} live={false} status={false} mark={first} arrivalId={id} />;
}

/**
 * One Policy Agent conversation in the Agent tab's reading language: the
 * person's messages in the indented bubble, the agent's as Lead prose drawn
 * from its Markdown, its tool steps on the shared action line with the mark
 * still, and the same line, its mark turning, while a turn runs. A message
 * that lands after the first paint rises in. The composer is separate (`AgentComposer`), so a caller can pin
 * it under a scrolling thread.
 *
 * Args:
 *   chatId: The chat, so a switch starts the arrivals afresh.
 *   messages: The chat's messages, oldest first.
 *   turn: The newest run; `running` shows the action line.
 *   error: A failed send or action, shown under the thread.
 *   renderTool: A tool step's own row, given its message id (for its
 *     arrival) and whether it opens a run of steps (for the mark); the
 *     default is the action line with the operation's name.
 *   renderEvent: An event row's own content, as `renderTool`; undefined
 *     keeps the event line. A row that renders nothing takes no room.
 */
export function ChatThread({
  chatId,
  messages,
  turn,
  error,
  renderTool,
  renderEvent,
}: {
  chatId: string;
  messages: readonly LabsObject[];
  turn: LabsObject | undefined;
  error: Error | null;
  renderTool?: (payload: MessagePayload, id: string, first: boolean) => ReactNode;
  renderEvent?: (payload: MessagePayload, id: string, first: boolean) => ReactNode;
}) {
  const settled = useFirstPaintDone(true, chatId);
  const running = turn?.status === "running";

  return (
    <ArrivalProvider settled={settled} scopeKey={chatId}>
      <ol aria-label="Messages" className="flex flex-col gap-3">
        {messages.length === 0 && !running && <li className="text-body text-grey">No messages yet.</li>}
        {messages.map((row, at) => (
          <MessageRow
            key={row.id}
            id={row.id}
            payload={row.payload as MessagePayload}
            first={(messages[at - 1]?.payload as MessagePayload | undefined)?.role !== (row.payload as MessagePayload).role}
            renderTool={renderTool}
            renderEvent={renderEvent}
          />
        ))}
        {running && (
          <li>
            <ActionLine label="The agent is working…" live arrivalId={`labs-turn:${turn.id}`} />
          </li>
        )}
      </ol>
      {turn?.status === "failed" && (
        <p role="alert" className="mt-3 text-body text-red-deep">
          The agent stopped: {String((turn.payload as { error?: string }).error ?? "unknown error")}
        </p>
      )}
      {error !== null && (
        <p role="alert" className="mt-3 text-body text-red-deep">
          {error.message}
        </p>
      )}
    </ArrivalProvider>
  );
}

/**
 * The Policy Agent's composer: the shared one (Enter sends, Shift+Enter
 * starts a new line), holding its own draft, which clears once the send is
 * accepted. Held while the agent answers.
 *
 * Args:
 *   id: The field's DOM id, one per chat.
 *   busy: A send is in flight or the agent is answering.
 *   onSend: Sends the text; call `clear` once it is accepted.
 */
export function AgentComposer({ id, busy, onSend }: { id: string; busy: boolean; onSend: (text: string, clear: () => void) => void }) {
  const [text, setText] = useState("");
  const submit = () => {
    if (text.trim() === "" || busy) return;
    onSend(text.trim(), () => setText(""));
  };
  return (
    <Composer
      id={id}
      label="Message the Policy Agent"
      placeholder="Ask the Policy Agent"
      value={text}
      onChange={setText}
      onSubmit={submit}
      disabled={busy}
      sendDisabled={busy}
    />
  );
}

function MessageRow({
  id,
  payload,
  first,
  renderTool,
  renderEvent,
}: {
  id: string;
  payload: MessagePayload;
  /** The row opens a run of rows of its role (tool steps, events). */
  first: boolean;
  renderTool?: (payload: MessagePayload, id: string, first: boolean) => ReactNode;
  renderEvent?: (payload: MessagePayload, id: string, first: boolean) => ReactNode;
}) {
  const arrives = useArrives(id);
  const rise = arrives && "anim-rise";
  const ownEvent = payload.role === "event" ? renderEvent?.(payload, id, first) : undefined;
  // A caller's event row (a run card) keeps the thread's gap; one that renders nothing takes no room.
  if (ownEvent !== undefined) return <li className="empty:hidden">{ownEvent}</li>;
  if (payload.role === "event") {
    // A run of events sits close, its mark on the first, as tool steps do.
    return (
      <li className={cn(!first && "-mt-2")}>
        <EventLine payload={payload} id={id} first={first} />
      </li>
    );
  }
  if (payload.role === "tool") {
    // A tool step's row rises by itself (the action line, a card). A run of steps sits close, as one group.
    return (
      <li className={cn(!first && "-mt-2")}>
        {renderTool?.(payload, id, first) ?? (
          <ToolStep id={id} first={first}>
            <ToolLine payload={payload} />
          </ToolStep>
        )}
      </li>
    );
  }
  if (payload.role === "user") {
    // A turn starts with the person's message: the gap before it is the thread's turn gap.
    return (
      <li className={cn("mt-3 first:mt-0", rise)}>
        <UserBubble text={payload.text ?? ""} />
      </li>
    );
  }
  return (
    <li className={cn("mr-8", rise)}>
      {payload.text ? <AgentMarkdown text={payload.text} /> : <p className="text-lead text-ink">(no answer)</p>}
    </li>
  );
}

/** An event's line: the shared action line, its mark still, on the first of a run of events. */
export function EventLine({ payload, id, first }: { payload: MessagePayload; id: string; first: boolean }) {
  return <ActionLine label={<EventWords payload={payload} />} live={false} status={false} mark={first} arrivalId={id} />;
}

/**
 * A task of the chat's project started or finished: its kind's words, then
 * the task's name as a link; a finished one ends with the way to its result.
 * From md up the line holds one line, the name truncating as a task row's
 * does; on a phone it wraps, as there is no room to truncate into.
 */
function EventWords({ payload }: { payload: MessagePayload }) {
  const taskId = payload.task_id ?? "";
  if (taskId === "" || (payload.event !== "task_started" && payload.event !== "task_ready")) return <>{payload.text ?? ""}</>;
  const walk = readyWalk(payload.capability);
  const ready = payload.event === "task_ready";
  // Spaces between the parts for the phone's running line; a flex row drops them.
  return (
    <span className="md:flex md:min-w-0 md:items-baseline md:gap-x-1">
      <span className="md:shrink-0">{ready ? READY_WORDS[walk] : `Started ${kindInSentence(payload.capability)}`}:</span>{" "}
      <Link to={`/tasks/${taskId}`} className={cn(PROSE_LINK_CLASS, "md:min-w-0 md:truncate")}>
        {payload.name ?? ""}
      </Link>
      {ready && (
        <>
          {" "}
          <span aria-hidden="true" className="md:shrink-0">
            ·
          </span>{" "}
          <Link to={resultHref(taskId, walk)} className={cn(LINK_CLASS, "whitespace-nowrap md:shrink-0")}>
            Read it →
          </Link>
        </>
      )}
    </span>
  );
}
