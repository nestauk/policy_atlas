import { conflictSentences } from "../../lib/errors";
import type { ComponentProps } from "react";

import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { awaitJob, watchFrames } from "../../api/frameBus";
import type { components } from "../../api/gen/types";
import type { SseFrame } from "../../api/sseFrame";
import * as mutations from "../../api/mutations";
import * as queries from "../../api/queries";
import { createInitialRunStreamState } from "../../store";
import type { RunStreamState, StageEntry, TaskAgentThreadDecision, TaskAgentThreadRun, TaskAgentThreadTurn } from "../../store";
import { ToastProvider } from "../../ui/radix/Toast";
import { TooltipProvider } from "../../ui/radix/Tooltip";
import { Composer, TaskAgentPane, taskAgentComposerPlaceholder, threadInputs } from "./TaskAgentPane";
import { waitingLine, waitingReasonSentence } from "./runProgress";

type CheckInOut = components["schemas"]["CheckInOut"];

// Task 033 phase 10c (contract § 11 / rubric 37): the full-render read-only
// suite below mocks every query/mutation `TaskAgentPane` and its children
// (`PlanCard`, `CheckInCard`) resolve through — same shape as
// `PlanCard.test.tsx` / `PlanDocument.test.tsx`'s `usePlan` mock, extended
// to the rest of the task_agent surface.
vi.mock("../../api/queries", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/queries")>();
  return {
    ...actual,
    useTaskAgentTurns: vi.fn(),
    usePlan: vi.fn(),
    useRuns: vi.fn(),
    useDecisions: vi.fn(),
    useCheckIns: vi.fn(),
    useFunnel: vi.fn(),
    useTask: vi.fn(),
    useToc: vi.fn(() => ({ data: undefined })),
    useTocUploadFile: vi.fn(() => ({ data: undefined })),
    useTocUploads: vi.fn(() => ({ data: [] })),
    // A sense-check source has no stored passage: the sidebar shows its quote alone.
    useTocDocumentContext: vi.fn(() => ({ isPending: false, isError: true, data: undefined })),
  };
});
vi.mock("../../api/mutations", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/mutations")>();
  return {
    ...actual,
    useTaskAgentTurn: vi.fn(),
    useTocUpload: vi.fn(() => ({ mutate: vi.fn(), isPending: false, isError: false, error: null })),
    useTocUploading: vi.fn(() => null),
    useStartRun: vi.fn(),
    usePatchPlan: vi.fn(),
    useAnswerCheckIn: vi.fn(),
    useCancelRun: vi.fn(() => ({ mutate: vi.fn(), isPending: false, isError: false, error: null })),
  };
});

// The scoping start state reads runs, the task and the longlist; the pane's
// tests only need it to say "nothing to start".
vi.mock("./planStart", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./planStart")>()),
  useScopingPlanStart: vi.fn(() => ({ kind: "none", buildingLonglist: false })),
}));

function turn(index: number, createdAt: string): TaskAgentThreadTurn {
  return {
    turn_index: index,
    client_turn_id: `00000000-0000-0000-0000-00000000000${index}`,
    user_message: `Question ${index}`,
    reply: `Reply ${index}`,
    suggestions: [],
    part: null,
    status: "completed",
    created_at: createdAt,
    completed_at: createdAt,
  };
}

function run(id: string, startedAt: string, endedAt: string | null): TaskAgentThreadRun {
  return {
    capability_run_id: id,
    task_id: "p1",
    plan_id: `plan-${id}`,
    plan_version: 1,
    status: endedAt === null ? "running" : "succeeded",
    started_at: startedAt,
    ended_at: endedAt,
  };
}

function decision(sequence: number, occurredAt: string): TaskAgentThreadDecision {
  return { kind: "steering.decision", sequence, occurred_at: occurredAt, summary: `Decision ${sequence}` };
}

describe("threadInputs", () => {
  it("anchors each run after its preceding turn and owns mid-window decisions", () => {
    const turns = [
      turn(0, "2026-07-28T10:00:00Z"),
      turn(1, "2026-07-28T10:05:00Z"),
      turn(2, "2026-07-28T12:00:00Z"),
    ];
    const runs = [run("r1", "2026-07-28T10:30:00Z", "2026-07-28T11:30:00Z")];
    const decisions = [
      decision(7, "2026-07-28T10:45:00Z"),
      decision(9, "2026-07-28T13:00:00Z"), // outside every run window → dropped
    ];
    const { boundaries, runDecisions } = threadInputs(turns, runs, decisions);
    expect(boundaries).toEqual([{ run: runs[0], afterTurnIndex: 1 }]);
    expect(runDecisions).toEqual([{ decision: decisions[0], capabilityRunId: "r1" }]);
  });

  // Round 15: refreshing the shortlist note writes a History event with no
  // walk; it must not land in the thread by its time.
  it("places a run-less housekeeping event nowhere, whatever its time", () => {
    const runs = [run("shortlist", "2026-11-07T10:00:00Z", null)];
    const note = { ...decision(4, "2026-11-07T10:05:00Z"), kind: "shortlist.note_updated" };
    const proposed = { ...decision(5, "2026-11-07T10:06:00Z"), kind: "shortlist.proposed" };
    const own = { ...decision(6, "2026-11-07T10:07:00Z"), kind: "component.completed" };
    const { runDecisions } = threadInputs([], runs, [note, proposed, own]);
    expect(runDecisions).toEqual([{ decision: own, capabilityRunId: "shortlist" }]);
  });

  it("gives a run with no preceding turn a null boundary", () => {
    const runs = [run("r1", "2026-07-28T09:00:00Z", null)];
    const { boundaries } = threadInputs([turn(0, "2026-07-28T10:00:00Z")], runs, []);
    expect(boundaries[0].afterTurnIndex).toBeNull();
  });

  // Task 045 (S12): option searches are not shown in the parent's thread.
  it("gives a child walk no block, and the lines that name it go nowhere", () => {
    const parent = { ...run("longlist", "2026-09-22T10:00:00Z", "2026-09-22T10:30:00Z"), purpose: "longlist" };
    const child = {
      ...run("child", "2026-09-22T10:05:00Z", "2026-09-22T10:10:00Z"),
      purpose: "targeted",
      parent_capability_run_id: "longlist",
    };
    const decisions = [
      { ...decision(1, "2026-09-22T10:02:00Z"), kind: "component.completed" },
      { ...decision(2, "2026-09-22T10:06:00Z"), kind: "run.finished", detail: { capability_run_id: "child" } },
    ];
    const { boundaries, runDecisions } = threadInputs([], [child, parent], decisions);
    expect(boundaries.map((boundary) => boundary.run.capability_run_id)).toEqual(["longlist"]);
    expect(runDecisions).toEqual([{ decision: decisions[0], capabilityRunId: "longlist" }]);
  });

  // F11: an untagged line inside a child's window is the parent's.
  it("keeps the parent's untagged lines logged during a child window", () => {
    const parent = { ...run("longlist", "2026-09-22T10:00:00Z", "2026-09-22T10:30:00Z"), purpose: "longlist" };
    const child = {
      ...run("child", "2026-09-22T10:05:00Z", "2026-09-22T10:10:00Z"),
      purpose: "targeted",
      parent_capability_run_id: "longlist",
    };
    const during = { ...decision(3, "2026-09-22T10:07:00Z"), kind: "component.completed" };
    const { runDecisions } = threadInputs([], [child, parent], [during]);
    expect(runDecisions).toEqual([{ decision: during, capabilityRunId: "longlist" }]);
  });

  // A child's run-tagged line never lands in its parent's block, even though
  // it falls inside the parent's window; the parent's own tagged line does.
  it("never shows a child's run-tagged search in the parent block", () => {
    const parent = { ...run("longlist", "2026-09-22T10:00:00Z", "2026-09-22T10:30:00Z"), purpose: "longlist" };
    const child = {
      ...run("child", "2026-09-22T10:05:00Z", "2026-09-22T10:10:00Z"),
      purpose: "targeted",
      parent_capability_run_id: "longlist",
    };
    const childSearch = { ...decision(4, "2026-09-22T10:07:00Z"), kind: "search.executed", capability_run_id: "child" };
    const parentSearch = { ...decision(5, "2026-09-22T10:08:00Z"), kind: "search.executed", capability_run_id: "longlist" };
    const { runDecisions } = threadInputs([], [child, parent], [childSearch, parentSearch]);
    expect(runDecisions).toEqual([{ decision: parentSearch, capabilityRunId: "longlist" }]);
  });
});

