/**
 * "Expected a paper that isn't here?" and "Should have been kept"
 * (in-app feedback, element B).
 *
 * The prompt takes a DOI, a URL or a title. The server works out which paper it
 * is and at which pipeline stage it was lost; the user never chooses a stage.
 * The answer can take longer than the request: the prompt says it is checking
 * until the lookup's end arrives on the task's stream.
 */
import { useId, useState, type FormEvent } from "react";
import { Link } from "react-router";

import {
  useFeedback,
  useReportMissingPaper,
  useRetractFeedback,
  useSubmitFeedback,
  type FeedbackBody,
  type FeedbackRecord,
} from "../../api/feedback";
import { Button } from "../../ui/brand/Button";
import { DocumentPlusIcon } from "../../ui/brand/icons";
import { PROSE_LINK_CLASS, QUIET_CONTROL_CLASS } from "../../ui/brand/inlineActions";
import { actionFailedNotice } from "../../lib/errors";
import { feedbackEnabled } from "../../lib/feedback";
import { usePublicView } from "../publicView";

type MissingPaperBody = Extract<FeedbackBody, { kind: "missing_paper" }>;
type FailureStage = NonNullable<NonNullable<FeedbackRecord["resolution"]>["failure_stage"]>;

const FIELD_CLASS =
  "w-full border border-line-2 bg-paper px-3 text-body text-navy outline-none focus:border-blue";

/** What the user reads for each stage. A stage with `found` links to the paper. */
const CONFIRMATIONS: Readonly<Record<FailureStage, { text: string; found: boolean }>> = {
  cited: { text: "This paper is in the report's references.", found: true },
  not_cited: {
    text: "The search found this paper, but the report does not cite it.",
    found: true,
  },
  not_selected: {
    text: "The search found this paper, but the report does not cite it.",
    found: true,
  },
  acquired_only: {
    text: "The search found this paper, but the report does not cite it.",
    found: true,
  },
  screened_out_s2: {
    text: "The search found this paper, but screening removed it. Recorded as a screening override.",
    found: false,
  },
  screened_out_s1: {
    text: "The search found this paper, but screening removed it. Recorded as a screening override.",
    found: false,
  },
  not_retrieved: {
    text: "The search did not find this paper. Added to the checks we run on every search update.",
    found: false,
  },
  unresolved: {
    text: "Thanks — we couldn't match this automatically; we'll review it.",
    found: false,
  },
};

/**
 * The line that replaces the prompt after a report: pending, then the stage's words.
 *
 * Args:
 *   taskId: The task.
 *   record: The newest read of the record.
 *   gaveUp: True when the lookup failed or no word of it came.
 */
function Confirmation({
  taskId,
  record: latest,
  gaveUp,
}: {
  taskId: string;
  record: FeedbackRecord;
  gaveUp: boolean;
}) {
  const stage = latest.resolution?.failure_stage ?? null;
  if (stage === null) {
    return (
      <p role="status" className="text-meta text-grey">
        {gaveUp
          ? "We couldn't check this just now. Your report is saved."
          : "Checking where this paper went…"}
      </p>
    );
  }
  const { text, found } = CONFIRMATIONS[stage];
  return (
    <p role="status" className="text-meta text-navy">
      {text}
      {found && latest.resolution?.resolved_id != null && (
        <>
          {" "}
          <Link
            to={`/tasks/${taskId}/sources/all?status=all&source=${latest.resolution.resolved_id}`}
            className={PROSE_LINK_CLASS}
          >
            Open it in All sources
          </Link>
        </>
      )}
    </p>
  );
}

/**
 * The missing-paper prompt: one line of icon, label, input and button, at the
 * foot of the Sources table and of the report's open References list. It is
 * its own container, and it stacks when it is narrower than 40 rem. The
 * container classes are whole strings: Tailwind finds a class only when the
 * source has its full name. After the report, the confirmation replaces the
 * line.
 *
 * Args:
 *   taskId: The task.
 *   artefactId: The report that the prompt is under. It names the run. Absent
 *     on the Sources tab.
 *   surface: Where the prompt is.
 */
