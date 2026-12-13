import { describe, expect, it } from "vitest";
import { formatUnitNumber, fromSi, getCompatibleUnits, toSi } from "./units";

describe("SI & display unit conversions", () => {
  it("converts temperatures, lengths, densities, times, and percentages accurately", () => {
    expect(toSi(15, "C", "K")).toBeCloseTo(288.15, 6);
    expect(formatUnitNumber(fromSi(288.15, "K", "C"))).toBe("15");
    expect(toSi(800, "mm", "m")).toBeCloseTo(0.8, 6);
    expect(fromSi(1.5, "m", "cm")).toBeCloseTo(150, 6);
    expect(toSi(24, "h", "s")).toBe(86400);
    expect(toSi(250, "1/ha", "1/m^2")).toBeCloseTo(0.025, 6);
    expect(toSi(65, "%", "1")).toBeCloseTo(0.65, 6);
    expect(toSi(16, "yr", "yr")).toBeCloseTo(16, 6);
    expect(toSi(2.5, "t", "kg")).toBeCloseTo(2500, 6);
    expect(toSi(3800, "kg/ha", "kg/m^2")).toBeCloseTo(0.38, 6);
    expect(toSi(800, "g/day", "kg/day")).toBeCloseTo(0.8, 6);
    expect(toSi(0.2, "%/day", "1/day")).toBeCloseTo(0.002, 6);
    expect(toSi(5, "%/yr", "1/yr")).toBeCloseTo(0.05, 6);
  });

  it("lists compatible units and rejects cross-dimension conversions", () => {
    expect(getCompatibleUnits("K")).toContain("C");
    expect(getCompatibleUnits("m")).toContain("mm");
    expect(() => toSi(10, "C", "m")).toThrow(/Incompatible units/);
  });
});
