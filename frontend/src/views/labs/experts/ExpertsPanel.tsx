import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router";

import { useTask } from "../../../api/queries";
import { formatDate } from "../../../lib/dates";
import { formatCount } from "../../../lib/format";
import { scrub } from "../../../lib/scrub";
import { LiveMark } from "../../../ui/brand/Card";
import { cn } from "../../../ui/brand/cn";
import { ExternalLink } from "../../../ui/brand/ExternalLink";
import { ExpandIcon, ICON_ROW, iconButtonClass } from "../../../ui/brand/icons";
import { PROSE_LINK_CLASS } from "../../../ui/brand/inlineActions";
import { ListEmpty, ListError } from "../../../ui/brand/list/ListStates";
import { OutlineSwitch } from "../../../ui/brand/OutlineSwitch";
import { SOURCE_TITLE_LINK_CLASS } from "../../../ui/brand/reference";
import { Select } from "../../../ui/brand/Select";
import { COLUMN_HEADER_TEXT_CLASS, SortableColumnHeader, type SortOrder } from "../../../ui/brand/SortableColumnHeader";
import { REPORT_SECTION_HEADING_CLASS } from "../../artefactPresentation";
import { ProvenanceLabel } from "../../ArtefactView";
import { REPORT_TITLE_CLASS, ReportFacts, ReportKindRow, type ReportFact } from "../../reportPage";
import { SidePanel } from "../../toc/DetailPanel";
import { ActionLine } from "../../workspace/ActionLine";
import { usePanelWidth } from "../../workspace/usePanelWidth";
import { useLabsObject, useLabsObjects, useLabsProgress, type LabsObject } from "../labsApi";

interface ExpertWork {
  id: string;
  title: string;
  year: number | null;
  url: string | null;
}

interface KeyWork {
  title: string;
  year: number | null;
  cited_by_count: number | null;
  url: string | null;
}

type Tier = "core" | "related" | "peripheral";

interface Expert {
  name: string;
  institution: string | null;
  country: string | null;
  tier: Tier;
  works: ExpertWork[];
  scores: { relevance: number; recent_works: number; recent_works_from: "task" | "openalex" };
  /** Their OpenAlex record; null when they were not looked up (or not yet). */
  profile: {
    openalex_id: string | null;
    orcid: string | null;
    h_index: number | null;
    works_count: number | null;
    cited_by_count: number | null;
    key_works: KeyWork[];
    prominent: boolean;
  } | null;
  /** An h-index of 40 or more. */
  prominent: boolean;
  summary: string | null;
  reasons: string[];
}

/** An organisation that published policy documents on the task's question (from Overton). */
interface Organisation {
  name: string;
  type: string | null;
  country: string | null;
  documents: number;
  examples: { title: string; year: number | null; url: string | null }[];
}

interface ExpertMap {
  experts: Expert[];
  /** Absent on maps built before organisations were looked up. */
  organisations?: Organisation[];
  counts?: { sources: number; experts: number; core: number; prominent: number; organisations?: number };
  looked_up: boolean;
  /** True when the researchers came from an OpenAlex search for the question, not context sources. */
  searched?: boolean;
  error?: string;
}

/** How many of the top researchers a build looks up in OpenAlex. */
const LOOKUP_TOP = 20;

const TIER_LABEL: Record<Tier, string> = { core: "Core", related: "Related", peripheral: "Peripheral" };

/** The kind row's word over an expert map. */
const KIND_WORD = "Expert map";

type Filter = "all" | "core";
const FILTERS: { key: Filter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "core", label: "Core only" },
];

const expertKey = (expert: Expert) => `${expert.name}|${expert.institution ?? ""}`;
const where = (expert: Expert) => [expert.institution, expert.country].filter(Boolean).join(", ");

/** An ORCID as OpenAlex gives it (an address) or bare, as an address. */
const orcidUrl = (orcid: string) => (orcid.startsWith("http") ? orcid : `https://orcid.org/${orcid}`);

/** A line of fields joined by " · ", each dot bound to the field before it. */
const joinFields = (fields: (string | null | false)[]) => fields.filter(Boolean).join(" · ");

/** An expert's marks in words: where they work, their tier, and Prominent when they are. */
const marks = (expert: Expert) => joinFields([where(expert), TIER_LABEL[expert.tier], expert.prominent && "Prominent"]);

