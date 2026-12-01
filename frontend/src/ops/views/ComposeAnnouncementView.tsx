import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type InputHTMLAttributes } from "react";
import { useLocation, useNavigate, useParams } from "react-router";

import { base64Of } from "../../lib/base64";
import { formatDate } from "../../lib/dates";
import { formatCount } from "../../lib/format";
import { Button } from "../../ui/brand/Button";
import { FilterChip } from "../../ui/brand/Chip";
import { cn } from "../../ui/brand/cn";
import { BoldIcon, ItalicIcon, LinkIcon, iconButtonClass } from "../../ui/brand/icons";
import { QUIET_CONTROL_CLASS } from "../../ui/brand/inlineActions";
import { PANE_LABEL_CLASS } from "../../ui/brand/label";
import { ChoiceRow } from "../../ui/brand/ChoiceRow";
import { PageBackLink } from "../../ui/brand/PageHeader";
import { ARRIVE_MS, canAnimate } from "../../ui/motion/motion";
import {
  OpsApiError,
  useAnnouncementDraft,
  useAnnouncements,
  useCohorts,
  useDraftCalls,
  useOrganisations,
  usePeople,
  useRecipientPreview,
  useSendAnnouncement,
  useSendTest,
  useUploadImage,
  type AnnouncementDraft,
  type AnnouncementKind,
  type Audience,
  type DraftFields,
  type RecipientPreview,
} from "../api";
import { plural, sentence } from "../format";
import {
  DANGER_CLASS,
  Dialog,
  FailedDialog,
  FailedLine,
  Field,
  FormHeader,
  INPUT_CLASS,
  Loading,
  SearchSelect,
  ShowMoreFoot,
  useShowMore,
} from "../ui";
import { EmailPreview, KIND_WORDS, LEFT_OUT_WORDS, Marked, leftOutReasons, leftOutTotal } from "./announcementParts";

/* Compose (design annex § Compose and § Confirm dialog). */

/** The form's fields, as a draft holds them (not the picture's bytes). */
interface Draft {
  kind: AnnouncementKind;
  everyone: boolean;
  chosen: string[];
  subject: string;
  body: string;
  button_label: string;
  button_url: string;
  image_url: string;
  image_alt: string;
}

const EMPTY: Draft = {
  kind: "product_update",
  everyone: false,
  chosen: [],
  subject: "",
  body: "",
  button_label: "",
  button_url: "",
  image_url: "",
  image_alt: "",
};

/** The text fields, in the server's names. */
const FIELDS = ["subject", "body", "button_label", "button_url", "image_url", "image_alt"] as const;
type FieldName = (typeof FIELDS)[number] | "form";

/** The chosen items as the routes take them, "everyone" as the form has it. A chosen item is "cohort:<id>", "org:<id>" or "user:<id>". */
function chosenOf(draft: Draft): Audience {
  const ids = (prefix: string) => draft.chosen.filter((key) => key.startsWith(prefix)).map((key) => key.slice(prefix.length));
  return { everyone: draft.everyone, cohort_ids: ids("cohort:"), org_ids: ids("org:"), user_ids: ids("user:") };
}

/** The audience as the routes take it: no chosen items while "everyone" is on. */
function audienceOf(draft: Draft): Audience {
  return draft.everyone ? { everyone: true, cohort_ids: [], org_ids: [], user_ids: [] } : chosenOf(draft);
}

/** The form as the draft routes take it; the chosen items are kept while "everyone" is on. */
function draftFieldsOf(draft: Draft): DraftFields {
  const { kind, subject, body, button_label, button_url, image_url, image_alt } = draft;
  return {
    kind,
    subject,
    body,
    button_label,
    button_url,
    image_url,
    image_alt,
    audience: chosenOf(draft),
  };
}

/** A saved draft as the form's fields. */
function draftOf(saved: AnnouncementDraft): Draft {
  const { kind, subject, body, button_label, button_url, image_url, image_alt, audience } = saved;
  const keys = (prefix: string, ids: string[] | undefined) => (ids ?? []).map((id) => `${prefix}${id}`);
  return {
    kind,
    everyone: audience.everyone,
    chosen: [...keys("cohort:", audience.cohort_ids), ...keys("org:", audience.org_ids), ...keys("user:", audience.user_ids)],
    subject,
    body,
    button_label,
    button_url,
    image_url,
    image_alt,
  };
}

/** How long after the last change a draft saves by itself. */
const SAVE_AFTER_MS = 1000;

type SaveStatus = "idle" | "saving" | "saved" | "failed";
/** How the last save ended: saved, someone else's newer version, the draft gone, or a failure. */
type SaveOutcome = "saved" | "changed" | "gone" | "failed";
interface DraftConflict {
  name: string | null;
  at: string;
  version: number;
}

/** The newer version a 409 `draft_changed` names (from a save, a send or a delete), or null for any other error. */
function conflictOf(error: unknown): DraftConflict | null {
  if (!(error instanceof OpsApiError && error.code === "draft_changed")) return null;
  const details = error.details as { updated_by_name: string | null; updated_at: string; version: number };
  return { name: details.updated_by_name, at: details.updated_at, version: details.version };
}

/**
 * The draft's autosave, one per open form. The first real change of a new
 * email creates the draft at once; later changes save a second after the last
 * one. One save is in flight at a time, and the latest form is saved after it.
 * An answer only moves the version on; it never touches the form. A save that
 * finds someone else's newer version, or finds the draft gone, stops the
 * saving until the operator chooses (`resume` or `saveAsNew`).
 *
 * Args:
 *   calls: The draft routes.
 *   opened: The draft the page opened, or null for a new email.
 *   report: Where the saver tells the page its status, a conflict, a gone
 *     draft and a new draft's id.
 */
