import { useState } from "react";
import { blobUrl } from "../lib/blobUrl";
import { Link, useNavigate, useSearchParams } from "react-router";

import { useApiClient, useMe, useProjects, useTasks } from "../api/queries";
import { useCreateTask } from "../api/mutations";
import {
  type CapabilityRow,
  type LabsCapabilityKey,
  type SelectableCapabilityKey,
  STATUS_MEANING,
  capabilityRows,
  isLabsKind,
  isSelectableCapability,
} from "../lib/capabilities";
import { actionFailedNotice } from "../lib/errors";
import { useDocumentTitle } from "../lib/title";
import { COPY, PROJECT, TASK } from "../lib/vocabulary";
import { Button, buttonVariants } from "../ui/brand/Button";
import { Card } from "../ui/brand/Card";
import { Chip } from "../ui/brand/Chip";
import { CloseButton } from "../ui/brand/CloseButton";
import { PaperclipIcon } from "../ui/brand/icons";
import { MultiSelect } from "../ui/brand/MultiSelect";
import { Select } from "../ui/brand/Select";
import { cn } from "../ui/brand/cn";
import { LINK_CLASS } from "../ui/brand/inlineActions";
import { hasResult } from "../ui/brand/taskStatus";
import { CAPTION_LABEL_CLASS } from "../ui/brand/label";
import { Tooltip, TooltipProvider } from "../ui/radix/Tooltip";
import { useMakeProject } from "./projectActions";
import { ProjectPicker } from "./ProjectPicker";
import { useHomeChats, useSendHomeChat } from "./labs/agent/homeChats";
import { labsStartOp } from "./labs/labsApi";
import { AttachFileButton } from "./toc/uploads";
import { SendButton, type TocUploadHandOff } from "./workspace/TaskAgentPane";

/** Step one: pick a kind of work. A row that is off reads "Coming soon". */
function CapabilityList({
  rows,
  onPick,
}: {
  rows: readonly CapabilityRow[];
  onPick: (key: SelectableCapabilityKey) => void;
}) {
  const row = (capability: CapabilityRow) => (
    <button
      type="button"
      onClick={() => onPick(capability.key as SelectableCapabilityKey)}
      className="flex w-full cursor-pointer items-center justify-between gap-4 border-b border-line px-0.5 py-3.5 text-left text-lead font-normal leading-[25px] text-navy max-md:text-body max-md:leading-snug hover:text-blue"
    >
      <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {capability.name}
        {capability.status !== undefined && <Chip tone="soft">{capability.status}</Chip>}
      </span>
      <span className="flex shrink-0 items-center gap-4">
        {capability.labs === true && <span className={CAPTION_LABEL_CLASS}>Labs</span>}
        <span aria-hidden="true" className="text-blue">
          →
        </span>
      </span>
    </button>
  );
  return (
    <TooltipProvider delayDuration={500}>
    <ul role="list" className="flex flex-col">
      {rows.map((capability) =>
        capability.available ? (
          <li key={capability.key}>
            {capability.status === undefined ? (
              row(capability)
            ) : (
              // The row is the button, so the tooltip is on the whole row: a
              // keyboard reader gets the words when focus reaches it.
              <Tooltip content={STATUS_MEANING[capability.status]} side="bottom" align="start">
                {row(capability)}
              </Tooltip>
            )}
          </li>
        ) : (
          <li key={capability.key}>
            {/* Not a button and not focusable: a control whose only possible
                outcome is failure should not be reachable at all. */}
            <div
              aria-disabled="true"
              className="flex items-center justify-between gap-4 border-b border-line px-0.5 py-3.5 select-none"
            >
              <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-lead font-normal leading-[25px] text-grey max-md:text-body max-md:leading-snug">
                {capability.name}
                {capability.status !== undefined && (
                  <Tooltip content={STATUS_MEANING[capability.status]} side="bottom" align="start">
                    <span>
                      <Chip tone="soft">{capability.status}</Chip>
                    </span>
                  </Tooltip>
                )}
              </span>
              <span className={cn(CAPTION_LABEL_CLASS, "shrink-0")}>
                {COPY.comingSoon}
              </span>
            </div>
          </li>
        ),
      )}
    </ul>
    </TooltipProvider>
  );
}

/** The help line under "Evidence search to start from". */
export const START_FROM_HELP =
  "Optional. Start from a completed evidence search in the same project to draw from its sources and report.";

