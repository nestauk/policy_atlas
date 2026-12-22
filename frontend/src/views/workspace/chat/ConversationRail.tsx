import type { ReactNode } from "react";

import { COPY } from "../../../lib/vocabulary";
import { scrub } from "../../../lib/scrub";
import { cn } from "../../../ui/brand/cn";
import { FoldMarkIcon } from "../../../ui/brand/FoldMarkIcon";
import { Tooltip, TooltipProvider } from "../../../ui/radix/Tooltip";
import { ChatIcon, PanelIcon, PlusIcon, iconButtonClass } from "../../../ui/brand/icons";

const RAIL_BUTTON = iconButtonClass("chrome");

/** The Task Agent's mark in the rail: the still fold mark, always.*/
const RAIL_MARK_SIZE = 11;

/** How many recent chats the rail marks. */
export const RAIL_RECENT = 4;

/** Icon buttons name themselves on hover this fast (the
 *  browser's own `title` delay is too slow to be useful). */
export const RAIL_TOOLTIP_DELAY_MS = 150;

/** Rail and overlay tooltips originate from the left edge, so they carry the
 *  system's 2px blue leading rule; tooltips in running text do not. */
export const RAIL_TOOLTIP_CLASS = "border-l-2 border-l-blue";

/** One recent chat on the rail. */
export type RailChat = { id: string; title: string };

/** An icon-only rail button: the label is its accessible name and its quick
 *  tooltip. Disabled buttons still explain themselves (the tooltip wraps a
 *  span so the pointer reaches it). */
function RailButton({
  label,
  tip = label,
  disabled = false,
  current = false,
  onClick,
  children,
  ...aria
}: {
  label: string;
  /** The tooltip, when it should say more than the name (a disabled reason);
   *  `null` for none (the toggle's icon is self-evident — owner). */
  tip?: string | null;
  disabled?: boolean;
  current?: boolean;
  onClick: () => void;
  children: ReactNode;
  "aria-expanded"?: boolean;
}) {
  const button = (
    <button
      type="button"
      aria-label={label}
      aria-current={current ? "true" : undefined}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        RAIL_BUTTON,
        current && "bg-blue-tint text-navy hover:bg-blue-tint",
      )}
      {...aria}
    >
      {children}
    </button>
  );
  if (tip === null) return button;
  return (
    <Tooltip content={tip} side="right" className={RAIL_TOOLTIP_CLASS}>
      {disabled ? <span className="inline-flex">{button}</span> : button}
    </Tooltip>
  );
}

/** The slim conversation rail: one object on every task tab.
 *  On the Agent tab it is the sidebar shut; on the other tabs
 *  it is the Agent overlay shut — the toggle expands into whichever the tab
 *  has. It carries the toggle, New chat, the Task Agent and the most recent
 *  chats (one bubble each, the title as tooltip).
 *
 * Args:
 *   props: `toggleLabel` names what the toggle opens ("Show chats" on the
 *     Agent tab, "Open the Agent" elsewhere); `expanded` is the toggle's
 *     `aria-expanded`; `toggleDisabled` holds it until the data it needs has
 *     resolved; `onTaskAgent` marks the Task Agent as current; `recent` and
 *     `currentId` are the chat marks and the one on show; `className` sets
 *     the rail's geometry (a column, or a bar that becomes a column at `lg`).
 *     The Task Agent's mark is the still fold mark named "Task Agent", with
 *     no run status or timer (the run status bar and the trace
 *     carry the run).
 */
export function ConversationRail({
  toggleLabel,
  expanded,
  toggleDisabled = false,
  onToggle,
  onNewChat,
  chatsEnabled = false,
  onTaskAgent = false,
  onSelectTaskAgent,
  recent = [],
  currentId = null,
  onSelectChat,
  className,
}: {
  toggleLabel: string;
  expanded: boolean;
  toggleDisabled?: boolean;
  onToggle: () => void;
  /** Absent where the tab has no New chat (a Labs task's one chat). */
  onNewChat?: () => void;
  chatsEnabled?: boolean;
  onTaskAgent?: boolean;
  /** Absent where the task has no Task Agent (a Labs task). */
  onSelectTaskAgent?: () => void;
  recent?: readonly RailChat[];
  currentId?: string | null;
  onSelectChat?: (conversationId: string) => void;
  className?: string;
}) {
  return (
    <TooltipProvider delayDuration={RAIL_TOOLTIP_DELAY_MS}>
      <aside
        aria-label="Chats"
        className={cn("flex shrink-0 items-center gap-1 border-line bg-paper-2", className)}
      >
        <RailButton label={toggleLabel} tip="Open sidebar" aria-expanded={expanded} disabled={toggleDisabled} onClick={onToggle}>
          <PanelIcon />
        </RailButton>
        {onNewChat !== undefined && (
          <RailButton
            label={COPY.newChat}
            tip={chatsEnabled ? COPY.newChat : COPY.newChatUnavailable}
            disabled={!chatsEnabled}
            onClick={onNewChat}
          >
            <PlusIcon />
          </RailButton>
        )}
        {onSelectTaskAgent !== undefined && (
          <RailButton label={COPY.taskAgent} current={onTaskAgent} onClick={onSelectTaskAgent}>
            <FoldMarkIcon size={RAIL_MARK_SIZE} />
          </RailButton>
        )}
        {recent.map((chat) => (
          <RailButton
            key={chat.id}
            label={scrub(chat.title)}
            current={chat.id === currentId}
            onClick={() => onSelectChat?.(chat.id)}
          >
            <ChatIcon />
          </RailButton>
        ))}
      </aside>
    </TooltipProvider>
  );
}
