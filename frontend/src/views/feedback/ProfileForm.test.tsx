import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProfileForm } from "./ProfileForm";

const saveState = vi.hoisted(() => ({ mutate: vi.fn(), isPending: false, isError: false }));
vi.mock("../../api/feedback", () => ({
  useSaveProfile: () => saveState,
  useProfileDepartments: () => ({
    data: ["Department for Education", "HM Treasury"],
    isPending: false,
  }),
}));

/** Open a dropdown by its question and pick one choice. */
async function pick(user: ReturnType<typeof userEvent.setup>, question: string, choice: string | RegExp) {
  await user.click(screen.getByRole("combobox", { name: question }));
  await user.click(screen.getByRole("option", { name: choice }));
}

beforeEach(() => {
  saveState.mutate.mockReset();
  saveState.isError = false;
});

describe("ProfileForm", () => {
  it("requires the first three questions and saves nothing without them", async () => {
    const user = userEvent.setup();
    render(<ProfileForm submitLabel="Continue" />);

    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByText("Select where you work.")).toBeInTheDocument();

    await pick(user, "Where do you work?", "Other");
    await user.type(screen.getByLabelText("Where you work"), "   ");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(screen.getByText("Enter where you work.")).toBeInTheDocument();
    expect(screen.getByText("Enter your role.")).toBeInTheDocument();
    expect(screen.getByText("Choose one use or more.")).toBeInTheDocument();
    expect(saveState.mutate).not.toHaveBeenCalled();
  });

  it("saves the answers and each use that is picked", async () => {
    const user = userEvent.setup();
    render(<ProfileForm submitLabel="Continue" />);

    // The workplace is not in the list, so the user types it.
    await pick(user, "Where do you work?", "Other");
    await user.type(screen.getByLabelText("Where you work"), " Nesta ");
    await user.type(screen.getByLabelText("What is your role?"), "Data scientist");
    await pick(user, "Do you belong to a government profession?", /^Digital and Data/);
    await user.click(screen.getByRole("checkbox", { name: "Test claims in a policy proposal" }));
    await user.click(screen.getByRole("checkbox", { name: "Something else" }));
    await user.click(screen.getByRole("checkbox", { name: "Build or defend a spending bid" }));
    // A second click removes a use.
    await user.click(screen.getByRole("checkbox", { name: "Something else" }));
    await user.click(screen.getByRole("button", { name: "Yes, contact me" }));
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(saveState.mutate.mock.calls[0][0]).toEqual({
      department: "Nesta",
      role: "Data scientist",
      jobs: ["j3", "j1"],
      profession: "digital_and_data",
      panel_opt_in: true,
    });
  });

  it("asks to contact the user for a research session, and the answer is optional", async () => {
    const user = userEvent.setup();
    render(<ProfileForm submitLabel="Continue" />);

    expect(
      screen.getByRole("group", {
        name: /Can we contact you to take part in a 30 minute user research session\?/,
      }),
    ).toBeInTheDocument();
    await pick(user, "Where do you work?", "HM Treasury");
    await user.type(screen.getByLabelText("What is your role?"), "Economist");
    await user.click(screen.getByRole("checkbox", { name: "I'm not sure yet" }));
    await user.click(screen.getByRole("button", { name: "Continue" }));

    // A listed workplace is saved by its name. The profession is optional too.
    expect(saveState.mutate.mock.calls[0][0]).toMatchObject({
      department: "HM Treasury",
      jobs: ["not_sure"],
      profession: null,
      panel_opt_in: null,
    });
  });

  it("offers Skip for now only when a skip is allowed", async () => {
    const onSkip = vi.fn();
    const user = userEvent.setup();
    const { unmount } = render(<ProfileForm submitLabel="Continue" onSkip={onSkip} />);

    await user.click(screen.getByRole("button", { name: "Skip for now" }));
    expect(onSkip).toHaveBeenCalledOnce();

    unmount();
    render(<ProfileForm submitLabel="Continue" />);
    expect(screen.queryByRole("button", { name: "Skip for now" })).not.toBeInTheDocument();
  });

  it("fills the form from a completed profile for an edit", () => {
    render(
      <ProfileForm
        submitLabel="Save"
        profile={{
          department: "HM Treasury",
          role: "Economist",
          jobs: ["j2", "j4"],
          profession: "economics",
          panel_opt_in: false,
          completed_at: "2026-11-18T09:05:00Z",
        }}
      />,
    );

    expect(screen.getByRole("combobox", { name: "Where do you work?" })).toHaveTextContent(
      "HM Treasury",
    );
    expect(screen.queryByLabelText("Where you work")).not.toBeInTheDocument();
    expect(screen.getByLabelText("What is your role?")).toHaveValue("Economist");
    expect(
      screen.getByRole("combobox", { name: "Do you belong to a government profession?" }),
    ).toHaveTextContent("Economics");
    expect(
      screen.getAllByRole("checkbox", { checked: true }).map((box) => box.parentElement?.textContent),
    ).toEqual(["Pressure-test someone else's bid or numbers", "Turn evidence into briefing, fast"]);
    expect(screen.getByRole("button", { name: "Not now" })).toHaveAttribute("aria-pressed", "true");
  });

  it("shows a stored workplace that is not in the list as Other, and can remove a profession", async () => {
    const user = userEvent.setup();
    render(
      <ProfileForm
        submitLabel="Save"
        profile={{ department: "Nesta", role: "Analyst", jobs: ["j1"], profession: "policy" }}
      />,
    );

    expect(screen.getByRole("combobox", { name: "Where do you work?" })).toHaveTextContent("Other");
    expect(screen.getByLabelText("Where you work")).toHaveValue("Nesta");

    await pick(user, "Do you belong to a government profession?", "No profession");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(saveState.mutate.mock.calls[0][0]).toMatchObject({
      department: "Nesta",
      profession: null,
    });
  });
});
