/**
 * The feedback on a claim (in-app feedback, element D), inside the claim's
 * evidence sheet.
 *
 * Three parts share one state, which `ClaimFlagProvider` holds:
 * - `ViewedSource` wraps each cited-source block. It notes when the block
 *   came into view.
 * - `ClaimActions` is the action row at the foot of the sheet: Copy, Report
 *   and the two thumbs (`OutputActions`). Report opens the report form, which
 *   is one text box. A report is the `claim_flag` record.
 * - `FlagClaimButton` is the small control on a claim in the report body. It
 *   opens the same sheet with the report form open: one entry point, one
 *   record.
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  useFeedback,
  useRetractFeedback,
  useSubmitFeedback,
  type FeedbackRecord,
} from "../../api/feedback";
import { Button } from "../../ui/brand/Button";
import { cn } from "../../ui/brand/cn";
import { FeedbackGlyph, OutputActions } from "./OutputActions";

interface ClaimFlagState {
  taskId: string;
  artefactId: string;
  claimId: string;
  /** Whether the sheet opened from the flag control: open the report form
   *  and scroll to it. */
  openAtFlag: boolean;
  /** The citations whose source block came into view. */
  viewed: ReadonlySet<string>;
  markViewed: (citationIds: string[]) => void;
}

const ClaimFlagContext = createContext<ClaimFlagState | null>(null);

/** The claim flag's shared state. The parts below are used only inside the provider. */
function useClaimFlag(): ClaimFlagState {
  const state = useContext(ClaimFlagContext);
  if (state === null) throw new Error("the claim flag parts need a ClaimFlagProvider");
  return state;
}

/**
 * Hold the state of one claim's flag for the parts in the sheet.
 *
 * Args:
 *   taskId: The task.
 *   artefactId: The report that holds the claim.
 *   claimId: The claim.
 *   openAtFlag: Whether the sheet opened from the flag control.
 *   children: The sheet.
 */
export function ClaimFlagProvider({
  taskId,
  artefactId,
  claimId,
  openAtFlag = false,
  children,
}: {
  taskId: string;
  artefactId: string;
  claimId: string;
  openAtFlag?: boolean;
  children: ReactNode;
}) {
  const [viewed, setViewed] = useState<ReadonlySet<string>>(new Set());
  // A stable function, so that an effect that uses it does not run again on
  // each render.
  const markViewed = useCallback(
    (citationIds: string[]) =>
      setViewed((current) =>
        citationIds.every((id) => current.has(id))
          ? current
          : new Set([...current, ...citationIds]),
      ),
    [],
  );
  const state: ClaimFlagState = { taskId, artefactId, claimId, openAtFlag, viewed, markViewed };
  return <ClaimFlagContext.Provider value={state}>{children}</ClaimFlagContext.Provider>;
}

/**
 * One cited-source block. Its citations count as viewed when the block is in
 * view, and a report of the claim stores them. A browser with no
 * `IntersectionObserver` records nothing as viewed.
 *
 * Args:
 *   citationIds: The claim's citations of this source.
 *   children: The source block.
 */
export function ViewedSource({
  citationIds,
  children,
}: {
  citationIds: string[];
  children: ReactNode;
}) {
  const { markViewed } = useClaimFlag();
  const box = useRef<HTMLDivElement>(null);
  const key = citationIds.join(",");
  useEffect(() => {
    if (box.current === null || typeof IntersectionObserver === "undefined") return undefined;
    const ids = key.split(",");
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) markViewed(ids);
    });
    observer.observe(box.current);
    return () => observer.disconnect();
  }, [key, markViewed]);
  return <div ref={box}>{children}</div>;
}

/**
 * The report form of a claim: say what the problem is, or change or remove
 * the report.
 *
 * Args:
 *   flag: The user's report of this claim, if there is one.
 *   onClose: Closes the form.
 */
