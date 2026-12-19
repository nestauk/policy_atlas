import { Fragment, useState } from "react";
import { useParams } from "react-router";

import { scrub } from "../../../lib/scrub";
import { Button } from "../../../ui/brand/Button";
import { Checkbox } from "../../../ui/brand/Checkbox";
import { Chip } from "../../../ui/brand/Chip";
import { ExternalLink } from "../../../ui/brand/ExternalLink";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../../ui/brand/list/ListStates";
import { SOURCE_TITLE_LINK_CLASS } from "../../../ui/brand/reference";
import { SortableColumnHeader, type SortOrder } from "../../../ui/brand/SortableColumnHeader";
import { useLabsObject, useLabsObjects, useLabsOp } from "../labsApi";

interface ExpertWork {
  id: string;
  title: string;
  year: number | null;
  url: string | null;
}

interface Expert {
  name: string;
  institution: string | null;
  country: string | null;
  works: ExpertWork[];
  scores: {
    relevance: number;
    recent_works: number;
    recent_works_from: "task" | "openalex";
    impact: number | null;
    policy_visibility: number | null;
  };
  reasons: string[];
  overlooked: boolean;
  openalex_id: string | null;
}

interface ExpertMap {
  experts: Expert[];
  counts?: { sources: number; policy_documents: number; experts: number; overlooked: number };
  enriched: boolean;
  error?: string;
}

type SortKey = "name" | "institution" | "works" | "recent" | "impact" | "policy";

const COLUMNS: { key: SortKey; label: string; value: (e: Expert) => string | number }[] = [
  { key: "name", label: "Name", value: (e) => e.name.toLowerCase() },
  { key: "institution", label: "Institution", value: (e) => (e.institution ?? "").toLowerCase() },
  { key: "works", label: "Works in this task", value: (e) => e.works.length },
  { key: "recent", label: "Recent works", value: (e) => e.scores.recent_works },
  { key: "impact", label: "Impact (FWCI)", value: (e) => e.scores.impact ?? -1 },
  { key: "policy", label: "Policy visibility", value: (e) => e.scores.policy_visibility ?? -1 },
];

/** Expert map: the researchers behind this task's sources, scored in code. */
export function ExpertsPanel() {
  const taskId = useParams().taskId ?? "";
  const maps = useLabsObjects(taskId, "expert_map");
  const build = useLabsOp(taskId, "experts.build");
  const [enrich, setEnrich] = useState(false);
  const latest = maps.data?.[0]?.id ?? null;
  return (
    <div className="flex flex-col gap-6">
      <header>
        <h2 className="text-lead font-semibold text-navy">Experts</h2>
        <p className="mt-1 text-body text-grey">Built from public publication data on this task's sources. Check before contacting anyone.</p>
      </header>
      <div className="flex flex-col gap-2">
        <div className="max-w-md">
          <Checkbox
            checked={enrich}
            onChange={setEnrich}
            label={
              <span>
                <span className="block text-body text-navy">Look the top 30 up in OpenAlex</span>
                <span className="block text-meta text-grey">Counts all their recent works, not only those in this task. Slower.</span>
              </span>
            }
          />
        </div>
        <div>
          <Button size="sm" variant="start" disabled={build.isPending} onClick={() => build.mutate({ enrich })}>
            {build.isPending ? "Starting…" : "Build expert map"}
          </Button>
        </div>
        {build.error !== null && (
          <p role="alert" className="text-body text-red-deep">
            {build.error.message}
          </p>
        )}
      </div>
      {maps.isPending ? (
        <p className="text-meta text-grey">Loading…</p>
      ) : maps.isError ? (
        <ListError actionLabel="Try again" onRetry={() => void maps.refetch()}>
          The expert map couldn't be loaded.
        </ListError>
      ) : latest === null ? (
        <ListEmpty label="No expert map yet." />
      ) : (
        <MapView key={latest} taskId={taskId} id={latest} />
      )}
    </div>
  );
}

