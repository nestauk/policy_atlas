/**
 * "Disagree" with the evidence strength of one document (in-app feedback).
 *
 * One button. It opens a text box, "Why do you disagree?", and the flag is
 * saved when the user sends the text. A click on the pressed button retracts
 * the flag.
 */
import { useId, useState, type FormEvent } from "react";

import { useFeedback, useRetractFeedback, useSubmitFeedback } from "../../api/feedback";
import { Button } from "../../ui/brand/Button";

/**
 * The "Disagree" button of one document's strength, with its text box.
 *
 * Args:
 *   taskId: The task.
 *   sourceId: The document's task source identity.
 */
export function StrengthFlag({ taskId, sourceId }: { taskId: string; sourceId: string }) {
  const uid = useId();
  const flags = useFeedback(taskId, "strength_flag");
  const submit = useSubmitFeedback(taskId);
  const retract = useRetractFeedback(taskId, "strength_flag");
  const flag = flags.data?.find((record) => record.target_id === sourceId);
  const [formOpen, setFormOpen] = useState(false);
  const [note, setNote] = useState("");
  const busy = submit.isPending || retract.isPending;

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (note.trim() === "") return;
    submit.mutate(
      {
        kind: "strength_flag",
        surface: "sources_all",
        task_id: taskId,
        source_id: sourceId,
        note: note.trim(),
      },
      {
        onSuccess: () => {
          setFormOpen(false);
          setNote("");
        },
      },
    );
  };

  return (
    <div className="print:hidden">
      <Button
        variant="outline"
        size="sm"
        className="min-h-11"
        aria-pressed={flag !== undefined}
        aria-expanded={flag === undefined ? formOpen : undefined}
        disabled={busy}
        onClick={() =>
          flag !== undefined ? retract.mutate(flag.feedback_event_id) : setFormOpen((open) => !open)
        }
      >
        {flag !== undefined ? "Marked: you disagree" : "Disagree"}
      </Button>
      {flag === undefined && formOpen && (
        <form onSubmit={onSubmit} className="mt-2 flex flex-col gap-3 border border-line-2 bg-paper p-3">
          <div>
            <label htmlFor={`${uid}-note`} className="text-meta font-semibold text-navy">
              Why do you disagree?
            </label>
            <textarea
              id={`${uid}-note`}
              rows={3}
              value={note}
              maxLength={2000}
              onChange={(event) => setNote(event.target.value)}
              className="mt-1.5 w-full border border-line-2 bg-paper px-3 py-2.5 text-body text-navy outline-none focus:border-blue"
            />
          </div>
          <div>
            <Button
              type="submit"
              variant="outline"
              size="sm"
              className="min-h-11"
              disabled={busy || note.trim() === ""}
            >
              Send
            </Button>
          </div>
        </form>
      )}
      {(submit.isError || retract.isError) && (
        <p role="alert" className="mt-1 text-meta text-red">
          We could not save this. Try again.
        </p>
      )}
    </div>
  );
}