/** Overton's short codes for a publisher's type, in words. */
const TYPE_WORDS: Record<string, string> = { igo: "Intergovernmental organisation", ngo: "Non-governmental organisation" };

/** An organisation's marks: its type in words and its country. */
const organisationMarks = (organisation: Organisation) =>
  joinFields([organisation.type && (TYPE_WORDS[organisation.type] ?? organisation.type.charAt(0).toUpperCase() + organisation.type.slice(1)), organisation.country]);

const SENTENCES = new Intl.Segmenter("en", { granularity: "sentence" });

/** A summary's first sentence, for the list (the dossier shows it whole). */
const firstSentence = (text: string) => [...SENTENCES.segment(text)][0]?.segment.trim() ?? text;

/** A figure in the list, or an en dash when there is none. */
const figure = (value: number | null | undefined) => (value == null ? "–" : formatCount(value));

type SortKey = "name" | "h_index" | "citations";
type Sort = { key: SortKey; order: SortOrder };

const SORT_VALUE: Record<SortKey, (expert: Expert) => string | number | null> = {
  name: (expert) => expert.name,
  h_index: (expert) => expert.profile?.h_index ?? null,
  citations: (expert) => expert.profile?.cited_by_count ?? null,
};

/** A column's first order: names A to Z, figures highest first. */
const firstOrder = (key: SortKey): SortOrder => (key === "name" ? "asc" : "desc");

/**
 * The list in the reader's order; with no sort, the map's own (relevance).
 * People with no value for the column go last in either direction, and the
 * sort is stable, so ties and the people without a value keep the map's order.
 */
function sortExperts(experts: Expert[], sort: Sort | null): Expert[] {
  if (sort === null) return experts;
  const value = SORT_VALUE[sort.key];
  const sign = sort.order === "asc" ? 1 : -1;
  return [...experts].sort((left, right) => {
    const a = value(left);
    const b = value(right);
    if (a === null || b === null) return Number(a === null) - Number(b === null);
    return sign * (typeof a === "string" ? a.localeCompare(String(b)) : a - Number(b));
  });
}

/** The table head's cell: the sources table's padding, bottom-aligned over a hairline. */
const TH = "border-b border-line px-2 pb-2 pt-2.5 align-bottom";

/** Below 36 rem of column (a phone) each row is a grid: the name and the two
 *  figures on one line, the marks line under them across the row. The
 *  figures' widths are fixed so the head's columns and the rows' line up. */
const NARROW_GRID = "@max-xl/experts:grid @max-xl/experts:grid-cols-[1fr_6rem_7.25rem]";

/** The organisations' rows below 36 rem of column: the name and its marks
 *  beside the count, the examples under them across the row. */
const ORGANISATIONS_NARROW_GRID = "@max-xl/organisations:grid @max-xl/organisations:grid-cols-[minmax(0,1fr)_auto]";

/** A map's name in the switch: its title, else when it was built. */
const mapName = (row: LabsObject) => row.title ?? `${formatDate(row.created_at, "short")}, ${formatDate(row.created_at, "time")}`;

/**
 * Stakeholder mapping on the Result tab's paper: the researchers behind this
 * task's sources, each with a dossier. The newest map opens at once; with
 * more than one, the kind row's switch opens an older one. A map is built
 * when the task is made or by the Policy Agent; its latest words show here
 * while it runs.
 */
export function ExpertsPanel() {
  const taskId = useParams().taskId ?? "";
  const taskName = useTask(taskId).data?.name ?? "";
  const maps = useLabsObjects(taskId, "expert_map");
  const progress = useLabsProgress(taskId);
  const [chosenId, setChosenId] = useState<string | null>(null);
  const rows = maps.data ?? [];
  // Newest first: the reader's pick, else the newest.
  const shown = rows.find((row) => row.id === chosenId) ?? rows[0];

  if (shown === undefined) {
    return (
      <header>
        <ReportKindRow kind={KIND_WORD} />
        <h1 className={REPORT_TITLE_CLASS}>{taskName}</h1>
        <div className="mt-6">
          {maps.isPending ? (
            <p className="text-body text-grey">Loading…</p>
          ) : maps.isError ? (
            <ListError actionLabel="Try again" onRetry={() => void maps.refetch()}>
              The expert map couldn't be loaded.
            </ListError>
          ) : progress.running ? (
            <ActionLine label={progress.latest ?? "Building the expert map…"} live arrivalId="experts:build" />
          ) : (
            <p role="status" className="text-body text-grey">
              No expert map yet. Ask the{" "}
              <Link to={`/tasks/${taskId}`} className={PROSE_LINK_CLASS}>
                Policy Agent
              </Link>{" "}
              to build one.
            </p>
          )}
        </div>
      </header>
    );
  }
  const switcher = rows.length > 1 && (
    <Select
      label="Expert map"
      size={32}
      value={shown.id}
      options={rows.map((row) => ({ value: row.id, label: mapName(row) }))}
      onChange={setChosenId}
    />
  );
  return <MapView key={shown.id} taskId={taskId} id={shown.id} title={taskName} switcher={switcher} />;
}

