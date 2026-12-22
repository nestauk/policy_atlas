import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { AgentPanel } from "./AgentPanel";

const objects: Record<string, unknown[]> = {
  chat: [{ id: "c_1", kind: "chat", title: "Value for money" }],
  proposal: [{ id: "p_1", kind: "proposal", status: "pending", payload: {} }],
  message: [
    { id: "m_3", kind: "message", payload: { role: "tool", operation: "vfm.create", touched: { id: "p_1", kind: "proposal" } } },
    { id: "m_1", kind: "message", payload: { role: "user", text: "Make me a cost-benefit model" } },
  ],
  run: [{ id: "r_1", kind: "run", status: "running", payload: {} }],
};

vi.mock("../../../api/queries", () => ({
  useTask: () => ({ data: { question: "Check the draft letter to the select committee.", capability: "critical_review" } }),
  useApiClient: () => ({
    POST: (_path: string, init: { body: { kind: string } }) =>
      Promise.resolve({ data: { objects: objects[init.body.kind] } }),
  }),
}));

const mutates: Record<string, ReturnType<typeof vi.fn>> = {};

vi.mock("../labsApi", () => ({
  labsKeys: { root: (taskId: string) => ["tasks", taskId, "labs"] },
  useLabsObjects: vi.fn((_taskId: string, kind: string) => ({ isPending: false, isError: false, data: objects[kind] })),
  useLabsObject: vi.fn((_taskId: string, id: string) => ({ data: objects.proposal.find((row) => (row as { id: string }).id === id) })),
  useLabsOp: vi.fn((_taskId: string, name: string) => ({ mutate: (mutates[name] ??= vi.fn()), isPending: false, error: null })),
  useLabsProgress: vi.fn(() => progress),
}));

const liveRun = { id: "r_p", kind: "run", status: "running", created_at: "2026-12-21T09:59:59Z", updated_at: "2026-12-21T09:59:59Z", payload: {} };

const progress = {
  chat: undefined as unknown,
  runs: [liveRun] as unknown[],
  running: true,
  failed: false,
  latest: "Found 6 claims to check and 1 opinions. Checking each against OpenAlex.",
  updates: [
    { id: "u_1", kind: "message", created_at: "2026-12-21T10:00:00Z", payload: { role: "assistant", text: "Reading the text to find the claims worth checking." } },
    { id: "u_2", kind: "message", created_at: "2026-12-21T10:00:20Z", payload: { role: "assistant", text: "Found 6 claims to check and 1 opinions. Checking each against OpenAlex." } },
  ],
};

function renderPanel() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/tasks/t1"]}>
        <Routes>
          <Route path="/tasks/:taskId" element={<AgentPanel />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("AgentPanel", () => {
  it("shows the task's question, its running run as the run card with each update a step, then the chat, in one thread", async () => {
    objects.chat = [
      { id: "c_1", kind: "chat", title: "Value for money" },
      { id: "c_p", kind: "chat", title: "Progress", payload: { updates: true } },
    ];
    renderPanel();

    expect(screen.getByText("Check the draft letter to the select committee.")).toBeInTheDocument();
    const run = screen.getByRole("region", { name: "Analysis run" });
    const steps = within(run).getByRole("list", { name: "Run steps" });
    expect(within(steps).getByText("Reading the text to find the claims worth checking.")).toBeInTheDocument();
    expect(within(steps).getByText("Found 6 claims to check and 1 opinions. Checking each against OpenAlex.")).toBeInTheDocument();
    // The step in progress points where its results build.
    expect(within(run).getByRole("link", { name: "Result →" })).toHaveAttribute("href", "/tasks/t1/result");
    expect(await screen.findByText("Make me a cost-benefit model")).toBeInTheDocument();
    expect(screen.getByLabelText("Message the Policy Agent")).toBeInTheDocument();
    objects.chat = [{ id: "c_1", kind: "chat", title: "Value for money" }];
  });

  it("folds a finished run into its ready card, its steps hidden until Show steps", () => {
    progress.running = false;
    progress.runs = [{ ...liveRun, status: "succeeded", updated_at: "2026-12-21T10:00:40Z" }];
    renderPanel();

    const run = screen.getByRole("region", { name: "Analysis run" });
    expect(within(run).getByRole("status")).toHaveTextContent("Review ready");
    expect(within(run).getByRole("link", { name: "Read it →" })).toHaveAttribute("href", "/tasks/t1/result");
    expect(within(run).queryByText("Reading the text to find the claims worth checking.")).not.toBeInTheDocument();
    fireEvent.click(within(run).getByRole("button", { name: "Show steps" }));
    expect(within(run).getByText("Reading the text to find the claims worth checking.")).toBeInTheDocument();
    progress.running = true;
    progress.runs = [liveRun];
  });

  it("starts a chat with the first message when the task has none", async () => {
    objects.chat = [{ id: "c_p", kind: "chat", title: "Progress", payload: { updates: true } }];
    renderPanel();

    fireEvent.change(await screen.findByLabelText("Message the Policy Agent"), { target: { value: "Which claims are weakest?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(mutates["agent.chat_create"]).toHaveBeenCalledWith({}, expect.anything());
    const options = mutates["agent.chat_create"].mock.calls[0][1] as { onSuccess: (data: unknown) => void };
    act(() => options.onSuccess({ object: { id: "c_new" } }));

    expect(mutates["agent.send"]).toHaveBeenCalledWith({ chat_id: "c_new", text: "Which claims are weakest?" }, expect.anything());
    objects.chat = [{ id: "c_1", kind: "chat", title: "Value for money" }];
  });

  it("shows the thread with the agent's proposal and holds the composer while a turn runs", async () => {
    renderPanel();

    expect(await screen.findByText("Make me a cost-benefit model")).toBeInTheDocument();
    expect(screen.getByText("vfm.create")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "proposal p_1" })).toHaveAttribute("href", "/tasks/t1/result");
    expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled();
    expect(screen.getByText("The agent is working…")).toBeInTheDocument();
    expect(screen.getByLabelText("Message the Policy Agent")).toBeDisabled();
  });

  it("switches the chat's edits from accepting each one to applying them at once", async () => {
    renderPanel();
    expect(await screen.findByRole("button", { name: "Review edits" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));

    expect(mutates["agent.set_edits"]).toHaveBeenCalledWith({ chat_id: "c_1", edits: "auto" });
  });
});
