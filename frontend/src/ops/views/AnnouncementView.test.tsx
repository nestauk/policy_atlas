import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AnnouncementDetail, AnnouncementResult } from "../api";
import { json, opsMock } from "../mock";
import { renderOps, withOpsMock } from "../testing";

withOpsMock();
afterEach(() => vi.useRealTimers());

const ID = "00000000-0000-4000-8000-0000000000aa";
const PATH = `/api/v1/ops/announcements/${ID}`;

function row(name: string, status: AnnouncementResult["status"], reason: string | null = null, overlay: AnnouncementResult["overlay"] = null): AnnouncementResult {
  return { user_id: `sub-${name}`, name, email: `${name.toLowerCase()}@example.org`, organisation: "Nesta", status, reason, overlay };
}

function detail(recipients: AnnouncementResult[], minutesAgo: number, more: Partial<AnnouncementDetail> = {}): AnnouncementDetail {
  const counts = { pending: 0, sending: 0, sent: 0, failed: 0, left_out: 0 };
  for (const each of recipients) counts[each.status] += 1;
  return {
    announcement_id: ID,
    subject: "Planned downtime",
    kind: "service_notice",
    audience_summary: "Everyone",
    sent_by_name: "Ana Ruiz",
    created_at: new Date(Date.now() - minutesAgo * 60_000).toISOString(),
    counts,
    body: "We are down on Sunday.",
    button_label: null,
    button_url: null,
    image_url: "https://policyatlas.example/email-images/map.png",
    image_alt: "A map of the outage",
    recipients,
    suppression_unreadable: false,
    ...more,
  };
}

/** A send opened after it last counted as live is read once more before it counts as stopped. */
const theCheckRead = () => act(() => vi.advanceTimersByTimeAsync(3000));

const resultOf = (name: string) =>
  within(screen.getAllByRole("row").find((element) => element.textContent?.startsWith(name)) as HTMLElement).getAllByRole("cell")[3];

