/**
 * "Would you use this report in your work?" (in-app feedback, element C), and
 * its follow-up three weeks later, "Did you use this report in your work?".
 *
 * The page that mounts it gives the question (the words, the answers and the
 * reasons), the target and the trigger, so one dialog serves both questions
 * on a report and on a theory of change.
 *
 * A centred dialog in front of the output. It opens by itself when the user
 * scrolls down as far as the trigger element and there is no stored answer. The
 * answer is saved on the first click, and a second step opens in place: the
 * optional chips and note of the answer, or a short confirmation for an
 * answer that has none. The heading of the second step is "You said:
 * [answer]" with a "Back" link, which shows the answers again so that the
 * user can change the answer. "Not now" (or Escape) is saved as `dismissed`.
 * After that, and after an answer, a small button stays in the bottom-right
 * corner and opens the dialog again.
 */
import * as Dialog from "@radix-ui/react-dialog";
import {
  useEffect,
  useId,
  useImperativeHandle,
  useState,
  type ReactNode,
  type Ref,
} from "react";
import { createPortal } from "react-dom";

import { useFeedback, useSubmitFeedback } from "../../api/feedback";
import { useAuth } from "../../auth";
import { markShown } from "../../lib/useIntent";
import { Button } from "../../ui/brand/Button";
import { LINK_CLASS } from "../../ui/brand/inlineActions";
import { ChoiceChip } from "../../ui/feedback/ChoiceChip";
import { portalContainer } from "../../ui/radix/portal";
import { SHEET_SCRIM_CLASS } from "../../ui/radix/Sheet";
import { answerBody, type Question, type SecondStep } from "./questions";

// The body font, not the display font of a sheet title (review of PR #127).
const TITLE_CLASS = "text-lead font-bold text-navy";

/** The answer of "Not now". It is not one of a question's answers. */
const DISMISSED = "dismissed";

/** A stored answer: its code, and the chips of its second step. */
interface Sent {
  answer: string;
  chips: string[];
}

/**
 * The optional second step of an answer: chips, a note, "Send" and "Skip".
 *
 * Args:
 *   step: The heading and the chips.
 *   pending: Whether a save is in progress.
 *   error: The message of a failed save, if any.
 *   onSend: Called with the chosen chips and the note (null when empty).
 *   onSkip: Called when the user leaves the step with nothing more to send.
 */
export function SecondStepForm({
  step,
  pending,
  error,
  onSend,
  onSkip,
}: {
  step: SecondStep;
  pending: boolean;
  error: ReactNode;
  onSend: (chips: string[], note: string | null) => void;
  onSkip: () => void;
}) {
  const uid = useId();
  const [chips, setChips] = useState<string[]>([]);
  const [note, setNote] = useState("");
  return (
    <>
      <p id={`${uid}-change`} className="mt-4 text-body font-bold text-navy">
        {step.prompt} <span className="font-normal text-grey">(optional)</span>
      </p>
      <div role="group" aria-labelledby={`${uid}-change`} className="mt-3 flex flex-wrap gap-2">
        {Object.entries(step.chips).map(([value, label]) => (
          <ChoiceChip
            key={value}
            selected={chips.includes(value)}
            onClick={() =>
              setChips((chosen) =>
                chosen.includes(value) ? chosen.filter((one) => one !== value) : [...chosen, value],
              )
            }
          >
            {label}
          </ChoiceChip>
        ))}
      </div>
      <label htmlFor={`${uid}-note`} className="mt-3 block text-body font-bold text-navy">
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
          disabled={pending}
          onClick={() => onSend(chips, note.trim() || null)}
        >
          Send
        </Button>
        <Button variant="ghost" className="min-h-11" onClick={onSkip}>
          Skip
        </Button>
      </div>
    </>
  );
}

/** What the page can do to the dialog. */
export interface UseIntentHandle {
  /** Open the dialog now, when there is no stored answer and `canOpen` allows it. */
  ask: () => void;
}

/**
 * One question about the use of one output: the dialog and its corner button.
 *
 * Args:
 *   taskId: The task.
 *   artefactId: The report. Absent for a theory of change: the answer is then
 *     about the task.
 *   question: The words, the surface, the answers and their second steps.
 *   triggerId: The `id` of the element that opens the dialog when it comes
 *     into view (the conclusions of a report).
 *   canOpen: Asked each time the dialog is about to open by itself. False
 *     keeps it closed until the next trigger. Give the same function on each
 *     render: a new one makes a new observer.
 *   onShown: Called when the dialog of a follow-up opens by itself, so that
 *     the caller can store the first show. Give the same function on each
 *     render. The use-intent question keeps its first show in the browser.
 *   ref: Lets the page open the dialog on its own trigger (an export).
 */
