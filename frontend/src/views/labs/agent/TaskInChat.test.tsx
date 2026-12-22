import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "../../../api/gen/types";
import { createInitialRunStreamState, type RunStreamState, type TaskAgentThreadRun, type TaskAgentThreadTurn } from "../../../store";
import { ToastProvider } from "../../../ui/radix/Toast";
import { TooltipProvider } from "../../../ui/radix/Tooltip";
import { TaskInChat } from "./TaskInChat";

type CheckInOut = components["schemas"]["CheckInOut"];
type Task = components["schemas"]["TaskOut"];

const TASK_ID = "11111111-1111-1111-1111-111111111111";

const api = vi.hoisted(() => ({
  stream: null as unknown as RunStreamState,
  turns: [] as unknown[],
  runs: [] as unknown[],
  checkIns: [] as unknown[],
  answer: vi.fn(),
  answeredFor: [] as string[],
  sendTurn: vi.fn(() => new Promise(() => undefined)),
}));

vi.mock("../../../store", async (original) => ({
  ...(await original<typeof import("../../../store")>()),
  // The task's stream: the state each test sets, no connection.
  RunStreamProvider: ({ children }: { children: React.ReactNode }) => children,
  useRunStream: () => api.stream,
}));

vi.mock("../../../api/queries", async (original) => ({
  ...(await original<typeof import("../../../api/queries")>()),
  useTaskAgentTurns: () => ({ data: { data: api.turns }, isPending: false, isError: false, error: null, refetch: vi.fn() }),
  usePlan: () => ({ data: { capability: "evidence_search", status: "draft", version: 1, plan: null, scoping: null, toc: null } }),
  useRuns: () => ({ data: { data: api.runs } }),
  useCheckIns: () => ({ data: { data: api.checkIns } }),
  useTask: () => ({ data: { task_id: TASK_ID, is_owner: true } }),
  useFunnel: () => ({ data: undefined }),
}));

vi.mock("../../../api/mutations", async (original) => ({
  ...(await original<typeof import("../../../api/mutations")>()),
  useTaskAgentTurn: () => ({ mutateAsync: api.sendTurn }),
  useAnswerCheckIn: (taskId: string) => {
    api.answeredFor.push(taskId);
    return { mutate: api.answer, isPending: false };
  },
  useCancelRun: () => ({ mutate: vi.fn(), isPending: false, isError: false, error: null }),
  useStartRun: () => ({ mutate: vi.fn(), isPending: false, isError: false, error: null }),
  usePatchPlan: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useConfirmBaseline: () => ({ mutate: vi.fn(), isPending: false }),
}));

// The scoping start state reads runs, the task and the longlist; these
// tasks only need it to say "nothing to start".
vi.mock("../../workspace/planStart", async (original) => ({
  ...(await original<typeof import("../../workspace/planStart")>()),
  useScopingPlanStart: () => ({ kind: "none", buildingLonglist: false }),
}));

const TASK = {
  task_id: TASK_ID,
  name: "Teen vaping drivers",
  capability: "evidence_search",
  is_owner: true,
  status: "active",
  latest_run: { status: "paused" },
} as unknown as Task;

/** The search review check-in, waiting on the person. */
const REVIEW = {
  boundary: "after_component",
  check_in_id: "22222222-2222-2222-2222-222222222222",
  component: "acquire",
  created_at: "2026-12-22T10:00:00Z",
  kind: "steer_point",
  options: [
    { id: "continue", label: "Looks right, assess these", description: "", requires_user_input: false, suggested: true, why: null, endorsement: null },
    { id: "deepen_search", label: "Search deeper", description: "", requires_user_input: false, suggested: false, why: null, endorsement: null },
  ],
  render: "Does this look right before I assess the sources?",
  rerun_component: null,
  segment_reentry_allowed: false,
  sequence: 3,
  stage: "acquire",
  status: "pending",
  triggers: [],
  bundle: null,
} as unknown as CheckInOut;

function renderTask(task: Task = TASK) {
  render(
    <MemoryRouter>
      <TooltipProvider>
        <ToastProvider>
          <TaskInChat task={task} compact={false} />
        </ToastProvider>
      </TooltipProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.stream = createInitialRunStreamState();
  api.turns = [];
  api.runs = [];
  api.checkIns = [];
  api.answeredFor = [];
});

