import React, { useCallback, useEffect, useRef, useState } from "react";
import type {
  ConsistencyWarning,
  InstanceRecord,
  PlanarGeometry,
  PreviewVisualKind,
  RasterLayerRecord,
} from "../api";
import {
  type CameraState,
  chunkKey,
  screenToWorld,
  worldToChunk,
  worldToScreen,
  zoomAroundScreenPoint,
} from "./coords";
import {
  type RasterTileBuffer,
  bytesToBase64,
  cloneTile,
  createEmptyTile,
  encodeWsr1,
  hasAnyValidCell,
  stampCircleBrush,
} from "./wsr1";

export type MapTool =
  | "pan_inspect"
  | "activate_chunk"
  | "brush_paint"
  | "brush_erase"
  | "draw_vector"
  | "place_definition_instance";

export interface LayerRenderState {
  layer: RasterLayerRecord;
  visible: boolean;
  opacity: number;
  chunks: Map<string, RasterTileBuffer>;
}

export interface MapPreviewOverlay {
  label: string;
  geometry: PlanarGeometry;
  kind?: PreviewVisualKind;
}

interface PlanarMapCanvasProps {
  chunkSizeM: number;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
  activeLayerId: string | null;
  instances: InstanceRecord[];
  warnings?: ConsistencyWarning[];
  previewOverlays?: MapPreviewOverlay[];
  vectorsVisible?: boolean;
  vectorsOpacity?: number;
  tool: MapTool;
  brushRadiusM: number;
  brushValue: number;
  vectorGeometryMode: "Point" | "LineString" | "Polygon";
  draftVertices: Array<[number, number]>;
  inspectedPoint: [number, number] | null;
  focusTarget?: { x: number; y: number; seq: number } | null;
  onInspectPoint: (xM: number, yM: number) => void;
  onActivateChunks: (chunks: Array<[number, number]>) => Promise<void>;
  onCommitBrushPatch: (
    layerId: string,
    mode: "paint" | "erase_unknown",
    chunks: Array<{ cx: number; cy: number; wsr1_b64: string | null }>,
  ) => Promise<void>;
  onAddDraftVertex: (pt: [number, number]) => void;
  onPlaceDefinitionPoint?: (pt: [number, number]) => void;
}

function elevationColor(val: number): [number, number, number] {
  if (val < 0) {
    const t = Math.max(0, Math.min(1, (val + 200) / 200));
    return [Math.round(18 + 25 * t), Math.round(52 + 65 * t), Math.round(110 + 75 * t)];
  }
  if (val === 0) {
    return [46, 138, 153]; // Exact 0.0m sea-level teal (distinct from unknown!)
  }
  const t = Math.max(0, Math.min(1, val / 500));
  if (t < 0.4) {
    const k = t / 0.4;
    return [
      Math.round(54 + k * 66),
      Math.round(138 + k * 34),
      Math.round(92 - k * 18),
    ];
  }
  if (t < 0.8) {
    const k = (t - 0.4) / 0.4;
    return [
      Math.round(120 + k * 78),
      Math.round(172 - k * 24),
      Math.round(74 + k * 32),
    ];
  }
  const k = (t - 0.8) / 0.2;
  return [
    Math.round(198 + k * 44),
    Math.round(148 + k * 86),
    Math.round(106 + k * 124),
  ];
}