describe("an announcement's result", () => {
  it("says each person's result in words, beside a mark", async () => {
    const answer = detail(
      [
        row("Ada", "sent"),
        row("Ben", "sent", null, "bounced"),
        row("Cy", "sent", null, "marked_as_spam"),
        row("Dee", "failed", "MessageRejected"),
        row("Eve", "failed", "Throttling"),
        row("Fox", "failed", "AccountSendingPausedException"),
        row("Gil", "failed", "SomethingElse"),
        row("Hal", "left_out", "not_signed_in"),
        row("Ida", "left_out", "suppressed_complaint"),
        row("Jo", "sending"),
      ],
      10,
      { suppression_unreadable: true },
    );
    vi.useFakeTimers({ shouldAdvanceTime: true });
    opsMock.override = (method, path) => (method === "GET" && path === PATH ? json(answer) : undefined);
    renderOps(`/announcements/${ID}`);
    await screen.findByRole("heading", { name: "Planned downtime", level: 1 });
    await theCheckRead();
    expect(screen.getByText(/^Service notice · Sent by Ana Ruiz · .* · To Everyone$/)).toBeInTheDocument();
    expect(screen.getByText("We could not check for bounces just now.")).toBeInTheDocument();
    expect(
      ["Ada", "Ben", "Cy", "Dee", "Eve", "Fox", "Gil", "Hal", "Ida", "Jo"].map((name) => resultOf(name).textContent),
    ).toEqual([
      "Sent",
      "Bounced: the address does not exist",
      "Marked as spam",
      "Failed: the mail service refused the email",
      "Failed: the mail service was busy",
      "Failed: sending is paused for this account",
      "Failed: the email could not be sent",
      "Left out: has not signed in yet",
      "Left out: marked our email as spam",
      "Not confirmed",
    ]);
    expect(within(resultOf("Ada")).getByText("", { selector: "[data-tone='green']" })).toBeInTheDocument();
  });

  it("reads again every 3 seconds while people wait, offers no retry meanwhile, and stops when nothing waits", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const waiting = detail([row("Ada", "pending"), row("Ben", "sending"), row("Cy", "failed", "Throttling")], 0);
    const done = detail([row("Ada", "sent"), row("Ben", "sent"), row("Cy", "failed", "Throttling")], 0);
    let reads = 0;
    opsMock.override = (method, path) => {
      if (method !== "GET" || path !== PATH) return undefined;
      reads += 1;
      return json(reads === 1 ? waiting : done);
    };
    renderOps(`/announcements/${ID}`);
    await screen.findByRole("heading", { name: "Planned downtime", level: 1 });
    expect(resultOf("Ada")).toHaveTextContent("Waiting");
    expect(resultOf("Ben")).toHaveTextContent("Sending");
    expect(screen.getByRole("region", { name: "Result" })).toHaveTextContent("2 waiting");
    expect(screen.queryByRole("button", { name: /failed again/ })).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(await screen.findByRole("button", { name: "Try the 1 failed again" })).toBeInTheDocument();
    expect(resultOf("Ada")).toHaveTextContent("Sent");
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(reads).toBe(2);
  });

  it("tries the failed again, and they turn to sent", async () => {
    const user = userEvent.setup();
    renderOps(`/announcements/${opsMock.announcements[0].announcement_id}`);
    const summary = await screen.findByRole("region", { name: "Result" });
    expect(summary).toHaveTextContent(/77 sent.*2 failed.*3 left out/);
    await user.click(within(summary).getByRole("button", { name: "Try the 2 failed again" }));
    await waitFor(() => expect(summary).toHaveTextContent(/^79 sent3 left out/));
    expect(within(summary).queryByRole("button", { name: /failed again/ })).toBeNull();
    expect(opsMock.writes.at(-1)?.path).toMatch(/\/retry$/);
  });

  it("offers to send to the people a stopped send left waiting, and they turn to sent", async () => {
    const stored = opsMock.announcements[0];
    const stoppedAt = new Set(stored.recipients.filter((person) => person.status === "sent").slice(0, 2).map((person) => person.user_id));
    stored.recipients = stored.recipients.map((person) =>
      stoppedAt.has(person.user_id) ? { ...person, status: "pending" as const } : person,
    );
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderOps(`/announcements/${stored.announcement_id}`);
    const summary = await screen.findByRole("region", { name: "Result" });
    await theCheckRead();
    expect(summary).toHaveTextContent(/75 sent.*2 failed.*3 left out.*2 waiting/);
    expect(summary).toHaveTextContent("The send stopped before it reached everyone.");
    expect(within(summary).queryByRole("button", { name: /failed again/ })).toBeNull();
    await user.click(within(summary).getByRole("button", { name: "Send to the 2 still waiting" }));
    await waitFor(() => expect(summary).toHaveTextContent(/^79 sent3 left out/));
    expect(within(summary).queryByRole("button", { name: /still waiting/ })).toBeNull();
    expect(opsMock.writes.filter((write) => write.path.endsWith("/retry"))).toHaveLength(1);
  });

  it("lists the people who need attention first, by name inside each group", async () => {
    const answer = detail(
      [
        row("Ada", "sent"),
        row("Ben", "left_out", "deactivated"),
        row("Cy", "pending"),
        row("Dee", "sent", null, "bounced"),
        row("Eve", "failed", "Throttling"),
        row("Abe", "failed", "MessageRejected"),
        row("Fox", "sent", null, "marked_as_spam"),
        row("Gil", "sending"),
      ],
      10,
    );
    vi.useFakeTimers({ shouldAdvanceTime: true });
    opsMock.override = (method, path) => (method === "GET" && path === PATH ? json(answer) : undefined);
    renderOps(`/announcements/${ID}`);
    await screen.findByRole("heading", { name: "Planned downtime", level: 1 });
    await theCheckRead();
    expect(screen.getAllByRole("row").slice(1).map((each) => within(each).getAllByRole("cell")[0].textContent)).toEqual([
      "Abe",
      "Eve",
      "Gil",
      "Dee",
      "Fox",
      "Ben",
      "Cy",
      "Ada",
    ]);
  });

  it("filters the table to one result", async () => {
    const user = userEvent.setup();
    renderOps(`/announcements/${opsMock.announcements[0].announcement_id}`);
    await screen.findByRole("region", { name: "Result" });
    await user.click(screen.getByRole("button", { name: /^Left out \d+$/ }));
    expect(screen.getAllByRole("row").slice(1).map((each) => within(each).getAllByRole("cell")[0].textContent)).toEqual([
      "Kwame Osei",
      "Marta Nowak",
      "Sofia Lindqvist",
    ]);
  });

  it("shows the message that was sent, with the picture's description in place of the picture", async () => {
    const user = userEvent.setup();
    renderOps(`/announcements/${opsMock.announcements[0].announcement_id}`);
    await screen.findByRole("region", { name: "Result" });
    await user.click(screen.getByRole("button", { name: "Show the message that was sent" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("img", { name: "A theory of change map with five linked boxes" })).not.toHaveAttribute("src");
    expect(dialog).toHaveTextContent("Unsubscribe from product updates");
    expect(dialog).toHaveTextContent("Questions? Reply to this email or write to policyatlas@nesta.org.uk.");
  });

  it("returns focus to Show the message that was sent when its dialog closes", async () => {
    const user = userEvent.setup();
    renderOps(`/announcements/${opsMock.announcements[0].announcement_id}`);
    await screen.findByRole("region", { name: "Result" });
    const opener = screen.getByRole("button", { name: "Show the message that was sent" });
    await user.click(opener);
    const dialog = await screen.findByRole("dialog", { name: "The message that was sent" });
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(opener).toHaveFocus());
  });
});

