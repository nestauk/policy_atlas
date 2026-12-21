import { Fragment, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router";

import type { components } from "../api/gen/types";
import { useApiClient, useFindings, useGroups, useTask } from "../api/queries";
import { HighlightedContext } from "./ArtefactView";
import { OutputRating } from "./feedback/OutputRating";
import { track } from "../lib/analytics";
import { apiError, errorCode } from "../lib/errors";
import { scrub } from "../lib/scrub";
import { useDocumentTitle } from "../lib/title";
import { Chip } from "../ui/brand/Chip";
import { ReauthRedirect } from "../ui/feedback";
import { Tooltip } from "../ui/radix/Tooltip";
import {
  CAUSALITY_LABEL,
  CLAIM_BASIS_LABEL,
  CLAIM_LEVEL_LABEL,
  CONTEXT_LEVEL_LABEL,
  CONTEXT_TYPE_LABEL,
  DIRECTION_LABEL,
  DIRECTION_TONE,
  EFFECT_BASIS_LABEL,
  ESTIMATE_LEVEL_LABEL,
  findingLabel,
  PROFILE_LABEL,
} from "./findingsVocabulary";
import { TABLE_HEADER_TEXT_CLASS, filterChipClass } from "./sourcesPresentation";
import { LABEL_CLASS } from "../ui/brand/label";
import { cn } from "../ui/brand/cn";
import { RetryCard } from "../ui/feedback/RetryCard";
import { PROSE_LINK_CLASS } from "../ui/brand/inlineActions";
import { ListFootRow, Pagination } from "../ui/brand/list/ListFoot";
import { DisclosureChevron } from "../ui/brand/Disclosure";

type FindingOut = components["schemas"]["FindingOut"];
type IofFinding = Extract<FindingOut, { profile: "iof" }>;
type IcfFinding = Extract<FindingOut, { profile: "icf" }>;

/** The IOF expansion's statistics vocabulary — the as-built keys
 *  (`ci_lower`/`ci_upper`/`standard_error`/`i_squared`/`tau2`), never the
 *  demo's `ci`/`se`/`i2` (transcription trap 1). */
function statRows(statistics: IofFinding["statistics"]): Array<[string, string]> {
  const rows: Array<[string, string]> = [];
  if (statistics.effect_size !== null && statistics.effect_size !== undefined) {
    const type = statistics.effect_size_type;
    rows.push([
      "Effect size",
      `${statistics.effect_size}${typeof type === "string" && type !== "" ? ` (${type})` : ""}`,
    ]);
  }
  if (
    statistics.ci_lower !== null &&
    statistics.ci_lower !== undefined &&
    statistics.ci_upper !== null &&
    statistics.ci_upper !== undefined
  ) {
    rows.push(["95% CI", `[${statistics.ci_lower}, ${statistics.ci_upper}]`]);
  }
  if (statistics.standard_error !== null && statistics.standard_error !== undefined) {
    rows.push(["SE", String(statistics.standard_error)]);
  }
  if (statistics.p_value !== null && statistics.p_value !== undefined) {
    rows.push(["p", String(statistics.p_value)]);
  }
  if (statistics.n !== null && statistics.n !== undefined) rows.push(["N", String(statistics.n)]);
  if (statistics.k !== null && statistics.k !== undefined) {
    rows.push(["Studies (k)", String(statistics.k)]);
  }
  if (statistics.i_squared !== null && statistics.i_squared !== undefined) {
    rows.push(["I²", String(statistics.i_squared)]);
  }
  if (statistics.tau2 !== null && statistics.tau2 !== undefined) {
    rows.push(["τ²", String(statistics.tau2)]);
  }
  return rows;
}

function DefinitionRow({ label, value }: { label: string; value: string | null }) {
  if (value === null || value === "") return null;
  return (
    <div className="contents">
      <dt className="text-grey">{label}</dt>
      <dd className="text-navy">{scrub(value)}</dd>
    </div>
  );
}

/** The shared grounding shape: the finding's exact anchoring words. The
 *  verified tick renders only when verification actually passed. */
function ExactWords({
  taskId,
  finding,
}: {
  taskId: string;
  finding: FindingOut;
}) {
  const client = useApiClient();
  const chunkId = finding.chunk_id ?? null;
  const quote = finding.quote ?? "";
  const context = useQuery({
    queryKey: ["tasks", taskId, "finding-chunk-context", chunkId, quote],
    enabled: chunkId !== null && quote !== "",
    retry: false,
    staleTime: 5 * 60 * 1000,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/tasks/{task_id}/chunks/{chunk_id}/context",
        {
          params: {
            path: { task_id: taskId, chunk_id: chunkId ?? "" },
            query: { quote },
          },
        },
      );
      if (data === undefined) throw apiError(error, response);
      return data;
    },
  });
  return (
    <div>
      <h3 className={cn(LABEL_CLASS, "mb-2")}>
        The exact words
      </h3>
      {context.data?.context !== undefined && context.data.context !== "" ? (
        <p className="text-body text-grey">
          <HighlightedContext text={context.data.context} quote={quote} />{" "}
          {finding.quote_verified === true && (
            <span className="not-italic text-green">✓ verified</span>
          )}
        </p>
      ) : typeof quote === "string" && quote !== "" ? (
        <p className="text-body italic text-grey">
          “{scrub(quote)}”{" "}
          {finding.quote_verified === true && (
            <span className="not-italic text-green">✓ verified</span>
          )}
        </p>
      ) : (
        <p className="text-body text-grey">No anchoring quote recorded.</p>
      )}
    </div>
  );
}