function MapView({ taskId, id }: { taskId: string; id: string }) {
  const row = useLabsObject(taskId, id);
  const [sort, setSort] = useState<SortKey | null>(null);
  const [order, setOrder] = useState<SortOrder | null>(null);
  const [overlookedOnly, setOverlookedOnly] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  if (row.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (row.isError) return <ListError actionLabel="Try again" onRetry={() => void row.refetch()}>The expert map couldn't be loaded.</ListError>;
  const map = row.data.payload as unknown as ExpertMap;
  if (row.data.status === "running") return <p className="text-body text-grey">Building the expert map…</p>;
  if (row.data.status === "failed") return <p role="alert" className="text-body text-red-deep">The expert map failed: {map.error ?? "unknown error"}</p>;

  const column = COLUMNS.find((c) => c.key === sort);
  const shown = map.experts.filter((e) => !overlookedOnly || e.overlooked);
  if (column !== undefined) {
    const sign = order === "asc" ? 1 : -1;
    shown.sort((a, b) => {
      const x = column.value(a);
      const y = column.value(b);
      return x < y ? -sign : x > y ? sign : 0;
    });
  }
  function onSort(key: SortKey) {
    if (key === sort) setOrder(order === "asc" ? "desc" : "asc");
    else {
      setSort(key);
      setOrder(key === "name" || key === "institution" ? "asc" : "desc");
    }
  }
  const counts = map.counts;
  return (
    <section aria-label="Expert map" className="flex flex-col gap-3">
      {counts !== undefined && (
        <p className="text-meta text-grey">
          {counts.experts} researchers from {counts.sources} sources and {counts.policy_documents} policy documents; {counts.overlooked} overlooked.
          {counts.policy_documents === 0 && " This task holds no policy documents, so no one is marked overlooked."}
        </p>
      )}
      <div className="max-w-xs">
        <Checkbox checked={overlookedOnly} onChange={setOverlookedOnly} label={<span className="text-body text-navy">Overlooked only</span>} />
      </div>
      {shown.length === 0 ? (
        <ListEmpty label={overlookedOnly ? "No one is marked overlooked." : "No authors found in this task's sources."} />
      ) : (
        <table className={`${LIST_FRAME_CLASS} w-full text-left text-meta`}>
          <thead>
            <tr className="border-b border-line">
              {COLUMNS.map((c) => (
                <SortableColumnHeader
                  key={c.key}
                  column={c}
                  activeSort={sort}
                  activeOrder={order}
                  onSort={onSort}
                  align={c.key === "name" || c.key === "institution" ? "start" : "end"}
                  className="px-3 py-2"
                />
              ))}
              <th scope="col" className="px-3 py-2">
                <span className="sr-only">Overlooked</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {shown.map((expert) => {
              const key = `${expert.name}|${expert.institution ?? ""}`;
              const open = expanded === key;
              return (
                <Fragment key={key}>
                  <tr className="border-b border-line">
                    <td className="px-3 py-2">
                      <button
                        type="button"
                        aria-expanded={open}
                        onClick={() => setExpanded(open ? null : key)}
                        className="cursor-pointer text-left font-semibold text-navy hover:underline"
                      >
                        {scrub(expert.name)}
                      </button>
                    </td>
                    <td className="px-3 py-2">{scrub([expert.institution, expert.country].filter(Boolean).join(", ") || "—")}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{expert.works.length}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{expert.scores.recent_works}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{expert.scores.impact ?? "—"}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{expert.scores.policy_visibility ?? "—"}</td>
                    <td className="px-3 py-2">{expert.overlooked && <Chip tone="yellow">Overlooked</Chip>}</td>
                  </tr>
                  {open && (
                    <tr className="border-b border-line bg-paper-2">
                      <td colSpan={COLUMNS.length + 1} className="px-3 py-3">
                        <ul className="list-disc pl-5 text-body text-ink">
                          {expert.reasons.map((reason) => (
                            <li key={reason}>{scrub(reason)}</li>
                          ))}
                        </ul>
                        <p className="mt-2 font-semibold text-navy">Their sources in this task</p>
                        <ul className="mt-1 flex flex-col gap-1 text-body">
                          {expert.works.map((work) => (
                            <li key={work.id}>
                              {work.url ? (
                                <ExternalLink href={work.url} className={SOURCE_TITLE_LINK_CLASS}>
                                  {scrub(work.title || "Untitled")}
                                </ExternalLink>
                              ) : (
                                scrub(work.title || "Untitled")
                              )}
                              {work.year !== null && <span className="text-grey"> · {work.year}</span>}
                            </li>
                          ))}
                        </ul>
                        {expert.openalex_id && (
                          <p className="mt-2 text-meta">
                            <ExternalLink href={expert.openalex_id} className={SOURCE_TITLE_LINK_CLASS}>
                              OpenAlex profile
                            </ExternalLink>
                          </p>
                        )}
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
