import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as queries from "../../../api/queries";
import golden from "../../../../../backend/tests/labs/vfm_golden.json";
import * as labsApi from "../labsApi";
import { appraise, evaluate, type Model } from "./engine";
import { breakEven, money, ValueModelsPanel } from "./ValueModelsPanel";

vi.mock("../../../api/queries", () => ({ useTask: vi.fn() }));
vi.mock("../labsApi", () => ({ useLabsObjects: vi.fn(), useLabsObject: vi.fn(), useLabsOp: vi.fn(), useLabsProgress: vi.fn() }));

const TASK_ID = "11111111-1111-1111-1111-111111111111";
const MODEL = (golden as unknown as { models: Model[] }).models[0];
const ROW = {
  id: "vm_1",
  kind: "value_model",
  title: MODEL.title,
  payload: MODEL,
  revision: 3,
  stale: false,
  depends_on: [],
  created_at: "2026-12-19T10:00:00Z",
  updated_at: "2026-12-19T10:00:00Z",
  created_by_user_id: "u",
  task_id: TASK_ID,
};
const ops: Record<string, ReturnType<typeof vi.fn>> = {};

beforeEach(() => {
  vi.mocked(queries.useTask).mockReturnValue({ data: { capability: "evidence_search" } } as unknown as ReturnType<typeof queries.useTask>);
  vi.mocked(labsApi.useLabsObjects).mockReturnValue({ data: [ROW], isPending: false, isError: false } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
  vi.mocked(labsApi.useLabsProgress).mockReturnValue({ chat: undefined, updates: [], running: false, failed: false, latest: null, runs: [] });
  vi.mocked(labsApi.useLabsOp).mockImplementation((_task, name) => {
    ops[name] ??= vi.fn((_args, options?: { onSuccess?: (out: unknown) => void }) => options?.onSuccess?.({ object: { ...ROW, revision: 4 } }));
    return { mutate: ops[name], isPending: false, error: null } as unknown as ReturnType<typeof labsApi.useLabsOp>;
  });
});

const panelTree = () => (
  <MemoryRouter initialEntries={[`/tasks/${TASK_ID}/labs/value-models`]}>
    <Routes>
      <Route path="/tasks/:taskId/labs/:panel" element={<ValueModelsPanel />} />
    </Routes>
  </MemoryRouter>
);

function renderPanel() {
  render(panelTree());
  return screen.getByRole("region", { name: MODEL.title });
}

function renderEmpty() {
  vi.mocked(labsApi.useLabsObjects).mockReturnValue({ data: [], isPending: false, isError: false } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
  render(
    <MemoryRouter initialEntries={[`/tasks/${TASK_ID}/result`]}>
      <Routes>
        <Route path="/tasks/:taskId/result" element={<ValueModelsPanel />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("ValueModelsPanel", () => {
  it("opens a number below the diagram, recomputes the results as it changes, then saves against the revision read", async () => {
    const detail = renderPanel();
    const npsv = () => within(detail).getByText("Net present social value (NPSV)").nextElementSibling?.firstElementChild?.textContent;
    expect(npsv()).toBe(money(appraise(MODEL, evaluate(MODEL)).npsv));

    fireEvent.click(within(detail).getByRole("button", { name: /^Lifetime value of reaching the expected level at 5: / }));
    const editor = within(detail).getByRole("region", { name: "Lifetime value of reaching the expected level at 5" });
    fireEvent.change(within(editor).getByLabelText("Try a value"), { target: { value: "20000" } });

    const edited = { ...MODEL, parameters: MODEL.parameters.map((p) => (p.id === "value_per_child" ? { ...p, value: 20000 } : p)) };
    await waitFor(() => expect(npsv()).toBe(money(appraise(edited, evaluate(edited)).npsv)));
    await waitFor(() =>
      expect(ops["vfm.update"]).toHaveBeenCalledWith(
        { id: "vm_1", expected_revision: 3, patch: [{ id: "value_per_child", value: 20000 }] },
        expect.anything(),
      ),
    );
  });

  it("says when a number from a publication rests on weak evidence", () => {
    const sourced = MODEL.parameters.find((p) => p.evidence === "sourced")!;
    const payload = { ...MODEL, parameters: MODEL.parameters.map((p) => (p.id === sourced.id ? { ...p, strength: "weak" } : p)) };
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({ data: [{ ...ROW, payload }], isPending: false, isError: false } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
    const detail = renderPanel();

    fireEvent.click(within(detail).getByRole("button", { name: /from a publication, weak evidence/ }));

    expect(within(detail).getByText(/^Weak evidence:/)).toBeInTheDocument();
  });

  it("flags a value outside the plausible range and still saves it", async () => {
    const detail = renderPanel();
    fireEvent.click(within(detail).getByRole("button", { name: /^Lifetime value of reaching the expected level at 5: / }));
    const editor = within(detail).getByRole("region", { name: "Lifetime value of reaching the expected level at 5" });
    // Its place is kept, hidden, while the value is in range.
    expect(within(editor).getByText("Outside the plausible range")).toHaveAttribute("aria-hidden", "true");
    fireEvent.change(within(editor).getByLabelText("Try a value"), { target: { value: "99999" } });

    expect(within(editor).getByText("Outside the plausible range")).not.toHaveAttribute("aria-hidden");
    await waitFor(() =>
      expect(ops["vfm.update"]).toHaveBeenCalledWith(
        expect.objectContaining({ patch: [{ id: "value_per_child", value: 99999 }] }),
        expect.anything(),
      ),
    );
  });

  it("shows a newer stored revision at once when the reader has nothing unsaved", () => {
    const view = render(panelTree());
    const detail = screen.getByRole("region", { name: MODEL.title });
    expect(within(detail).getByRole("button", { name: /^Share of schools that take part: 63%/ })).toBeInTheDocument();

    const accepted = { ...MODEL, parameters: MODEL.parameters.map((p) => (p.id === "school_take_up" ? { ...p, value: 0.9 } : p)) };
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({
      data: [{ ...ROW, revision: 4, payload: accepted }],
      isPending: false,
      isError: false,
    } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
    view.rerender(panelTree());

    expect(within(detail).getByRole("button", { name: /^Share of schools that take part: 90%/ })).toBeInTheDocument();
  });

  it("opens the newest model at once, and with more than one switches to another", () => {
    const older = { ...ROW, id: "vm_0", title: "Earlier draft", payload: { ...MODEL, title: "Earlier draft" } };
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({ data: [ROW, older], isPending: false, isError: false } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
    renderPanel();
    expect(screen.getByRole("heading", { level: 1, name: MODEL.title })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Earlier draft" }));
    expect(screen.getByRole("region", { name: "Earlier draft" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: MODEL.title })).not.toBeInTheDocument();
  });

  it("while the first draft runs, shows the run's latest update in place of the model", () => {
    vi.mocked(labsApi.useLabsProgress).mockReturnValue({
      chat: undefined,
      updates: [],
      running: true,
      failed: false,
      latest: "Sketched a chain of 5 steps. Now filling in the numbers.",
      runs: [],
    });
    renderEmpty();

    expect(screen.getByRole("status")).toHaveTextContent("Sketched a chain of 5 steps. Now filling in the numbers.");
    expect(screen.queryByText(/No cost-benefit model yet/)).not.toBeInTheDocument();
  });

  it("with no model after a failed draft, points to the Policy Agent", () => {
    vi.mocked(labsApi.useLabsProgress).mockReturnValue({ chat: undefined, updates: [], running: false, failed: true, latest: null, runs: [] });
    renderEmpty();

    expect(screen.getByRole("status")).toHaveTextContent("The draft failed. Ask the Policy Agent to try again.");
    expect(screen.getByRole("link", { name: "Policy Agent" })).toHaveAttribute("href", `/tasks/${TASK_ID}`);
  });

  it("says in plain words where benefits and costs break even", () => {
    const p = MODEL.parameters.find((q) => q.id === "value_per_child")!;
    expect(breakEven({ ...p, label: "Effect per child", unit: "SD", value: 0.1 }, 0.04, true)).toBe(
      "Benefits stop exceeding costs if effect per child falls below 0.04 SD.",
    );
  });
});