describe("Composer", () => {
  function renderComposer(overrides: Partial<ComponentProps<typeof Composer>> = {}) {
    const onChange = vi.fn();
    const onSubmit = vi.fn();
    render(
      <Composer
        value=""
        onChange={onChange}
        onSubmit={onSubmit}
        placeholder="What do you need evidence on?"
        disabled={false}
        sendDisabled={false}
        {...overrides}
      />,
    );
    return { onChange, onSubmit };
  }

  it("offers an upload only when given onAttach, and hands it the chosen file", async () => {
    const user = userEvent.setup();
    renderComposer();
    expect(screen.queryByText("Upload your own theory of change")).toBeNull();
    cleanup();
    const onAttach = vi.fn();
    renderComposer({ onAttach });
    const file = new File([new Uint8Array([137, 80, 78, 71])], "theory.png", { type: "image/png" });
    await user.upload(screen.getByLabelText("Upload your own theory of change"), file);
    expect(onAttach).toHaveBeenCalledWith(file);
  });

  it("Enter sends: submits without inserting a newline", async () => {
    const user = userEvent.setup();
    const { onSubmit, onChange } = renderComposer({ value: "Map school-meal evidence." });

    await user.click(screen.getByLabelText("Message the Task Agent"));
    await user.keyboard("{Enter}");

    expect(onSubmit).toHaveBeenCalledOnce();
    expect(onChange).not.toHaveBeenCalled();
  });

  it("Shift+Enter breaks: inserts a newline instead of submitting", async () => {
    const user = userEvent.setup();
    const { onSubmit, onChange } = renderComposer({ value: "Map school-meal evidence." });

    await user.click(screen.getByLabelText("Message the Task Agent"));
    await user.keyboard("{Shift>}{Enter}{/Shift}");

    expect(onSubmit).not.toHaveBeenCalled();
    expect(onChange).toHaveBeenCalledWith("Map school-meal evidence.\n");
  });

  it("disabled-during-run: honest copy swaps in and both controls disable", () => {
    renderComposer({
      disabled: true,
      sendDisabled: true,
      placeholder: "Replanning unlocks when this run finishes.",
    });

    const textarea = screen.getByLabelText("Message the Task Agent");
    expect(textarea).toBeDisabled();
    expect(textarea).toHaveAttribute("placeholder", "Replanning unlocks when this run finishes.");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("shows the Enter/Shift+Enter hint line", () => {
    renderComposer();
    expect(screen.getByText("Enter to send · Shift+Enter for a new line")).toBeInTheDocument();
  });
});

describe("taskAgentComposerPlaceholder", () => {
  it("matches the run state", () => {
    expect(taskAgentComposerPlaceholder(undefined)).toBe(
      "Describe the policy question you need evidence for.",
    );
    expect(taskAgentComposerPlaceholder(undefined, true)).toBe(
      "Suggest changes here, or edit directly in the plan.",
    );
    expect(taskAgentComposerPlaceholder("succeeded", true, true, false, true)).toBe(
      "Ask about the longlist, or add, exclude or include an option.",
    );
    expect(taskAgentComposerPlaceholder("running", true, true, false, true)).toBe(
      "Replanning unlocks when this run finishes.",
    );
    expect(taskAgentComposerPlaceholder("running")).toBe(
      "Replanning unlocks when this run finishes.",
    );
    expect(taskAgentComposerPlaceholder("queued")).toBe(
      "Replanning unlocks when this run finishes.",
    );
    expect(taskAgentComposerPlaceholder("paused")).toBe(
      "Replanning unlocks when this run finishes.",
    );
    expect(taskAgentComposerPlaceholder("succeeded", true)).toBe(
      "Describe a change to the plan to run again.",
    );
    expect(taskAgentComposerPlaceholder(undefined, false, true, false, false, true)).toBe("Describe the change you want, or ask about your theory.");
    expect(taskAgentComposerPlaceholder("failed")).toBe(
      "Describe what to change, then start again.",
    );
  });

  it("invites a question about the baseline while a scoping walk waits at the gate (task 044)", () => {
    expect(taskAgentComposerPlaceholder("paused", true, true, true)).toBe("Question the baseline…");
    // The fence stays wherever the gate is not open.
    expect(taskAgentComposerPlaceholder("paused", true, true, false)).toBe(
      "Replanning unlocks when this run finishes.",
    );
    expect(taskAgentComposerPlaceholder("paused", true, false, true)).toBe(
      "Steering is limited to the task owner.",
    );
  });

  it("names the owner-only limit for a non-owner regardless of run state (task 033 phase 10c, rubric 37)", () => {
    expect(taskAgentComposerPlaceholder(undefined, false, false)).toBe(
      "Steering is limited to the task owner.",
    );
    expect(taskAgentComposerPlaceholder("running", false, false)).toBe(
      "Steering is limited to the task owner.",
    );
    expect(taskAgentComposerPlaceholder("failed", true, false)).toBe(
      "Steering is limited to the task owner.",
    );
  });
});

describe("TaskAgentPane — non-owner read-only (task 033 phase 10c, contract § 11 / rubric 37)", () => {
  const TASK_ID = "11111111-1111-1111-1111-111111111111";

  function readyTurn(): TaskAgentThreadTurn {
    return {
      turn_index: 0,
      client_turn_id: "00000000-0000-0000-0000-000000000000",
      user_message: "How effective are school meals at raising uptake?",
      reply: "Here's a first pass.",
      suggestions: [],
      part: null,
      status: "completed",
      created_at: "2026-07-28T10:00:00Z",
      completed_at: "2026-07-28T10:00:05Z",
    };
  }

  function checkIn(): CheckInOut {
    return {
      boundary: "after_component",
      check_in_id: "22222222-2222-2222-2222-222222222222",
      component: "screen",
      created_at: "2026-07-28T10:05:00Z",
      kind: "pause",
      options: [{ id: "continue", label: "Continue", description: "", requires_user_input: false, suggested: false, why: null, endorsement: null }],
      render: "Screening paused for review.",
      rerun_component: null,
      segment_reentry_allowed: false,
      sequence: 3,
      stage: "screen",
      status: "pending",
      triggers: [],
      bundle: null,
    };
  }

  beforeEach(() => {
    vi.mocked(queries.useTaskAgentTurns).mockReturnValue({
      data: { data: [readyTurn()] },
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof queries.useTaskAgentTurns>);
    vi.mocked(queries.usePlan).mockReturnValue({
      data: { plan: { question: "Q", ready: true }, status: "approved", version: 1 },
    } as unknown as ReturnType<typeof queries.usePlan>);
    vi.mocked(queries.useRuns).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<
      typeof queries.useRuns
    >);
    vi.mocked(queries.useDecisions).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<
      typeof queries.useDecisions
    >);
    vi.mocked(queries.useCheckIns).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<
      typeof queries.useCheckIns
    >);
    vi.mocked(queries.useFunnel).mockReturnValue({ data: undefined } as unknown as ReturnType<
      typeof queries.useFunnel
    >);
    vi.mocked(queries.useTask).mockReturnValue({ data: undefined } as unknown as ReturnType<
      typeof queries.useTask
    >);
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    vi.mocked(mutations.useStartRun).mockReturnValue({
      mutate: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useStartRun>);
    vi.mocked(mutations.usePatchPlan).mockReturnValue({
      mutate: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.usePatchPlan>);
    vi.mocked(mutations.useAnswerCheckIn).mockReturnValue({
      mutate: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useAnswerCheckIn>);
  });

  function renderPane(overrides: Partial<ComponentProps<typeof TaskAgentPane>> = {}) {
    return render(
      <MemoryRouter>
        <ToastProvider>
          <TaskAgentPane
            taskId={TASK_ID}
            runStatus={undefined}
            stream={createInitialRunStreamState()}
            isOwner={false}
            {...overrides}
          />
        </ToastProvider>
      </MemoryRouter>,
    );
  }

  it("shows an uploaded diagram in the message that sent it, and uploads a file handed over from the new-task page", () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:theory");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    vi.mocked(queries.usePlan).mockReturnValue({
      data: { capability: "theory_of_change", toc: { upload_id: "u1", ready: false }, status: "draft", version: 1 },
    } as unknown as ReturnType<typeof queries.usePlan>);
    vi.mocked(queries.useTaskAgentTurns).mockReturnValue({
      data: { data: [{ ...turn(0, "2026-11-04T10:00:00Z"), user_message: "I've uploaded my own theory of change (theory.png)." }] },
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof queries.useTaskAgentTurns>);
    vi.mocked(queries.useTocUploadFile).mockReturnValue({ data: new Blob(["png"], { type: "image/png" }) } as unknown as ReturnType<typeof queries.useTocUploadFile>);
    const mutate = vi.fn();
    vi.mocked(mutations.useTocUpload).mockReturnValue({ mutate, isPending: false, isError: false, error: null } as unknown as ReturnType<typeof mutations.useTocUpload>);
    const file = new File(["png"], "mine.png", { type: "image/png" });
    render(
      <MemoryRouter initialEntries={[{ pathname: `/tasks/${TASK_ID}`, state: { tocFile: file, note: "For councils" } }]}>
        <ToastProvider>
          <TaskAgentPane taskId={TASK_ID} runStatus={undefined} stream={createInitialRunStreamState()} isOwner />
        </ToastProvider>
      </MemoryRouter>,
    );
    expect(screen.getByRole("img", { name: "Your theory of change, as uploaded" })).toHaveAttribute("src", "blob:theory");
    expect(mutate).toHaveBeenCalledTimes(1);
    expect(mutate.mock.calls[0]?.[0]).toEqual({ file, note: "For councils" });
  });

  it("says its own sentence when a diagram's read failed with no message", async () => {
    let deliver: (frame: SseFrame) => void = () => undefined;
    const watch = watchFrames((listener) => {
      deliver = listener;
      return () => undefined;
    });
    const failed = awaitJob(watch, "j1", "toc.upload_read", "toc.upload_failed").catch((error: unknown) => error);
    deliver({ type: "toc.upload_failed", job_id: "j1", upload_id: "u1", code: "model_failed", message: null } as unknown as SseFrame);
    watch.stop();
    const error = await failed;
    vi.mocked(queries.usePlan).mockReturnValue({ data: null } as unknown as ReturnType<typeof queries.usePlan>);
    vi.mocked(queries.useTask).mockReturnValue({ data: { capability: "theory_of_change" } } as unknown as ReturnType<typeof queries.useTask>);
    vi.mocked(queries.useTaskAgentTurns).mockReturnValue({
      data: { data: [] },
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof queries.useTaskAgentTurns>);
    vi.mocked(mutations.useTocUpload).mockReturnValue({ mutate: vi.fn(), isPending: false, isError: true, error } as unknown as ReturnType<typeof mutations.useTocUpload>);
    render(
      <MemoryRouter initialEntries={[`/tasks/${TASK_ID}`]}>
        <ToastProvider>
          <TaskAgentPane taskId={TASK_ID} runStatus={undefined} stream={createInitialRunStreamState()} isOwner />
        </ToastProvider>
      </MemoryRouter>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("The file couldn't be read. Try again.");
  });

  it("uploads a handed-over file on a brand-new task, before it has a plan", () => {
    vi.mocked(queries.usePlan).mockReturnValue({ data: null } as unknown as ReturnType<typeof queries.usePlan>);
    vi.mocked(queries.useTask).mockReturnValue({ data: { capability: "theory_of_change" } } as unknown as ReturnType<typeof queries.useTask>);
    vi.mocked(queries.useTaskAgentTurns).mockReturnValue({
      data: { data: [] },
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof queries.useTaskAgentTurns>);
    const mutate = vi.fn();
    vi.mocked(mutations.useTocUpload).mockReturnValue({ mutate, isPending: false, isError: false, error: null } as unknown as ReturnType<typeof mutations.useTocUpload>);
    const file = new File(["png"], "mine.png", { type: "image/png" });
    render(
      <MemoryRouter initialEntries={[{ pathname: `/tasks/${TASK_ID}`, state: { tocFile: file, note: "" } }]}>
        <ToastProvider>
          <TaskAgentPane taskId={TASK_ID} runStatus={undefined} stream={createInitialRunStreamState()} isOwner />
        </ToastProvider>
      </MemoryRouter>,
    );
    expect(mutate.mock.calls[0]?.[0]).toEqual({ file, note: "" });
    expect(screen.queryByText("What do you need evidence on?")).toBeNull();
  });

  it("shows an upload still running after the chat was closed and opened again", () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mine");
    vi.mocked(queries.usePlan).mockReturnValue({ data: { capability: "theory_of_change", toc: null, status: "draft", version: 1 } } as unknown as ReturnType<typeof queries.usePlan>);
    vi.mocked(queries.useTaskAgentTurns).mockReturnValue({ data: { data: [] }, isPending: false, isError: false, error: null, refetch: vi.fn() } as unknown as ReturnType<typeof queries.useTaskAgentTurns>);
    vi.mocked(mutations.useTocUploading).mockReturnValue({ file: new File(["png"], "mine.png", { type: "image/png" }), note: "For councils" });
    render(
      <MemoryRouter>
        <ToastProvider>
          <TaskAgentPane taskId={TASK_ID} runStatus={undefined} stream={createInitialRunStreamState()} isOwner />
        </ToastProvider>
      </MemoryRouter>,
    );
    expect(screen.getByText(/Reading your diagram/)).toBeInTheDocument();
    expect(screen.getByText(/I've uploaded my own theory of change \(mine.png\)/)).toBeInTheDocument();
    vi.mocked(mutations.useTocUploading).mockReturnValue(null);
  });

  it("disables the composer with the owner-only placeholder", () => {
    renderPane();
    const textarea = screen.getByLabelText("Message the Task Agent");
    expect(textarea).toBeDisabled();
    expect(textarea).toHaveAttribute("placeholder", "Steering is limited to the task owner.");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("hides Start the search from the plan card but keeps Review the plan", () => {
    renderPane();
    expect(screen.getByRole("button", { name: "Review the plan" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start the search" })).not.toBeInTheDocument();
  });

  it("never mounts the check-in card for a pending check-in", () => {
    renderPane({ stream: { ...createInitialRunStreamState(), pendingCheckIn: checkIn() } });
    expect(screen.queryByTestId("check-in-card")).not.toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: /Continue/ })).not.toBeInTheDocument();
  });

  it("renders the check-in card and Start the search for the owner, by contrast", () => {
    renderPane({ isOwner: true, stream: { ...createInitialRunStreamState(), pendingCheckIn: checkIn() } });
    expect(screen.getByRole("heading", { name: "Screening paused for review." })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start the search" })).toBeInTheDocument();
    expect(screen.getByLabelText("Message the Task Agent")).not.toBeDisabled();
  });
});

/**
 * Task 044 Phase 5.5: the Task Agent thread at the baseline gate. The gate's
 * card sits IN the thread; the composer stays open; a turn comes back as a
 * planning reply, a cited answer, or a recorded decision.
 */
describe("TaskAgentPane — the options-scoping baseline gate", () => {
  const TASK_ID = "11111111-1111-1111-1111-111111111111";
  const GATE_ID = "33333333-3333-3333-3333-333333333333";

  function gateCheckIn(): CheckInOut {
    return {
      boundary: "after_component",
      check_in_id: GATE_ID,
      component: "synthesise",
      created_at: "2026-07-28T10:10:00Z",
      kind: "baseline_confirm",
      options: [
        { id: "confirm_plan", label: "Confirm plan and build longlist", description: "", requires_user_input: false, suggested: false, why: null, endorsement: null },
        { id: "change_plan", label: "Change the plan", description: "", requires_user_input: false, suggested: false, why: null, endorsement: null },
      ],
      render: "Does the plan still look right now you have the baseline?",
      rerun_component: null,
      segment_reentry_allowed: false,
      sequence: 40,
      stage: "synthesise",
      status: "pending",
      triggers: [],
      bundle: {
        settings: { target_unit: "16-24 year-olds", where: "United Kingdom", outcomes: [] },
      },
    };
  }

  function esCheckIn(): CheckInOut {
    return { ...gateCheckIn(), check_in_id: "44444444-4444-4444-4444-444444444444", kind: "pause", options: [] };
  }

  function answerTurn(): TaskAgentThreadTurn {
    return {
      turn_index: 2,
      client_turn_id: "00000000-0000-0000-0000-0000000000a2",
      user_message: "Does the baseline cover young people who already left school?",
      reply: "It does not — the one study in scope is school-based [1].",
      suggestions: [],
      part: null,
      kind: "answer",
      answer: {
        citations: [{ n: 1, source_title: "Careers advice in secondary schools", quote: "school-based provision only" }],
        claims: [],
        enrichment: null,
        handoff: null,
        warning_not_evidence_checked: false,
        stopped_before_evidence_check: false,
      },
      status: "completed",
      created_at: "2026-07-28T10:12:00Z",
      completed_at: "2026-07-28T10:12:04Z",
    };
  }

  function decisionTurn(): TaskAgentThreadTurn {
    return {
      turn_index: 3,
      client_turn_id: "00000000-0000-0000-0000-0000000000a3",
      user_message: "Change the plan",
      reply: null,
      suggestions: [],
      part: null,
      kind: "decision",
      decision: {
        option_id: "change_plan",
        label: "Change the plan",
        check_in_id: GATE_ID,
        capability_run_id: "run-1",
        plan_version: 2,
        opened_run: null,
      },
      status: "completed",
      created_at: "2026-07-28T10:14:00Z",
      completed_at: "2026-07-28T10:14:01Z",
    };
  }

  function mockPane({
    turns,
    capability = "options_scoping",
  }: {
    turns: TaskAgentThreadTurn[];
    capability?: string;
  }) {
    vi.mocked(queries.useTaskAgentTurns).mockReturnValue({
      data: { data: turns },
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof queries.useTaskAgentTurns>);
    vi.mocked(queries.usePlan).mockReturnValue({
      data:
        capability === "options_scoping"
          ? { capability, plan: null, scoping: { ready: true }, status: "approved", version: 2 }
          : { capability, plan: { question: "Q", ready: true }, status: "approved", version: 2 },
    } as unknown as ReturnType<typeof queries.usePlan>);
    vi.mocked(queries.useRuns).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<typeof queries.useRuns>);
    vi.mocked(queries.useDecisions).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<typeof queries.useDecisions>);
    vi.mocked(queries.useCheckIns).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<typeof queries.useCheckIns>);
    vi.mocked(queries.useFunnel).mockReturnValue({ data: undefined } as unknown as ReturnType<typeof queries.useFunnel>);
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    vi.mocked(mutations.useStartRun).mockReturnValue({ mutate: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.useStartRun>);
    vi.mocked(mutations.usePatchPlan).mockReturnValue({ mutate: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.usePatchPlan>);
    vi.mocked(mutations.useAnswerCheckIn).mockReturnValue({ mutate: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.useAnswerCheckIn>);
  }

  function renderPane(overrides: Partial<ComponentProps<typeof TaskAgentPane>> = {}) {
    // `AppShell` mounts the TooltipProvider in the app; the chat's citation
    // renderer, reused here, needs it.
    return render(
      <MemoryRouter>
        <ToastProvider>
          <TooltipProvider>
            <TaskAgentPane
              taskId={TASK_ID}
              runStatus="paused"
              stream={{ ...createInitialRunStreamState(), pendingCheckIn: gateCheckIn() }}
              isOwner
              {...overrides}
            />
          </TooltipProvider>
        </ToastProvider>
      </MemoryRouter>,
    );
  }

  it("shows the gate card, the cited answer and the recorded decision in that order", () => {
    mockPane({ turns: [answerTurn(), decisionTurn()] });
    const { container } = renderPane();

    // The gate's question is its title (round 10, C9).
    expect(
      screen.getByRole("heading", { name: "Does the plan still look right now you have the baseline?" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Confirm plan and build longlist/ })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Change the plan/ })).toBeInTheDocument();
    // The chat's own citation renderer, reused: the References footer and the
    // `[n]` marker button come from `ChatAnswer`, not from a second copy.
    expect(screen.getByText("References (1)")).toBeInTheDocument();
    // The decision is said once, in the settled part card's language
    // (round 10, finding 8): no "recorded · plan version" line.
    const settled = screen.getByTestId("settled-gate");
    expect(settled).toHaveTextContent(/^BaselineChange the plan$/);
    expect(screen.queryByText(/plan version 2/)).not.toBeInTheDocument();

    const text = container.textContent ?? "";
    expect(text.indexOf("Does the plan still look right now you have the baseline?")).toBeLessThan(
      text.indexOf("Does the baseline cover young people"),
    );
    expect(text.indexOf("Does the baseline cover young people")).toBeLessThan(text.indexOf("BaselineChange the plan"));
  });

  // Task 045 (deliverable 10): a confirmed longlist verb is an `action` turn,
  // rendered as the same quiet recorded line as a gate decision.
  it("renders an action turn as the user's words, the confirming reply and a recorded line", () => {
    const action: TaskAgentThreadTurn = {
      turn_index: 4,
      client_turn_id: "00000000-0000-0000-0000-0000000000a4",
      user_message: "Yes, exclude it",
      reply: "Done — Mentoring schemes is excluded.",
      suggestions: [],
      part: null,
      kind: "action",
      action: {
        verb: "exclude",
        option_id: "55555555-5555-5555-5555-555555555555",
        label: "Mentoring schemes",
        capability_run_id: null,
      },
      status: "completed",
      created_at: "2026-09-22T10:14:00Z",
      completed_at: "2026-09-22T10:14:01Z",
    };
    mockPane({ turns: [action] });
    renderPane({ runStatus: "succeeded", stream: createInitialRunStreamState() });
    expect(screen.getByText("Yes, exclude it")).toBeInTheDocument();
    expect(screen.getByText("Done — Mentoring schemes is excluded.")).toBeInTheDocument();
    expect(screen.getByText("Excluded Mentoring schemes", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByText(/recorded/)).toBeInTheDocument();
    expect(screen.queryByText(/plan version/)).not.toBeInTheDocument();
  });

  // Task 054: the sense check's note cites its sources with [n], as the Evidence
  // search does: the marker opens the citation sidebar, and the sources are listed.
  it("renders a cited reply with markers that open the citation sidebar and linked sources", async () => {
    const cited: TaskAgentThreadTurn = {
      turn_index: 5,
      client_turn_id: "00000000-0000-0000-0000-0000000000a5",
      user_message: "Universal free school meals",
      reply: "Before you start: A secondary-school pilot found no effect on food insecurity [1].",
      suggestions: [],
      part: null,
      sources: [
        { n: 1, title: "A Secondary School Universal Free School Meals Pilot", url: "https://doi.org/10.1/x", year: "2023", quote: "No effects were seen on food insecurity." },
      ],
      status: "completed",
      created_at: "2026-11-05T10:14:00Z",
      completed_at: "2026-11-05T10:14:01Z",
    };
    mockPane({ turns: [cited] });
    renderPane({ runStatus: "succeeded", stream: createInitialRunStreamState() });
    expect(screen.getByRole("link", { name: /^A Secondary School Universal Free School Meals Pilot\s*\(opens in new tab\)$/ })).toHaveAttribute("href", "https://doi.org/10.1/x");
    await userEvent.click(screen.getByRole("button", { name: "Citations 1" }));
    expect(await screen.findAllByText(/No effects were seen on food insecurity/)).not.toHaveLength(0);
  });

  // A8: a finished run's block takes its kind from its own run, not from
  // whatever the live stream holds.
  it("words a historical longlist block from its own purpose", () => {
    mockPane({ turns: [] });
    const longlistWalk: TaskAgentThreadRun = {
      ...run("walk-2", "2026-09-22T10:00:00Z", "2026-09-22T10:30:00Z"),
      purpose: "longlist",
      parent_capability_run_id: null,
    };
    vi.mocked(queries.useRuns).mockReturnValue({
      data: { data: [longlistWalk] },
    } as unknown as ReturnType<typeof queries.useRuns>);
    renderPane({ runStatus: "succeeded", stream: createInitialRunStreamState() });
    // A past run folds to its own walk's finish words and its wall time.
    expect(screen.getByText("The longlist is ready")).toBeInTheDocument();
    expect(screen.getByTestId("past-run")).toHaveTextContent(/^The longlist is ready30 min\s·Read it →$/);
    expect(screen.queryByText(/The baseline is ready/)).not.toBeInTheDocument();
  });

  it("keeps the composer open at the gate, with the baseline question placeholder", () => {
    mockPane({ turns: [] });
    renderPane();

    const textarea = screen.getByLabelText("Message the Task Agent");
    expect(textarea).not.toBeDisabled();
    expect(textarea).toHaveAttribute("placeholder", "Question the baseline…");
  });

  it("keeps the fence for an Evidence search task's paused walk", () => {
    mockPane({ turns: [], capability: "evidence_search" });
    renderPane({ stream: { ...createInitialRunStreamState(), pendingCheckIn: esCheckIn() } });

    const textarea = screen.getByLabelText("Message the Task Agent");
    expect(textarea).toBeDisabled();
    expect(textarea).toHaveAttribute("placeholder", "Replanning unlocks when this run finishes.");
  });

  it("keeps the fence for a scoping walk that is still running, not parked at the gate", () => {
    mockPane({ turns: [] });
    renderPane({ runStatus: "running", stream: createInitialRunStreamState() });

    expect(screen.getByLabelText("Message the Task Agent")).toBeDisabled();
  });

  it("renders an already-answered turn as an inline notice with a refresh, not a retry", async () => {
    mockPane({ turns: [] });
    const conflict = Object.assign(new Error("conflict"), { error: { code: "already_answered" } });
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync: vi.fn().mockRejectedValue(conflict),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const user = userEvent.setup();
    renderPane();

    await user.type(screen.getByLabelText("Message the Task Agent"), "Change the plan");
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(
      await screen.findByText("This check-in has already been answered. Refresh to see the recorded decision."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh conversation" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  // Task 044 review, C3: the walk is `paused` (so `runActive` is true) but
  // the composer stays open at the gate — the suggestion chips must gate on
  // that same fence, not on `runActive`. Task 058 (N10): the question and
  // its chips come from the stored turn, so a reload keeps them.
  it("renders an ask-back turn's question and chips from the stored turn at the gate", () => {
    const askBack: TaskAgentThreadTurn = {
      turn_index: 5,
      client_turn_id: "00000000-0000-0000-0000-0000000000a5",
      user_message: "Does the baseline cover care leavers?",
      reply: "It covers school leavers only.",
      question: "Should I widen it to care leavers?",
      suggestions: ["Yes, widen it", "No, keep it"],
      part: null,
      status: "completed",
      created_at: "2026-07-28T10:20:00Z",
      completed_at: "2026-07-28T10:20:04Z",
    };
    mockPane({ turns: [askBack] });
    renderPane();
    expect(screen.getByText("Should I widen it to care leavers?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Yes, widen it" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "No, keep it" })).toBeInTheDocument();
  });
});

/** Task 058 (N9, N10, N18): the planner's turn streams into the Agent tab. */
describe("TaskAgentPane — the streaming planner turn", () => {
  const TASK_ID = "11111111-1111-1111-1111-111111111111";

  function plannerTurn(overrides: Partial<TaskAgentThreadTurn> = {}): TaskAgentThreadTurn {
    return {
      turn_index: 1,
      client_turn_id: "00000000-0000-0000-0000-0000000000b1",
      user_message: "What works to raise take-up of free childcare?",
      reply: "I can search for this.",
      question: null,
      suggestions: [],
      part: null,
      status: "completed",
      capability: "evidence_search",
      created_at: "2026-11-05T10:00:00Z",
      completed_at: "2026-11-05T10:00:04Z",
      ...overrides,
    };
  }

  function mockQueries(turns: TaskAgentThreadTurn[]) {
    vi.mocked(queries.useTaskAgentTurns).mockReturnValue({
      data: { data: turns },
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof queries.useTaskAgentTurns>);
  }

  beforeEach(() => {
    mockQueries([]);
    vi.mocked(queries.usePlan).mockReturnValue({
      data: { capability: "evidence_search", plan: { question: "Q", ready: true }, status: "approved", version: 1 },
    } as unknown as ReturnType<typeof queries.usePlan>);
    vi.mocked(queries.useRuns).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<typeof queries.useRuns>);
    vi.mocked(queries.useDecisions).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<typeof queries.useDecisions>);
    vi.mocked(queries.useCheckIns).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<typeof queries.useCheckIns>);
    vi.mocked(queries.useFunnel).mockReturnValue({ data: undefined } as unknown as ReturnType<typeof queries.useFunnel>);
    vi.mocked(queries.useTask).mockReturnValue({ data: undefined } as unknown as ReturnType<typeof queries.useTask>);
    vi.mocked(mutations.useStartRun).mockReturnValue({ mutate: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.useStartRun>);
    vi.mocked(mutations.usePatchPlan).mockReturnValue({ mutate: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.usePatchPlan>);
    vi.mocked(mutations.useAnswerCheckIn).mockReturnValue({ mutate: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.useAnswerCheckIn>);
  });

  function renderPane(initialEntry: string | { pathname: string; state: unknown } = `/tasks/${TASK_ID}`) {
    return render(
      <MemoryRouter initialEntries={[initialEntry]}>
        <ToastProvider>
          <TaskAgentPane taskId={TASK_ID} runStatus={undefined} stream={createInitialRunStreamState()} isOwner />
        </ToastProvider>
      </MemoryRouter>,
    );
  }

  it("shows the step's label under the turn before any of its text arrives", async () => {
    mockQueries([plannerTurn()]);
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync: vi.fn((input: { onLabel?: (label: string) => void; onText?: (text: string) => void }) => {
        input.onLabel?.("Drafting the plan");
        input.onText?.("");
        return new Promise(() => undefined);
      }),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const user = userEvent.setup();
    renderPane();
    await user.type(screen.getByLabelText("Message the Task Agent"), "Narrow it to England");
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Drafting the plan")).toHaveAttribute("role", "status");
  });

  it("shows no step line for a turn whose stream carries no label", async () => {
    mockQueries([plannerTurn()]);
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync: vi.fn((input: { onText?: (text: string) => void }) => {
        input.onText?.("The baseline says");
        return new Promise(() => undefined);
      }),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const user = userEvent.setup();
    renderPane();
    await user.type(screen.getByLabelText("Message the Task Agent"), "What does the baseline say?");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(document.body.textContent).toContain("The baseline says"));
    expect(screen.queryByText("Drafting the plan")).toBeNull();
  });

  it("fills the pending turn as its text grows under the step line, then the card follows", async () => {
    mockQueries([plannerTurn()]);
    let finish: (value: unknown) => void = () => undefined;
    const mutateAsync = vi.fn(
      (input: { onLabel?: (label: string) => void; onText?: (text: string) => void }) => {
        input.onLabel?.("Drafting the plan");
        input.onText?.("");
        input.onText?.("Here is the scope");
        input.onText?.("Here is the scope I would use.");
        return new Promise((resolve) => {
          finish = resolve;
        });
      },
    );
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync,
      isPending: true,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const user = userEvent.setup();
    renderPane();

    // The composer is fenced while a turn streams; it is open while typing.
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync,
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    await user.type(screen.getByLabelText("Message the Task Agent"), "Narrow it to England");
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync,
      isPending: true,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    await user.click(screen.getByRole("button", { name: "Send" }));

    // The reply comes at a steady pace (round 9), its words fading in batches.
    await waitFor(() => expect(document.body.textContent).toContain("Here is the scope I would use."));
    expect(screen.getByText("Drafting the plan")).toHaveAttribute("role", "status");
    // Start is disabled while the turn streams (N9).
    expect(screen.getByRole("button", { name: "Start the search" })).toBeDisabled();

    const clientTurnId = (mutateAsync.mock.calls[0][0] as unknown as { clientTurnId: string }).clientTurnId;
    mockQueries([
      plannerTurn(),
      plannerTurn({
        turn_index: 2,
        client_turn_id: clientTurnId,
        user_message: "Narrow it to England",
        reply: "Here is the scope I would use.",
        part: {
          id: "scope",
          step_label: "Plan · step 2 of 3 · Scope",
          title: "Scope",
          body: null,
          chips: null,
          options: [
            { id: "confirm", label: "Looks right", sub: null, primary: true, reason: "These match your question." },
            { id: "change", label: "Add or change a constraint", sub: null, primary: false, reason: null },
          ],
        },
      }),
    ]);
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync,
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    await act(async () => finish({ reply: "Here is the scope I would use." }));

    expect(screen.queryByText("Drafting the plan")).toBeNull();
    expect(screen.getByTestId("part-card")).toBeInTheDocument();
    expect(screen.getByTestId("plan-stepper")).toHaveTextContent("Plan · decision 2 of 3 · Scope");
    expect(screen.getByRole("button", { name: "Start the search" })).not.toBeDisabled();
  });

  it("streams the opening turn the New Task screen handed over, once", async () => {
    const mutateAsync = vi.fn<(input: { message: string; clientTurnId: string }) => Promise<unknown>>(
      () => new Promise(() => undefined),
    );
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync,
      isPending: true,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const opening = { message: "What works to raise take-up?", clientTurnId: "00000000-0000-0000-0000-0000000000c1" };
    renderPane({ pathname: `/tasks/${TASK_ID}`, state: { openingTurn: opening } });

    expect(await screen.findByText("What works to raise take-up?")).toBeInTheDocument();
    expect(mutateAsync).toHaveBeenCalledTimes(1);
    expect(mutateAsync.mock.calls[0][0]).toMatchObject(opening);
    // No landing prompt flashes while the opening turn is on its way.
    expect(screen.queryByText("What do you need evidence on?")).toBeNull();
  });

  it("keeps the opening turn's question and chips: they come from the stored turn", () => {
    mockQueries([
      plannerTurn({
        question: "Is the question as you want it?",
        suggestions: ["That's my question", "Narrow it"],
      }),
    ]);
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    renderPane();
    expect(screen.getByText("Is the question as you want it?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "That's my question" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Narrow it" })).toBeInTheDocument();
  });

  /** The question card as the planner proposes it. */
  function questionCard(): TaskAgentThreadTurn {
    return plannerTurn({
      part: {
        id: "question",
        step_label: "Plan · step 1 of 3 · Question",
        title: "What works to raise take-up of free childcare?",
        body: null,
        chips: null,
        options: [
          { id: "confirm", label: "That's my question", sub: null, primary: true, reason: null },
          { id: "refine", label: "Refine it", sub: null, primary: false, reason: null },
        ],
      },
    });
  }

  it("settles a part card the moment the user chooses, before the reply lands (owner, 2026-11-05)", async () => {
    mockQueries([questionCard()]);
    vi.mocked(queries.usePlan).mockReturnValue({
      data: { capability: "evidence_search", plan: { question: "What works to raise take-up of free childcare?" }, status: "draft", version: 1 },
    } as unknown as ReturnType<typeof queries.usePlan>);
    // The reply never lands in this test: only the choice is on its way.
    const mutateAsync = vi.fn(() => new Promise(() => undefined));
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync,
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const user = userEvent.setup();
    renderPane();
    await user.click(screen.getByRole("radio", { name: /That's my question/ }));
    expect(mutateAsync).toHaveBeenCalledTimes(1);
    const settled = screen.getByTestId("part-settled");
    expect(settled).toHaveTextContent(/Question.*What works to raise take-up of free childcare\?/);
    expect(screen.queryByTestId("part-card")).toBeNull();
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
  });

  it("settles on the user's words while they are on their way", async () => {
    mockQueries([questionCard()]);
    const mutateAsync = vi.fn(() => new Promise(() => undefined));
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync,
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const user = userEvent.setup();
    renderPane();
    await user.click(screen.getByRole("radio", { name: /Refine it/ }));
    await user.type(screen.getByRole("textbox", { name: "Refine it" }), "Only rural areas");
    await user.click(within(screen.getByTestId("part-card")).getByRole("button", { name: "Send" }));
    expect(screen.getByTestId("part-settled")).toHaveTextContent("Refine it: Only rural areas");
  });

  it("shows the conflict's own sentence and a refresh when the turn is no longer the latest", async () => {
    mockQueries([questionCard()]);
    // The shape an action throws: an Error carrying the envelope's code and the status.
    const stale = Object.assign(new Error("stale"), { code: "stale_turn", status: 409 });
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync: vi.fn(() => Promise.reject(stale)),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const user = userEvent.setup();
    renderPane();
    await user.click(screen.getByRole("radio", { name: /That's my question/ }));
    expect(await screen.findByText(conflictSentences.stale_turn)).toBeInTheDocument();
    expect(screen.queryByText("That turn couldn't be processed. Your draft so far is unchanged.")).toBeNull();
  });

  it("shows a turn the server lost as a failed turn with Retry", async () => {
    mockQueries([plannerTurn()]);
    const lost = Object.assign(new Error("Something went wrong"), { code: "lost" });
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync: vi.fn(() => Promise.reject(lost)),
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const user = userEvent.setup();
    renderPane();
    await user.type(screen.getByLabelText("Message the Task Agent"), "Narrow it to England");
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("That turn couldn't be processed. Your draft so far is unchanged.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled();
  });

  it("opens the card again when the choice could not be sent", async () => {
    mockQueries([questionCard()]);
    const mutateAsync = vi.fn(() => Promise.reject(new Error("boom")));
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({
      mutateAsync,
      isPending: false,
    } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    const user = userEvent.setup();
    renderPane();
    await user.click(screen.getByRole("radio", { name: /That's my question/ }));
    expect(await screen.findByText("That turn couldn't be processed. Your draft so far is unchanged.")).toBeInTheDocument();
    expect(screen.getByTestId("part-card")).toBeInTheDocument();
    expect(screen.queryByTestId("part-settled")).toBeNull();
  });
});

/**
 * Task 058 (owner, 2026-11-05): the run trace is the one progress surface.
 * It sits at the run's place in the thread, in the Agent tab and the
 * sidebar alike; the card, its minimised state, the dock and the separate
 * run-finished notice are gone.
 */
describe("TaskAgentPane — the run trace", () => {
  const TASK_ID = "11111111-1111-1111-1111-111111111111";
  const LIVE = "live-walk";

  function pendingCheckIn(): CheckInOut {
    return {
      boundary: "after_component",
      check_in_id: "55555555-5555-5555-5555-555555555555",
      component: "screen",
      created_at: "2026-11-05T10:05:00Z",
      kind: "pause",
      options: [{ id: "continue", label: "Continue", description: "", requires_user_input: false, suggested: false, why: null, endorsement: null }],
      render: "Does this look right before I assess the sources?",
      rerun_component: null,
      segment_reentry_allowed: false,
      sequence: 3,
      stage: "screen",
      status: "pending",
      triggers: [],
      bundle: null,
    };
  }

  beforeEach(() => {
    vi.mocked(queries.useTaskAgentTurns).mockReturnValue({
      data: { data: [turn(0, "2026-11-05T09:00:00Z")] },
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof queries.useTaskAgentTurns>);
    vi.mocked(queries.usePlan).mockReturnValue({
      data: { capability: "evidence_search", plan: { question: "Q", ready: true }, status: "approved", version: 1 },
    } as unknown as ReturnType<typeof queries.usePlan>);
    vi.mocked(queries.useRuns).mockReturnValue({
      data: {
        data: [
          { ...run("old-walk", "2026-11-05T09:01:00Z", "2026-11-05T09:15:30Z"), status: "succeeded" },
          run(LIVE, "2026-11-05T09:30:00Z", null),
        ],
      },
    } as unknown as ReturnType<typeof queries.useRuns>);
    vi.mocked(queries.useDecisions).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<typeof queries.useDecisions>);
    vi.mocked(queries.useCheckIns).mockReturnValue({ data: { data: [] } } as unknown as ReturnType<typeof queries.useCheckIns>);
    vi.mocked(queries.useFunnel).mockReturnValue({ data: undefined } as unknown as ReturnType<typeof queries.useFunnel>);
    vi.mocked(queries.useTask).mockReturnValue({ data: undefined } as unknown as ReturnType<typeof queries.useTask>);
    vi.mocked(mutations.useTaskAgentTurn).mockReturnValue({ mutateAsync: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.useTaskAgentTurn>);
    vi.mocked(mutations.useStartRun).mockReturnValue({ mutate: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.useStartRun>);
    vi.mocked(mutations.usePatchPlan).mockReturnValue({ mutate: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.usePatchPlan>);
    vi.mocked(mutations.useAnswerCheckIn).mockReturnValue({ mutate: vi.fn(), isPending: false } as unknown as ReturnType<typeof mutations.useAnswerCheckIn>);
    vi.mocked(mutations.useCancelRun).mockReturnValue({ mutate: vi.fn(), isPending: false, isError: false, error: null } as unknown as ReturnType<typeof mutations.useCancelRun>);
  });

  function liveStream(overrides: Partial<RunStreamState> = {}): RunStreamState {
    const searching: StageEntry = { stage: "acquire", label: "Searching and screening", status: "started", startedAt: "2026-11-05T09:30:01Z" };
    return {
      ...createInitialRunStreamState(),
      run: { id: LIVE, status: "running", startedAt: "2026-11-05T09:30:00Z" },
      stages: [searching],
      ...overrides,
    };
  }

  function renderPane(overrides: Partial<ComponentProps<typeof TaskAgentPane>> = {}) {
    return render(
      <MemoryRouter>
        <ToastProvider>
          <TaskAgentPane taskId={TASK_ID} runStatus="running" stream={liveStream()} isOwner {...overrides} />
        </ToastProvider>
      </MemoryRouter>,
    );
  }

  it("shows the live run as the trace at its place, with no card, no Minimise and no dock", () => {
    renderPane();
    const trace = screen.getByRole("region", { name: "Analysis run" });
    expect(trace).toHaveTextContent("Searching and screening");
    // Live, the header's mark is the fold mark turning (owner, 2026-11-05),
    // and it is the block's one turning mark (lead, round 6).
    expect(trace.querySelectorAll("[data-live-mark]")).toHaveLength(1);
    expect(trace.querySelector('[data-testid="trace-header"] [data-tone]')).toBeNull();
    expect(screen.queryByRole("button", { name: "Minimise" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Show the analysis run" })).toBeNull();
    expect(screen.queryByText("RUNNING")).toBeNull();
  });

  it("offers the owner Stop with a confirm in the pane, and stops the run on Stop run", async () => {
    const mutate = vi.fn();
    vi.mocked(mutations.useCancelRun).mockReturnValue({ mutate, isPending: false, isError: false, error: null } as unknown as ReturnType<typeof mutations.useCancelRun>);
    renderPane();
    const trace = screen.getByRole("region", { name: "Analysis run" });
    await userEvent.click(within(trace).getByRole("button", { name: "Stop" }));
    const confirm = within(trace).getByRole("group", { name: "Stop the run" });
    expect(confirm).toHaveTextContent("Stop this run? Work finished so far is kept.");
    expect(within(confirm).getByRole("button", { name: "Keep running" })).toHaveFocus();
    await userEvent.click(within(confirm).getByRole("button", { name: "Stop run" }));
    expect(mutate).toHaveBeenCalledWith(LIVE);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("puts the confirm away on Keep running, with Stop back", async () => {
    renderPane();
    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    await userEvent.click(screen.getByRole("button", { name: "Keep running" }));
    expect(screen.queryByRole("group", { name: "Stop the run" })).toBeNull();
    expect(screen.getByRole("button", { name: "Stop" })).toHaveFocus();
  });

  it("offers Stop for a waiting or paused run, and none to a reader who is not the owner", () => {
    const view = renderPane({ runStatus: "queued", stream: liveStream({ run: { id: LIVE, status: "queued", startedAt: "2026-11-05T09:30:00Z" }, stages: [] }) });
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    view.unmount();
    const paused = renderPane({ runStatus: "paused", stream: liveStream({ run: { id: LIVE, status: "paused", startedAt: "2026-11-05T09:30:00Z" } }) });
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    paused.unmount();
    renderPane({ isOwner: false });
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  /** The task read, carrying the live run as its active or latest run. */
  function taskReadOf(read: Partial<components["schemas"]["LatestRun"]>, slot: "active_run" | "latest_run") {
    const runRead = { capability_run_id: LIVE, status: "running", started_at: "2026-11-05T09:30:00Z", ...read };
    vi.mocked(queries.useTask).mockReturnValue({ data: { [slot]: runRead } } as unknown as ReturnType<typeof queries.useTask>);
  }

  it("says the run stops after its step, in Stop's place, when its read says a stop was asked", () => {
    // No press in this tab: the stop was asked in another tab or before a reload.
    taskReadOf({ stop_requested: true }, "active_run");
    renderPane();
    const trace = screen.getByRole("region", { name: "Analysis run" });
    expect(within(trace).queryByRole("button", { name: "Stop" })).toBeNull();
    expect(trace).toHaveTextContent("Stopping after this step.");
  });

  it("says why a waiting run has not started, in the run status bar's words, and nothing once it runs", () => {
    const waiting = (queuedAt: string) =>
      liveStream({ run: { id: LIVE, status: "queued", startedAt: queuedAt, queuedAt }, stages: [] });
    const reasons = [
      ["ceiling", "Other runs are in progress."],
      ["deploy", "Policy Atlas is being updated."],
      ["token_limit", "Policy Atlas has reached today's usage limit; the run starts when capacity returns."],
    ] as const;
    for (const [reason, sentence] of reasons) {
      taskReadOf({ status: "queued", waiting_reason: reason }, "active_run");
      const view = renderPane({ runStatus: "queued", stream: waiting("2026-11-05T09:30:00Z") });
      const trace = screen.getByRole("region", { name: "Analysis run" });
      expect(trace).toHaveTextContent(sentence);
      // A screen reader hears that the run waits, then why.
      expect(within(trace).getByRole("status")).toHaveTextContent(`Waiting to start. ${sentence}`);
      // One home: the run status bar's line ends with the same sentence.
      expect(waitingLine(reason)).toBe(`Waiting to start. ${waitingReasonSentence(reason)}`);
      expect(waitingReasonSentence(reason)).toBe(sentence);
      view.unmount();
    }
    // A run that has only just begun to wait says nothing yet.
    taskReadOf({ status: "queued", waiting_reason: "deploy" }, "active_run");
    const fresh = renderPane({ runStatus: "queued", stream: waiting(new Date().toISOString()) });
    expect(screen.getByRole("region", { name: "Analysis run" })).not.toHaveTextContent("being updated");
    fresh.unmount();
    taskReadOf({ status: "running", waiting_reason: "deploy" }, "active_run");
    renderPane();
    expect(screen.getByRole("region", { name: "Analysis run" })).not.toHaveTextContent("being updated");
  });

  it("says only that a waiting run waits when the server gives no reason or no worker is free", () => {
    for (const reason of [null, "no_worker"] as const) {
      taskReadOf({ status: "queued", waiting_reason: reason }, "active_run");
      const view = renderPane({
        runStatus: "queued",
        stream: liveStream({
          run: { id: LIVE, status: "queued", startedAt: "2026-11-05T09:30:00Z", queuedAt: "2026-11-05T09:30:00Z" },
          stages: [],
        }),
      });
      const trace = screen.getByRole("region", { name: "Analysis run" });
      expect(within(trace).getByRole("status").textContent).toBe("Waiting to start.");
      expect(trace).not.toHaveTextContent("Other runs are in progress");
      view.unmount();
    }
  });

  it("says the reader stopped the run when its read says it ended cancelled", () => {
    taskReadOf({ status: "aborted", ended_at: "2026-11-05T09:31:00Z", end_reason: "cancelled" }, "latest_run");
    renderPane({ runStatus: "aborted", stream: liveStream({ run: { id: LIVE, status: "aborted", startedAt: "2026-11-05T09:30:00Z", endedAt: "2026-11-05T09:31:00Z" } }) });
    const trace = screen.getByRole("region", { name: "Analysis run" });
    expect(trace).toHaveTextContent("Stopped");
    expect(trace).toHaveTextContent("You stopped this run.");
  });

  it("says nothing of a stop for a stopped run whose read gives no cancel", () => {
    taskReadOf({ status: "aborted", ended_at: "2026-11-05T09:31:00Z", end_reason: null }, "latest_run");
    renderPane({ runStatus: "aborted", stream: liveStream({ run: { id: LIVE, status: "aborted", startedAt: "2026-11-05T09:30:00Z", endedAt: "2026-11-05T09:31:00Z" } }) });
    expect(screen.getByRole("region", { name: "Analysis run" })).not.toHaveTextContent("You stopped this run.");
  });

  it("says a run interrupted too often could not continue, and another interruption does not", () => {
    const interrupted = liveStream({ run: { id: LIVE, status: "interrupted", startedAt: "2026-11-05T09:30:00Z", endedAt: "2026-11-05T09:31:00Z" } });
    const line = "This run was interrupted several times and could not continue. Start it again to carry on from the plan.";
    taskReadOf({ status: "interrupted", ended_at: "2026-11-05T09:31:00Z", end_reason: "resumes_exhausted" }, "latest_run");
    const view = renderPane({ isOwner: false, runStatus: "interrupted", stream: interrupted });
    expect(screen.getByRole("region", { name: "Analysis run" })).toHaveTextContent(line);
    view.unmount();
    taskReadOf({ status: "interrupted", ended_at: "2026-11-05T09:31:00Z", end_reason: null }, "latest_run");
    renderPane({ runStatus: "interrupted", stream: interrupted });
    expect(screen.getByRole("region", { name: "Analysis run" })).not.toHaveTextContent("interrupted several times");
  });

  it("says the run could not be stopped when the stop fails", () => {
    vi.mocked(mutations.useCancelRun).mockReturnValue({ mutate: vi.fn(), isPending: false, isError: true, error: new Error("network") } as unknown as ReturnType<typeof mutations.useCancelRun>);
    renderPane();
    expect(screen.getByRole("alert")).toHaveTextContent("The run could not be stopped. Try again.");
  });

  it("folds a past run to its status word, wall time and Read it", () => {
    renderPane();
    // Owner, round 8: the same card as a run that ended in view, folded;
    // round 11: with the link its walk ended with.
    const past = screen.getByTestId("past-run");
    expect(past).toHaveTextContent(/^Report ready14 min\s·Read it →$/);
    expect(past.querySelector("a")).toHaveAttribute("href", expect.stringMatching(/\/result$/));
    expect(past.querySelector("button")).toBeNull();
    expect(screen.queryByText(/Analysis run —/)).toBeNull();
  });

  it("shows the same trace in the sidebar's compact pane", () => {
    renderPane({ compact: true });
    expect(screen.getByRole("region", { name: "Analysis run" })).toHaveTextContent("Searching and screening");
  });

  it("sits the waiting check-in under the trace, which reads paused", () => {
    renderPane({ runStatus: "paused", stream: liveStream({ pendingCheckIn: pendingCheckIn() }) });
    const trace = screen.getByRole("region", { name: "Analysis run" });
    const card = screen.getByTestId("check-in-card");
    expect(trace.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(trace).toHaveTextContent("Paused · waiting on you");
    expect(trace.querySelector("[data-tone]")).toHaveAttribute("data-tone", "paused");
  });

  it("folds the ended run to its one destination, with no separate finished notice", () => {
    renderPane({
      runStatus: "succeeded",
      stream: liveStream({
        run: { id: LIVE, status: "succeeded", startedAt: "2026-11-05T09:30:00Z", endedAt: "2026-11-05T09:44:10Z" },
        stages: [{ stage: "synthesise", label: "Writing", status: "completed", startedAt: "2026-11-05T09:40:00Z", seconds: 250 } as StageEntry],
      }),
    });
    const trace = screen.getByRole("region", { name: "Analysis run" });
    expect(trace).toHaveTextContent("Report ready14 min ·Read it →");
    expect(within(trace).getByRole("link", { name: "Read it →" })).toHaveAttribute("href", `/tasks/${TASK_ID}/result`);
    expect(screen.queryByText(/Evidence search is finished/)).toBeNull();
  });
});