function rasterCellColor(layer: RasterLayerRecord, val: number): [number, number, number] {
  if (layer.layer_id === "soil_moisture") {
    const t = Math.max(0, Math.min(1, val));
    if (t < 0.5) {
      const k = t / 0.5;
      return [
        Math.round(166 - k * 110),
        Math.round(118 + k * 48),
        Math.round(62 + k * 96),
      ];
    }
    const k = (t - 0.5) / 0.5;
    return [
      Math.round(56 - k * 34),
      Math.round(166 - k * 32),
      Math.round(158 + k * 72),
    ];
  }
  if (layer.layer_id.startsWith("suitability__")) {
    const t = Math.max(0, Math.min(1, val));
    if (t < 0.35) {
      const k = t / 0.35;
      return [
        Math.round(168 + k * 42),
        Math.round(48 + k * 102),
        Math.round(52 - k * 6),
      ];
    }
    const k = (t - 0.35) / 0.65;
    return [
      Math.round(210 - k * 162),
      Math.round(150 + k * 46),
      Math.round(46 + k * 66),
    ];
  }
  if (layer.layer_id === "growing_season_days" || layer.si_unit === "day") {
    const maxDays = layer.value_max && layer.value_max > 0 ? layer.value_max : 365;
    const t = Math.max(0, Math.min(1, val / maxDays));
    return [
      Math.round(52 + t * 176),
      Math.round(86 + t * 102),
      Math.round(132 - t * 68),
    ];
  }
  return elevationColor(val);
}

function niceScaleMeters(ppm: number): number {
  const targetMeters = 110 / ppm;
  const steps = [1, 2, 5, 10, 20, 50, 100, 200, 250, 500, 1000, 2000, 5000];
  for (const s of steps) {
    if (s >= targetMeters) return s;
  }
  return 10000;
}

