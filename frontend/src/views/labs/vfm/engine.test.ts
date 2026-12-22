import { describe, expect, it } from "vitest";

import golden from "../../../../../backend/tests/labs/vfm_golden.json";
import { FormulaError, calc, packageModels, report, type Model } from "./engine";

type Golden = { models: Model[]; seed: number; draws: number; results: Record<string, unknown> };

/** Differences between the Python result `a` and the browser result `b` (relative 1e-9). */
function differences(a: unknown, b: unknown, path: string, out: string[]): string[] {
  if (typeof a === "number" && typeof b === "number") {
    if (!(Math.abs(a - b) <= 1e-9 * Math.max(Math.abs(a), Math.abs(b), 1e-300))) out.push(`${path}: ${a} vs ${b}`);
  } else if (Array.isArray(a) && Array.isArray(b) && a.length === b.length) {
    // rows with ids match by id, so a near-tie in sort order is not a difference
    const key = (x: unknown, i: number) => (x && typeof x === "object" && "id" in x ? String(x.id) : String(i));
    const byKey = new Map(b.map((x, i) => [key(x, i), x]));
    a.forEach((x, i) => differences(x, byKey.get(key(x, i)), `${path}[${key(x, i)}]`, out));
  } else if (a && b && typeof a === "object" && typeof b === "object") {
    const ra = a as Record<string, unknown>;
    const rb = b as Record<string, unknown>;
    for (const k of new Set([...Object.keys(ra), ...Object.keys(rb)])) differences(ra[k], rb[k], `${path}.${k}`, out);
  } else if (a !== b) out.push(`${path}: ${JSON.stringify(a)} vs ${JSON.stringify(b)}`);
  return out;
}

describe("cost-benefit model engine", () => {
  it("gives the same numbers as the Python engine for every example and their package", () => {
    const g = golden as unknown as Golden;
    const out: string[] = [];
    for (const m of [...g.models, packageModels(g.models)])
      differences(g.results[m.id], report(m, g.draws, g.seed), m.id, out);
    expect(out).toEqual([]);
  });

  it("refuses anything outside the formula grammar", () => {
    expect(() => calc("a.b", { a: 1 })).toThrow(FormulaError);
    expect(() => calc("unknown_fn(1)", {})).toThrow(FormulaError);
    expect(calc("2 * (a - 1) ** 2", { a: 4 })).toBe(18);
  });
});
