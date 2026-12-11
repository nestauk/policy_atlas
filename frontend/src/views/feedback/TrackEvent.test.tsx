import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TrackEvent } from "./TrackEvent";

const track = vi.hoisted(() => vi.fn());
vi.mock("../../lib/analytics", () => ({ track }));

beforeEach(() => track.mockReset());

describe("TrackEvent", () => {
  it("sends the page event once when the page opens", () => {
    const view = render(<TrackEvent event="planner_opened" taskId="task-1" />);
    view.rerender(<TrackEvent event="planner_opened" taskId="task-1" />);

    expect(track).toHaveBeenCalledOnce();
    expect(track).toHaveBeenCalledWith("planner_opened", { task_id: "task-1" });
  });

  it("sends it again for another task", () => {
    const view = render(<TrackEvent event="planner_opened" taskId="task-1" />);
    view.rerender(<TrackEvent event="planner_opened" taskId="task-2" />);

    expect(track).toHaveBeenCalledTimes(2);
  });
});
