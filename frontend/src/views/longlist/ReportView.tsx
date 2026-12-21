import { Fragment, useState } from "react";
import { Link, useSearchParams } from "react-router";

import type { components } from "../../api/gen/types";
import { useRewriteReport, useStartAssessments } from "../../api/mutations";
import { useLonglist, useTask, useTaskReport } from "../../api/queries";
import { actionFailedNotice } from "../../lib/errors";
import { scrub } from "../../lib/scrub";
import {
  assessLabel,
  COMPARISON_COLUMNS,
  isAssessing,
  notInReportLine,
  outOfDateLine,
  READ_ASSESSMENT,
  READ_BASELINE,
  readAssessmentOf,
  REPORT_LINE,
  REPORT_NEEDS_TWO,
  REPORT_NOT_WRITTEN,
  REPORT_STATE_WORD,
  REWRITE_REPORT,
} from "../../ui/brand/assessment";
import { Button } from "../../ui/brand/Button";
import { StatusMark } from "../../ui/brand/Card";
import { cn } from "../../ui/brand/cn";
import { LINK_CLASS } from "../../ui/brand/inlineActions";
import { SOURCE_TITLE_LINK_CLASS } from "../../ui/brand/reference";
import { CAPTION_LABEL_CLASS } from "../../ui/brand/label";
import {
  FullReportExpandAllButton,
  FullReportExpandProvider,
  SectionDisclosure,
  sectionAnchor,
  type OutlineSection,
} from "../ArtefactOutline";
import { downloadFilename, sectionNavLabel, triggerTextDownload } from "../artefactPresentation";
import { AnnotatedProse, ClaimPanel, orderSections, ReferencesSection, sectionCopyText, SourceDossier } from "../ArtefactView";
import { OutputRating } from "../feedback/OutputRating";
import { DownloadMenu } from "../DownloadMenu";
import { OutputQuestion } from "../feedback/OutputQuestion";
import { ReferencesMissingPaper } from "../feedback/MissingPaper";
import { SCOPING_QUESTIONS } from "../feedback/questions";
import { LIFECYCLE_PAGE_CLASS } from "../listPageChrome";
import { usePublicView } from "../publicView";
import { REPORT_TITLE_CLASS, ReportPage } from "../reportPage";
import { isRunActive } from "../scopingActivity";
import { resultHref } from "../workspace/runProgress";
import { comparisonName, comparisonRows, reportMarkdown, sectionKey } from "./assessmentPresentation";
import { cardPath } from "./assessmentParts";
import { CARD_FROM_REPORT } from "./OptionCard";

type ScopingReportOut = components["schemas"]["ScopingReportOut"];
type SectionOut = components["schemas"]["SectionOut"];
type Claim = NonNullable<Parameters<typeof ClaimPanel>[0]["claim"]>;

/** Sections open on arrival: the comparison is the report's centre, the background its frame. */
const OPEN_AT_FIRST = new Set(["background", "comparison"]);

/**
 * The comparison of options: a row for each option, current policy first,
 * and the five columns, drawn from the stored rows, never from prose. No
 * sort, rank or total. A narrow screen stacks each row as its name over its
 * five lines.
 */
