import { describe, expect, it } from "vitest";
import {
  screenToWorld,
  worldToChunk,
  worldToChunkCell,
  worldToScreen,
  zoomAroundScreenPoint,
} from "./coords";
import {
  base64ToBytes,
  bytesToBase64,
  createEmptyTile,
  decodeWsr1,
  encodeWsr1,
  hasAnyValidCell,
  stampCircleBrush,
} from "./wsr1";

describe("planar coordinates & viewport math", () => {
  it("uses Euclidean floor division across negative and positive coordinates", () => {
    expect(worldToChunk(0, 0, 256)).toEqual([0, 0]);
    expect(worldToChunk(-0.01, -0.01, 256)).toEqual([-1, -1]);
    expect(worldToChunk(-256, -256, 256)).toEqual([-1, -1]);
    expect(worldToChunk(-256.1, 12, 256)).toEqual([-2, 0]);
    expect(worldToChunkCell(-0.5, -0.5, 256, 16)).toEqual({
      cx: -1,
      cy: -1,
      col: 15,
      row: 15,
    });
  });

  it("inverts world <-> screen and keeps cursor world point stationary during zoom", () => {
    const cam = { centerX: -40, centerY: 85, pixelsPerMeter: 2.0 };
    const [sx, sy] = worldToScreen(-125.5, 210.25, cam, 1200, 800);
    const [wx, wy] = screenToWorld(sx, sy, cam, 1200, 800);
    expect(wx).toBeCloseTo(-125.5, 6);
    expect(wy).toBeCloseTo(210.25, 6);

    const zoomed = zoomAroundScreenPoint(cam, sx, sy, 1200, 800, 1.75);
    const [zx, zy] = screenToWorld(sx, sy, zoomed, 1200, 800);
    expect(zx).toBeCloseTo(-125.5, 6);
    expect(zy).toBeCloseTo(210.25, 6);
  });
});

describe("WSR1 binary codec & multi-chunk brush stamping", () => {
  it("preserves explicit unknown mask vs 0.0m valid cells across WSR1 base64 round-trip", () => {
    const tile = createEmptyTile(16);
    tile.valid[0] = 1;
    tile.values[0] = 0.0; // Sea level 0.0m (known!)
    tile.valid[17] = 1;
    tile.values[17] = 142.5;
    tile.values[99] = 888.0; // Invalid cell -> must decode as 0 with valid=0

    const encoded = bytesToBase64(encodeWsr1(tile));
    const decoded = decodeWsr1(base64ToBytes(encoded));

    expect(decoded.cellsPerSide).toBe(16);
    expect(decoded.valid[0]).toBe(1);
    expect(decoded.values[0]).toBe(0);
    expect(decoded.valid[17]).toBe(1);
    expect(decoded.values[17]).toBeCloseTo(142.5, 4);
    expect(decoded.valid[99]).toBe(0);
    expect(decoded.values[99]).toBe(0);
  });

  it("stamps across (-1,-1) .. (0,0) chunk borders and erases back to unknown", () => {
    const chunks = new Map<string, ReturnType<typeof createEmptyTile>>();
    for (const key of ["-1:-1", "-1:0", "0:-1", "0:0"]) {
      chunks.set(key, createEmptyTile(16));
    }
    const touched = new Set<string>();
    stampCircleBrush(
      (cx, cy) => chunks.get(`${cx}:${cy}`) ?? null,
      256,
      16,
      0,
      0,
      24,
      "paint",
      110.0,
      touched,
    );
    expect([...touched].sort()).toEqual(["-1:-1", "-1:0", "0:-1", "0:0"]);
    for (const tile of chunks.values()) {
      expect(hasAnyValidCell(tile)).toBe(true);
    }

    const erased = new Set<string>();
    stampCircleBrush(
      (cx, cy) => chunks.get(`${cx}:${cy}`) ?? null,
      256,
      16,
      0,
      0,
      64,
      "erase_unknown",
      0,
      erased,
    );
    for (const tile of chunks.values()) {
      expect(hasAnyValidCell(tile)).toBe(false);
    }
  });
});
