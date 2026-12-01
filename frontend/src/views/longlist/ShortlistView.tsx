import { useRef, useState } from "react";
import { Link } from "react-router";

import type { components } from "../../api/gen/types";
import { usePatchPlan, useStartAssessments, useSuggestMore } from "../../api/mutations";
import { usePlan, useRuns, useTask } from "../../api/queries";
import { actionFailedNotice, suggestConflictSentences } from "../../lib/errors";
import { scrub } from "../../lib/scrub";
import { ASSESS_LIMIT, ASSESSING_WORD, assessLabel, assessLimitLine, isAssessedNow, isAssessing } from "../../ui/brand/assessment";
import { Button } from "../../ui/brand/Button";
import { cn } from "../../ui/brand/cn";
import { LINK_CLASS } from "../../ui/brand/inlineActions";
import { REPORT_SECTION_HEADING_CLASS } from "../artefactPresentation";
import { REPORT_TITLE_CLASS, ReportPage } from "../reportPage";
import { isRunActive } from "../scopingActivity";
import { SCOPING_RUNS_PAGE_SIZE } from "../workspace/planStart";
import { RISK_APPETITE_LABELS, type RiskAppetite } from "../workspace/planVocabulary";
import {
  constraintLabel,
  holdsPlace,
  leverLabel,
  longlistTitle,
  maturityPhrase,
  ownerWord,
} from "./longlistPresentation";
import { Select } from "../../ui/brand/Select";
import { ShortlistToggle, useOptionActions } from "./optionActions";
import { usePublicView } from "../publicView";
import { useOpenAtTop } from "../../lib/openAtTop";
import { CARD_FROM_SHORTLIST } from "./OptionCard";
import { NOTE_REVIEWING_WORDS, useNoteRefresh, useRefreshShortlistNote } from "./shortlistNote";
import { ActionLine } from "../workspace/ActionLine";
import { formatCount } from "../../lib/format";
import { AssessmentLine, AssessProgress } from "./assessmentParts";

type LonglistOut = components["schemas"]["LonglistOut"];
type OptionSummaryOut = components["schemas"]["OptionSummaryOut"];
type RunOut = components["schemas"]["RunOut"];

/** The options each task's last Assess click sent, by its run: the summaries
 *  do not say which run made an assessment, so a run started on this page
 *  lists exactly its own options. After a reload the card falls back to the
 *  shortlist's current assessments. */
const RUN_OPTIONS = new Map<string, { runId: string; optionIds: string[] }>();

/** A number from one of a walk's stage summaries, when it gave one. */
function stageNumber(run: RunOut | null, stage: string, key: string): number | null {
  const value = run?.stages?.findLast((entry) => entry.stage === stage)?.summary?.[key];
  return typeof value === "number" ? value : null;
}

/** The risk appetite as the app's dropdown over the three approved answers. It
 *  patches the plan directly (no chat seeding); the server re-proposes when
 *  a longlist exists. Shared by the shortlist page (in the field's skin, full
 *  width up to 32rem, the longest answer whole on a desktop, so it fits a phone) and the plan
 *  document (compact, in its panel). */
export function RiskAppetiteSelect({
  value,
  disabled,
  onChange,
  id,
  field = false,
}: {
  value: RiskAppetite;
  disabled: boolean;
  onChange: (value: RiskAppetite) => void;
  id?: string;
  field?: boolean;
}) {
  const options = (Object.keys(RISK_APPETITE_LABELS) as RiskAppetite[]).map((key) => ({
    value: key,
    label: RISK_APPETITE_LABELS[key],
  }));
  // The shortlist page's field is 40 px; the plan document's compact one 32 px.
  return (
    <Select
      id={id}
      label="Risk appetite"
      value={value}
      options={options}
      disabled={disabled}
      onChange={onChange}
      size={field ? 40 : 32}
      className={field ? "w-full max-w-[32rem]" : undefined}
    />
  );
}