function createSaver(
  calls: ReturnType<typeof useDraftCalls>,
  opened: AnnouncementDraft | null,
  report: {
    status: (status: SaveStatus) => void;
    conflict: (conflict: DraftConflict) => void;
    gone: () => void;
    created: (id: string) => void;
  },
) {
  const start = opened === null ? EMPTY : draftOf(opened);
  let id = opened?.draft_id ?? null;
  let version = opened?.version ?? 0;
  let saved = JSON.stringify(draftFieldsOf(start));
  let latest = start;
  let running: Promise<SaveOutcome> | null = null;
  let outcome: SaveOutcome = "saved";
  let paused = false;
  let timer = 0;

  const run = (keepalive = false): Promise<SaveOutcome> => {
    window.clearTimeout(timer);
    if (running !== null) return running;
    running = (async () => {
      while (!paused) {
        const fields = draftFieldsOf(latest);
        const text = JSON.stringify(fields);
        if (text === saved) return (outcome = "saved");
        report.status("saving");
        try {
          const answer = id === null ? await calls.create(fields) : await calls.save(id, { ...fields, version }, keepalive);
          if (id === null) {
            id = answer.draft_id;
            report.created(id);
          }
          version = answer.version;
          saved = text;
          report.status("saved");
        } catch (error) {
          const conflict = conflictOf(error);
          if (conflict !== null) {
            paused = true;
            outcome = "changed";
            report.status("idle");
            report.conflict(conflict);
          } else if (error instanceof OpsApiError && error.status === 404) {
            paused = true;
            outcome = "gone";
            report.status("idle");
            report.gone();
          } else {
            outcome = "failed";
            report.status("failed");
          }
          return outcome;
        }
      }
      return outcome;
    })().finally(() => {
      running = null;
    });
    return running;
  };

  return {
    /** The form changed. */
    edit(next: Draft) {
      latest = next;
      if (paused) return;
      window.clearTimeout(timer);
      if (JSON.stringify(draftFieldsOf(next)) === saved) return;
      if (id === null) void run();
      else timer = window.setTimeout(() => void run(), SAVE_AFTER_MS);
    },
    /** Save now what is not saved yet; resolves, once nothing is in flight, with how the saving ended. */
    flush: (keepalive = false): Promise<SaveOutcome> =>
      paused ? (running ?? Promise.resolve(outcome)) : run(keepalive),
    /** The draft is gone: the form becomes a new draft, created at once as a new email's first change is. */
    saveAsNew() {
      id = null;
      version = 0;
      saved = "";
      outcome = "saved";
      paused = false;
      void run();
    },
    /** Saving goes on, from `nextVersion` when given; `holds` is the text the server now has, when the form took it. */
    resume(nextVersion?: number, holds?: Draft) {
      if (nextVersion !== undefined) version = nextVersion;
      if (holds !== undefined) {
        saved = JSON.stringify(draftFieldsOf(holds));
        latest = holds;
      }
      paused = false;
      void run();
    },
    /** No more saves (sent, deleted, or a choice to wait for); resolves once a save in flight has ended. */
    async stop(): Promise<void> {
      paused = true;
      window.clearTimeout(timer);
      await running;
    },
    id: () => id,
    /** The version the page last saw, which a send and a delete carry. */
    version: () => version,
  };
}

/** The message fields as the routes take them: an empty optional field is null. */
function messageOf(draft: Draft) {
  const optional = (value: string) => (value.trim() === "" ? null : value.trim());
  return {
    subject: draft.subject,
    body: draft.body,
    button_label: optional(draft.button_label),
    button_url: optional(draft.button_url),
    image_url: optional(draft.image_url),
    image_alt: optional(draft.image_alt),
  };
}

/** The field a 422 `invalid_message` names in its details; any other answer sits under the test button. */
function fieldOf(details: unknown): FieldName {
  const field = (details as { field?: unknown } | null)?.field;
  return FIELDS.find((name) => name === field) ?? "form";
}

/** The server's own sentence for an answer with one of `statuses`, or null for any other failure. */
function serverSentence(error: unknown, statuses: number[]): string | null {
  return error instanceof OpsApiError && statuses.includes(error.status) && error.message !== "" ? sentence(error.message) : null;
}

/** A one-line text field bound to one draft field, with its error line. */
function DraftInput({
  field,
  draft,
  update,
  id,
  label,
  help,
  error,
  ...attributes
}: {
  field: "subject" | "image_alt" | "button_label" | "button_url";
  draft: Draft;
  update: (change: Partial<Draft>) => void;
  id: string;
  label: string;
  help?: string;
  error: string | null;
} & Omit<InputHTMLAttributes<HTMLInputElement>, "id" | "value" | "onChange">) {
  return (
    <Field id={id} label={label} help={help} error={error}>
      {(describedBy) => (
        <input
          id={id}
          {...attributes}
          value={draft[field]}
          aria-invalid={error !== null}
          aria-describedby={describedBy}
          onChange={(event) => update({ [field]: event.target.value })}
          className={INPUT_CLASS}
        />
      )}
    </Field>
  );
}

/** The picture at most 1200 pixels wide, PNG kept as PNG and JPEG as JPEG. */
async function shrink(file: File): Promise<Blob> {
  const bitmap = await createImageBitmap(file);
  if (bitmap.width <= 1200) {
    bitmap.close();
    return file;
  }
  const canvas = document.createElement("canvas");
  canvas.width = 1200;
  canvas.height = Math.round((bitmap.height * 1200) / bitmap.width);
  canvas.getContext("2d")?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  return new Promise((resolve, reject) =>
    canvas.toBlob((blob) => (blob === null ? reject(new Error("no picture")) : resolve(blob)), file.type, 0.9),
  );
}

/** The server's limit for a picture, after the resize. */
const PICTURE_MAX_BYTES = 1024 * 1024;
const PICTURE_TOO_LARGE = "The picture must be under 1 MB.";

const KINDS: ReadonlyArray<{ kind: AnnouncementKind; label: string; sentence: string }> = [
  {
    kind: "product_update",
    label: "Product update",
    sentence:
      "New features and news. The email has an unsubscribe link. People who unsubscribed or have not signed in yet do not get it.",
  },
  {
    kind: "service_notice",
    label: "Service notice",
    sentence: "Things people must know to use their account: downtime, security, changes to terms. No unsubscribe link.",
  },
];

type MarkKind = "bold" | "italic" | "link";

