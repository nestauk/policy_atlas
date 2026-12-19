import { useState, type ChangeEvent, type ReactNode } from "react";
import { useParams } from "react-router";

import { formatDate } from "../../../lib/dates";
import { scrub } from "../../../lib/scrub";
import { Button } from "../../../ui/brand/Button";
import { cn } from "../../../ui/brand/cn";
import type { ToneColour } from "../../../ui/brand/evidence";
import { ToneSquare } from "../../../ui/brand/EvidenceMarks";
import { ExternalLink } from "../../../ui/brand/ExternalLink";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../../ui/brand/list/ListStates";
import { SOURCE_TITLE_LINK_CLASS } from "../../../ui/brand/reference";
import { ITEM_QUOTE, ITEM_TITLE } from "../../toc/Documents";
import { FIELD_CLASS, FIELD_LABEL_CLASS } from "../../toc/Editing";
import { useLabsObject, useLabsObjects, useLabsOp } from "../labsApi";

/** The longest text a review takes (the operation refuses more). */
const MAX_CHARS = 60_000;

type Stance = "supports" | "contradicts" | "unclear";

interface ReviewSource {
  title: string | null;
  doi?: string | null;
  year?: number | string | null;
  url?: string | null;
  origin: "task" | "openalex";
}

interface ReviewStance {
  passage_id: string;
  source: ReviewSource;
  stance: Stance;
  quote: string;
  note: string;
  quote_verified: boolean;
}

interface ReviewClaim {
  claim: string;
  quote: string;
  start: number;
  end: number;
  kind: string;
  importance: "central" | "supporting";
  stances: ReviewStance[];
  tally: Record<Stance, number>;
}

interface ReviewPayload {
  text: string;
  title: string;
  claims: ReviewClaim[];
  error?: string;
}

/** A claim's tone, from its tally only: any source against is red, only
 *  sources for is green, otherwise grey (nothing settles it). */
function claimTone(claim: ReviewClaim): ToneColour {
  if (claim.tally.contradicts > 0) return "red";
  if (claim.tally.supports > 0) return "green";
  return "grey";
}

const MARK_CLASS: Record<ToneColour, string> = {
  red: "bg-red-tint border-red-tint-edge",
  green: "bg-green-tint border-green-tint-edge",
  yellow: "bg-yellow-tint border-yellow-tint-edge",
  grey: "bg-paper-2 border-line-2",
};

const STANCE_WORD: Record<Stance, string> = {
  supports: "Supports",
  contradicts: "Contradicts",
  unclear: "Does not settle it",
};

const STANCE_TONE: Record<Stance, ToneColour> = { supports: "green", contradicts: "red", unclear: "grey" };

/** Critical review: paste a text, see each checkable claim and what sources say about it. */
export function ReviewPanel() {
  const taskId = useParams().taskId ?? "";
  const reviews = useLabsObjects(taskId, "review");
  const [chosen, setChosen] = useState<string | null>(null);
  const selected = chosen ?? reviews.data?.[0]?.id ?? null;
  return (
    <div className="flex flex-col gap-6">
      <header>
        <h2 className="text-lead font-semibold text-navy">Critical review</h2>
        <p className="mt-1 text-body text-grey">
          Paste a briefing, report or speech. Each checkable claim is checked against this task's sources, or OpenAlex when
          the task has none. There is no overall grade: read the sources and judge.
        </p>
      </header>
      <ReviewForm taskId={taskId} onStarted={setChosen} />
      {reviews.isPending ? (
        <p className="text-meta text-grey">Loading…</p>
      ) : reviews.isError ? (
        <ListError actionLabel="Try again" onRetry={() => void reviews.refetch()}>
          Reviews couldn't be loaded.
        </ListError>
      ) : reviews.data.length === 0 ? (
        <ListEmpty label="No reviews yet." />
      ) : (
        <>
          <ul className={LIST_FRAME_CLASS} aria-label="Reviews">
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
          {selected !== null && <ReviewDetail key={selected} taskId={taskId} id={selected} />}
        </>
      )}
    </div>
  );
}

function ReviewForm({ taskId, onStarted }: { taskId: string; onStarted: (id: string) => void }) {
  const start = useLabsOp(taskId, "review.start");
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [fileError, setFileError] = useState<string | null>(null);

  async function readFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file === undefined) return;
    setFileError(null);
    try {
      setText(await file.text());
      if (title === "") setTitle(file.name.replace(/\.(txt|md)$/i, ""));
    } catch {
      setFileError("That file couldn't be read.");
    }
  }

  const tooLong = text.length > MAX_CHARS;
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        start.mutate(
          { text, ...(title.trim() === "" ? {} : { title: title.trim() }) },
          {
            onSuccess: (result) => {
              const made = (result as { object?: { id?: string } }).object?.id;
              if (made !== undefined) onStarted(made);
              setText("");
              setTitle("");
            },
          },
        );
      }}
    >
      <label className="flex flex-col gap-1">
        <span className={FIELD_LABEL_CLASS}>Title (optional)</span>
        <input className={FIELD_CLASS} value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
      </label>
      <label className="flex flex-col gap-1">
        <span className={FIELD_LABEL_CLASS}>Text to review</span>
        <textarea className={cn(FIELD_CLASS, "min-h-40 text-body")} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" size="sm" variant="start" disabled={text.trim() === "" || tooLong || start.isPending}>
          {start.isPending ? "Starting…" : "Start review"}
        </Button>
        <label className="cursor-pointer text-meta font-semibold text-navy underline">
          Upload a .txt or .md file
          <input type="file" accept=".txt,.md,text/plain,text/markdown" className="sr-only" onChange={(e) => void readFile(e)} />
        </label>
        <span className={cn("text-meta", tooLong ? "text-red-deep" : "text-grey")}>
          {text.length.toLocaleString()} of {MAX_CHARS.toLocaleString()} characters
        </span>
      </div>
      {(fileError ?? start.error?.message) && (
        <p role="alert" className="text-body text-red-deep">
          {fileError ?? start.error?.message}
        </p>
      )}
    </form>
  );
}

