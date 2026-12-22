import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";

import { Button } from "../../../ui/brand/Button";
import { Card } from "../../../ui/brand/Card";
import { cn } from "../../../ui/brand/cn";
import { LINK_CLASS } from "../../../ui/brand/inlineActions";
import { Arrival } from "../../../ui/motion/arrivals";
import { WAITING_CARD_CLASS } from "../../workspace/CheckInCard";
import { useLabsObject, useLabsObjects, useLabsOp, type LabsObject } from "../labsApi";
import type { Model, Parameter } from "../vfm/engine";
import { fmt } from "../vfm/ValueModelsPanel";
import { ToolLine, ToolStep, type MessagePayload } from "./ChatThread";

/** A `vfm.update` proposal's input: one model, the numbers that change. */
interface VfmPatch {
  id: string;
  patch: {
    id: string;
    value?: number;
    low?: number;
    high?: number;
    assumption?: string;
    source?: { title: string; quote: string };
  }[];
}

/** The address flag that brings a proposal's card into view (`?proposal=<id>`). */
export const PROPOSAL_PARAM = "proposal";

/**
 * One changed number of a cost-benefit model: its label, the value now and the one
 * proposed, the new range when it moves, and what the number now rests on.
 */
function NumberChange({ change, now }: { change: VfmPatch["patch"][number]; now: Parameter | undefined }) {
  const unit = now?.unit ?? "";
  const low = change.low ?? now?.low;
  const high = change.high ?? now?.high;
  return (
    <li className="border-t border-line py-2">
      <p className="text-body font-semibold text-ink">{now?.label ?? change.id}</p>
      {change.value !== undefined && (
        <p className="text-body">
          {now !== undefined && <span className="text-grey">{fmt(now.value, unit)} → </span>}
          <span className="font-semibold text-navy">{fmt(change.value, unit)}</span>
        </p>
      )}
      {(change.low !== undefined || change.high !== undefined) && low !== undefined && high !== undefined && (
        <p className="text-meta text-grey">
          Plausible range: {fmt(low, unit)} to {fmt(high, unit)}.
        </p>
      )}
      {change.source ? (
        <div className="mt-1 max-w-prose-measure text-body">
          <p className="text-grey">
            <b className="font-semibold text-navy">From a publication.</b> {change.source.title}
          </p>
          <blockquote className="italic text-ink">“{change.source.quote}”</blockquote>
        </div>
      ) : (
        change.assumption && (
          <p className="mt-1 max-w-prose-measure text-body text-grey">
            <b className="font-semibold text-navy">Our assumption.</b> {change.assumption}
          </p>
        )
      )}
    </li>
  );
}

/** A cost-benefit model's proposed numbers, each a row. */
function VfmChanges({ taskId, vfm }: { taskId: string; vfm: VfmPatch }) {
  const models = useLabsObjects(taskId, "value_model");
  const model = (models.data ?? []).find((row) => row.id === vfm.id)?.payload as unknown as Model | undefined;
  return (
    <>
      <p className="max-w-prose-measure text-body font-semibold text-navy">
        {vfm.patch.length === 1 ? "Proposed change to this cost-benefit model" : "Proposed changes to this cost-benefit model"}
      </p>
      <ul className="mt-2">
        {vfm.patch.map((change) => (
          <NumberChange key={change.id} change={change} now={model?.parameters.find((p) => p.id === change.id)} />
        ))}
      </ul>
    </>
  );
}

/**
 * A change an agent proposed on a task, waiting for the person, in the
 * chat: for a cost-benefit model each changed number as a row (the theory of
 * change's suggestion rows, inline), otherwise its summary; then Accept and
 * Dismiss. A press settles the card at once, before the server answers: it
 * folds to `settled`'s line (or away), and comes back with the error if the
 * server refuses. Comes into view when the address names it.
 *
 * Args:
 *   taskId: The task the proposal is on.
 *   proposal: The pending proposal.
 *   words: The tool step's own words, shown under a proposal that has no rows.
 *   settled: What stands in the card's place once the person chose.
 */