/**
 * What a formatting button does to the message: the range to replace, the
 * text that replaces it, and the selection afterwards. Bold and Italic wrap
 * the selection in `**` or `*` (an empty pair with the caret inside when
 * nothing is selected) and unwrap a selection that already has the mark,
 * inside or just around it. Link writes `[selection](https://)` with the
 * caret after `https://`, or inside the brackets when nothing is selected.
 */
function markEdit(value: string, start: number, end: number, kind: MarkKind) {
  const chosen = value.slice(start, end);
  if (kind === "link") {
    const insert = `[${chosen}](https://)`;
    const caret = chosen === "" ? start + 1 : start + insert.length - 1;
    return { from: start, to: end, insert, select: [caret, caret] as const };
  }
  const mark = kind === "bold" ? "**" : "*";
  const n = mark.length;
  // Italic's single star must not be one half of a bold pair.
  const boldAround = value.slice(Math.max(0, start - 2), start) === "**" && value.slice(end, end + 2) === "**";
  const boldInside = chosen.length >= 4 && chosen.startsWith("**") && chosen.endsWith("**");
  if (start >= n && value.slice(start - n, start) === mark && value.slice(end, end + n) === mark && (kind === "bold" || !boldAround)) {
    return { from: start - n, to: end + n, insert: chosen, select: [start - n, end - n] as const };
  }
  if (chosen.length >= 2 * n && chosen.startsWith(mark) && chosen.endsWith(mark) && (kind === "bold" || !boldInside)) {
    const inner = chosen.slice(n, -n);
    return { from: start, to: end, insert: inner, select: [start, start + inner.length] as const };
  }
  return { from: start, to: end, insert: mark + chosen + mark, select: [start + n, end + n] as const };
}

/**
 * Makes a formatting change in the textarea through the browser's own editing
 * (`insertText`), so Undo takes it back and the field's change handler runs as
 * for typing. Where that is missing, it sets the text and sends the same
 * input event (no Undo then).
 */
function applyMark(area: HTMLTextAreaElement, kind: MarkKind) {
  const edit = markEdit(area.value, area.selectionStart, area.selectionEnd, kind);
  area.focus();
  area.setSelectionRange(edit.from, edit.to);
  let done = false;
  try {
    done = document.execCommand(edit.insert === "" ? "delete" : "insertText", false, edit.insert);
  } catch {
    done = false;
  }
  if (!done) {
    area.setRangeText(edit.insert, edit.from, edit.to);
    area.dispatchEvent(new Event("input", { bubbles: true }));
  }
  area.setSelectionRange(edit.select[0], edit.select[1]);
}

const MARK_BUTTONS: ReadonlyArray<{ kind: MarkKind; label: string; Icon: typeof BoldIcon }> = [
  { kind: "bold", label: "Bold", Icon: BoldIcon },
  { kind: "italic", label: "Italic", Icon: ItalicIcon },
  { kind: "link", label: "Link", Icon: LinkIcon },
];

const ADD_LABEL = "Add a cohort, an organisation or a person";
/** Tailwind's `lg`, where the form and the preview sit side by side. */
const TWO_COLUMNS = "(min-width: 64rem)";
const SECTION_CLASS = "flex flex-col gap-5 border border-line-2 bg-paper p-6 shadow-paper max-md:p-4";

/**
 * A new email (`/announcements/new`) or a saved draft
 * (`/announcements/drafts/:draftId`). The page keeps what it opened: when a new
 * email's first save moves the address to its draft, the form stays as it is.
 */
export function ComposeAnnouncementView() {
  const { draftId } = useParams();
  const [openedId] = useState(draftId ?? null);
  return openedId === null ? <ComposeForm opened={null} /> : <OpenDraft id={openedId} />;
}

/** A saved draft: read once, then the form holds the text. */
function OpenDraft({ id }: { id: string }) {
  const draft = useAnnouncementDraft(id);
  if (draft.isPending) return <Loading />;
  if (draft.isError) {
    const back = <PageBackLink to="/announcements">Emails</PageBackLink>;
    return (
      <>
        <FormHeader back={back} title="Email" />
        {draft.error instanceof OpsApiError && draft.error.status === 404 ? (
          <p role="status" className="mt-6 text-body font-semibold text-navy">
            This draft no longer exists. It was sent or deleted.
          </p>
        ) : (
          <div className="mt-6">
            <FailedLine message="Could not load the email." onRetry={() => void draft.refetch()} />
          </div>
        )}
      </>
    );
  }
  return <ComposeForm opened={draft.data} />;
}