describe("TaskInChat", () => {
  it("shows a waiting check-in under its task's name, and answers it on that task", async () => {
    api.stream = {
      ...createInitialRunStreamState(),
      run: { id: "r1", status: "paused", startedAt: "2026-12-22T09:50:00Z" } as RunStreamState["run"],
      pendingCheckIn: REVIEW,
    };
    renderTask();

    const group = screen.getByRole("group", { name: "Teen vaping drivers" });
    await userEvent.click(within(group).getByRole("radio", { name: /Looks right, assess these/ }));
    expect(api.answeredFor).toContain(TASK_ID);
    expect(api.answer.mock.calls[0][0]).toEqual({
      checkInId: REVIEW.check_in_id,
      body: { kind: "option", option_id: "continue", params: null },
    });
  });

  it("shows a check-in answered elsewhere in its settled form, with no controls", () => {
    api.checkIns = [{ ...REVIEW, status: "decided" }];
    api.stream = {
      ...createInitialRunStreamState(),
      run: { id: "r1", status: "running", startedAt: "2026-12-22T09:50:00Z" } as RunStreamState["run"],
      decisions: [
        {
          checkInId: REVIEW.check_in_id,
          response: { kind: "option", option_id: "continue", params: null },
          decidedBy: "user",
          occurredAt: "2026-12-22T10:01:00Z",
          sequence: 4,
        },
      ],
    };
    renderTask({ ...TASK, latest_run: { status: "running" } } as unknown as Task);

    const group = screen.getByRole("group", { name: "Teen vaping drivers" });
    expect(within(group).getByText(/Looks right, assess these/)).toBeInTheDocument();
    expect(within(group).queryByRole("radio")).not.toBeInTheDocument();
  });

  it("answers the planner's open decision as a Task Agent turn on the task", async () => {
    const part = {
      id: "question",
      step_label: "Plan · question",
      title: "Is this the question?",
      body: null,
      chips: null,
      options: [
        { id: "confirm", label: "Looks right", sub: null, primary: true, reason: null },
        { id: "change", label: "Change it", sub: null, primary: false, reason: null },
      ],
    };
    api.turns = [
      {
        turn_index: 0,
        client_turn_id: "00000000-0000-0000-0000-000000000000",
        user_message: "What drives teen vaping?",
        reply: "Here is the question as I read it.",
        suggestions: [],
        part,
        status: "completed",
        created_at: "2026-12-22T10:00:00Z",
        completed_at: "2026-12-22T10:00:05Z",
      } satisfies TaskAgentThreadTurn,
    ];
    renderTask({ ...TASK, latest_run: null } as unknown as Task);

    const group = screen.getByRole("group", { name: "Teen vaping drivers" });
    await userEvent.click(within(group).getByRole("radio", { name: /Looks right/ }));
    expect(api.sendTurn).toHaveBeenCalledWith(
      expect.objectContaining({ message: "Looks right\n\n[confirm part=question option=confirm]" }),
    );
  });

  it("shows a running task's live run card", () => {
    api.stream = {
      ...createInitialRunStreamState(),
      run: { id: "r1", status: "running", startedAt: "2026-12-22T09:50:00Z" } as RunStreamState["run"],
    };
    renderTask({ ...TASK, latest_run: { status: "running" } } as unknown as Task);
    expect(screen.getByRole("region", { name: "Analysis run" })).toBeInTheDocument();
  });

  it("shows a finished task's last run, ended, with the way to its report", () => {
    api.runs = [
      {
        capability_run_id: "r1",
        task_id: TASK_ID,
        plan_id: "plan-1",
        plan_version: 1,
        status: "succeeded",
        started_at: "2026-12-22T09:00:00Z",
        ended_at: "2026-12-22T09:30:00Z",
      } satisfies TaskAgentThreadRun,
    ];
    renderTask({ ...TASK, latest_run: { status: "succeeded" } } as unknown as Task);

    const group = screen.getByRole("group", { name: "Teen vaping drivers" });
    expect(within(group).getByRole("link", { name: /Read it/ })).toHaveAttribute("href", expect.stringContaining(`/tasks/${TASK_ID}`));
  });
});
