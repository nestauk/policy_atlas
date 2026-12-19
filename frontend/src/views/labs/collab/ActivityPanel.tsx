import { useParams } from "react-router";

import { formatDate } from "../../../lib/dates";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../../ui/brand/list/ListStates";
import { ActorBadge } from "./ActorBadge";
import { useLabsRead } from "./labsRead";

interface ActivityItem {
  kind: string;
  verb: string;
  at: string;
  object_id: string | null;
  title: string | null;
  actor: { type: "person" | "agent"; user_id: string | null; agent: string | null };
}

/** The task's Labs timeline, newest first, with a person or agent badge on each change. */
export function ActivityPanel() {
  const taskId = useParams().taskId ?? "";
  const activity = useLabsRead<{ activity: ActivityItem[] }>(taskId, "activity.list");
  if (activity.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (activity.isError)
    return (
      <ListError actionLabel="Try again" onRetry={() => void activity.refetch()}>
        Activity couldn't be loaded.
      </ListError>
    );
  if (activity.data.activity.length === 0) return <ListEmpty label="No Labs activity yet." />;
  return (
    <ol className={LIST_FRAME_CLASS}>
      {activity.data.activity.map((item, index) => (
        <li key={`${item.at}-${index}`} className="flex flex-wrap items-center gap-3 border-b border-line px-3 py-2 last:border-b-0">
          <ActorBadge agent={item.actor.agent} />
          <span className="min-w-0 flex-1 text-body text-ink">
            {item.kind.replaceAll("_", " ")} {item.verb}
            {item.title !== null && item.title !== "" ? `: ${item.title}` : ""}
          </span>
          <span className="text-meta text-grey">
            {formatDate(item.at, "short")}, {formatDate(item.at, "time")}
          </span>
        </li>
      ))}
    </ol>
  );
}