function IofExpansion({ finding, taskId }: { finding: IofFinding; taskId: string }) {
  const stats = statRows(finding.statistics);
  const qualifiers = finding.stratum_qualifiers ?? [];
  return (
    <div className="grid gap-6 md:grid-cols-2">
      <div>
        <h3 className={cn(LABEL_CLASS, "mb-2")}>
          Reported numbers
        </h3>
        {stats.length === 0 && finding.estimate_level === null ? (
          <p className="text-body text-grey">
            No numbers reported — recorded as direction only.
          </p>
        ) : (
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-caption">
            {stats.map(([label, value]) => (
              <DefinitionRow key={label} label={label} value={value} />
            ))}
            <DefinitionRow label="Comparator" value={finding.comparator ?? null} />
            <DefinitionRow
              label="Estimate level"
              value={findingLabel(ESTIMATE_LEVEL_LABEL, finding.estimate_level)}
            />
            <DefinitionRow
              label="Causality by design"
              value={findingLabel(CAUSALITY_LABEL, finding.causality_by_design)}
            />
            <DefinitionRow
              label="Effect basis"
              value={findingLabel(EFFECT_BASIS_LABEL, finding.effect_basis)}
            />
            <DefinitionRow label="Geography" value={finding.study_geography ?? null} />
            <DefinitionRow label="Unit" value={finding.unit ?? null} />
            <DefinitionRow label="Setting" value={finding.setting ?? null} />
            <DefinitionRow label="Study design" value={finding.study_design ?? null} />
          </dl>
        )}
        <div className="mt-2 flex flex-wrap gap-1.5">
          {finding.is_primary === true && <Chip tone="blue">Primary outcome</Chip>}
          {qualifiers.map((qualifier, index) => (
            <Chip key={index} tone="soft">
              {Object.entries(qualifier)
                .map(([type, value]) => `${scrub(type)}: ${scrub(value)}`)
                .join(" · ")}
            </Chip>
          ))}
        </div>
      </div>
      <ExactWords taskId={taskId} finding={finding} />
    </div>
  );
}

