import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as mutations from "../api/mutations";
import * as queries from "../api/queries";
import { NewTaskView } from "./NewTaskView";

vi.mock("../api/queries", () => ({
  useApiClient: vi.fn(() => ({})),
  useMe: vi.fn(),
  useProjects: vi.fn(),
  useTasks: vi.fn(),
}));

vi.mock("../api/mutations", () => ({
  useCreateTask: vi.fn(),
  useCreateProject: vi.fn(),
}));

vi.mock("./labs/agent/homeChats", () => ({
  useHomeChats: () => ({ data: [{ id: "ch_1", title: "Costing a reading scheme" }] }),
  useSendHomeChat: () => ({ mutate: vi.fn(), isPending: false, isError: false, error: null }),
}));

const mutate = vi.fn();
const createProject = vi.fn();

const ALL_ON = [
  { key: "evidence_search", enabled: true },
  { key: "options_scoping", enabled: true },
  { key: "theory_of_change", enabled: true },
];

/** What `/me` answers: its `features`, or no answer yet when `undefined`;
 *  `labs` when the server has Labs on. */
function mockMe(features: { key: string; enabled: boolean }[] | null | undefined, labs = false) {
  vi.mocked(queries.useMe).mockReturnValue(
    {
      data: features === undefined ? undefined : features === null ? {} : { features, labs },
    } as unknown as ReturnType<typeof queries.useMe>,
  );
}

function renderNewTask(initialPath = "/new") {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="/new" element={<NewTaskView />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mutate.mockClear();
  createProject.mockReset();
  vi.mocked(mutations.useCreateProject).mockReturnValue(
    { mutate: createProject, isPending: false, isError: false } as unknown as ReturnType<
      typeof mutations.useCreateProject
    >,
  );
  vi.mocked(mutations.useCreateTask).mockReturnValue(
    { mutate, isPending: false, isError: false } as unknown as ReturnType<
      typeof mutations.useCreateTask
    >,
  );
  vi.mocked(queries.useProjects).mockReturnValue(
    { data: { data: [] } } as unknown as ReturnType<typeof queries.useProjects>,
  );
  vi.mocked(queries.useTasks).mockReturnValue(
    { data: { data: [] } } as unknown as ReturnType<typeof queries.useTasks>,
  );
  mockMe(ALL_ON);
});

