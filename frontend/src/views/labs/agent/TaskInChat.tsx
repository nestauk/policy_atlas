import { useNavigate } from "react-router";

import type { components } from "../../../api/gen/types";
import { useCheckIns, usePlan, useRuns } from "../../../api/queries";
import { actionFailedNotice } from "../../../lib/errors";
import { isLabsKind } from "../../../lib/capabilities";
import { RunStreamProvider, useRunStream, useTaskAgentTranscript, type TaskAgentThreadTurn } from "../../../store";
import { usePlanEdits } from "../../../store/planEdits";
import { isEnded, runInProgress } from "../../../ui/brand/taskStatus";
import { PLAN_OPEN_STATE } from "../../planPanel";
import { statusRun } from "../../scopingActivity";
import { ActionLine } from "../../workspace/ActionLine";
import { AnsweredCheckIn } from "../../workspace/AnsweredCheckIn";
import { CheckInCard, SettledGateCard } from "../../workspace/CheckInCard";
import { BASELINE_GATE_KIND } from "../../workspace/checkInPresentation";
import { useLiveTrace } from "../../workspace/liveTrace";
import { derivePartStates, PartCard, planSteps, settledSummary } from "../../workspace/PartCard";
import { PlanCard } from "../../workspace/PlanCard";
import { PastRunLine } from "../../workspace/RunTrace";
import { baselineGateInput, QuickReplies } from "../../workspace/TaskAgentPane";

type Task = components["schemas"]["TaskOut"];

/** The Agent tab's page size: the same reads, so the two share one cache. */
const PAGE_SIZE = 200;

/** What the chat says while the Task Agent answers a turn it has no words for yet. */
export const TASK_AGENT_WORKING = "The Task Agent is working…";

/** Whether a task plans and runs with the Task Agent (every kind but the Labs kinds). */
export function hasTaskAgent(capability: string | null | undefined): boolean {
  return capability != null && capability !== "" && !isLabsKind(capability);
}

/**
 * A Task Agent task's place in the Policy Agent chat, under its "Started"
 * line: whatever it waits on the person for, with the Agent tab's own cards
 * and controls (the planner's decisions, its question, the ready plan, a
 * check-in, the baseline gate), and its run card. An answer goes to the task
 * as the Agent tab sends it, and the Agent tab keeps the record. A task that
 * has not ended opens its own run stream; a finished one shows its last run
 * from the runs read.
 *
 * Args:
 *   task: The task, as the project's task list reads it.
 *   compact: The chat sits in the sidebar: the check-in card at its
 *     reduced width.
 */
export function TaskInChat({ task, compact }: { task: Task; compact: boolean }) {
  const live = !isEnded(statusRun(task)?.status) && task.status !== "archived";
  return (
    <RunStreamProvider taskId={task.task_id} connect={live}>
      <TaskCards task={task} compact={compact} />
    </RunStreamProvider>
  );
}

