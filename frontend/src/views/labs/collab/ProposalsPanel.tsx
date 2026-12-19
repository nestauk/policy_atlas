import { useParams } from "react-router";

import { formatDate } from "../../../lib/dates";
import { Button } from "../../../ui/brand/Button";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../../ui/brand/list/ListStates";
import { useLabsObjects, useLabsOp } from "../labsApi";
import { ActorBadge } from "./ActorBadge";

interface ProposalPayload {
  operation?: string;
  summary?: string;
  input?: Record<string, unknown>;
}

/** An operation input as readable lines: `source id: 3f9a…`. */
function inputLines(input: Record<string, unknown> | undefined): string[] {
  return Object.entries(input ?? {}).map(
    ([key, value]) => `${key.replaceAll("_", " ")}: ${typeof value === "string" ? value : JSON.stringify(value)}`,
  );
}

/**
 * Changes agents proposed: what each would change (the operation and its input),
 * who proposed it and when. The person accepts or dismisses each.
 */
export function ProposalsPanel() {
  const taskId = useParams().taskId ?? "";
  const proposals = useLabsObjects(taskId, "proposal");
  const accept = useLabsOp(taskId, "accept_proposal");
  const dismiss = useLabsOp(taskId, "dismiss_proposal");
  if (proposals.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (proposals.isError)
    return (
      <ListError actionLabel="Try again" onRetry={() => void proposals.refetch()}>
        Proposals couldn't be loaded.
      </ListError>
    );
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
        {pending.map((row) => {
          const payload = row.payload as ProposalPayload;
          return (
            <li key={row.id} className="flex items-start gap-3 border-b border-line px-3 py-3 last:border-b-0">
              <div className="min-w-0 flex-1">
                <p className="text-body font-semibold text-navy">{payload.summary ?? payload.operation}</p>
                <p className="text-meta text-grey">{payload.operation}</p>
                <ul className="mt-1 text-meta text-ink">
                  {inputLines(payload.input).map((line) => (
                    <li key={line} className="break-words">
                      {line}
                    </li>
                  ))}
                </ul>
                <p className="mt-1 flex flex-wrap items-center gap-2 text-meta text-grey">
                  <ActorBadge agent={row.created_by_agent} />
                  {/* ponytail: shows the account id; a display name needs a people lookup the API does not offer */}
                  <span>on behalf of person {row.created_by_user_id.slice(0, 8)}</span>
                  <span>
                    {formatDate(row.created_at, "short")}, {formatDate(row.created_at, "time")}
                  </span>
                </p>
              </div>
              <Button size="sm" disabled={busy} onClick={() => accept.mutate({ id: row.id })}>
                Accept
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => dismiss.mutate({ id: row.id })}>
                Dismiss
              </Button>
            </li>
          );
        })}
      </ul>
    </>
  );
}