export const PlanarMapCanvas: React.FC<PlanarMapCanvasProps> = ({
  chunkSizeM,
  activeChunks,
  layers,
  activeLayerId,
  instances,
  warnings = [],
  previewOverlays = [],
  vectorsVisible = true,
  vectorsOpacity = 1.0,
  tool,
  brushRadiusM,
  brushValue,
  vectorGeometryMode,
  draftVertices,
  inspectedPoint,
  focusTarget,
  onInspectPoint,
  onActivateChunks,
  onCommitBrushPatch,
  onAddDraftVertex,
  onPlaceDefinitionPoint,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const [viewport, setViewport] = useState({ width: 800, height: 600 });
  const [camera, setCamera] = useState<CameraState>({
    centerX: 0,
    centerY: 0,
    pixelsPerMeter: 1.1,
  });
  const [cursorWorld, setCursorWorld] = useState<[number, number]>([0, 0]);
  const [spacePressed, setSpacePressed] = useState(false);

  // Live stroke working copy so 60fps painting never mutates React props directly before commit
  const strokeOverlayRef = useRef<{
    layerId: string;
    mode: "paint" | "erase_unknown";
    workingChunks: Map<string, RasterTileBuffer>;
    touchedKeys: Set<string>;
    lastWorldPt: [number, number];
  } | null>(null);

  const panDragRef = useRef<{
    startSx: number;
    startSy: number;
    startCenterX: number;
    startCenterY: number;
    moved: boolean;
  } | null>(null);

  const chunkDragRef = useRef<Set<string> | null>(null);
  const [renderTick, setRenderTick] = useState(0);

  // Jump-to-Map camera recenter when focusTarget updates
  useEffect(() => {
    if (!focusTarget) return;
    setCamera((prev) => ({
      centerX: focusTarget.x,
      centerY: focusTarget.y,
      pixelsPerMeter: Math.max(prev.pixelsPerMeter, 1.6),
    }));
  }, [focusTarget]);

  // Observe container resize
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const { width, height } = entry.contentRect;
        if (width > 0 && height > 0) {
          setViewport({ width: Math.floor(width), height: Math.floor(height) });
        }
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Spacebar temporary pan modifier
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.code === "Space" && document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "TEXTAREA") {
        setSpacePressed(true);
      }
    };
    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === "Space") setSpacePressed(false);
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
    };
  }, []);

  // Render planar canvas
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.floor(viewport.width * dpr);
    canvas.height = Math.floor(viewport.height * dpr);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const { width: w, height: h } = viewport;

    // 1. Uncharted backdrop
    ctx.fillStyle = "#0b0f14";
    ctx.fillRect(0, 0, w, h);

    const [minWorldX, maxWorldY] = screenToWorld(0, 0, camera, w, h);
    const [maxWorldX, minWorldY] = screenToWorld(w, h, camera, w, h);
    const cxMin = Math.floor(minWorldX / chunkSizeM);
    const cxMax = Math.floor(maxWorldX / chunkSizeM);
    const cyMin = Math.floor(minWorldY / chunkSizeM);
    const cyMax = Math.floor(maxWorldY / chunkSizeM);

    // 2. Draw active chunk backgrounds (explicitly visually distinct from unactivated void AND from valid 0.0m cells!)
    for (let cy = cyMin; cy <= cyMax; cy++) {
      for (let cx = cxMin; cx <= cxMax; cx++) {
        const key = chunkKey(cx, cy);
        const [sx0, sy0] = worldToScreen(cx * chunkSizeM, (cy + 1) * chunkSizeM, camera, w, h);
        const chunkPx = chunkSizeM * camera.pixelsPerMeter;

        if (activeChunks.has(key)) {
          ctx.fillStyle = "#17202a";
          ctx.fillRect(sx0, sy0, chunkPx, chunkPx);

          // Subtle unknown-cell dot/cross texture so uncharted cells inside active chunks look clearly 'unknown'
          if (chunkPx >= 48) {
            ctx.strokeStyle = "rgba(148, 163, 184, 0.09)";
            ctx.lineWidth = 1;
            ctx.beginPath();
            const step = Math.max(12, chunkPx / 8);
            for (let gx = sx0 + step; gx < sx0 + chunkPx; gx += step) {
              ctx.moveTo(gx, sy0);
              ctx.lineTo(gx, sy0 + chunkPx);
            }
            for (let gy = sy0 + step; gy < sy0 + chunkPx; gy += step) {
              ctx.moveTo(sx0, gy);
              ctx.lineTo(sx0 + chunkPx, gy);
            }
            ctx.stroke();
          }
        }
      }
    }

    // 3. Draw visible raster layers (including live brush stroke overlay if active)
    const offscreen = document.createElement("canvas");
    for (const layerState of layers) {
      if (!layerState.visible || layerState.opacity <= 0) continue;
      const n = Math.round(chunkSizeM / layerState.layer.cell_size_m);
      offscreen.width = n;
      offscreen.height = n;
      const offCtx = offscreen.getContext("2d");
      if (!offCtx) continue;
      const imgData = offCtx.createImageData(n, n);
      const data = imgData.data;

      ctx.save();
      ctx.globalAlpha = layerState.opacity;
      ctx.imageSmoothingEnabled = false;

      const overlay =
        strokeOverlayRef.current?.layerId === layerState.layer.layer_id
          ? strokeOverlayRef.current.workingChunks
          : null;

      for (let cy = cyMin; cy <= cyMax; cy++) {
        for (let cx = cxMin; cx <= cxMax; cx++) {
          const key = chunkKey(cx, cy);
          if (!activeChunks.has(key)) continue;
          const tile = overlay?.get(key) ?? layerState.chunks.get(key);
          if (!tile) continue;

          let anyValid = false;
          for (let row = 0; row < n; row++) {
            // Canvas ImageData y=0 is TOP (north edge = row n-1), while tile row=0 is SOUTH edge!
            const imgY = n - 1 - row;
            for (let col = 0; col < n; col++) {
              const idx = row * n + col;
              const pIdx = (imgY * n + col) * 4;
              if (tile.valid[idx] !== 0) {
                const [r, g, b] = rasterCellColor(layerState.layer, tile.values[idx]);
                data[pIdx] = r;
                data[pIdx + 1] = g;
                data[pIdx + 2] = b;
                data[pIdx + 3] = 255;
                anyValid = true;
              } else {
                data[pIdx + 3] = 0; // Transparent -> reveals active-chunk 'unknown' grid underneath!
              }
            }
          }
          if (!anyValid) continue;
          offCtx.putImageData(imgData, 0, 0);
          const [sx0, sy0] = worldToScreen(cx * chunkSizeM, (cy + 1) * chunkSizeM, camera, w, h);
          const chunkPx = chunkSizeM * camera.pixelsPerMeter;
          ctx.drawImage(offscreen, sx0, sy0, chunkPx, chunkPx);
        }
      }
      ctx.restore();
    }

    // 4. Chunk grid lines & (cx, cy) labels
    for (let cy = cyMin; cy <= cyMax; cy++) {
      for (let cx = cxMin; cx <= cxMax; cx++) {
        const key = chunkKey(cx, cy);
        const [sx0, sy0] = worldToScreen(cx * chunkSizeM, (cy + 1) * chunkSizeM, camera, w, h);
        const chunkPx = chunkSizeM * camera.pixelsPerMeter;
        const isActive = activeChunks.has(key);

        ctx.strokeStyle = isActive ? "rgba(120, 165, 215, 0.35)" : "rgba(60, 75, 95, 0.22)";
        ctx.lineWidth = isActive ? 1.25 : 1;
        ctx.strokeRect(sx0, sy0, chunkPx, chunkPx);

        if (chunkPx >= 54) {
          ctx.fillStyle = isActive ? "rgba(190, 215, 240, 0.65)" : "rgba(105, 120, 140, 0.42)";
          ctx.font = "10px 'JetBrains Mono', monospace";
          ctx.fillText(`(${cx}, ${cy})`, sx0 + 6, sy0 + 14);
        }
      }
    }

    // 5. Origin (0, 0) planar metric axes
    const [ox, oy] = worldToScreen(0, 0, camera, w, h);
    ctx.save();
    ctx.strokeStyle = "rgba(255, 210, 110, 0.45)";
    ctx.lineWidth = 1.25;
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo(0, oy);
    ctx.lineTo(w, oy);
    ctx.moveTo(ox, 0);
    ctx.lineTo(ox, h);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#fbd38d";
    ctx.beginPath();
    ctx.arc(ox, oy, 3.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.font = "11px 'JetBrains Mono', monospace";
    ctx.fillText("(0, 0) m", ox + 7, oy - 7);
    ctx.restore();

    // 6. Planar Vector & Point Instances (+ Consistency Warning Halos)
    const warningByInstanceId = new Map<string, ConsistencyWarning>();
    for (const warn of warnings) {
      if (warn.target_kind === "instance") {
        warningByInstanceId.set(warn.target_id, warn);
      }
    }

    if (vectorsVisible && vectorsOpacity > 0) {
      for (const inst of instances) {
        if (!inst.geometry) continue;
        const g = inst.geometry;
        const instWarn = warningByInstanceId.get(inst.instance_id);
        ctx.save();
        ctx.globalAlpha = vectorsOpacity;
        if (g.geometry_type === "LineString") {
          const pts = g.coordinates as Array<[number, number]>;
          if (pts.length >= 2) {
            ctx.strokeStyle = "#38bdf8";
            ctx.lineWidth = 3;
            ctx.lineCap = "round";
            ctx.lineJoin = "round";
            ctx.beginPath();
            pts.forEach(([px, py], i) => {
              const [sx, sy] = worldToScreen(px, py, camera, w, h);
              if (i === 0) ctx.moveTo(sx, sy);
              else ctx.lineTo(sx, sy);
            });
            ctx.stroke();
            const [lx, ly] = worldToScreen(pts[0][0], pts[0][1], camera, w, h);
            ctx.fillStyle = "#bae6fd";
            ctx.font = "11px Inter, sans-serif";
            ctx.fillText(inst.name, lx + 6, ly - 6);
          }
        } else if (g.geometry_type === "Polygon") {
          const rings = g.coordinates as Array<Array<[number, number]>>;
          if (rings.length > 0 && rings[0].length >= 4) {
            ctx.fillStyle = "rgba(56, 189, 248, 0.22)";
            ctx.strokeStyle = "#38bdf8";
            ctx.lineWidth = 2;
            ctx.beginPath();
            rings[0].forEach(([px, py], i) => {
              const [sx, sy] = worldToScreen(px, py, camera, w, h);
              if (i === 0) ctx.moveTo(sx, sy);
              else ctx.lineTo(sx, sy);
            });
            ctx.closePath();
            ctx.fill();
            ctx.stroke();
          }
        } else if (g.geometry_type === "Point") {
          const [px, py] = g.coordinates as [number, number];
          const [sx, sy] = worldToScreen(px, py, camera, w, h);
          if (instWarn) {
            ctx.strokeStyle = instWarn.code === "UNCHARTED_LOCATION" ? "#fbbf24" : "#f87171";
            ctx.lineWidth = 2.2;
            ctx.beginPath();
            ctx.arc(sx, sy, 10.5, 0, Math.PI * 2);
            ctx.stroke();
          }
          ctx.fillStyle = instWarn
            ? instWarn.code === "UNCHARTED_LOCATION"
              ? "#fbbf24"
              : "#f87171"
            : "#68d391";
          ctx.strokeStyle = "#0b0f14";
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(sx, sy, 5.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = instWarn ? "#fde68a" : "#e6fffa";
          ctx.font = "11px Inter, sans-serif";
          ctx.fillText(instWarn ? `⚠ ${inst.name}` : inst.name, sx + 12, sy + 4);
        }
        ctx.restore();
      }
    }

    // 7. Draft vector vertices preview
    if (tool === "draw_vector" && draftVertices.length > 0) {
      ctx.save();
      ctx.strokeStyle = "#f6ad55";
      ctx.lineWidth = 2.25;
      ctx.setLineDash([6, 4]);
      ctx.beginPath();
      draftVertices.forEach(([px, py], i) => {
        const [sx, sy] = worldToScreen(px, py, camera, w, h);
        if (i === 0) ctx.moveTo(sx, sy);
        else ctx.lineTo(sx, sy);
      });
      const [csx, csy] = worldToScreen(cursorWorld[0], cursorWorld[1], camera, w, h);
      ctx.lineTo(csx, csy);
      ctx.stroke();
      ctx.setLineDash([]);
      for (const [px, py] of draftVertices) {
        const [sx, sy] = worldToScreen(px, py, camera, w, h);
        ctx.fillStyle = "#fbd38d";
        ctx.beginPath();
        ctx.arc(sx, sy, 4, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    // 7b. Proposed AI spatial preview overlays (dashed ghost markers/polygons)
    if (previewOverlays.length > 0) {
      for (const ov of previewOverlays) {
        const g = ov.geometry;
        const color =
          ov.kind === "pasture"
            ? "#22c55e"
            : ov.kind === "livestock"
              ? "#f59e0b"
              : ov.kind === "shelter"
                ? "#a855f7"
                : ov.kind === "water"
                  ? "#38bdf8"
                  : ov.kind === "terrain"
                    ? "#14b8a6"
                    : "#f97316";
        ctx.save();
        ctx.strokeStyle = color;
        ctx.fillStyle = `${color}33`;
        ctx.lineWidth = 2.4;
        ctx.setLineDash([6, 4]);
        if (g.geometry_type === "Polygon") {
          const rings = g.coordinates as Array<Array<[number, number]>>;
          if (rings.length > 0 && rings[0].length >= 4) {
            ctx.beginPath();
            rings[0].forEach(([px, py], i) => {
              const [sx, sy] = worldToScreen(px, py, camera, w, h);
              if (i === 0) ctx.moveTo(sx, sy);
              else ctx.lineTo(sx, sy);
            });
            ctx.closePath();
            ctx.fill();
            ctx.stroke();
            const [lx, ly] = worldToScreen(rings[0][0][0], rings[0][0][1], camera, w, h);
            ctx.setLineDash([]);
            ctx.fillStyle = "#ffffff";
            ctx.font = "600 11px Inter, sans-serif";
            ctx.fillText(`+ ${ov.label}`, lx + 6, ly - 6);
          }
        } else if (g.geometry_type === "LineString") {
          const pts = g.coordinates as Array<[number, number]>;
          if (pts.length >= 2) {
            ctx.beginPath();
            pts.forEach(([px, py], i) => {
              const [sx, sy] = worldToScreen(px, py, camera, w, h);
              if (i === 0) ctx.moveTo(sx, sy);
              else ctx.lineTo(sx, sy);
            });
            ctx.stroke();
          }
        } else if (g.geometry_type === "Point") {
          const [px, py] = g.coordinates as [number, number];
          const [sx, sy] = worldToScreen(px, py, camera, w, h);
          ctx.setLineDash([]);
          ctx.beginPath();
          ctx.arc(sx, sy, 7.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = "#ffffff";
          ctx.font = "600 11px Inter, sans-serif";
          ctx.fillText(`+ ${ov.label}`, sx + 11, sy + 4);
        }
        ctx.restore();
      }
    }

    // 8. Tool hover cursor (chunk highlight or metric brush radius)
    if (tool === "activate_chunk" && !spacePressed) {
      const [hcx, hcy] = worldToChunk(cursorWorld[0], cursorWorld[1], chunkSizeM);
      const [sx0, sy0] = worldToScreen(hcx * chunkSizeM, (hcy + 1) * chunkSizeM, camera, w, h);
      const chunkPx = chunkSizeM * camera.pixelsPerMeter;
      ctx.save();
      ctx.strokeStyle = "#4da3ff";
      ctx.fillStyle = "rgba(77, 163, 255, 0.12)";
      ctx.lineWidth = 2;
      ctx.fillRect(sx0, sy0, chunkPx, chunkPx);
      ctx.strokeRect(sx0, sy0, chunkPx, chunkPx);
      ctx.restore();
    } else if ((tool === "brush_paint" || tool === "brush_erase") && !spacePressed) {
      const [csx, csy] = worldToScreen(cursorWorld[0], cursorWorld[1], camera, w, h);
      ctx.save();
      ctx.strokeStyle = tool === "brush_paint" ? "#68d391" : "#fc8181";
      ctx.lineWidth = 1.75;
      ctx.beginPath();
      ctx.arc(csx, csy, Math.max(2, brushRadiusM * camera.pixelsPerMeter), 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    // 9. Inspected coordinate reticle
    if (inspectedPoint) {
      const [ix, iy] = worldToScreen(inspectedPoint[0], inspectedPoint[1], camera, w, h);
      ctx.save();
      ctx.strokeStyle = "#f6e05e";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(ix, iy, 7, 0, Math.PI * 2);
      ctx.moveTo(ix - 12, iy);
      ctx.lineTo(ix + 12, iy);
      ctx.moveTo(ix, iy - 12);
      ctx.lineTo(ix, iy + 12);
      ctx.stroke();
      ctx.restore();
    }
  }, [
    viewport,
    camera,
    chunkSizeM,
    activeChunks,
    layers,
    instances,
    previewOverlays,
    tool,
    brushRadiusM,
    draftVertices,
    cursorWorld,
    inspectedPoint,
    spacePressed,
    renderTick,
  ]);

  const stampInterpolated = useCallback(
    (fromPt: [number, number], toPt: [number, number]) => {
      const stroke = strokeOverlayRef.current;
      if (!stroke) return;
      const layerState = layers.find((l) => l.layer.layer_id === stroke.layerId);
      if (!layerState) return;
      const cellSizeM = layerState.layer.cell_size_m;
      const n = Math.round(chunkSizeM / cellSizeM);

      const getOrInit = (cx: number, cy: number): RasterTileBuffer | null => {
        const key = chunkKey(cx, cy);
        if (!activeChunks.has(key)) return null;
        let working = stroke.workingChunks.get(key);
        if (!working) {
          const existing = layerState.chunks.get(key);
          working = existing ? cloneTile(existing) : createEmptyTile(n);
          stroke.workingChunks.set(key, working);
        }
        return working;
      };

      const dist = Math.hypot(toPt[0] - fromPt[0], toPt[1] - fromPt[1]);
      const step = Math.max(1, Math.min(cellSizeM * 0.5, brushRadiusM * 0.5));
      const count = Math.max(1, Math.ceil(dist / step));
      for (let i = 0; i <= count; i++) {
        const t = i / count;
        const wx = fromPt[0] + (toPt[0] - fromPt[0]) * t;
        const wy = fromPt[1] + (toPt[1] - fromPt[1]) * t;
        stampCircleBrush(
          getOrInit,
          chunkSizeM,
          cellSizeM,
          wx,
          wy,
          brushRadiusM,
          stroke.mode,
          brushValue,
          stroke.touchedKeys,
        );
      }
      stroke.lastWorldPt = toPt;
    },
    [activeChunks, brushRadiusM, brushValue, chunkSizeM, layers],
  );

  const handlePointerDown = async (e: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const worldPt = screenToWorld(sx, sy, camera, viewport.width, viewport.height);
    setCursorWorld(worldPt);
    e.currentTarget.setPointerCapture(e.pointerId);

    // Middle button or Spacebar or Pan/Inspect tool -> start camera pan (click without drag inspects!)
    if (e.button === 1 || spacePressed || tool === "pan_inspect") {
      panDragRef.current = {
        startSx: sx,
        startSy: sy,
        startCenterX: camera.centerX,
        startCenterY: camera.centerY,
        moved: false,
      };
      return;
    }

    if (e.button !== 0) return;

    if (tool === "activate_chunk") {
      const [cx, cy] = worldToChunk(worldPt[0], worldPt[1], chunkSizeM);
      const set = new Set<string>([chunkKey(cx, cy)]);
      chunkDragRef.current = set;
      return;
    }

    if (tool === "brush_paint" || tool === "brush_erase") {
      if (!activeLayerId) return;
      strokeOverlayRef.current = {
        layerId: activeLayerId,
        mode: tool === "brush_paint" ? "paint" : "erase_unknown",
        workingChunks: new Map(),
        touchedKeys: new Set(),
        lastWorldPt: worldPt,
      };
      stampInterpolated(worldPt, worldPt);
      setRenderTick((v) => v + 1);
      return;
    }

    if (tool === "draw_vector") {
      onAddDraftVertex([Number(worldPt[0].toFixed(2)), Number(worldPt[1].toFixed(2))]);
      return;
    }

    if (tool === "place_definition_instance" && onPlaceDefinitionPoint) {
      onPlaceDefinitionPoint([Number(worldPt[0].toFixed(2)), Number(worldPt[1].toFixed(2))]);
    }
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const worldPt = screenToWorld(sx, sy, camera, viewport.width, viewport.height);
    setCursorWorld(worldPt);

    if (panDragRef.current) {
      const dx = sx - panDragRef.current.startSx;
      const dy = sy - panDragRef.current.startSy;
      if (Math.hypot(dx, dy) > 3) {
        panDragRef.current.moved = true;
      }
      setCamera((prev) => ({
        ...prev,
        centerX: panDragRef.current!.startCenterX - dx / prev.pixelsPerMeter,
        centerY: panDragRef.current!.startCenterY + dy / prev.pixelsPerMeter,
      }));
      return;
    }

    if (chunkDragRef.current) {
      const [cx, cy] = worldToChunk(worldPt[0], worldPt[1], chunkSizeM);
      chunkDragRef.current.add(chunkKey(cx, cy));
      return;
    }

    if (strokeOverlayRef.current) {
      stampInterpolated(strokeOverlayRef.current.lastWorldPt, worldPt);
      setRenderTick((v) => v + 1);
    }
  };

  const handlePointerUp = async (e: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const worldPt = screenToWorld(sx, sy, camera, viewport.width, viewport.height);

    if (panDragRef.current) {
      const wasClick = !panDragRef.current.moved && tool === "pan_inspect" && !spacePressed && e.button === 0;
      panDragRef.current = null;
      if (wasClick) {
        onInspectPoint(Number(worldPt[0].toFixed(2)), Number(worldPt[1].toFixed(2)));
      }
      return;
    }

    if (chunkDragRef.current) {
      const keys = [...chunkDragRef.current];
      chunkDragRef.current = null;
      const toActivate: Array<[number, number]> = keys
        .filter((k) => !activeChunks.has(k))
        .map((k) => {
          const [cxS, cyS] = k.split(":");
          return [Number(cxS), Number(cyS)];
        });
      if (toActivate.length > 0) {
        await onActivateChunks(toActivate);
      }
      return;
    }

    if (strokeOverlayRef.current) {
      const stroke = strokeOverlayRef.current;
      strokeOverlayRef.current = null;
      if (stroke.touchedKeys.size > 0) {
        const patchChunks: Array<{ cx: number; cy: number; wsr1_b64: string | null }> = [];
        for (const key of stroke.touchedKeys) {
          const [cxS, cyS] = key.split(":");
          const tile = stroke.workingChunks.get(key);
          if (!tile || !hasAnyValidCell(tile)) {
            patchChunks.push({ cx: Number(cxS), cy: Number(cyS), wsr1_b64: null });
          } else {
            patchChunks.push({
              cx: Number(cxS),
              cy: Number(cyS),
              wsr1_b64: bytesToBase64(encodeWsr1(tile)),
            });
          }
        }
        await onCommitBrushPatch(stroke.layerId, stroke.mode, patchChunks);
      }
      setRenderTick((v) => v + 1);
    }
  };

  const handleWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    e.preventDefault();
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    setCamera((prev) => zoomAroundScreenPoint(prev, sx, sy, viewport.width, viewport.height, factor));
  };

  const [curCx, curCy] = worldToChunk(cursorWorld[0], cursorWorld[1], chunkSizeM);
  const scaleM = niceScaleMeters(camera.pixelsPerMeter);
  const scalePx = Math.round(scaleM * camera.pixelsPerMeter);

  return (
    <div ref={containerRef} className="canvas-stage">
      <canvas
        ref={canvasRef}
        data-testid="planar-map-canvas"
        style={{
          width: "100%",
          height: "100%",
          display: "block",
          cursor: spacePressed
            ? "grab"
            : tool === "pan_inspect"
              ? "crosshair"
              : tool === "activate_chunk"
                ? "cell"
                : "crosshair",
        }}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onWheel={handleWheel}
      />

      <div className="hud-bar">
        <div className="hud-pill" data-testid="scale-bar">
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <div
              style={{
                width: scalePx,
                height: 6,
                borderLeft: "2px solid #e6edf5",
                borderRight: "2px solid #e6edf5",
                borderBottom: "2px solid #e6edf5",
              }}
            />
            <span>{scaleM >= 1000 ? `${scaleM / 1000} km` : `${scaleM} m`}</span>
          </div>
        </div>

        <div className="hud-pill" data-testid="coord-readout">
          X: {cursorWorld[0].toFixed(1)} m &nbsp;|&nbsp; Y: {cursorWorld[1].toFixed(1)} m &nbsp;|&nbsp;
          Chunk ({curCx}, {curCy}) {activeChunks.has(chunkKey(curCx, curCy)) ? "[Active]" : "[Uncharted]"}
          &nbsp;|&nbsp; Zoom: {camera.pixelsPerMeter.toFixed(2)} px/m
          {tool === "draw_vector" ? ` | Drawing ${vectorGeometryMode} (${draftVertices.length} pts)` : ""}
        </div>
      </div>
    </div>
  );
};