function TaskCards({ task, compact }: { task: Task; compact: boolean }) {
  const taskId = task.task_id;
  const stream = useRunStream(taskId);
  const isOwner = task.is_owner !== false;
  const isToc = task.capability === "theory_of_change";
  const navigate = useNavigate();
  const openPlan = () => void navigate(`/tasks/${taskId}`, { state: PLAN_OPEN_STATE });
  const transcript = useTaskAgentTranscript(taskId, { page_size: PAGE_SIZE });
  const plan = usePlan(taskId);
  const runs = useRuns(taskId, { page_size: PAGE_SIZE });
  const checkIns = useCheckIns(taskId, "all");
  // Plan edits kept on the task apply when the run starts here too.
  const [overlay, setOverlay] = usePlanEdits(taskId);
  const threadRuns = runs.data?.data ?? [];
  const capability = plan.data?.capability ?? task.capability;
  const { liveTrace, tocChain, hasFindings } = useLiveTrace({
    taskId,
    stream,
    isOwner,
    capability,
    isToc,
    runs: threadRuns,
    onSeePlan: openPlan,
  });

  const runActive = runInProgress(stream.run?.status ?? statusRun(task)?.status);
  // The planner's cards until the first run starts; then the run's.
  const planning = stream.run === null && statusRun(task) == null && threadRuns.length === 0;

  // The transcript as the Agent tab reads it: a turn on its way stands in
  // for its stored row, and a card settles on the choice at once.
  const inFlight = new Set(transcript.optimisticTurns.map((turn) => turn.clientTurnId));
  const turns = ((transcript.data?.data ?? []) as TaskAgentThreadTurn[]).filter((turn) => !inFlight.has(turn.client_turn_id));
  const partStates = derivePartStates(
    turns,
    transcript.optimisticTurns.filter((turn) => turn.status !== "failed").map((turn) => turn.userMessage),
  );
  const steps = planSteps(capability ?? turns.at(-1)?.capability, turns, partStates);
  const disabled = runActive || transcript.isSubmitting || !isOwner;
  const send = (message: string) => {
    if (disabled) return;
    void transcript.send({ message, clientTurnId: crypto.randomUUID() }).catch(() => undefined);
  };
  // Each part's newest proposal: settled ones as their one line, the open one whole.
  const parts = turns.flatMap((turn) => {
    const state = partStates.get(turn.turn_index);
    return turn.part != null && state?.live === true ? [{ turn, part: turn.part, state }] : [];
  });
  const last = turns.at(-1);
  const asking =
    isOwner && transcript.optimisticTurns.length === 0 && last?.status === "completed" && last.part == null && (last.suggestions ?? []).length > 0
      ? last
      : null;
  const working = transcript.optimisticTurns.find((turn) => turn.status === "pending");
  const failed = transcript.optimisticTurns.find((turn) => turn.status === "failed");
  const answering = working !== undefined || (transcript.optimisticTurns.length === 0 && last?.status === "pending");

  // The baseline gate: its card while it waits, the decision once made.
  const gate = baselineGateInput(stream, checkIns.data?.data ?? [], plan.data?.version ?? null);
  const gateLabel =
    gate === null
      ? null
      : (gate.decision?.label ??
        turns.find((turn) => turn.kind === "decision" && turn.decision?.check_in_id === gate.checkIn.check_in_id)?.decision?.label ??
        null);
  const gateCard =
    gate !== null && gate.checkIn.status === "pending" && gateLabel === null ? (
      <CheckInCard taskId={taskId} checkIn={gate.checkIn} stages={stream.stages} isOwner={isOwner} compact={compact} />
    ) : null;
  const gateSettled = gate !== null && gateLabel !== null ? <SettledGateCard label={gateLabel} /> : null;
  const answered = stream.decisions.filter((decision) => decision.checkInId !== gate?.checkIn.check_in_id);

  // The run card: the stream's run, live; else the last run, settled.
  const latest = [...threadRuns]
    .filter((run) => run.parent_capability_run_id == null)
    .sort((left, right) => left.started_at.localeCompare(right.started_at))
    .at(-1);
  const runCard =
    liveTrace ??
    (latest === undefined ? null : (
      <PastRunLine
        run={latest}
        leadRun={tocChain.leadOf.get(latest.capability_run_id) ?? null}
        taskId={taskId}
        capability={capability}
        hasFindings={hasFindings}
      />
    ));

  return (
    <div role="group" aria-label={task.name} className="flex flex-col gap-3 empty:hidden">
      {planning &&
        parts.map(({ turn, part, state }) => (
          <PartCard
            key={`part-${turn.client_turn_id}`}
            arrivalId={`part:${turn.client_turn_id}`}
            part={part}
            partName={steps.find((step) => step.id === part.id)?.name}
            state={state}
            disabled={disabled}
            steps={steps}
            summary={settledSummary(part, state, plan.data?.plan, plan.data?.scoping)}
            onSend={send}
          />
        ))}
      {planning && asking !== null && (
        <QuickReplies
          arrivalId={`suggestions:${asking.client_turn_id}`}
          question={asking.question ?? null}
          suggestions={asking.suggestions ?? []}
          onSend={send}
        />
      )}
      {planning && answering && (
        <ActionLine label={working?.progressLabel ?? TASK_AGENT_WORKING} live arrivalId={`working:${taskId}`} />
      )}
      {planning && failed !== undefined && (
        <p role="alert" className="text-body text-red-deep">
          {actionFailedNotice(
            { code: failed.errorCode, status: failed.errorStatus },
            "That turn couldn't be processed. Your draft so far is unchanged.",
          )}
        </p>
      )}
      {planning && (
        <PlanCard
          taskId={taskId}
          runActive={runActive}
          streaming={transcript.isSubmitting}
          isOwner={isOwner}
          onReviewPlan={openPlan}
          overlay={overlay}
          onOverlayApplied={() => setOverlay({})}
          onDiscardOverlay={() => setOverlay({})}
        />
      )}
      {gateSettled}
      {runCard}
      {answered.map((decision) => (
        <AnsweredCheckIn
          key={decision.checkInId}
          decision={decision}
          checkIn={checkIns.data?.data.find((checkIn) => checkIn.check_in_id === decision.checkInId)}
          stages={stream.stages}
        />
      ))}
      {gateCard}
      {stream.pendingCheckIn !== null && stream.pendingCheckIn.kind !== BASELINE_GATE_KIND && (
        <CheckInCard
          key={stream.pendingCheckIn.check_in_id}
          taskId={taskId}
          checkIn={stream.pendingCheckIn}
          stages={stream.stages}
          isOwner={isOwner}
          compact={compact}
        />
      )}
    </div>
  );
}
