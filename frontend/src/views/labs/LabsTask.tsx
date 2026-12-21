import type { ReactNode } from "react";
import { useParams } from "react-router";

import { useTask } from "../../api/queries";
import { isLabsKind, type LabsCapabilityKey } from "../../lib/capabilities";
import { useDocumentTitle } from "../../lib/title";
import { LIFECYCLE_LABELS } from "../../lib/vocabulary";
import { LIFECYCLE_PAGE_CLASS } from "../listPageChrome";
import { AgentPanel } from "./agent/AgentPanel";
import { ProposalsPanel } from "./collab/ProposalsPanel";
import { ExpertsPanel } from "./experts/ExpertsPanel";
import { useLabsObjects } from "./labsApi";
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

/** A Labs task's Agent tab: the Policy Agent on this task. */
export function LabsAgentTab() {
  const task = useTask(useParams().taskId ?? "");
  useDocumentTitle(task.data?.name, LIFECYCLE_LABELS.agent);
  // At least the pane's height, as History is: the footer starts below the first screen.
  return (
    <main aria-labelledby="labs-agent-heading" className={`${LIFECYCLE_PAGE_CLASS} min-h-full py-8`}>
      <h1 id="labs-agent-heading" className="sr-only">
        {LIFECYCLE_LABELS.agent}
      </h1>
      <AgentPanel />
    </main>
  );
}

const KIND_PANEL: Record<LabsCapabilityKey, ReactNode> = {
  critical_review: <ReviewPanel />,
  stakeholder_mapping: <ExpertsPanel />,
  value_for_money: <ValueModelsPanel />,
};

/**
 * A Labs task's Result tab: the kind's own panel, with the changes agents
 * proposed above it while any wait for the person.
 */
export function LabsResultTab() {
  const taskId = useParams().taskId ?? "";
  const task = useTask(taskId);
  const proposals = useLabsObjects(taskId, "proposal");
  useDocumentTitle(task.data?.name, LIFECYCLE_LABELS.result);
  const kind = task.data?.capability;
  if (!isLabsKind(kind)) return null;
  const waiting = (proposals.data ?? []).some((row) => row.status === "pending");
  return (
    <main aria-labelledby="labs-result-heading" className={`${LIFECYCLE_PAGE_CLASS} flex min-h-full flex-col gap-10 py-8`}>
      <h1 id="labs-result-heading" className="sr-only">
        {LIFECYCLE_LABELS.result}
      </h1>
      {waiting && (
        <section aria-labelledby="labs-proposals">
          <h2 id="labs-proposals" className="mb-3 text-lead font-semibold text-navy">
            Proposals
          </h2>
          <ProposalsPanel />
        </section>
      )}
      <div>{KIND_PANEL[kind]}</div>
    </main>
  );
}
