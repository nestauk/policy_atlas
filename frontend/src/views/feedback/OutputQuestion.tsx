/**
 * The question about the use of an output, for the page of that output
 * (in-app feedback, element C).
 *
 * The page asks one question at a time, in the same dialog and on the same
 * trigger. While a follow-up is due for the reader, it is "Did you use this
 * in your work?". At other times it is "Would you use this in your work?".
 * The API decides when a follow-up is due: only the owner of the task has
 * one, from three weeks after the output was completed.
 */
import { useCallback, type Ref } from "react";

import { useFollowUps, useMarkFollowUpsShown } from "../../api/feedback";
import { feedbackEnabled } from "../../lib/feedback";
import type { OutputQuestions, Question } from "./questions";
import { UseIntentPrompt, type UseIntentHandle } from "./UseIntentPrompt";

/** The output and the trigger. See `UseIntentPrompt` for each one. */
interface OutputProps {
  taskId: string;
  artefactId?: string;
  triggerId: string;
  canOpen?: () => boolean;
  ref?: Ref<UseIntentHandle>;
}

/**
 * The dialog of an output page, with the question that is right at this time.
 *
 * Args:
 *   questions: The two questions of the capability of the task.
 *   output: The output and the trigger, as for `UseIntentPrompt`.
 *
 * Returns:
 *   The dialog, or nothing when both feature flags are off.
 */
export function OutputQuestion({
  questions,
  ...output
}: OutputProps & { questions: OutputQuestions }) {
  const intent = feedbackEnabled(questions.element) ? questions.intent : null;
  // The flags are fixed at build time, so the choice of component is the same
  // on each render. With the follow-up off, no follow-up is read.
  if (feedbackEnabled("use_follow_up")) {
    return <FollowUpOrIntent intent={intent} outcome={questions.outcome} {...output} />;
  }
  return intent && <UseIntentPrompt question={intent} {...output} />;
}

function FollowUpOrIntent({
  intent,
  outcome,
  ...output
}: OutputProps & { intent: Question | null; outcome: Question }) {
  const due = useFollowUps(output.taskId);
  const { mutate: markShown } = useMarkFollowUpsShown();
  const targetId = output.artefactId ?? output.taskId;
  const targetType = due.data?.find((row) => row.target_id === targetId)?.target_type;
  const onShown = useCallback(() => {
    if (targetType !== undefined) markShown([{ target_type: targetType, target_id: targetId }]);
  }, [markShown, targetType, targetId]);

  // Nothing is asked until the read ends: the intent question must not open
  // in front of a reader whose follow-up is due. A failed read asks the
  // intent question, as with the follow-up off.
  if (due.isPending) return null;
  const question = targetType !== undefined ? outcome : intent;
  // The key gives each question its own dialog state.
  return (
    question && (
      <UseIntentPrompt key={question.kind} question={question} onShown={onShown} {...output} />
    )
  );
}
