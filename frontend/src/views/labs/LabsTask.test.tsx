import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { LabsResultTab } from "./LabsTask";

const state = vi.hoisted(() => ({ proposals: [] as { id: string; status: string }[] }));

vi.mock("../../api/queries", () => ({
  useTask: () => ({ data: { task_id: "t1", name: "Reception costing", capability: "value_for_money" } }),
}));
vi.mock("./labsApi", () => ({
  useLabsObjects: (_taskId: string, kind: string) => ({ data: kind === "proposal" ? state.proposals : [] }),
}));
vi.mock("./agent/homeChats", () => ({ useTaskHomeChat: () => "ch_1" }));
vi.mock("./agent/ChatView", () => ({ HomeChatPane: () => null }));
vi.mock("./vfm/ValueModelsPanel", () => ({ ValueModelsPanel: () => <p>The cost-benefit models</p> }));
vi.mock("./review/ReviewPanel", () => ({ ReviewPanel: () => <p>The critical review</p> }));
vi.mock("./experts/ExpertsPanel", () => ({ ExpertsPanel: () => <p>The expert map</p> }));
vi.mock("./agent/AgentPanel", () => ({ AgentPanel: () => null, isProgress: () => false }));

function renderResult() {
  return render(
    <MemoryRouter initialEntries={["/tasks/t1/result"]}>
      <Routes>
        <Route path="/tasks/:taskId/result" element={<LabsResultTab />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("LabsResultTab", () => {
  it("shows the kind's panel, with one line over it while proposals wait, opening the chat at the oldest", () => {
    const first = renderResult();
    expect(screen.getByText("The cost-benefit models")).toBeInTheDocument();
    expect(screen.queryByText("The critical review")).not.toBeInTheDocument();
    expect(screen.queryByText(/waits? for your review/)).not.toBeInTheDocument();
    first.unmount();

    state.proposals = [
      { id: "p_2", status: "pending" },
      { id: "p_1", status: "pending" },
    ];
    renderResult();
    const [sidebar, phone] = screen.getAllByRole("link", { name: "2 proposed changes wait for your review" });
    expect(sidebar).toHaveAttribute("href", "/tasks/t1/result?chat=ch_1&proposal=p_1");
    expect(phone).toHaveAttribute("href", "/tasks/t1?proposal=p_1");
  });
});