/** A bold lead-in on a line Policy Atlas wrote ("Why:", "Not covered:"),
 *  in place of an uppercase label over it. */
function LeadIn({ children }: { children: string }) {
  return <strong className="font-bold text-navy">{children}</strong>;
}

function byName(a: OptionSummaryOut, b: OptionSummaryOut): number {
  return a.name.localeCompare(b.name);
}

/** The page reads provenance defensively: it is an open object. */
function numberOf(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * The Shortlist: its own Result view beside Baseline and Longlist. The question as the
 * title; the places in two groups, each with the option's description and,
 * for a pick, Policy Atlas's reason; the not-covered note at the foot of
 * the picks; the risk appetite over Suggest more, the two controls that
 * re-propose, with a way back to the longlist beside it; Assess as the
 * page's one primary at its end, its reason in words under it while it is
 * off. Adding places happens on the longlist, where
 * every row and card carries Add to shortlist.
 */
export function ShortlistView({ taskId, longlist }: { taskId: string; longlist: LonglistOut }) {
  const task = useTask(taskId);
  // The public link reads the shortlist; it changes nothing. The
  // plan and the runs are owner-only reads, so the public link never asks.
  const publicView = usePublicView();
  const plan = usePlan(publicView ? "" : taskId);
  const patchPlan = usePatchPlan(taskId);
  const suggest = useSuggestMore(taskId);
  const startAssess = useStartAssessments(taskId);
  const walkActive = isRunActive(task.data);
  const actions = useOptionActions(taskId, walkActive);
  // A Result-tab switch opens the page at its top, focus on the title.
  const titleRef = useRef<HTMLHeadingElement>(null);
  useOpenAtTop(titleRef, "shortlist");

  const options = longlist.options ?? [];
  const placed = options.filter(holdsPlace);
  const addedByYou = placed.filter((option) => option.shortlist?.state === "added_by_you").sort(byName);
  const picks = placed.filter((option) => option.shortlist?.state === "proposed").sort(byName);
  const hasOpenOption = options.some((option) => option.state === "included" && option.shortlist == null);
  const shortlist = longlist.shortlist;
  // The public link has no plan; the longlist read carries the same fields.
  const appetite: RiskAppetite = plan.data?.scoping?.risk_appetite ?? longlist.risk_appetite ?? "mostly_tried";
  // The longlist's setting words were judged against the plan it was built
  // from; after a plan change, name no place until the Rebuild.
  const where = longlist.plan_inputs_changed ? null : (plan.data?.scoping?.where?.text ?? longlist.where ?? null);

  // A shortlist walk that could not propose (P17): the task's newest
  // parentless walk has the purpose "shortlist" and ended degraded or
  // failed. Any other walk ending that way shows nothing here.
  const runs = useRuns(publicView ? "" : taskId, { page_size: SCOPING_RUNS_PAGE_SIZE, parentless: true });
  const newest = runs.data?.data?.[0] ?? null;
  const proposalFailed =
    newest !== null && newest.purpose === "shortlist" && (newest.status === "degraded" || newest.status === "failed");

  // The assessment run: working while any option's assessment is being made.
  const assessing = startAssess.isPending || (walkActive && options.some((option) => isAssessing(option.assessment)));
  const remembered = RUN_OPTIONS.get(taskId);
  const ownRun = remembered !== undefined && (assessing || newest?.capability_run_id === remembered.runId);
  const runOptions = ownRun
    ? remembered.optionIds.flatMap((id) => options.filter((option) => option.option_id === id))
    : options.filter((option) => option.assessment?.current === true && (holdsPlace(option) || isAssessing(option.assessment)));
  const lastRunAssessed = !walkActive && newest !== null && newest.purpose === "assessment" && newest.status !== "running" && newest.status !== "paused";
  const runFailed = runOptions.filter((option) => option.assessment?.state === "failed").length;
  const runDone = {
    total: stageNumber(newest, "option_assessments", "total") ?? runOptions.length,
    assessed: stageNumber(newest, "assess_options", "assessed") ?? runOptions.filter((option) => option.assessment?.state === "assessed").length,
    failed: stageNumber(newest, "assess_options", "failed") ?? runFailed,
  };
  // Assess: the whole shortlist the first time, then the options without an
  // assessment at their current design (a failed one counts).
  const toAssess = placed.filter((option) => !isAssessedNow(option.assessment));
  const firstAssess = placed.every((option) => option.assessment == null);
  const assessOver = Math.max(0, placed.length - ASSESS_LIMIT);
  const showAssess = assessing || placed.length === 0 || toAssess.length > 0;
  const assessOff = assessing ? null : assessOver > 0 ? assessLimitLine(assessOver) : walkActive ? "A walk is running." : null;
  const startAssessRun = () => {
    const optionIds = (firstAssess ? placed : toAssess).map((option) => option.option_id);
    startAssess.mutate(undefined, { onSuccess: (started) => RUN_OPTIONS.set(taskId, { runId: started.capability_run_id, optionIds }) });
  };

  const provenance = shortlist.provenance ?? {};
  const linesCut = numberOf(provenance.document_lines_cut);
  const linesTotal = numberOf(provenance.document_lines_total);
  const footerLines: string[] = [];
  if (linesCut !== null && linesCut > 0 && linesTotal !== null) {
    footerLines.push(`Policy Atlas read ${formatCount(linesTotal - linesCut)} of ${formatCount(linesTotal)} document lines`);
  }

  // A stale shortlist re-proposes, so it needs no open option. Why Suggest
  // more is off is said in words under it, never only in a tooltip.
  const canSuggest = hasOpenOption || shortlist.stale;
  const suggestOff = walkActive ? "A walk is running." : !canSuggest ? "Nothing left to propose." : null;
  const hasNote = shortlist.note != null && shortlist.note !== "";
  // The note kept current: rewritten on opening when
  // stale, and once 3 s after the last change on the page if still stale.
  // ponytail: `note_stale` typed here until the generated types carry it.
  const noteStale = (shortlist as typeof shortlist & { note_stale?: boolean }).note_stale === true;
  const noteRefresh = useRefreshShortlistNote(taskId);
  const placesSignature = placed.map((option) => `${option.option_id}:${option.shortlist?.state}`).join(",");
  useNoteRefresh(
    () => {
      if (!noteRefresh.isPending) noteRefresh.mutate();
    },
    noteStale,
    placesSignature,
    !publicView,
  );
  // A note that changes while the page is open fades in; the one it opened with does not.
  const [openingNote] = useState(shortlist.note ?? "");
  const noteSwapped = (shortlist.note ?? "") !== openingNote;

  const renderPlaceRow = (option: OptionSummaryOut) => {
    const state = option.shortlist?.state;
    const breach = option.state === "excluded" && option.exclusion != null && option.exclusion.by !== "user";
    const footing = maturityPhrase(option.maturity, where);
    const reason = state === "proposed" ? (option.shortlist?.reason ?? "") : "";
    return (
      <li key={option.option_id} className="py-5">
        <div className="flex items-start justify-between gap-6 max-sm:flex-col max-sm:gap-2">
          <div className="min-w-0 flex-1">
            <Link
              to={`/tasks/${taskId}/options/${option.option_id}`}
              // The card's breadcrumb leads back here.
              state={CARD_FROM_SHORTLIST}
              className="text-lead font-bold text-navy underline-offset-4 hover:underline max-md:text-body"
            >
              {scrub(option.name)}
            </Link>
            {option.description !== "" && (
              <p className="mt-1.5 max-w-[62ch] text-body text-ink">{scrub(option.description)}</p>
            )}
            <p className="mt-1.5 text-meta text-grey">
              <span className="font-semibold text-navy">{scrub(leverLabel(option))}</span>
              {footing !== null && (
                <>
                  <span aria-hidden="true"> · </span>
                  <span className="sr-only">, </span>
                  {footing}
                </>
              )}
            </p>
            {reason !== "" && (
              <p className="mt-3 max-w-[62ch] border-l border-line pl-3 text-body text-ink">
                <LeadIn>Why:</LeadIn> {scrub(reason)}
              </p>
            )}
            {breach && option.exclusion != null && (
              <p className="mt-2 text-body text-ink">
                <span className="font-semibold text-red">Excluded:</span> breaks "
                {constraintLabel(scrub(option.exclusion.constraint))}". {scrub(option.exclusion.reason)}
              </p>
            )}
            <AssessmentLine taskId={taskId} optionId={option.option_id} assessment={option.assessment} fromShortlist className="mt-2" />
            {actions.notice !== null && actions.notice.optionId === option.option_id && (
              <p role="alert" className="mt-2 text-body text-red">
                {actions.notice.text}
              </p>
            )}
          </div>
          <ShortlistToggle
            actions={actions}
            optionId={option.option_id}
            shortlistState={state}
            excluded={option.state === "excluded"}
            className="-my-1 flex-none"
          />
        </div>
      </li>
    );
  };

  const noPlaces = placed.length === 0;
  const question = scrub(longlistTitle(plan.data?.scoping ?? longlist, task.data?.name));

  return (
    <ReportPage>
      {/* One header with the longlist's: "Shortlist" as the
          title, the plan's question under it in Lead Grey, no label over it. */}
      <header>
        <h1 ref={titleRef} tabIndex={-1} className={cn(REPORT_TITLE_CLASS, "outline-none")}>
          Shortlist
        </h1>
        {question !== "Longlist" && (
          <p className="mt-2 max-w-prose-measure text-lead text-grey max-md:text-body">{question}</p>
        )}
        {walkActive && (
          <p role="status" className="mt-2 text-meta text-grey">
            Shortlisting…
          </p>
        )}
      </header>

      {proposalFailed && (
        <p role="alert" className="mt-6 text-body text-red">
          Policy Atlas could not propose. Your places are unchanged.
        </p>
      )}

      {!publicView && (assessing || lastRunAssessed) && runOptions.length > 0 && (
        <AssessProgress taskId={taskId} options={runOptions} running={assessing} done={runDone} />
      )}

      {addedByYou.length > 0 && (
        <section className="mt-8">
          <h2 className={REPORT_SECTION_HEADING_CLASS}>Added by {ownerWord(task.data, publicView)}</h2>
          <ul role="list" className="mt-3 divide-y divide-line border-y border-line">
            {addedByYou.map(renderPlaceRow)}
          </ul>
        </section>
      )}

      <section className="mt-8">
        <h2 className={REPORT_SECTION_HEADING_CLASS}>Policy Atlas's picks</h2>
        {picks.length > 0 ? (
          <ul role="list" className="mt-3 divide-y divide-line border-y border-line">
            {picks.map(renderPlaceRow)}
          </ul>
        ) : (
          <p role="status" className="mt-3 border-y border-line py-5 text-body text-grey">
            {walkActive
              ? "Policy Atlas is proposing a shortlist…"
              : noPlaces
                ? "No places yet."
                : publicView
                  ? "No picks beside your places."
                  : "No picks beside your places. Suggest more asks Policy Atlas for some."}
          </p>
        )}
        {(hasNote || noteRefresh.isPending) && (
          <div className="mt-4">
            {noteRefresh.isPending ? (
              // While the note is rewritten, the Task Agent's working line in
              // its place: the turning fold mark and what it is doing;
              // the new note replaces it with the arrivals' fade.
              <ActionLine label={NOTE_REVIEWING_WORDS} live arrivalId={`shortlist-note-${taskId}`} />
            ) : (
              <p
                key={shortlist.note ?? ""}
                className={cn("max-w-[62ch] text-body text-ink", noteSwapped && "anim-swap-in")}
              >
                <LeadIn>Not covered:</LeadIn> {scrub(shortlist.note ?? "")}
              </p>
            )}
            {noteStale && !publicView && !noteRefresh.isPending && (
              <p className="mt-1 text-meta text-grey">Written before your latest changes.</p>
            )}
            {footerLines.map((line) => (
              <p key={line} className="mt-1 text-meta text-grey">
                {line}
              </p>
            ))}
          </div>
        )}
      </section>

      {/* The two controls that re-propose, one block on the left edge: the
          risk appetite over Suggest more (a secondary: the page's one primary
          is Assess), the way back to the longlist beside it.
          Stacked, it fits a 400 px screen. */}
      {publicView ? (
        <div className="mt-8">
          <p className="text-meta font-semibold text-grey">Risk appetite</p>
          <p className="mt-1.5 text-body text-ink">{RISK_APPETITE_LABELS[appetite]}</p>
        </div>
      ) : (
      <div className="print-hide mt-8">
        <label htmlFor="shortlist-risk-appetite" className="block text-meta font-semibold text-grey">
          Risk appetite
        </label>
        <div className="mt-1.5">
          <RiskAppetiteSelect
            id="shortlist-risk-appetite"
            field
            value={appetite}
            disabled={walkActive || patchPlan.isPending}
            onChange={(value) => patchPlan.mutate({ scoping: { risk_appetite: value } })}
          />
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2">
          <Button
            variant="outline"
            className="h-10"
            disabled={walkActive || !canSuggest || suggest.isPending}
            aria-describedby={suggestOff !== null ? "shortlist-suggest-off" : undefined}
            onClick={() => suggest.mutate()}
          >
            Suggest more
          </Button>
          <Link to={`/tasks/${taskId}/result`} className={cn(LINK_CLASS, "text-meta")}>
            Add more from the longlist
          </Link>
        </div>
        {suggestOff !== null && (
          <p id="shortlist-suggest-off" className="mt-2 text-meta text-grey">
            {suggestOff}
          </p>
        )}
        {shortlist.stale && !walkActive && (
          <p className="mt-2 text-meta text-grey">The plan has changed. Suggest more to update the picks.</p>
        )}
      </div>
      )}
      {patchPlan.isError && (
        <p role="alert" className="mt-2 text-body text-red">
          {actionFailedNotice(patchPlan.error, "The appetite couldn't be changed. Try again.")}
        </p>
      )}
      {suggest.isError && (
        <p role="alert" className="mt-2 text-body text-red">
          {actionFailedNotice(suggest.error, "Policy Atlas couldn't start. Try again.", suggestConflictSentences)}
        </p>
      )}

      {/* The page's one primary; while it is off its reason is a line of
          words under it, not a tooltip. After a run with nothing new to
          assess it goes. */}
      {!publicView && showAssess && (
        <div className="mt-10 border-t border-line pt-6">
          <Button
            variant="primary"
            disabled={assessing || placed.length === 0 || assessOff !== null}
            aria-describedby={assessOff !== null ? "shortlist-assess-off" : undefined}
            onClick={startAssessRun}
          >
            {assessing ? ASSESSING_WORD : assessLabel(firstAssess, firstAssess ? placed.length : toAssess.length)}
          </Button>
          {assessOff !== null && (
            <p id="shortlist-assess-off" className="mt-2 text-meta text-grey">
              {assessOff}
            </p>
          )}
          {startAssess.isError && (
            <p role="alert" className="mt-2 text-body text-red">
              {actionFailedNotice(startAssess.error, "Policy Atlas couldn't start. Try again.")}
            </p>
          )}
        </div>
      )}
    </ReportPage>
  );
}
