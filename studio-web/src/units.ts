interface UnitDef {
  symbol: string;
  canonicalSi: string;
  toSi: (v: number) => number;
  fromSi: (v: number) => number;
}

const UNITS = new Map<string, UnitDef>();

function regLinear(symbol: string, canonicalSi: string, scale: number): void {
  UNITS.set(symbol, {
    symbol,
    canonicalSi,
    toSi: (v) => v * scale,
    fromSi: (v) => v / scale,
  });
}

// Dimensionless
regLinear("1", "1", 1);
regLinear("%", "1", 0.01);

// Length (canonical: m)
regLinear("m", "m", 1);
regLinear("mm", "m", 0.001);
regLinear("cm", "m", 0.01);
regLinear("km", "m", 1000);
regLinear("ft", "m", 0.3048);

// Area (canonical: m^2)
regLinear("m^2", "m^2", 1);
regLinear("ha", "m^2", 10000);
regLinear("km^2", "m^2", 1000000);

// Area density (canonical: 1/m^2)
regLinear("1/m^2", "1/m^2", 1);
regLinear("1/ha", "1/m^2", 1e-4);
regLinear("1/km^2", "1/m^2", 1e-6);

// Absolute temperature (canonical: K)
regLinear("K", "K", 1);
for (const sym of ["C", "degC"]) {
  UNITS.set(sym, {
    symbol: sym,
    canonicalSi: "K",
    toSi: (c) => c + 273.15,
    fromSi: (k) => k - 273.15,
  });
}
for (const sym of ["F", "degF"]) {
  UNITS.set(sym, {
    symbol: sym,
    canonicalSi: "K",
    toSi: (f) => ((f - 32) * 5) / 9 + 273.15,
    fromSi: (k) => (k - 273.15) * 1.8 + 32,
  });
}

// Temperature delta (canonical: dK)
regLinear("dK", "dK", 1);
regLinear("dC", "dK", 1);
regLinear("dF", "dK", 5 / 9);

// Lapse rate (canonical: K/m)
regLinear("K/m", "K/m", 1);
regLinear("K/km", "K/m", 0.001);
regLinear("C/km", "K/m", 0.001);

// Time in SI seconds (canonical: s)
regLinear("s", "s", 1);
regLinear("min", "s", 60);
regLinear("h", "s", 3600);
regLinear("hr", "s", 3600);

// World calendar days & orbital years (canonical: day, yr)
regLinear("day", "day", 1);
regLinear("yr", "yr", 1);

// Per-day & per-year rates (canonical: 1/day, 1/yr)
regLinear("1/day", "1/day", 1);
regLinear("%/day", "1/day", 0.01);
regLinear("1/yr", "1/yr", 1);
regLinear("%/yr", "1/yr", 0.01);

// Angle (canonical: deg)
regLinear("deg", "deg", 1);
regLinear("rad", "deg", 180 / Math.PI);

// Slope (canonical: m/m)
regLinear("m/m", "m/m", 1);
regLinear("pct_slope", "m/m", 0.01);

// Mass (canonical: kg)
regLinear("kg", "kg", 1);
regLinear("g", "kg", 0.001);
regLinear("t", "kg", 1000);

// Area mass yield (canonical: kg/m^2)
regLinear("kg/m^2", "kg/m^2", 1);
regLinear("kg/ha", "kg/m^2", 1e-4);
regLinear("t/ha", "kg/m^2", 0.1);

// Daily mass rate (canonical: kg/day)
regLinear("kg/day", "kg/day", 1);
regLinear("g/day", "kg/day", 0.001);

export function getCompatibleUnits(canonicalSi: string | null): string[] {
  if (!canonicalSi) return [];
  const out: string[] = [];
  for (const u of UNITS.values()) {
    if (u.canonicalSi === canonicalSi) {
      out.push(u.symbol);
    }
  }
  return out;
}

export function toSi(value: number, fromUnit: string, expectedSiUnit: string): number {
  const uFrom = UNITS.get(fromUnit);
  const uTarget = UNITS.get(expectedSiUnit);
  if (!uFrom || !uTarget || uFrom.canonicalSi !== expectedSiUnit) {
    throw new Error(`Incompatible units: cannot convert '${fromUnit}' to '${expectedSiUnit}'`);
  }
  const res = uFrom.toSi(value);
  return Object.is(res, -0) ? 0 : res;
}

export function fromSi(siValue: number, siUnit: string, toDisplayUnit: string): number {
  const uSi = UNITS.get(siUnit);
  const uDisp = UNITS.get(toDisplayUnit);
  if (!uSi || !uDisp || uDisp.canonicalSi !== siUnit) {
    throw new Error(`Incompatible units: cannot convert '${siUnit}' to '${toDisplayUnit}'`);
  }
  const res = uDisp.fromSi(siValue);
  return Object.is(res, -0) ? 0 : res;
}

export function formatUnitNumber(val: number): string {
  if (!Number.isFinite(val)) return String(val);
  const rounded = Number(val.toPrecision(10));
  return String(Object.is(rounded, -0) ? 0 : rounded);
}
