import { describe, expect, it } from "vitest";

import { actionFailedNotice, conflictSentences, PLAN_CHANGE_LOST } from "./errors";

const failure = (status: number | undefined, code?: string) => Object.assign(new Error("x"), { status, code });

describe("an action's notice", () => {
  it("says the server is busy on a 503 busy, whatever the action", () => {
    expect(actionFailedNotice(failure(503, "busy"), "The option couldn't be added. Try again.")).toBe(
      "Policy Atlas is busy. Try again in a moment.",
    );
  });

  it("says the network is blocked on the firewall's 429, but keeps the API's own 429 sentence", () => {
    expect(actionFailedNotice(failure(429, "internal"), "Fallback.")).toBe(
      "Too many requests from your network. Try again in a minute.",
    );
    expect(actionFailedNotice(failure(429, "chat_capacity"), "Fallback.")).toBe(conflictSentences.chat_capacity);
  });

  it.each([
    ["a plan change", { lost: PLAN_CHANGE_LOST }, "The plan change did not finish. Try again."],
    ["a check-in answer", { lost: "Your answer could not be prepared. Send it again." }, "Your answer could not be prepared. Send it again."],
    ["a diagram upload", { lost: "The diagram could not be read. Upload it again." }, "The diagram could not be read. Upload it again."],
    ["an added option", {}, "The option couldn't be added. Try again."],
  ])("gives a lost request of %s its own sentence", (_name, overrides, words) => {
    expect(actionFailedNotice(failure(undefined, "lost"), "The option couldn't be added. Try again.", overrides)).toBe(words);
  });

  it("no longer has a sentence for the removed capacity code", () => {
    expect(Object.keys(conflictSentences)).not.toContain("capacity");
  });
});
