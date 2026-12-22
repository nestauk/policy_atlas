import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LabsComments } from "./CommentsSidebar";

const state = vi.hoisted(() => ({
  objects: [] as { id: string; kind: string }[],
  readArgs: [] as unknown[],
  threads: [] as unknown[],
  add: vi.fn(),
}));

vi.mock("../labsApi", () => ({
  useLabsObjects: () => ({ data: state.objects }),
  useLabsOp: (_taskId: string, name: string) => ({
    mutate: name === "add_comment" ? state.add : vi.fn(),
    isPending: false,
    error: null,
  }),
}));
vi.mock("./labsRead", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./labsRead")>()),
  useLabsRead: (_taskId: string, _name: string, args: unknown) => {
    state.readArgs.push(args);
    return { data: { threads: state.threads }, isPending: false, isError: false };
  },
}));

function renderComments() {
  return render(
    <MemoryRouter initialEntries={["/tasks/t1/history"]}>
      <Routes>
        <Route path="/tasks/:taskId/history" element={<LabsComments />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  state.objects = [];
  state.readArgs = [];
  state.threads = [];
  state.add.mockClear();
});

describe("LabsComments", () => {
  it("shows nothing until the task has a result to comment on", () => {
    state.objects = [{ id: "chat_1", kind: "chat" }];
    const { container } = renderComments();
    expect(container).toBeEmptyDOMElement();
  });

  it("lists every thread of the task and adds a comment on the newest result", async () => {
    state.objects = [
      { id: "run_1", kind: "run" },
      { id: "review_2", kind: "review" },
      { id: "review_1", kind: "review" },
    ];
    state.threads = [
      {
        id: "c1",
        status: null,
        created_at: "2026-12-22T10:00:00Z",
        created_by_agent: "policy_agent",
        payload: { text: "Check the second claim." },
        replies: [],
      },
    ];
    renderComments();
    expect(screen.getByText("Check the second claim.")).toBeInTheDocument();
    // Every thread of the task: no filter by object.
    expect(state.readArgs.at(-1)).toEqual({});
    await userEvent.type(screen.getByLabelText("New comment"), "Agreed");
    await userEvent.click(screen.getByRole("button", { name: "Comment" }));
    expect(state.add).toHaveBeenCalledWith(
      { target_id: "review_2", text: "Agreed", anchor: undefined },
      expect.anything(),
    );
  });
});
