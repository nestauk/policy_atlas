import { Link } from "react-router";

import type { components } from "../../api/gen/types";
import { useOptionAssessment } from "../../api/queries";
import { scrub } from "../../lib/scrub";
import {
  ASSESSED_WORD,
  assessedLine,
  assessingHeading,
  assessmentFailedLine,
  assessmentStateWord,
  isAssessing,
  OPEN_REPORT,
  READ_ASSESSMENT,
  REPORT_LINE,
  REPORT_STATE_WORD,
} from "../../ui/brand/assessment";
import { Card, StatusMark, type StatusTone } from "../../ui/brand/Card";
import { cn } from "../../ui/brand/cn";
import { LINK_CLASS } from "../../ui/brand/inlineActions";
import { CARD_FROM_SHORTLIST } from "./OptionCard";

type OptionSummaryOut = components["schemas"]["OptionSummaryOut"];
type AssessmentStateOut = components["schemas"]["OptionAssessmentStateOut"];

/** The way to an option's card, which holds its assessment. */
export function cardPath(taskId: string, optionId: string): string {
  return `/tasks/${taskId}/options/${optionId}`;
}

/**
 * An option's assessment on its shortlist or longlist row: "Assessed" with the
 * way to it, or the line that says it did not finish. Nothing while it is being
 * made (the progress card shows that) or when there is none.
 */
export function AssessmentLine({
  taskId,
  optionId,
  assessment,
  fromShortlist = false,
  className,
}: {
  taskId: string;
  optionId: string;
  assessment: AssessmentStateOut | null | undefined;
  /** On the shortlist: the card's breadcrumb leads back there. */
  fromShortlist?: boolean;
  className?: string;
}) {
  if (assessment?.state === "failed") {
    return <p className={cn("max-w-[62ch] text-body text-ink", className)}>{scrub(assessmentFailedLine(assessment.failure_reason))}</p>;
  }
  if (assessment?.state !== "assessed") return null;
  return (
    <p className={cn("flex flex-wrap items-baseline gap-x-3 text-meta", className)}>
      <span className="inline-flex items-center gap-1.5 font-semibold text-navy">
        <StatusMark tone="complete" />
        {ASSESSED_WORD}
      </span>
      <Link to={cardPath(taskId, optionId)} state={fromShortlist ? CARD_FROM_SHORTLIST : undefined} className={LINK_CLASS}>
        {READ_ASSESSMENT}
      </Link>
    </p>
  );
}

const TONE: Record<AssessmentStateOut["state"], StatusTone> = {
  queued: "idle",
  searching: "running",
  reading: "running",
  analysing: "running",
  writing: "running",
  assessed: "complete",
  failed: "failed",
};

/** One option's line on the progress card: its name, then its state in words. */
function ProgressLine({ taskId, option }: { taskId: string; option: OptionSummaryOut }) {
  const state = option.assessment?.state ?? "queued";
  // While it reads, how many documents it holds, when the assessment says.
  const detail = useOptionAssessment(taskId, option.option_id, { enabled: state === "reading" });
  const held = state === "reading" ? (detail.data?.basis?.held ?? null) : null;
  const word = assessmentStateWord(state, held);
  return (
    <li className="flex items-baseline justify-between gap-x-6 gap-y-0.5 py-2.5 max-sm:flex-col">
      <span className="min-w-0 text-body text-ink">{scrub(option.name)}</span>
      <span className="inline-flex flex-none items-center gap-2 whitespace-nowrap text-meta">
        <StatusMark tone={TONE[state]} breathing={TONE[state] === "running"} />
        {state === "assessed" ? (
          <Link to={cardPath(taskId, option.option_id)} state={CARD_FROM_SHORTLIST} className={LINK_CLASS}>
            {word}
          </Link>
        ) : (
          <span className={state === "failed" ? "font-semibold text-red" : "text-grey"}>{word}</span>
        )}
      </span>
    </li>
  );
}

/**
 * The assessment run's progress card, above the shortlist: a line for each
 * option with its state in words, then the report. Once the run is over the
 * option lines go and one sentence says how it ended. Never a percent, a time
 * or a pause.
 *
 * Args:
 *   taskId: The task.
 *   options: The run's options, in shortlist order.
 *   running: The run is still working.
 *   done: Once the run has ended, the shortlisted options assessed now, those plus the failed ones, and the failed ones.
 *   reportReady: Two or more options are assessed, so "Open the report" leads somewhere.
 */
export function AssessProgress({
  taskId,
  options,
  running,
  done,
  reportReady,
}: {
  taskId: string;
  options: OptionSummaryOut[];
  running: boolean;
  done: { assessed: number; total: number; failed: number };
  /** Two or more options are assessed, so a report exists to open. */
  reportReady: boolean;
}) {
  if (!running) {
    return (
      <Card role="status" className="mt-8 px-5 py-4">
        <p className="text-body text-ink">{assessedLine(done.assessed, done.total, done.failed, reportReady)}</p>
        {reportReady && (
          <Link to={`/tasks/${taskId}/result?view=report`} className={cn(LINK_CLASS, "mt-1.5 inline-block text-body")}>
            {OPEN_REPORT}
          </Link>
        )}
      </Card>
    );
  }
  const waiting = options.some((option) => isAssessing(option.assessment));
  const report = waiting ? REPORT_STATE_WORD.waiting : REPORT_STATE_WORD.writing;
  return (
    <Card className="mt-8 px-5 pb-2 pt-4" aria-busy="true">
      <h2 className="text-body font-bold text-navy">{assessingHeading(options.length)}</h2>
      <ul role="list" className="mt-2 divide-y divide-line border-t border-line">
        {options.map((option) => (
          <ProgressLine key={option.option_id} taskId={taskId} option={option} />
        ))}
        <li className="flex items-baseline justify-between gap-x-6 gap-y-0.5 py-2.5 max-sm:flex-col">
          <span className="text-body font-semibold text-navy">{REPORT_LINE}</span>
          <span className="inline-flex flex-none items-center gap-2 whitespace-nowrap text-meta text-grey">
            <StatusMark tone={waiting ? "idle" : "running"} breathing={!waiting} />
            {report}
          </span>
        </li>
      </ul>
    </Card>
  );
}