describe("an announcement's result, while the send runs", () => {
  /** The announcement made a minute ago, with `sent` of its 100 people sent and the rest waiting. */
  const createdAt = () => new Date(Date.now() - 60_000).toISOString();
  const progress = (sent: number, created_at: string) =>
    detail(
      Array.from({ length: 100 }, (_, index) => row(`P${String(index).padStart(3, "0")}`, index < sent ? "sent" : "pending")),
      0,
      { created_at },
    );

  it("stays live past two minutes while the counts keep changing", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const created = createdAt();
    let reads = 0;
    opsMock.override = (method, path) => {
      if (method !== "GET" || path !== PATH) return undefined;
      reads += 1;
      return json(progress(reads, created));
    };
    renderOps(`/announcements/${ID}`);
    const summary = await screen.findByRole("region", { name: "Result" });
    for (let step = 0; step < 40; step += 1) await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(reads).toBeGreaterThan(35);
    expect(summary).toHaveTextContent(/waiting/);
    expect(summary).not.toHaveTextContent("The send stopped before it reached everyone.");
    expect(within(summary).queryByRole("button", { name: /still waiting/ })).toBeNull();
  });

  it("says the send stopped once the counts stayed the same for two minutes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const frozen = progress(10, createdAt());
    opsMock.override = (method, path) => (method === "GET" && path === PATH ? json(frozen) : undefined);
    renderOps(`/announcements/${ID}`);
    const summary = await screen.findByRole("region", { name: "Result" });
    await act(() => vi.advanceTimersByTimeAsync(55_000));
    expect(summary).not.toHaveTextContent("The send stopped before it reached everyone.");
    await act(() => vi.advanceTimersByTimeAsync(6_000));
    expect(summary).toHaveTextContent("The send stopped before it reached everyone.");
    expect(within(summary).getByRole("button", { name: "Send to the 90 still waiting" })).toBeInTheDocument();
  });

  it("shows no stopped state for a send opened late until a second read finds it still", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const created = new Date(Date.now() - 10 * 60_000).toISOString();
    let reads = 0;
    opsMock.override = (method, path) => {
      if (method !== "GET" || path !== PATH) return undefined;
      reads += 1;
      return json(progress(10 + reads, created));
    };
    renderOps(`/announcements/${ID}`);
    const summary = await screen.findByRole("region", { name: "Result" });
    expect(summary).not.toHaveTextContent("The send stopped before it reached everyone.");
    await theCheckRead();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(reads).toBeGreaterThanOrEqual(3);
    expect(summary).not.toHaveTextContent("The send stopped before it reached everyone.");
  });
});

describe("an announcement's result, a long list", () => {
  it("shows 50 rows of the chosen result, Show more adds the rest, and another filter starts again at 50", async () => {
    const people = (prefix: string, n: number, status: AnnouncementResult["status"], reason: string | null = null) =>
      Array.from({ length: n }, (_, index) => row(`${prefix}${String(index + 1).padStart(3, "0")}`, status, reason));
    const answer = detail([...people("Failed", 70, "failed", "Throttling"), ...people("Sent", 50, "sent")], 60);
    opsMock.override = (method, path) => (method === "GET" && path === PATH ? json(answer) : undefined);
    const user = userEvent.setup();
    renderOps(`/announcements/${ID}`);
    await screen.findByRole("heading", { name: "Planned downtime", level: 1 });
    const bodyRows = () => within(screen.getByRole("table", { name: "Recipients" })).getAllByRole("row").slice(1);

    await user.click(screen.getByRole("button", { name: "Failed 70" }));
    expect(bodyRows()).toHaveLength(50);
    await user.click(screen.getByRole("button", { name: "Show more" }));
    expect(bodyRows()).toHaveLength(70);
    expect(bodyRows().every((each) => each.textContent?.includes("Failed: the mail service was busy"))).toBe(true);
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "All 120" }));
    expect(bodyRows()).toHaveLength(50);
  });
});
