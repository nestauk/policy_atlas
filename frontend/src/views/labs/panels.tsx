import type { ReactNode } from "react";
import { useParams } from "react-router";

import { formatDate } from "../../lib/dates";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../ui/brand/list/ListStates";
import { AgentPanel } from "./agent/AgentPanel";
import { ActivityPanel } from "./collab/ActivityPanel";
import { ProposalsPanel } from "./collab/ProposalsPanel";
import { EditingPanel } from "./editing/EditingPanel";
import { ExpertsPanel } from "./experts/ExpertsPanel";
import { ReviewPanel } from "./review/ReviewPanel";
import { useLabsObjects, type LabsObject } from "./labsApi";
import { ValueModelsPanel } from "./vfm/ValueModelsPanel";

/**
 * The Labs panels, in sub-nav order. To add a prototype, add one entry here:
 * `{ key: "value-models", label: "Value models", element: <ValueModelsPanel /> }`.
 * The key is the URL segment: `/tasks/:taskId/labs/<key>`.
 */
export const LABS_PANELS: readonly { key: string; label: string; element: ReactNode }[] = [
  { key: "objects", label: "Objects", element: <ObjectsPanel /> },
  { key: "proposals", label: "Proposals", element: <ProposalsPanel /> },
  { key: "sources", label: "Edit sources", element: <EditingPanel /> },
  { key: "activity", label: "Activity", element: <ActivityPanel /> },
  { key: "review", label: "Critical review", element: <ReviewPanel /> },
  { key: "experts", label: "Experts", element: <ExpertsPanel /> },
  { key: "value-models", label: "Value models", element: <ValueModelsPanel /> },
  { key: "agent", label: "Policy Agent", element: <AgentPanel /> },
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
