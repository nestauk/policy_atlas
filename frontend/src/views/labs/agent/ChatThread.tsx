import { useState, type ReactNode } from "react";

import { cn } from "../../../ui/brand/cn";
import { LIST_FRAME_CLASS } from "../../../ui/brand/list/ListStates";
import { ArrivalProvider, useArrives, useFirstPaintDone } from "../../../ui/motion/arrivals";
import { Composer } from "../../workspace/TaskAgentPane";
import type { LabsObject } from "../labsApi";

/** A chat message row's payload. */
export type MessagePayload = {
  role?: "user" | "assistant" | "tool";
  text?: string;
  operation?: string;
  touched?: { id: string; kind: string } | null;
  suggestion?: { capability: string; question: string; from_task_id?: string | null } | null;
};

/** A tool step's default line: the operation the agent used. */
export function ToolLine({ payload, children }: { payload: MessagePayload; children?: ReactNode }) {
  return (
    <>
      Used <code>{payload.operation}</code>
      {children}
    </>
  );
}

/**
 * One Policy Agent conversation: the messages oldest first (yours, the agent's
 * and its tool steps), a working line while a turn runs, and the composer,
 * held while the agent answers. A message that lands after the first paint
 * rises in.
 *
 * Args:
 *   chatId: The chat, so a switch starts the arrivals afresh.
 *   messages: The chat's messages, oldest first.
 *   turn: The newest run; `running` holds the composer.
 *   sending: A send is in flight.
 *   error: A failed send or action, shown under the thread.
 *   onSend: Sends the text; call `clear` once it is accepted.
 *   renderTool: A tool step's own content; the default is the operation's name.
 */
export function ChatThread({
  chatId,
  messages,
  turn,
  sending,
  error,
  onSend,
  renderTool,
}: {
  chatId: string;
  messages: readonly LabsObject[];
  turn: LabsObject | undefined;
  sending: boolean;
  error: Error | null;
  onSend: (text: string, clear: () => void) => void;
  renderTool?: (payload: MessagePayload) => ReactNode;
}) {
  const [text, setText] = useState("");
  const running = turn?.status === "running" || sending;
  const settled = useFirstPaintDone(true, chatId);
  const submit = () => {
    if (text.trim() === "" || running) return;
    onSend(text.trim(), () => setText(""));
  };

  return (
    <ArrivalProvider settled={settled} scopeKey={chatId}>
      <ol aria-label="Messages" className={cn(LIST_FRAME_CLASS, "flex flex-col")}>
        {messages.length === 0 && <li className="px-4 py-3 text-meta text-grey">No messages yet.</li>}
        {messages.map((row) => (
          <MessageRow key={row.id} id={row.id} payload={row.payload as MessagePayload} renderTool={renderTool} />
        ))}
        {turn?.status === "running" && (
          <li className="px-4 py-3 text-meta text-grey">The agent is working…</li>
        )}
      </ol>
      {turn?.status === "failed" && (
        <p role="alert" className="mt-2 text-body text-red-deep">
          The agent stopped: {String((turn.payload as { error?: string }).error ?? "unknown error")}
        </p>
      )}
      {error !== null && (
        <p role="alert" className="mt-2 text-body text-red-deep">
          {error.message}
        </p>
      )}
      <div className="mt-4">
        <Composer
          id={`agent-message-${chatId}`}
          label="Message the Policy Agent"
          placeholder=""
          value={text}
          onChange={setText}
          onSubmit={submit}
          disabled={running}
          sendDisabled={running}
        />
      </div>
    </ArrivalProvider>
  );
}

function MessageRow({
  id,
  payload,
  renderTool,
}: {
  id: string;
  payload: MessagePayload;
  renderTool?: (payload: MessagePayload) => ReactNode;
}) {
  const arrives = useArrives(id);
  const rise = arrives && "anim-rise";
  if (payload.role === "tool") {
    return (
      <li className={cn("border-b border-line px-4 py-2 text-meta text-grey last:border-b-0", rise)}>
        {renderTool?.(payload) ?? <ToolLine payload={payload} />}
      </li>
    );
  }
  return (
    <li className={cn("border-b border-line px-4 py-3 last:border-b-0", rise)}>
      <p className="text-meta font-semibold text-navy">{payload.role === "user" ? "You" : "Policy Agent"}</p>
      <p className="mt-0.5 max-w-[44em] whitespace-pre-wrap text-body text-ink">{payload.text || "(no answer)"}</p>
    </li>
  );
}