function IcfExpansion({ finding, taskId }: { finding: IcfFinding; taskId: string }) {
  return (
    <div className="grid gap-6 md:grid-cols-2">
      <div>
        <h3 className={cn(LABEL_CLASS, "mb-2")}>
          Context detail
        </h3>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-caption">
          <DefinitionRow
            label="Context type"
            value={findingLabel(CONTEXT_TYPE_LABEL, finding.context_type)}
          />
          <DefinitionRow label="Context" value={finding.context_label ?? null} />
          <DefinitionRow label="Level" value={findingLabel(CONTEXT_LEVEL_LABEL, finding.level)} />
          <DefinitionRow
            label="Claim level"
            value={findingLabel(CLAIM_LEVEL_LABEL, finding.claim_level)}
          />
          <DefinitionRow
            label="Claim basis"
            value={findingLabel(CLAIM_BASIS_LABEL, finding.claim_basis)}
          />
          <DefinitionRow label="Unit" value={finding.unit ?? null} />
          <DefinitionRow label="Setting" value={finding.setting ?? null} />
          <DefinitionRow label="Geography" value={finding.study_geography ?? null} />
          <DefinitionRow label="Study design" value={finding.study_design ?? null} />
          <DefinitionRow label="Resources needed" value={finding.resource_requirements ?? null} />
          <DefinitionRow label="Workforce needed" value={finding.workforce_requirements ?? null} />
        </dl>
      </div>
      <ExactWords taskId={taskId} finding={finding} />
    </div>
  );
}

/** The finding's intervention-facet group label, for the "Grouped as" cell. */
function groupLabel(finding: FindingOut): string | null {
  for (const [facet, label] of Object.entries(finding.groups ?? {})) {
    if (facet.toLowerCase().replace(/ type$/, "").trim() === "intervention") return label;
  }
  return null;
}

/**
 * The text that Copy puts on the clipboard for one finding: what it says,
 * then its source.
 *
 * Args:
 *   finding: The finding.
 *
 * Returns:
 *   An effect as "intervention: outcome (direction)". An implementation
 *   finding as "intervention: claim". Then the title of the source.
 */
export function findingCopyText(finding: FindingOut): string {
  const direction =
    finding.profile === "iof" ? findingLabel(DIRECTION_LABEL, finding.effect_direction) : null;
  const says =
    finding.profile === "iof"
      ? `${finding.outcome}${direction !== null ? ` (${direction})` : ""}`
      : finding.claim;
  return scrub(`${finding.intervention}: ${says}\n\nSource:\n${finding.source_title}`);
}

function FindingRow({
  finding,
  showKind,
  expanded,
  onToggle,
  taskId,
}: {
  finding: FindingOut;
  showKind: boolean;
  expanded: boolean;
  onToggle: () => void;
  taskId: string;
}) {
  const group = groupLabel(finding);
  const directionLabel =
    finding.profile === "iof" ? findingLabel(DIRECTION_LABEL, finding.effect_direction) : null;
  const contextLabel =
    finding.profile === "icf" ? findingLabel(CONTEXT_TYPE_LABEL, finding.context_type) : null;
  return (
    <>
      <tr className="border-b border-line align-top transition-colors hover:bg-blue-tint-2">
        <td className="w-8 px-3 py-3">
          <button
            type="button"
            aria-expanded={expanded}
            aria-label={`${expanded ? "Collapse" : "Expand"} finding: ${scrub(finding.intervention)}`}
            onClick={onToggle}
            className="group -m-1.5 inline-flex h-7 w-7 cursor-pointer items-center justify-center"
          >
            <DisclosureChevron open={expanded} />
          </button>
        </td>
        {showKind && (
          <td className="px-3 py-3">
            {findingLabel(PROFILE_LABEL, finding.profile) !== null && (
              <Chip tone={finding.profile === "iof" ? "blue" : "soft"}>
                {findingLabel(PROFILE_LABEL, finding.profile)}
              </Chip>
            )}
          </td>
        )}
        <td className="max-w-[260px] px-3 py-3 text-body leading-snug text-navy">
          {scrub(finding.intervention)}
        </td>
        <td className="max-w-[240px] px-3 py-3 text-body leading-snug text-navy">
          {finding.profile === "iof" ? scrub(finding.outcome) : scrub(finding.claim)}
        </td>
        <td className="px-3 py-3">
          {finding.profile === "iof" && directionLabel !== null && (
            <Tooltip
              content={
                <span className="text-caption">
                  {[finding.unit, finding.study_design]
                    .filter((value): value is string => typeof value === "string" && value !== "")
                    .map((value) => scrub(value))
                    .join(" · ") || "No detail reported"}
                </span>
              }
            >
              <span>
                <Chip tone={DIRECTION_TONE[finding.effect_direction] ?? "soft"}>
                  {directionLabel}
                </Chip>
              </span>
            </Tooltip>
          )}
          {finding.profile === "icf" && contextLabel !== null && (
            <Chip tone="soft">{contextLabel}</Chip>
          )}
        </td>
        <td className="px-3 py-3">
          {group !== null && <Chip tone="soft">{scrub(group)}</Chip>}
        </td>
        <td className="max-w-[220px] px-3 py-3 text-body leading-snug">
          <Link
            to={`/tasks/${taskId}/sources/all?source=${encodeURIComponent(finding.source_id)}`}
            className={PROSE_LINK_CLASS}
          >
            {scrub(finding.source_title)}
          </Link>
        </td>
      </tr>
      {expanded && (
        <tr className="border-b border-line bg-paper-2">
          <td />
          <td colSpan={showKind ? 6 : 5} className="px-4 py-4">
            {finding.profile === "iof" ? (
              <IofExpansion finding={finding} taskId={taskId} />
            ) : (
              <IcfExpansion finding={finding} taskId={taskId} />
            )}
            <OutputRating
              taskId={taskId}
              type="finding"
              id={finding.finding_id}
              copyText={findingCopyText(finding)}
              className="mt-4"
            />
          </td>
        </tr>
      )}
    </>
  );
}