/** The label and one plain sentence over each optional field (a label
 *  alone, such as "Starts from", is unclear). */
const FIELD_LABEL_CLASS = "block text-body font-semibold text-navy";
const FIELD_HELP_CLASS = "mt-1 max-w-prose text-body font-normal text-grey";

/** A finished task another can start from: one the reader owns whose latest
 *  walk finished. An Evidence search for scoping (the chosen project's only),
 *  critical review and stakeholder mapping; a theory of change for value for
 *  money. */
type LinkableSearch = { task_id: string; name: string; project_ids: string[] };

function linkableSearches(
  rows: ReadonlyArray<{
    task_id: string;
    name: string;
    capability?: string | null;
    is_owner?: boolean;
    project_ids?: string[] | null;
    latest_run?: { status: string } | null;
  }>,
  capability = "evidence_search",
): LinkableSearch[] {
  return rows
    .filter(
      (task) =>
        task.capability === capability &&
        task.is_owner !== false &&
        hasResult(task.latest_run?.status),
    )
    .map((task) => ({ task_id: task.task_id, name: task.name, project_ids: task.project_ids ?? [] }));
}

/** Per-capability copy for step two. The form SHAPE is the same for both
 *  — question, project and (scoping only) the search to start
 *  from, no depth
 *  or job control — so only the words
 *  differ. Options scoping's submit reads "Prepare plan":
 *  the task's own plan is what the next screen opens on. */
const FORM_COPY: Record<
  SelectableCapabilityKey,
  { heading: string; blurb: string; placeholder: string; submitLabel: string }
> = {
  evidence_search: {
    heading: "What do you need evidence on?",
    blurb:
      "Ask a policy question. Policy Atlas will clarify what you need, draft a search plan for your review, then find the evidence.",
    placeholder: "e.g. What works to reduce childhood obesity in the UK?",
    submitLabel: "Start",
  },
  options_scoping: {
    heading: "What are you trying to change?",
    blurb:
      "Describe the change you want. Policy Atlas will clarify what you need, draft a plan for your review, then set out what happens if nothing changes.",
    placeholder: "e.g. How can we reduce the number of young people not in education, employment or training?",
    submitLabel: "Prepare plan",
  },
  theory_of_change: {
    heading: "What change do you want to explain?",
    blurb:
      "Describe the change you want or the intervention you have in mind. Policy Atlas will draft a theory of change and check each step against evidence.\nIf you have an already existing theory of change, upload it as an image or PDF and Policy Atlas will check it against evidence.",
    placeholder:
      "Describe the change you want, the intervention you have in mind, or paste a theory of change you already have.",
    submitLabel: "Start",
  },
  critical_review: {
    heading: "What text should be checked?",
    blurb:
      "Paste a briefing, report or speech. Policy Atlas finds the claims in it and checks each one against evidence, quoting the sources.",
    placeholder: "Paste the text here.",
    submitLabel: "Check claims",
  },
  stakeholder_mapping: {
    heading: "Whose expertise do you need?",
    blurb:
      "Policy Atlas finds the experts behind the sources of a finished evidence search, including people who are often overlooked.",
    placeholder: "e.g. Researchers and practitioners on early language development",
    submitLabel: "Find experts",
  },
  value_for_money: {
    heading: "Which intervention should be costed?",
    blurb:
      "Policy Atlas drafts a value-for-money model from a finished theory of change. Each number is marked as sourced from a study or assumed, and you can change it.",
    placeholder: "e.g. Oral language programme in reception classes",
    submitLabel: "Draft model",
  },
};

/** What a Labs kind starts from: the kind of finished task, the field's
 *  label and help, and whether a pick is needed to start. */
const LABS_FROM: Record<
  LabsCapabilityKey,
  { source: string; label: string; help?: string; required: boolean; empty: string }
> = {
  critical_review: {
    source: "evidence_search",
    label: "Evidence search to check against",
    help: "Optional. Check the claims against the sources of one of your finished evidence searches first. Without one, Policy Atlas searches OpenAlex.",
    required: false,
    empty: "No finished evidence searches",
  },
  stakeholder_mapping: {
    source: "evidence_search",
    label: "Evidence search to start from",
    required: true,
    empty: "No finished evidence searches",
  },
  value_for_money: {
    source: "theory_of_change",
    label: "Theory of change to start from",
    required: true,
    empty: "No finished theories of change",
  },
};

