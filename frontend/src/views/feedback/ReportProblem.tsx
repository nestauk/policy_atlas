/**
 * "Report a problem" (in-app feedback, element E).
 *
 * A warning-sign button in the header of every signed-in page, beside the
 * account button. It opens the one modal of the feedback work. The report goes to the Policy Atlas team with the run,
 * the page and the browser attached.
 */
import { useId, useState, type FormEvent } from "react";
import { useLocation } from "react-router";

import { useSubmitFeedback } from "../../api/feedback";
import type { components } from "../../api/gen/types";
import { useMe } from "../../api/queries";
import { Button } from "../../ui/brand/Button";
import { Checkbox } from "../../ui/brand/Checkbox";
import { cn } from "../../ui/brand/cn";
import { iconButtonClass } from "../../ui/brand/icons";
import { Sheet, SheetContent } from "../../ui/radix/Sheet";

type Task = components["schemas"]["TaskOut"];

/** The headings the description box starts with. */
const DESCRIPTION_TEMPLATE =
  "What you were doing:\n\nWhat you expected:\n\nWhat happened instead:\n";

/** How many characters of a run id the "Attached automatically" box shows. */
const SHORT_RUN_ID_CHARS = 8;

/**
 * What the report attaches with no input from the user.
 *
 * Args:
 *   task: The open task, or undefined on a page with no task.
 *   page: The page path.
 *   now: The browser's clock.
 *
 * Returns:
 *   The attached fields. `runId` and the step are null when there is no run.
 */
export function attachedContext(task: Task | undefined, page: string, now: Date) {
  const run = task?.active_run ?? task?.latest_run ?? null;
  return {
    runId: run?.capability_run_id ?? null,
    version: import.meta.env.VITE_PA_VERSION || "unknown",
    page,
    stepReached: run?.stage_label ?? run?.stage ?? null,
    stepStatus: run?.status ?? null,
    browser: navigator.userAgent,
    time: now,
  };
}

/**
 * The header button and its modal.
 *
 * Args:
 *   task: The open task, or undefined on a page with no task (the report is
 *     then stored with no run).
 */
export function ReportProblem({ task }: { task: Task | undefined }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        aria-label="Report a problem"
        title="Report a problem"
        onClick={() => setOpen(true)}
        className={cn(iconButtonClass("chrome"), "text-navy hover:text-navy")}
      >
        {/* A warning sign, drawn as the account button's glyph is. */}
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          className="h-6 w-6"
          fill="none"
          stroke="currentColor"
          strokeWidth={2.75}
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M10.3 3.9 2.4 17.5A2 2 0 0 0 4.1 20.5h15.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" />
          <path d="M12 9v4" />
          <path d="M12 17h.01" />
        </svg>
      </button>
      {open && (
        <Sheet open onOpenChange={(next) => !next && setOpen(false)}>
          <SheetContent
            title="Report a problem"
            description="Goes to the Policy Atlas team"
            descriptionHidden
          >
            <ProblemForm task={task} onClose={() => setOpen(false)} />
          </SheetContent>
        </Sheet>
      )}
    </>
  );
}

/** The form in the modal. Mounted when the modal opens, so the time is the opening time. */
function ProblemForm({ task, onClose }: { task: Task | undefined; onClose: () => void }) {
  const uid = useId();
  const location = useLocation();
  const submit = useSubmitFeedback(task?.task_id);
  const [context] = useState(() => attachedContext(task, location.pathname, new Date()));
  const [description, setDescription] = useState(DESCRIPTION_TEMPLATE);
  // The copy goes to the account's address. With no address there is no
  // checkbox and no copy.
  const hasEmail = Boolean(useMe().data?.email);
  const [emailCopy, setEmailCopy] = useState(true);
  const question = task?.question ?? null;

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    submit.mutate({
      kind: "problem_report",
      surface: "app_header",
      task_id: task?.task_id ?? null,
      // The form does not ask for a kind. The API still needs one.
      problem_kind: "other",
      // The headings alone are not a description.
      description: description === DESCRIPTION_TEMPLATE ? "" : description.trim(),
      page: context.page,
      step_reached: context.stepReached,
      step_status: context.stepStatus,
      // The research question always goes with the report (review of PR #127).
      query_text: question,
      client: { browser: context.browser, time: context.time.toISOString() },
      email_copy: hasEmail && emailCopy,
    });
  };

  if (submit.isSuccess) {
    return (
      <div className="flex flex-col items-start gap-4">
        <p role="status" className="text-body text-navy">
          Thanks. Your report was sent to the Policy Atlas team.
        </p>
        <Button variant="outline" className="min-h-11" onClick={onClose}>
          Close
        </Button>
      </div>
    );
  }

  const attached: Array<[string, string]> = [
    ["Run", context.runId === null ? "No run" : context.runId.slice(0, SHORT_RUN_ID_CHARS)],
    ["Version", context.version],
    ["Page", context.page],
    ...(question === null ? [] : ([["Research question", question]] as Array<[string, string]>)),
    [
      "Step reached",
      context.stepReached === null && context.stepStatus === null
        ? "None"
        : [context.stepReached, context.stepStatus].filter(Boolean).join(" · "),
    ],
    ["Browser", context.browser],
    ["Time", context.time.toLocaleString()],
  ];

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-6">
      <div>
        <label htmlFor={`${uid}-what`} className="text-body font-bold text-navy">
          Describe the problem:
        </label>
        <textarea
          id={`${uid}-what`}
          rows={8}
          value={description}
          maxLength={5000}
          onChange={(event) => setDescription(event.target.value)}
          className="mt-2 w-full border border-line-2 bg-paper px-3 py-2.5 text-body text-navy outline-none focus:border-blue"
        />
      </div>

      <div className="border border-line bg-ground p-3">
        <p className="text-meta font-bold text-navy">Attached automatically</p>
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-meta text-grey">
          {attached.map(([name, value]) => (
            <div key={name} className="contents">
              <dt className="font-semibold">{name}</dt>
              <dd className="min-w-0 [overflow-wrap:anywhere]">{value}</dd>
            </div>
          ))}
        </dl>
      </div>

      {hasEmail && (
        <Checkbox
          checked={emailCopy}
          onChange={setEmailCopy}
          label={
            <span className="text-body text-navy">Receive an email copy of your report?</span>
          }
        />
      )}

      {submit.isError && (
        <p role="alert" className="text-meta text-red">
          We could not send your report. Try again.
        </p>
      )}
      <div className="flex gap-3">
        <Button type="submit" disabled={submit.isPending} className="min-h-11">
          Send report
        </Button>
        <Button variant="ghost" className="min-h-11" onClick={onClose}>
          Cancel
        </Button>
      </div>
      <p className="text-meta text-grey">Goes to the Policy Atlas team</p>
    </form>
  );
}
