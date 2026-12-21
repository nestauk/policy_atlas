import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { ChatView } from "./ChatView";

vi.mock("./homeChats", () => ({
  useHomeChat: () => ({
    isPending: false,
    isError: false,
    data: {
      chat: { id: "ch_1", kind: "chat", title: "Costing a reading scheme" },
      messages: [
        { id: "m_1", kind: "message", payload: { role: "user", text: "Is our reading scheme worth it?" } },
        {
          id: "m_2",
          kind: "message",
          payload: {
            role: "tool",
            operation: "suggest_task",
            suggestion: { capability: "value_for_money", question: "Oral language programme", from_task_id: "toc-1" },
          },
        },
      ],
      runs: [{ id: "r_1", kind: "run", status: "succeeded", payload: {} }],
    },
  }),
  useSendHomeChat: () => ({ mutate: vi.fn(), isPending: false, error: null }),
}));

describe("ChatView", () => {
  it("turns the agent's suggestion into a button to the New form, filled in, and starts nothing itself", () => {
    render(
      <MemoryRouter initialEntries={["/chats/ch_1"]}>
        <Routes>
          <Route path="/chats/:chatId" element={<ChatView />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByRole("heading", { name: "Costing a reading scheme" })).toBeInTheDocument();
    expect(screen.getByText("Oral language programme")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Start value for money" })).toHaveAttribute(
      "href",
      "/new?capability=value_for_money&question=Oral+language+programme&from=toc-1",
    );
  });
});
