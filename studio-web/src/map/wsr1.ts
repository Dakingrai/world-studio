export interface RasterTileBuffer {
  cellsPerSide: number;
  values: Float32Array; // Row-major: row * N + col (row 0 = south edge, increasing northward)
  valid: Uint8Array;    // 1 = known/valid, 0 = unknown/uncharted
}

export function createEmptyTile(cellsPerSide: number): RasterTileBuffer {
  const total = cellsPerSide * cellsPerSide;
  return {
    cellsPerSide,
    values: new Float32Array(total),
    valid: new Uint8Array(total),
  };
}

export function cloneTile(tile: RasterTileBuffer): RasterTileBuffer {
  return {
    cellsPerSide: tile.cellsPerSide,
    values: new Float32Array(tile.values),
    valid: new Uint8Array(tile.valid),
  };
}

export function hasAnyValidCell(tile: RasterTileBuffer): boolean {
  for (let i = 0; i < tile.valid.length; i++) {
    if (tile.valid[i] !== 0) return true;
  }
  return false;
}

export function encodeWsr1(tile: RasterTileBuffer): Uint8Array {
  const n = tile.cellsPerSide;
  if (n <= 0 || (n & (n - 1)) !== 0) {
    throw new Error(`cellsPerSide must be power of two, got ${n}`);
  }
  const total = n * n;
  const maskLen = Math.ceil(total / 8);
  const byteLen = 16 + maskLen + total * 4;
  const buf = new ArrayBuffer(byteLen);
  const bytes = new Uint8Array(buf);
  const view = new DataView(buf);

  // Header: "WSR1", uint32le cellsPerSide, uint32le flags=0, uint32le reserved=0
  bytes[0] = 0x57; // W
  bytes[1] = 0x53; // S
  bytes[2] = 0x52; // R
  bytes[3] = 0x31; // 1
  view.setUint32(4, n, true);
  view.setUint32(8, 0, true);
  view.setUint32(12, 0, true);

  // Validity bitmask (LSB-first) + canonical float32le values
  const valsOffset = 16 + maskLen;
  for (let i = 0; i < total; i++) {
    const isValid = tile.valid[i] !== 0;
    if (isValid) {
      const v = tile.values[i];
      if (!Number.isFinite(v)) {
        throw new Error(`Non-finite value in valid raster cell at index ${i}`);
      }
      bytes[16 + (i >> 3)] |= 1 << (i & 7);
      const normalized = Object.is(v, -0) || v === 0 ? 0.0 : v;
      view.setFloat32(valsOffset + i * 4, normalized, true);
    } else {
      view.setFloat32(valsOffset + i * 4, 0.0, true);
    }
  }
  return bytes;
}

export function decodeWsr1(raw: Uint8Array): RasterTileBuffer {
  if (raw.byteLength < 16) {
    throw new Error("Truncated WSR1 header");
  }
  if (raw[0] !== 0x57 || raw[1] !== 0x53 || raw[2] !== 0x52 || raw[3] !== 0x31) {
    throw new Error("Invalid WSR1 magic");
  }
  const view = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  const n = view.getUint32(4, true);
  const flags = view.getUint32(8, true);
  if (flags !== 0) {
    throw new Error(`Unsupported WSR1 flags: ${flags}`);
  }
  const total = n * n;
  const maskLen = Math.ceil(total / 8);
  const expectedLen = 16 + maskLen + total * 4;
  if (raw.byteLength !== expectedLen) {
    throw new Error(`WSR1 length ${raw.byteLength} !== expected ${expectedLen}`);
  }

  const valid = new Uint8Array(total);
  const values = new Float32Array(total);
  const valsOffset = 16 + maskLen;
  for (let i = 0; i < total; i++) {
    const bit = (raw[16 + (i >> 3)] >> (i & 7)) & 1;
    valid[i] = bit;
    const f = view.getFloat32(valsOffset + i * 4, true);
    values[i] = bit ? (f === 0 ? 0 : f) : 0;
  }
  return { cellsPerSide: n, values, valid };
}

export function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

export function base64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

export function stampCircleBrush(
  getOrInitChunk: (cx: number, cy: number) => RasterTileBuffer | null,
  chunkSizeM: number,
  cellSizeM: number,
  worldX: number,
  worldY: number,
  radiusM: number,
  mode: "paint" | "erase_unknown",
  paintValue: number,
  touchedKeys: Set<string>,
): void {
  const cxMin = Math.floor((worldX - radiusM) / chunkSizeM);
  const cxMax = Math.floor((worldX + radiusM) / chunkSizeM);
  const cyMin = Math.floor((worldY - radiusM) / chunkSizeM);
  const cyMax = Math.floor((worldY + radiusM) / chunkSizeM);
  const n = Math.round(chunkSizeM / cellSizeM);
  const rSq = radiusM * radiusM;

  for (let cy = cyMin; cy <= cyMax; cy++) {
    for (let cx = cxMin; cx <= cxMax; cx++) {
      const tile = getOrInitChunk(cx, cy);
      if (!tile) continue;
      let modified = false;
      const baseX = cx * chunkSizeM;
      const baseY = cy * chunkSizeM;

      for (let row = 0; row < n; row++) {
        const cellY = baseY + (row + 0.5) * cellSizeM;
        const dy = cellY - worldY;
        if (Math.abs(dy) > radiusM) continue;
        for (let col = 0; col < n; col++) {
          const cellX = baseX + (col + 0.5) * cellSizeM;
          const dx = cellX - worldX;
          if (dx * dx + dy * dy <= rSq) {
            const idx = row * n + col;
            if (mode === "paint") {
              tile.values[idx] = paintValue === 0 ? 0 : paintValue;
              tile.valid[idx] = 1;
            } else {
              tile.values[idx] = 0;
              tile.valid[idx] = 0;
            }
            modified = true;
          }
        }
      }
      if (modified) {
        touchedKeys.add(`${cx}:${cy}`);
      }
    }
  }
}
