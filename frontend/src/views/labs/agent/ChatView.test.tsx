import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ChatView, startedTasks } from "./ChatView";

const setEdits = vi.fn();

const SUGGESTION = {
  id: "m_2",
  kind: "message",
  created_at: "2026-12-01T09:00:00Z",
  payload: {
    role: "tool",
    operation: "suggest_task",
    suggestion: {
      capability: "value_for_money",
      question: "Oral language programme",
      from_task_ids: ["toc-1", "toc-2"],
      project_id: "proj_1",
    },
  },
};

const BASE_MESSAGES = [
  { id: "m_1", kind: "message", created_at: "2026-12-01T08:59:00Z", payload: { role: "user", text: "Is our reading scheme worth it?" } },
  SUGGESTION,
  {
    id: "m_3",
    kind: "message",
    created_at: "2026-12-01T09:00:01Z",
    payload: {
      role: "assistant",
      text: "**Both** fit:\n\n- First the [costs](/tasks/t_new)\n- Second the theory\n\n| Option | Cost |\n|---|---|\n| Reading scheme | £6m |",
    },
  },
];

/** The theory task, started before the suggestion: never the suggestion's. */
const THEORY = { task_id: "t_old", name: "Reading scheme theory", capability: "theory_of_change", question: "How does it work?", created_at: "2026-11-30T10:00:00Z" };

let tasks: Record<string, unknown>[] = [];
let messages: Record<string, unknown>[] = [];

const api = vi.hoisted(() => ({
  create: vi.fn(() => Promise.resolve({ task_id: "t_new" })),
  post: vi.fn(() => Promise.resolve({ data: {} })),
  ops: [] as [string, string, unknown][],
  opSettled: null as { onError?: () => void } | null,
  opError: null as Error | null,
}));

vi.mock("../../../api/queries", () => ({
  useTasks: () => ({ data: { data: tasks } }),
  useApiClient: () => ({ POST: api.post }),
}));

vi.mock("../../../api/mutations", () => ({
  useCreateTask: () => ({ mutateAsync: api.create }),
}));

/** The cost-benefit model a proposal changes, and the proposal waiting on it. */
const MODEL_ROW = {
  id: "vm_1",
  kind: "value_model",
  payload: {
    title: "Reading scheme costs",
    parameters: [{ id: "take_up", label: "Share of schools that take part", value: 0.6, low: 0.4, high: 0.8, unit: "share" }],
  },
};
const PROPOSAL = {
  id: "p_9",
  kind: "proposal",
  status: "pending",
  payload: {
    operation: "vfm.update",
    input: { id: "vm_1", expected_revision: 1, patch: [{ id: "take_up", value: 0.9, assumption: "Most schools in the pilot signed up." }] },
  },
};

vi.mock("../labsApi", async (original) => ({
  ...(await original<typeof import("../labsApi")>()),
  useLabsProgress: () => ({ runs: [], updates: [] }),
  useLabsObject: (_taskId: string, id: string) => ({ data: id === PROPOSAL.id ? PROPOSAL : undefined }),
  useLabsObjects: (_taskId: string, kind: string) => ({ data: kind === "value_model" ? [MODEL_ROW] : [] }),
  useLabsOp: (taskId: string, name: string) => ({
    mutate: (args: unknown, options?: { onError?: () => void }) => {
      api.ops.push([taskId, name, args]);
      api.opSettled = options ?? null;
    },
    isPending: false,
    error: api.opError,
  }),
}));

vi.mock("./homeChats", () => ({
  CHAT_LABEL: "Policy Agent chat",
  homeChatKeys: { one: (chatId: string) => ["labs", "chats", chatId] },
  useSetHomeChatEdits: () => ({ mutate: setEdits, isPending: false, error: null }),
  useHomeChat: () => ({
    isPending: false,
    isError: false,
    data: {
      chat: { id: "ch_1", kind: "chat", title: "Costing a reading scheme", payload: { edits: "auto", project_id: "proj_1" } },
      messages,
      runs: [{ id: "r_1", kind: "run", status: "succeeded", payload: {} }],
    },
  }),
  useSendHomeChat: () => ({ mutate: vi.fn(), isPending: false, error: null }),
}));

