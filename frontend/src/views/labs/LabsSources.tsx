import { useParams } from "react-router";

import { useTask } from "../../api/queries";
import { isLabsKind, type LabsCapabilityKey } from "../../lib/capabilities";
import { Figures } from "../../lib/figures";
import { formatCount } from "../../lib/format";
import { safeHref } from "../../lib/safeHref";
import { scrub } from "../../lib/scrub";
import { useDocumentTitle } from "../../lib/title";
import { LIFECYCLE_LABELS } from "../../lib/vocabulary";
import { cn } from "../../ui/brand/cn";
import { ExternalLink } from "../../ui/brand/ExternalLink";
import { ListEmpty, ListError } from "../../ui/brand/list/ListStates";
import { ListFootRow } from "../../ui/brand/list/ListFoot";
import { COLUMN_HEADER_TEXT_CLASS } from "../../ui/brand/SortableColumnHeader";
import { WIDE_PAGE_CLASS } from "../listPageChrome";
import { SourceMetaLine } from "../SourcesView";
import "../sources.css";
import { useLabsObjects, type LabsObject } from "./labsApi";

/** The Labs object each kind keeps its sources on. */
const OBJECT_KIND: Record<LabsCapabilityKey, string> = {
  critical_review: "review",
  stakeholder_mapping: "expert_map",
  value_for_money: "value_model",
};

/** Before the kind has made anything: what will fill the list. */
const NOTHING_YET: Record<LabsCapabilityKey, string> = {
  critical_review: "They appear here once a review has checked its claims.",
  stakeholder_mapping: "They appear here once the expert map is built.",
  value_for_money: "They appear here once a cost-benefit model cites one.",
};

/** One row of the list. `meta` is the line's first piece (where the
 *  established row has the venue). */
export interface LabsSource {
  key: string;
  title: string;
  year: number | null;
  href: string | undefined;
  meta: string | null;
  origin: string | null;
}

interface Listed {
  sources: LabsSource[];
  /** The foot's count. */
  countLine: string;
  /** Whether anything the sources come from exists yet. */
  made: boolean;
}

type Ref = { title?: string | null; url?: string | null; doi?: string | null };

const settled = (row: LabsObject) => row.status !== "running" && row.status !== "failed";

/** The reference's own page, else its DOI's; nothing for an unsafe scheme. */
function hrefOf(ref: Ref): string | undefined {
  if (ref.url) {
    const url = safeHref(ref.url);
    if (url !== undefined) return url;
  }
  if (!ref.doi) return undefined;
  return safeHref(/^https?:/.test(ref.doi) ? ref.doi : `https://doi.org/${ref.doi}`);
}

function yearOf(value: unknown): number | null {
  const year = typeof value === "number" ? value : Number.parseInt(String(value ?? ""), 10);
  return Number.isFinite(year) ? year : null;
}

/** "A, B, C +2": the first three, then how many more. */
function capped(names: readonly string[]): string {
  const shown = names.slice(0, 3).join(", ");
  return names.length > 3 ? `${shown} +${names.length - 3}` : shown;
}

const plural = (n: number, one: string, many: string) => `${formatCount(n)} ${n === 1 ? one : many}`;

/** Critical review: every source a settled review weighed on a claim, across
 *  the task's reviews, with how many claims it was evidence on. */
function reviewSources(rows: readonly LabsObject[]): LabsSource[] {
  type Source = Ref & { year?: unknown; source_id?: string | null; origin?: string };
  type Claim = { judgements?: { source?: Source }[] };
  const found = new Map<string, { source: Source; claims: Set<string> }>();
  for (const row of rows.filter(settled)) {
    const claims = ((row.payload as { claims?: Claim[] }).claims ?? []);
    claims.forEach((claim, index) => {
      for (const judgement of claim.judgements ?? []) {
        const source = judgement.source;
        const key = source && (source.source_id ?? source.doi ?? source.url ?? source.title);
        if (!source || !key) continue;
        const entry = found.get(key) ?? { source, claims: new Set<string>() };
        entry.claims.add(`${row.id}:${index}`);
        found.set(key, entry);
      }
    });
  }
  return [...found].map(([key, { source, claims }]) => ({
    key,
    title: source.title || "Untitled source",
    year: yearOf(source.year),
    href: hrefOf(source),
    meta: `Evidence on ${plural(claims.size, "claim", "claims")}`,
    origin: source.origin === "openalex" ? "OpenAlex" : source.origin === "overton" ? "Overton" : null,
  }));
}

/** Stakeholder mapping: the papers the newest settled map lists under its
 *  experts (a rebuild replaces the map), each with who wrote it. */
