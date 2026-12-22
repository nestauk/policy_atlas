import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { LabsChatSidePanel } from "./LabsChatSidePanel";

const objects: Record<string, unknown[]> = {
  chat: [
    { id: "c_1", kind: "chat", title: "Weakest claims" },
    { id: "c_p", kind: "chat", title: "Progress", payload: { updates: true } },
  ],
  proposal: [{ id: "p_1", kind: "proposal", status: "pending", payload: { summary: "Mark claim 3 as unsupported" } }],
  message: [
    { id: "m_2", kind: "message", payload: { role: "tool", operation: "review.mark", touched: { id: "p_1", kind: "proposal" } } },
    { id: "m_1", kind: "message", payload: { role: "user", text: "Which claims are weakest?" } },
  ],
  run: [{ id: "r_1", kind: "run", status: "succeeded", payload: {} }],
};

const home = vi.hoisted(() => ({ projectIds: [] as string[], sent: [] as unknown[], tasks: [] as unknown[] }));

vi.mock("../../../api/queries", () => ({
  useTask: () => ({ data: { question: "Check the draft letter.", capability: "critical_review", project_ids: home.projectIds } }),
  useProject: (projectId: string) => ({ data: projectId === "proj_1" ? { project_id: "proj_1", chat_id: "ch_1" } : undefined }),
  useTasks: () => ({ data: { data: home.tasks } }),
  useApiClient: () => ({
    GET: () =>
      Promise.resolve({
        data: {
          chat: { id: "ch_1", kind: "chat", title: "Rough sleeping", payload: { project_id: "proj_1" } },
          messages: [{ id: "h_1", kind: "message", payload: { role: "user", text: "Where do I start?" } }],
          runs: [],
        },
      }),
    POST: (path: string, init: { body: { kind: string } }) => {
      if (path === "/api/v1/labs/chats/{chat_id}/messages") {
        home.sent.push(init.body);
        return Promise.resolve({ data: {} });
      }
      return Promise.resolve({ data: { objects: objects[init.body.kind] } });
    },
  }),
}));

const mutates: Record<string, ReturnType<typeof vi.fn>> = {};

vi.mock("../labsApi", () => ({
  labsKeys: { root: (taskId: string) => ["tasks", taskId, "labs"] },
  useLabsObjects: vi.fn((_taskId: string, kind: string) => ({ isPending: false, isError: false, isSuccess: true, data: objects[kind] })),
  useLabsObject: vi.fn((_taskId: string, id: string) => ({ data: objects.proposal.find((row) => (row as { id: string }).id === id) })),
  useLabsOp: vi.fn((_taskId: string, name: string) => ({ mutate: (mutates[name] ??= vi.fn()), isPending: false, error: null })),
  useLabsProgress: vi.fn(() => ({ runs: [], updates: [] })),
}));

function renderPanel(entry: string) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/tasks/:taskId/result" element={<LabsChatSidePanel taskId="t1" />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("LabsChatSidePanel", () => {
  it("opens from the rail on the task's newest chat, its proposal actionable, and sends into that chat", async () => {
    renderPanel("/tasks/t1/result");
    fireEvent.click(screen.getByRole("button", { name: "Open the Agent" }));

    const panel = screen.getByRole("complementary", { name: "Agent" });
    expect(within(panel).getByRole("link", { name: "View in Agent tab: Weakest claims" })).toHaveAttribute("href", "/tasks/t1?chat=c_1");
    expect(await within(panel).findByText("Which claims are weakest?")).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: "Accept" }));
    expect(mutates["accept_proposal"]).toHaveBeenCalledWith({ id: "p_1" }, expect.anything());

    fireEvent.change(within(panel).getByLabelText("Message the Policy Agent"), { target: { value: "And the strongest?" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Send" }));
    expect(mutates["agent.send"]).toHaveBeenCalledWith({ chat_id: "c_1", text: "And the strongest?" }, expect.anything());

    fireEvent.click(within(panel).getByRole("button", { name: "Close sidebar" }));
    expect(screen.queryByRole("complementary", { name: "Agent" })).not.toBeInTheDocument();
  });

  it("holds the Policy Agent chat that made the task's project, without its task list, and tells the agent which task is open", async () => {
    home.projectIds = ["proj_1"];
    home.tasks = [{ task_id: "t1", name: "Letter claims", capability: "critical_review", created_at: "2026-12-01T10:00:00Z" }];
    renderPanel("/tasks/t1/result");
    fireEvent.click(screen.getByRole("button", { name: "Open the Agent" }));

    const panel = screen.getByRole("complementary", { name: "Agent" });
    expect(await within(panel).findByText("Where do I start?")).toBeInTheDocument();
    expect(within(panel).getByRole("link", { name: "Open the chat: Rough sleeping" })).toHaveAttribute("href", "/chats/ch_1");
    expect(within(panel).queryByRole("region", { name: "Tasks from this chat" })).not.toBeInTheDocument();
    fireEvent.change(within(panel).getByLabelText("Message the Policy Agent"), { target: { value: "Is this model sound?" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(home.sent).toEqual([{ text: "Is this model sound?", viewing_task_id: "t1" }]));
    home.projectIds = [];
    home.tasks = [];
  });

  it("opened before the task has a chat, starts one with the first message", () => {
    const chats = objects.chat;
    objects.chat = [chats[1]];
    renderPanel("/tasks/t1/result?chat=new");

    fireEvent.change(screen.getByLabelText("Message the Policy Agent"), { target: { value: "Which claims are weakest?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(mutates["agent.chat_create"]).toHaveBeenCalledWith({}, expect.anything());
    objects.chat = chats;
  });
});
