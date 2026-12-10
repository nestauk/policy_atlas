import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ChatConversationRow, ChatTurn } from "../../../store";
import { TooltipProvider } from "../../../ui/radix/Tooltip";
import { PublicViewProvider } from "../../publicView";
import { ChatAnswer, ChatMessages } from "./ChatMessages";

// The action row under a chat answer (in-app feedback): a completed answer of
// the chat thread has Copy and the thumbs in place of its Copy button.
const state = vi.hoisted(() => ({ elements: ["rating_chat"] as string[] }));
vi.mock("../../../lib/feedback", () => ({
  feedbackEnabled: (element: string) => state.elements.includes(element),
}));
vi.mock("../../../api/feedback", () => ({
  useFeedback: () => ({ data: [] }),
  useSubmitFeedback: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}));

function turn(overrides: Partial<ChatTurn> = {}): ChatTurn {
  return { id: "t1", client_turn_id: "ct1", conversation_id: "c1", turn_index: 0, created_at: "2026-08-11T10:00:00Z", completed_at: "2026-08-11T10:01:00Z", user_message: "What changed?", answer: "Costs fell.", status: "completed", stopped_before_evidence_check: false, warning_not_evidence_checked: false, citations: [], claims: [], ...overrides };
}

function renderChat(rows: ChatConversationRow[], publicView = false) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <PublicViewProvider value={publicView}>
          <ChatMessages taskId="p1" rows={rows} onOpenTaskAgent={vi.fn()} onRetry={vi.fn()} />
        </PublicViewProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

const thumb = () => screen.queryByRole("button", { name: "Good answer" });

beforeEach(() => {
  state.elements = ["rating_chat"];
});

describe("the action row under a chat answer", () => {
  it("is on a completed answer, with no Report button", () => {
    renderChat([turn()]);

    expect(thumb()).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy answer" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Report answer" })).not.toBeInTheDocument();
  });

  it.each(["pending", "cancelled", "failed"] as const)(
    "is not on an answer that is %s",
    (status) => {
      renderChat([turn({ status })]);

      expect(thumb()).not.toBeInTheDocument();
    },
  );

  it("is not on an answer that is still being written", () => {
    renderChat([{ clientTurnId: "ct-opt", userMessage: "What?", createdAt: "2026-08-11T10:00:00Z", answer: "Costs", status: "pending", activityLabels: [] }]);

    expect(thumb()).not.toBeInTheDocument();
  });

  it("is not on a public view, and not with the flag off: the Copy button stays", () => {
    const shown = renderChat([turn()], true);
    expect(thumb()).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy answer" })).toBeInTheDocument();
    shown.unmount();

    state.elements = [];
    renderChat([turn()]);
    expect(thumb()).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy answer" })).toBeInTheDocument();
  });

  it("is not on a Task Agent answer, which stores no trace", () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <TooltipProvider>
          <ChatAnswer taskId="p1" turn={turn()} onOpenTaskAgent={vi.fn()} onRetry={vi.fn()} />
        </TooltipProvider>
      </QueryClientProvider>,
    );

    expect(thumb()).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy answer" })).toBeInTheDocument();
  });
});
