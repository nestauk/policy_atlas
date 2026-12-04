/**
 * The follow-up card on the tasks list (in-app feedback): where the page
 * shows it. The card itself is tested in `feedback/FollowUpCard.test.tsx`.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TasksListView } from "./TasksListView";

const state = vi.hoisted(() => ({ on: true }));
vi.mock("../lib/feedback", () => ({
  feedbackEnabled: (element: string) => state.on && element === "use_follow_up",
}));
vi.mock("../api/feedback", () => ({
  useFollowUps: () => ({
    data: [
      {
        task_id: "task-1",
        task_name: "Healthier childhoods",
        capability: "evidence_search",
        target_type: "report",
        target_id: "report-1",
        completed_at: "2026-11-10T09:00:00Z",
        outcome_event_id: null,
      },
    ],
  }),
  useMarkFollowUpsShown: () => ({ mutate: vi.fn() }),
  useSubmitFeedback: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}));
vi.mock("../api/mutations", () => ({
  useUpdateTask: vi.fn(() => ({ mutate: vi.fn(), isPending: false })),
  useArchiveTask: vi.fn(() => ({ mutate: vi.fn(), isPending: false })),
  useCreateProject: vi.fn(() => ({ mutate: vi.fn(), isPending: false })),
}));
const ROW = {
  task_id: "task-1",
  name: "Healthier childhoods",
  updated_at: "2026-11-10T09:00:00Z",
  latest_run: null,
  project_id: null,
  source_count: 4,
  is_owner: true,
  owner_display: "Ada Lovelace",
};
vi.mock("../api/queries", () => ({
  useMe: () => ({ data: { user_id: "u1", display_name: "Ada", organisation: null, is_admin: false } }),
  useProjects: () => ({ data: { data: [] } }),
  useTasksPaged: () => ({
    data: { pages: [{ data: [ROW] }] },
    isPending: false,
    isError: false,
    hasNextPage: false,
    fetchNextPage: vi.fn(),
    isFetchingNextPage: false,
    isFetchNextPageError: false,
    refetch: vi.fn(),
  }),
}));

const card = () => screen.queryByRole("region", { name: "Follow-up questions" });

function renderView() {
  return render(
    <MemoryRouter>
      <TasksListView />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  state.on = true;
});

describe("TasksListView: the follow-up card", () => {
  it("shows the card above the list of tasks", () => {
    renderView();

    const list = screen.getByRole("link", { name: /Healthier childhoods/ });
    expect(card()).toHaveTextContent("you ran “Healthier childhoods”. Did you use it in your work?");
    expect(card()!.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("hides the card while the archive is open", async () => {
    const user = userEvent.setup();
    renderView();

    await user.click(screen.getByRole("button", { name: "Show archived" }));

    expect(card()).not.toBeInTheDocument();
  });

  it("has no card with the follow-up off", () => {
    state.on = false;
    renderView();

    expect(card()).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Healthier childhoods/ })).toBeInTheDocument();
  });
});
