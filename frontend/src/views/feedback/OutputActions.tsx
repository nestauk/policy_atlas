/**
 * The action row under one output (in-app feedback): Copy, Report, thumbs-up
 * and thumbs-down.
 *
 * Any output can have the row. The thumbs are the `rating` feedback kind and
 * are saved here, on the click. A thumbs-up opens nothing. A thumbs-down
 * opens a panel for an optional note, with the reason chips of the output
 * above it when the output has reasons. A second click on the pressed thumb
 * retracts the rating. A report is a different record for each output, so the
 * caller gives the report form. Without one, the row has no Report button.
 *
 * The row has a compact form for the hover preview of a claim: glyphs with no
 * words and no panel. There, Report calls the caller, which opens the full row.
 *
 * The row has a quiet form for an output in running text (a chat answer, a
 * report section): it shows on hover or focus of its `group` ancestor, and it
 * is glyphs with no words until a thumb is pressed.
 */
import { useId, useState, type ReactNode } from "react";

import {
  useFeedback,
  useRetractFeedback,
  useSubmitFeedback,
  type FeedbackBody,
} from "../../api/feedback";
import { track } from "../../lib/analytics";
import { Button } from "../../ui/brand/Button";
import { cn } from "../../ui/brand/cn";
import { ChoiceChip } from "../../ui/feedback/ChoiceChip";

type RatingBody = Extract<FeedbackBody, { kind: "rating" }>;
type Rating = RatingBody["rating"];
/** The panel that is open under the row: the report form, or the note of a thumbs-down. */
type Panel = "report" | "down" | null;

/** How long the Copy button shows "Copied", in milliseconds. */
const COPIED_MS = 2000;

/** The glyphs of the feedback controls, as SVG path data on a 24 px grid. */
const GLYPH_PATHS = {
  up: [
    "M7 10v12",
    "M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z",
  ],
  down: [
    "M17 14V2",
    "M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z",
  ],
  flag: ["M4 22V4", "M4 4h13l-2 4 2 4H4"],
  copy: [
    "M10 8h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2V10a2 2 0 0 1 2-2Z",
    "M4 16a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2",
  ],
} as const;

const IDLE_CLASS = "text-grey hover:bg-hover-fill hover:text-navy";
const PRESSED_CLASS = "bg-blue-tint-2 text-navy";
/** Copy and Report: a glyph, then the word, in a 44 px target. */
const TEXT_BUTTON_CLASS =
  "flex min-h-11 cursor-pointer items-center gap-1.5 px-2 text-meta font-semibold " +
  "transition-colors duration-150 disabled:cursor-default";

/**
 * One glyph of the feedback controls.
 *
 * Args:
 *   name: The glyph.
 *   filled: Whether the glyph has a light fill (a pressed toggle).
 *   className: The size.
 */
export function FeedbackGlyph({
  name,
  filled = false,
  className,
}: {
  name: keyof typeof GLYPH_PATHS;
  filled?: boolean;
  className?: string;
}) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      className={className}
      fill={filled ? "currentColor" : "none"}
      fillOpacity={0.15}
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {GLYPH_PATHS[name].map((d) => (
        <path key={d} d={d} />
      ))}
    </svg>
  );
}

/**
 * One thumb button: a toggle with a name and a 44 px target.
 *
 * Args:
 *   direction: Thumbs-up or thumbs-down.
 *   pressed: Whether this thumb is the saved answer.
 *   name: The accessible name.
 *   title: The tooltip.
 *   disabled: True while a save is in progress.
 *   onClick: Called on a press.
 */
export function ThumbButton({
  direction,
  pressed,
  name,
  title,
  disabled,
  onClick,
}: {
  direction: Rating;
  pressed: boolean;
  name: string;
  title: string;
  disabled: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      aria-label={name}
      title={title}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "flex size-11 cursor-pointer items-center justify-center transition-colors duration-150 disabled:cursor-default",
        pressed ? PRESSED_CLASS : IDLE_CLASS,
      )}
    >
      <FeedbackGlyph name={direction} filled={pressed} className="size-5" />
    </button>
  );
}

/**
 * The action row of one output.
 *
 * Args:
 *   taskId: The task.
 *   artefactId: The report that holds the output. A claim only.
 *   target: The output that a rating is about: its type and its id.
 *     `storedId` is the target id of a stored rating, when the server stores
 *     another id than the one it takes.
 *   surface: Where the row is.
 *   noun: What the output is, for the names of the buttons ("claim").
 *   copyText: The text that Copy puts on the clipboard.
 *   report: Draws the report form. It gets a function that closes the form.
 *     Absent, the row has no Report button.
 *   reported: Whether the user has a report on this output.
 *   defaultReportOpen: Whether the report form is open at the start.
 *   onReport: The compact form. Report calls this and opens no form here,
 *     and a thumb is saved with no panel for a note.
 *   reasons: The reasons after a thumbs-down: code, then label. Absent, the
 *     panel has the note only.
 *   quiet: The quiet form. An ancestor with the class `group` must wrap the
 *     output and the row.
 *   className: Placement.
 */
