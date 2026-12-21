import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { LabsResultTab } from "./LabsTask";

const state = vi.hoisted(() => ({ proposals: [] as { id: string; status: string }[] }));

vi.mock("../../api/queries", () => ({
  useTask: () => ({ data: { task_id: "t1", name: "Reception costing", capability: "value_for_money" } }),
}));
vi.mock("./labsApi", () => ({
  useLabsObjects: () => ({ data: state.proposals }),
}));
vi.mock("./vfm/ValueModelsPanel", () => ({ ValueModelsPanel: () => <p>The value models</p> }));
vi.mock("./review/ReviewPanel", () => ({ ReviewPanel: () => <p>The critical review</p> }));
vi.mock("./experts/ExpertsPanel", () => ({ ExpertsPanel: () => <p>The expert map</p> }));
vi.mock("./collab/ProposalsPanel", () => ({ ProposalsPanel: () => <p>The proposals</p> }));
vi.mock("./agent/AgentPanel", () => ({ AgentPanel: () => null }));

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
  it("shows the kind's panel, with the proposals above it only while one waits", () => {
    const first = renderResult();
    expect(screen.getByText("The value models")).toBeInTheDocument();
    expect(screen.queryByText("The critical review")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Proposals" })).not.toBeInTheDocument();
    first.unmount();

    state.proposals = [{ id: "p_1", status: "pending" }];
    renderResult();
    expect(screen.getByRole("heading", { name: "Proposals" })).toBeInTheDocument();
    expect(screen.getByText("The proposals")).toBeInTheDocument();
  });
});
