import { Link } from "react-router";

import { COPY } from "../../../lib/vocabulary";
import { PanelCloseIcon, ExpandIcon, iconButtonClass } from "../../../ui/brand/icons";
import { Tooltip, TooltipProvider } from "../../../ui/radix/Tooltip";
import { ChangingText } from "../../workspace/ChangingText";
import { ConversationRail, RAIL_RECENT, RAIL_TOOLTIP_CLASS, RAIL_TOOLTIP_DELAY_MS } from "../../workspace/chat/ConversationRail";
import { DRAFT_CHAT_ID, useActiveConversation } from "../../workspace/chat/conversationState";
import { usePanelWidth } from "../../workspace/usePanelWidth";
import { useLabsObjects } from "../labsApi";
import { AgentPanel, isProgress } from "./AgentPanel";
import { HomeChatPane } from "./ChatView";
import { CHAT_LABEL, useHomeChat, useTaskHomeChat } from "./homeChats";

const HEADER_BUTTON = iconButtonClass("chrome");

/**
 * The Policy Agent beside a Labs task's tabs: the Agent overlay of the other
 * capabilities, on the same rail, at the same width and in the same place,
 * holding the Agent tab's own conversation.
 *
 * Open exactly when the address carries `?chat=<id>` (`?chat=new` before the
 * task has a chat; the first message starts it). Shut, it is the slim rail:
 * its toggle opens the newest chat, and each recent chat has its mark.
 * Hidden below md, where the bottom bar's Agent tab is the way in.
 *
 * A task started from a Policy Agent chat holds that chat instead: the one
 * home, its name leading to the chat's own page, the agent told which task
 * the person is looking at.
 *
 * Args:
 *   taskId: The Labs task.
 *
 * Returns:
 *   The open panel beside the view, or the rail when closed.
 */
export function LabsChatSidePanel({ taskId }: { taskId: string }) {
  const { activeConversationId, setActiveConversation } = useActiveConversation();
  const panel = usePanelWidth({ label: "Resize the chat panel", initial: 416 });
  const chats = useLabsObjects(taskId, "chat");
  const own = (chats.data ?? []).filter((row) => !isProgress(row));
  const homeChatId = useTaskHomeChat(taskId);
  const home = useHomeChat(homeChatId ?? "");
  const homeTitle = home.data?.chat.title ?? CHAT_LABEL;

  if (activeConversationId === null)
    return (
      <ConversationRail
        toggleLabel={COPY.openAgent}
        expanded={false}
        toggleDisabled={homeChatId === undefined || (homeChatId === null && !chats.isSuccess)}
        onToggle={() => setActiveConversation(homeChatId ?? own[0]?.id ?? DRAFT_CHAT_ID)}
        recent={
          homeChatId
            ? [{ id: homeChatId, title: homeTitle }]
            : own.slice(0, RAIL_RECENT).map((row) => ({ id: row.id, title: row.title ?? COPY.newChat }))
        }
        onSelectChat={setActiveConversation}
        className="h-full w-12 flex-col border-r py-2 max-md:hidden"
      />
    );

  const draft = activeConversationId === DRAFT_CHAT_ID;
  const title = homeChatId
    ? homeTitle
    : ((draft ? undefined : own.find((row) => row.id === activeConversationId)?.title) ?? "Policy Agent");
  // The name leads to the chat's full-width home: the chat's page, else the Agent tab.
  const nameLink = homeChatId
    ? { to: `/chats/${homeChatId}`, label: "Open the chat" }
    : {
        to: draft ? `/tasks/${taskId}` : `/tasks/${taskId}?chat=${encodeURIComponent(activeConversationId)}`,
        label: "View in Agent tab",
      };
  return (
    <aside
      aria-label={COPY.agentAriaLabel}
      style={{ width: panel.width }}
      className="relative flex h-full min-h-0 shrink-0 flex-col overflow-hidden border-r border-line bg-paper max-md:hidden"
    >
      <div
        {...panel.separatorProps}
        className="absolute inset-y-0 -right-1 z-10 hidden w-2 cursor-col-resize hover:bg-blue-tint focus-visible:bg-blue-tint lg:block"
      />
      <TooltipProvider delayDuration={RAIL_TOOLTIP_DELAY_MS}>
        <div className="flex shrink-0 items-center gap-1 border-b border-line bg-paper-2 px-2 py-1.5">
          <Tooltip content={nameLink.label} side="bottom" className={RAIL_TOOLTIP_CLASS}>
            <Link
              to={nameLink.to}
              aria-label={`${nameLink.label}: ${title}`}
              className="group/name flex min-w-0 flex-1 items-center gap-2 px-1 text-meta font-semibold text-navy hover:underline"
            >
              <ChangingText key={homeChatId ?? activeConversationId} text={title} testIdPrefix="chat-title" />
              <ExpandIcon
                size={13}
                className="shrink-0 text-grey opacity-0 transition-opacity duration-150 group-hover/name:opacity-100 group-focus-visible/name:opacity-100"
              />
            </Link>
          </Tooltip>
          <Tooltip content="Close sidebar" side="bottom" className={RAIL_TOOLTIP_CLASS}>
            <button type="button" aria-label="Close sidebar" onClick={() => setActiveConversation(null)} className={HEADER_BUTTON}>
              <PanelCloseIcon />
            </button>
          </Tooltip>
        </div>
      </TooltipProvider>
      {/* `compact-pane`: Lead text reads at Body size in the sidebar, as the Task Agent's does. */}
      <div className="compact-pane flex min-h-0 flex-1 flex-col">
        {homeChatId === undefined ? null : homeChatId ? (
          <HomeChatPane chatId={homeChatId} viewingTaskId={taskId} inSidebar />
        ) : (
          <AgentPanel inSidebar />
        )}
      </div>
    </aside>
  );
}
