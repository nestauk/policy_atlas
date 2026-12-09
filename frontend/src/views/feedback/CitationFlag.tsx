/**
 * "Useful" / "Not relevant" on one document (in-app feedback, element A).
 *
 * Two icon buttons. The flag is saved on the first click. "Not relevant"
 * opens a panel under the row with optional reasons and a note, which refine
 * the saved flag. A second click on the pressed button retracts the flag.
 *
 * With `disagreeOnly` there is one "Disagree" button in place of the two: it
 * is the "Not relevant" button in words (the Sources tab's sidebar).
 */
import { useId, useState } from "react";

import {
  useFeedback,
  useRetractFeedback,
  useSubmitFeedback,
  type FeedbackBody,
} from "../../api/feedback";
import { Button } from "../../ui/brand/Button";
import { cn } from "../../ui/brand/cn";
import { ChoiceChip } from "../../ui/feedback/ChoiceChip";
import { ThumbButton } from "./OutputActions";

type CitationFlagBody = Extract<FeedbackBody, { kind: "citation_flag" }>;
type Action = CitationFlagBody["action"];
type Reason = NonNullable<CitationFlagBody["reason"]>;

/** The reasons for "Not relevant", in display order. */
const REASON_LABELS: Readonly<Record<Reason, string>> = {
  off_topic: "Off topic",
  wrong_population: "Wrong population or setting",
  not_evidence: "Not evidence (e.g. methods paper)",
  duplicate: "Duplicate",
  other: "Other",
};
const REASONS = Object.keys(REASON_LABELS) as Reason[];

/**
 * The two flag buttons of one document, with the "Not relevant" panel.
 *
 * Args:
 *   taskId: The task.
 *   artefactId: The report that the row is in. It names the run. Absent on
 *     the Sources tab.
 *   sourceId: The document's task source identity.
 *   title: The document's title, for the buttons' names.
 *   surface: Where the row is.
 *   beside: Put the buttons to the right of the row's text, and the panel
 *     under both. The parent must be a flex row that wraps, with the text as
 *     the item before this one. The default is a block under the text.
 *   disagreeOnly: Show one "Disagree" button, not the two icon buttons.
 *   className: Placement of the buttons.
 */
export function CitationFlag({
  taskId,
  artefactId,
  sourceId,
  title,
  surface,
  beside = false,
  disagreeOnly = false,
  className,
}: {
  taskId: string;
  artefactId?: string;
  sourceId: string;
  title: string;
  surface: CitationFlagBody["surface"];
  beside?: boolean;
  disagreeOnly?: boolean;
  className?: string;
}) {
  const uid = useId();
  const flags = useFeedback(taskId, "citation_flag");
  const submit = useSubmitFeedback(taskId);
  const retract = useRetractFeedback(taskId, "citation_flag");
  const flag = flags.data?.find((record) => record.target_id === sourceId);
  const action = flag?.payload.action as Action | undefined;

  const [panelOpen, setPanelOpen] = useState(false);
  const [reason, setReason] = useState<Reason | null>(null);
  const [note, setNote] = useState("");
  const busy = submit.isPending || retract.isPending;

  const send = (next: Pick<CitationFlagBody, "action" | "reason" | "note">) =>
    submit.mutate({
      kind: "citation_flag",
      surface,
      task_id: taskId,
      artefact_id: artefactId ?? null,
      source_id: sourceId,
      ...next,
    });
  const undo = () => {
    if (flag !== undefined) retract.mutate(flag.feedback_event_id);
    setPanelOpen(false);
  };
  const press = (pressed: Action) => {
    if (action === pressed) {
      undo();
      return;
    }
    send({ action: pressed });
    setReason(null);
    setNote("");
    setPanelOpen(pressed === "not_relevant");
  };

  return (
    // `contents`: the buttons and the panel are then items of the parent's row.
    <div className={cn("print:hidden", beside && "contents", className)}>
      {/* Beside the text, the 44 px targets may be taller than one line of
          it. The negative margin keeps a one-line row short, and still leaves
          the targets of two rows apart. */}
      {disagreeOnly ? (
        <Button
          variant="outline"
          size="sm"
          className="min-h-11"
          aria-pressed={action === "not_relevant"}
          disabled={busy}
          onClick={() => press("not_relevant")}
        >
          {action === "not_relevant" ? "Marked: you disagree" : "Disagree"}
        </Button>
      ) : (
        <div className={cn("flex gap-1", beside && "-my-1 shrink-0")}>
          <ThumbButton
            direction="up"
            pressed={action === "useful"}
            name={`Useful: ${title}`}
            title="Useful"
            disabled={busy}
            onClick={() => press("useful")}
          />
          <ThumbButton
            direction="down"
            pressed={action === "not_relevant"}
            name={`Not relevant: ${title}`}
            title="Not relevant"
            disabled={busy}
            onClick={() => press("not_relevant")}
          />
        </div>
      )}
      {panelOpen && (
        <div className="mt-2 flex basis-full flex-col gap-3 border border-line-2 bg-paper p-3">
          <div role="group" aria-label="Why is it not relevant? (optional)" className="flex flex-wrap gap-2">
            {REASONS.map((value) => (
              <ChoiceChip
                key={value}
                selected={reason === value}
                onClick={() => setReason(reason === value ? null : value)}
              >
                {REASON_LABELS[value]}
              </ChoiceChip>
            ))}
          </div>
          <div>
            <label htmlFor={`${uid}-note`} className="text-meta font-semibold text-navy">
              Note <span className="font-normal text-grey">(optional)</span>
            </label>
            <input
              id={`${uid}-note`}
              type="text"
              value={note}
              maxLength={2000}
              onChange={(event) => setNote(event.target.value)}
              className="mt-1.5 min-h-11 w-full border border-line-2 bg-paper px-3 text-body text-navy outline-none focus:border-blue"
            />
          </div>
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              className="min-h-11"
              disabled={busy}
              onClick={() => {
                send({ action: "not_relevant", reason, note: note.trim() || null });
                setPanelOpen(false);
              }}
            >
              Save
            </Button>
            <Button variant="ghost" size="sm" className="min-h-11" disabled={busy} onClick={undo}>
              Undo
            </Button>
          </div>
        </div>
      )}
      {(submit.isError || retract.isError) && (
        <p role="alert" className="mt-1 basis-full text-meta text-red">
          We could not save this. Try again.
        </p>
      )}
    </div>
  );
}
