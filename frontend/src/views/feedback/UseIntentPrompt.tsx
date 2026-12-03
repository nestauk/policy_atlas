/**
 * "Would you use this report in your work?" (in-app feedback, element C).
 *
 * The page that mounts it gives the words, the reasons, the target and the
 * trigger, so one dialog serves a report and a theory of change.
 *
 * A centred dialog in front of the output. It opens by itself when the user
 * scrolls down as far as the trigger element and there is no stored answer. The
 * answer is saved on the first click, and a second step opens in place: an
 * optional follow-up for "Yes, with edits" and "No", a short confirmation for
 * "Yes, as it is". The heading of the second step is "You said: [answer]"
 * with a "Back" link, which shows the three answers again so that the user
 * can change the answer. "Not now" (or Escape) is saved as `dismissed`.
 * After that, and after an answer, a small button stays in the bottom-right
 * corner and opens the dialog again.
 */
import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useId, useImperativeHandle, useState, type Ref } from "react";
import { createPortal } from "react-dom";

import { useFeedback, useSubmitFeedback } from "../../api/feedback";
import { useAuth } from "../../auth";
import { markShown } from "../../lib/useIntent";
import { Button } from "../../ui/brand/Button";
import { LINK_CLASS } from "../../ui/brand/inlineActions";
import { ChoiceChip } from "../../ui/feedback/ChoiceChip";
import { portalContainer } from "../../ui/radix/portal";
import { SHEET_SCRIM_CLASS } from "../../ui/radix/Sheet";
import type { ChangeReason, IntentQuestion, UseIntentBody } from "./questions";

type UseIntent = UseIntentBody["use_intent"];
type Answer = Exclude<UseIntent, "dismissed">;

/** The three answers, in display order. */
const ANSWER_LABELS: Readonly<Record<Answer, string>> = {
  as_is: "Yes, as it is",
  with_edits: "Yes, with edits",
  no: "No",
};
const ANSWERS = Object.keys(ANSWER_LABELS) as Answer[];

const TITLE_CLASS = "font-display text-lead font-bold text-navy";

/** The answers that open the follow-up. */
const WITH_FOLLOW_UP: ReadonlySet<Answer> = new Set(["with_edits", "no"]);

type Sent = Pick<UseIntentBody, "use_intent" | "change_reasons">;

/** What the page can do to the dialog. */
export interface UseIntentHandle {
  /** Open the dialog now, when there is no stored answer and `canOpen` allows it. */
  ask: () => void;
}

/**
 * The use-intent question of one output: the dialog and its corner button.
 *
 * Args:
 *   taskId: The task.
 *   artefactId: The report. Absent for a theory of change: the answer is then
 *     about the task.
 *   question: The words, the surface and the reasons.
 *   triggerId: The `id` of the element that opens the dialog when it comes
 *     into view (the conclusions of a report).
 *   canOpen: Asked each time the dialog is about to open by itself. False
 *     keeps it closed until the next trigger. Give the same function on each
 *     render: a new one makes a new observer.
 *   ref: Lets the page open the dialog on its own trigger (an export).
 */