function ComposeForm({ opened }: { opened: AnnouncementDraft | null }) {
  const navigate = useNavigate();
  const location = useLocation();
  const cohorts = useCohorts();
  const organisations = useOrganisations();
  const people = usePeople();
  // The sender comes with the announcements list; without sender settings it is unknown.
  const fromAddress = useAnnouncements().data?.from_address ?? "Policy Atlas <updates@…>";
  const previewCall = useRecipientPreview();
  const sendTest = useSendTest();
  const upload = useUploadImage();
  const send = useSendAnnouncement();
  const testHelpId = useId();
  const fileRef = useRef<HTMLInputElement>(null);
  const bodyRef = useRef<HTMLTextAreaElement>(null);

  const [draft, setDraft] = useState<Draft>(() => (opened === null ? EMPTY : draftOf(opened)));
  const update = (change: Partial<Draft>) => setDraft((current) => ({ ...current, ...change }));

  // The draft on the server, saved as the operator edits (see createSaver).
  const calls = useDraftCalls();
  const [saveStatus, setSaveStatus] = useState<SaveStatus>("idle");
  const [conflict, setConflict] = useState<DraftConflict | null>(null);
  const [draftId, setDraftId] = useState(opened?.draft_id ?? null);
  // Why "This draft is gone" shows: the send found it gone, or a save did.
  const [gone, setGone] = useState<"send" | "save" | null>(null);
  const [saver] = useState(() =>
    createSaver(calls, opened, {
      status: setSaveStatus,
      conflict: setConflict,
      gone: () => setGone("save"),
      created: setDraftId,
    }),
  );
  const saveAsNew = () => {
    setGone(null);
    saver.saveAsNew();
  };
  // The control that opened the dialog showing now, where focus goes back when it closes.
  const opener = useRef<HTMLElement | null>(null);
  const returnFocus = () => opener.current;
  useEffect(() => saver.edit(draft), [saver, draft]);
  // A new email's first save gives the page its draft's address, in place (the same form stays mounted).
  const draftPath = draftId === null ? null : `/announcements/drafts/${draftId}`;
  useEffect(() => {
    if (draftPath !== null && location.pathname !== draftPath) navigate(draftPath, { replace: true });
  }, [draftPath, location.pathname, navigate]);
  // Leaving the page saves what is not saved yet; hiding it (a closed tab) tries to.
  useEffect(() => {
    const onHide = () => {
      if (document.visibilityState === "hidden") void saver.flush(true);
    };
    const onPageHide = () => void saver.flush(true);
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("pagehide", onPageHide);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      window.removeEventListener("pagehide", onPageHide);
      void saver.flush();
    };
  }, [saver]);
  const [conflictError, setConflictError] = useState(false);
  const loadSaved = async () => {
    const id = saver.id();
    if (id === null || conflict === null) return;
    try {
      const fresh = await calls.read(id);
      const text = draftOf(fresh);
      saver.resume(fresh.version, text);
      setDraft(text);
      setPictureSrc(null);
      setConflict(null);
      setConflictError(false);
    } catch {
      setConflictError(true);
    }
  };
  const keepEditing = () => {
    if (conflict === null) return;
    // The operator chose to overwrite: the next save carries the server's version.
    saver.resume(conflict.version);
    setConflict(null);
    setConflictError(false);
  };
  const [deleting, setDeleting] = useState(false);
  const [deletePending, setDeletePending] = useState(false);
  const [deleteFailed, setDeleteFailed] = useState(false);
  const deleteDraft = async () => {
    const id = saver.id();
    if (id === null) return;
    setDeletePending(true);
    setDeleteFailed(false);
    await saver.stop();
    try {
      await calls.remove(id, saver.version());
    } catch (error) {
      const changed = conflictOf(error);
      if (changed !== null) {
        // Someone saved after this page last did: the saver stays stopped until the operator chooses.
        setDeletePending(false);
        setDeleting(false);
        setConflict(changed);
        return;
      }
      if (!(error instanceof OpsApiError && error.status === 404)) {
        setDeletePending(false);
        setDeleteFailed(true);
        saver.resume();
        return;
      }
    }
    navigate("/announcements");
  };
  const [settling, setSettling] = useState(false);
  // The preview at the email's own width, with the form cards hidden (kept mounted).
  // `moving` is true while the columns ease (the form clips only then and while shut).
  const [expanded, setExpanded] = useState(false);
  const [moving, setMoving] = useState(false);
  // "Expand preview" shows only at two columns; a window narrowed below that collapses the preview.
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return undefined;
    const twoColumns = window.matchMedia(TWO_COLUMNS);
    const onChange = () => {
      if (!twoColumns.matches) setExpanded(false);
    };
    twoColumns.addEventListener("change", onChange);
    return () => twoColumns.removeEventListener("change", onChange);
  }, []);
  const asideRef = useRef<HTMLElement>(null);
  const holdAt = useRef(0);
  const toggleExpanded = () => {
    // A reversal mid-move keeps holding the preview where the move started.
    if (!moving) holdAt.current = asideRef.current?.getBoundingClientRect().top ?? 0;
    setExpanded((open) => !open);
    setMoving(canAnimate(asideRef.current));
  };
  useLayoutEffect(() => {
    if (!moving) return undefined;
    // The form's height changes above or beside the preview: each frame, scroll so the
    // preview stays where the eye is (the page's own limits move it, smoothly, if they must).
    const aside = asideRef.current;
    let frame = 0;
    const hold = () => {
      if (aside !== null) window.scrollBy(0, aside.getBoundingClientRect().top - holdAt.current);
      frame = window.requestAnimationFrame(hold);
    };
    hold();
    const id = window.setTimeout(() => setMoving(false), ARRIVE_MS);
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(id);
    };
  }, [moving, expanded]);

  // The server's answer for the kind and audience it was asked about.
  const [preview, setPreview] = useState<{ key: string; answer: RecipientPreview } | null>(null);
  // The kind and audience whose answer failed, until it is asked again.
  const [failedKey, setFailedKey] = useState<string | null>(null);
  const [previewRun, setPreviewRun] = useState(0);
  const latest = useRef(0);
  const audience = audienceOf(draft);
  const audienceKey = JSON.stringify([draft.kind, audience]);
  const noAudience = !draft.everyone && draft.chosen.length === 0;
  const askPreview = previewCall.mutateAsync;
  useEffect(() => {
    // Asked again 400 ms after the last change; an older answer is dropped.
    const mine = ++latest.current;
    if (noAudience) return;
    const [kind, asked] = JSON.parse(audienceKey) as [AnnouncementKind, Audience];
    const timer = window.setTimeout(() => {
      askPreview({ kind, audience: asked })
        .then((answer) => {
          if (mine !== latest.current) return;
          setFailedKey(null);
          setPreview({ key: audienceKey, answer });
        })
        .catch(() => {
          if (mine === latest.current) setFailedKey(audienceKey);
        });
    }, 400);
    return () => window.clearTimeout(timer);
  }, [askPreview, audienceKey, noAudience, previewRun]);
  const previewFailed = !noAudience && failedKey === audienceKey;
  const answer = !noAudience && preview !== null ? preview.answer : null;
  const fresh = answer !== null && preview?.key === audienceKey;

  // The test of the current text: the fields and the kind when the last test succeeded.
  const message = messageOf(draft);
  const textKey = JSON.stringify([draft.kind, message]);
  const [tested, setTested] = useState<{ key: string; at: Date } | null>(null);
  const testedNow = tested !== null && tested.key === textKey;
  const [fieldError, setFieldError] = useState<{ field: FieldName; text: string } | null>(null);
  const [testFailed, setTestFailed] = useState<string | null>(null);
  const errorFor = (field: FieldName) => (fieldError?.field === field ? fieldError.text : null);
  // The picture's description sits under its own field while a picture is in;
  // its address, or a description with no picture, sits under the picture.
  const altError = draft.image_url === "" ? null : errorFor("image_alt");
  const pictureLineError = errorFor("image_url") ?? (draft.image_url === "" ? errorFor("image_alt") : null);

  const runTest = () => {
    setFieldError(null);
    setTestFailed(null);
    const key = textKey;
    sendTest.mutate(
      { ...message, kind: draft.kind },
      {
        onSuccess: () => setTested({ key, at: new Date() }),
        onError: (error) => {
          const fieldText = serverSentence(error, [422]);
          if (fieldText !== null) setFieldError({ field: fieldOf((error as OpsApiError).details), text: fieldText });
          else setTestFailed(serverSentence(error, [409]) ?? "The test email was not sent.");
        },
      },
    );
  };

  // The picture: the browser's own copy for the preview, the stored address for the email.
  const [pictureSrc, setPictureSrc] = useState<string | null>(null);
  const [pictureError, setPictureError] = useState<string | null>(null);
  useEffect(() => () => {
    if (pictureSrc !== null) URL.revokeObjectURL(pictureSrc);
  }, [pictureSrc]);
  const choosePicture = async (file: File | undefined) => {
    if (file === undefined) return;
    setPictureError(null);
    if (file.type !== "image/png" && file.type !== "image/jpeg") {
      setPictureError("Choose a PNG or JPEG picture.");
      return;
    }
    try {
      const blob = await shrink(file);
      // Over the limit even after the resize: the server would refuse it, so it is not sent.
      if (blob.size > PICTURE_MAX_BYTES) {
        setPictureError(PICTURE_TOO_LARGE);
        return;
      }
      const { url } = await upload.mutateAsync({ content_type: file.type, data_base64: await base64Of(blob) });
      setPictureSrc(URL.createObjectURL(blob));
      update({ image_url: url });
    } catch (error) {
      // A 413 is the server's request limit, met before its own 1 MB check.
      const tooLarge = error instanceof OpsApiError && error.status === 413;
      setPictureError(tooLarge ? PICTURE_TOO_LARGE : (serverSentence(error, [422]) ?? "Could not add the picture. Try again."));
    }
  };
  const removePicture = () => {
    setPictureSrc(null);
    update({ image_url: "", image_alt: "" });
  };

  const [confirming, setConfirming] = useState(false);
  const [listOpen, setListOpen] = useState(false);

  // The audience search over the lists the ops pages already read.
  // A chosen item shows its name; the search also matches a person's email.
  const { names, searchable } = useMemo(() => {
    const groups = [
      ...(cohorts.data ?? []).map((cohort) => [`cohort:${cohort.cohort_id}`, `Cohort: ${cohort.name}`] as const),
      ...(organisations.data ?? []).map((org) => [`org:${org.org_id}`, `Organisation: ${org.name}`] as const),
    ];
    const persons = people.data ?? [];
    return {
      names: new Map<string, string>([
        ...groups,
        ...persons.map((person) => [`user:${person.user_id}`, `Person: ${person.display_name}`] as const),
      ]),
      searchable: new Map<string, string>([
        ...groups,
        ...persons.map(
          (person) => [`user:${person.user_id}`, `Person: ${person.display_name}${person.email ? `, ${person.email}` : ""}`] as const,
        ),
      ]),
    };
  }, [cohorts.data, organisations.data, people.data]);
  const options = useMemo(() => {
    const chosen = new Set(draft.chosen);
    return [...searchable].filter(([key]) => !chosen.has(key)).map(([value, label]) => ({ value, label }));
  }, [searchable, draft.chosen]);
  const chosenWords = useMemo(
    () => draft.chosen.map((key) => (names.get(key) ?? "").replace(/^[^:]+: /, "")),
    [names, draft.chosen],
  );

  // An answer exists only for a chosen audience, so `fresh` already means there is one.
  const canSend = testedNow && fresh && answer.will_get > 0;

  return (
    <>
      {/* A new email keeps its title when its first change gives it a draft's address: no jump while typing. */}
      <FormHeader back={<PageBackLink to="/announcements">Emails</PageBackLink>} title={opened === null ? "New email" : "Draft"} />
      {/* The save line and Delete draft keep their room, so the form never moves when they appear. */}
      <div className="mt-1 flex min-h-8 flex-wrap items-center justify-between gap-x-4 text-meta">
        <p aria-live="polite" className="flex flex-wrap items-baseline gap-x-3 text-grey">
          {saveStatus === "saving" && "Saving…"}
          {saveStatus === "saved" && "Saved"}
          {saveStatus === "failed" && (
            <>
              <span className="text-red">Could not save the draft.</span>
              <button type="button" onClick={() => void saver.flush()} className={cn(QUIET_CONTROL_CLASS, "text-meta")}>
                Try again
              </button>
            </>
          )}
        </p>
        {draftId !== null && (
          <button
            type="button"
            onClick={(event) => {
              opener.current = event.currentTarget;
              setDeleting(true);
            }}
            className={cn(QUIET_CONTROL_CLASS, "text-meta")}
          >
            Delete draft
          </button>
        )}
      </div>
      {/* Expand and collapse ease the grid's columns and gaps in one move, and the form's
          height as Collapse eases a block's. The form keeps its resting width (`cqw`, the
          grid's width), so its text does not reflow while its column closes. */}
      <div
        className={cn(
          "@container mt-4 grid items-start [overflow-anchor:none]",
          "transition-[grid-template-columns,column-gap,row-gap] duration-300 ease-[var(--ease-out-strong)] motion-reduce:transition-none",
          expanded
            ? "gap-0 lg:grid-cols-[minmax(0,0fr)_minmax(0,48rem)]"
            : "gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,26rem)]",
        )}
      >
        <div
          inert={expanded}
          aria-hidden={expanded || undefined}
          className={cn(
            "grid min-w-0",
            "transition-[grid-template-rows,opacity] duration-300 ease-[var(--ease-out-strong)] motion-reduce:transition-none",
            expanded ? "grid-rows-[0fr] opacity-0" : "grid-rows-[1fr]",
          )}
        >
          <div className={cn("relative min-h-0", (expanded || moving) && "overflow-hidden")}>
            <div className="flex w-[100cqw] flex-col gap-6 lg:w-[calc(100cqw-26rem-1.5rem)]">
              <section aria-labelledby="ann-kind" className={SECTION_CLASS}>
                <h2 id="ann-kind" className={PANE_LABEL_CLASS}>
                  1 · Kind
                </h2>
                <div role="radiogroup" aria-labelledby="ann-kind" className="flex flex-col gap-1">
                  {KINDS.map((choice) => (
                    <ChoiceRow
                      key={choice.kind}
                      label={choice.label}
                      sentences={[choice.sentence]}
                      selected={draft.kind === choice.kind}
                      onChoose={() => update({ kind: choice.kind })}
                    />
                  ))}
                </div>
              </section>

              <section aria-labelledby="ann-who" className={SECTION_CLASS}>
                <h2 id="ann-who" className={PANE_LABEL_CLASS}>
                  2 · Who gets it
                </h2>
                <div role="radiogroup" aria-labelledby="ann-who" className="flex flex-col gap-1">
                  <ChoiceRow
                    label="Everyone with an account"
                    sentences={[]}
                    selected={draft.everyone}
                    onChoose={() => update({ everyone: true })}
                  />
                  <ChoiceRow
                    label="Chosen cohorts, organisations and people"
                    sentences={[]}
                    selected={!draft.everyone}
                    onChoose={() => update({ everyone: false })}
                  />
                </div>
                {!draft.everyone && (
                  <div className="flex flex-col gap-3">
                    {draft.chosen.length > 0 && (
                      <ul aria-label="Chosen" className="flex flex-wrap gap-2">
                        {draft.chosen.map((key, index) => (
                          <li key={key} className="max-w-full">
                            <FilterChip
                              applied
                              staticWords
                              onClear={() => update({ chosen: draft.chosen.filter((other) => other !== key) })}
                              clearLabel={`Remove ${chosenWords[index]}`}
                            >
                              {names.get(key) ?? ""}
                            </FilterChip>
                          </li>
                        ))}
                      </ul>
                    )}
                    <div className="max-w-md">
                      <SearchSelect
                        label={ADD_LABEL}
                        options={options}
                        value=""
                        onChange={(key) => update({ chosen: [...draft.chosen, key] })}
                        placeholder={ADD_LABEL}
                        filterLabel={ADD_LABEL}
                        empty="No cohort, organisation or person matches."
                      />
                    </div>
                  </div>
                )}
                {previewFailed ? (
                  <FailedLine message="Could not work out who gets this email." onRetry={() => setPreviewRun((n) => n + 1)} />
                ) : (
                  answer !== null && (
                    <div aria-live="polite" className="border-t border-line pt-4">
                      <p className="text-body text-navy">
                        <b className="font-bold tabular-nums">{formatCount(answer.will_get)}</b> people get this email
                      </p>
                      <p className="mt-1 text-body text-grey">
                        {`${formatCount(answer.chosen)} chosen.`}
                        {leftOutTotal(answer) > 0 && ` ${formatCount(leftOutTotal(answer))} left out: ${leftOutReasons(answer)}.`}{" "}
                        A person in two groups gets one email.{" "}
                        <button
                          type="button"
                          onClick={(event) => {
                            opener.current = event.currentTarget;
                            setListOpen(true);
                          }}
                          className={cn(QUIET_CONTROL_CLASS, "text-body")}
                        >
                          See the list
                        </button>
                      </p>
                    </div>
                  )
                )}
              </section>

              <section aria-labelledby="ann-message" className={SECTION_CLASS}>
                <h2 id="ann-message" className={PANE_LABEL_CLASS}>
                  3 · Message
                </h2>
                <DraftInput
                  field="subject"
                  draft={draft}
                  update={update}
                  id="ann-subject"
                  label="Subject"
                  error={errorFor("subject")}
                  maxLength={150}
                  autoComplete="off"
                />
                <Field
                  id="ann-body"
                  label="Message"
                  help="Use the buttons for bold, italic and links. Start a line with “- ” for a list."
                  error={errorFor("body")}
                >
                  {(describedBy) => (
                    <>
                      {/* The buttons keep the textarea's focus and selection: pressing one does not take focus. */}
                      <div className="flex items-center gap-1">
                        {MARK_BUTTONS.map((button) => (
                          <button
                            key={button.kind}
                            type="button"
                            aria-label={button.label}
                            title={button.label}
                            aria-controls="ann-body"
                            onMouseDown={(event) => event.preventDefault()}
                            onClick={() => {
                              if (bodyRef.current !== null) applyMark(bodyRef.current, button.kind);
                            }}
                            className={cn(iconButtonClass("chrome"), "border border-line-2")}
                          >
                            <button.Icon />
                          </button>
                        ))}
                      </div>
                      <textarea
                        ref={bodyRef}
                        id="ann-body"
                        rows={9}
                        maxLength={10000}
                        value={draft.body}
                        aria-invalid={errorFor("body") !== null}
                        aria-describedby={describedBy}
                        onChange={(event) => update({ body: event.target.value })}
                        onKeyDown={(event) => {
                          const key = event.key.toLowerCase();
                          if (!(event.metaKey || event.ctrlKey) || event.altKey || (key !== "b" && key !== "i")) return;
                          event.preventDefault();
                          applyMark(event.currentTarget, key === "b" ? "bold" : "italic");
                        }}
                        className={cn(INPUT_CLASS, "h-auto resize-y py-2 leading-[1.55]")}
                      />
                    </>
                  )}
                </Field>
                <div className="flex flex-col gap-1.5">
                  <p id="ann-picture" className="text-body font-semibold text-navy">
                    Picture (optional)
                  </p>
                  <input
                    ref={fileRef}
                    type="file"
                    accept="image/png,image/jpeg"
                    aria-labelledby="ann-picture"
                    className="sr-only"
                    tabIndex={-1}
                    onChange={(event) => {
                      void choosePicture(event.target.files?.[0]);
                      event.target.value = "";
                    }}
                  />
                  {draft.image_url === "" ? (
                    <div>
                      <Button variant="outline" disabled={upload.isPending} onClick={() => fileRef.current?.click()}>
                        Add a picture
                      </Button>
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-start gap-4">
                      {pictureSrc !== null && (
                        <img src={pictureSrc} alt="" className="h-20 w-32 shrink-0 border border-line-2 object-cover" />
                      )}
                      <div className="min-w-0 flex-[1_1_16rem]">
                        <DraftInput
                          field="image_alt"
                          draft={draft}
                          update={update}
                          id="ann-picture-alt"
                          label="Describe the picture"
                          help="People see these words when their mail program hides pictures."
                          error={altError}
                          required
                          maxLength={200}
                          autoComplete="off"
                        />
                        <button type="button" onClick={removePicture} className={cn(QUIET_CONTROL_CLASS, "mt-2 text-body")}>
                          Remove
                        </button>
                      </div>
                    </div>
                  )}
                  {pictureError !== null && (
                    <p role="alert" className="text-body text-red">
                      {pictureError}
                    </p>
                  )}
                  {pictureLineError !== null && <p className="text-body text-red">{pictureLineError}</p>}                </div>
                <div className="grid gap-5 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
                  <DraftInput
                    field="button_label"
                    draft={draft}
                    update={update}
                    id="ann-button-label"
                    label="Button text (optional)"
                    error={errorFor("button_label")}
                    maxLength={40}
                    autoComplete="off"
                  />
                  <DraftInput
                    field="button_url"
                    draft={draft}
                    update={update}
                    id="ann-button-url"
                    label="Button link"
                    error={errorFor("button_url")}
                    type="url"
                    autoComplete="off"
                    spellCheck={false}
                  />
                </div>
              </section>
            </div>
          </div>
        </div>

        <aside ref={asideRef} className="flex min-w-0 flex-col gap-6 lg:sticky lg:top-6">
          <section id="ann-preview-pane" aria-labelledby="ann-preview" className={SECTION_CLASS}>
            <div className="flex items-start justify-between gap-4">
              <div className="flex min-w-0 flex-col gap-1">
                <h2 id="ann-preview" className={PANE_LABEL_CLASS}>
                  Preview
                </h2>
                <p className="text-meta text-grey">From: {fromAddress}</p>
              </div>
              {/* One column has nothing to widen into, so the toggle shows only at two. */}
              <button
                type="button"
                aria-expanded={expanded}
                aria-controls="ann-preview-pane"
                onClick={toggleExpanded}
                className={cn(QUIET_CONTROL_CLASS, "shrink-0 text-meta max-lg:hidden")}
              >
                {expanded ? "Collapse preview" : "Expand preview"}
              </button>
            </div>
            <EmailPreview
              kind={draft.kind}
              subject={draft.subject}
              body={draft.body}
              buttonLabel={message.button_label}
              picture={draft.image_url === "" ? null : { src: pictureSrc, alt: draft.image_alt }}
            />
            <div className="flex flex-col gap-2">
              <div className="flex flex-wrap items-center gap-3">
                <Button variant="outline" disabled={sendTest.isPending} onClick={runTest}>
                  Send a test to me
                </Button>
                {testedNow && (
                  <span role="status" className="text-meta text-green-deep">
                    <Marked colour="green">{`Test sent to you at ${formatDate(tested.at, "time")}`}</Marked>
                  </span>
                )}
              </div>
              {!testedNow && (
                <p id={testHelpId} className="text-meta text-grey">
                  You must send yourself a test before you can send the email.
                </p>
              )}
            </div>
            {errorFor("form") !== null && (
              <p role="alert" className="text-body text-red">
                {errorFor("form")}
              </p>
            )}
          </section>
          <div className="flex flex-col items-end gap-2">
            <Button
              size="entry"
              disabled={!canSend}
              aria-describedby={!testedNow ? testHelpId : undefined}
              onClick={(event) => {
                opener.current = event.currentTarget;
                setConfirming(true);
              }}
            >
              Check and send
            </Button>
          </div>
        </aside>
      </div>

      {listOpen && answer !== null && (
        <Dialog
          open
          onOpenChange={setListOpen}
          returnFocus={returnFocus}
          title={`${plural(answer.will_get, "person", "people")} get this email`}
          footer={
            <Button variant="ghost" onClick={() => setListOpen(false)}>
              Close
            </Button>
          }
        >
          <RecipientList recipients={answer.recipients} />
        </Dialog>
      )}

      {testFailed !== null && (
        <FailedDialog
          message={testFailed}
          description="Nothing was sent. Check the message and try again."
          onRetry={runTest}
          onClose={() => setTestFailed(null)}
        />
      )}

      {confirming && answer !== null && (
        <ConfirmDialog
          answer={answer}
          subject={draft.subject}
          kind={draft.kind}
          who={draft.everyone ? "Everyone with an account" : chosenWords.join(", ")}
          pending={send.isPending || settling}
          error={send.error}
          returnFocus={returnFocus}
          onClose={() => {
            send.reset();
            setConfirming(false);
          }}
          onSend={async (fingerprint) => {
            // The draft goes with the send, so its latest text is saved first. A save that
            // found a newer version, found the draft gone or failed sends nothing: the confirm
            // closes and that save's own dialog or line shows.
            setSettling(true);
            const saved = await saver.flush();
            setSettling(false);
            if (saved !== "saved") {
              setConfirming(false);
              return;
            }
            const id = saver.id();
            send.mutate(
              {
                ...message,
                kind: draft.kind,
                audience,
                fingerprint,
                ...(id !== null && { draft_id: id, draft_version: saver.version() }),
              },
              {
                onSuccess: ({ announcement_id }) => {
                  void saver.stop();
                  navigate(`/announcements/${announcement_id}`);
                },
                onError: (error) => {
                  const changed = conflictOf(error);
                  if (error instanceof OpsApiError && error.code === "recipients_changed") {
                    setPreview({ key: audienceKey, answer: error.details as RecipientPreview });
                  } else if (changed !== null) {
                    // Someone saved after this page last did; the saver waits for the operator's choice.
                    void saver.stop();
                    send.reset();
                    setConfirming(false);
                    setConflict(changed);
                  } else if (error instanceof OpsApiError && error.code === "draft_gone") {
                    void saver.stop();
                    send.reset();
                    setConfirming(false);
                    setGone("send");
                  }
                },
              },
            );
          }}
        />
      )}

      {conflict !== null && (
        <Dialog
          open
          onOpenChange={(open) => !open && keepEditing()}
          title="This draft changed"
          description={`${conflict.name ?? "Someone else"} saved this draft at ${formatDate(conflict.at, "time")}. Your latest changes are not saved.`}
          footer={
            <>
              <Button variant="ghost" onClick={keepEditing}>
                Keep editing
              </Button>
              <Button onClick={() => void loadSaved()}>Load the saved version</Button>
            </>
          }
        >
          {conflictError && (
            <p role="alert" className="text-body text-red">
              Could not finish the action.
            </p>
          )}
        </Dialog>
      )}

      {deleting && (
        <Dialog
          open
          onOpenChange={(open) => !open && !deletePending && setDeleting(false)}
          returnFocus={returnFocus}
          title="Delete this draft?"
          description="Other operators will no longer see it."
          footer={
            <>
              <Button variant="ghost" disabled={deletePending} onClick={() => setDeleting(false)}>
                Cancel
              </Button>
              <Button className={DANGER_CLASS} disabled={deletePending} onClick={() => void deleteDraft()}>
                Delete draft
              </Button>
            </>
          }
        >
          {deleteFailed && (
            <p role="alert" className="text-body text-red">
              Could not finish the action.
            </p>
          )}
        </Dialog>
      )}

      {gone === "send" && (
        <Dialog
          open
          onOpenChange={(open) => !open && navigate("/announcements")}
          title="This draft is gone"
          description="It was already sent or deleted. Nothing was sent now."
          footer={<Button onClick={() => navigate("/announcements")}>Back to Emails</Button>}
        />
      )}

      {/* Escape keeps it open: leaving would drop the unsaved text, so it takes a button. */}
      {gone === "save" && (
        <Dialog
          open
          onOpenChange={() => undefined}
          title="This draft is gone"
          description="Someone sent or deleted it. Your latest changes are not saved."
          footer={
            <>
              <Button variant="ghost" onClick={() => navigate("/announcements")}>
                Back to Emails
              </Button>
              <Button onClick={saveAsNew}>Save as a new draft</Button>
            </>
          }
        />
      )}
    </>
  );
}

