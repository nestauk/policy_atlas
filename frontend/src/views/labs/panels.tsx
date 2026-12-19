import type { ReactNode } from "react";
import { useParams } from "react-router";

import { formatDate } from "../../lib/dates";
import { Button } from "../../ui/brand/Button";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../ui/brand/list/ListStates";
import { useLabsObjects, useLabsOp, type LabsObject } from "./labsApi";

/**
 * The Labs panels, in sub-nav order. To add a prototype, add one entry here:
 * `{ key: "value-models", label: "Value models", element: <ValueModelsPanel /> }`.
 * The key is the URL segment: `/tasks/:taskId/labs/<key>`.
 */
export const LABS_PANELS: readonly { key: string; label: string; element: ReactNode }[] = [
  { key: "objects", label: "Objects", element: <ObjectsPanel /> },
  { key: "proposals", label: "Proposals", element: <ProposalsPanel /> },
];

function useTaskId(): string {
  return useParams().taskId ?? "";
}

function who(row: LabsObject): string {
  return row.created_by_agent === null || row.created_by_agent === undefined
    ? "A person"
    : `${row.created_by_agent} (for a person)`;
}

/** Every Labs object on the task, newest first. */
function ObjectsPanel() {
  const objects = useLabsObjects(useTaskId());
  if (objects.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (objects.isError) return <ListError actionLabel="Try again" onRetry={() => void objects.refetch()}>Labs objects couldn't be loaded.</ListError>;
  if (objects.data.length === 0) return <ListEmpty label="No Labs objects yet." />;
  return (
    <table className={`${LIST_FRAME_CLASS} w-full text-left text-meta`}>
      <thead>
        <tr className="border-b border-line">
          {["Kind", "Title", "Status", "Made by", "Changed"].map((heading) => (
            <th key={heading} scope="col" className="px-3 py-2 font-semibold text-navy">
              {heading}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {objects.data.map((row) => (
          <tr key={row.id} className="border-b border-line last:border-b-0">
            <td className="px-3 py-2">{row.kind.replaceAll("_", " ")}</td>
            <td className="px-3 py-2">{row.title ?? row.id}</td>
            <td className="px-3 py-2">
              {row.status ?? "—"}
              {row.stale ? " · out of date" : ""}
            </td>
            <td className="px-3 py-2">{who(row)}</td>
            <td className="px-3 py-2">{formatDate(row.updated_at, "short")}, {formatDate(row.updated_at, "time")}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Changes agents proposed; the person accepts or dismisses each. */
function ProposalsPanel() {
  const taskId = useTaskId();
  const proposals = useLabsObjects(taskId, "proposal");
  const accept = useLabsOp(taskId, "accept_proposal");
  const dismiss = useLabsOp(taskId, "dismiss_proposal");
  if (proposals.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (proposals.isError) return <ListError actionLabel="Try again" onRetry={() => void proposals.refetch()}>Proposals couldn't be loaded.</ListError>;
  const pending = proposals.data.filter((row) => row.status === "pending");
  if (pending.length === 0) return <ListEmpty label="No proposals waiting." />;
  const busy = accept.isPending || dismiss.isPending;
  const failed = accept.error ?? dismiss.error;
  return (
    <>
      {failed !== null && (
        <p role="alert" className="mb-2 text-body text-red-deep">
          {failed.message}
        </p>
      )}
      <ul className={LIST_FRAME_CLASS}>
        {pending.map((row) => (
          <li key={row.id} className="flex items-center gap-3 border-b border-line px-3 py-2 last:border-b-0">
            <div className="min-w-0 flex-1">
              <p className="text-body text-navy">{row.title}</p>
              <p className="text-meta text-grey">{who(row)}</p>
            </div>
            <Button size="sm" disabled={busy} onClick={() => accept.mutate({ id: row.id })}>
              Accept
            </Button>
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => dismiss.mutate({ id: row.id })}>
              Dismiss
            </Button>
          </li>
        ))}
      </ul>
    </>
  );
}