describe("NewTaskView — capability step", () => {
  it("lists all four capabilities", () => {
    renderNewTask();
    expect(screen.getByText("Evidence search")).toBeInTheDocument();
    expect(screen.getByText("Options scoping")).toBeInTheDocument();
    expect(screen.getByText("Theory of change")).toBeInTheDocument();
    expect(screen.getByText("Mapping stakeholders")).toBeInTheDocument();
  });

  it("offers a feature that is on as a choice", () => {
    renderNewTask();
    for (const name of ["Evidence search", "Options scoping", "Theory of change"]) {
      expect(screen.getByRole("button", { name: new RegExp(name) })).toBeInTheDocument();
    }
  });

  it("marks a capability in testing and says what that means when the reader points at it", async () => {
    renderNewTask();
    const row = screen.getByRole("button", { name: /Options scoping/ });
    expect(within(row).getByText("Testing")).toBeInTheDocument();
    expect(within(screen.getByRole("button", { name: /Evidence search/ })).queryByText("Testing")).toBeNull();
    await userEvent.hover(row);
    expect((await screen.findAllByText(/We are testing a near-final version/)).length).toBeGreaterThan(0);
  });

  it("shows a feature that is off, and Mapping stakeholders, as Coming soon, not as buttons", () => {
    mockMe([
      { key: "evidence_search", enabled: true },
      { key: "options_scoping", enabled: true },
      { key: "theory_of_change", enabled: false },
    ]);
    renderNewTask();
    for (const name of ["Theory of change", "Mapping stakeholders"]) {
      const li = screen.getByText(name).closest("li");
      expect(li).not.toBeNull();
      expect(within(li!).getByText("Coming soon")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: new RegExp(name) })).not.toBeInTheDocument();
    }
    const stakeholders = screen.getByText("Mapping stakeholders").closest("li");
    expect(within(stakeholders!).getByText("Prototyping")).toBeInTheDocument();
  });

  it.each([
    ["before /me answers", undefined],
    ["when /me has no features", null],
  ] as const)("offers only Evidence search %s", (_when, features) => {
    mockMe(features);
    renderNewTask();
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual([
      expect.stringContaining("Evidence search"),
    ]);
    expect(screen.getAllByText("Coming soon")).toHaveLength(3);
  });

  it("lists the features in the order /me gives, with Mapping stakeholders after them", () => {
    mockMe([
      { key: "theory_of_change", enabled: true },
      { key: "options_scoping", enabled: false },
      { key: "evidence_search", enabled: true },
    ]);
    renderNewTask();
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      expect.stringContaining("Theory of change"),
      expect.stringContaining("Options scoping"),
      expect.stringContaining("Evidence search"),
      expect.stringContaining("Mapping stakeholders"),
    ]);
  });

  it("opens /new?capability=options_scoping on the picker until /me answers, then on its form", () => {
    mockMe(undefined);
    const { rerender } = renderNewTask("/new?capability=options_scoping");
    expect(screen.getByRole("heading", { name: "What would you like to do?" })).toBeInTheDocument();

    mockMe(ALL_ON);
    rerender(
      <MemoryRouter initialEntries={["/new?capability=options_scoping"]}>
        <Routes>
          <Route path="/new" element={<NewTaskView />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(
      screen.getByRole("heading", { name: "What are you trying to change?" }),
    ).toBeInTheDocument();
  });

  it("opens a link to a feature that is off on the picker, not its form", () => {
    mockMe([
      { key: "evidence_search", enabled: true },
      { key: "options_scoping", enabled: true },
      { key: "theory_of_change", enabled: false },
    ]);
    renderNewTask("/new?capability=theory_of_change");
    expect(screen.getByRole("heading", { name: "What would you like to do?" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Your question")).not.toBeInTheDocument();
  });

  it("keeps the form, the typed question and a notice when the feature was switched off before Start", async () => {
    const user = userEvent.setup();
    const path = "/new?capability=theory_of_change";
    const { rerender } = renderNewTask(path);
    await user.type(screen.getByLabelText("Your question"), "Why do young people leave school early");
    // The refusal: the create holds the error, and `/me`, read again, says off.
    mutate.mockImplementationOnce(() => {
      mockMe([
        { key: "evidence_search", enabled: true },
        { key: "options_scoping", enabled: true },
        { key: "theory_of_change", enabled: false },
      ]);
      vi.mocked(mutations.useCreateTask).mockReturnValue(
        { mutate, isPending: false, isError: true, error: { code: "capability_not_enabled" } } as unknown as ReturnType<
          typeof mutations.useCreateTask
        >,
      );
    });
    await user.click(screen.getByRole("button", { name: "Start" }));
    rerender(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/new" element={<NewTaskView />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByRole("heading", { name: "What change do you want to explain?" })).toBeInTheDocument();
    expect(screen.getByLabelText("Your question")).toHaveValue("Why do young people leave school early");
    expect(screen.getByRole("alert")).toHaveTextContent("This kind of task is not available to you now.");
  });

  it("moves to the question step when Evidence search is picked", async () => {
    const user = userEvent.setup();
    renderNewTask();
    await user.click(screen.getByRole("button", { name: /Evidence search/ }));
    expect(
      screen.getByRole("heading", { name: "What do you need evidence on?" }),
    ).toBeInTheDocument();
  });

  it("keeps a project preset when opened from a project, and still starts on the capability picker", async () => {
    const user = userEvent.setup();
    vi.mocked(queries.useProjects).mockReturnValue(
      {
        data: {
          data: [
            {
              project_id: "project-1",
              name: "Housing",
              description: null,
              created_at: "2026-01-01T00:00:00Z",
              task_count: 0,
              is_owner: true,
            },
          ],
        },
      } as unknown as ReturnType<typeof queries.useProjects>,
    );
    renderNewTask("/new?project=project-1");
    expect(
      screen.getByRole("heading", { name: "What would you like to do?" }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Evidence search/ }));
    expect(screen.getByRole("combobox", { name: "Project" })).toHaveTextContent("Housing");
  });

  it("opens on the prompt with no eyebrow restating the page (owner, 2026-11-04)", () => {
    renderNewTask();
    expect(screen.queryByText("New task")).toBeNull();
    const heading = screen.getByRole("heading", { name: "What would you like to do?" });
    expect(heading).toBeInTheDocument();
    // The title is the page's first line: nothing sits above it in its column.
    expect(heading.previousElementSibling).toBeNull();
  });
});

describe("NewTaskView — question step", () => {
  it("disables Send while the box is empty and enables it once text is typed", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    const send = screen.getByRole("button", { name: "Start" });
    expect(send).toBeDisabled();
    await user.type(screen.getByLabelText("Your question"), "Hello");
    expect(send).toBeEnabled();
  });

  it("submits on Enter but not on Shift+Enter", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    const textarea = screen.getByLabelText("Your question");
    await user.type(textarea, "What works for X?");

    fireEvent.keyDown(textarea, { key: "Enter", shiftKey: true });
    expect(mutate).not.toHaveBeenCalled();

    fireEvent.keyDown(textarea, { key: "Enter", shiftKey: false });
    expect(mutate).toHaveBeenCalledOnce();
    expect(mutate.mock.calls[0][0]).toMatchObject({
      question: "What works for X?",
      projectId: null,
    });
  });

  it("shows the API's sentence for a known conflict code, and the fallback otherwise (task 064a, Q8)", () => {
    vi.mocked(mutations.useCreateTask).mockReturnValue({
      mutate,
      isPending: false,
      isError: true,
      error: Object.assign(new Error("quota"), { code: "task_quota", status: 409 }),
    } as unknown as ReturnType<typeof mutations.useCreateTask>);
    const { unmount } = renderNewTask("/new?capability=evidence_search");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "You have reached your usage quota of tasks. Contact your Policy Atlas administrator to request more.",
    );
    unmount();

    vi.mocked(mutations.useCreateTask).mockReturnValue({
      mutate,
      isPending: false,
      isError: true,
      error: Object.assign(new Error("boom"), { status: 500 }),
    } as unknown as ReturnType<typeof mutations.useCreateTask>);
    renderNewTask("/new?capability=evidence_search");
    expect(screen.getByRole("alert")).toHaveTextContent("couldn't be started. Try again.");
  });

  it("states the Enter / Shift+Enter key hint", () => {
    renderNewTask("/new?capability=evidence_search");
    expect(screen.getByText(/Shift\+Enter/)).toBeInTheDocument();
  });
});

