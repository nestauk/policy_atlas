import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Link, useParams } from "react-router";

import { useTask } from "../../../api/queries";
import { formatDate } from "../../../lib/dates";
import { formatCount } from "../../../lib/format";
import { scrub } from "../../../lib/scrub";
import { LIFECYCLE_LABELS } from "../../../lib/vocabulary";
import { Button } from "../../../ui/brand/Button";
import { LiveMark } from "../../../ui/brand/Card";
import { cn } from "../../../ui/brand/cn";
import { EvidenceBalance, SUPPORT_LABEL } from "../../../ui/brand/EvidenceBalance";
import { TONE_VAR, type ToneColour } from "../../../ui/brand/evidence";
import { ToneSquare } from "../../../ui/brand/EvidenceMarks";
import { ExternalLink } from "../../../ui/brand/ExternalLink";
import { PROSE_LINK_CLASS } from "../../../ui/brand/inlineActions";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../../ui/brand/list/ListStates";
import { SOURCE_TITLE_LINK_CLASS } from "../../../ui/brand/reference";
import { SUPPORT_COLOUR, VERDICT_COLOUR, VerdictMark, type TocSupport, type TocVerdict } from "../../../ui/brand/verdictTones";
import { PROVENANCE_SHEET_TITLE, ProvenanceLabel } from "../../ArtefactView";
import { REPORT_BODY_CLASS } from "../../artefactPresentation";
import { READING_COLUMN_MAX_W } from "../../listPageChrome";
import { REPORT_DATELINE_CLASS, REPORT_PAGE_CLASS, REPORT_TITLE_CLASS, ReportKindRow } from "../../reportPage";
import { SidePanel } from "../../toc/DetailPanel";
import { VERDICT_LABEL } from "../../toc/tocModel";
import { usePanelWidth } from "../../workspace/usePanelWidth";
import { useLabsObject, useLabsObjects, useLabsOp, useLabsProgress } from "../labsApi";

interface ReviewSource {
  title: string | null;
  doi?: string | null;
  year?: number | string | null;
  url?: string | null;
  source_id?: string | null;
  origin: "task" | "openalex" | "overton";
}

/** What one passage says about a claim, and how much it counts. */
interface Judgement {
  passage_id: string;
  source: ReviewSource;
  support: TocSupport;
  relevance: number;
  quote: string;
  note: string;
  quote_verified: boolean;
  weight: number;
}

interface ReviewClaim {
  claim: string;
  quote: string;
  start: number;
  end: number;
  kind: string;
  /** False for an opinion: nothing to check it against. */
  checked: boolean;
  /** True while the review runs and this claim's check has not landed. */
  pending?: boolean;
  verdict: TocVerdict | null;
  near_threshold: boolean;
  judgements: Judgement[];
  /** The verdict in one sentence; absent on older reviews and failed checks. */
  summary?: string;
}

interface ReviewPayload {
  text: string;
  title: string;
  claims: ReviewClaim[];
  error?: string;
}

/** A span of the text the reader opened: a claim's, or a sentence's. */
type Span = { start: number; end: number };

/** A sentence check the reader started: its run, or why it failed. */
type Check = { run: string } | { error: string };

const spanKey = (span: Span) => `${span.start}:${span.end}`;

/** A claim's tone: its verdict's, or grey for an opinion. */
const claimTone = (claim: ReviewClaim): ToneColour => (claim.verdict === null ? "grey" : VERDICT_COLOUR[claim.verdict]);

/** Each tone's pale fill, for a claim in the text and its verdict on the panel. */
const TINT: Record<ToneColour, string> = {
  green: "bg-green-tint",
  yellow: "bg-yellow-tint",
  red: "bg-red-tint",
  grey: "bg-ground",
};

/** The key under the text: each tone and the verdicts it stands for. */
const KEY: { tone: ToneColour; words: string }[] = [
  { tone: "green", words: "Supported or leaning supports" },
  { tone: "yellow", words: "Mixed" },
  { tone: "red", words: "Leaning against or evidence against" },
  { tone: "grey", words: "Not enough evidence" },
];

/** Shared by the text's claims and sentences: a span that acts as a button,
 *  so a long one wraps with the line as words do. */
function pressable(onPress: () => void) {
  return {
    role: "button",
    tabIndex: 0,
    onClick: onPress,
    onKeyDown: (event: KeyboardEvent) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      onPress();
    },
  } as const;
}