function renderView() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/chats/ch_1"]}>
        <Routes>
          <Route path="/chats/:chatId" element={<ChatView />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/** The project's cost-benefit model, started from the suggestion, its work in the given state. */
const costs = (labsStatus: string) => ({
  task_id: "t_new",
  name: "Reading scheme costs",
  capability: "value_for_money",
  question: "Oral language programme",
  created_at: "2026-12-02T10:00:00Z",
  labs_status: labsStatus,
});

beforeEach(() => {
  vi.clearAllMocks();
  api.ops = [];
  api.opSettled = null;
  api.opError = null;
  tasks = [THEORY];
  messages = BASE_MESSAGES;
});

describe("ChatView", () => {
  it("shows the chat's edits mode and sets it back to accepting each edit", () => {
    renderView();
    expect(screen.getByRole("button", { name: "Auto" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Review edits" }));

    expect(setEdits).toHaveBeenCalledWith("accept");
  });

  it("starts a suggested Labs task in place, from the suggestion's question and context, and stays in the chat", async () => {
    renderView();

    expect(screen.getByRole("heading", { name: "Costing a reading scheme" })).toBeInTheDocument();
    expect(screen.getByText("Oral language programme")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start value for money" }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith("/api/v1/tasks/{task_id}/labs/operations/{name}", {
        params: { path: { task_id: "t_new", name: "vfm.draft" } },
        body: {},
      }),
    );
    expect(api.create).toHaveBeenCalledWith({
      question: "Oral language programme",
      projectId: "proj_1",
      capability: "value_for_money",
      fromTaskIds: ["toc-1", "toc-2"],
      fromOptionId: undefined,
    });
    expect(screen.getByRole("heading", { name: "Costing a reading scheme" })).toBeInTheDocument();
  });

  it("starts a suggested Task Agent task in place, sending its question as the opening turn, and stays in the chat", async () => {
    messages = [{ ...SUGGESTION, payload: { ...SUGGESTION.payload, suggestion: { ...SUGGESTION.payload.suggestion, capability: "options_scoping" } } }];
    renderView();
    fireEvent.click(screen.getByRole("button", { name: "Start options scoping" }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith("/api/v1/tasks/{task_id}/task-agent-turns", {
        params: { path: { task_id: "t_new" } },
        body: { message: "Oral language programme", client_turn_id: expect.any(String) },
      }),
    );
    expect(api.create).toHaveBeenCalledWith({
      question: "Oral language programme",
      projectId: "proj_1",
      capability: "options_scoping",
      fromTaskIds: ["toc-1", "toc-2"],
      fromOptionId: undefined,
    });
    expect(screen.getByRole("heading", { name: "Costing a reading scheme" })).toBeInTheDocument();
  });

  it("shows a cost-benefit model change the agent proposed, each number from its value now to the new one, and accepts it on its task", () => {
    messages = [
      ...BASE_MESSAGES,
      {
        id: "m_5",
        kind: "message",
        created_at: "2026-12-02T11:00:00Z",
        payload: { role: "tool", operation: "vfm.update", arguments: { task_id: "t_new" }, touched: { id: "p_9", kind: "proposal" } },
      },
    ];
    renderView();

    expect(screen.getByText("Proposed change to this cost-benefit model")).toBeInTheDocument();
    const row = screen.getByText("Share of schools that take part").closest("li") as HTMLElement;
    expect(row).toHaveTextContent("60% → 90%");
    expect(row).toHaveTextContent("Our assumption. Most schools in the pilot signed up.");
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(api.ops).toContainEqual(["t_new", "accept_proposal", { id: "p_9" }]);
  });

  it("folds a proposal the moment it is accepted, and brings it back with the error if the server refuses", () => {
    messages = [
      ...BASE_MESSAGES,
      {
        id: "m_5",
        kind: "message",
        created_at: "2026-12-02T11:00:00Z",
        payload: { role: "tool", operation: "vfm.update", arguments: { task_id: "t_new" }, touched: { id: "p_9", kind: "proposal" } },
      },
    ];
    renderView();
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));

    expect(screen.queryByText("Proposed change to this cost-benefit model")).not.toBeInTheDocument();
    expect(screen.getByText("vfm.update").closest("p")).toHaveTextContent("proposal p_9 · accepted");

    api.opError = new Error("The model changed since this was proposed.");
    act(() => api.opSettled?.onError?.());
    expect(screen.getByRole("button", { name: "Accept" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("The model changed since this was proposed.");
  });

  it("says a suggestion's task is in progress, with the way to the task, once it is started", () => {
    tasks = [THEORY, costs("running")];
    renderView();

    expect(screen.queryByRole("link", { name: "Start value for money" })).not.toBeInTheDocument();
    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the task" })).toHaveAttribute("href", "/tasks/t_new");
  });

  it("says a suggestion's task is ready, with the way to its result, once it finishes", () => {
    tasks = [THEORY, costs("succeeded")];
    renderView();

    expect(screen.queryByRole("link", { name: "Start value for money" })).not.toBeInTheDocument();
    expect(screen.getByText("Cost-benefit model ready")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Read it →" })).toHaveAttribute("href", "/tasks/t_new/result");
  });

  it("shows a task's start and finish in the thread, in order, each linking to the task", () => {
    tasks = [THEORY, costs("succeeded")];
    const event = (id: string, at: string, kind: string, text: string) => ({
      id,
      kind: "message",
      created_at: at,
      payload: { role: "event", event: kind, text, task_id: "t_new", name: "Reading scheme costs", capability: "value_for_money" },
    });
    messages = [
      ...BASE_MESSAGES,
      event("e_1", "2026-12-02T10:00:01Z", "task_started", "Started: Reading scheme costs"),
      event("e_2", "2026-12-02T10:05:00Z", "task_ready", "Ready: Reading scheme costs"),
    ];
    renderView();

    const thread = screen.getByRole("list", { name: "Messages" });
    const started = within(thread).getByText("Started value for money:").closest("li") as HTMLElement;
    const ready = within(thread).getByText("Cost-benefit model ready:").closest("li") as HTMLElement;
    expect(started.compareDocumentPosition(ready) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(started).getByRole("link", { name: "Reading scheme costs" })).toHaveAttribute("href", "/tasks/t_new");
    expect(within(ready).getByRole("link", { name: "Reading scheme costs" })).toHaveAttribute("href", "/tasks/t_new");
    expect(within(ready).getByRole("link", { name: "Read it →" })).toHaveAttribute("href", "/tasks/t_new/result");
  });

  it("names the operation a tool step used", () => {
    messages = [
      ...BASE_MESSAGES,
      { id: "m_4", kind: "message", created_at: "2026-12-01T09:00:02Z", payload: { role: "tool", operation: "list_tasks" } },
    ];
    renderView();

    expect(screen.getByText("list_tasks").closest("p")).toHaveTextContent("Used list_tasks");
  });

  it("draws the agent's Markdown answer: bold, a list, a link inside the app and a table", () => {
    renderView();

    expect(screen.getByText("Both").tagName).toBe("STRONG");
    const list = screen.getByText("Second the theory").closest("ul");
    expect(within(list as HTMLElement).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByRole("link", { name: "costs" })).toHaveAttribute("href", "/tasks/t_new");
    const table = screen.getByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Cost" })).toBeInTheDocument();
    expect(within(table).getByRole("cell", { name: "£6m" })).toBeInTheDocument();
  });

  it("lists the tasks started from the chat, newest first, each linking to its task", () => {
    tasks = [THEORY, costs("running")];
    renderView();

    const list = screen.getByRole("region", { name: "Tasks from this chat" });
    const links = within(list).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual(["Reading scheme costs", "Reading scheme theory", "Open the project"]);
    expect(links[0]).toHaveAttribute("href", "/tasks/t_new");
    expect(links[2]).toHaveAttribute("href", "/projects/proj_1");
  });

  describe("an evidence search suggested twice", () => {
    const user = (id: string, at: string) => ({ id, kind: "message", created_at: at, payload: { role: "user", text: "And for older children?" } });
    const search = (id: string, at: string, question: string) => ({
      id,
      kind: "message",
      created_at: at,
      payload: { role: "tool", operation: "suggest_task", suggestion: { capability: "evidence_search", question } },
    });
    const newer = { task_id: "t_b", name: "Older children", capability: "evidence_search", question: "Older children", created_at: "2026-12-01T10:10:00Z", labs_status: "running" };

    it("replaces the older suggestion with the newer one's task when the person wrote between the two", () => {
      messages = [user("u_1", "2026-12-01T09:00:00Z"), search("s_a", "2026-12-01T09:01:00Z", "Younger children"), user("u_2", "2026-12-01T10:00:00Z"), search("s_b", "2026-12-01T10:01:00Z", "Older children")];
      tasks = [newer];
      renderView();

      expect(screen.queryByRole("button", { name: /^Start/ })).not.toBeInTheDocument();
      const older = screen.getByText("Younger children").closest("div") as HTMLElement;
      expect(older).toHaveTextContent("Replaced by a newer suggestion");
      expect(within(older).getByRole("link", { name: "Open the task" })).toHaveAttribute("href", "/tasks/t_b");
    });

    it("keeps both startable when the agent offered them in one turn", () => {
      messages = [user("u_1", "2026-12-01T09:00:00Z"), search("s_a", "2026-12-01T09:01:00Z", "Younger children"), search("s_b", "2026-12-01T09:01:01Z", "Older children")];
      tasks = [newer];
      renderView();

      expect(screen.getByRole("button", { name: /^Start/ })).toBeEnabled();
      expect(screen.queryByText("Replaced by a newer suggestion")).not.toBeInTheDocument();
    });
  });

  it("says a suggested Task Agent task is started while it has no status yet", () => {
    messages = [{ ...SUGGESTION, payload: { ...SUGGESTION.payload, suggestion: { ...SUGGESTION.payload.suggestion, capability: "options_scoping" } } }];
    tasks = [{ task_id: "t_new", name: "Reading options", capability: "options_scoping", question: "Oral language programme", created_at: "2026-12-02T10:00:00Z" }];
    renderView();

    expect(screen.getByText("Started")).toBeInTheDocument();
    expect(screen.queryByText("Not started")).not.toBeInTheDocument();
  });

  it("starts a suggestion once, even when the card is drawn again before its task shows", async () => {
    messages = [{ ...SUGGESTION, id: "s_once" }];
    api.create.mockImplementationOnce(() => new Promise<{ task_id: string }>(() => undefined));
    const first = renderView();
    fireEvent.click(screen.getByRole("button", { name: "Start value for money" }));
    first.unmount();
    renderView();

    const button = screen.getByRole("button", { name: "Starting…" });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    await waitFor(() => expect(api.create).toHaveBeenCalledTimes(1));
  });

  it("gives each task to one suggestion, a word-for-word question first, so a repeated suggestion takes no other's task", () => {
    const suggest = (id: string, at: string, question: string) => ({
      id,
      kind: "message",
      created_at: at,
      payload: { role: "tool", operation: "suggest_task", suggestion: { capability: "value_for_money", question } },
    });
    const task = (id: string, at: string, question: string) => ({ task_id: id, capability: "value_for_money", question, created_at: at });
    const found = startedTasks(
      [
        suggest("s_1", "2026-12-01T09:00:00Z", "Housing First"),
        suggest("s_2", "2026-12-01T09:05:00Z", "Housing First"),
        suggest("s_3", "2026-12-01T11:00:00Z", "Rapid rehousing"),
      ] as never,
      [task("t_1", "2026-12-01T09:10:00Z", "Housing First"), task("t_2", "2026-12-01T11:05:00Z", "Rapid rehousing")] as never,
    );

    expect(found.get("s_1")?.task_id).toBe("t_1");
    expect(found.has("s_2")).toBe(false);
    expect(found.get("s_3")?.task_id).toBe("t_2");
  });
});