describe("NewTaskView — project selector", () => {
  // Owner, round 13: a reader with no project never saw the field.
  it.each(["evidence_search", "options_scoping"])(
    "shows the Project field on %s with no projects: None, then New project…",
    async (key) => {
      const user = userEvent.setup();
      renderNewTask(`/new?capability=${key}`);
      const project = screen.getByRole("combobox", { name: "Project" });
      expect(project).toHaveTextContent("None");
      await user.click(project);
      expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual(["None", "New project…"]);
    },
  );

  it("offers the project selector when a project exists, and passes the choice to mutate", async () => {
    const user = userEvent.setup();
    vi.mocked(queries.useProjects).mockReturnValue(
      {
        data: {
          data: [
            {
              project_id: "project-1",
              name: "Housing",
              description: null,
              created_at: "2026-01-01T00:00:00Z",
              task_count: 0,
              is_owner: true,
            },
          ],
        },
      } as unknown as ReturnType<typeof queries.useProjects>,
    );
    renderNewTask("/new?capability=evidence_search");

    await user.click(screen.getByRole("combobox", { name: "Project" }));
    await user.click(screen.getByRole("option", { name: "Housing" }));
    await user.type(screen.getByLabelText("Your question"), "A question");
    await user.click(screen.getByRole("button", { name: "Start" }));

    expect(mutate).toHaveBeenCalledOnce();
    expect(mutate.mock.calls[0][0]).toMatchObject({
      question: "A question",
      projectId: "project-1",
    });
  });

  it("offers a colleague-owned, org-visible project — colleague assignment (owner ruling 2026-08-27)", async () => {
    const user = userEvent.setup();
    vi.mocked(queries.useProjects).mockReturnValue(
      {
        data: {
          data: [
            {
              project_id: "project-1",
              name: "Housing",
              description: null,
              created_at: "2026-01-01T00:00:00Z",
              task_count: 0,
              is_owner: true,
            },
            {
              project_id: "project-2",
              name: "A colleague's project",
              description: null,
              created_at: "2026-01-01T00:00:00Z",
              task_count: 0,
              is_owner: false,
            },
          ],
        },
      } as unknown as ReturnType<typeof queries.useProjects>,
    );
    renderNewTask("/new?capability=evidence_search");
    await user.click(screen.getByRole("combobox", { name: "Project" }));
    expect(screen.getByRole("option", { name: "A colleague's project" })).toBeInTheDocument();
  });

  // Task 044: the second selectable kind. Same form shape (question, project
  // and the search to start from), one create request, and the capability
  // travels in it.
  it("moves to the question step when Options scoping is picked", async () => {
    const user = userEvent.setup();
    renderNewTask();
    await user.click(screen.getByRole("button", { name: /Options scoping/ }));
    expect(
      screen.getByRole("heading", { name: "What are you trying to change?" }),
    ).toBeInTheDocument();
  });

  it.each([
    ["evidence_search", "What do you need evidence on?", "Evidence search"],
    ["options_scoping", "What are you trying to change?", "Options scoping"],
  ])("opens the %s question on its heading, with no capability line above it", (key, heading, name) => {
    renderNewTask(`/new?capability=${key}`);
    const title = screen.getByRole("heading", { name: heading });
    expect(title.previousElementSibling).toBeNull();
    expect(screen.queryByText(name)).toBeNull();
  });

  it("reads 'Prepare plan' on the scoping form, not the ES's 'Start'", () => {
    renderNewTask("/new?capability=options_scoping");
    expect(screen.getByRole("button", { name: "Prepare plan" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start" })).not.toBeInTheDocument();
  });

  it("creates a scoping task with one request carrying its capability", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=options_scoping");
    await user.type(
      screen.getByLabelText("Your question"),
      "How do we cut the number of young people not in work or study?",
    );
    await user.click(screen.getByRole("button", { name: "Prepare plan" }));
    expect(mutate).toHaveBeenCalledTimes(1);
    expect(mutate.mock.calls[0][0]).toEqual({
      question: "How do we cut the number of young people not in work or study?",
      projectId: null,
      capability: "options_scoping",
      fromTaskIds: [],
    });
  });

  it("falls back to the picker for a capability that cannot be created", () => {
    renderNewTask("/new?capability=map_stakeholders");
    expect(screen.getByText("Options scoping")).toBeInTheDocument();
    expect(screen.queryByLabelText("Your question")).not.toBeInTheDocument();
  });

  it("keeps the project selector when every project is colleague-owned", () => {
    vi.mocked(queries.useProjects).mockReturnValue(
      {
        data: {
          data: [
            {
              project_id: "project-2",
              name: "A colleague's project",
              description: null,
              created_at: "2026-01-01T00:00:00Z",
              task_count: 0,
              is_owner: false,
            },
          ],
        },
      } as unknown as ReturnType<typeof queries.useProjects>,
    );
    renderNewTask("/new?capability=evidence_search");
    expect(screen.getByRole("combobox", { name: "Project" })).toBeInTheDocument();
  });
});

// Owner, round 13 (item 6): user testing found "Starts from" unclear. Two
// plain optional fields replace it, each a label and one Body Grey sentence:
// "Project" on both capabilities, and on options scoping "Evidence search to
// start from", both the app's dropdown with "None" first and chosen.
describe("NewTaskView — the optional fields (rounds 13 and 14)", () => {
  const PROJECTS = [
    { project_id: "project-1", name: "Housing", description: null, created_at: "2026-01-01T00:00:00Z", task_count: 1, is_owner: true },
    { project_id: "project-2", name: "Child health", description: null, created_at: "2026-01-01T00:00:00Z", task_count: 1, is_owner: true },
  ];
  const done = { status: "succeeded" };
  const SEARCHES = [
    { task_id: "es-1", name: "Childhood obesity", capability: "evidence_search", is_owner: true, project_ids: ["project-2"], latest_run: done },
    { task_id: "es-2", name: "Housing supply", capability: "evidence_search", is_owner: true, project_ids: ["project-1"], latest_run: done },
    // Round 14: a search in no project is offered too.
    { task_id: "es-4", name: "In no project", capability: "evidence_search", is_owner: true, project_ids: [], latest_run: done },
    // Not offered: unfinished, a colleague's, or not an Evidence search.
    { task_id: "es-3", name: "Still running", capability: "evidence_search", is_owner: true, project_ids: [], latest_run: { status: "running" } },
    { task_id: "es-5", name: "A colleague's search", capability: "evidence_search", is_owner: false, project_ids: [], latest_run: done },
    { task_id: "os-1", name: "A scoping task", capability: "options_scoping", is_owner: true, project_ids: [], latest_run: done },
  ];
  const project = () => screen.getByRole("combobox", { name: "Project" });
  const from = () => screen.getByRole("button", { name: /^Evidence search to start from:/ });

  beforeEach(() => {
    vi.mocked(queries.useProjects).mockReturnValue(
      { data: { data: PROJECTS } } as unknown as ReturnType<typeof queries.useProjects>,
    );
    vi.mocked(queries.useTasks).mockReturnValue(
      { data: { data: SEARCHES } } as unknown as ReturnType<typeof queries.useTasks>,
    );
  });

  it("gives the Evidence search the Project field alone, its help line without 'later too'", () => {
    renderNewTask("/new?capability=evidence_search");
    expect(project()).toHaveTextContent("None");
    expect(screen.getByText(/^Add this task to a project\.$/)).toBeInTheDocument();
    expect(screen.queryByText(/later too/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Evidence search to start from/ })).not.toBeInTheDocument();
  });

  it("puts the primary alone on the last row, after the fields", () => {
    const { container } = renderNewTask("/new?capability=options_scoping");
    const primary = screen.getByRole("button", { name: "Prepare plan" });
    const row = primary.parentElement as HTMLElement;
    expect(row.children).toHaveLength(1);
    // Nothing after it in the form, and not inside the question's box.
    expect(row.nextElementSibling).toBeNull();
    expect(container.querySelector("form")?.lastElementChild).toBe(row);
    expect(screen.getByLabelText("Your question").parentElement).not.toContainElement(primary);
    // Its one help line.
    expect(
      screen.getByText(
        /^Optional\. Start from a completed evidence search in the same project to draw from its sources and report\.$/,
      ),
    ).toBeInTheDocument();
  });

  // Owner, round 14: with no project (or a new one not yet created) the
  // field is disabled and says why; a project enables it.
  it("is disabled, reading Choose a project first, until a project is chosen", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=options_scoping");
    const trigger = screen.getByRole("button", { name: /^Evidence search to start from:/ });
    expect(trigger).toBeDisabled();
    expect(trigger).toHaveTextContent(/^Choose a project first$/);
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "Housing" }));
    expect(from()).toBeEnabled();
    expect(from()).toHaveTextContent(/^None$/);
  });

  it("goes back to disabled while a new project is being named", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=options_scoping&project=project-1");
    expect(from()).toBeEnabled();
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "New project…" }));
    expect(screen.getByRole("button", { name: /^Evidence search to start from:/ })).toBeDisabled();
  });

  it("with a project chosen, lists only that project's finished searches", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=options_scoping&project=project-1");
    await user.click(from());
    expect(screen.getAllByRole("checkbox").map((box) => box.textContent)).toEqual(["Housing supply"]);
  });

  it("sends the picks without touching Project, and clears picks a new project does not hold", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=options_scoping&project=project-2");
    await user.click(from());
    await user.click(screen.getByRole("checkbox", { name: "Childhood obesity" }));
    await user.keyboard("{Escape}");
    expect(from()).toHaveTextContent("Childhood obesity");
    expect(project()).toHaveTextContent("Child health");
    // The chosen one as a removable chip under the trigger.
    expect(screen.getByRole("button", { name: "Remove Childhood obesity" })).toBeInTheDocument();
    // Another project does not hold it: the pick clears.
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "Housing" }));
    expect(from()).toHaveTextContent("None");
    await user.click(from());
    await user.click(screen.getByRole("checkbox", { name: "Housing supply" }));
    await user.keyboard("{Escape}");
    await user.type(screen.getByLabelText("Your question"), "How do we build more homes?");
    await user.click(screen.getByRole("button", { name: "Prepare plan" }));
    expect(mutate.mock.calls[0][0]).toEqual({
      question: "How do we build more homes?",
      projectId: "project-1",
      capability: "options_scoping",
      fromTaskIds: ["es-2"],
    });
  });

  it("clears the picks when the project goes back to None, and sends none", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=options_scoping&project=project-1");
    await user.click(from());
    await user.click(screen.getByRole("checkbox", { name: "Housing supply" }));
    await user.keyboard("{Escape}");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "None" }));
    expect(screen.getByRole("button", { name: /^Evidence search to start from:/ })).toHaveTextContent(
      "Choose a project first",
    );
    await user.type(screen.getByLabelText("Your question"), "What would help?");
    await user.click(screen.getByRole("button", { name: "Prepare plan" }));
    expect(mutate.mock.calls[0][0]).toMatchObject({ projectId: null, fromTaskIds: [] });
  });

  it("sends no project when None is chosen", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search&project=project-1");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "None" }));
    await user.type(screen.getByLabelText("Your question"), "A question");
    await user.click(screen.getByRole("button", { name: "Start" }));
    expect(mutate.mock.calls[0][0]).toMatchObject({ projectId: null });
  });
});