function expertSources(rows: readonly LabsObject[]): { sources: LabsSource[]; searched: number | null } {
  type Work = Ref & { id: string; year?: unknown };
  type ExpertMap = { experts?: { name: string; works?: Work[] }[]; counts?: { sources?: number } };
  const map = rows.find(settled)?.payload as ExpertMap | undefined;
  const found = new Map<string, { work: Work; names: string[] }>();
  for (const expert of map?.experts ?? []) {
    for (const work of expert.works ?? []) {
      const entry = found.get(work.id) ?? { work, names: [] };
      if (!entry.names.includes(expert.name)) entry.names.push(expert.name);
      found.set(work.id, entry);
    }
  }
  const sources = [...found].map(([key, { work, names }]) => ({
    key,
    title: work.title || "Untitled source",
    year: yearOf(work.year),
    href: hrefOf(work),
    meta: `By ${capped(names)}`,
    origin: null,
  }));
  return { sources, searched: map?.counts?.sources ?? null };
}

/** Value for money: the distinct sources the models' parameters cite, with
 *  the parameters that use each. An assumption cites nothing and is not listed. */
function valueModelSources(rows: readonly LabsObject[]): LabsSource[] {
  type Cited = Ref & { year?: unknown };
  type Parameter = { label: string; evidence?: string; source?: Cited | null };
  const found = new Map<string, { source: Cited; labels: string[] }>();
  for (const row of rows.filter(settled)) {
    for (const parameter of (row.payload as { parameters?: Parameter[] }).parameters ?? []) {
      const source = parameter.evidence === "sourced" ? parameter.source : null;
      const key = source && (source.doi ?? source.url ?? source.title);
      if (!source || !key) continue;
      const entry = found.get(key) ?? { source, labels: [] };
      if (!entry.labels.includes(parameter.label)) entry.labels.push(parameter.label);
      found.set(key, entry);
    }
  }
  return [...found].map(([key, { source, labels }]) => ({
    key,
    title: source.title || "Untitled source",
    year: yearOf(source.year),
    href: hrefOf(source),
    meta: `Used for ${capped(labels)}`,
    origin: null,
  }));
}

/** The publications the Policy Agent's sifts kept, each with the question it was found for. */
function siftSources(rows: readonly LabsObject[]): LabsSource[] {
  type Kept = Ref & { year?: unknown; origin?: string | null };
  const found = new Map<string, LabsSource>();
  for (const row of rows.filter(settled)) {
    const sift = row.payload as { question?: string; publications?: Kept[] };
    for (const kept of sift.publications ?? []) {
      const key = kept.doi ?? kept.url ?? kept.title;
      if (!key || found.has(key)) continue;
      found.set(key, {
        key,
        title: kept.title || "Untitled source",
        year: yearOf(kept.year),
        href: hrefOf(kept),
        meta: `Found for “${sift.question ?? row.title ?? ""}”`,
        origin: kept.origin === "openalex" ? "OpenAlex" : kept.origin === "overton" ? "Overton" : null,
      });
    }
  }
  return [...found.values()];
}

/**
 * The flat source list a Labs task's objects hold, derived in the browser.
 *
 * Args:
 *   kind: The Labs task kind.
 *   rows: The kind's objects, newest first.
 *   sifts: The task's sifts (publications the Policy Agent searched for and kept).
 *
 * Returns:
 *   The deduplicated sources, the foot's count line, and whether anything
 *   they come from has been made yet.
 */
export function labsSources(
  kind: LabsCapabilityKey,
  rows: readonly LabsObject[],
  sifts: readonly LabsObject[] = [],
): Listed {
  const listed = ownSources(kind, rows);
  const have = new Set(listed.sources.map((source) => source.key));
  const extra = siftSources(sifts).filter((source) => !have.has(source.key));
  if (extra.length === 0) return listed;
  const sources = [...listed.sources, ...extra];
  return { sources, countLine: plural(sources.length, "source", "sources"), made: true };
}

function ownSources(kind: LabsCapabilityKey, rows: readonly LabsObject[]): Listed {
  const made = rows.some(settled);
  if (kind === "stakeholder_mapping") {
    const { sources, searched } = expertSources(rows);
    // The map lists its experts' papers, not every paper it searched: the
    // count says which.
    const countLine =
      searched !== null && searched > sources.length
        ? `${formatCount(sources.length)} of the ${formatCount(searched)} papers searched`
        : plural(sources.length, "paper", "papers");
    return { sources, countLine, made };
  }
  const sources = kind === "critical_review" ? reviewSources(rows) : valueModelSources(rows);
  return { sources, countLine: plural(sources.length, "source", "sources"), made };
}

/**
 * A Labs task's Sources tab: one flat All sources list, derived from the
 * task's Labs objects (reviews, the expert map, cost-benefit models), in the
 * established sources table's frame, row and states.
 */
