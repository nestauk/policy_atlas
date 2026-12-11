import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ProfileView } from "./ProfileView";

const profileEnabled = vi.hoisted(() => ({ calls: [] as boolean[] }));
const rename = vi.hoisted(() => ({
  mutate: vi.fn(),
  reset: vi.fn(),
  error: null,
  isPending: false,
  isError: false,
  isSuccess: false,
}));
vi.mock("../../api/feedback", () => ({
  useProfile: (enabled: boolean) => {
    profileEnabled.calls.push(enabled);
    return { data: undefined, isError: false };
  },
  useSaveProfile: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}));
vi.mock("../../api/queries", () => ({ useMe: () => ({ data: { display_name: "Ada Lovelace" } }) }));
vi.mock("../../api/mutations", () => ({ useRenameMe: () => rename }));

beforeEach(() => {
  vi.stubEnv("VITE_FEEDBACK", "onboarding");
  rename.mutate.mockReset();
});
afterEach(() => vi.unstubAllEnvs());

describe("Your profile: the name", () => {
  it("saves a new name without the spaces around it", async () => {
    const user = userEvent.setup();
    render(<ProfileView />, { wrapper: MemoryRouter });
    const field = screen.getByLabelText("Your name");
    expect(field).toHaveValue("Ada Lovelace");

    await user.clear(field);
    await user.type(field, "  Ada King ");
    await user.click(screen.getByRole("button", { name: "Save name" }));

    expect(rename.mutate).toHaveBeenCalledWith("Ada King");
  });

  it("offers the name where the onboarding element is off, and does not read the answers", () => {
    vi.stubEnv("VITE_FEEDBACK", "");
    profileEnabled.calls.length = 0;
    render(<ProfileView />, { wrapper: MemoryRouter });
    expect(screen.getByLabelText("Your name")).toHaveValue("Ada Lovelace");
    expect(profileEnabled.calls).toEqual([false]);
  });

  it.each([
    ["an empty name", "   ", "Enter your name."],
    ["an email address", "ada@example.test", "Enter a name, not an email address."],
  ])("refuses %s and saves nothing", async (_what, typed, message) => {
    const user = userEvent.setup();
    render(<ProfileView />, { wrapper: MemoryRouter });
    const field = screen.getByLabelText("Your name");

    await user.clear(field);
    await user.type(field, typed);
    await user.click(screen.getByRole("button", { name: "Save name" }));

    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(rename.mutate).not.toHaveBeenCalled();
  });
});