describe("NewTaskView — New project… (round 13)", () => {
  const PROJECTS = [
    { project_id: "project-1", name: "Housing", description: null, created_at: "2026-01-01T00:00:00Z", task_count: 1, is_owner: true },
  ];
  const project = () => screen.getByRole("combobox", { name: "Project" });

  beforeEach(() => {
    vi.mocked(queries.useProjects).mockReturnValue(
      { data: { data: PROJECTS } } as unknown as ReturnType<typeof queries.useProjects>,
    );
  });

  it("lists None, the reader's projects, then New project…", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    await user.click(project());
    expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
      "None",
      "Housing",
      "New project…",
    ]);
  });

  it("opens a focused name field, creates the project, then the task in it", async () => {
    createProject.mockImplementation((_body: unknown, options: { onSuccess: (project: { project_id: string }) => void }) =>
      options.onSuccess({ project_id: "project-new" }),
    );
    const user = userEvent.setup();
    renderNewTask("/new?capability=options_scoping");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "New project…" }));
    const name = screen.getByRole("textbox", { name: "New project name" });
    expect(name).toHaveFocus();
    await user.type(name, "Coastal towns");
    await user.type(screen.getByLabelText("Your question"), "What would help coastal towns?");
    await user.click(screen.getByRole("button", { name: "Prepare plan" }));
    expect(createProject).toHaveBeenCalledWith({ name: "Coastal towns" }, expect.anything());
    expect(mutate).toHaveBeenCalledTimes(1);
    expect(mutate.mock.calls[0][0]).toEqual({
      question: "What would help coastal towns?",
      projectId: "project-new",
      capability: "options_scoping",
      fromTaskIds: [],
    });
  });

  it("creates no task when a named project cannot be made on Start, and says so", async () => {
    createProject.mockImplementation((_body: unknown, options: { onError: () => void }) => options.onError());
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "New project…" }));
    await user.type(screen.getByRole("textbox", { name: "New project name" }), "Coastal towns");
    await user.type(screen.getByLabelText("Your question"), "A question");
    await user.click(screen.getByRole("button", { name: "Start" }));
    expect(mutate).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent("The project couldn't be created. Try again.");
  });

  // Owner, round 13: typing a name did nothing until the task was made.
  // "Create" (or Enter) makes the project at once and chooses it.
  it("makes the project on Create and chooses it, closing the field; the task then goes in it", async () => {
    createProject.mockImplementation(
      (_body: unknown, options: { onSuccess: (project: { project_id: string; name: string }) => void }) =>
        options.onSuccess({ project_id: "project-new", name: "Coastal towns" }),
    );
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "New project…" }));
    expect(screen.getByRole("button", { name: "Create" })).toBeDisabled();
    await user.type(screen.getByRole("textbox", { name: "New project name" }), "Coastal towns");
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(createProject).toHaveBeenCalledWith({ name: "Coastal towns" }, expect.anything());
    expect(screen.queryByRole("textbox", { name: "New project name" })).not.toBeInTheDocument();
    // Chosen at once, before the projects' refetch lists it.
    expect(project()).toHaveTextContent("Coastal towns");
    await waitFor(() => expect(project()).toHaveFocus());
    await user.type(screen.getByLabelText("Your question"), "A question");
    await user.click(screen.getByRole("button", { name: "Start" }));
    expect(createProject).toHaveBeenCalledTimes(1);
    expect(mutate.mock.calls[0][0]).toMatchObject({ projectId: "project-new" });
  });

  it("makes the project on Enter in the name, without starting the task", async () => {
    createProject.mockImplementation(
      (_body: unknown, options: { onSuccess: (project: { project_id: string; name: string }) => void }) =>
        options.onSuccess({ project_id: "project-new", name: "Coastal towns" }),
    );
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    await user.type(screen.getByLabelText("Your question"), "A question");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "New project…" }));
    await user.type(screen.getByRole("textbox", { name: "New project name" }), "Coastal towns{Enter}");
    expect(createProject).toHaveBeenCalledTimes(1);
    expect(mutate).not.toHaveBeenCalled();
    expect(project()).toHaveTextContent("Coastal towns");
  });

  it("keeps the name and says so under the field when Create fails", async () => {
    createProject.mockImplementation((_body: unknown, options: { onError: () => void }) => options.onError());
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "New project…" }));
    const name = screen.getByRole("textbox", { name: "New project name" });
    await user.type(name, "Coastal towns");
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/^The project couldn't be created\. Try again\.$/);
    expect(name).toHaveValue("Coastal towns");
    expect(name).toHaveAttribute("aria-invalid", "true");
  });

  it("reads a blank name as None", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "New project…" }));
    await user.type(screen.getByLabelText("Your question"), "A question");
    await user.click(screen.getByRole("button", { name: "Start" }));
    expect(createProject).not.toHaveBeenCalled();
    expect(mutate.mock.calls[0][0]).toMatchObject({ projectId: null });
  });

  it("swaps the dropdown for the name, with Create and Cancel beside it; Cancel brings back None", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "New project…" }));
    expect(screen.queryByRole("combobox", { name: "Project" })).not.toBeInTheDocument();
    const name = screen.getByRole("textbox", { name: "New project name" });
    expect(name.parentElement).toContainElement(screen.getByRole("button", { name: "Create" }));
    expect(name.parentElement).toContainElement(screen.getByRole("button", { name: "Cancel" }));
    await user.type(name, "Coastal");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("textbox", { name: "New project name" })).not.toBeInTheDocument();
    expect(project()).toHaveTextContent("None");
    expect(createProject).not.toHaveBeenCalled();
  });

  it("leaves the name field on Escape, back to None with focus on the dropdown", async () => {
    const user = userEvent.setup();
    renderNewTask("/new?capability=evidence_search");
    await user.click(project());
    await user.click(screen.getByRole("option", { name: "New project…" }));
    await user.type(screen.getByRole("textbox", { name: "New project name" }), "Coastal{Escape}");
    expect(screen.queryByRole("textbox", { name: "New project name" })).not.toBeInTheDocument();
    expect(project()).toHaveTextContent("None");
    await waitFor(() => expect(project()).toHaveFocus());
  });
});