/** One map on the paper: the title block with its counts, then the list
 *  of researchers with a dossier beside it. `switcher` opens another of
 *  the task's maps. */
function MapView({ taskId, id, title, switcher }: { taskId: string; id: string; title: string; switcher: ReactNode }) {
  const row = useLabsObject(taskId, id);
  const progress = useLabsProgress(taskId);
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<Sort | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const panel = usePanelWidth({ label: "Resize the dossier", initial: 440, edge: "left" });
  const dock = useRef<HTMLDivElement>(null);
  // On a phone the dossier opens under the list: bring it into view.
  useEffect(() => {
    if (open !== null) dock.current?.scrollIntoView?.({ block: "nearest" });
  }, [open]);
  const heading = (
    <>
      <ReportKindRow kind={KIND_WORD}>{switcher}</ReportKindRow>
      <h1 className={REPORT_TITLE_CLASS}>{title}</h1>
    </>
  );
  const alone = (body: ReactNode) => (
    <header>
      {heading}
      <div className="mt-6">{body}</div>
    </header>
  );
  if (row.isPending) return alone(<p className="text-body text-grey">Loading…</p>);
  if (row.isError)
    return alone(
      <ListError actionLabel="Try again" onRetry={() => void row.refetch()}>
        The expert map couldn't be loaded.
      </ListError>,
    );
  const map = row.data.payload as unknown as ExpertMap;
  if (row.data.status === "failed")
    return alone(
      <p role="alert" className="text-body text-red-deep">
        The expert map failed: {map.error ?? "unknown error"}
      </p>,
    );

  // While it runs the names show as soon as they are grouped; records and
  // summaries follow.
  const running = row.data.status === "running";
  const shown = sortExperts(
    map.experts.filter((expert) => filter === "all" || expert.tier === "core"),
    sort,
  );
  // A press sorts by a column; on the sorted column it flips the order, and
  // a third press returns to the map's order, as the sources table does.
  const onSort = (key: SortKey) =>
    setSort((current) =>
      current?.key !== key
        ? { key, order: firstOrder(key) }
        : current.order === firstOrder(key)
          ? { key, order: current.order === "asc" ? "desc" : "asc" }
          : null,
    );
  const sortProps = { activeSort: sort?.key ?? null, activeOrder: sort?.order ?? null, onSort };
  // While the map builds, the top researchers' records and summaries are on their way.
  const awaiting = (expert: Expert) => running && map.looked_up && map.experts.indexOf(expert) < LOOKUP_TOP;
  const waitingBar = <span className="placeholder-bar inline-block h-2.5 w-10" />;
  const chosenAt = map.experts.findIndex((expert) => expertKey(expert) === open);
  const chosen = chosenAt === -1 ? undefined : map.experts[chosenAt];
  const counts = map.counts;
  // Organisations come with the first partial save, so they show while the map builds.
  const organisations = map.organisations ?? [];
  const facts: ReportFact[] =
    counts === undefined
      ? []
      : [
          ["Researchers", formatCount(counts.experts), null],
          ["Sources", formatCount(counts.sources), null],
          ["Core", formatCount(counts.core), null],
          // Prominence comes with the records, so it is counted once they are in.
          ...(running ? [] : [["Prominent", formatCount(counts.prominent), null] satisfies ReportFact]),
          ...(organisations.length > 0
            ? [["Organisations", formatCount(counts.organisations ?? organisations.length), null] satisfies ReportFact]
            : []),
        ];
  // The top researchers' records and summaries are still on their way.
  const lookingUp = running && map.looked_up && chosen !== undefined && chosenAt < LOOKUP_TOP && (chosen.profile == null || chosen.summary == null);
  return (
    <div className="flex flex-col gap-8">
      <header>
        {heading}
        <p className="mt-2 max-w-[44em] text-lead text-grey max-md:text-body">
          Built from public publication data on this task's sources. Check before contacting anyone. Click a name to open
          its dossier.
        </p>
        <ReportFacts facts={facts} />
        {map.searched === true && (
          <p className="mt-1 text-meta text-grey">These researchers come from an OpenAlex search for the task's question.</p>
        )}
        {running && (
          <div className="mt-4">
            <ActionLine label={progress.latest ?? "Building the expert map…"} live arrivalId={`experts:${id}`} />
          </div>
        )}
      </header>
      <section aria-label="Expert map" className="flex items-start gap-8 max-lg:flex-col">
        <div className="flex w-full min-w-0 flex-1 flex-col gap-4">
          <OutlineSwitch label="Show" choices={FILTERS} value={filter} onChange={setFilter} height={32} />
          {shown.length === 0 ? (
            running ? null : (
              <ListEmpty
                frameClassName="border-y border-line"
                label={filter === "core" ? "No one is core to this task." : "No authors found in this task's sources."}
              />
            )
          ) : (
            // The summary needs room: it shows when the list's own column is
            // 56 rem or wider, so not on a phone or beside an open dossier.
            <div className="@container/experts">
              <table aria-label="Experts" className="w-full border-collapse border-y border-line text-left @max-xl/experts:block">
                <thead className="@max-xl/experts:block">
                  <tr className={NARROW_GRID}>
                    <SortableColumnHeader column={{ key: "name", label: "Name" }} className={cn(TH, "pl-4 @4xl/experts:w-[36%]")} {...sortProps} />
                    <th scope="col" className={cn(TH, "hidden @4xl/experts:table-cell")}>
                      {/* The sortable header's box, so every label shares one baseline. */}
                      <span className={cn(COLUMN_HEADER_TEXT_CLASS, "inline-flex min-h-6 items-center py-1")}>Summary</span>
                    </th>
                    <SortableColumnHeader column={{ key: "h_index", label: "h-index" }} align="end" className={cn(TH, "w-px @max-xl/experts:w-auto")} {...sortProps} />
                    <SortableColumnHeader column={{ key: "citations", label: "Citations" }} align="end" className={cn(TH, "w-px pr-4 @max-xl/experts:w-auto")} {...sortProps} />
                  </tr>
                </thead>
                <tbody className="@max-xl/experts:block">
                  {shown.map((expert) => {
                    const key = expertKey(expert);
                    const pressed = key === open;
                    const waiting = awaiting(expert);
                    const profile = expert.profile;
                    return (
                      <tr
                        key={key}
                        className={cn(
                          "relative border-b border-line transition-colors duration-150 last:border-b-0 hover:bg-blue-tint-2 has-[button:active]:bg-blue-tint has-[button:active]:duration-0",
                          NARROW_GRID,
                          pressed && "bg-blue-tint-2",
                        )}
                      >
                        <td className="py-3 pl-4 pr-2 align-top @max-xl/experts:contents">
                          <div className="flex items-start gap-1 @max-xl/experts:pb-0.5 @max-xl/experts:pl-4 @max-xl/experts:pr-2 @max-xl/experts:pt-3">
                            {/* The whole row opens the dossier: the name's button covers it. */}
                            <button
                              type="button"
                              aria-pressed={pressed}
                              onClick={() => setOpen(pressed ? null : key)}
                              className={cn(
                                "cursor-pointer text-left text-body font-semibold text-navy after:absolute after:inset-0",
                                "focus-visible:outline-hidden focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-blue",
                              )}
                            >
                              {scrub(expert.name)}
                            </button>
                            {profile?.orcid && (
                              <ExternalLink
                                href={orcidUrl(profile.orcid)}
                                aria-label={`${scrub(expert.name)} on ORCID (opens in a new tab)`}
                                className={cn(iconButtonClass("row"), "relative z-10 -my-0.5")}
                              >
                                <ExpandIcon size={ICON_ROW} />
                              </ExternalLink>
                            )}
                          </div>
                          <p className="text-meta text-grey @max-xl/experts:col-span-3 @max-xl/experts:row-start-2 @max-xl/experts:px-4 @max-xl/experts:pb-3">
                            {scrub(marks(expert))}
                          </p>
                        </td>
                        <td className="hidden px-2 py-3 align-top text-body text-ink @4xl/experts:table-cell">
                          {expert.summary ? scrub(firstSentence(expert.summary)) : waiting ? waitingBar : null}
                        </td>
                        {[profile?.h_index, profile?.cited_by_count].map((value, at) => (
                          <td
                            key={at}
                            className={cn(
                              "whitespace-nowrap px-2 pb-3 pt-3.5 text-right align-top text-meta text-ink tabular-nums @max-xl/experts:row-start-1 @max-xl/experts:pb-0",
                              at === 0 ? "@max-xl/experts:col-start-2" : "pr-4 @max-xl/experts:col-start-3",
                            )}
                          >
                            {profile == null && waiting ? waitingBar : figure(value)}
                          </td>
                        ))}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <p className="text-meta text-grey">Citation figures from OpenAlex. "Prominent" means an h-index of 40 or more.</p>
          {organisations.length > 0 && <OrganisationsTable organisations={organisations} />}
        </div>
        {chosen !== undefined && (
          <div ref={dock} className="anim-dock-in lg:sticky lg:top-6 lg:h-[calc(100svh-12rem)] max-lg:w-full">
            <SidePanel label="Dossier" panel={panel} onClose={() => setOpen(null)}>
              <Dossier key={open} expert={chosen} lookingUp={lookingUp} />
            </SidePanel>
          </div>
        )}
      </section>
    </div>
  );
}

/** The organisations that published policy documents on the task's question:
 *  a list only, with no sort and no dossier. */
function OrganisationsTable({ organisations }: { organisations: Organisation[] }) {
  return (
    <section aria-labelledby="organisations-heading" className="mt-6 flex flex-col gap-3">
      <div>
        <h2 id="organisations-heading" className={REPORT_SECTION_HEADING_CLASS}>
          Organisations
        </h2>
        <p className="mt-1 max-w-[44em] text-body text-grey">Organisations that published policy documents on this question, from Overton.</p>
      </div>
      <div className="@container/organisations">
        <table aria-label="Organisations" className="w-full border-collapse border-y border-line text-left @max-xl/organisations:block">
          <thead className="@max-xl/organisations:block">
            <tr className={ORGANISATIONS_NARROW_GRID}>
              {/* The sortable headers' box, so the labels share the researchers' baseline. */}
              <th scope="col" className={cn(TH, "w-[32%] pl-4 @max-xl/organisations:w-auto")}>
                <span className={cn(COLUMN_HEADER_TEXT_CLASS, "inline-flex min-h-6 items-center py-1")}>Name</span>
              </th>
              <th scope="col" className={cn(TH, "w-px whitespace-nowrap text-right @max-xl/organisations:w-auto @max-xl/organisations:pr-4")}>
                <span className={cn(COLUMN_HEADER_TEXT_CLASS, "inline-flex min-h-6 items-center py-1")}>Policy documents</span>
              </th>
              <th scope="col" className={cn(TH, "pr-4 @max-xl/organisations:hidden")}>
                <span className={cn(COLUMN_HEADER_TEXT_CLASS, "inline-flex min-h-6 items-center py-1")}>Examples</span>
              </th>
            </tr>
          </thead>
          <tbody className="@max-xl/organisations:block">
            {organisations.map((organisation) => (
              <tr key={`${organisation.name}|${organisation.country ?? ""}`} className={cn("border-b border-line last:border-b-0", ORGANISATIONS_NARROW_GRID)}>
                <td className="py-3 pl-4 pr-2 align-top @max-xl/organisations:pb-1">
                  <p className="text-body font-semibold text-navy">{scrub(organisation.name)}</p>
                  {organisationMarks(organisation) !== "" && <p className="text-meta text-grey">{scrub(organisationMarks(organisation))}</p>}
                </td>
                <td className="whitespace-nowrap px-2 pb-3 pt-3.5 text-right align-top text-meta text-ink tabular-nums @max-xl/organisations:pr-4">
                  {formatCount(organisation.documents)}
                </td>
                <td className="py-3 pl-2 pr-4 align-top @max-xl/organisations:col-span-2 @max-xl/organisations:pl-4 @max-xl/organisations:pt-1">
                  <ul className="space-y-1 text-body text-ink">
                    {organisation.examples.map((example, at) => {
                      const title = scrub(example.title || "Untitled");
                      return (
                        <li key={at} className="break-words">
                          {example.url ? (
                            <ExternalLink href={example.url} className={SOURCE_TITLE_LINK_CLASS}>
                              {title}
                            </ExternalLink>
                          ) : (
                            title
                          )}
                          {example.year !== null && <span className="text-grey"> ({example.year})</span>}
                        </li>
                      );
                    })}
                  </ul>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** One expert's dossier: their record, tags, summary, why they are suggested,
 *  and their works; "Looking up…" where the record or summary is on its way. */
function Dossier({ expert, lookingUp }: { expert: Expert; lookingUp: boolean }) {
  const profile = expert.profile;
  // Their best-known works first, then this task's sources they wrote, each once.
  const seen = new Set<string>();
  const works = [
    ...(profile?.key_works ?? []).map((work) => ({ ...work, cited: work.cited_by_count })),
    ...expert.works.map((work) => ({ ...work, cited: null })),
  ].filter((work) => {
    const title = work.title.toLowerCase();
    if (seen.has(title)) return false;
    seen.add(title);
    return true;
  });
  return (
    <div className="space-y-4">
      <div>
        <h3 className="font-display text-lead font-bold text-navy">{scrub(expert.name)}</h3>
        {where(expert) !== "" && <p className="mt-0.5 text-body text-grey">{scrub(where(expert))}</p>}
        <p className="mt-0.5 text-meta text-grey">{joinFields([TIER_LABEL[expert.tier], expert.prominent && "Prominent"])}</p>
      </div>
      {lookingUp && (
        <p role="status" className="flex items-center gap-2 text-meta text-grey">
          <LiveMark />
          Looking up…
        </p>
      )}
      {profile != null && (
        <p className="flex flex-wrap gap-x-4 gap-y-1 text-meta text-grey">
          {profile.h_index !== null && (
            <span>
              h-index <b className="font-semibold text-ink tabular-nums">{formatCount(profile.h_index)}</b>
            </span>
          )}
          {profile.works_count !== null && (
            <span>
              works <b className="font-semibold text-ink tabular-nums">{formatCount(profile.works_count)}</b>
            </span>
          )}
          {profile.cited_by_count !== null && (
            <span>
              cited <b className="font-semibold text-ink tabular-nums">{formatCount(profile.cited_by_count)}</b> times
            </span>
          )}
          {profile.orcid && (
            <ExternalLink href={orcidUrl(profile.orcid)} className={SOURCE_TITLE_LINK_CLASS}>
              ORCID
            </ExternalLink>
          )}
        </p>
      )}
      {expert.summary && (
        <div>
          <ProvenanceLabel>Summary</ProvenanceLabel>
          <p className="text-body text-ink">{scrub(expert.summary)}</p>
        </div>
      )}
      {expert.reasons.length > 0 && (
        <div>
          <ProvenanceLabel>Why suggested</ProvenanceLabel>
          <div className="space-y-1 border-l-2 border-l-blue pl-3 text-body text-navy">
            {expert.reasons.map((reason) => (
              <p key={reason}>{scrub(reason)}</p>
            ))}
          </div>
        </div>
      )}
      {works.length > 0 && (
        <div>
          <ProvenanceLabel>Key works</ProvenanceLabel>
          <ul className="space-y-2">
            {works.map((work) => (
              <li key={work.title} className="border border-line px-3 py-2.5 text-body">
                <p className="font-semibold text-navy">
                  {work.url ? (
                    <ExternalLink href={work.url} className={SOURCE_TITLE_LINK_CLASS}>
                      {scrub(work.title || "Untitled")}
                    </ExternalLink>
                  ) : (
                    scrub(work.title || "Untitled")
                  )}
                </p>
                {(work.year !== null || work.cited !== null) && (
                  <p className="mt-0.5 text-meta text-grey">
                    {[work.year, work.cited !== null ? `cited ${formatCount(work.cited)} times` : null].filter((part) => part != null).join(" · ")}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
