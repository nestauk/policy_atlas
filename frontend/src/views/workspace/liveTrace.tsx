import { useCancelRun } from "../../api/mutations";
import { useFunnel, useTask } from "../../api/queries";
import { actionFailedNotice } from "../../lib/errors";
import { useNow } from "../../lib/freshness";
import type { RunStreamState, TaskAgentThreadRun } from "../../store";
import { hasResult, runInProgress } from "../../ui/brand/taskStatus";
import { RunTrace } from "./RunTrace";
import { runRead, threadRunStages, WAITING_LINE_AFTER_MS, waitingReasonSentence } from "./runProgress";
import { joinTocWalks, pendingLead, waitsForCheck } from "./tocWalks";

/**
 * A task's live run card, as the Task Agent shows it: the run trace for the
 * stream's run, with the owner's Stop, the waiting line and, for a theory of
 * change, the draft and its check as one card. The Agent tab and the Policy
 * Agent chat both build it here, so the two show the same card.
 *
 * Args:
 *   taskId: The task.
 *   stream: The task's run stream.
 *   isOwner: Whether the reader owns the task (Stop is the owner's).
 *   capability: The task's kind, for the trace's words.
 *   isToc: Whether the task is a theory of change.
 *   runs: The task's runs, as the runs read lists them.
 *   onSeePlan: Opens the task's plan.
 *
 * Returns:
 *   `liveTrace` (null with no run on the stream), the theory of change's
 *   chain and the live card's lead draft, and whether the task has
 *   findings (for a done step's link).
 */
export function useLiveTrace({
  taskId,
  stream,
  isOwner,
  capability,
  isToc,
  runs,
  onSeePlan,
}: {
  taskId: string;
  stream: RunStreamState;
  isOwner: boolean;
  capability: string | null | undefined;
  isToc: boolean;
  runs: TaskAgentThreadRun[];
  onSeePlan?: () => void;
}) {
  const taskQuery = useTask(taskId);
  const funnel = useFunnel(taskId);
  const liveRunId = stream.run?.id;
  // The live walk's own purpose, once the walk list has it —
  // an added option's search is not the baseline.
  const liveRunPurpose = runs.find((run) => run.capability_run_id === liveRunId)?.purpose ?? null;
  const hasFindings = typeof funnel.data?.findings === "number" && funnel.data.findings > 0;

  // A theory of change's automatic chain is one card:
  // a check the server started after a draft draws the draft's rows
  // first and runs one timer from the draft's start; the draft gets no card
  // of its own. Between the two walks the card stays "Running".
  const tocChain = joinTocWalks(isToc ? runs : []);
  const liveRead = runs.find((run) => run.capability_run_id === liveRunId);
  const liveLead = isToc
    ? liveRunId !== undefined
      ? (tocChain.leadOf.get(liveRunId) ?? pendingLead(runs, stream.run, tocChain))
      : null
    : null;
  const nowMs = useNow(isToc && stream.run !== null && hasResult(stream.run.status));
  const holding =
    isToc &&
    waitsForCheck(stream.run, stream.stages, liveRead?.toc_walk, liveRunId !== undefined && tocChain.joined.has(liveRunId), nowMs);

  // Stop, for the owner, until a stop is asked: a running run then finishes
  // its step, and the trace and the run status bar say so. The run's read
  // says whether a stop was asked and why the run ended, in every tab.
  const cancel = useCancelRun(taskId);
  const liveRunRead = runRead(taskQuery.data, liveRunId);
  const stopAsked = liveRunRead?.stop_requested === true;
  const stop =
    isOwner && liveRunId !== undefined && runInProgress(stream.run?.status) && !stopAsked
      ? {
          onStop: () => cancel.mutate(liveRunId),
          busy: cancel.isPending,
          notice: cancel.isError ? actionFailedNotice(cancel.error, "The run could not be stopped. Try again.") : null,
        }
      : undefined;
  // Why the run waits, once it has waited as long as the run status bar
  // waits before it says so.
  const waiting = stream.run?.status === "queued";
  const waitedMs = useNow(waiting) - Date.parse(stream.run?.queuedAt ?? stream.run?.startedAt ?? "");
  const waitingReason =
    waiting && waitedMs >= WAITING_LINE_AFTER_MS ? waitingReasonSentence(liveRunRead?.waiting_reason) : null;

  // The run trace: the one place the live run shows.
  const liveTrace =
    stream.run === null ? null : (
      <RunTrace
        taskId={taskId}
        status={holding ? "running" : stream.run.status}
        stages={liveLead !== null ? [...threadRunStages(liveLead), ...stream.stages] : stream.stages}
        liveness={stream.liveness}
        plan={stream.plan?.plan}
        startedAt={liveLead?.started_at ?? stream.run.startedAt}
        endedAt={holding ? undefined : stream.run.endedAt}
        pausedAt={stream.run.pausedAt}
        pausedMs={stream.run.pausedMs}
        hasFindings={hasFindings}
        capability={capability}
        purpose={liveRunPurpose}
        tocWalk={liveRead?.toc_walk ?? (liveLead !== null ? "check" : null)}
        isOwner={isOwner}
        ownerName={taskQuery.data?.owner_display ?? null}
        checkInWaiting={stream.pendingCheckIn !== null}
        onSeePlan={onSeePlan}
        streamOpen={stream.connectionStatus === "connected"}
        awaitingShortlistReview={taskQuery.data?.awaiting_shortlist_review === true}
        stop={stop}
        stopping={stopAsked && stream.run.status === "running"}
        waitingReason={waitingReason}
        stoppedByYou={isOwner && liveRunRead?.end_reason === "cancelled"}
        resumesExhausted={liveRunRead?.end_reason === "resumes_exhausted"}
        resumes={stream.run.resumes}
      />
    );
  return { liveTrace, liveLead, tocChain, hasFindings };
}