/**
 * Findings, both kinds (strand 6): a kind-aware table over the
 * `profile`-discriminated union — IOF rows carry intervention/outcome/
 * direction, ICF rows the context claim; both expand to their full field
 * set and the shared "exact words" grounding panel. Kind and facet filters
 * are server-side and URL-addressable (`?profile=`, `?facet=` + `?group=`).
 */
export function FindingsView() {
  const { taskId = "" } = useParams();
  const task = useTask(taskId);
  useDocumentTitle(task.data?.name, "Findings");
  const [searchParams, setSearchParams] = useSearchParams();
  const profileParam = searchParams.get("profile");
  const profile = profileParam === "iof" || profileParam === "icf" ? profileParam : undefined;
  const facet = searchParams.get("facet") ?? undefined;
  const group = searchParams.get("group") ?? undefined;
  const rawPage = Number(searchParams.get("page") ?? "1");
  const page = Number.isInteger(rawPage) && rawPage >= 1 ? rawPage : 1;

  const findings = useFindings(taskId, {
    page,
    page_size: 50,
    profile,
    facet,
    group,
  });
  const groups = useGroups(taskId);
  const [open, setOpen] = useState<string | null>(null);
  const top = useRef<HTMLParagraphElement>(null);

  const updateParams = (update: (next: URLSearchParams) => void) => {
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      update(next);
      return next;
    });
  };

  const interventionFacet =
    groups.data?.facets?.find(
      (candidate) =>
        candidate.facet.toLowerCase().replace(/ type$/, "").trim() === "intervention",
    ) ?? null;

  const rows = findings.data?.data ?? [];
  const totalItems = findings.data?.pagination.total_items ?? 0;
  const showKind = profile === undefined;

  return (
    <main className="py-8">
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Finding kind">
        {(
          [
            [undefined, "All kinds"],
            ["iof", PROFILE_LABEL.iof],
            ["icf", PROFILE_LABEL.icf],
          ] as const
        ).map(([value, label]) => (
          <button
            key={label}
            type="button"
            aria-pressed={profile === value}
            onClick={() =>
              updateParams((next) => {
                if (value === undefined) next.delete("profile");
                else next.set("profile", value);
                next.delete("page");
              })
            }
            className={filterChipClass(profile === value)}
          >
            {label}
          </button>
        ))}
      </div>

      {interventionFacet !== null && (interventionFacet.groups ?? []).length > 0 && (
        <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="Filter by group">
          <button
            type="button"
            aria-pressed={group === undefined}
            onClick={() =>
              updateParams((next) => {
                next.delete("facet");
                next.delete("group");
                next.delete("page");
              })
            }
            className={filterChipClass(group === undefined)}
          >
            All groups
          </button>
          {[...(interventionFacet.groups ?? [])]
            .sort((a, b) => (b.size ?? 0) - (a.size ?? 0))
            .slice(0, 8)
            .map((candidate) => (
              <button
                key={candidate.label}
                type="button"
                aria-pressed={group === candidate.label}
                onClick={() =>
                  updateParams((next) => {
                    if (group === candidate.label) {
                      next.delete("facet");
                      next.delete("group");
                    } else {
                      next.set("facet", interventionFacet.facet);
                      next.set("group", candidate.label);
                    }
                    next.delete("page");
                  })
                }
                className={filterChipClass(group === candidate.label)}
              >
                {scrub(candidate.label)}
              </button>
            ))}
        </div>
      )}

      {findings.isPending && (
        <div role="status" aria-busy="true" aria-label="Loading findings" className="mt-5 space-y-2">
          {Array.from({ length: 5 }).map((_, i) => (
            <div key={i} className="h-16 anim-breathe border border-line bg-paper-2" />
          ))}
        </div>
      )}

      {findings.isError &&
        (errorCode(findings.error) === "unauthenticated" ? (
          <ReauthRedirect />
        ) : (
          <RetryCard className="mt-5" copy="Findings couldn't be loaded." onRetry={() => void findings.refetch()} />
        ))}

      {findings.data !== undefined && (
        <>
          <p ref={top} className="mt-4 scroll-mt-4 text-meta text-grey" role="status">
            {totalItems} finding{totalItems === 1 ? "" : "s"}
            {profile !== undefined || group !== undefined ? " match the filters" : ""}
          </p>
          <div className="mt-2 overflow-x-auto bg-paper shadow-paper ring-1 ring-line">
            <table aria-label="Findings" className="w-full text-left">
              <thead className={`border-b border-line bg-paper-2 ${TABLE_HEADER_TEXT_CLASS}`}>
                <tr>
                  <th scope="col" className="w-8 px-3 py-2.5">
                    <span className="sr-only">Expand</span>
                  </th>
                  {showKind && (
                    <th scope="col" className="px-3 py-2.5">
                      Kind
                    </th>
                  )}
                  {["Intervention", "Outcome / claim", "Direction / context", "Grouped as", "Source"].map(
                    (heading) => (
                      <th
                        key={heading}
                        scope="col"
                        className="px-3 py-2.5"
                      >
                        {heading}
                      </th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {rows.map((finding) => (
                  <Fragment key={finding.finding_id}>
                    <FindingRow
                      finding={finding}
                      showKind={showKind}
                      expanded={open === finding.finding_id}
                      onToggle={() => {
                        if (open !== finding.finding_id) track("finding_opened", { task_id: taskId });
                        setOpen(open === finding.finding_id ? null : finding.finding_id);
                      }}
                      taskId={taskId}
                    />
                  </Fragment>
                ))}
                {rows.length === 0 && (
                  <tr>
                    <td
                      colSpan={showKind ? 7 : 6}
                      className="px-4 py-8 text-center text-body text-grey"
                    >
                      {profile !== undefined || group !== undefined
                        ? "No findings match these filters."
                        : "Findings appear here when an analysis runs at the deep setting — every finding extracted into a browsable database."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          {findings.data.pagination.total_items > findings.data.pagination.page_size && (
            <ListFootRow
              start={
                <Pagination
                  page={page}
                  totalPages={Math.ceil(findings.data.pagination.total_items / findings.data.pagination.page_size)}
                  onPage={(target) => {
                    updateParams((next) => next.set("page", String(target)));
                    // The reader starts the new page at its first row.
                    top.current?.scrollIntoView?.({ block: "start" });
                  }}
                />
              }
            />
          )}
        </>
      )}
    </main>
  );
}
