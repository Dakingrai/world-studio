export interface CameraState {
  centerX: number; // World meters (+East / -West)
  centerY: number; // World meters (+North / -South)
  pixelsPerMeter: number;
}

export function worldToChunk(
  xM: number,
  yM: number,
  chunkSizeM: number,
): [number, number] {
  return [Math.floor(xM / chunkSizeM), Math.floor(yM / chunkSizeM)];
}

export function worldToChunkCell(
  xM: number,
  yM: number,
  chunkSizeM: number,
  cellSizeM: number,
): { cx: number; cy: number; col: number; row: number } {
  const cx = Math.floor(xM / chunkSizeM);
  const cy = Math.floor(yM / chunkSizeM);
  const n = Math.round(chunkSizeM / cellSizeM);
  const rawCol = Math.floor((xM - cx * chunkSizeM) / cellSizeM);
  const rawRow = Math.floor((yM - cy * chunkSizeM) / cellSizeM);
  const col = Math.min(Math.max(rawCol, 0), n - 1);
  const row = Math.min(Math.max(rawRow, 0), n - 1);
  return { cx, cy, col, row };
}

export function chunkCellCenter(
  cx: number,
  cy: number,
  col: number,
  row: number,
  chunkSizeM: number,
  cellSizeM: number,
): [number, number] {
  return [
    cx * chunkSizeM + (col + 0.5) * cellSizeM,
    cy * chunkSizeM + (row + 0.5) * cellSizeM,
  ];
}

export function worldToScreen(
  xM: number,
  yM: number,
  cam: CameraState,
  viewportW: number,
  viewportH: number,
): [number, number] {
  const sx = viewportW * 0.5 + (xM - cam.centerX) * cam.pixelsPerMeter;
  const sy = viewportH * 0.5 - (yM - cam.centerY) * cam.pixelsPerMeter;
  return [sx, sy];
}

export function screenToWorld(
  sx: number,
  sy: number,
  cam: CameraState,
  viewportW: number,
  viewportH: number,
): [number, number] {
  const xM = cam.centerX + (sx - viewportW * 0.5) / cam.pixelsPerMeter;
  const yM = cam.centerY - (sy - viewportH * 0.5) / cam.pixelsPerMeter;
  return [xM === 0 ? 0 : xM, yM === 0 ? 0 : yM];
}

export function zoomAroundScreenPoint(
  cam: CameraState,
  sx: number,
  sy: number,
  viewportW: number,
  viewportH: number,
  zoomFactor: number,
  minPpm = 0.05,
  maxPpm = 64.0,
): CameraState {
  const [anchorX, anchorY] = screenToWorld(sx, sy, cam, viewportW, viewportH);
  const nextPpm = Math.min(maxPpm, Math.max(minPpm, cam.pixelsPerMeter * zoomFactor));
  const nextCenterX = anchorX - (sx - viewportW * 0.5) / nextPpm;
  const nextCenterY = anchorY + (sy - viewportH * 0.5) / nextPpm;
  return {
    centerX: nextCenterX,
    centerY: nextCenterY,
    pixelsPerMeter: nextPpm,
  };
}

export function chunkKey(cx: number, cy: number): string {
  return `${cx}:${cy}`;
}