export function OutputActions({
  taskId,
  artefactId,
  target,
  surface,
  noun,
  copyText,
  report,
  reported = false,
  defaultReportOpen = false,
  onReport,
  reasons,
  quiet = false,
  className,
}: {
  taskId: string;
  artefactId?: string;
  target: { type: RatingBody["target_type"]; id: string; storedId?: string };
  surface: RatingBody["surface"];
  noun: string;
  copyText: string;
  report?: (close: () => void) => ReactNode;
  reported?: boolean;
  defaultReportOpen?: boolean;
  onReport?: () => void;
  reasons?: Readonly<Record<string, string>>;
  quiet?: boolean;
  className?: string;
}) {
  const uid = useId();
  const ratings = useFeedback(taskId, "rating");
  const submit = useSubmitFeedback(taskId);
  const retract = useRetractFeedback(taskId, "rating");
  const record = ratings.data?.find(
    (candidate) =>
      candidate.target_type === target.type &&
      candidate.target_id === (target.storedId ?? target.id),
  );
  const rating = record?.payload.rating as Rating | undefined;

  const [panel, setPanel] = useState<Panel>(defaultReportOpen ? "report" : null);
  const [note, setNote] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  // The quiet form has no words until the user has pressed a thumb.
  const compact = onReport !== undefined || (quiet && rating === undefined);
  const [copied, setCopied] = useState(false);
  const busy = submit.isPending || retract.isPending;

  const copy = () => {
    // No clipboard (a page that is not served over HTTPS): nothing happens.
    void navigator.clipboard?.writeText(copyText).then(
      () => {
        // Which type of output was copied, and never the text.
        track("output_copied", { task_id: taskId, output_type: target.type });
        setCopied(true);
        setTimeout(() => setCopied(false), COPIED_MS);
      },
      () => undefined,
    );
  };
  const send = (value: Rating, withNote: string | null, withReasons: string[] = []) =>
    submit.mutate({
      kind: "rating",
      surface,
      task_id: taskId,
      // A claim's body is as before the other outputs took the row.
      ...(artefactId !== undefined && { artefact_id: artefactId }),
      target_type: target.type,
      target_id: target.id,
      rating: value,
      ...(withReasons.length > 0 && { reasons: withReasons as RatingBody["reasons"] }),
      note: withNote,
    });
  const undo = () => {
    if (record !== undefined) retract.mutate(record.feedback_event_id);
    setPanel(null);
  };
  const press = (pressed: Rating) => {
    if (rating === pressed) {
      undo();
      return;
    }
    send(pressed, null);
    setNote("");
    setChosen([]);
    // Only a thumbs-down asks for more, and the claim's hover preview never does.
    setPanel(pressed === "down" && onReport === undefined ? "down" : null);
  };

  return (
    <div
      className={cn(
        "print:hidden",
        // Hidden by opacity, not removed, so the keyboard reaches the row in
        // reading order. A touch screen has no hover: the row is always there.
        quiet &&
          rating === undefined &&
          panel === null &&
          "opacity-0 transition-opacity duration-150 focus-within:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 [@media(hover:none)]:opacity-100",
        className,
      )}
    >
      <div className="flex items-center gap-1">
        <button
          type="button"
          aria-label={`Copy ${noun}`}
          title={compact ? `Copy ${noun}` : undefined}
          onClick={copy}
          className={cn(TEXT_BUTTON_CLASS, IDLE_CLASS, compact && "min-w-11 justify-center")}
        >
          <FeedbackGlyph name="copy" className="size-4" />
          {/* The compact form has no words, but it must still say "Copied". */}
          {copied ? "Copied" : !compact && "Copy"}
        </button>
        {(report !== undefined || onReport !== undefined) && (
          <button
            type="button"
            aria-label={`Report ${noun}`}
            title={compact ? `Report ${noun}` : undefined}
            aria-expanded={compact ? undefined : panel === "report"}
            onClick={onReport ?? (() => setPanel(panel === "report" ? null : "report"))}
            className={cn(
              TEXT_BUTTON_CLASS,
              reported || panel === "report" ? PRESSED_CLASS : IDLE_CLASS,
              compact && "min-w-11 justify-center",
            )}
          >
            <FeedbackGlyph name="flag" filled={reported} className="size-4" />
            {!compact && "Report"}
          </button>
        )}
        <span role="status" className="sr-only">
          {copied ? "Copied" : ""}
        </span>
        <div className="ml-auto flex gap-1">
          <ThumbButton
            direction="up"
            pressed={rating === "up"}
            name={`Good ${noun}`}
            title={`Good ${noun}`}
            disabled={busy}
            onClick={() => press("up")}
          />
          <ThumbButton
            direction="down"
            pressed={rating === "down"}
            name={`Bad ${noun}`}
            title={`Bad ${noun}`}
            disabled={busy}
            onClick={() => press("down")}
          />
        </div>
      </div>
      {panel === "report" && report?.(() => setPanel(null))}
      {panel === "down" && (
        <div className="mt-2 flex flex-col gap-3 border border-line-2 bg-paper p-3">
          {reasons !== undefined && (
            <div role="group" aria-label="What is wrong?" className="flex flex-wrap gap-2">
              {Object.entries(reasons).map(([code, label]) => (
                <ChoiceChip
                  key={code}
                  selected={chosen.includes(code)}
                  onClick={() =>
                    setChosen((codes) =>
                      codes.includes(code) ? codes.filter((c) => c !== code) : [...codes, code],
                    )
                  }
                >
                  {label}
                </ChoiceChip>
              ))}
            </div>
          )}
          <div>
            <label htmlFor={`${uid}-note`} className="text-meta font-semibold text-navy">
              Tell us more <span className="font-normal text-grey">(optional)</span>
            </label>
            <textarea
              id={`${uid}-note`}
              rows={2}
              value={note}
              maxLength={2000}
              onChange={(event) => setNote(event.target.value)}
              className="mt-1.5 w-full border border-line-2 bg-paper px-3 py-2.5 text-body text-navy outline-none focus:border-blue"
            />
          </div>
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              className="min-h-11"
              disabled={busy}
              onClick={() => {
                if (note.trim() !== "" || chosen.length > 0) {
                  send("down", note.trim() || null, chosen);
                }
                setPanel(null);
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
        <p role="alert" className="mt-1 text-meta text-red">
          We could not save this. Try again.
        </p>
      )}
    </div>
  );
}