export function ProposalCard({
  taskId,
  proposal,
  words,
  settled,
}: {
  taskId: string;
  proposal: LabsObject;
  words?: ReactNode;
  settled?: (status: "accepted" | "dismissed") => ReactNode;
}) {
  const accept = useLabsOp(taskId, "accept_proposal");
  const dismiss = useLabsOp(taskId, "dismiss_proposal");
  const [chosen, setChosen] = useState<"accepted" | "dismissed" | null>(null);
  const choose = (op: typeof accept, status: "accepted" | "dismissed") => {
    setChosen(status);
    op.mutate({ id: proposal.id }, { onError: () => setChosen(null) });
  };
  const payload = proposal.payload as { operation?: string; summary?: string; input?: unknown };
  const vfm = payload.operation === "vfm.update" ? (payload.input as VfmPatch) : null;
  const busy = accept.isPending || dismiss.isPending;
  const failed = accept.error ?? dismiss.error;

  const ref = useRef<HTMLDivElement>(null);
  const [params] = useSearchParams();
  const wanted = params.get(PROPOSAL_PARAM) === proposal.id;
  useEffect(() => {
    if (!wanted) return;
    // ponytail: waits for the thread to land and pin itself to its end; a slow read can still pin after this.
    const timer = setTimeout(() => ref.current?.scrollIntoView?.({ block: "start" }), 400);
    return () => clearTimeout(timer);
  }, [wanted]);

  if (chosen !== null) return settled?.(chosen) ?? null;
  return (
    <div ref={ref}>
    <Card className={cn(WAITING_CARD_CLASS, "p-4")}>
      {vfm !== null ? (
        <VfmChanges taskId={taskId} vfm={vfm} />
      ) : (
        <>
          {payload.summary && <p className="max-w-prose-measure text-body font-semibold text-navy">{payload.summary}</p>}
          {words !== undefined && <p className="text-meta text-grey">{words}</p>}
        </>
      )}
      {failed !== null && (
        <p role="alert" className="mt-2 text-body text-red-deep">
          {failed.message}
        </p>
      )}
      <div className="mt-3 flex gap-2">
        <Button size="sm" variant="outline" disabled={busy} onClick={() => choose(accept, "accepted")}>
          Accept
        </Button>
        <Button size="sm" variant="secondary" disabled={busy} onClick={() => choose(dismiss, "dismissed")}>
          Dismiss
        </Button>
      </div>
    </Card>
    </div>
  );
}

/**
 * A tool step that made a proposal: while the proposal waits, its card;
 * settled, the step's action line ending "· accepted" or "· dismissed". The
 * proposal is read when the step lands, so the card shows without a reload.
 *
 * Args:
 *   taskId: The task the proposal is on.
 *   payload: The tool step's payload (`touched` names the proposal).
 *   id: The step's message id (its arrival).
 *   first: The step opens a run of steps (its mark).
 *   resultLink: Where the proposal's name leads: the task's Result tab.
 */
export function ProposalStep({
  taskId,
  payload,
  id,
  first,
  resultLink,
}: {
  taskId: string;
  payload: MessagePayload;
  id: string;
  first: boolean;
  resultLink: string;
}) {
  const touched = payload.touched ?? { id: "", kind: "proposal" };
  const proposal = useLabsObject(taskId, touched.id).data as LabsObject | undefined;
  const line = (status: string | null) => (
    <ToolLine payload={payload}>
      {" · "}
      {/* Proposals and the kind's objects live on the Result tab. */}
      <Link to={resultLink} className={LINK_CLASS}>
        {touched.kind.replaceAll("_", " ")} {touched.id}
      </Link>
      {status !== null && <span> · {status}</span>}
    </ToolLine>
  );
  const step = (status: string | null) => (
    <ToolStep id={id} first={first}>
      {line(status)}
    </ToolStep>
  );
  if (proposal?.status !== "pending") return step(proposal?.status ?? null);
  return (
    <Arrival arrivalId={id}>
      <ProposalCard taskId={taskId} proposal={proposal} words={line(null)} settled={step} />
    </Arrival>
  );
}

/**
 * The task's proposals that wait but that no step of this chat made (an
 * agent over MCP, another chat), each as its card at the thread's end, so
 * every proposal can be answered from the chat beside the task.
 *
 * Args:
 *   taskId: The task.
 *   shown: The proposals this chat's steps already show.
 */
export function LooseProposals({ taskId, shown }: { taskId: string; shown: ReadonlySet<string> }) {
  const proposals = useLabsObjects(taskId, "proposal");
  const loose = (proposals.data ?? []).filter((row) => row.status === "pending" && !shown.has(row.id));
  if (loose.length === 0) return null;
  return (
    <ul aria-label="Proposals" className="flex flex-col gap-3">
      {[...loose].reverse().map((row) => (
        <li key={row.id}>
          <Arrival arrivalId={row.id}>
            <ProposalCard taskId={taskId} proposal={row} />
          </Arrival>
        </li>
      ))}
    </ul>
  );
}

/** The proposals a chat's tool steps name. */
export function touchedProposals(messages: readonly LabsObject[]): Set<string> {
  return new Set(
    messages.flatMap((row) => {
      const touched = (row.payload as MessagePayload).touched;
      return touched?.kind === "proposal" ? [touched.id] : [];
    }),
  );
}