export function MissingPaperPrompt({
  taskId,
  artefactId,
  surface,
}: {
  taskId: string;
  artefactId?: string;
  surface: MissingPaperBody["surface"];
}) {
  const uid = useId();
  const submit = useReportMissingPaper(taskId);
  const [rawInput, setRawInput] = useState("");
  const [why, setWhy] = useState("");
  const [whyOpen, setWhyOpen] = useState(false);
  // "Add another" puts the input back; the keyboard's focus goes with it.
  const [again, setAgain] = useState(false);
  const reported = submit.data ?? submit.stored;

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (rawInput.trim() === "") return;
    submit.mutate({
      kind: "missing_paper",
      surface,
      task_id: taskId,
      artefact_id: artefactId ?? null,
      raw_input: rawInput.trim(),
      why: why.trim() || null,
    });
  };
  const addAnother = () => {
    submit.reset();
    setRawInput("");
    setWhy("");
    setWhyOpen(false);
    setAgain(true);
  };

  const frame = "border border-dashed border-line-2 bg-paper-2 px-4 py-3";
  if (reported !== undefined) {
    return (
      <div data-testid="missing-paper-prompt" className={`mt-4 print:hidden ${frame} flex flex-wrap items-center gap-4`}>
        <Confirmation taskId={taskId} record={reported} gaveUp={submit.isError} />
        <button type="button" onClick={addAnother} className={`text-meta ${QUIET_CONTROL_CLASS}`}>
          Add another
        </button>
      </div>
    );
  }
  return (
    <div data-testid="missing-paper-prompt" className="@container mt-4 print:hidden">
    <form
      onSubmit={onSubmit}
      className={`${frame} flex flex-col gap-4 @min-[40rem]:flex-row @min-[40rem]:items-start`}
    >
      <span className="flex items-center gap-2 @min-[40rem]:min-h-11">
        <DocumentPlusIcon className="shrink-0 text-grey" />
        <label htmlFor={`${uid}-paper`} className="whitespace-nowrap text-meta font-semibold text-navy">
          Expected a paper that isn't here?
        </label>
      </span>
      <div className="flex min-w-0 flex-1 flex-col items-start gap-2">
        <input
          id={`${uid}-paper`}
          type="text"
          value={rawInput}
          maxLength={500}
          autoFocus={again}
          placeholder="Paste a DOI, web address or title"
          onChange={(event) => setRawInput(event.target.value)}
          className={`min-h-11 ${FIELD_CLASS}`}
        />
        {whyOpen ? (
          <>
            <label htmlFor={`${uid}-why`} className="text-meta font-semibold text-navy">
              Why does it matter? <span className="font-normal text-grey">(optional)</span>
            </label>
            <textarea
              id={`${uid}-why`}
              rows={2}
              value={why}
              maxLength={2000}
              autoFocus
              onChange={(event) => setWhy(event.target.value)}
              className={`py-2.5 ${FIELD_CLASS}`}
            />
          </>
        ) : (
          <button type="button" onClick={() => setWhyOpen(true)} className={`text-meta ${QUIET_CONTROL_CLASS}`}>
            Add why it matters (optional)
          </button>
        )}
        {submit.isError && (
          <p role="alert" className="text-meta text-red">
            {actionFailedNotice(submit.error, "We could not send this. Try again.")}
          </p>
        )}
      </div>
      <Button
        type="submit"
        variant="outline"
        className="min-h-11 self-start"
        disabled={submit.isPending || rawInput.trim() === ""}
      >
        Check this search
      </Button>
    </form>
    </div>
  );
}

/**
 * The missing-paper prompt for the foot of a reference list
 * (`surface = report_foot`). Every reference list gives it to
 * `ReferencesSection` as its `foot`, so the rule is in one place: for
 * signed-in readers only, and only when the element is on.
 *
 * Args:
 *   taskId: The task.
 *   artefactId: The report that the list is in, when the page knows it.
 *     Without it the server uses the newest run of the task.
 */
export function ReferencesMissingPaper({ taskId, artefactId }: { taskId: string; artefactId?: string }) {
  const isPublicView = usePublicView();
  if (!feedbackEnabled("missing_paper") || isPublicView) return null;
  return <MissingPaperPrompt taskId={taskId} artefactId={artefactId} surface="report_foot" />;
}

/**
 * "Should have been kept" on one screened-out row. A toggle with no free text:
 * a second click retracts it.
 *
 * Args:
 *   taskId: The task.
 *   sourceId: The document's task source identity.
 *   title: The document's title, for the button's name.
 *   className: Placement of the button.
 */
export function ScreeningOverrideButton({
  taskId,
  sourceId,
  title,
  className,
}: {
  taskId: string;
  sourceId: string;
  title: string;
  className?: string;
}) {
  const overrides = useFeedback(taskId, "screening_override");
  const submit = useSubmitFeedback(taskId);
  const retract = useRetractFeedback(taskId, "screening_override");
  const override = overrides.data?.find((record) => record.target_id === sourceId);
  return (
    <div className={className}>
      <Button
        variant="outline"
        size="sm"
        className="min-h-11 print:hidden"
        aria-pressed={override !== undefined}
        aria-label={`Should have been kept: ${title}`}
        disabled={submit.isPending || retract.isPending}
        onClick={() =>
          override !== undefined
            ? retract.mutate(override.feedback_event_id)
            : submit.mutate({
                kind: "screening_override",
                surface: "screened_out_row",
                task_id: taskId,
                source_id: sourceId,
              })
        }
      >
        {override !== undefined ? "Marked: should have been kept" : "Should have been kept"}
      </Button>
      {(submit.isError || retract.isError) && (
        <p role="alert" className="mt-1 text-meta text-red">
          We could not save this. Try again.
        </p>
      )}
    </div>
  );
}
