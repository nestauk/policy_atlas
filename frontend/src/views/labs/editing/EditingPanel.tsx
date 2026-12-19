import { useState, type FormEvent } from "react";
import { useParams } from "react-router";

import { formatDate } from "../../../lib/dates";
import { Button } from "../../../ui/brand/Button";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../../ui/brand/list/ListStates";
import { FIELD_CLASS, FIELD_LABEL_CLASS } from "../../toc/Editing";
import { ActorBadge } from "../collab/ActorBadge";
import { useLabsRead } from "../collab/labsRead";
import { useLabsOp } from "../labsApi";

interface Source {
  id: string;
  title: string;
  doi: string | null;
  year: number | string | null;
  excluded: boolean;
  reason: string | null;
}

interface LogEntry {
  action: "exclude" | "include" | "add";
  source_id?: string;
  doi?: string;
  title: string | null;
  reason?: string;
  agent: string | null;
  at: string;
}

interface EditState {
  sources: Source[];
  added: string[];
  log: LogEntry[];
}

const ACTION_WORDS: Record<LogEntry["action"], string> = {
  exclude: "Left out",
  include: "Brought back",
  add: "Added",
};

function SourceRow({ taskId, source }: { taskId: string; source: Source }) {
  const [reason, setReason] = useState("");
  const exclude = useLabsOp(taskId, "edit.exclude_source");
  const include = useLabsOp(taskId, "edit.include_source");
  const op = source.excluded ? include : exclude;
  return (
    <li className="flex flex-col gap-2 border-b border-line px-3 py-3 last:border-b-0">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className={source.excluded ? "text-body text-grey line-through" : "text-body text-navy"}>{source.title}</p>
          <p className="text-meta text-grey">
            {[source.year, source.doi].filter((part) => part !== null && part !== "").join(" · ")}
            {source.excluded ? ` · Left out${source.reason ? `: ${source.reason}` : ""}` : ""}
          </p>
        </div>
        <Button
          size="sm"
          variant="outline"
          disabled={op.isPending}
          onClick={() =>
            op.mutate(source.excluded ? { source_id: source.id } : { source_id: source.id, reason }, {
              onSuccess: () => setReason(""),
            })
          }
        >
          {source.excluded ? "Bring back" : "Leave out"}
        </Button>
      </div>
      {!source.excluded && (
        <>
          <label className="sr-only" htmlFor={`reason-${source.id}`}>
            Reason for leaving out {source.title}
          </label>
          <input
            id={`reason-${source.id}`}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={2000}
            placeholder="Reason (optional)"
            className={`${FIELD_CLASS} h-9 py-0 text-meta`}
          />
        </>
      )}
      {op.error !== null && (
        <p role="alert" className="text-meta text-red-deep">
          {op.error.message}
        </p>
      )}
    </li>
  );
}

function AddByDoi({ taskId }: { taskId: string }) {
  const [doi, setDoi] = useState("");
  const add = useLabsOp(taskId, "edit.add_source");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    add.mutate({ doi }, { onSuccess: () => setDoi("") });
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-2">
      <label htmlFor="labs-add-doi" className={FIELD_LABEL_CLASS}>
        Add a paper by DOI
      </label>
      <div className="flex gap-2">
        <input
          id="labs-add-doi"
          value={doi}
          onChange={(event) => setDoi(event.target.value)}
          placeholder="10.1234/example"
          className={`${FIELD_CLASS} h-10 flex-1 py-0 text-body`}
        />
        <Button type="submit" size="sm" variant="outline" disabled={doi.trim() === "" || add.isPending}>
          Add
        </Button>
      </div>
      {add.error !== null && (
        <p role="alert" className="text-meta text-red-deep">
          {add.error.message}
        </p>
      )}
    </form>
  );
}

/** Edit an Evidence search result's sources, see who changed what, and run another round. */
export function EditingPanel() {
  const taskId = useParams().taskId ?? "";
  const state = useLabsRead<EditState>(taskId, "edit.get");
  const round = useLabsOp(taskId, "edit.run_round");
  if (state.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (state.isError)
    return (
      <ListError actionLabel="Try again" onRetry={() => void state.refetch()}>
        Sources couldn't be loaded.
      </ListError>
    );
  const { sources, added, log } = state.data;
  return (
    <div className="flex flex-col gap-8">
      <section aria-labelledby="labs-sources-heading" className="flex flex-col gap-2">
        <h2 id="labs-sources-heading" className="text-meta font-semibold text-navy">
          Sources ({sources.filter((s) => !s.excluded).length} of {sources.length} in)
        </h2>
        {sources.length === 0 ? (
          <ListEmpty label="No screened-in sources yet. Run an Evidence search first." />
        ) : (
          <ul className={LIST_FRAME_CLASS}>
            {sources.map((source) => (
              <SourceRow key={source.id} taskId={taskId} source={source} />
            ))}
          </ul>
        )}
      </section>

      <section aria-label="Add sources" className="flex flex-col gap-2">
        <AddByDoi taskId={taskId} />
        {added.length > 0 && <p className="text-meta text-grey">Added for the next round: {added.join(", ")}</p>}
      </section>

      <section aria-labelledby="labs-round-heading" className="flex flex-col gap-2">
        <h2 id="labs-round-heading" className="text-meta font-semibold text-navy">
          Another round
        </h2>
        <p className="text-meta text-grey">Rebuilds the result from the sources above.</p>
        <Button variant="start" size="sm" className="self-start" disabled={round.isPending} onClick={() => round.mutate({})}>
          Run another round
        </Button>
        {round.isPending && <p className="text-meta text-grey">Starting…</p>}
        {round.error !== null && (
          <p role="alert" className="text-meta text-red-deep">
            {round.error.message}
          </p>
        )}
      </section>

      <section aria-labelledby="labs-log-heading" className="flex flex-col gap-2">
        <h2 id="labs-log-heading" className="text-meta font-semibold text-navy">
          Edit log
        </h2>
        {log.length === 0 ? (
          <ListEmpty label="No edits yet." />
        ) : (
          <ol className={LIST_FRAME_CLASS}>
            {log.map((entry, index) => (
              <li key={`${entry.at}-${index}`} className="flex flex-wrap items-center gap-3 border-b border-line px-3 py-2 last:border-b-0">
                <ActorBadge agent={entry.agent} />
                <span className="min-w-0 flex-1 text-body text-ink">
                  {ACTION_WORDS[entry.action]}: {entry.title ?? entry.doi ?? entry.source_id}
                  {entry.reason ? ` (${entry.reason})` : ""}
                </span>
                <span className="text-meta text-grey">
                  {formatDate(entry.at, "short")}, {formatDate(entry.at, "time")}
                </span>
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}
