import { useContext, useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";

import { useBaseline, useTask } from "../../api/queries";
import { useMeasureWrite, type MeasureWrite } from "../../api/mutations";
import { parsePartialDate } from "../../lib/dates";
import { actionFailedNotice } from "../../lib/errors";
import { scrub } from "../../lib/scrub";
import { Button } from "../../ui/brand/Button";
import { cn } from "../../ui/brand/cn";
import { DisclosureChevron, DisclosureWord, useExpandForPrint } from "../../ui/brand/Disclosure";
import { iconButtonClass, ICON_ROW, PencilIcon } from "../../ui/brand/icons";
import { QUIET_CONTROL_CLASS } from "../../ui/brand/inlineActions";
import { CAPTION_LABEL_CLASS } from "../../ui/brand/label";
import {
  ADD_MEASURE,
  CHANGES_ARE_USED,
  changeCount,
  EDIT_MEASURE,
  MEASURE_STATES,
  MEASURES_IN_FORCE,
  measureCount,
  REMOVE_MEASURE,
  type MeasureState,
} from "../../ui/brand/measures";
import { SOURCE_TITLE_LINK_CLASS } from "../../ui/brand/reference";
import { Select } from "../../ui/brand/Select";
import { Collapse } from "../../ui/motion/Collapse";
import { Tooltip } from "../../ui/radix/Tooltip";
import { SubheadingLevelContext } from "../ArtefactOutline";
import { GroupCount, GroupName } from "../longlist/GroupHeading";
import { REASON_INPUT_CLASS } from "../longlist/optionActions";
import { usePublicView } from "../publicView";
import {
  changeGroups,
  correctionNote,
  dateCell,
  editableDate,
  eventsWithDate,
  hasCorrections,
  inForceGroups,
  isStruck,
  measureList,
  type DateCell,
  type Measure,
  type MeasureGroup,
  type MeasureList,
} from "./baselinePresentation";

const COLUMNS: Record<MeasureList, readonly [string, string, string]> = {
  in_force: ["Measure", "Applies in", "Since"],
  changing: ["Change", "Applies in", "When"],
};

/** What a field says when its date is not one the list can store. */
const DATE_FIELD_HINT = "A year, a month and year, or a full date.";

/** The id of a measure's pencil, so focus can return to it when its form
 *  shuts, wherever the row now sits. */
function editButtonId(measureId: string): string {
  return `edit-measure-${measureId}`;
}

/** A heading at a level the page sets (h3 to h5). */
function LevelHeading({ level, className, children }: { level: number; className?: string; children: ReactNode }) {
  if (level <= 3) return <h3 className={className}>{children}</h3>;
  if (level === 4) return <h4 className={className}>{children}</h4>;
  return <h5 className={className}>{children}</h5>;
}

/**
 * The baseline's stored measures in one of its two lists, in groups: under
 * "What is in place" the measures in force by the driver each acts on (under
 * the heading "Measures in force"), under "What is already changing" the
 * changes by where each stands. A group is one line when shut (its name and
 * count) and a table when open; a row opens to its responsible body and
 * sources. While the baseline check-in is open the owner corrects the list
 * here: the pencil opens a row for edit, "Add a measure" adds one; any other
 * time no edit control renders.
 *
 * Args:
 *   taskId: The scoping task.
 *   list: Which list: the measures in force or the changes under way.
 *   onOpenSource: Opens a source's dossier by its id.
 */
export function BaselineMeasures({
  taskId,
  list,
  onOpenSource,
}: {
  taskId: string;
  list: MeasureList;
  onOpenSource: (sourceId: string) => void;
}) {
  const baseline = useBaseline(taskId);
  const task = useTask(taskId);
  const publicView = usePublicView();
  const write = useMeasureWrite(taskId);
  // One row open for edit at a time ("new" for the add form).
  const [editing, setEditing] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // The form that just shut, so focus goes back to its pencil or to "Add a measure".
  const shut = useRef<string | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const level = useContext(SubheadingLevelContext);
  const data = baseline.data ?? null;
  useEffect(() => {
    const target = shut.current;
    // After a write, wait for the list read again, so the pencil found is one that stays.
    if (editing !== null || target === null || baseline.isFetching) return;
    shut.current = null;
    // A removed measure has no pencil, nor a row that moved into a shut group:
    // "Add a measure" keeps focus in the list, else the section's own heading.
    const heading = root.current?.closest("section")?.querySelector<HTMLElement>(":scope > :is(h2, h3) > button");
    (document.getElementById(editButtonId(target)) ?? addButton.current ?? heading)?.focus();
  }, [editing, baseline.isFetching, data]);
  if (data === null) return null;

  const editable = data.correctable && !publicView && task.data?.is_owner !== false;
  const groups = list === "in_force" ? inForceGroups(data) : changeGroups(data);
  const changed = hasCorrections(data.measures.filter((measure) => measureList(measure) === list));
  const close = () => {
    shut.current = editing;
    setEditing(null);
  };
  const run = (change: MeasureWrite) => {
    setNotice(null);
    write.mutate(change, {
      onSuccess: close,
      // A refusal says why in place; a 409 also takes the controls away, as
      // the read the write asks again says the list is read-only now.
      onError: (error) => setNotice(actionFailedNotice(error, "The measure couldn't be saved. Try again.")),
    });
  };

  if (groups.length === 0 && !editable) return null;
  return (
    <div ref={root} className="mt-2">
      {list === "in_force" && (
        <LevelHeading level={level} className="mb-1 text-lead font-bold text-navy max-md:text-body">
          {MEASURES_IN_FORCE}
        </LevelHeading>
      )}
      {groups.map((group) => (
        <GroupRows
          key={group.key}
          group={group}
          list={list}
          headingLevel={list === "in_force" ? level + 1 : level}
          editable={editable}
          editing={editing}
          pending={write.isPending}
          onEdit={(id) => {
            setNotice(null);
            if (id === null) close();
            else setEditing(id);
          }}
          onWrite={run}
          onOpenSource={onOpenSource}
        />
      ))}
      <div className="border-t border-line" />
      {editable && list === "in_force" && (
        <div className="print-hide mt-3">
          {editing === "new" ? (
            <MeasureForm
              measure={null}
              pending={write.isPending}
              onCancel={close}
              onSave={run}
            />
          ) : (
            <button ref={addButton} type="button" onClick={() => setEditing("new")} className={cn(QUIET_CONTROL_CLASS, "text-body")}>
              {ADD_MEASURE}
            </button>
          )}
        </div>
      )}
      {notice !== null && (
        <p role="alert" className="mt-3 text-body text-red">
          {notice}
        </p>
      )}
      {changed && <p className="mt-3 text-body text-grey">{CHANGES_ARE_USED}</p>}
    </div>
  );
}

/** One group: its line (name, count, Show or Hide), then its table. */
function GroupRows({
  group,
  list,
  headingLevel,
  editable,
  editing,
  pending,
  onEdit,
  onWrite,
  onOpenSource,
}: {
  group: MeasureGroup;
  list: MeasureList;
  headingLevel: number;
  editable: boolean;
  editing: string | null;
  pending: boolean;
  onEdit: (id: string | null) => void;
  onWrite: (change: MeasureWrite) => void;
  onOpenSource: (sourceId: string) => void;
}) {
  const [open, setOpen] = useState(group.defaultOpen);
  useExpandForPrint(setOpen);
  const [name, applies, date] = COLUMNS[list];
  return (
    <section className="border-t border-line">
      <LevelHeading level={headingLevel}>
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
          className="group flex min-h-11 w-full cursor-pointer items-baseline gap-4 py-2.5 text-left text-meta font-bold tracking-label"
        >
          <GroupName title={group.title} className="min-w-0 flex-1" />
          <GroupCount count={list === "in_force" ? measureCount(group.rows.length) : changeCount(group.rows.length)} className="shrink-0" />
          <DisclosureWord open={open} className="normal-case tracking-normal" />
        </button>
      </LevelHeading>
      <Collapse show={open} durationMs={200}>
        <table className="mb-3 w-full table-fixed border-collapse max-md:block">
          <thead className="max-md:hidden">
            <tr>
              <th scope="col" className={cn(CAPTION_LABEL_CLASS, "w-[40%] pb-2 pl-6 text-left align-bottom")}>
                {name}
              </th>
              <th scope="col" className={cn(CAPTION_LABEL_CLASS, "w-[22%] pb-2 pr-4 text-left align-bottom")}>
                {applies}
              </th>
              <th scope="col" className={cn(CAPTION_LABEL_CLASS, "pb-2 pr-4 text-left align-bottom")}>
                {date}
              </th>
              <td aria-hidden="true" className="w-40" />
            </tr>
          </thead>
          <tbody className="max-md:block">
            {group.rows.map((measure) =>
              editing === measure.measure_id ? (
                <tr key={measure.measure_id} className="border-t border-line max-md:block">
                  <td colSpan={4} className="py-3 max-md:block">
                    <MeasureForm measure={measure} pending={pending} onCancel={() => onEdit(null)} onSave={onWrite} />
                  </td>
                </tr>
              ) : (
                <MeasureRow
                  key={measure.measure_id}
                  measure={measure}
                  list={list}
                  editable={editable}
                  onEdit={() => onEdit(measure.measure_id)}
                  onOpenSource={onOpenSource}
                />
              ),
            )}
          </tbody>
        </table>
      </Collapse>
    </section>
  );
}

/** A value whose reason shows on hover and focus: its word over a dotted
 *  Grey underline, with the help cursor. */
function ValueWithReason({ text, reason, className }: { text: string; reason: string | null; className?: string }) {
  if (reason === null) return <span className={className}>{text}</span>;
  return (
    <Tooltip content={<span className="text-meta">{reason}</span>}>
      <span
        tabIndex={0}
        className={cn("cursor-help underline decoration-grey decoration-dotted underline-offset-[3px]", className)}
      >
        {text}
      </span>
    </Tooltip>
  );
}

/** One row: the name opens its details; the place and the date; at the right
 *  the reader's correction and the pencil. */
function MeasureRow({
  measure,
  list,
  editable,
  onEdit,
  onOpenSource,
}: {
  measure: Measure;
  list: MeasureList;
  editable: boolean;
  onEdit: () => void;
  onOpenSource: (sourceId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  useExpandForPrint(setOpen);
  const detailsId = useId();
  const struck = isStruck(measure);
  const cell: DateCell = dateCell(measure);
  const note = correctionNote(measure);
  const [, applies, date] = COLUMNS[list];
  const sources = measure.sources ?? [];
  const body = measure.responsible_body?.trim() ?? "";
  const does = list === "changing" ? (measure.what_it_does?.trim() ?? "") : "";
  return (
    <>
      <tr
        className={cn(
          "border-t border-line align-top max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:gap-x-3 max-md:py-3",
          struck && "text-grey",
        )}
      >
        <td className="py-3 pr-4 max-md:col-span-2 max-md:p-0">
          <button
            type="button"
            aria-expanded={open}
            aria-controls={detailsId}
            onClick={() => setOpen((value) => !value)}
            className="group flex w-full cursor-pointer items-start gap-2 text-left text-body font-semibold text-navy"
          >
            <DisclosureChevron open={open} className="mt-[7px]" />
            <span className={cn("min-w-0 [overflow-wrap:anywhere]", struck && "text-grey line-through decoration-grey")}>
              {scrub(measure.name)}
            </span>
          </button>
        </td>
        <td className="py-3 pr-4 text-meta max-md:col-start-1 max-md:py-0.5 max-md:pl-5">
          <span className="mr-2 text-grey md:hidden">{applies}</span>
          {scrub(measure.applies_in ?? "")}
        </td>
        <td className="py-3 pr-4 text-meta md:whitespace-nowrap max-md:col-start-1 max-md:py-0.5 max-md:pl-5">
          <span className="mr-2 text-grey md:hidden">{date}</span>
          <ValueWithReason text={cell.text} reason={cell.hint} className={cell.hint !== null ? "text-grey" : undefined} />
        </td>
        <td className="py-2 text-right md:whitespace-nowrap max-md:col-start-2 max-md:row-span-2 max-md:row-start-2 max-md:flex max-md:items-end max-md:justify-end max-md:gap-2 max-md:p-0">
          {note !== null && (
            <ValueWithReason text={note.label} reason={note.was} className="text-meta font-semibold text-navy" />
          )}
          {editable && !measure.removed && (
            <button
              id={editButtonId(measure.measure_id)}
              type="button"
              aria-label={EDIT_MEASURE}
              onClick={onEdit}
              className={cn(iconButtonClass("row"), "print-hide align-middle md:ml-2")}
            >
              <PencilIcon size={ICON_ROW} />
            </button>
          )}
        </td>
      </tr>
      {open && (
        <tr id={detailsId} className="max-md:block">
          <td colSpan={4} className="pb-4 pl-6 pr-4 max-md:block max-md:pl-5">
            {does !== "" && <p className="mb-2 max-w-prose-measure text-body text-ink">{scrub(does)}</p>}
            <dl className="grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-meta max-sm:grid-cols-1">
              {body !== "" && <Detail label="Responsible body">{scrub(body)}</Detail>}
              {sources.length > 0 && (
                <Detail label="Sources">
                  <ul className="space-y-1">
                    {sources.map((source) => (
                      <li key={source.source_id}>
                        <button
                          type="button"
                          onClick={() => onOpenSource(source.source_id)}
                          className={cn(SOURCE_TITLE_LINK_CLASS, "cursor-pointer text-left")}
                        >
                          {scrub(source.title)}
                        </button>
                      </li>
                    ))}
                  </ul>
                </Detail>
              )}
            </dl>
          </td>
        </tr>
      )}
    </>
  );
}

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-grey">{label}</dt>
      <dd className="min-w-0 text-ink [overflow-wrap:anywhere]">{children}</dd>
    </>
  );
}

/**
 * A measure open for edit (State, Since, Applies in), or a new one (with its
 * name first). Save sends only what the reader changed; "Remove this
 * measure" keeps the row, struck through.
 */
function MeasureForm({
  measure,
  pending,
  onCancel,
  onSave,
}: {
  measure: Measure | null;
  pending: boolean;
  onCancel: () => void;
  onSave: (change: MeasureWrite) => void;
}) {
  const ids = useId();
  const form = useRef<HTMLFormElement>(null);
  // Opening the form moves focus to its first field.
  useEffect(() => form.current?.querySelector<HTMLElement>("input, button")?.focus(), []);
  const startDate = measure === null ? "" : editableDate(measure);
  const [name, setName] = useState("");
  const [state, setState] = useState<MeasureState>(measure?.state ?? "in_force");
  const [since, setSince] = useState(startDate);
  const [applies, setApplies] = useState(measure?.applies_in ?? "");
  const parsed = since.trim() === "" ? null : parsePartialDate(since);
  const dateBad = since.trim() !== "" && parsed === null;
  const [, , dateLabel] = COLUMNS.in_force;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (dateBad || pending) return;
    if (measure === null) {
      if (name.trim() === "") return;
      onSave({
        kind: "add",
        body: {
          name: name.trim(),
          state,
          applies_in: applies.trim() === "" ? null : applies.trim(),
          events: eventsWithDate({ events: [] } as unknown as Measure, state, parsed),
        },
      });
      return;
    }
    const body: Extract<MeasureWrite, { kind: "change" }>["body"] = {};
    if (state !== measure.state) body.state = state;
    if (applies.trim() !== (measure.applies_in ?? "")) body.applies_in = applies.trim();
    if (since !== startDate) body.events = eventsWithDate(measure, state, parsed);
    if (Object.keys(body).length === 0) return onCancel();
    onSave({ kind: "change", measureId: measure.measure_id, body });
  };

  return (
    <form ref={form} onSubmit={submit} className="border-l-2 border-navy bg-paper-2 px-4 py-3">
      {measure !== null && <p className="mb-2 text-body font-semibold text-navy">{scrub(measure.name)}</p>}
      <div className="grid gap-3 md:grid-cols-3">
        {measure === null && (
          <label className="flex flex-col gap-1 md:col-span-3">
            <span className="text-meta font-semibold text-navy">{COLUMNS.in_force[0]}</span>
            <input value={name} onChange={(event) => setName(event.target.value)} className={cn(REASON_INPUT_CLASS, "h-10 w-full")} />
          </label>
        )}
        <div className="flex flex-col gap-1">
          <label htmlFor={`${ids}-state`} className="text-meta font-semibold text-navy">
            State
          </label>
          <Select id={`${ids}-state`} label="State" value={state} options={MEASURE_STATES} onChange={setState} className="w-full" />
        </div>
        <label className="flex flex-col gap-1">
          <span className="text-meta font-semibold text-navy">{dateLabel}</span>
          <input
            value={since}
            onChange={(event) => setSince(event.target.value)}
            aria-invalid={dateBad || undefined}
            aria-describedby={dateBad ? `${ids}-date` : undefined}
            className={cn(REASON_INPUT_CLASS, "h-10 w-full", dateBad && "border-red")}
          />
          {dateBad && (
            <span id={`${ids}-date`} className="text-meta text-red">
              {DATE_FIELD_HINT}
            </span>
          )}
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-meta font-semibold text-navy">Applies in</span>
          <input value={applies} onChange={(event) => setApplies(event.target.value)} className={cn(REASON_INPUT_CLASS, "h-10 w-full")} />
        </label>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-2">
        <Button type="submit" size="sm" disabled={pending || dateBad || (measure === null && name.trim() === "")}>
          Save
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        {measure !== null && (
          <button
            type="button"
            disabled={pending}
            onClick={() => onSave({ kind: "remove", measureId: measure.measure_id })}
            className={cn(QUIET_CONTROL_CLASS, "ml-auto text-meta")}
          >
            {REMOVE_MEASURE}
          </button>
        )}
      </div>
    </form>
  );
}