/**
 * The text between claims, cut into sentences the reader can open: a run of
 * words up to a full stop, question or exclamation mark, or the end of a line.
 * A scrap of fewer than three words (", and ") stays plain text.
 */
export function sentences(text: string, from: number, to: number): Span[] {
  // ponytail: punctuation split; "Dr." or "3.5" cut a sentence short, a real splitter when it matters
  const out: Span[] = [];
  for (const match of text.slice(from, to).matchAll(/[^\s.!?][^.!?\n]*(?:[.!?]+["'\u2019\u201d)\]]*|$)/gm)) {
    const words = match[0].trimEnd();
    if (words.split(/\s+/).length < 3) continue;
    const start = from + (match.index ?? 0);
    out.push({ start, end: start + words.length });
  }
  return out;
}

/** Critical review's result: the newest review on the paper, each claim
 *  marked; a switch between reviews when the task holds more than one. */
export function ReviewPanel() {
  const taskId = useParams().taskId ?? "";
  const reviews = useLabsObjects(taskId, "review");
  // A review started on the New page or by the agent runs before its row lands.
  const progress = useLabsProgress(taskId);
  const [chosen, setChosen] = useState<string | null>(null);
  const selected = chosen ?? reviews.data?.[0]?.id ?? null;
  if (reviews.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (reviews.isError)
    return (
      <ListError actionLabel="Try again" onRetry={() => void reviews.refetch()}>
        Reviews couldn't be loaded.
      </ListError>
    );
  if (reviews.data.length === 0)
    return progress.running ? (
      <p role="status" className="flex items-center gap-2 text-body text-grey">
        <LiveMark />
        {progress.latest ?? "Starting the review…"}
      </p>
    ) : (
      <ListEmpty label="No reviews yet.">
        Ask the Policy Agent on the{" "}
        <Link to={`/tasks/${taskId}`} className={PROSE_LINK_CLASS}>
          {LIFECYCLE_LABELS.agent} tab
        </Link>{" "}
        to review a text.
      </ListEmpty>
    );
  return (
    <div className="flex flex-col gap-6">
      {reviews.data.length > 1 && (
        <ul className={cn(LIST_FRAME_CLASS, "mx-auto w-full", READING_COLUMN_MAX_W)} aria-label="Reviews">
          {reviews.data.map((row) => (
            <li key={row.id} className="border-b border-line last:border-b-0">
              <button
                type="button"
                aria-current={row.id === selected ? "true" : undefined}
                onClick={() => setChosen(row.id)}
                className={cn(
                  "flex w-full cursor-pointer items-baseline gap-3 px-3 py-2 text-left text-meta hover:bg-hover-fill",
                  row.id === selected && "bg-hover-fill font-semibold",
                )}
              >
                <span className="min-w-0 flex-1 truncate text-navy">{scrub(row.title ?? row.id)}</span>
                <span className="text-grey">{row.status === "running" ? "Running" : row.status === "failed" ? "Failed" : formatDate(row.created_at, "short")}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {selected !== null && <ReviewDetail key={selected} taskId={taskId} id={selected} />}
    </div>
  );
}

function ReviewDetail({ taskId, id }: { taskId: string; id: string }) {
  const review = useLabsObject(taskId, id);
  const taskName = useTask(taskId).data?.name;
  const [open, setOpen] = useState<Span | null>(null);
  const [checks, setChecks] = useState<Record<string, Check>>({});
  const panel = usePanelWidth({ label: "Resize the evidence panel", initial: 420, edge: "left" });
  const dock = useRef<HTMLDivElement>(null);
  // On a phone the panel opens under the text: bring it into view.
  useEffect(() => {
    if (open !== null) dock.current?.scrollIntoView?.({ block: "nearest" });
  }, [open]);
  if (review.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (review.isError) return <ListError actionLabel="Try again" onRetry={() => void review.refetch()}>This review couldn't be loaded.</ListError>;
  const payload = review.data.payload as unknown as ReviewPayload;
  // A review nobody titled carries the first words of its text: the task's name reads better.
  const untitled = payload.text.replace(/\s+/g, " ").trim().startsWith(payload.title);
  const title = (untitled && taskName) || payload.title;
  if (review.data.status === "failed") return <p role="alert" className="text-body text-red-deep">The review failed: {payload.error ?? "unknown error"}</p>;
  // While it runs the text shows at once, its claims as they are found, each
  // taking its verdict's tone as its check lands.
  const running = review.data.status === "running";
  const toCheck = payload.claims.filter((claim) => claim.checked).length;
  const checked = payload.claims.filter((claim) => claim.checked && claim.pending !== true).length;
  const tally = running
    ? payload.claims.length === 0
      ? "Finding the claims worth checking…"
      : `${formatCount(checked)} of ${formatCount(toCheck)} claims checked`
    : checked === 1
      ? "1 claim checked"
      : `${formatCount(checked)} claims checked`;
  const setCheck = (span: Span, check: Check | null) =>
    setChecks((now) => {
      const next = { ...now };
      if (check === null) delete next[spanKey(span)];
      else next[spanKey(span)] = check;
      return next;
    });
  return (
    // The paper as the other results set it, centred with the evidence panel beside it.
    <section aria-label="Review" className="flex items-start justify-center gap-6 max-lg:flex-col">
      <div className={cn("min-w-0 flex-1 max-lg:w-full", READING_COLUMN_MAX_W)}>
        <article className={cn(REPORT_PAGE_CLASS, "my-0")}>
          <header>
            <ReportKindRow kind="Review" />
            <h2 className={REPORT_TITLE_CLASS}>{scrub(title)}</h2>
            <p role="status" className={cn(REPORT_DATELINE_CLASS, "flex items-center gap-2")}>
              {running && <LiveMark />}
              {tally}
            </p>
          </header>
          <ClaimText text={payload.text} claims={payload.claims} open={open} onOpen={setOpen} sentencesOpen={!running} />
        </article>
        <p className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-meta text-grey">
          {KEY.map(({ tone, words }) => (
            <span key={tone} className="inline-flex items-center gap-1.5">
              <ToneSquare colour={tone} />
              {words}
            </span>
          ))}
          <span>Dotted: an opinion, not checked</span>
          {running ? <span>Dashed blue: being checked</span> : <span>Click any other sentence to check it too</span>}
        </p>
      </div>
      {open !== null && (
        <div ref={dock} className="anim-dock-in lg:sticky lg:top-6 lg:h-[calc(100svh-12rem)] max-lg:w-full">
          <SidePanel label={PROVENANCE_SHEET_TITLE} panel={panel} onClose={() => setOpen(null)}>
            <h3 className="font-display text-lead font-bold text-navy">{PROVENANCE_SHEET_TITLE}</h3>
            <SpanEvidence
              key={spanKey(open)}
              taskId={taskId}
              reviewId={id}
              text={payload.text}
              span={open}
              claim={payload.claims.find((claim) => claim.start === open.start && claim.end === open.end)}
              check={checks[spanKey(open)]}
              onCheck={(check) => setCheck(open, check)}
            />
          </SidePanel>
        </div>
      )}
      {Object.entries(checks).map(([key, check]) =>
        "run" in check ? (
          <CheckWatch
            key={key}
            taskId={taskId}
            runId={check.run}
            onEnd={(error) => {
              const [start, end] = key.split(":").map(Number);
              setCheck({ start, end }, error === null ? null : { error });
              void review.refetch();
            }}
          />
        ) : null,
      )}
    </section>
  );
}

/** Follows one sentence check's run and reports when it ends. Renders nothing. */
function CheckWatch({ taskId, runId, onEnd }: { taskId: string; runId: string; onEnd: (error: string | null) => void }) {
  const run = useLabsObject(taskId, runId);
  const status = run.data?.status;
  const error = run.data?.payload.error;
  useEffect(() => {
    if (status === "succeeded") onEnd(null);
    else if (status === "failed") onEnd(String(error ?? "unknown error"));
  }, [status, error, onEnd]);
  return null;
}

/** The text as a document: each claim marked in its verdict's tone (an
 *  opinion dotted, a claim still being checked dashed, with no tone yet),
 *  every other sentence open to a check once the review is done. Overlapping
 *  claims after the first are left unmarked. */
function ClaimText({
  text,
  claims,
  open,
  onOpen,
  sentencesOpen,
}: {
  text: string;
  claims: ReviewClaim[];
  open: Span | null;
  onOpen: (span: Span) => void;
  sentencesOpen: boolean;
}) {
  const parts: ReactNode[] = [];
  let at = 0;
  const plainUntil = (to: number) => {
    if (!sentencesOpen) {
      parts.push(text.slice(at, to));
      at = to;
      return;
    }
    for (const span of sentences(text, at, to)) {
      parts.push(text.slice(at, span.start));
      const active = open !== null && spanKey(open) === spanKey(span);
      parts.push(
        <span
          key={`s${span.start}`}
          {...pressable(() => onOpen(span))}
          aria-pressed={active}
          className={cn("cursor-pointer transition-colors duration-150 hover:bg-hover-fill", active && "bg-hover-fill")}
        >
          {scrub(text.slice(span.start, span.end))}
        </span>,
      );
      at = span.end;
    }
    parts.push(text.slice(at, to));
    at = to;
  };
  for (const claim of [...claims].sort((a, b) => a.start - b.start)) {
    if (claim.start < at) continue;
    plainUntil(claim.start);
    const tone = claimTone(claim);
    const active = open !== null && open.start === claim.start && open.end === claim.end;
    const pending = claim.pending === true;
    const toned = claim.checked && !pending;
    const label = pending ? "Checking" : claim.verdict === null ? "Not checked" : VERDICT_LABEL[claim.verdict];
    parts.push(
      <span
        key={`c${claim.start}`}
        {...pressable(() => onOpen({ start: claim.start, end: claim.end }))}
        aria-pressed={active}
        aria-label={`Claim, ${label}: ${claim.claim}`}
        className={cn(
          // A verdict landing eases its tone in, as a value lands.
          "cursor-pointer transition-[background-color,box-shadow] duration-300 ease-[var(--ease-out-strong)] motion-reduce:transition-none",
          toned
            ? TINT[tone]
            : // Blue marks live work: a claim being checked is dashed blue, an opinion dotted grey.
              cn("underline decoration-2 underline-offset-4", pending ? "decoration-blue decoration-dashed" : "decoration-grey decoration-dotted"),
          !toned && active && "bg-ground",
        )}
        style={toned ? { boxShadow: `inset 0 ${active ? -3 : -2}px 0 ${TONE_VAR[tone]}${active ? `, 0 0 0 2px ${TONE_VAR[tone]}` : ""}` } : undefined}
      >
        {scrub(text.slice(claim.start, claim.end))}
      </span>,
    );
    at = claim.end;
  }
  plainUntil(text.length);
  return <div className={cn("mt-6 max-w-prose-measure whitespace-pre-wrap", REPORT_BODY_CLASS)}>{parts}</div>;
}

/** The panel's body for one span: a claim's verdict, balance and sources, or
 *  for any other sentence the offer to check it. */
function SpanEvidence({
  taskId,
  reviewId,
  text,
  span,
  claim,
  check,
  onCheck,
}: {
  taskId: string;
  reviewId: string;
  text: string;
  span: Span;
  claim: ReviewClaim | undefined;
  check: Check | undefined;
  onCheck: (check: Check) => void;
}) {
  const checkSentence = useLabsOp(taskId, "review.check_sentence");
  const words = claim?.claim ?? text.slice(span.start, span.end);
  const claimBlock = (
    <div>
      <ProvenanceLabel>Claim</ProvenanceLabel>
      <p className="border-l-2 border-l-blue pl-3 text-body text-navy">{scrub(words)}</p>
    </div>
  );
  if (claim === undefined) {
    return (
      <div className="mt-4 space-y-4">
        {claimBlock}
        {check === undefined || "error" in check ? (
          <>
            <p className="text-body text-grey">Policy Atlas did not pick this sentence as a claim to check.</p>
            <Button
              size="sm"
              disabled={checkSentence.isPending}
              onClick={() =>
                checkSentence.mutate(
                  { id: reviewId, start: span.start, end: span.end },
                  { onSuccess: (out) => onCheck({ run: String((out.run as { id: string }).id) }) },
                )
              }
            >
              Check this sentence
            </Button>
            {(check !== undefined || checkSentence.error !== null) && (
              <p role="alert" className="text-body text-red-deep">
                {check !== undefined && "error" in check ? `The check failed: ${check.error}` : checkSentence.error?.message}
              </p>
            )}
          </>
        ) : (
          <p role="status" className="text-body text-grey">
            Added to the claims to check. Policy Atlas will search the evidence for it.
          </p>
        )}
      </div>
    );
  }
  if (claim.pending === true) {
    return (
      <div className="mt-4 space-y-4">
        {claimBlock}
        <div>
          <ProvenanceLabel>Verdict</ProvenanceLabel>
          <div className="border border-line px-3 py-2">
            <p className="flex items-center gap-2 text-body font-semibold text-navy">
              <LiveMark />
              Checking…
            </p>
            <p className="mt-0.5 text-body text-grey">Policy Atlas is searching the evidence for this claim. Its verdict and sources appear here when the check lands.</p>
          </div>
        </div>
      </div>
    );
  }
  if (claim.verdict === null) {
    return (
      <div className="mt-4 space-y-4">
        {claimBlock}
        <div>
          <ProvenanceLabel>Verdict</ProvenanceLabel>
          <div className={cn("px-3 py-2", TINT.grey)}>
            <VerdictMark colour="grey" word="Not checked" className="text-body font-semibold text-navy" />
            <p className="mt-0.5 text-body text-grey">This is an opinion, not a factual claim, so there is nothing to check it against.</p>
          </div>
        </div>
      </div>
    );
  }
  // A passage not about the claim (or whose quote was not found in it) says nothing either way.
  const about = claim.judgements.filter((judgement) => judgement.support !== "not_about");
  const tone = VERDICT_COLOUR[claim.verdict];
  const boxId = (index: number) => `review-source-${index}`;
  return (
    <div className="mt-4 space-y-4">
      {claimBlock}
      <div>
        <ProvenanceLabel>Verdict</ProvenanceLabel>
        <div className={cn("px-3 py-2", TINT[tone])}>
          <VerdictMark colour={tone} word={VERDICT_LABEL[claim.verdict]} className="text-body font-semibold text-navy" />
          {/* The verdict in words; an older review, or a failed check, has none. */}
          {claim.summary?.trim() && <p className="mt-0.5 text-body text-ink">{scrub(claim.summary)}</p>}
        </div>
      </div>
      {about.length > 0 && (
        <div>
          <ProvenanceLabel>Evidence balance</ProvenanceLabel>
          <EvidenceBalance
            documents={about}
            detail={(judgement) => (
              <>
                <span className="block font-semibold text-navy">{scrub(judgement.source.title || "Untitled source")}</span>
                <span className="block text-meta text-grey">{SUPPORT_LABEL[judgement.support]}</span>
              </>
            )}
            onOpen={(judgement) => {
              const box = document.getElementById(boxId(about.indexOf(judgement)));
              box?.scrollIntoView({ block: "nearest" });
              box?.focus({ preventScroll: true });
            }}
          />
        </div>
      )}
      {about.length > 0 && (
        <div className="space-y-4">
          <ProvenanceLabel>{about.length === 1 ? "Source" : `Sources · ${about.length}`}</ProvenanceLabel>
          {about.map((judgement, index) => (
            <SourceBox key={judgement.passage_id} id={boxId(index)} n={index + 1} judgement={judgement} />
          ))}
        </div>
      )}
    </div>
  );
}

/** One source's box, as the citation sheet draws it: the number and title,
 *  the year, what it says about the claim, then the quote highlighted. */
function SourceBox({ id, n, judgement }: { id: string; n: number; judgement: Judgement }) {
  const { source } = judgement;
  const title = scrub(source.title || "Untitled source");
  const colour = SUPPORT_COLOUR[judgement.support];
  return (
    <div id={id} tabIndex={-1} className="border border-line p-4 outline-offset-2">
      <p className="flex items-baseline gap-1.5 text-body font-semibold text-navy [overflow-wrap:anywhere]">
        <span className="shrink-0 font-normal tabular-nums text-grey">[{n}]</span>
        {source.url ? (
          <ExternalLink href={source.url} className={SOURCE_TITLE_LINK_CLASS}>
            {title}
          </ExternalLink>
        ) : (
          <span>{title}</span>
        )}
      </p>
      {source.year != null && source.year !== "" && <p className="mt-0.5 text-body text-grey">{source.year}</p>}
      {source.origin === "overton" && (
        <p className="mt-0.5 text-meta text-grey">Policy document. The quote is from Overton's summary of it, not from the document itself.</p>
      )}
      <p className="mt-1 text-meta text-ink">
        <VerdictMark colour={colour} word={SUPPORT_LABEL[judgement.support]} />
      </p>
      <div className="mt-3">
        <ProvenanceLabel>Quote</ProvenanceLabel>
        <p className="text-body">
          <mark className="bg-yellow-tint text-navy">{scrub(judgement.quote)}</mark>
        </p>
        {judgement.note !== "" && <p className="mt-2 text-body text-grey">{scrub(judgement.note)}</p>}
      </div>
    </div>
  );
}