describe("NewTaskView — Labs", () => {
  it("offers the Policy Agent box and the three Labs kinds only when Labs is on", () => {
    const off = renderNewTask();
    expect(screen.queryByLabelText("Message the Policy Agent")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Critical review/ })).not.toBeInTheDocument();
    expect(screen.getByText("Mapping stakeholders")).toBeInTheDocument();
    off.unmount();

    mockMe(ALL_ON, true);
    renderNewTask();
    expect(screen.getByLabelText("Message the Policy Agent")).toHaveAttribute(
      "placeholder",
      "Tell the Policy Agent what you want to do, in your own words.",
    );
    expect(screen.getByText("Choose a capability")).toBeInTheDocument();
    for (const name of ["Critical review", "Stakeholder mapping", "Value for money"]) {
      expect(screen.getByRole("button", { name: new RegExp(name) })).toBeInTheDocument();
    }
    expect(screen.queryByText("Mapping stakeholders")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Costing a reading scheme" })).toHaveAttribute("href", "/chats/ch_1");
  });

  it("fills the form in from the URL: the question and a context task", () => {
    mockMe(ALL_ON, true);
    vi.mocked(queries.useTasks).mockReturnValue({
      data: {
        data: [
          {
            task_id: "toc-1",
            name: "Reception oral language theory",
            capability: "theory_of_change",
            is_owner: true,
            latest_run: { status: "succeeded" },
          },
        ],
      },
    } as unknown as ReturnType<typeof queries.useTasks>);
    renderNewTask("/new?capability=value_for_money&question=Oral%20language%20programme&from=toc-1");
    expect(screen.getByRole("heading", { name: "Which intervention should be costed?" })).toBeInTheDocument();
    expect(screen.getByLabelText("Your question")).toHaveValue("Oral language programme");
    expect(screen.getByRole("button", { name: "Context: Reception oral language theory" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Draft model" }));
    expect(mutate).toHaveBeenCalledWith(
      expect.objectContaining({ capability: "value_for_money", fromTaskIds: ["toc-1"] }),
      expect.anything(),
    );
  });

  it("sends the URL's option with its context task, and drops it once no context task is left", async () => {
    const user = userEvent.setup();
    mockMe(ALL_ON, true);
    vi.mocked(queries.useTasks).mockReturnValue({
      data: {
        data: [
          { task_id: "os-1", name: "NEET options", capability: "options_scoping", is_owner: true, latest_run: { status: "succeeded" } },
        ],
      },
    } as unknown as ReturnType<typeof queries.useTasks>);
    const first = renderNewTask("/new?capability=value_for_money&question=Mentoring&from=os-1&option=opt-1");
    fireEvent.click(screen.getByRole("button", { name: "Draft model" }));
    expect(mutate).toHaveBeenLastCalledWith(
      expect.objectContaining({ fromTaskIds: ["os-1"], fromOptionId: "opt-1" }),
      expect.anything(),
    );
    first.unmount();

    renderNewTask("/new?capability=value_for_money&question=Mentoring&from=os-1&option=opt-1");
    await user.click(screen.getByRole("button", { name: "Context: NEET options" }));
    await user.click(screen.getByRole("checkbox", { name: /NEET options/ }));
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Draft model" }));
    expect(mutate).toHaveBeenLastCalledWith(
      expect.objectContaining({ fromTaskIds: [], fromOptionId: undefined }),
      expect.anything(),
    );
  });

  it("offers a theory of change the reader's finished tasks as context, the URL's one picked, and sends the picks", async () => {
    const user = userEvent.setup();
    vi.mocked(queries.useTasks).mockReturnValue({
      data: {
        data: [
          { task_id: "es-1", name: "Task es-1", capability: "evidence_search", is_owner: true, latest_run: { status: "succeeded" } },
          { task_id: "os-1", name: "Task os-1", capability: "options_scoping", is_owner: true, latest_run: { status: "succeeded" } },
        ],
      },
    } as unknown as ReturnType<typeof queries.useTasks>);
    renderNewTask("/new?capability=theory_of_change&question=Mentoring%20for%20NEET%20young%20people&from=os-1");
    expect(screen.getByText("Context (optional)")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Context: Task os-1" }));
    await user.click(screen.getByRole("checkbox", { name: /Task es-1/ }));
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Start" }));
    expect(mutate).toHaveBeenCalledWith(
      expect.objectContaining({ capability: "theory_of_change", fromTaskIds: ["os-1", "es-1"] }),
      expect.anything(),
    );
  });

  it("starts a Labs kind from its question alone, offering the reader's finished tasks of any kind as context", async () => {
    const user = userEvent.setup();
    mockMe(ALL_ON, true);
    const task = (task_id: string, capability: string, status: string, is_owner = true) => ({
      task_id,
      name: `Task ${task_id}`,
      capability,
      is_owner,
      latest_run: { status },
    });
    vi.mocked(queries.useTasks).mockReturnValue({
      data: {
        data: [
          task("es-1", "evidence_search", "succeeded"),
          task("toc-1", "theory_of_change", "succeeded"),
          task("es-2", "evidence_search", "running"),
          task("es-3", "evidence_search", "succeeded", false),
        ],
      },
    } as unknown as ReturnType<typeof queries.useTasks>);
    renderNewTask("/new?capability=stakeholder_mapping");

    const start = screen.getByRole("button", { name: "Find experts" });
    expect(start).toBeDisabled();
    await user.type(screen.getByLabelText("Your question"), "Early language");
    expect(start).toBeEnabled();

    await user.click(screen.getByRole("button", { name: "Context: None" }));
    expect(screen.getByRole("checkbox", { name: /Task es-1/ })).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Task toc-1/ })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: /Task es-2/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: /Task es-3/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: /Task toc-1/ }));
    await user.keyboard("{Escape}");

    await user.click(start);
    expect(mutate).toHaveBeenCalledWith(
      expect.objectContaining({ capability: "stakeholder_mapping", question: "Early language", fromTaskIds: ["toc-1"] }),
      expect.anything(),
    );
  });
});