/** Upload your own theory of change: a paperclip, then the picked file with a way to remove it. */
function AttachTheory({ file, onFile }: { file: File | null; onFile: (file: File | null) => void }) {
  const url = file !== null && file.type !== "application/pdf" ? blobUrl(file) : null;
  if (file !== null) {
    return (
      <div className="flex min-w-0 shrink-0 items-center gap-2 border border-line bg-paper py-1 pr-1 pl-3">
        {url !== null ? <img src={url} alt="" className="h-10 w-14 object-contain" /> : <PaperclipIcon className="shrink-0 text-grey" />}
        <span className="max-w-[14rem] truncate text-meta font-semibold text-navy">{file.name}</span>
        <CloseButton aria-label={`Remove ${file.name}`} onClick={() => onFile(null)} />
      </div>
    );
  }
  return (
    <AttachFileButton
      onFile={onFile}
      className={cn(buttonVariants({ variant: "outline" }), "shrink-0 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-blue")}
      iconClassName="shrink-0"
    >
      Upload your theory
    </AttachFileButton>
  );
}

/** Step two: the question, and as little else as possible beside it. */
function QuestionForm({ capability }: { capability: SelectableCapabilityKey }) {
  const [searchParams] = useSearchParams();
  const presetProject = searchParams.get("project") ?? "";
  // `?question=` and `?from=` fill the form in (the Policy Agent's suggestions link here).
  const [question, setQuestion] = useState(searchParams.get("question") ?? "");
  const [projectId, setProjectId] = useState(presetProject);
  // Options scoping: the Evidence searches it starts from, none by
  // default (several again, `from_task_ids` is a list). A Labs kind: one.
  const presetFrom = searchParams.get("from");
  const [fromTaskIds, setFromTaskIds] = useState<string[]>(presetFrom ? [presetFrom] : []);
  const labsKind = isLabsKind(capability) ? capability : null;
  const labsFrom = labsKind === null ? null : LABS_FROM[labsKind];
  // The projects the task menu's "Add to project" offers (one cached query).
  // Every task this caller can read is a valid target: assignment resolves
  // under the colleague-mutation grade.
  const projects = useProjects();
  const assignableProjects = projects.data?.data ?? [];
  // The searches a scoping task can start from: the reader's own finished
  // Evidence searches. Owned is
  // read off the rows (`is_owner`), so a caller without an organisation
  // sends no `scope` (organisations stay invisible to such a caller).
  const tasks = useTasks(
    { status: "active", page_size: 200 },
    { enabled: capability === "options_scoping" || labsKind !== null },
  );
  // A Labs kind starts from any of the reader's own finished tasks of its
  // source kind, whatever their project.
  const labsSources = labsFrom === null ? [] : linkableSearches(tasks.data?.data ?? [], labsFrom.source);
  const chosenFrom = labsSources.find((source) => fromTaskIds.includes(source.task_id));
  // While a new project is being named (`ProjectPicker`'s field is open),
  // the typed name; null otherwise.
  const [namingProject, setNamingProject] = useState<string | null>(null);
  // Only the chosen project's searches. Picking one never
  // changes the Project field; changing the project clears picks it does
  // not hold.
  // The field waits for a project: with none chosen, or a
  // new one not yet created, it is disabled ("Choose a project first").
  const searchesWait = projectId === "" || namingProject !== null;
  const searches = searchesWait
    ? []
    : linkableSearches(tasks.data?.data ?? []).filter((search) => search.project_ids.includes(projectId));
  const chooseProject = (next: string) => {
    setProjectId(next);
    if (labsKind !== null) return;
    setFromTaskIds((ids) =>
      ids.filter((id) => {
        const search = linkableSearches(tasks.data?.data ?? []).find((candidate) => candidate.task_id === id);
        return next !== "" && search !== undefined && search.project_ids.includes(next);
      }),
    );
  };
  const create = useCreateTask();
  // A name typed but not created when the task starts is made on the way.
  const makeProject = useMakeProject();
  const [projectFailed, setProjectFailed] = useState(false);
  const navigate = useNavigate();
  // A theory of change can start from the user's own diagram.
  const [file, setFile] = useState<File | null>(null);
  // A Labs task's work starts once it exists; the page waits for that call.
  const client = useApiClient();
  const [starting, setStarting] = useState(false);
  const pending = create.isPending || makeProject.isPending || starting;
  const asked = question.trim().length > 0;
  const ready =
    labsKind === "value_for_money"
      ? chosenFrom !== undefined
      : labsKind === "stakeholder_mapping"
        ? asked && chosenFrom !== undefined
        : asked || file !== null;
  const canSend = ready && !pending;
  const copy = FORM_COPY[capability];

  // Create the task and open it. `draw` goes straight to the empty canvas: the user
  // draws the theory without the Task Agent. An upload opens with its file.
  const createTask = (taskProjectId: string | null, draw: boolean) => {
    const upload = draw ? null : file;
    // A value-for-money task asked nothing is named after its theory.
    const taskQuestion = question.trim() !== "" ? question : labsKind !== null ? (chosenFrom?.name ?? "") : null;
    create.mutate(
      {
        question: taskQuestion ?? (upload !== null ? `My own theory of change (${upload.name})` : "My own theory of change"),
        projectId: taskProjectId,
        capability,
        fromTaskIds: labsKind !== null ? (chosenFrom === undefined ? [] : [chosenFrom.task_id]) : fromTaskIds,
      },
      {
        // A drawn theory opens on the empty canvas; an upload opens with its
        // file. Otherwise the Agent tab streams the opening turn:
        // the words the person typed travel with the navigation, with
        // the turn id minted here so a repeated mount can never post it twice.
        onSuccess: (task) => {
          // A Labs task: start its work, then open its Result. A start that
          // fails still opens it; the Result can start the work again.
          if (labsKind !== null) {
            const op = labsStartOp(labsKind, question.trim());
            setStarting(true);
            void client
              .POST("/api/v1/tasks/{task_id}/labs/operations/{name}", {
                params: { path: { task_id: task.task_id, name: op.name } },
                body: op.args,
              })
              .catch(() => undefined)
              .finally(() => void navigate(`/tasks/${task.task_id}/result`));
            return;
          }
          if (draw) void navigate(`/tasks/${task.task_id}/result`);
          else if (upload !== null)
            void navigate(`/tasks/${task.task_id}`, {
              state: { tocFile: upload, note: question.trim() } satisfies TocUploadHandOff,
            });
          else
            void navigate(`/tasks/${task.task_id}`, {
              state: { openingTurn: { message: question.trim(), clientTurnId: crypto.randomUUID() } },
            });
        },
      },
    );
  };

  const submit = (draw = false) => {
    if (draw ? pending : !canSend) return;
    // A name typed in the picker but not created yet is made first, then
    // the task in it; a blank one reads as None.
    const name = namingProject?.trim() ?? "";
    if (namingProject !== null && name !== "") {
      setProjectFailed(false);
      makeProject.make(name, {
        onSuccess: ({ projectId }) => createTask(projectId, draw),
        onError: () => setProjectFailed(true),
      });
      return;
    }
    createTask(namingProject !== null || projectId === "" ? null : projectId, draw);
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {/* No capability line above the heading: the heading names the kind of
          work, and the title starts at the page's 44 px
          top padding, where the lists' titles start. */}
      <h1 className="text-display font-extrabold tracking-[-0.5px] text-navy text-pretty max-md:text-title">
        {copy.heading}
      </h1>
      <p className="whitespace-pre-line mt-3 max-w-prose text-lead font-normal leading-[25px] text-grey text-pretty max-md:text-body max-md:leading-snug">
        {copy.blurb}
      </p>

      {/* The question step, then the two optional fields, then the primary
          alone on its own row at the right, nothing below it. */}
      <div className="mt-6 border border-navy bg-paper px-[18px] py-3.5 focus-within:outline-2 focus-within:outline-blue">
        <label className="sr-only" htmlFor="new-task-question">
          Your question
        </label>
        <textarea
          id="new-task-question"
          autoFocus
          rows={3}
          placeholder={copy.placeholder}
          value={question}
          onChange={(event) => {
            setQuestion(event.target.value);
            // Grow with the text, up to half the screen; then it scrolls.
            event.target.style.height = "auto";
            event.target.style.height = `${event.target.scrollHeight}px`;
          }}
          onKeyDown={(event) => {
            // A pasted text keeps its paragraphs: Enter is a new line there.
            if (event.key === "Enter" && !event.shiftKey && capability !== "critical_review") {
              event.preventDefault();
              submit();
            }
          }}
          className={cn(
            "block max-h-[50vh] w-full resize-none overflow-y-auto border-0 bg-transparent p-0 text-lead leading-[25px] text-ink focus-visible:outline-none",
            capability === "critical_review" ? "min-h-[16rem]" : "min-h-[5.5rem]",
          )}
        />
        {/* A theory of change can start from the user's own diagram, or from an empty canvas. */}
        {capability === "theory_of_change" && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
            <AttachTheory file={file} onFile={setFile} />
            {/* Hidden while a file is attached: drawing your own would drop the file. */}
            {file === null && (
              <button
                type="button"
                onClick={() => submit(true)}
                disabled={pending}
                className={cn(LINK_CLASS, "shrink-0 text-meta leading-5")}
              >
                Start drafting yourself →
              </button>
            )}
          </div>
        )}
      </div>
      {capability !== "critical_review" && (
        <p className="mt-2 text-meta font-normal leading-5 text-grey">
          Enter to send · Shift+Enter for a new line
        </p>
      )}

      {/* Two plain optional fields, each a label, one line of help and its
          control, 24 px apart. The create call
          carries both: the project membership and the links land with the
          task. */}
      <div className="mt-8 max-w-md">
        <label className={FIELD_LABEL_CLASS} htmlFor="new-task-project">
          {PROJECT.one}
        </label>
        <p className={FIELD_HELP_CLASS}>Add this {TASK.lower} to a {PROJECT.lower}.</p>
        {/* None, the reader's projects, then New project… (the shared
            picker: the task menu and the Share page use the same one). */}
        <div className="mt-2">
          <ProjectPicker
            id="new-task-project"
            label={PROJECT.one}
            value={projectId}
            projects={assignableProjects}
            noneLabel="None"
            onChange={chooseProject}
            onNaming={(name) => {
              // Naming a new project clears the scoping picks: it holds none.
              if (name !== null && labsKind === null) setFromTaskIds([]);
              setNamingProject(name);
            }}
          />
        </div>
      </div>

      {capability === "options_scoping" && (
        <div className="mt-6 max-w-md">
          <label className={FIELD_LABEL_CLASS} htmlFor="new-task-from">
            Evidence search to start from
          </label>
          <p className={FIELD_HELP_CLASS}>
            {START_FROM_HELP}
          </p>
          {/* The searchable multi-select: the reader's own
              finished searches in the chosen project; disabled until there
              is one. */}
          <MultiSelect
            id="new-task-from"
            label="Evidence search to start from"
            options={searches.map((search) => ({ value: search.task_id, label: search.name }))}
            values={searchesWait ? [] : fromTaskIds}
            onChange={setFromTaskIds}
            disabled={searchesWait}
            placeholder={searchesWait ? `Choose a ${PROJECT.lower} first` : "None"}
            filterLabel="Find a search"
            empty="No finished evidence searches"
            className="mt-2"
          />
        </div>
      )}

      {labsFrom !== null && (
        <div className="mt-6 max-w-md">
          <label className={FIELD_LABEL_CLASS} htmlFor="new-task-from">
            {labsFrom.label}
          </label>
          {labsFrom.help !== undefined && <p className={FIELD_HELP_CLASS}>{labsFrom.help}</p>}
          <Select
            id="new-task-from"
            label={labsFrom.label}
            value={chosenFrom?.task_id ?? ""}
            options={[
              ...(labsFrom.required ? [] : [{ value: "", label: "None" }]),
              ...labsSources.map((source) => ({ value: source.task_id, label: source.name })),
            ]}
            onChange={(value) => setFromTaskIds(value === "" ? [] : [value])}
            disabled={labsSources.length === 0}
            placeholder={labsSources.length === 0 ? labsFrom.empty : labsFrom.required ? "Choose one" : "None"}
            className="mt-2 w-full"
          />
        </div>
      )}

      {(create.isError || projectFailed) && (
        <Card role="alert" className="mt-6 max-w-md p-4 text-body text-navy">
          {projectFailed
            ? `The ${PROJECT.lower} couldn't be created. Try again.`
            : actionFailedNotice(create.error, `The ${TASK.lower} couldn't be started. Try again.`)}
        </Card>
      )}

      <div className="mt-8 flex justify-end">
        <Button type="submit" size="entry" disabled={!canSend}>
          {pending ? "Starting…" : copy.submitLabel}
        </Button>
      </div>
    </form>
  );
}

