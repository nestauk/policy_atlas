import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import * as queries from "../../api/queries";
import { ReportView } from "./ReportView";

vi.mock("../../api/queries", () => ({ useTaskReport: vi.fn() }));

const TASK_ID = "11111111-1111-1111-1111-111111111111";
const OPTION_ID = "22222222-2222-2222-2222-222222222222";

describe("ReportView", () => {
  it("with one assessed option: no report, and the way to that option's assessment", () => {
    vi.mocked(queries.useTaskReport).mockReturnValue({
      isPending: false,
      data: { report: null, reason: "one_assessed", option: { option_id: OPTION_ID, name: "Free school meals for all" }, to_assess: 1 },
    } as unknown as ReturnType<typeof queries.useTaskReport>);
    render(
      <MemoryRouter>
        <ReportView taskId={TASK_ID} />
      </MemoryRouter>,
    );
    expect(screen.getByText("A report compares two or more assessed options.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Read the assessment of Free school meals for all" })).toHaveAttribute(
      "href",
      `/tasks/${TASK_ID}/options/${OPTION_ID}`,
    );
  });
});
