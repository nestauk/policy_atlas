import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "../../api/gen/types";
import { attachedContext, ReportProblem } from "./ReportProblem";

const state = vi.hoisted(() => ({
  submit: vi.fn(),
  isSuccess: false,
  email: "reader@example.test" as string | null,
}));
vi.mock("../../api/queries", () => ({
  useMe: () => ({ data: { email: state.email } }),
}));
vi.mock("../../api/feedback", () => ({
  useSubmitFeedback: () => ({
    mutate: state.submit,
    isPending: false,
    isError: false,
    isSuccess: state.isSuccess,
  }),
}));

const TASK = {
  task_id: "task-1",
  question: "What works for school attendance?",
  active_run: {
    capability_run_id: "12345678-aaaa-bbbb-cccc-000000000000",
    status: "running",
    stage: "screen",
    stage_label: "Screening",
  },
} as unknown as components["schemas"]["TaskOut"];

function renderButton(task: components["schemas"]["TaskOut"] | undefined) {
  return render(
    <MemoryRouter initialEntries={["/tasks/task-1/result"]}>
      <ReportProblem task={task} />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  state.submit.mockReset();
  state.isSuccess = false;
  state.email = "reader@example.test";
});

describe("attachedContext", () => {
  it("takes the run and the step from the task's active run", () => {
    const context = attachedContext(TASK, "/tasks/task-1/result", new Date("2026-11-18T09:00:00Z"));

    expect(context.runId).toBe("12345678-aaaa-bbbb-cccc-000000000000");
    expect(context.stepReached).toBe("Screening");
    expect(context.stepStatus).toBe("running");
    expect(context.page).toBe("/tasks/task-1/result");
  });

  it("has no run on a page with no task", () => {
    const context = attachedContext(undefined, "/new", new Date());

    expect(context.runId).toBeNull();
    expect(context.stepReached).toBeNull();
  });
});

describe("ReportProblem", () => {
  it("opens a dialog that shows what is attached automatically", async () => {
    const user = userEvent.setup();
    renderButton(TASK);

    await user.click(screen.getByRole("button", { name: /Report a problem/ }));

    const dialog = screen.getByRole("dialog", { name: "Report a problem" });
    expect(dialog).toHaveTextContent("Attached automatically");
    expect(dialog).toHaveTextContent("12345678");
    expect(dialog).not.toHaveTextContent("12345678-aaaa");
    expect(dialog).toHaveTextContent("Screening · running");
    expect(dialog).toHaveTextContent("/tasks/task-1/result");
    expect(dialog).toHaveTextContent("Goes to the Policy Atlas team");
  });

  it("shows why the latest run ended and leaves it to the server to send", async () => {
    const user = userEvent.setup();
    renderButton({
      ...TASK,
      active_run: null,
      latest_run: {
        ...TASK.active_run!,
        status: "interrupted",
        end_reason: "resumes_exhausted",
        stop_requested: true,
      },
    });
    await user.click(screen.getByRole("button", { name: /Report a problem/ }));

    const dialog = screen.getByRole("dialog", { name: "Report a problem" });
    expect(dialog).toHaveTextContent("Screening · interrupted · resumes_exhausted · stop requested");
    await user.click(screen.getByRole("button", { name: "Send report" }));
    const sent = state.submit.mock.calls[0][0];
    expect(sent).not.toHaveProperty("end_reason");
    expect(sent).not.toHaveProperty("stop_requested");
  });

  it("sends the description and the question, which is on by default", async () => {
    const user = userEvent.setup();
    renderButton(TASK);
    await user.click(screen.getByRole("button", { name: /Report a problem/ }));

    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    const box = screen.getByLabelText("Describe the problem:");
    expect(box).toHaveValue(
      "What you were doing:\n\nWhat you expected:\n\nWhat happened instead:\n",
    );
    await user.clear(box);
    await user.type(box, "No progress for an hour");
    await user.click(screen.getByRole("button", { name: "Send report" }));

    expect(state.submit).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "problem_report",
        surface: "app_header",
        task_id: "task-1",
        problem_kind: "other",
        description: "No progress for an hour",
        page: "/tasks/task-1/result",
        step_reached: "Screening",
        step_status: "running",
        query_text: "What works for school attendance?",
        email_copy: true,
      }),
    );
    expect(state.submit.mock.calls[0][0].client.browser).toBe(navigator.userAgent);
  });

  it("always sends the question, shows that it is attached, and sends no untouched headings", async () => {
    const user = userEvent.setup();
    renderButton(TASK);
    await user.click(screen.getByRole("button", { name: /Report a problem/ }));

    // No choice: the question is in the list of what is attached.
    expect(screen.queryByRole("checkbox", { name: /research question/ })).not.toBeInTheDocument();
    expect(screen.getByRole("dialog")).toHaveTextContent("Research question");
    await user.click(screen.getByRole("button", { name: "Send report" }));

    expect(state.submit).toHaveBeenCalledWith(
      expect.objectContaining({ description: "", query_text: "What works for school attendance?" }),
    );
  });

  it("asks for an email copy by default, and not when its checkbox is cleared", async () => {
    const user = userEvent.setup();
    renderButton(TASK);
    await user.click(screen.getByRole("button", { name: /Report a problem/ }));

    const copy = screen.getByRole("checkbox", { name: "Receive an email copy of your report?" });
    expect(copy).toBeChecked();
    await user.click(copy);
    await user.click(screen.getByRole("button", { name: "Send report" }));

    expect(state.submit).toHaveBeenCalledWith(expect.objectContaining({ email_copy: false }));
  });

  it("has no email checkbox and asks for no copy when the account has no address", async () => {
    state.email = null;
    const user = userEvent.setup();
    renderButton(TASK);
    await user.click(screen.getByRole("button", { name: /Report a problem/ }));

    expect(
      screen.queryByRole("checkbox", { name: "Receive an email copy of your report?" }),
    ).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Send report" }));

    expect(state.submit).toHaveBeenCalledWith(expect.objectContaining({ email_copy: false }));
  });

  it("works on a page with no task, with no question", async () => {
    const user = userEvent.setup();
    renderButton(undefined);
    await user.click(screen.getByRole("button", { name: /Report a problem/ }));

    expect(screen.getByRole("dialog")).toHaveTextContent("No run");
    expect(screen.getByRole("dialog")).not.toHaveTextContent("Research question");
    await user.click(screen.getByRole("button", { name: "Send report" }));

    expect(state.submit).toHaveBeenCalledWith(
      expect.objectContaining({ task_id: null, step_reached: null, query_text: null }),
    );
  });

  it("confirms after the report is sent", async () => {
    state.isSuccess = true;
    const user = userEvent.setup();
    renderButton(TASK);

    await user.click(screen.getByRole("button", { name: /Report a problem/ }));

    expect(screen.getByRole("status")).toHaveTextContent("Your report was sent");
  });
});