export function LabsSources() {
  const taskId = useParams().taskId ?? "";
  const task = useTask(taskId);
  useDocumentTitle(task.data?.name, LIFECYCLE_LABELS.sources);
  const capability = task.data?.capability;
  const kind = isLabsKind(capability) ? capability : null;
  const objects = useLabsObjects(taskId, kind === null ? undefined : OBJECT_KIND[kind]);
  const sifts = useLabsObjects(taskId, "sift");
  if (kind === null) return null;
  const listed = objects.data === undefined ? null : labsSources(kind, objects.data, sifts.data);
  // A cost-benefit model's sources carry no year: no column of blanks.
  const showYear = listed?.sources.some((source) => source.year !== null) ?? true;

  return (
    <main aria-labelledby="labs-sources-heading" className={`${WIDE_PAGE_CLASS} min-h-full py-8`}>
      <h1 id="labs-sources-heading" className="sr-only">
        {LIFECYCLE_LABELS.sources}
      </h1>
      {/* The column is the table's container, as on All sources: below 54 rem
          each source stacks, the year joining its line. */}
      <div className="@container/sources bg-paper px-6 py-8">
        {objects.isPending && <LabsSourcesLoading />}
        {objects.isError && (
          <ListError frameClassName="sources-frame" actionLabel="Try again" onRetry={() => void objects.refetch()}>
            Sources couldn't be loaded.
          </ListError>
        )}
        {listed !== null && listed.sources.length === 0 && (
          kind === "value_for_money" && listed.made ? (
            <ListEmpty frameClassName="sources-frame" label="No sources cited">
              No parameter in this task's cost-benefit models cites a source.
            </ListEmpty>
          ) : (
            <ListEmpty frameClassName="sources-frame" label="No sources yet">
              {NOTHING_YET[kind]}
            </ListEmpty>
          )
        )}
        {listed !== null && listed.sources.length > 0 && (
          <>
            <div className="sources-frame">
              <table aria-label="Sources" className="sources-table">
                <LabsSourcesColumns year={showYear} />
                <thead className="sources-head">
                  <tr>
                    <HeaderCell className="pl-4">Source</HeaderCell>
                    {showYear && <HeaderCell>Year</HeaderCell>}
                  </tr>
                </thead>
                <tbody>
                  {listed.sources.map((source) => (
                    <LabsSourceRow key={source.key} source={source} year={showYear} />
                  ))}
                </tbody>
              </table>
            </div>
            <ListFootRow
              end={
                <p className="text-meta text-grey" role="status">
                  <Figures text={listed.countLine} />
                </p>
              }
            />
          </>
        )}
      </div>
    </main>
  );
}

/** The source takes what the year leaves (`sources.css`). */
function LabsSourcesColumns({ year = true }: { year?: boolean }) {
  return (
    <colgroup>
      <col className="sources-col-source" />
      {year && <col className="sources-col-year" />}
    </colgroup>
  );
}

/** A plain header in the sortable headers' words and slot height. */
function HeaderCell({ className, children }: { className?: string; children: string }) {
  return (
    <th scope="col" className={cn("sources-th", className)}>
      <span className={cn("inline-flex min-h-6 items-center py-1", COLUMN_HEADER_TEXT_CLASS)}>{children}</span>
    </th>
  );
}

/** One source: the title, linking out to the paper when it has a safe link,
 *  over the Meta Grey line; then the year, when the list has years. */
function LabsSourceRow({ source, year }: { source: LabsSource; year: boolean }) {
  const title = scrub(source.title);
  return (
    <tr className="sources-row">
      <td className="sources-cell sources-cell-source">
        {source.href === undefined ? (
          <span className="text-body font-semibold leading-snug text-navy">{title}</span>
        ) : (
          <ExternalLink
            href={source.href}
            className="text-body font-semibold leading-snug text-navy no-underline hover:text-blue hover:underline hover:underline-offset-[3px]"
          >
            {title}
          </ExternalLink>
        )}
        <SourceMetaLine item={{ venue: source.meta, year: source.year, origin: source.origin }} />
      </td>
      {year && <td className="sources-cell sources-cell-year">{source.year ?? ""}</td>}
    </tr>
  );
}

/** Loading in the table's own frame: six rows at about the real height,
 *  a placeholder bar for the title, its line and the year. */
function LabsSourcesLoading() {
  return (
    <div className="sources-frame" aria-busy="true" aria-label="Loading sources" role="status">
      <table role="presentation" className="sources-table">
        <LabsSourcesColumns />
        <tbody>
          {Array.from({ length: 6 }).map((_, index) => (
            <tr key={index} aria-hidden="true" className="sources-row sources-row-skeleton">
              <td className="sources-cell sources-cell-source">
                <span className="placeholder-bar h-3 w-3/5" />
                <span className="placeholder-bar mt-3 h-2.5 w-2/5" />
              </td>
              <td className="sources-cell sources-cell-year">
                <span className="placeholder-bar h-2.5 w-10" />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
