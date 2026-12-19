import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

import * as labsApi from "../labsApi";
import { ProposalsPanel } from "./ProposalsPanel";

vi.mock("../labsApi", () => ({
  useLabsObjects: vi.fn(),
  useLabsOp: vi.fn(() => ({ mutate: vi.fn(), isPending: false, error: null })),
}));

describe("ProposalsPanel", () => {
  it("shows what a proposal would change and which agent proposed it", () => {
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({
      isPending: false,
      isError: false,
      data: [
        {
          id: "p_1",
          kind: "proposal",
          status: "pending",
          created_by_agent: "policy_agent",
          created_by_user_id: "user-123456789",
          created_at: "2026-12-19T10:00:00Z",
          payload: {
            operation: "edit.exclude_source",
            summary: "Leave one source out of the next round.",
            input: { source_id: "abc", reason: "a duplicate" },
          },
        },
      ],
    } as unknown as ReturnType<typeof labsApi.useLabsObjects>);

    render(
      <MemoryRouter initialEntries={["/tasks/t1/labs/proposals"]}>
        <Routes>
          <Route path="/tasks/:taskId/labs/proposals" element={<ProposalsPanel />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByText("Leave one source out of the next round.")).toBeInTheDocument();
    expect(screen.getByText("reason: a duplicate")).toBeInTheDocument();
    expect(screen.getByText("Agent: Policy Agent")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled();
  });
});