export function UseIntentPrompt({
  taskId,
  artefactId,
  question,
  triggerId,
  canOpen,
  onShown,
  ref,
}: {
  taskId: string;
  artefactId?: string;
  question: Question;
  triggerId: string;
  canOpen?: () => boolean;
  onShown?: () => void;
  ref?: Ref<UseIntentHandle>;
}) {
  const userId = useAuth().user?.sub ?? "";
  // The id of the target of the stored record: the report, else the task.
  const targetId = artefactId ?? taskId;
  const isIntent = question.kind === "use_intent";
  const records = useFeedback(taskId, question.kind);
  const submit = useSubmitFeedback(taskId);
  const [open, setOpen] = useState(false);
  // What this visit saved last. It stands in for the stored record until the
  // record is read again.
  const [sent, setSent] = useState<Sent | null>(null);
  // The answer that the user chose, while its second step is open.
  const [chosen, setChosen] = useState<string | null>(null);

  const payload = records.data?.find((record) => record.target_id === targetId)?.payload;
  const storedAnswer = payload?.[question.kind] as string | undefined;
  const stored: Sent | undefined =
    payload === undefined || storedAnswer === undefined
      ? undefined
      : {
          answer: storedAnswer,
          chips: (payload[question.steps[storedAnswer]?.field ?? ""] ?? []) as string[],
        };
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
      if (isIntent) markShown(userId, targetId, new Date());
      else onShown?.();
      setOpen(true);
    });
    observer.observe(target);
    return () => observer.disconnect();
  }, [unasked, triggerId, userId, targetId, canOpen, isIntent, onShown]);

  useImperativeHandle(ref, () => ({
    ask: () => {
      if (!unasked || (canOpen !== undefined && !canOpen())) return;
      if (isIntent) markShown(userId, targetId, new Date());
      else onShown?.();
      setOpen(true);
    },
  }));

  const send = (answer: string, second?: { chips: string[]; note: string | null }) => {
    const output = {
      surface: question.surface,
      taskId,
      artefactId,
      shownAt: isIntent ? markShown(userId, targetId, new Date()) : undefined,
    };
    // The answer counts as recorded only after the save: a failed save must
    // not show as a stored answer.
    submit.mutate(answerBody(question, output, answer, second), {
      onSuccess: () => setSent({ answer, chips: second?.chips ?? [] }),
    });
  };
  const close = () => {
    setOpen(false);
    setChosen(null);
  };
  // "Not now", Escape or a click outside. Only the first one is new to record.
  // An answer that was chosen, or that is being saved, is not a dismissal: a
  // fast "close" must not overwrite it.
  const dismiss = () => {
    if (current === undefined && chosen === null && !submit.isPending) send(DISMISSED);
    close();
  };
  const choose = (answer: string) => {
    send(answer);
    setChosen(answer);
  };

  const answered = current !== undefined && current.answer !== DISMISSED;
  const recorded = answered
    ? [
        question.answers[current.answer],
        ...current.chips.map((value) => question.steps[current.answer]?.chips[value]),
      ].join(" · ")
    : null;
  const step = chosen === null ? undefined : question.steps[chosen];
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
                  You said: {question.answers[chosen]}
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
            {chosen !== null && step === undefined ? (
              <>
                {submit.isSuccess && (
                  <p role="status" className="mt-4 text-body text-navy">
                    Thank you. Your answer is saved.
                  </p>
                )}
                {error}
                <div className="mt-3 flex gap-2">
                  <Button variant="outline" className="min-h-11" onClick={close}>
                    Close
                  </Button>
                </div>
              </>
            ) : chosen !== null && step !== undefined ? (
              <SecondStepForm
                step={step}
                pending={submit.isPending}
                error={error}
                onSend={(chips, note) => {
                  send(chosen, { chips, note });
                  close();
                }}
                onSkip={close}
              />
            ) : (
              <>
                {recorded !== null && (
                  <p role="status" className="mt-2 text-meta text-grey">
                    Recorded as “{recorded}”. You can change your answer.
                  </p>
                )}
                <div className="mt-4 flex flex-col gap-2">
                  {Object.entries(question.answers).map(([answer, label]) => (
                    <Button
                      key={answer}
                      variant="outline"
                      className="min-h-11 w-full justify-center"
                      disabled={submit.isPending}
                      onClick={() => choose(answer)}
                    >
                      {label}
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
