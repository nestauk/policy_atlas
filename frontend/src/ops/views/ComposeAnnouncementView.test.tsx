import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiError, opsMock } from "../mock";
import { composeExample, countLine, renderOps, withOpsMock } from "../testing";

withOpsMock();
afterEach(() => vi.useRealTimers());

async function openCompose() {
  const user = userEvent.setup();
  const router = renderOps("/announcements/new");
  await screen.findByRole("heading", { name: "New email" });
  return { user, router };
}

async function testedExample() {
  const opened = await openCompose();
  await composeExample(opened.user);
  await countLine(79);
  await opened.user.click(screen.getByRole("button", { name: "Send a test to me" }));
  expect(await screen.findByRole("status")).toHaveTextContent(/^Test sent to you at \d\d:\d\d$/);
  return opened;
}

describe("New email", () => {
  it("shows the sender the server names", async () => {
    renderOps("/announcements/new");
    expect(await screen.findByText("From: Policy Atlas <updates@mock.example>")).toBeInTheDocument();
  });

  it("counts who gets it from the server's answer, which follows the kind", async () => {
    const { user } = await openCompose();
    await composeExample(user);
    expect(await countLine(79)).toBeInTheDocument();
    expect(screen.getByText(/82 chosen\. 3 left out: 2 unsubscribed from product updates, 1 deactivated\./)).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Service notice/ }));
    expect(await countLine(81)).toBeInTheDocument();
    expect(screen.getByText(/82 chosen\. 1 left out: 1 deactivated\./)).toBeInTheDocument();
    const kinds = opsMock.writes.filter((write) => write.path.endsWith("/recipients")).map((write) => (write.body as { kind: string }).kind);
    expect(kinds.at(-1)).toBe("service_notice");
  });

  it("keeps Check and send off until a test of the current text succeeded, and off again after an edit", async () => {
    const { user } = await openCompose();
    await composeExample(user);
    await countLine(79);
    const send = screen.getByRole("button", { name: "Check and send" });
    expect(send).toBeDisabled();
    expect(send).toHaveAccessibleDescription("You must send yourself a test before you can send the email.");
    await user.click(screen.getByRole("button", { name: "Send a test to me" }));
    expect(await screen.findByRole("status")).toHaveTextContent(/^Test sent to you at \d\d:\d\d$/);
    expect(send).toBeEnabled();
    await user.type(screen.getByRole("textbox", { name: "Subject" }), "!");
    expect(send).toBeDisabled();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("puts a field rule from the server under its field", async () => {
    const { user } = await openCompose();
    await composeExample(user);
    await user.type(screen.getByRole("textbox", { name: "Button text (optional)" }), "Open");
    await user.type(screen.getByRole("textbox", { name: "Button link" }), "http://policyatlas.example");
    await user.click(screen.getByRole("button", { name: "Send a test to me" }));
    const link = screen.getByRole("textbox", { name: "Button link" });
    expect(await screen.findByText("The button link must start with https://.")).toBeInTheDocument();
    expect(link).toHaveAttribute("aria-invalid", "true");
    expect(link).toHaveAccessibleDescription("The button link must start with https://.");
    expect(screen.getByRole("button", { name: "Check and send" })).toBeDisabled();
  });

  it("opens the failure dialog with Try again when the test is not sent", async () => {
    const { user } = await openCompose();
    await composeExample(user);
    opsMock.override = (_method, path) =>
      path === "/api/v1/ops/announcements/test" ? apiError(502, "upstream_failed", "the test email was not sent (Throttling)") : undefined;
    await user.click(screen.getByRole("button", { name: "Send a test to me" }));
    const dialog = await screen.findByRole("dialog", { name: "The test email was not sent." });
    opsMock.override = undefined;
    await user.click(within(dialog).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("status")).toHaveTextContent(/^Test sent to you at/);
  });

  it("sends only once the number is typed, then opens the result", async () => {
    const { user, router } = await testedExample();
    await user.click(screen.getByRole("button", { name: "Check and send" }));
    const dialog = await screen.findByRole("dialog", { name: "Send this email to 79 people?" });
    expect(dialog).toHaveTextContent("You cannot take an email back after you send it.");
    expect(dialog).toHaveTextContent("Spring pilot, Nesta, Tomás Ferreira");
    expect(dialog).toHaveTextContent("3 people: 2 unsubscribed from product updates, 1 deactivated.");
    const confirm = within(dialog).getByRole("button", { name: "Send to 79 people" });
    await user.type(within(dialog).getByLabelText("Type 79 to confirm"), "78");
    expect(confirm).toBeDisabled();
    await user.clear(within(dialog).getByLabelText("Type 79 to confirm"));
    await user.type(within(dialog).getByLabelText("Type 79 to confirm"), "79");
    await user.click(confirm);
    await screen.findByRole("heading", { name: "What's new: theory of change maps", level: 1 });
    expect(router.state.location.pathname).toMatch(/^\/announcements\/[0-9a-f-]+$/);
  });

  it("when the list changed, shows the new numbers and asks for the number again", async () => {
    const { user } = await testedExample();
    opsMock.listChangesOnNextSend = true;
    await user.click(screen.getByRole("button", { name: "Check and send" }));
    const dialog = await screen.findByRole("dialog", { name: "Send this email to 79 people?" });
    await user.type(within(dialog).getByLabelText("Type 79 to confirm"), "79");
    await user.click(within(dialog).getByRole("button", { name: "Send to 79 people" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "The list changed: it is now 79 people. Check it and confirm again.",
    );
    expect(within(dialog).getByLabelText("Type 79 to confirm")).toHaveValue("");
    expect(within(dialog).getByRole("button", { name: "Send to 79 people" })).toBeDisabled();
    const sends = () => opsMock.writes.filter((write) => write.path === "/api/v1/ops/announcements");
    const first = (sends()[0].body as { fingerprint: string }).fingerprint;
    await user.type(within(dialog).getByLabelText("Type 79 to confirm"), "79");
    await user.click(within(dialog).getByRole("button", { name: "Send to 79 people" }));
    await screen.findByRole("heading", { name: "What's new: theory of change maps", level: 1 });
    expect((sends()[1].body as { fingerprint: string }).fingerprint).not.toBe(first);
  });

  it("Expand preview hides the form, and Collapse preview brings it back with its values", async () => {
    const { user } = await openCompose();
    await user.type(screen.getByRole("textbox", { name: "Subject" }), "Planned downtime");
    const toggle = screen.getByRole("button", { name: "Expand preview" });
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveAccessibleName("Collapse preview");
    expect(toggle).toHaveFocus();
    expect(screen.queryByRole("textbox", { name: "Subject" })).toBeNull();
    expect(screen.getByRole("button", { name: "Check and send" })).toBeInTheDocument();
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveFocus();
    expect(screen.getByRole("textbox", { name: "Subject" })).toHaveValue("Planned downtime");
  });

  it("brings the form back when the window narrows to one column with the preview expanded", async () => {
    const twoColumns = Object.assign(new EventTarget(), { matches: true });
    vi.stubGlobal("matchMedia", () => twoColumns);
    const { user } = await openCompose();
    await user.click(screen.getByRole("button", { name: "Expand preview" }));
    expect(screen.queryByRole("textbox", { name: "Subject" })).toBeNull();
    twoColumns.matches = false;
    act(() => void twoColumns.dispatchEvent(new Event("change")));
    expect(screen.getByRole("textbox", { name: "Subject" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Expand preview" })).toHaveAttribute("aria-expanded", "false");
  });

  it("returns focus to See the list when its dialog closes", async () => {
    const { user } = await openCompose();
    await composeExample(user);
    await countLine(79);
    const opener = screen.getByRole("button", { name: "See the list" });
    await user.click(opener);
    const dialog = await screen.findByRole("dialog", { name: "79 people get this email" });
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(opener).toHaveFocus());
  });
});

describe("New email, the picture", () => {
  /** A picture already narrow enough, so the resize keeps the file as it is. */
  const narrowPicture = () =>
    vi.stubGlobal("createImageBitmap", async () => ({ width: 800, height: 600, close: () => undefined }));
  const uploads = () => opsMock.writes.filter((write) => write.path === "/api/v1/ops/announcement-images");

  it("refuses a picture still over 1 MB after the resize, without sending it", async () => {
    narrowPicture();
    const { user } = await openCompose();
    const big = new File([new Uint8Array(1024 * 1024 + 1)], "big.png", { type: "image/png" });
    await user.upload(screen.getByLabelText("Picture (optional)"), big);
    expect(await screen.findByRole("alert")).toHaveTextContent("The picture must be under 1 MB.");
    expect(uploads()).toHaveLength(0);
  });

  it("says the picture must be under 1 MB when the server's request limit refuses it", async () => {
    narrowPicture();
    opsMock.override = (_method, path) =>
      path === "/api/v1/ops/announcement-images" ? new Response("Request Entity Too Large", { status: 413 }) : undefined;
    const { user } = await openCompose();
    await user.upload(screen.getByLabelText("Picture (optional)"), new File(["png"], "small.png", { type: "image/png" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The picture must be under 1 MB.");
  });
});

describe("New email, bold, italic and links", () => {
  async function writeMessage(text: string) {
    const opened = await openCompose();
    const message = screen.getByRole("textbox", { name: "Message" });
    await opened.user.click(message);
    await opened.user.paste(text);
    return { ...opened, message: message as HTMLTextAreaElement, preview: screen.getByRole("region", { name: "Preview" }) };
  }

  it("shows bold, italic and a link in the preview, in a paragraph and in a list item", async () => {
    const { preview } = await writeMessage(
      "Read **the plan** and *soon*, see [the map](https://policyatlas.example/map).\n- A **bold** item with [a link](https://policyatlas.example/item)",
    );
    expect(within(preview).getByText("the plan").tagName).toBe("STRONG");
    expect(within(preview).getByText("soon").tagName).toBe("EM");
    expect(within(preview).getByRole("link", { name: /^the map\s*\(opens in new tab\)$/ })).toHaveAttribute("href", "https://policyatlas.example/map");
    const item = within(preview).getByRole("listitem");
    expect(within(item).getByText("bold").tagName).toBe("STRONG");
    expect(within(item).getByRole("link", { name: /^a link\s*\(opens in new tab\)$/ })).toHaveAttribute("href", "https://policyatlas.example/item");
  });

  it("keeps an unclosed mark, a mark with a space inside and a link that is not https as typed", async () => {
    const lines = ["Not closed **here", "Sums: 2 * 3 * 4", "See [plain](http://policyatlas.example)"];
    const { preview } = await writeMessage(lines.join("\n\n"));
    for (const line of lines) expect(within(preview).getByText(line)).toBeInTheDocument();
    expect(within(preview).queryByRole("link")).toBeNull();
    expect(preview.querySelector("strong, em")).toBeNull();
  });

  // The same inputs as the server's mail tests: a quote cannot leave the link's address, and tags stay text.
  it("keeps a link whose address tries to break out with a quote as typed", async () => {
    const lines = ['[x](https://a.example/"onmouseover="alert(1))', "[site](javascript:alert(1))"];
    const { preview } = await writeMessage(lines.join("\n\n"));
    for (const line of lines) expect(within(preview).getByText(line)).toBeInTheDocument();
    expect(within(preview).queryByRole("link")).toBeNull();
  });

  it("shows tags and quotes inside bold and a link as text", async () => {
    const { preview } = await writeMessage('**<b>x</b>** [<i>y</i>](https://a.example/z) **"q" onclick="alert(1)"**');
    expect(within(preview).getByText("<b>x</b>").tagName).toBe("STRONG");
    expect(within(preview).getByText('"q" onclick="alert(1)"').tagName).toBe("STRONG");
    expect(within(preview).getByRole("link", { name: /^<i>y<\/i>\s*\(opens in new tab\)$/ })).toHaveAttribute("href", "https://a.example/z");
    expect(preview.querySelector("i, [onclick]")).toBeNull();
  });

  it("Bold wraps the selection in ** and a second press takes the marks off", async () => {
    const { user, message } = await writeMessage("make this bold");
    message.setSelectionRange(5, 9);
    await user.click(screen.getByRole("button", { name: "Bold" }));
    expect(message).toHaveValue("make **this** bold");
    expect(message).toHaveFocus();
    expect(message.value.slice(message.selectionStart, message.selectionEnd)).toBe("this");
    await user.click(screen.getByRole("button", { name: "Bold" }));
    expect(message).toHaveValue("make this bold");
  });

  it("Italic wraps the selection in *, and Ctrl+B does what Bold does", async () => {
    const { user, message } = await writeMessage("make this lean");
    message.setSelectionRange(5, 9);
    await user.click(screen.getByRole("button", { name: "Italic" }));
    expect(message).toHaveValue("make *this* lean");
    message.setSelectionRange(0, 4);
    await user.keyboard("{Control>}b{/Control}");
    expect(message).toHaveValue("**make** *this* lean");
  });

  it("Link writes [selection](https://) with the caret after https://, or the caret inside empty brackets", async () => {
    const { user, message } = await writeMessage("see map");
    message.setSelectionRange(4, 7);
    await user.click(screen.getByRole("button", { name: "Link" }));
    expect(message).toHaveValue("see [map](https://)");
    expect(message.selectionStart).toBe("see [map](https://".length);
    expect(message.selectionEnd).toBe(message.selectionStart);
    message.setSelectionRange(0, 0);
    await user.click(screen.getByRole("button", { name: "Link" }));
    expect(message).toHaveValue("[](https://)see [map](https://)");
    expect(message.selectionStart).toBe(1);
  });
});

describe("New email, shared drafts", () => {
  const SPRING_DRAFT = "00000000-0000-4000-8000-0000000000d1";

  /** The page on fake timers, so the second after the last change can be skipped. */
  async function openWithClock(path: string) {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const router = renderOps(path);
    await screen.findByRole("heading", { name: "Draft", level: 1 });
    return { user, router };
  }
  const aSecondLater = () => act(() => vi.advanceTimersByTimeAsync(1000));
  const saves = () => opsMock.writes.filter((write) => write.method === "PUT");

  it("creates the draft on the first change and moves to its address without losing the field", async () => {
    const { user, router } = await openCompose();
    const subject = screen.getByRole("textbox", { name: "Subject" });
    await user.type(subject, "Planned downtime");
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/announcements\/drafts\/[0-9a-f-]+$/));
    expect(subject).toHaveFocus();
    expect(screen.getByRole("textbox", { name: "Subject" })).toBe(subject);
    expect(subject).toHaveValue("Planned downtime");
    const created = opsMock.writes.filter((write) => write.method === "POST" && write.path === "/api/v1/ops/announcement-drafts");
    expect(created).toHaveLength(1);
  });

  it("titles an opened draft Draft, and a new email keeps New email after its first change makes it a draft", async () => {
    renderOps(`/announcements/drafts/${SPRING_DRAFT}`);
    expect(await screen.findByRole("heading", { name: "Draft", level: 1 })).toBeInTheDocument();
    cleanup();
    const { user, router } = await openCompose();
    await user.type(screen.getByRole("textbox", { name: "Subject" }), "Planned downtime");
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/announcements\/drafts\//));
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("New email");
  });

  it("creates nothing for a form left untouched", async () => {
    const { router } = await openCompose();
    expect(router.state.location.pathname).toBe("/announcements/new");
    expect(opsMock.writes.filter((write) => write.path.startsWith("/api/v1/ops/announcement-drafts"))).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Delete draft" })).toBeNull();
  });

  it("opens a saved draft with its fields", async () => {
    const saved = opsMock.drafts.find((draft) => draft.draft_id === SPRING_DRAFT);
    renderOps(`/announcements/drafts/${SPRING_DRAFT}`);
    expect(await screen.findByRole("textbox", { name: "Subject" })).toHaveValue("Spring pilot: week two");
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue(saved?.body);
    expect(screen.getByRole("radio", { name: /Product update/ })).toHaveAttribute("aria-checked", "true");
    expect(await screen.findByRole("button", { name: "Remove Spring pilot" })).toBeInTheDocument();
  });

  it("saves a later change a second after it, with the version it last saw, and says Saved", async () => {
    const { user } = await openWithClock(`/announcements/drafts/${SPRING_DRAFT}`);
    await user.type(screen.getByRole("textbox", { name: "Subject" }), "!");
    expect(saves()).toHaveLength(0);
    await aSecondLater();
    await waitFor(() => expect(saves()).toHaveLength(1));
    expect(saves()[0].body).toMatchObject({ subject: "Spring pilot: week two!", version: 3 });
    expect(await screen.findByText("Saved")).toBeInTheDocument();
  });

  it("says when a save failed, and Try again saves", async () => {
    const { user } = await openWithClock(`/announcements/drafts/${SPRING_DRAFT}`);
    opsMock.override = (method) => (method === "PUT" ? apiError(503, "unavailable", "try later") : undefined);
    await user.type(screen.getByRole("textbox", { name: "Subject" }), "!");
    await aSecondLater();
    expect(await screen.findByText("Could not save the draft.")).toBeInTheDocument();
    opsMock.override = undefined;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(opsMock.drafts.find((d) => d.draft_id === SPRING_DRAFT)?.subject).toBe("Spring pilot: week two!");
  });

  it("when a save finds the draft gone, says so and offers no Try again", async () => {
    opsMock.draftGoneOnNextSave = true;
    const { user } = await openWithClock(`/announcements/drafts/${SPRING_DRAFT}`);
    await user.type(screen.getByRole("textbox", { name: "Subject" }), "!");
    await aSecondLater();
    const dialog = await screen.findByRole("dialog", { name: "This draft is gone" });
    expect(dialog).toHaveAccessibleDescription("Someone sent or deleted it. Your latest changes are not saved.");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.queryByText("Could not save the draft.")).toBeNull();
  });

  it("Save as a new draft creates a draft with the form's text and moves to its address", async () => {
    opsMock.draftGoneOnNextSave = true;
    const { user, router } = await openWithClock(`/announcements/drafts/${SPRING_DRAFT}`);
    await user.type(screen.getByRole("textbox", { name: "Subject" }), "!");
    await aSecondLater();
    const dialog = await screen.findByRole("dialog", { name: "This draft is gone" });
    await user.click(within(dialog).getByRole("button", { name: "Save as a new draft" }));
    await waitFor(() => expect(router.state.location.pathname).not.toContain(SPRING_DRAFT));
    expect(router.state.location.pathname).toMatch(/^\/announcements\/drafts\/[0-9a-f-]+$/);
    const created = opsMock.writes.filter((write) => write.method === "POST" && write.path === "/api/v1/ops/announcement-drafts");
    expect(created).toHaveLength(1);
    expect(created[0].body).toMatchObject({ subject: "Spring pilot: week two!" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says a draft that is gone no longer exists", async () => {
    renderOps("/announcements/drafts/00000000-0000-4000-8000-0000000000ff");
    expect(await screen.findByText("This draft no longer exists. It was sent or deleted.")).toBeInTheDocument();
    expect(within(screen.getByRole("main")).getByRole("link", { name: "Emails" })).toHaveAttribute("href", "/announcements");
  });

  it("when someone else saved first, says so, and Load the saved version takes their text", async () => {
    opsMock.draftChangesOnNextSave = true;
    const { user } = await openWithClock(`/announcements/drafts/${SPRING_DRAFT}`);
    await user.type(screen.getByRole("textbox", { name: "Subject" }), "!");
    await aSecondLater();
    const dialog = await screen.findByRole("dialog", { name: "This draft changed" });
    expect(dialog).toHaveTextContent(/^.*Ana Ruiz saved this draft at \d\d:\d\d\. Your latest changes are not saved\./);
    await user.click(within(dialog).getByRole("button", { name: "Load the saved version" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByRole("textbox", { name: "Subject" })).toHaveValue("Spring pilot: week two");
    expect((screen.getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement).value).toContain("Ana's edit.");
  });

  it("Delete draft asks first, deletes it and goes back to the list", async () => {
    const user = userEvent.setup();
    const router = renderOps(`/announcements/drafts/${SPRING_DRAFT}`);
    await user.click(await screen.findByRole("button", { name: "Delete draft" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete this draft?" });
    expect(dialog).toHaveTextContent("Other operators will no longer see it.");
    await user.click(within(dialog).getByRole("button", { name: "Delete draft" }));
    await screen.findByRole("heading", { name: "Emails", level: 1 });
    expect(router.state.location.pathname).toBe("/announcements");
    expect(opsMock.drafts.some((draft) => draft.draft_id === SPRING_DRAFT)).toBe(false);
  });

  it("sends with the draft's id, so the draft goes with the send", async () => {
    const { user, router } = await testedExample();
    const draftId = router.state.location.pathname.split("/").at(-1);
    await user.click(screen.getByRole("button", { name: "Check and send" }));
    const dialog = await screen.findByRole("dialog", { name: "Send this email to 79 people?" });
    await user.type(within(dialog).getByLabelText("Type 79 to confirm"), "79");
    await user.click(within(dialog).getByRole("button", { name: "Send to 79 people" }));
    await screen.findByRole("heading", { name: "What's new: theory of change maps", level: 1 });
    const send = opsMock.writes.find((write) => write.method === "POST" && write.path === "/api/v1/ops/announcements");
    expect(send?.body).toMatchObject({ draft_id: draftId, draft_version: expect.any(Number) });
    expect(opsMock.drafts.some((draft) => draft.draft_id === draftId)).toBe(false);
  });

  /** Open the confirm dialog of the tested example and type its number back. */
  async function confirmSend(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole("button", { name: "Check and send" }));
    const dialog = await screen.findByRole("dialog", { name: /^Send this email to/ });
    const label = within(dialog).getByText(/^Type .+ to confirm$/).textContent ?? "";
    await user.type(within(dialog).getByLabelText(label), label.replace(/^Type | to confirm$|,/g, ""));
    await user.click(within(dialog).getByRole("button", { name: /^Send to/ }));
  }
  const sends = () => opsMock.writes.filter((write) => write.method === "POST" && write.path === "/api/v1/ops/announcements");

  it("sends nothing when saving the latest text before the send finds a newer version", async () => {
    const { user } = await testedExample();
    // A change the test does not cover (the audience) waits unsaved: its save fails.
    opsMock.override = (method) => (method === "PUT" ? apiError(503, "unavailable", "try later") : undefined);
    await user.click(screen.getByRole("radio", { name: "Everyone with an account" }));
    expect(await screen.findByText("Could not save the draft.", undefined, { timeout: 3000 })).toBeInTheDocument();
    opsMock.override = undefined;
    opsMock.draftChangesOnNextSave = true;
    await waitFor(() => expect(screen.getByRole("button", { name: "Check and send" })).toBeEnabled());
    await confirmSend(user);
    expect(await screen.findByRole("dialog", { name: "This draft changed" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: /^Send this email to/ })).toBeNull();
    expect(sends()).toHaveLength(0);
  });

  it("when the send finds a newer version of the draft, says the draft changed", async () => {
    const { user } = await testedExample();
    opsMock.override = (method, path) =>
      method === "POST" && path === "/api/v1/ops/announcements"
        ? apiError(409, "draft_changed", "someone else saved this draft", {
            updated_by_name: "Ana Ruiz",
            updated_at: new Date().toISOString(),
            version: 9,
          })
        : undefined;
    await confirmSend(user);
    const dialog = await screen.findByRole("dialog", { name: "This draft changed" });
    expect(dialog).toHaveTextContent(/Ana Ruiz saved this draft at \d\d:\d\d\./);
    expect(screen.queryByRole("dialog", { name: /^Send this email to/ })).toBeNull();
  });

  it("when the draft is gone at the send, says nothing was sent and goes back to Emails", async () => {
    opsMock.draftGoneOnNextSend = true;
    const { user, router } = await testedExample();
    await user.click(screen.getByRole("button", { name: "Check and send" }));
    const confirm = await screen.findByRole("dialog", { name: "Send this email to 79 people?" });
    await user.type(within(confirm).getByLabelText("Type 79 to confirm"), "79");
    await user.click(within(confirm).getByRole("button", { name: "Send to 79 people" }));
    const gone = await screen.findByRole("dialog", { name: "This draft is gone" });
    expect(gone).toHaveTextContent("It was already sent or deleted. Nothing was sent now.");
    await user.click(within(gone).getByRole("button", { name: "Back to Emails" }));
    await screen.findByRole("heading", { name: "Emails", level: 1 });
    expect(router.state.location.pathname).toBe("/announcements");
    expect(opsMock.announcements.some((sent) => sent.subject === "What's new: theory of change maps" && Date.now() - Date.parse(sent.created_at) < 60_000)).toBe(false);
  });
});
