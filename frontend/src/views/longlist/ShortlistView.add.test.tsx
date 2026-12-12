import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { useAddOption } from "../../api/mutations";
import { useLonglist } from "../../api/queries";
import { AuthContext } from "../../auth/AuthContext";
import type { AuthApi } from "../../auth/types";
import { installMockApi, MOCK_TASK_ID } from "../../mock";
import { resetMockScenario } from "../../mock/api";
import { RunStreamProvider } from "../../store/useRunStream";
import { ShortlistView } from "./ShortlistView";

const ADDED_NAME = "Warm homes grant";

/** The shortlist page as the app feeds it (the longlist read), beside a
 *  control that adds an option the way the longlist page does; the add
 *  ends when its design arrives on the task's stream. */
function ShortlistWithAdd() {
  const longlist = useLonglist(MOCK_TASK_ID);
  const add = useAddOption(MOCK_TASK_ID);
  return (
    <>
      <button type="button" onClick={() => add.mutate({ text: ADDED_NAME })}>
        Add an option
      </button>
      {add.isSuccess && <p>Add settled</p>}
      {longlist.data != null && <ShortlistView taskId={MOCK_TASK_ID} longlist={longlist.data} />}
    </>
  );
}

function linkNamesIn(heading: string): string[] {
  const section = screen.getByRole("heading", { name: heading }).closest("section") as HTMLElement;
  return within(section)
    .getAllByRole("listitem")
    .map((row) => within(row).getAllByRole("link")[0].textContent ?? "");
}

describe("ShortlistView after an option is added", () => {
  beforeAll(() => {
    installMockApi();
  });

  beforeEach(() => {
    resetMockScenario();
    // Node's fetch needs an absolute URL.
    vi.stubEnv("VITE_API_BASE_URL", "http://localhost:3000");
  });

  afterEach(() => {
    resetMockScenario();
    vi.unstubAllEnvs();
  });

  it("lists the added option under Added by you and keeps every earlier pick", async () => {
    const user = userEvent.setup();
    const auth = (globalThis as typeof globalThis & { __policyAtlasMockAuth: AuthApi }).__policyAtlasMockAuth;
    render(
      <AuthContext.Provider value={auth}>
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <MemoryRouter>
            <RunStreamProvider taskId={MOCK_TASK_ID}>
              <ShortlistWithAdd />
            </RunStreamProvider>
          </MemoryRouter>
        </QueryClientProvider>
      </AuthContext.Provider>,
    );

    await screen.findByRole("heading", { name: "Policy Atlas's picks" });
    const picksBefore = linkNamesIn("Policy Atlas's picks");
    const addedBefore = linkNamesIn("Added by you");
    expect(picksBefore.length).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "Add an option" }));
    await screen.findByText("Add settled");

    await waitFor(() => expect(linkNamesIn("Added by you")).toContain(ADDED_NAME));
    expect(linkNamesIn("Added by you")).toEqual(expect.arrayContaining(addedBefore));
    expect(linkNamesIn("Policy Atlas's picks")).toEqual(picksBefore);
  });
});