function ComparisonTable({ taskId, report }: { taskId: string; report: ScopingReportOut }) {
  return (
    <table className="mt-6 w-full table-fixed border-collapse text-meta max-md:block">
      <thead className="max-md:hidden">
        <tr className="border-b border-line">
          <th scope="col" className={cn(CAPTION_LABEL_CLASS, "w-[20%] pb-2 pr-3 text-left align-bottom")}>
            Option
          </th>
          {COMPARISON_COLUMNS.map(([key, label]) => (
            <th key={key} scope="col" className={cn(CAPTION_LABEL_CLASS, "pb-2 pr-3 text-left align-bottom last:pr-0")}>
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-line border-b border-line max-md:block max-md:border-t">
        {comparisonRows(report).map((row, index) => {
          const name = scrub(comparisonName(row));
          // Current policy opens the baseline; an option its own assessment.
          const target = row.current_policy
            ? { to: resultHref(taskId, "baseline"), state: undefined, words: READ_BASELINE }
            : row.option_id != null
              ? { to: cardPath(taskId, row.option_id), state: CARD_FROM_REPORT, words: READ_ASSESSMENT }
              : null;
          return (
            <tr key={row.option_id ?? `row-${index}`} className={cn("break-inside-avoid align-top max-md:block max-md:py-3", row.current_policy && "bg-paper-2")}>
              <th scope="row" className="py-3 pr-3 text-left text-body font-semibold text-navy max-md:block max-md:p-0 max-md:pb-1.5">
                {target !== null ? (
                  // The name opens what the row stands for; the words under it say
                  // so, and stay out of its accessible name and out of print.
                  <Link to={target.to} state={target.state} className="group block">
                    <span className={SOURCE_TITLE_LINK_CLASS}>{name}</span>
                    <span aria-hidden="true" className={cn(LINK_CLASS, "print-hide mt-0.5 block text-meta group-hover:underline")}>
                      {target.words}
                    </span>
                  </Link>
                ) : (
                  name
                )}
              </th>
              {COMPARISON_COLUMNS.map(([key, label]) => (
                <td key={key} className="py-3 pr-3 text-ink last:pr-0 max-md:grid max-md:grid-cols-[9rem_minmax(0,1fr)] max-md:gap-x-3 max-md:p-0 max-md:py-0.5">
                  <span className="text-grey md:hidden">{label}</span>
                  <span>{scrub(row[key])}</span>
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/**
 * The Report tab of a scoping task: the report that compares the assessed
 * options, as an options paper. Its title is the writer's, the scope line
 * under it; Key findings, then Show all and each section through the report's
 * parts, the comparison as a table of options, each option's name the way to
 * its own assessment. Out of date, a line over the title says
 * which options it covers, with the way to bring it up to date; up to date
 * with shortlisted options not assessed, a line says how many. With fewer
 * than two assessed options there is no report: the tab says so and, with
 * one, leads to that assessment.
 */
export function ReportView({ taskId }: { taskId: string }) {
  const read = useTaskReport(taskId);
  const task = useTask(taskId);
  const isPublicView = usePublicView();
  const longlist = useLonglist(taskId);
  const assess = useStartAssessments(taskId);
  const rewrite = useRewriteReport(taskId);
  const [claim, setClaim] = useState<Claim | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const dossierSource = searchParams.get("source");
  const setSource = (value: string | null) =>
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      if (value === null) next.delete("source");
      else next.set("source", value);
      return next;
    });

  if (read.isPending) {
    return <main aria-busy="true" aria-label="Loading the report" className={`${LIFECYCLE_PAGE_CLASS} py-8`} />;
  }
  const data = read.data;
  const running = isRunActive(task.data) || assess.isPending || rewrite.isPending;
  const toAssess = data?.to_assess ?? 0;
  // The report waits while any option is still being assessed, as the progress card says.
  const waiting = assess.isPending || (longlist.data?.options ?? []).some((option) => isAssessing(option.assessment));

  // The way to bring the report up to date: assess what is new, else rewrite it.
  const action = (
    <div className="print-hide mt-3">
      {running ? (
        <p role="status" className="inline-flex items-center gap-2 text-meta text-grey">
          <StatusMark tone="running" breathing />
          {REPORT_LINE}: {waiting ? REPORT_STATE_WORD.waiting : REPORT_STATE_WORD.writing}
        </p>
      ) : toAssess > 0 ? (
        <Button variant="primary" onClick={() => assess.mutate()}>
          {assessLabel(false, toAssess)}
        </Button>
      ) : (
        <Button variant="primary" onClick={() => rewrite.mutate()}>
          {REWRITE_REPORT}
        </Button>
      )}
      {assess.isError && (
        <p role="alert" className="mt-2 text-body text-red">
          {actionFailedNotice(assess.error, "Policy Atlas couldn't start. Try again.")}
        </p>
      )}
      {rewrite.isError && (
        <p role="alert" className="mt-2 text-body text-red">
          {actionFailedNotice(rewrite.error, "The report couldn't be rewritten. Try again.")}
        </p>
      )}
    </div>
  );

  if (data == null || data.report == null) {
    const option = data?.reason === "one_assessed" ? (data.option ?? null) : null;
    return (
      <ReportPage>
        {data?.reason === "not_written" ? (
          <>
            <p className="text-body text-ink">{REPORT_NOT_WRITTEN}</p>
            {action}
          </>
        ) : data?.reason === "one_assessed" || data?.reason === "none_assessed" ? (
          <>
            <p className="text-body text-ink">{REPORT_NEEDS_TWO}</p>
            {option !== null && (
              <Link to={cardPath(taskId, option.option_id)} state={CARD_FROM_REPORT} className={cn(LINK_CLASS, "mt-1.5 inline-block text-body")}>
                {readAssessmentOf(scrub(option.name))}
              </Link>
            )}
          </>
        ) : null}
      </ReportPage>
    );
  }

  // The route's inline type widens a span to `number[]`; the schema's is the pair.
  const report = data.report as ScopingReportOut;
  const page = report.page;
  const keyed = report.sections ?? [];
  const sections = orderSections((page?.sections ?? []) as SectionOut[]);
  // The writer's title (the backend falls back to the question), then the task's name.
  const written = (page?.title ?? "").trim();
  const title = scrub(written !== "" ? written : (task.data?.name ?? "Report"));
  // Show all sits under Key findings, over the first section it opens.
  const firstFolding = sections.findIndex((section) => section.role !== "key_findings");
  const assessed = comparisonRows(report).filter((row) => row.option_id != null && !row.current_policy);
  const entries = sections.map((section, index) => ({ id: sectionAnchor(section.title, index), title: sectionNavLabel(section, Infinity) }));
  // The use-intent question opens at the conclusions, as on an Evidence search
  // report. This report has no such section now, so it is the last section.
  const conclusionsAt = sections.findIndex((section) => section.role === "conclusions");
  const useIntentTriggerAt = conclusionsAt === -1 ? sections.length - 1 : conclusionsAt;

  return (
    <ReportPage entries={entries}>
      <header className="mb-8">
        {report.out_of_date && (
          <div className="mb-6 border-l-2 border-line-2 pl-4">
            <p className="text-body text-ink">{outOfDateLine(report.covers.map((cover) => scrub(cover.name)))}</p>
            {action}
          </div>
        )}
        {!report.out_of_date && toAssess > 0 && <p className="mb-6 text-body text-grey">{notInReportLine(toAssess)}</p>}
        <div className="flex items-start justify-between gap-6 max-sm:flex-col-reverse max-sm:gap-3">
          <h1 className={REPORT_TITLE_CLASS}>{title}</h1>
          <div className="flex-none pt-2 max-sm:pt-0">
            <DownloadMenu
              items={[
                { label: "PDF", onSelect: () => window.print() },
                {
                  label: "Markdown",
                  onSelect: () => triggerTextDownload(downloadFilename(title, "md"), reportMarkdown(report, title), "text/markdown"),
                },
              ]}
            />
          </div>
        </div>
        {report.scope_line != null && report.scope_line !== "" && (
          <p className="mt-2 max-w-prose-measure text-body text-grey">{scrub(report.scope_line)}</p>
        )}
      </header>

      <FullReportExpandProvider>
        {sections.map((section, index) => {
          const key = sectionKey(section, keyed)?.key;
          const id = sectionAnchor(section.title, index);
          return (
            <Fragment key={id}>
              {index === firstFolding && (
                <div className="mb-6 flex justify-end">
                  <FullReportExpandAllButton />
                </div>
              )}
              <SectionDisclosure id={id} section={section as OutlineSection} collapsible={section.role !== "key_findings"} defaultOpen={OPEN_AT_FIRST.has(key ?? "")}>
                {/* `group`: the section's action row shows on hover or focus of the section. */}
                <div className="group">
                {(section.blocks ?? []).map((block) => (
                  <AnnotatedProse key={block.block_id} block={block} onOpenClaim={setClaim} />
                ))}
                {key === "background" && (
                  <Link to={`/tasks/${taskId}/result?view=baseline`} className={cn(LINK_CLASS, "mt-4 inline-block text-body")}>
                    {READ_BASELINE}
                  </Link>
                )}
                {/* Each option's own assessment, under the prose and apart from it. */}
                {key === "options" && assessed.length > 0 && (
                  <ul role="list" className="print-hide mt-4 space-y-1.5 text-body">
                    {assessed.map((row) => (
                      <li key={row.option_id}>
                        <Link to={cardPath(taskId, row.option_id ?? "")} state={CARD_FROM_REPORT} className={LINK_CLASS}>
                          {readAssessmentOf(scrub(comparisonName(row)))}
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
                {key === "comparison" && <ComparisonTable taskId={taskId} report={report} />}
                <OutputRating
                  taskId={taskId}
                  type="section"
                  id={section.blocks?.[0]?.block_id}
                  copyText={sectionCopyText(section.blocks ?? [], page?.references ?? [])}
                  className="mt-2"
                />
                </div>
              </SectionDisclosure>
            </Fragment>
          );
        })}

        {(page?.references ?? []).length > 0 && (
          <ReferencesSection
            references={page?.references ?? []}
            onOpenReference={setSource}
            // In-app feedback, element B: under the open reference list.
            foot={<ReferencesMissingPaper taskId={taskId} artefactId={page?.artefact_id} />}
          />
        )}
      </FullReportExpandProvider>

      {/* In-app feedback, element C. The answer is about this report's
          artefact, so a rewritten report is asked about again. While a
          follow-up is due, the same trigger asks it. The component checks
          the flags. */}
      {!isPublicView && page != null && sections.length > 0 && (
        <OutputQuestion
          taskId={taskId}
          artefactId={page.artefact_id}
          questions={SCOPING_QUESTIONS}
          triggerId={sectionAnchor(sections[useIntentTriggerAt].title, useIntentTriggerAt)}
        />
      )}

      <ClaimPanel
        taskId={taskId}
        claim={claim}
        onClose={() => setClaim(null)}
        onOpenDossier={(sourceRef) => {
          setClaim(null);
          setSource(sourceRef);
        }}
      />
      {dossierSource !== null && <SourceDossier taskId={taskId} sourceRef={dossierSource} onClose={() => setSource(null)} />}
    </ReportPage>
  );
}
