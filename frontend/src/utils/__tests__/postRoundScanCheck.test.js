import { describe, expect, it } from "vitest";
import { buildScanWarning, finalTotalsFromScan } from "../postRoundScanCheck";

describe("finalTotalsFromScan", () => {
  it("reads the highest-hole running total per player", () => {
    expect(
      finalTotalsFromScan({
        players: [{ name: "A" }, { name: "B" }],
        running_totals: [
          { player_index: 0, hole: 9, value: 1 },
          { player_index: 0, hole: 18, value: 4 },
          { player_index: 1, hole: 18, value: -4 },
        ],
      }),
    ).toEqual([
      { name: "A", value: 4 },
      { name: "B", value: -4 },
    ]);
  });
});

describe("buildScanWarning", () => {
  it("reports mismatches without inventing changes", () => {
    const warning = buildScanWarning(
      { "Stuart Gano": 3, "Jeff Smith": -3 },
      {
        players: [{ name: "Stuart Gano" }, { name: "Jeff Smith" }],
        running_totals: [
          { player_index: 0, hole: 18, value: 5 },
          { player_index: 1, hole: 18, value: -5 },
        ],
        validation: { valid: true, bad_holes: {}, flags: [] },
      },
    );
    expect(warning.mismatches).toHaveLength(2);
    expect(warning.lines[0]).toMatch(/Stuart Gano/);
  });

  it("surfaces zero-sum flags when names do not match", () => {
    const warning = buildScanWarning(
      { Alice: 1, Bob: -1 },
      {
        players: [{ name: "SS" }, { name: "CK" }],
        running_totals: [
          { player_index: 0, hole: 18, value: 2 },
          { player_index: 1, hole: 18, value: -2 },
        ],
        validation: {
          valid: false,
          bad_holes: { 3: 2 },
          flags: [{ hole: 3, kind: "single_player", message: "Hole 3 looks off" }],
        },
      },
    );
    expect(warning.lines.some((line) => /Hole 3 looks off/.test(line))).toBe(true);
    expect(warning.lines.some((line) => /compare typed totals/i.test(line))).toBe(true);
  });
});
