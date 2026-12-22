import { useState, type FormEvent } from "react";
import { useParams } from "react-router";

import { formatDate } from "../../../lib/dates";
import { Button } from "../../../ui/brand/Button";
import { FIELD_CLASS, FIELD_LABEL_CLASS } from "../../toc/Editing";
import { useLabsObjects, useLabsOp, type LabsObject } from "../labsApi";
import { ActorBadge } from "./ActorBadge";
import { useLabsRead } from "./labsRead";

/** A quote the person selected inside the commented text (W3C Web Annotation TextQuote). */
export interface SelectedQuote {
  exact: string;
  prefix?: string;
  suffix?: string;
}

type Thread = LabsObject & { replies: LabsObject[] };

function text(row: LabsObject): string {
  return String((row.payload as { text?: unknown }).text ?? "");
}

function quoteOf(row: LabsObject): string | null {
  const anchor = (row.payload as { anchor?: { selector?: { type?: string; exact?: string } } }).anchor;
  return anchor?.selector?.type === "TextQuote" ? (anchor.selector.exact ?? null) : null;
}

function Byline({ row }: { row: LabsObject }) {
  return (
    <p className="flex items-center gap-2 text-meta text-grey">
      <ActorBadge agent={row.created_by_agent} />
      {formatDate(row.created_at, "short")}, {formatDate(row.created_at, "time")}
    </p>
  );
}

function ReplyBox({ taskId, thread }: { taskId: string; thread: Thread }) {
  const [draft, setDraft] = useState("");
  const reply = useLabsOp(taskId, "comment.reply");
  const toggle = useLabsOp(taskId, thread.status === "resolved" ? "comment.reopen" : "comment.resolve");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    reply.mutate({ comment_id: thread.id, text: draft }, { onSuccess: () => setDraft("") });
  };
  const failed = reply.error ?? toggle.error;
  return (
    <form onSubmit={submit} className="mt-2 flex flex-col gap-2">
      <label className="sr-only" htmlFor={`reply-${thread.id}`}>
        Reply
      </label>
      <textarea
        id={`reply-${thread.id}`}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        rows={2}
        maxLength={10000}
        placeholder="Reply"
        className={`${FIELD_CLASS} resize-y text-body`}
      />
      {failed !== null && (
        <p role="alert" className="text-meta text-red-deep">
          {failed.message}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" size="sm" variant="outline" disabled={draft.trim() === "" || reply.isPending}>
          Reply
        </Button>
        <Button
          type="button"
          size="sm"
          variant="secondary"
          disabled={toggle.isPending}
          onClick={() => toggle.mutate({ comment_id: thread.id })}
        >
          {thread.status === "resolved" ? "Reopen" : "Resolve"}
        </Button>
      </div>
    </form>
  );
}

/**
 * Comment threads on one Labs object: start a thread (anchored to a selected quote
 * when one is given), reply, resolve and reopen. Anyone who can read the task can comment.
 * With `wholeTask`, the list holds every thread of the task (those an agent
 * started on another object too); a new comment still goes on `targetId`.
 */
export function CommentsSidebar({
  targetId,
  quote,
  wholeTask = false,
}: {
  targetId: string;
  quote?: SelectedQuote;
  wholeTask?: boolean;
}) {
  const taskId = useParams().taskId ?? "";
  const threads = useLabsRead<{ threads: Thread[] }>(taskId, "comment.list", wholeTask ? {} : { target_id: targetId });
  const add = useLabsOp(taskId, "add_comment");
  const [draft, setDraft] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const anchor = quote === undefined ? undefined : { target_id: targetId, selector: { type: "TextQuote", ...quote } };
    add.mutate({ target_id: targetId, text: draft, anchor }, { onSuccess: () => setDraft("") });
  };
  return (
    <aside aria-label="Comments" className="flex flex-col gap-4">
      <h2 className="text-meta font-semibold text-navy">Comments</h2>
      <form onSubmit={submit} className="flex flex-col gap-2">
        {quote !== undefined && <blockquote className="border-l-2 border-line-2 pl-2 text-meta text-grey">{quote.exact}</blockquote>}
        <label className={FIELD_LABEL_CLASS} htmlFor={`comment-${targetId}`}>
          New comment
        </label>
        <textarea
          id={`comment-${targetId}`}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          rows={3}
          maxLength={10000}
          className={`${FIELD_CLASS} resize-y text-body`}
        />
        {add.error !== null && (
          <p role="alert" className="text-meta text-red-deep">
            {add.error.message}
          </p>
        )}
        <Button type="submit" size="sm" disabled={draft.trim() === "" || add.isPending} className="self-start">
          Comment
        </Button>
      </form>
      {threads.isPending && <p className="text-meta text-grey">Loading…</p>}
      {threads.isError && <p role="alert" className="text-meta text-red-deep">Comments couldn't be loaded.</p>}
      {threads.data?.threads.length === 0 && <p className="text-meta text-grey">No comments yet.</p>}
      <ul className="flex flex-col gap-4">
        {threads.data?.threads.map((thread) => (
          <li key={thread.id} className="border border-line-2 bg-paper p-3">
            {thread.status === "resolved" && <p className="mb-1 text-meta font-semibold text-grey">Resolved</p>}
            {quoteOf(thread) !== null && <blockquote className="mb-1 border-l-2 border-line-2 pl-2 text-meta text-grey">{quoteOf(thread)}</blockquote>}
            <p className="text-body text-ink">{text(thread)}</p>
            <Byline row={thread} />
            {thread.replies.length > 0 && (
              <ul className="mt-2 flex flex-col gap-2 border-l border-line pl-3">
                {thread.replies.map((reply) => (
                  <li key={reply.id}>
                    <p className="text-body text-ink">{text(reply)}</p>
                    <Byline row={reply} />
                  </li>
                ))}
              </ul>
            )}
            <ReplyBox taskId={taskId} thread={thread} />
          </li>
        ))}
      </ul>
    </aside>
  );
}

/** The kinds that are a Labs task's result, which a comment on the task goes on. */
const RESULT_KINDS = new Set(["review", "expert_map", "value_model"]);

/**
 * The task's comment threads, on its History tab: every thread of the task,
 * with a box to add one on the task's newest result. Nothing until the task
 * has a result to comment on.
 */
export function LabsComments() {
  const taskId = useParams().taskId ?? "";
  const objects = useLabsObjects(taskId);
  const target = (objects.data ?? []).find((row) => RESULT_KINDS.has(row.kind));
  if (target === undefined) return null;
  return <CommentsSidebar targetId={target.id} wholeTask />;
}