function ReviewDetail({ taskId, id }: { taskId: string; id: string }) {
  const review = useLabsObject(taskId, id);
  const [open, setOpen] = useState<number | null>(null);
  if (review.isPending) return <p className="text-meta text-grey">Loading…</p>;
  if (review.isError) return <ListError actionLabel="Try again" onRetry={() => void review.refetch()}>This review couldn't be loaded.</ListError>;
  const payload = review.data.payload as unknown as ReviewPayload;
  if (review.data.status === "running") return <p className="text-body text-grey">Finding the claims and checking each against sources… This takes a minute or two.</p>;
  if (review.data.status === "failed") return <p role="alert" className="text-body text-red-deep">The review failed: {payload.error ?? "unknown error"}</p>;
  const claim = open === null ? null : payload.claims[open];
  return (
    <section aria-label="Review" className="flex gap-6 max-lg:flex-col">
      <div className="min-w-0 flex-1">
        <p className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-meta text-grey">
          <span>{payload.claims.length === 1 ? "1 claim" : `${payload.claims.length} claims`}. Select one to see its sources.</span>
          {(["red", "green", "grey"] as const).map((tone) => (
            <span key={tone} className="inline-flex items-center gap-1.5">
              <ToneSquare colour={tone} />
              {tone === "red" ? "A source contradicts it" : tone === "green" ? "Only supporting sources" : "Nothing settles it"}
            </span>
          ))}
        </p>
        <ClaimText text={payload.text} claims={payload.claims} open={open} onOpen={setOpen} />
      </div>
      {claim != null && <ClaimSources claim={claim} onClose={() => setOpen(null)} />}
    </section>
  );
}

/** The text with each claim's quote as a button, in its tone. Overlapping
 *  claims after the first are left unmarked. */
function ClaimText({ text, claims, open, onOpen }: { text: string; claims: ReviewClaim[]; open: number | null; onOpen: (index: number) => void }) {
  const order = claims.map((claim, index) => ({ claim, index })).sort((a, b) => a.claim.start - b.claim.start);
  const parts: ReactNode[] = [];
  let at = 0;
  for (const { claim, index } of order) {
    if (claim.start < at) continue;
    parts.push(text.slice(at, claim.start));
    parts.push(
      <button
        key={index}
        type="button"
        aria-pressed={open === index}
        aria-label={`Claim: ${claim.claim}`}
        onClick={() => onOpen(index)}
        className={cn(
          "inline cursor-pointer border-b-2 text-left focus-visible:outline-2 focus-visible:outline-blue",
          MARK_CLASS[claimTone(claim)],
          open === index && "outline-2 outline-navy",
        )}
      >
        {scrub(text.slice(claim.start, claim.end))}
      </button>,
    );
    at = claim.end;
  }
  parts.push(text.slice(at));
  return <div className="whitespace-pre-wrap text-body text-ink">{parts}</div>;
}

function ClaimSources({ claim, onClose }: { claim: ReviewClaim; onClose: () => void }) {
  return (
    <aside aria-label="Claim sources" className="w-full shrink-0 lg:w-96">
      <div className="flex items-start gap-2">
        <p className={cn(ITEM_TITLE, "flex-1 text-body")}>{scrub(claim.claim)}</p>
        <Button size="sm" variant="ghost" onClick={onClose}>
          Close
        </Button>
      </div>
      <p className="mt-1 text-meta text-grey">
        {claim.importance === "central" ? "Central" : "Supporting"} claim · {claim.tally.supports} support · {claim.tally.contradicts} contradict ·{" "}
        {claim.tally.unclear} unclear
      </p>
      {claim.stances.length === 0 ? (
        <p className="mt-3 text-body text-grey">No sources were found for this claim.</p>
      ) : (
        <ul className="mt-2">
          {claim.stances.map((stance) => (
            <li key={stance.passage_id} className="border-t border-line py-2.5 text-body">
              <p className={ITEM_TITLE}>
                {stance.source.url ? (
                  <ExternalLink href={stance.source.url} className={SOURCE_TITLE_LINK_CLASS}>
                    {scrub(stance.source.title || "Untitled source")}
                  </ExternalLink>
                ) : (
                  scrub(stance.source.title || "Untitled source")
                )}
              </p>
              <p className="mt-0.5 text-meta text-grey">
                {[stance.source.year, stance.source.origin === "task" ? "This task's sources" : "OpenAlex"].filter(Boolean).join(" · ")}
              </p>
              <p className="mt-1 inline-flex items-center gap-1.5 font-semibold text-navy">
                <ToneSquare colour={STANCE_TONE[stance.stance]} />
                {STANCE_WORD[stance.stance]}
              </p>
              <q className={ITEM_QUOTE}>{scrub(stance.quote)}</q>
              {!stance.quote_verified && (
                <p className="mt-1 text-meta text-red-deep">This quote was not found in the source, so the stance is set to unclear.</p>
              )}
              <p className="mt-1 text-meta text-ink">{scrub(stance.note)}</p>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}