function ClaimReport({ flag, onClose }: { flag: FeedbackRecord | undefined; onClose: () => void }) {
  const uid = useId();
  const { taskId, artefactId, claimId, viewed } = useClaimFlag();
  const submit = useSubmitFeedback(taskId);
  const retract = useRetractFeedback(taskId, "claim_flag");
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState("");
  const [attempted, setAttempted] = useState(false);
  const busy = submit.isPending || retract.isPending;
  const empty = note.trim() === "";

  const onSubmit = () => {
    setAttempted(true);
    if (empty) return;
    submit.mutate(
      {
        kind: "claim_flag",
        surface: "report_claim_sidebar",
        task_id: taskId,
        artefact_id: artefactId,
        claim_id: claimId,
        provenance_viewed: [...viewed],
        note: note.trim(),
      },
      {
        // The form gives way to "You reported this claim".
        onSuccess: () => {
          setEditing(false);
          setNote("");
          setAttempted(false);
        },
      },
    );
  };
  const failed = (submit.isError || retract.isError) && (
    <p role="alert" className="text-meta text-red">
      We could not save the report. Try again.
    </p>
  );

  if (flag !== undefined && !editing) {
    const stored = (flag.payload as { note?: string }).note ?? "";
    return (
      <div className="mt-2 flex flex-col gap-3 border border-line-2 bg-paper p-3">
        <div>
          <p role="status" className="text-body text-navy">
            You reported this claim.
          </p>
          {stored !== "" && <p className="mt-1 text-meta text-grey">{stored}</p>}
        </div>
        {failed}
        <div className="flex gap-2">
          <Button
            variant="outline"
            size="sm"
            className="min-h-11"
            disabled={busy}
            onClick={() => {
              setNote(stored);
              setEditing(true);
            }}
          >
            Change
          </Button>
          <Button
            variant="ghost"
            size="sm"
            className="min-h-11"
            disabled={busy}
            onClick={() => retract.mutate(flag.feedback_event_id, { onSuccess: onClose })}
          >
            Remove report
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="mt-2 flex flex-col gap-3 border border-line-2 bg-paper p-3">
      <div>
        <label htmlFor={`${uid}-note`} className="text-meta font-semibold text-navy">
          What is the problem?
        </label>
        <textarea
          id={`${uid}-note`}
          rows={3}
          required
          value={note}
          maxLength={2000}
          onChange={(event) => setNote(event.target.value)}
          className="mt-1.5 w-full border border-line-2 bg-paper px-3 py-2.5 text-body text-navy outline-none focus:border-blue"
        />
        {attempted && empty && (
          <p role="alert" className="mt-1 text-meta text-red">
            Say what the problem is.
          </p>
        )}
      </div>
      {failed}
      <div className="flex gap-2">
        <Button variant="outline" size="sm" className="min-h-11" disabled={busy} onClick={onSubmit}>
          Submit report
        </Button>
        <Button variant="ghost" size="sm" className="min-h-11" disabled={busy} onClick={onClose}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

/**
 * The action row at the foot of the sheet: Copy, Report and the two thumbs.
 *
 * Args:
 *   copyText: The text that Copy puts on the clipboard.
 */
export function ClaimActions({ copyText }: { copyText: string }) {
  const { taskId, artefactId, claimId, openAtFlag } = useClaimFlag();
  const flags = useFeedback(taskId, "claim_flag");
  const flag = flags.data?.find((record) => record.target_id === claimId);
  const box = useRef<HTMLElement>(null);
  useEffect(() => {
    if (openAtFlag) box.current?.scrollIntoView({ block: "start" });
  }, [openAtFlag]);
  return (
    <section ref={box} aria-label="Feedback on this claim" className="border-t border-line pt-2">
      <OutputActions
        taskId={taskId}
        artefactId={artefactId}
        target={{ type: "claim", id: claimId }}
        surface="report_claim_sidebar"
        noun="claim"
        copyText={copyText}
        reported={flag !== undefined}
        defaultReportOpen={openAtFlag}
        report={(close) => <ClaimReport flag={flag} onClose={close} />}
      />
    </section>
  );
}

/**
 * The flag control on a claim in the report body. It shows when the pointer
 * is on the claim (the parent has the `group` class) or the control has focus.
 *
 * Args:
 *   onFlag: Opens the claim's evidence sheet with the report form open.
 *   className: Placement.
 */
export function FlagClaimButton({ onFlag, className }: { onFlag: () => void; className?: string }) {
  return (
    <button
      type="button"
      aria-label="Report this claim"
      title="Report this claim"
      onClick={onFlag}
      className={cn(
        "ml-0.5 inline-flex cursor-pointer items-center align-[-2px] text-grey opacity-0 transition-opacity hover:text-navy focus-visible:opacity-100 group-hover:opacity-100 print:hidden",
        className,
      )}
    >
      <FeedbackGlyph name="flag" className="size-3.5" />
    </button>
  );
}