/**
 * Labs: the Policy Agent's box at the top of New. The person says what they
 * want in their own words; sending starts a chat (no task) and opens it.
 * Their last five chats follow, newest first.
 */
function AgentChatBox() {
  const [text, setText] = useState("");
  const start = useSendHomeChat(null);
  const chats = useHomeChats();
  const navigate = useNavigate();
  const send = () => {
    if (text.trim() === "" || start.isPending) return;
    start.mutate(text.trim(), { onSuccess: (out) => void navigate(`/chats/${out.chat.id}`) });
  };
  const recent = (chats.data ?? []).slice(0, 5);
  return (
    <section aria-label="Policy Agent" className="mt-6">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
        className="flex items-end gap-3 border border-navy bg-paper py-3.5 pr-3.5 pl-[18px] focus-within:outline-2 focus-within:outline-blue"
      >
        <label className="sr-only" htmlFor="new-agent-message">
          Message the Policy Agent
        </label>
        <textarea
          id="new-agent-message"
          autoFocus
          rows={3}
          placeholder="Tell the Policy Agent what you want to do, in your own words."
          value={text}
          disabled={start.isPending}
          onChange={(event) => {
            setText(event.target.value);
            event.target.style.height = "auto";
            event.target.style.height = `${event.target.scrollHeight}px`;
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              send();
            }
          }}
          className="block max-h-[50vh] min-h-[5.5rem] flex-1 resize-none overflow-y-auto border-0 bg-transparent p-0 text-lead leading-[25px] text-ink focus-visible:outline-none disabled:text-grey max-md:text-body"
        />
        <SendButton disabled={start.isPending || text.trim() === ""} />
      </form>
      <p className="mt-2 text-meta font-normal leading-5 text-grey">Enter to send · Shift+Enter for a new line</p>
      {start.isError && (
        <Card role="alert" className="mt-4 max-w-md p-4 text-body text-navy">
          {start.error.message}
        </Card>
      )}
      {recent.length > 0 && (
        <div className="mt-6">
          <h2 className={CAPTION_LABEL_CLASS}>Recent chats</h2>
          <ul className="mt-1 flex flex-col">
            {recent.map((chat) => (
              <li key={chat.id} className="min-w-0">
                <Link to={`/chats/${chat.id}`} className={cn(LINK_CLASS, "block truncate py-1 text-meta max-md:py-2.5")}>
                  {chat.title ?? "Policy Agent chat"}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

/** New task: choose a kind of work, then ask the question. */
export function NewTaskView() {
  useDocumentTitle(COPY.newTask);
  const [searchParams, setSearchParams] = useSearchParams();
  // The chosen capability is URL-addressable, like every other view state.
  // A key that is not one of the selectable ones — an old bookmark, a typo —
  // falls back to the picker rather than rendering a form for work the
  // server would refuse to create. Until `/me` answers only Evidence search
  // counts, so a link to another kind shows the picker, then its form.
  const me = useMe().data;
  const labs = me?.labs === true;
  const rows = capabilityRows(me?.features, labs);
  const requested = searchParams.get("capability");
  // A form once shown stays while the URL names it, even if `/me` now says
  // the feature is off: a refused create keeps the question and its notice.
  const [opened, setOpened] = useState<SelectableCapabilityKey | null>(null);
  const picked = isSelectableCapability(requested, rows) ? requested : requested === opened ? opened : null;
  if (picked !== opened) setOpened(picked);

  return (
    <main className="mx-auto flex max-w-[1180px] justify-center px-6 pt-11 pb-9 max-md:px-4 max-md:py-6">
      <div className="w-full max-w-[50vw] min-w-0 max-md:max-w-full">
        {picked !== null ? (
          <QuestionForm capability={picked} />
        ) : (
          <>
            <h1 className="text-display font-extrabold tracking-[-0.5px] text-navy text-pretty max-md:text-title">
              {COPY.newTaskPrompt}
            </h1>
            {/* Labs: say it in words first, or pick a kind of work below. */}
            {labs ? (
              <>
                <AgentChatBox />
                <h2 className={cn(CAPTION_LABEL_CLASS, "mt-10 mb-1")}>Or choose one</h2>
              </>
            ) : (
              <div className="mt-10" />
            )}
            <CapabilityList
              rows={rows}
              onPick={(key) => {
                const next = new URLSearchParams(searchParams);
                next.set("capability", key);
                setSearchParams(next);
              }}
            />
          </>
        )}
      </div>
    </main>
  );
}
