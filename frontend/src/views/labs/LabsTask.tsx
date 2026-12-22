import type { ReactNode } from "react";
import { Link, useLocation, useParams } from "react-router";

import { useTask } from "../../api/queries";
import { isLabsKind, type LabsCapabilityKey } from "../../lib/capabilities";
import { useDocumentTitle } from "../../lib/title";
import { LIFECYCLE_LABELS } from "../../lib/vocabulary";
import { formatCount } from "../../lib/format";
import { StatusMark } from "../../ui/brand/Card";
import { cn } from "../../ui/brand/cn";
import { QUIET_CONTROL_CLASS } from "../../ui/brand/inlineActions";
import { WIDE_PAGE_CLASS } from "../listPageChrome";
import { REPORT_PAGE_CLASS } from "../reportPage";
import { DRAFT_CHAT_ID } from "../workspace/chat/conversationState";
import { AgentPanel, isProgress } from "./agent/AgentPanel";
import { HomeChatPane } from "./agent/ChatView";
import { useTaskHomeChat } from "./agent/homeChats";
import { PROPOSAL_PARAM } from "./agent/ProposalCard";
import { ExpertsPanel } from "./experts/ExpertsPanel";
import { useLabsObjects, type LabsObject } from "./labsApi";
import { ReviewPanel } from "./review/ReviewPanel";
import { ValueModelsPanel } from "./vfm/ValueModelsPanel";

/**
 * A task tab's view by the task's kind: `labs` for a Labs kind, the
 * capability's own view otherwise. Under `LifecycleRoute`, so the task has
 * loaded: a Labs task never mounts the capability's view, whose reads (the
 * Task Agent, runs) do not exist for it.
 */
export function ByTaskKind({ labs, children }: { labs: ReactNode; children: ReactNode }) {
  const task = useTask(useParams().taskId ?? "");
  return <>{isLabsKind(task.data?.capability) ? labs : children}</>;
}

/** A Labs task's Agent tab: the Policy Agent on this task; for a task
 *  started from a Policy Agent chat, that chat. */
export function LabsAgentTab() {
  const taskId = useParams().taskId ?? "";
  const task = useTask(taskId);
  const homeChatId = useTaskHomeChat(taskId);
  useDocumentTitle(task.data?.name, LIFECYCLE_LABELS.agent);
  // The pane's height, as the Task Agent's: the thread scrolls inside it with
  // the composer at its foot, and a scroll past the thread's end shows the footer.
  return (
    <main aria-labelledby="labs-agent-heading" className="flex h-full min-h-0 flex-col bg-paper">
      <h1 id="labs-agent-heading" className="sr-only">
        {LIFECYCLE_LABELS.agent}
      </h1>
      {homeChatId === undefined ? null : homeChatId ? <HomeChatPane chatId={homeChatId} viewingTaskId={taskId} /> : <AgentPanel />}
    </main>
  );
}

/** The kind's panel, and whether it sits on the report's paper. A panel on
 *  the paper carries its own title block and `h1`, as a report does. */
const KIND_PANEL: Record<LabsCapabilityKey, { panel: ReactNode; paper: boolean }> = {
  critical_review: { panel: <ReviewPanel />, paper: false },
  stakeholder_mapping: { panel: <ExpertsPanel />, paper: true },
  value_for_money: { panel: <ValueModelsPanel />, paper: true },
};

/** The paper's width from md up: the longlist's column, which the value
 *  model's diagram and the dossier beside the expert list need. */
const PAPER_WIDTH = "md:max-w-[1180px]";

/**
 * One quiet line while changes agents proposed wait for the person. It
 * opens the chat sidebar at the oldest of them (on a phone, where there is
 * no sidebar, the Agent tab), where each is a card to accept or dismiss.
 */
function WaitingProposals({ taskId, pending }: { taskId: string; pending: LabsObject[] }) {
  const location = useLocation();
  const homeChatId = useTaskHomeChat(taskId);
  const chats = useLabsObjects(taskId, "chat");
  const chatId = homeChatId ?? (chats.data ?? []).find((row) => !isProgress(row))?.id ?? DRAFT_CHAT_ID;
  // Newest first: the oldest is the last.
  const proposalId = pending.at(-1)?.id ?? "";
  const sidebar = new URLSearchParams(location.search);
  sidebar.set("chat", chatId);
  sidebar.set(PROPOSAL_PARAM, proposalId);
  const words =
    pending.length === 1
      ? "1 proposed change waits for your review"
      : `${formatCount(pending.length)} proposed changes wait for your review`;
  return (
    <p className="flex items-center gap-2 text-meta">
      <StatusMark tone="paused" />
      <Link to={`${location.pathname}?${sidebar.toString()}`} className={cn(QUIET_CONTROL_CLASS, "max-md:hidden")}>
        {words}
      </Link>
      <Link to={`/tasks/${taskId}?${PROPOSAL_PARAM}=${encodeURIComponent(proposalId)}`} className={cn(QUIET_CONTROL_CLASS, "md:hidden")}>
        {words}
      </Link>
    </p>
  );
}

/**
 * A Labs task's Result tab: the kind's own panel, with one line over it
 * while changes agents proposed wait for the person. A panel on the paper
 * sits on the ground as the report's page does, flat on a phone.
 */
export function LabsResultTab() {
  const taskId = useParams().taskId ?? "";
  const task = useTask(taskId);
  const proposals = useLabsObjects(taskId, "proposal");
  useDocumentTitle(task.data?.name, LIFECYCLE_LABELS.result);
  const kind = task.data?.capability;
  if (!isLabsKind(kind)) return null;
  const pending = (proposals.data ?? []).filter((row) => row.status === "pending");
  const { panel, paper } = KIND_PANEL[kind];
  const waiting = pending.length > 0 && <WaitingProposals taskId={taskId} pending={pending} />;
  if (paper)
    return (
      <main className="flex min-h-full flex-col px-6 max-md:px-0">
        {waiting && <div className={cn("mx-auto w-full pt-8", PAPER_WIDTH, "max-md:px-4 max-md:pt-4 max-md:pb-3")}>{waiting}</div>}
        <div className={cn(REPORT_PAGE_CLASS, "@container mx-auto w-full", PAPER_WIDTH, waiting && "mt-3")}>{panel}</div>
      </main>
    );
  return (
    // The full content column: a document beside its evidence panel needs the width.
    <main aria-labelledby="labs-result-heading" className={`${WIDE_PAGE_CLASS} flex min-h-full flex-col gap-10 py-8`}>
      <h1 id="labs-result-heading" className="sr-only">
        {LIFECYCLE_LABELS.result}
      </h1>
      <div>
        {waiting && <div className="mb-3">{waiting}</div>}
        {panel}
      </div>
    </main>
  );
}
