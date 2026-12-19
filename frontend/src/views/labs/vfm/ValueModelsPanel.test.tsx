import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as queries from "../../../api/queries";
import golden from "../../../../../backend/tests/labs/vfm_golden.json";
import * as labsApi from "../labsApi";
import { appraise, evaluate, type Model } from "./engine";
import { flipSentence, money, ValueModelsPanel } from "./ValueModelsPanel";

vi.mock("../../../api/queries", () => ({ useTask: vi.fn() }));
vi.mock("../labsApi", () => ({ useLabsObjects: vi.fn(), useLabsObject: vi.fn(), useLabsOp: vi.fn() }));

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
  vi.mocked(labsApi.useLabsOp).mockImplementation((_task, name) => {
    ops[name] ??= vi.fn((_args, options?: { onSuccess?: (out: unknown) => void }) => options?.onSuccess?.({ object: { ...ROW, revision: 4 } }));
    return { mutate: ops[name], isPending: false, error: null } as unknown as ReturnType<typeof labsApi.useLabsOp>;
  });
});

function renderPanel() {
  render(
    <MemoryRouter initialEntries={[`/tasks/${TASK_ID}/labs/value-models`]}>
      <Routes>
        <Route path="/tasks/:taskId/labs/:panel" element={<ValueModelsPanel />} />
      </Routes>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Open" }));
  return screen.getByRole("region", { name: MODEL.title });
}

describe("ValueModelsPanel", () => {
  it("recomputes the headline in the browser as a number is edited, then saves against the revision read", async () => {
    const detail = renderPanel();
    const npsv = () => within(detail).getByText("Net present social value (NPSV)").nextElementSibling?.textContent;
    expect(npsv()).toBe(money(appraise(MODEL, evaluate(MODEL)).npsv));

    fireEvent.change(within(detail).getByLabelText("Lifetime value of reaching the expected level at 5: value"), {
      target: { value: "20000" },
    });

    const edited = { ...MODEL, parameters: MODEL.parameters.map((p) => (p.id === "value_per_child" ? { ...p, value: 20000 } : p)) };
    expect(npsv()).toBe(money(appraise(edited, evaluate(edited)).npsv));
    await waitFor(() =>
      expect(ops["vfm.update"]).toHaveBeenCalledWith(
        { id: "vm_1", expected_revision: 3, patch: [{ id: "value_per_child", value: 20000 }] },
        expect.anything(),
      ),
    );
  });

  it("says in plain words where the answer flips", () => {
    expect(flipSentence("Effect per child", "SD", 0.04, true, true)).toBe("BCR falls below 1 if effect per child is under 0.04 SD.");
  });
});
