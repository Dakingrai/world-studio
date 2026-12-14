import React, { useEffect, useMemo, useRef } from "react";
import type {
  CalendarReadout,
  InstanceRecord,
  RegisteredArchetype,
  WorldRecord,
} from "../api";
import type { LayerRenderState } from "../map/PlanarMapCanvas";

interface EnvironmentOverviewProps {
  world: WorldRecord;
  calendar: CalendarReadout | null;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
  archetypes: RegisteredArchetype[];
  singletons: InstanceRecord[];
  instances: InstanceRecord[];
  onOpenGeography: () => void;
  onOpenFundamentals: () => void;
}

function findSingletonNumber(
  singletons: InstanceRecord[],
  archMap: Map<string, RegisteredArchetype>,
  semantic: string,
): number | null {
  for (const s of singletons) {
    const arch = archMap.get(`${s.archetype_id}@${s.archetype_version}`);
    if (!arch) continue;
    for (const f of arch.spec.instance_fields) {
      if (f.semantics === semantic) {
        const pv = s.properties[f.name];
        if (pv && pv.epistemic_state !== "unknown" && typeof pv.value === "number") {
          return pv.value;
        }
      }
    }
  }
  return null;
}

export const EnvironmentOverview: React.FC<EnvironmentOverviewProps> = ({
  world,
  calendar,
  activeChunks,
  layers,
  archetypes,
  singletons,
  instances,
  onOpenGeography,
  onOpenFundamentals,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const archMap = useMemo(
    () => new Map(archetypes.map((a) => [`${a.archetype_id}@${a.archetype_version}`, a])),
    [archetypes],
  );

  const envStats = useMemo(() => {
    const latDeg = findSingletonNumber(singletons, archMap, "reference_latitude");
    const rainM = findSingletonNumber(singletons, archMap, "mean_annual_rainfall");
    const rainAmp = findSingletonNumber(singletons, archMap, "seasonal_rainfall_amplitude");
    const meanTempK = findSingletonNumber(singletons, archMap, "mean_annual_temp");

    let climateLabel = "Unconfigured";
    if (latDeg !== null || meanTempK !== null) {
      const absLat = latDeg !== null ? Math.abs(latDeg) : null;
      const tempC = meanTempK !== null ? meanTempK - 273.15 : null;
      if ((absLat !== null && absLat < 23.5) || (tempC !== null && tempC >= 22)) {
        climateLabel = rainAmp && rainAmp > 0.35 ? "Tropical (Wet / Dry)" : "Tropical";
      } else if ((absLat !== null && absLat < 50) || (tempC !== null && tempC >= 8)) {
        climateLabel = "Temperate";
      } else {
        climateLabel = "Boreal / Polar";
      }
    }

    const rainLabel =
      rainM !== null ? `${Math.round(rainM * 1000).toLocaleString()} mm` : "Unknown";

    const riverCount = instances.filter((inst) => {
      const arch = archMap.get(`${inst.archetype_id}@${inst.archetype_version}`);
      return Boolean(arch?.spec.roles?.includes("surface_water"));
    }).length;

    const moistLayer = layers.find((l) => l.layer.layer_id === "soil_moisture");
    let meanMoist: number | null = null;
    if (moistLayer && moistLayer.chunks.size > 0) {
      let sum = 0;
      let n = 0;
      for (const tile of moistLayer.chunks.values()) {
        for (let i = 0; i < tile.values.length; i++) {
          if (tile.valid[i]) {
            sum += tile.values[i];
            n++;
          }
        }
      }
      if (n > 0) meanMoist = sum / n;
    }

    let waterSupplyLabel = "Unknown";
    if (meanMoist !== null || riverCount > 0) {
      if ((meanMoist !== null && meanMoist >= 0.55) || (riverCount > 0 && (rainM ?? 0) >= 1.2)) {
        waterSupplyLabel = "Abundant";
      } else if ((meanMoist !== null && meanMoist >= 0.3) || riverCount > 0) {
        waterSupplyLabel = "Moderate / Seasonal";
      } else {
        waterSupplyLabel = "Scarce";
      }
    }

    return {
      climateLabel,
      rainLabel,
      waterSupplyLabel,
      riverCount,
      meanTempC: meanTempK !== null ? `${(meanTempK - 273.15).toFixed(1)} °C` : null,
    };
  }, [singletons, archMap, instances, layers]);

  // Render crisp hillshaded elevation relief map + meandering rivers (matching the editorial mockup)
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const W = 960;
    const H = 520;
    canvas.width = W;
    canvas.height = H;

    ctx.fillStyle = "#eef1ec";
    ctx.fillRect(0, 0, W, H);

    const elevLayer = layers.find((l) => l.layer.layer_id === "elevation");
    const sortedChunks = [...activeChunks].sort();
    if (!elevLayer || sortedChunks.length === 0) {
      ctx.fillStyle = "#8a929e";
      ctx.font = "500 16px -apple-system, BlinkMacSystemFont, 'Inter', sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("No terrain elevation authored yet — open Geography to sculpt terrain", W / 2, H / 2);
      return;
    }

    let minCx = Infinity;
    let minCy = Infinity;
    let maxCx = -Infinity;
    let maxCy = -Infinity;
    for (const k of sortedChunks) {
      const [sx, sy] = k.split(":");
      const cx = Number(sx);
      const cy = Number(sy);
      minCx = Math.min(minCx, cx);
      minCy = Math.min(minCy, cy);
      maxCx = Math.max(maxCx, cx);
      maxCy = Math.max(maxCy, cy);
    }

    const minX = minCx * world.chunk_size_m;
    const minY = minCy * world.chunk_size_m;
    const maxX = (maxCx + 1) * world.chunk_size_m;
    const maxY = (maxCy + 1) * world.chunk_size_m;
    const spanX = Math.max(1, maxX - minX);
    const spanY = Math.max(1, maxY - minY);

    // Sample global elevation range
    let zMin = Infinity;
    let zMax = -Infinity;
    for (const tile of elevLayer.chunks.values()) {
      for (let i = 0; i < tile.values.length; i++) {
        if (tile.valid[i]) {
          zMin = Math.min(zMin, tile.values[i]);
          zMax = Math.max(zMax, tile.values[i]);
        }
      }
    }
    if (!Number.isFinite(zMin)) {
      zMin = 0;
      zMax = 100;
    }
    const zSpan = Math.max(10, zMax - zMin);

    const sampleElev = (wx: number, wy: number): number | null => {
      const cx = Math.floor(wx / world.chunk_size_m);
      const cy = Math.floor(wy / world.chunk_size_m);
      const tile = elevLayer.chunks.get(`${cx}:${cy}`);
      if (!tile) return null;
      const n = tile.cellsPerSide;
      const cellM = world.chunk_size_m / n;
      const fx = (wx - cx * world.chunk_size_m) / cellM - 0.5;
      const fy = (wy - cy * world.chunk_size_m) / cellM - 0.5;
      const c0 = Math.max(0, Math.min(n - 1, Math.floor(fx)));
      const r0 = Math.max(0, Math.min(n - 1, Math.floor(fy)));
      const c1 = Math.min(n - 1, c0 + 1);
      const r1 = Math.min(n - 1, r0 + 1);
      const tx = Math.max(0, Math.min(1, fx - c0));
      const ty = Math.max(0, Math.min(1, fy - r0));
      const i00 = r0 * n + c0;
      const i10 = r0 * n + c1;
      const i01 = r1 * n + c0;
      const i11 = r1 * n + c1;
      if (!tile.valid[i00]) return null;
      const v00 = tile.values[i00];
      const v10 = tile.valid[i10] ? tile.values[i10] : v00;
      const v01 = tile.valid[i01] ? tile.values[i01] : v00;
      const v11 = tile.valid[i11] ? tile.values[i11] : v00;
      return (v00 * (1 - tx) + v10 * tx) * (1 - ty) + (v01 * (1 - tx) + v11 * tx) * ty;
    };

    const img = ctx.createImageData(W, H);
    const data = img.data;
    const epsM = Math.max(2, spanX / 220);

    for (let py = 0; py < H; py++) {
      // North (+Y) at top of map
      const wy = maxY - (py / (H - 1)) * spanY;
      for (let px = 0; px < W; px++) {
        const wx = minX + (px / (W - 1)) * spanX;
        const z = sampleElev(wx, wy);
        const idx = (py * W + px) * 4;
        if (z === null) {
          data[idx] = 236;
          data[idx + 1] = 239;
          data[idx + 2] = 235;
          data[idx + 3] = 255;
          continue;
        }
        const zL = sampleElev(wx - epsM, wy) ?? z;
        const zR = sampleElev(wx + epsM, wy) ?? z;
        const zD = sampleElev(wx, wy - epsM) ?? z;
        const zU = sampleElev(wx, wy + epsM) ?? z;
        const dzdx = (zR - zL) / (2 * epsM);
        const dzdy = (zU - zD) / (2 * epsM);
        // Northwest directional hillshade illumination
        const shade = Math.max(
          0.52,
          Math.min(1.22, 0.88 + (-dzdx * 0.65 + dzdy * 0.55) * 2.2),
        );

        const t = Math.max(0, Math.min(1, (z - zMin) / zSpan));
        // Rich lowland emerald -> lush mid-slope green -> warm sunlit ridge olive-yellow
        let r: number;
        let g: number;
        let b: number;
        if (t < 0.35) {
          const k = t / 0.35;
          r = 46 + k * 74;
          g = 152 + k * 42;
          b = 42 + k * 14;
        } else if (t < 0.72) {
          const k = (t - 0.35) / 0.37;
          r = 120 + k * 66;
          g = 194 + k * 16;
          b = 56 + k * 34;
        } else {
          const k = (t - 0.72) / 0.28;
          r = 186 + k * 38;
          g = 210 + k * 10;
          b = 90 + k * 46;
        }
        data[idx] = Math.max(0, Math.min(255, Math.round(r * shade)));
        data[idx + 1] = Math.max(0, Math.min(255, Math.round(g * shade)));
        data[idx + 2] = Math.max(0, Math.min(255, Math.round(b * shade)));
        data[idx + 3] = 255;
      }
    }
    ctx.putImageData(img, 0, 0);

    // Draw rivers cleanly on top
    const toPx = (wx: number, wy: number): [number, number] => [
      ((wx - minX) / spanX) * W,
      ((maxY - wy) / spanY) * H,
    ];
    for (const inst of instances) {
      if (!inst.geometry || inst.geometry.geometry_type !== "LineString") continue;
      const arch = archMap.get(`${inst.archetype_id}@${inst.archetype_version}`);
      if (!arch?.spec.roles?.includes("surface_water")) continue;
      const pts = inst.geometry.coordinates as number[][];
      if (pts.length < 2) continue;
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.beginPath();
      const [sx, sy] = toPx(pts[0][0], pts[0][1]);
      ctx.moveTo(sx, sy);
      for (let i = 1; i < pts.length; i++) {
        const [x, y] = toPx(pts[i][0], pts[i][1]);
        ctx.lineTo(x, y);
      }
      ctx.strokeStyle = "rgba(42, 134, 150, 0.35)";
      ctx.lineWidth = 10;
      ctx.stroke();
      ctx.strokeStyle = "#6ed3d0";
      ctx.lineWidth = 4.5;
      ctx.stroke();
      ctx.restore();
    }
  }, [activeChunks, layers, instances, archMap, world.chunk_size_m]);

  return (
    <div className="studio-editorial-page" data-testid="studio-environment-overview">
      <div className="studio-page-header">
        <div>
          <h1 className="studio-page-title">Environment editor</h1>
          <p className="studio-page-subtitle">
            {world.name}
            {calendar?.epistemic_state === "derived" && calendar.active_season_name
              ? ` · Year ${calendar.year}, Day ${calendar.day_of_year} (${calendar.active_season_name})`
              : ""}
          </p>
        </div>
        <div className="studio-page-actions">
          <button type="button" className="studio-btn" onClick={onOpenFundamentals}>
            Edit Climate & Sky
          </button>
          <button type="button" className="studio-btn primary" onClick={onOpenGeography}>
            Open Geography Map
          </button>
        </div>
      </div>

      <div className="studio-relief-frame">
        <canvas ref={canvasRef} className="studio-relief-canvas" />
        <button
          type="button"
          className="studio-relief-badge"
          onClick={onOpenGeography}
          title="Open interactive terrain and river editor"
        >
          {activeChunks.size} active {activeChunks.size === 1 ? "chunk" : "chunks"} ·{" "}
          {world.chunk_size_m} m grid
        </button>
      </div>

      <dl className="studio-kv-list">
        <div className="studio-kv-row">
          <dt>Climate</dt>
          <dd>{envStats.climateLabel}</dd>
        </div>
        <div className="studio-kv-row">
          <dt>Annual rainfall</dt>
          <dd>{envStats.rainLabel}</dd>
        </div>
        <div className="studio-kv-row">
          <dt>Water supply</dt>
          <dd>{envStats.waterSupplyLabel}</dd>
        </div>
        {envStats.meanTempC && (
          <div className="studio-kv-row">
            <dt>Mean temperature</dt>
            <dd>{envStats.meanTempC}</dd>
          </div>
        )}
        <div className="studio-kv-row">
          <dt>World seed</dt>
          <dd>{world.prng_seed}</dd>
        </div>
      </dl>
    </div>
  );
};
