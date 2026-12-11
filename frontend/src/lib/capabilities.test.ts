import { describe, expect, it } from "vitest";

import { capabilityLabel, capabilityRows } from "./capabilities";

describe("capabilityLabel", () => {
  it("defaults to Evidence search when the API sends no key yet", () => {
    expect(capabilityLabel()).toBe("Evidence search");
    expect(capabilityLabel(null)).toBe("Evidence search");
  });

  it("maps known keys to their list labels", () => {
    expect(capabilityLabel("evidence_search")).toBe("Evidence search");
    expect(capabilityLabel("map_stakeholders")).toBe("Mapping stakeholders");
  });
});

const ALL_ON = [
  { key: "evidence_search", enabled: true },
  { key: "options_scoping", enabled: true },
  { key: "theory_of_change", enabled: true },
];

function summary(rows: ReturnType<typeof capabilityRows>) {
  return rows.map((row) => [row.key, row.available]);
}

describe("capabilityRows", () => {
  it("offers a feature that is on", () => {
    expect(summary(capabilityRows(ALL_ON))).toEqual([
      ["evidence_search", true],
      ["options_scoping", true],
      ["theory_of_change", true],
      ["map_stakeholders", false],
    ]);
  });

  it("does not offer a feature that is off", () => {
    const rows = capabilityRows([
      { key: "evidence_search", enabled: true },
      { key: "options_scoping", enabled: false },
      { key: "theory_of_change", enabled: true },
    ]);
    expect(rows.find((row) => row.key === "options_scoping")?.available).toBe(false);
    expect(rows.find((row) => row.key === "theory_of_change")?.available).toBe(true);
  });

  it("offers only Evidence search, in the static order, with no features", () => {
    const expected = [
      ["evidence_search", true],
      ["options_scoping", false],
      ["theory_of_change", false],
      ["map_stakeholders", false],
    ];
    expect(summary(capabilityRows(undefined))).toEqual(expected);
    expect(summary(capabilityRows([]))).toEqual(expected);
  });

  it("follows the saved order", () => {
    const rows = capabilityRows([
      { key: "theory_of_change", enabled: true },
      { key: "evidence_search", enabled: true },
      { key: "options_scoping", enabled: false },
    ]);
    expect(rows.map((row) => row.name)).toEqual([
      "Theory of change",
      "Evidence search",
      "Options scoping",
      "Mapping stakeholders",
    ]);
  });

  it("puts Mapping stakeholders last and never offers it, even when /me names it", () => {
    const rows = capabilityRows([{ key: "map_stakeholders", enabled: true }, ...ALL_ON]);
    expect(rows.at(-1)).toEqual({
      key: "map_stakeholders",
      name: "Mapping stakeholders",
      status: "Prototyping",
      available: false,
    });
  });

  it("ignores an unknown key and never grants a feature /me leaves out", () => {
    const rows = capabilityRows([
      { key: "something_new", enabled: true },
      { key: "options_scoping", enabled: true },
    ]);
    expect(summary(rows)).toEqual([
      ["options_scoping", true],
      ["evidence_search", false],
      ["theory_of_change", false],
      ["map_stakeholders", false],
    ]);
  });
});
