import { Link } from "react-router";

import { useTaskReport } from "../../api/queries";
import { scrub } from "../../lib/scrub";
import { readAssessmentOf, REPORT_NEEDS_TWO } from "../../ui/brand/assessment";
import { cn } from "../../ui/brand/cn";
import { LINK_CLASS } from "../../ui/brand/inlineActions";
import { LIFECYCLE_PAGE_CLASS } from "../listPageChrome";
import { ReportPage } from "../reportPage";
import { CARD_FROM_SHORTLIST } from "./OptionCard";

/**
 * The Report tab of a scoping task. With fewer than two assessed options there
 * is no report: the tab says so and, with one, leads to that assessment.
 */
export function ReportView({ taskId }: { taskId: string }) {
  const read = useTaskReport(taskId);
  if (read.isPending) {
    return <main aria-busy="true" aria-label="Loading the report" className={`${LIFECYCLE_PAGE_CLASS} py-8`} />;
  }
  const data = read.data;
  if (data == null || (data.reason !== "one_assessed" && data.reason !== "none_assessed")) return <ReportPage>{null}</ReportPage>;
  const option = data.reason === "one_assessed" ? (data.option ?? null) : null;
  return (
    <ReportPage>
      <p className="text-body text-ink">{REPORT_NEEDS_TWO}</p>
      {option !== null && (
        <Link
          to={`/tasks/${taskId}/options/${option.option_id}`}
          state={CARD_FROM_SHORTLIST}
          className={cn(LINK_CLASS, "mt-1.5 inline-block text-body")}
        >
          {readAssessmentOf(scrub(option.name))}
        </Link>
      )}
    </ReportPage>
  );
}
