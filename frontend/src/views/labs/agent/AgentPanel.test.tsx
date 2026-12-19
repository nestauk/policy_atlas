import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { AgentPanel } from "./AgentPanel";

const objects: Record<string, unknown[]> = {
  chat: [{ id: "c_1", kind: "chat", title: "Value for money" }],
  proposal: [{ id: "p_1", kind: "proposal", status: "pending" }],
  message: [
    { id: "m_3", kind: "message", payload: { role: "tool", operation: "vfm.create", touched: { id: "p_1", kind: "proposal" } } },
    { id: "m_1", kind: "message", payload: { role: "user", text: "Make me a value model" } },
  ],
  run: [{ id: "r_1", kind: "run", status: "running", payload: {} }],
};

vi.mock("../../../api/queries", () => ({
  useApiClient: () => ({
    POST: (_path: string, init: { body: { kind: string } }) =>
      Promise.resolve({ data: { objects: objects[init.body.kind] } }),
  }),
}));

vi.mock("../labsApi", () => ({
  labsKeys: { root: (taskId: string) => ["tasks", taskId, "labs"] },
  useLabsObjects: vi.fn((_taskId: string, kind: string) => ({ isPending: false, isError: false, data: objects[kind] })),
  useLabsOp: vi.fn(() => ({ mutate: vi.fn(), isPending: false, error: null })),
}));

describe("AgentPanel", () => {
  it("shows the thread with the agent's proposal and holds the composer while a turn runs", async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={["/tasks/t1/labs/agent"]}>
          <Routes>
            <Route path="/tasks/:taskId/labs/agent" element={<AgentPanel />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Make me a value model")).toBeInTheDocument();
    expect(screen.getByText("vfm.create")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "proposal p_1" })).toHaveAttribute("href", "/tasks/t1/labs/proposals");
    expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled();
    expect(screen.getByText("The agent is working…")).toBeInTheDocument();
    expect(screen.getByLabelText("Message the Policy Agent")).toBeDisabled();
  });
});