export function UseIntentPrompt({
  taskId,
  artefactId,
  question,
  triggerId,
  canOpen,
  ref,
}: {
  taskId: string;
  artefactId?: string;
  question: IntentQuestion;
  triggerId: string;
  canOpen?: () => boolean;
  ref?: Ref<UseIntentHandle>;
}) {
  const uid = useId();
  const userId = useAuth().user?.sub ?? "";
  // The id of the target of the stored record: the report, else the task.
  const targetId = artefactId ?? taskId;
  const changeReasons = Object.keys(question.reasons) as ChangeReason[];
  const records = useFeedback(taskId, "use_intent");
  const submit = useSubmitFeedback(taskId);
  const [open, setOpen] = useState(false);
  // What this visit sent last. It stands in for the stored record until the
  // record is read again, so that a fast "close" cannot overwrite an answer.
  const [sent, setSent] = useState<Sent | null>(null);
  // The answer that the user chose, while its second step is open.
  const [chosen, setChosen] = useState<Answer | null>(null);
  const [reasons, setReasons] = useState<ChangeReason[]>([]);
  const [note, setNote] = useState("");

  const stored = records.data?.find((record) => record.target_id === targetId)?.payload as
    | Sent
    | undefined;
  const current = sent ?? stored;
  // Nothing is asked until the stored answer is read: asking a user who
  // answered is the one mistake to avoid.
  const unasked = records.data !== undefined && current === undefined;

  // The dialog opens by itself when the trigger element comes into view. A
  // browser with no `IntersectionObserver` never opens it. While `canOpen`
  // refuses, the observer stays on and the next time into view tries again.
  useEffect(() => {
    const target = document.getElementById(triggerId);
    if (!unasked || target === null || typeof IntersectionObserver === "undefined") {
      return undefined;
    }
    const observer = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      if (canOpen !== undefined && !canOpen()) return;
      observer.disconnect();
      markShown(userId, targetId, new Date());
      setOpen(true);
    });
    observer.observe(target);
    return () => observer.disconnect();
  }, [unasked, triggerId, userId, targetId, canOpen]);

  useImperativeHandle(ref, () => ({
    ask: () => {
      if (!unasked || (canOpen !== undefined && !canOpen())) return;
      markShown(userId, targetId, new Date());
      setOpen(true);
    },
  }));

  const send = (body: Pick<UseIntentBody, "use_intent" | "change_reasons" | "note">) => {
    submit.mutate({
      kind: "use_intent",
      surface: question.surface,
      task_id: taskId,
      artefact_id: artefactId,
      shown_at: markShown(userId, targetId, new Date()),
      ...body,
    });
    setSent({ use_intent: body.use_intent, change_reasons: body.change_reasons });
  };
  const close = () => {
    setOpen(false);
    setChosen(null);
  };
  // "Not now", Escape or a click outside. Only the first one is new to record.
  const dismiss = () => {
    if (current === undefined) send({ use_intent: "dismissed" });
    close();
  };
  const choose = (answer: Answer) => {
    send({ use_intent: answer });
    setReasons([]);
    setNote("");
    setChosen(answer);
  };

  const answered = current !== undefined && current.use_intent !== "dismissed";
  const recorded = answered
    ? [
        ANSWER_LABELS[current.use_intent as Answer],
        ...(current.change_reasons ?? []).map((value) => question.reasons[value]),
      ].join(" · ")
    : null;
  const error = submit.isError && (
    <p role="alert" className="mt-2 text-meta text-red">
      We could not save your answer. Try again.
    </p>
  );

  return (
    <>
      {/* In a portal: an ancestor of the report with a transform would
          otherwise hold the fixed button inside the report column. */}
      {!open &&
        current !== undefined &&
        createPortal(
          <Button
            variant="outline"
            className="fixed bottom-4 right-4 z-30 min-h-11 shadow-overlay print:hidden"
            onClick={() => setOpen(true)}
          >
            {question.corner}
          </Button>,
          portalContainer() ?? document.body,
        )}
      <Dialog.Root open={open} onOpenChange={(next) => (next ? setOpen(true) : dismiss())}>
        <Dialog.Portal container={portalContainer()}>
          <Dialog.Overlay className={SHEET_SCRIM_CLASS} />
          <Dialog.Content
            aria-describedby={undefined}
            className="fixed left-1/2 top-1/2 z-50 max-h-[90svh] w-[min(30rem,92vw)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto border border-line-2 bg-paper p-6 shadow-overlay"
          >
            {chosen === null ? (
              <Dialog.Title className={TITLE_CLASS}>{question.title}</Dialog.Title>
            ) : (
              <div className="flex flex-wrap items-center gap-x-3">
                <Dialog.Title className={TITLE_CLASS}>
                  You said: {ANSWER_LABELS[chosen]}
                </Dialog.Title>
                <span aria-hidden="true" className="text-grey">
                  |
                </span>
                {/* The answer stays saved. The first step shows it and lets
                    the user change it. */}
                <button
                  type="button"
                  className={`min-h-11 ${LINK_CLASS}`}
                  onClick={() => setChosen(null)}
                >
                  Back
                </button>
              </div>
            )}
            {chosen !== null && !WITH_FOLLOW_UP.has(chosen) ? (
              <>
                <p role="status" className="mt-4 text-body text-navy">
                  Thank you. Your answer is saved.
                </p>
                <div className="mt-3 flex gap-2">
                  <Button variant="outline" className="min-h-11" onClick={close}>
                    Close
                  </Button>
                </div>
              </>
            ) : chosen !== null ? (
              <>
                <p id={`${uid}-change`} className="mt-4 text-body font-bold text-navy">
                  What would need to change?{" "}
                  <span className="font-normal text-grey">(optional)</span>
                </p>
                <div
                  role="group"
                  aria-labelledby={`${uid}-change`}
                  className="mt-3 flex flex-wrap gap-2"
                >
                  {changeReasons.map((value) => (
                    <ChoiceChip
                      key={value}
                      selected={reasons.includes(value)}
                      onClick={() =>
                        setReasons((chosen) =>
                          chosen.includes(value)
                            ? chosen.filter((one) => one !== value)
                            : [...chosen, value],
                        )
                      }
                    >
                      {question.reasons[value]}
                    </ChoiceChip>
                  ))}
                </div>
                <label
                  htmlFor={`${uid}-note`}
                  className="mt-3 block text-meta font-semibold text-navy"
                >
                  Anything else? <span className="font-normal text-grey">(optional)</span>
                </label>
                <textarea
                  id={`${uid}-note`}
                  rows={2}
                  value={note}
                  maxLength={2000}
                  onChange={(event) => setNote(event.target.value)}
                  className="mt-1.5 w-full border border-line-2 bg-paper px-3 py-2.5 text-body text-navy outline-none focus:border-blue"
                />
                {error}
                <div className="mt-3 flex gap-2">
                  <Button
                    variant="outline"
                    className="min-h-11"
                    disabled={submit.isPending}
                    onClick={() => {
                      send({
                        use_intent: chosen,
                        change_reasons: reasons,
                        note: note.trim() || null,
                      });
                      close();
                    }}
                  >
                    Send
                  </Button>
                  <Button variant="ghost" className="min-h-11" onClick={close}>
                    Skip
                  </Button>
                </div>
              </>
            ) : (
              <>
                {recorded !== null && (
                  <p role="status" className="mt-2 text-meta text-grey">
                    Recorded as “{recorded}”. You can change your answer.
                  </p>
                )}
                <div className="mt-4 flex flex-col gap-2">
                  {ANSWERS.map((answer) => (
                    <Button
                      key={answer}
                      variant="outline"
                      className="min-h-11 w-full justify-center"
                      disabled={submit.isPending}
                      onClick={() => choose(answer)}
                    >
                      {ANSWER_LABELS[answer]}
                    </Button>
                  ))}
                </div>
                {error}
                <button type="button" className={`mt-3 min-h-11 ${LINK_CLASS}`} onClick={dismiss}>
                  {answered ? "Close" : "Not now"}
                </button>
              </>
            )}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
