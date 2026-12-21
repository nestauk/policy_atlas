import { Link, useParams } from "react-router";

import { capabilityLabel } from "../../../lib/capabilities";
import { useDocumentTitle } from "../../../lib/title";
import { buttonVariants } from "../../../ui/brand/Button";
import { ListError } from "../../../ui/brand/list/ListStates";
import { ChatThread, ToolLine, type MessagePayload } from "./ChatThread";
import { useHomeChat, useSendHomeChat } from "./homeChats";

/** Where a suggestion's button goes: the New form for its kind, filled in. */
export function suggestionHref(suggestion: NonNullable<MessagePayload["suggestion"]>): string {
  const params = new URLSearchParams({ capability: suggestion.capability, question: suggestion.question });
  if (suggestion.from_task_id) params.set("from", suggestion.from_task_id);
  return `/new?${params.toString()}`;
}

/**
 * A task the agent suggests: its kind, its question and a button to the New
 * form filled in with them. Nothing starts until the person presses it and
 * then starts the task there.
 */
function SuggestionCard({ suggestion }: { suggestion: NonNullable<MessagePayload["suggestion"]> }) {
  const name = capabilityLabel(suggestion.capability);
  return (
    <div className="my-1 border border-line bg-paper px-4 py-3">
      <p className="text-meta font-semibold text-navy">{name}</p>
      <p className="mt-1 max-w-[44em] text-body text-ink">{suggestion.question}</p>
      <Link to={suggestionHref(suggestion)} className={`${buttonVariants({ variant: "primary", size: "sm" })} mt-3`}>
        Start {name.charAt(0).toLowerCase() + name.slice(1)}
      </Link>
    </div>
  );
}

/** A Policy Agent chat started on the New page: the conversation and the next message. */
export function ChatView() {
  const { chatId = "" } = useParams();
  const chat = useHomeChat(chatId);
  const send = useSendHomeChat(chatId);
  useDocumentTitle(chat.data?.chat.title, "Policy Agent");

  return (
    <main className="mx-auto flex max-w-[1180px] justify-center px-6 pt-11 pb-9 max-md:px-4 max-md:py-6">
      <div className="w-full max-w-[50vw] min-w-0 max-md:max-w-full">
        {chat.isPending ? (
          <p className="text-meta text-grey">Loading…</p>
        ) : chat.isError ? (
          <ListError actionLabel="Try again" onRetry={() => void chat.refetch()}>
            The chat couldn't be loaded.
          </ListError>
        ) : (
          <>
            <h1 className="mb-6 text-title font-extrabold tracking-[-0.5px] text-navy text-pretty">
              {chat.data.chat.title ?? "Policy Agent"}
            </h1>
            <ChatThread
              chatId={chatId}
              messages={chat.data.messages}
              turn={chat.data.runs.at(-1)}
              sending={send.isPending}
              error={send.error}
              onSend={(text, clear) => send.mutate(text, { onSuccess: clear })}
              renderTool={(payload) =>
                payload.operation === "suggest_task" && payload.suggestion ? (
                  <SuggestionCard suggestion={payload.suggestion} />
                ) : (
                  <ToolLine payload={payload} />
                )
              }
            />
          </>
        )}
      </div>
    </main>
  );
}
