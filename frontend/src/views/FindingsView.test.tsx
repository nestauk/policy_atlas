import { describe, expect, it } from "vitest";

import { findingCopyText } from "./FindingsView";

describe("findingCopyText (in-app feedback: the Copy button of a finding)", () => {
  const base = { finding_id: "f1", intervention: "Tutoring", source_id: "s1", source_title: "A trial" };

  it("gives an effect with its direction, then the source", () => {
    const finding = { ...base, profile: "iof", outcome: "Attendance", effect_direction: "increase" };

    expect(findingCopyText(finding as never)).toBe("Tutoring: Attendance (Increase)\n\nSource:\nA trial");
  });

  it("gives an implementation finding as its claim, then the source", () => {
    const finding = { ...base, profile: "icf", claim: "Training gaps slowed delivery." };

    expect(findingCopyText(finding as never)).toBe(
      "Tutoring: Training gaps slowed delivery.\n\nSource:\nA trial",
    );
  });
});