/** "See the list": each person the server named, 50 at a time. */
function RecipientList({ recipients }: { recipients: RecipientPreview["recipients"] }) {
  const { setList, ...more } = useShowMore(recipients, "");
  return (
    <>
      <ul ref={setList} className="border-y border-line">
        {more.shown.map((person) => (
          <li key={person.user_id} className="flex flex-wrap gap-x-3 border-t border-line py-2 text-meta first:border-t-0">
            <span className="font-semibold text-navy">{person.name}</span>
            {person.email !== null && <span className="text-grey">{person.email}</span>}
            {person.reason !== null && (
              <span className="text-grey">{`Left out: ${LEFT_OUT_WORDS[person.reason] ?? person.reason}`}</span>
            )}
          </li>
        ))}
      </ul>
      <ShowMoreFoot more={more} />
    </>
  );
}

/**
 * The confirm dialog: what goes to whom, the warning, and the number typed
 * back. When the server finds the list changed, it shows the new numbers and
 * asks for the new number.
 */
function ConfirmDialog({
  answer,
  subject,
  kind,
  who,
  pending,
  error,
  returnFocus,
  onClose,
  onSend,
}: {
  answer: RecipientPreview;
  subject: string;
  kind: AnnouncementKind;
  who: string;
  pending: boolean;
  error: Error | null;
  returnFocus: () => HTMLElement | null;
  onClose: () => void;
  onSend: (fingerprint: string) => void;
}) {
  const [typed, setTyped] = useState("");
  const [shownFingerprint, setShownFingerprint] = useState(answer.fingerprint);
  const changed = error instanceof OpsApiError && error.code === "recipients_changed";
  // The list changed: the number typed for the old list no longer counts.
  if (answer.fingerprint !== shownFingerprint) {
    setShownFingerprint(answer.fingerprint);
    setTyped("");
  }
  const n = answer.will_get;
  const matches = typed.replace(/[\s,]/g, "") === String(n);
  const left = leftOutTotal(answer);
  const failure = error === null || changed ? null : (serverSentence(error, [422, 409]) ?? "The email was not sent. Try again.");

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      returnFocus={returnFocus}
      title={`Send this email to ${plural(n, "person", "people")}?`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Go back
          </Button>
          <Button disabled={!matches || pending} onClick={() => onSend(answer.fingerprint)}>
            {`Send to ${plural(n, "person", "people")}`}
          </Button>
        </>
      }
    >
      {changed && (
        <p role="alert" className="mb-4 border border-yellow-tint-edge bg-yellow-tint px-3.5 py-3 text-body text-yellow-deep">
          {`The list changed: it is now ${plural(n, "person", "people")}. Check it and confirm again.`}
        </p>
      )}
      <dl className="flex flex-col gap-3.5">
        {[
          ["Subject", subject],
          ["Kind", KIND_WORDS[kind]],
          ["Who gets it", who],
          ["Left out", left === 0 ? "No one" : `${plural(left, "person", "people")}: ${leftOutReasons(answer)}.`],
        ].map(([term, value]) => (
          <div key={term}>
            <dt className="text-caption font-bold uppercase tracking-label text-grey">{term}</dt>
            <dd className="text-body text-ink [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-5 border border-yellow-tint-edge bg-yellow-tint px-3.5 py-3 text-body text-yellow-deep">
        You cannot take an email back after you send it.
      </p>
      <div className="mt-5 max-w-40">
        <Field id="ann-confirm" label={`Type ${formatCount(n)} to confirm`}>
          <input
            id="ann-confirm"
            inputMode="numeric"
            autoComplete="off"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            className={cn(INPUT_CLASS, "tabular-nums")}
          />
        </Field>
      </div>
      {failure !== null && (
        <p role="alert" className="mt-3 text-body text-red">
          {failure}
        </p>
      )}
    </Dialog>
  );
}
