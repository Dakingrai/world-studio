/**
 * Milestone 4 Stage M4a — Pluggable Read-Only Rough 3D Viewer Workspace (ADR-006).
 *
 * Uses Three.js + OrbitControls over pure sceneBuilder.ts meshes. Viewing historical snapshots
 * uses GET /api/worlds/{id}/snapshots/{snap_id}/state in a strictly read-only "Viewing snapshot"
 * mode without mutating the live world (Restore stays exclusively in the History workspace).
 */

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  type CalendarReadout,
  type DefinitionRecord,
  type ExplainTrace,
  type InstanceRecord,
  type RegisteredArchetype,
  type RelationshipRecord,
  type SnapshotSummary,
  type SnapshotWorldState,
  type WorldClockState,
  type WorldRecord,
  api,
} from "../api";
import { CausalExplanationPanel } from "../components/CausalExplanationPanel";
import type { LayerRenderState } from "../map/PlanarMapCanvas";
import { chunkKey } from "../map/coords";
import { base64ToBytes, decodeWsr1 } from "../map/wsr1";
import { buildWorldScene3D } from "./sceneBuilder";
import { ThreeVillageRenderer } from "./threeRenderer";
import { DEFAULT_VIEWER_CONFIG } from "./viewerConfig";

interface SeasonBand {
  season_id: string;
  name: string;
  start_day_of_year: number;
  duration_days: number;
}

interface DecodedSnapshotView {
  raw: SnapshotWorldState;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
}

interface Explore3DWorkspaceProps {
  world: WorldRecord;
  clock: WorldClockState | null;
  calendar: CalendarReadout | null;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
  archetypes: RegisteredArchetype[];
  definitions: DefinitionRecord[];
  singletons: InstanceRecord[];
  instances: InstanceRecord[];
  relationships: RelationshipRecord[];
  clockBusy: boolean;
  isPlayingClock: boolean;
  onTogglePlayClock: () => void;
  onPausePlayClock: () => void;
  onAdvanceClock: (payload: { ticks?: number; until?: "next_day" | "next_season" }) => Promise<void>;
  onJumpToEntity: (instanceId: string) => void;
  onJumpTo2DMap: (xM: number, yM: number) => void;
}

const SEASON_BAND_COLORS = [
  "rgba(45, 164, 128, 0.35)",
  "rgba(37, 118, 210, 0.38)",
  "rgba(208, 152, 54, 0.35)",
  "rgba(196, 98, 52, 0.35)",
];

function decodeSnapshotLayers(raw: SnapshotWorldState): DecodedSnapshotView {
  const activeSet = new Set(raw.active_chunks.map(([cx, cy]) => chunkKey(cx, cy)));
  const decodedLayers: LayerRenderState[] = raw.layers.map((entry) => {
    const m = new Map<string, ReturnType<typeof decodeWsr1>>();
    for (const ch of entry.chunks) {
      m.set(chunkKey(ch.cx, ch.cy), decodeWsr1(base64ToBytes(ch.wsr1_b64)));
    }
    return {
      layer: entry.layer,
      visible: true,
      opacity: 1.0,
      chunks: m,
    };
  });
  return { raw, activeChunks: activeSet, layers: decodedLayers };
}

export const Explore3DWorkspace: React.FC<Explore3DWorkspaceProps> = ({
  world,
  clock,
  calendar,
  activeChunks,
  layers,
  archetypes,
  definitions,
  singletons,
  instances,
  relationships,
  clockBusy,
  isPlayingClock,
  onTogglePlayClock,
  onPausePlayClock,
  onAdvanceClock,
  onJumpToEntity,
  onJumpTo2DMap,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const rendererRef = useRef<ThreeVillageRenderer | null>(null);

  const [viewportSize, setViewportSize] = useState<{ w: number; h: number }>({ w: 960, h: 600 });
  const [cameraTick, setCameraTick] = useState(0);
  const verticalExaggeration = DEFAULT_VIEWER_CONFIG.defaultVerticalExaggeration;
  const [showMoistureOverlay, setShowMoistureOverlay] = useState(true);
  const [showAmbientFlora, setShowAmbientFlora] = useState(true);
  const [showIllustrativeRoutine, setShowIllustrativeRoutine] = useState(true);
  const [showLabels, setShowLabels] = useState(false);
  const [painterlyFilter, setPainterlyFilter] = useState(
    DEFAULT_VIEWER_CONFIG.defaultPainterlyFilter,
  );
  const [saturation, setSaturation] = useState(DEFAULT_VIEWER_CONFIG.defaultSaturation);
  const [activePresetId, setActivePresetId] = useState<string>("walking_village");
  const [timeOfDayHours, setTimeOfDayHours] = useState(10.5);
  const [selectedEntityId, setSelectedEntityId] = useState<string | null>(null);
  const [explainTrace, setExplainTrace] = useState<ExplainTrace | null>(null);
  const [webglError, setWebglError] = useState<string | null>(null);

  // Strictly read-only historical snapshot inspection state (NEVER mutates live world!)
  const [snapshots, setSnapshots] = useState<SnapshotSummary[]>([]);
  const [viewingSnapshot, setViewingSnapshot] = useState<DecodedSnapshotView | null>(null);
  const [snapshotLoading, setSnapshotLoading] = useState(false);

  // Switch between live world state and read-only historical snapshot view
  const effectiveClock = viewingSnapshot ? viewingSnapshot.raw.clock : clock;
  const effectiveCalendar = viewingSnapshot ? viewingSnapshot.raw.calendar : calendar;
  const effectiveChunks = viewingSnapshot ? viewingSnapshot.activeChunks : activeChunks;
  const effectiveLayers = viewingSnapshot ? viewingSnapshot.layers : layers;
  const effectiveArchetypes = viewingSnapshot ? viewingSnapshot.raw.archetypes : archetypes;
  const effectiveDefinitions = viewingSnapshot ? viewingSnapshot.raw.definitions : definitions;
  const effectiveSingletons = viewingSnapshot ? viewingSnapshot.raw.singletons : singletons;
  const effectiveInstances = viewingSnapshot ? viewingSnapshot.raw.instances : instances;
  const effectiveRelationships = viewingSnapshot
    ? viewingSnapshot.raw.relationships
    : relationships;
  const effectiveSeed = effectiveClock?.prng_seed ?? world.prng_seed;
  const isViewingPast = viewingSnapshot !== null;

  // Reset past-snapshot view whenever active world switches
  useEffect(() => {
    setViewingSnapshot(null);
    setSelectedEntityId(null);
    setExplainTrace(null);
  }, [world.world_id]);

  // Extract orbital calendar metadata purely read-only from effective singletons
  const calendarMeta = useMemo(() => {
    let daysPerYear = 360;
    let dayLengthS = 86400;
    let seasons: SeasonBand[] = [];

    const archMap = new Map(
      effectiveArchetypes.map((a) => [`${a.archetype_id}@${a.archetype_version}`, a]),
    );
    for (const sing of effectiveSingletons) {
      const arch = archMap.get(`${sing.archetype_id}@${sing.archetype_version}`);
      if (!arch) continue;
      for (const f of arch.spec.instance_fields) {
        const pv = sing.properties[f.name];
        if (!pv || pv.epistemic_state === "unknown" || pv.value == null) continue;
        if (f.semantics === "days_per_year" && typeof pv.value === "number" && pv.value > 0) {
          daysPerYear = pv.value;
        } else if (f.semantics === "day_length" && typeof pv.value === "number" && pv.value > 0) {
          dayLengthS = pv.value;
        } else if (f.semantics === "seasons" && Array.isArray(pv.value)) {
          seasons = pv.value
            .filter((x): x is Record<string, unknown> => typeof x === "object" && x !== null)
            .map((s) => ({
              season_id: String(s.season_id ?? ""),
              name: String(s.name ?? s.season_id ?? "Season"),
              start_day_of_year: Number(s.start_day_of_year ?? 0),
              duration_days: Number(s.duration_days ?? 0),
            }));
        }
      }
    }
    const ticksPerDay = Math.max(
      1,
      Math.round(dayLengthS / Math.max(1, effectiveClock?.seconds_per_tick ?? 86400)),
    );
    return { daysPerYear, dayLengthS, seasons, ticksPerDay };
  }, [effectiveArchetypes, effectiveSingletons, effectiveClock?.seconds_per_tick]);

  const currentDayOfYear = effectiveCalendar?.day_of_year ?? 0;
  const [targetDaySlider, setTargetDaySlider] = useState<number>(currentDayOfYear);

  useEffect(() => {
    setTargetDaySlider(currentDayOfYear);
  }, [currentDayOfYear, effectiveClock?.current_tick]);

  useEffect(() => {
    let active = true;
    void api
      .listSnapshots(world.world_id)
      .then((list) => {
        if (active) setSnapshots(list);
      })
      .catch(() => {
        // non-fatal
      });
    return () => {
      active = false;
    };
  }, [world.world_id, clock?.current_tick]);

  // Pure renderer-agnostic scene assembly
  const scene = useMemo(
    () =>
      buildWorldScene3D({
        chunkSizeM: world.chunk_size_m,
        activeChunks: effectiveChunks,
        layers: effectiveLayers,
        archetypes: effectiveArchetypes,
        definitions: effectiveDefinitions,
        instances: effectiveInstances,
        relationships: effectiveRelationships,
        prngSeed: effectiveSeed,
        showAmbientFlora,
        verticalExaggeration,
        showMoistureOverlay,
      }),
    [
      world.chunk_size_m,
      effectiveChunks,
      effectiveLayers,
      effectiveArchetypes,
      effectiveDefinitions,
      effectiveInstances,
      effectiveRelationships,
      effectiveSeed,
      showAmbientFlora,
      verticalExaggeration,
      showMoistureOverlay,
    ],
  );

  // Observe container resize
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const updateSize = () => {
      const rect = el.getBoundingClientRect();
      const w = Math.max(320, Math.floor(rect.width));
      const h = Math.max(240, Math.floor(rect.height));
      setViewportSize({ w, h });
      rendererRef.current?.setViewportSize(w, h);
    };
    updateSize();
    const ro = new ResizeObserver(updateSize);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Initialize Three.js painterly renderer once per canvas mount
  const initializedCameraRef = useRef<string | null>(null);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    try {
      setWebglError(null);
      const renderer = new ThreeVillageRenderer(canvas, {
        onCameraChange: () => setCameraTick((n) => (n + 1) % 1000000),
        initialPainterlyFilter: painterlyFilter,
        initialSaturation: saturation,
      });
      rendererRef.current = renderer;
      if (containerRef.current) {
        const rect = containerRef.current.getBoundingClientRect();
        renderer.setViewportSize(rect.width, rect.height);
      }
      return () => {
        renderer.dispose();
        rendererRef.current = null;
        initializedCameraRef.current = null;
      };
    } catch (err) {
      setWebglError(err instanceof Error ? err.message : String(err));
      return undefined;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Upload painterly world scene into Three.js and apply default Walking eye-level camera on world load
  useEffect(() => {
    const renderer = rendererRef.current;
    if (!renderer) return;
    renderer.setWorldScene(scene, {
      worldId: world.world_id,
      chunkSizeM: world.chunk_size_m,
      activeChunks: effectiveChunks,
      showMoistureOverlay,
      showAmbientFlora,
      verticalExaggeration,
      prngSeed: effectiveSeed,
    });
    if (initializedCameraRef.current !== world.world_id && scene.cameraPresets.length > 0) {
      initializedCameraRef.current = world.world_id;
      const defaultWalk = scene.cameraPresets[0];
      setActivePresetId(defaultWalk.id);
      renderer.applyCameraPreset(defaultWalk, false);
    }
    setCameraTick((n) => n + 1);
  }, [
    scene,
    world.world_id,
    world.chunk_size_m,
    effectiveChunks,
    showMoistureOverlay,
    showAmbientFlora,
    verticalExaggeration,
    effectiveSeed,
  ]);

  useEffect(() => {
    rendererRef.current?.setPainterlyFilter(painterlyFilter);
  }, [painterlyFilter]);

  useEffect(() => {
    rendererRef.current?.setSaturation(saturation);
  }, [saturation]);

  // Update sun direction & sky/fog color in Three.js
  const seasonProgress =
    calendarMeta.daysPerYear > 0 ? currentDayOfYear / calendarMeta.daysPerYear : 0;
  useEffect(() => {
    rendererRef.current?.setSunTime(timeOfDayHours, seasonProgress);
  }, [timeOfDayHours, seasonProgress]);

  useEffect(() => {
    rendererRef.current?.setIllustrativeRoutine(showIllustrativeRoutine);
  }, [showIllustrativeRoutine]);

  // Distinguish click-to-select from OrbitControls drag
  const downPosRef = useRef<{ x: number; y: number } | null>(null);
  const handlePointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    downPosRef.current = { x: e.clientX, y: e.clientY };
  };
  const handlePointerUp = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const start = downPosRef.current;
    downPosRef.current = null;
    if (!start || Math.hypot(e.clientX - start.x, e.clientY - start.y) > 5) return;
    const renderer = rendererRef.current;
    if (!renderer) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const hit = renderer.pickAtScreenPoint(
      e.clientX - rect.left,
      e.clientY - rect.top,
      viewportSize.w,
      viewportSize.h,
      scene.pickables,
    );
    setSelectedEntityId(hit ? hit.instanceId : null);
    setExplainTrace(null);
  };

  // Project crisp 2D HUD labels (only for selected entity when 3D Labels is off, keeping painterly view clean)
  const projectedLabels = useMemo(() => {
    if (!rendererRef.current) return [];
    if (!showLabels && !selectedEntityId) return [];
    const important = scene.pickables.filter((p) => {
      if (p.instanceId === selectedEntityId) return true;
      if (!showLabels) return false;
      return (
        p.visualKind === "storage" ||
        p.visualKind === "field" ||
        p.visualKind === "school" ||
        p.visualKind === "house"
      );
    });
    return rendererRef.current.projectAnchors(important, viewportSize.w, viewportSize.h);
    // cameraTick triggers re-projection whenever OrbitControls moves
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showLabels, scene.pickables, selectedEntityId, viewportSize.w, viewportSize.h, cameraTick]);

  const selectedPickable = useMemo(
    () => scene.pickables.find((p) => p.instanceId === selectedEntityId) ?? null,
    [scene.pickables, selectedEntityId],
  );

  // Keep a selected villager's floating 2D HUD label gliding smoothly above their head as they walk
  useEffect(() => {
    if (selectedPickable?.visualKind !== "inhabitant") return;
    const id = window.setInterval(() => {
      setCameraTick((n) => (n + 1) % 1000000);
    }, 66);
    return () => window.clearInterval(id);
  }, [selectedPickable?.instanceId, selectedPickable?.visualKind]);
  const selectedInstance = useMemo(
    () => effectiveInstances.find((i) => i.instance_id === selectedEntityId) ?? null,
    [effectiveInstances, selectedEntityId],
  );
  const selectedArchetype = useMemo(
    () =>
      selectedInstance
        ? effectiveArchetypes.find(
            (a) =>
              a.archetype_id === selectedInstance.archetype_id &&
              a.archetype_version === selectedInstance.archetype_version,
          ) ?? null
        : null,
    [effectiveArchetypes, selectedInstance],
  );

  const deltaDaysFromSlider = useMemo(() => {
    if (isViewingPast) return 0;
    const rawDelta = Math.round(targetDaySlider - currentDayOfYear);
    if (rawDelta === 0) return 0;
    if (rawDelta > 0) return rawDelta;
    return Math.round(calendarMeta.daysPerYear + rawDelta);
  }, [isViewingPast, targetDaySlider, currentDayOfYear, calendarMeta.daysPerYear]);

  const targetSeasonForSlider = useMemo(() => {
    for (const s of calendarMeta.seasons) {
      if (
        targetDaySlider >= s.start_day_of_year &&
        targetDaySlider < s.start_day_of_year + s.duration_days
      ) {
        return s.name;
      }
    }
    return null;
  }, [calendarMeta.seasons, targetDaySlider]);

  const handleSelectSnapshotView = async (snapshotId: string) => {
    if (!snapshotId) {
      setViewingSnapshot(null);
      setExplainTrace(null);
      return;
    }
    onPausePlayClock();
    setSnapshotLoading(true);
    try {
      const snapState = await api.getSnapshotState(world.world_id, snapshotId);
      setViewingSnapshot(decodeSnapshotLayers(snapState));
      setExplainTrace(null);
    } catch (err) {
      setWebglError(err instanceof Error ? err.message : String(err));
    } finally {
      setSnapshotLoading(false);
    }
  };

  return (
    <div className="viewer3d-layout" data-testid="explore3d-workspace">
      {/* READ-ONLY HISTORICAL SNAPSHOT BANNER (ADR-006: Never mutates live world!) */}
      {viewingSnapshot && (
        <div className="viewer3d-snapshot-banner" data-testid="v3d-viewing-snapshot-banner">
          <div className="inline-row" style={{ gap: 10 }}>
            <span className="badge badge-pinned">READ-ONLY PAST VIEW</span>
            <strong>Viewing snapshot: {viewingSnapshot.raw.snapshot.label}</strong>
            <span className="muted mono">
              (Snapshot Tick {viewingSnapshot.raw.snapshot.world_tick} • Live World stays at Tick{" "}
              {clock?.current_tick ?? 0})
            </span>
          </div>
          <button
            type="button"
            className="primary"
            data-testid="v3d-return-live-btn"
            onClick={() => {
              setViewingSnapshot(null);
              setExplainTrace(null);
            }}
          >
            Return to Live World (Tick {clock?.current_tick ?? 0})
          </button>
        </div>
      )}

      {/* TOP 3D TIMELINE & DAY / SEASON SLIDER BAR */}
      <div className="viewer3d-timebar">
        <div className="viewer3d-time-controls">
          <button
            type="button"
            className={isPlayingClock ? "primary" : ""}
            disabled={isViewingPast}
            data-testid="v3d-play-pause-btn"
            onClick={onTogglePlayClock}
            title={isViewingPast ? "Return to Live World to advance clock" : undefined}
          >
            {isPlayingClock ? "⏸ Pause" : "▶ Play"}
          </button>
          <button
            type="button"
            disabled={isViewingPast || clockBusy || isPlayingClock}
            data-testid="v3d-step-day-btn"
            onClick={() => void onAdvanceClock({ ticks: calendarMeta.ticksPerDay })}
          >
            +1 Day
          </button>
          <button
            type="button"
            disabled={
              isViewingPast ||
              clockBusy ||
              isPlayingClock ||
              effectiveCalendar?.epistemic_state !== "derived" ||
              !effectiveCalendar?.active_season_id
            }
            data-testid="v3d-next-season-btn"
            onClick={() => void onAdvanceClock({ until: "next_season" })}
          >
            Next Season ⏭
          </button>
          <div className="viewer3d-date-pill mono" data-testid="v3d-calendar-pill">
            {effectiveCalendar?.epistemic_state === "derived" ? (
              <>
                Yr {effectiveCalendar.year}, Day {effectiveCalendar.day_of_year}
                {effectiveCalendar.active_season_name
                  ? ` • ${effectiveCalendar.active_season_name}`
                  : ""}
              </>
            ) : (
              <>Tick {effectiveClock?.current_tick ?? 0}</>
            )}
          </div>
        </div>

        {/* ORBITAL YEAR & SEASON SLIDER */}
        <div className="viewer3d-season-scrubber">
          <div className="viewer3d-season-track">
            {calendarMeta.seasons.map((s, idx) => {
              const leftPct = (s.start_day_of_year / calendarMeta.daysPerYear) * 100;
              const widthPct = (s.duration_days / calendarMeta.daysPerYear) * 100;
              return (
                <div
                  key={s.season_id}
                  className="viewer3d-season-band"
                  style={{
                    left: `${leftPct}%`,
                    width: `${widthPct}%`,
                    background: SEASON_BAND_COLORS[idx % SEASON_BAND_COLORS.length],
                  }}
                  title={`${s.name} (Day ${s.start_day_of_year}–${s.start_day_of_year + s.duration_days})`}
                >
                  <span>{s.name}</span>
                </div>
              );
            })}
            <input
              type="range"
              aria-label="Orbital Day and Season Slider"
              data-testid="v3d-orbital-day-slider"
              className="viewer3d-range-overlay"
              min={0}
              max={Math.max(1, Math.floor(calendarMeta.daysPerYear - 1))}
              step={1}
              value={targetDaySlider}
              disabled={isViewingPast || clockBusy || isPlayingClock}
              onChange={(e) => setTargetDaySlider(Number(e.target.value))}
            />
          </div>
          {deltaDaysFromSlider > 0 && !isViewingPast && (
            <button
              type="button"
              className="primary"
              disabled={clockBusy || isPlayingClock}
              data-testid="v3d-jump-to-day-btn"
              onClick={() =>
                void onAdvanceClock({
                  ticks: deltaDaysFromSlider * calendarMeta.ticksPerDay,
                })
              }
            >
              Advance +{deltaDaysFromSlider}d → Day {targetDaySlider}
              {targetSeasonForSlider ? ` (${targetSeasonForSlider})` : ""}
            </button>
          )}
        </div>

        {/* TIME-OF-DAY SUN LIGHTING SLIDER & READ-ONLY PAST SNAPSHOT VIEWER */}
        <div className="viewer3d-sun-controls">
          <label className="inline-row" style={{ gap: 6, fontSize: 11 }}>
            <span className="muted">
              Sun {Math.floor(timeOfDayHours).toString().padStart(2, "0")}:
              {Math.round((timeOfDayHours % 1) * 60)
                .toString()
                .padStart(2, "0")}
            </span>
            <input
              type="range"
              aria-label="Time of Day Sun Lighting"
              data-testid="v3d-sun-slider"
              min={5.5}
              max={18.5}
              step={0.25}
              value={timeOfDayHours}
              onChange={(e) => setTimeOfDayHours(Number(e.target.value))}
              style={{ width: 88 }}
            />
          </label>
          {snapshots.length > 0 && (
            <select
              aria-label="Inspect Historical Snapshot (Read-Only)"
              data-testid="v3d-snapshot-view-select"
              value={viewingSnapshot?.raw.snapshot.snapshot_id ?? ""}
              disabled={snapshotLoading || clockBusy}
              onChange={(e) => void handleSelectSnapshotView(e.target.value)}
            >
              <option value="">
                Live World (Tick {clock?.current_tick ?? 0}) • {snapshots.length} Snapshots
              </option>
              {[...snapshots].reverse().map((s) => (
                <option key={s.snapshot_id} value={s.snapshot_id}>
                  View Snapshot: {s.label} (Tick {s.world_tick})
                </option>
              ))}
            </select>
          )}
        </div>
      </div>

      {/* MAIN 3D VIEWPORT + OVERLAYS */}
      <div className="viewer3d-stage-wrap">
        <div ref={containerRef} className="viewer3d-canvas-container">
          {webglError && (
            <div className="error-banner" style={{ margin: 24 }}>
              3D Viewer Error: {webglError}
            </div>
          )}
          <canvas
            ref={canvasRef}
            data-testid="v3d-webgl-canvas"
            className="viewer3d-canvas"
            style={{ display: webglError ? "none" : "block" }}
            onPointerDown={handlePointerDown}
            onPointerUp={handlePointerUp}
          />

          {/* FLOATING STORAGE, CROP GROWTH & LANDMARK HUD BADGES */}
          <div className="viewer3d-hud-layer">
            {projectedLabels.map(({ entity, x, y }) => {
              const isSelected = entity.instanceId === selectedEntityId;
              return (
                <button
                  key={entity.instanceId}
                  type="button"
                  className={`viewer3d-floating-label kind-${entity.visualKind} ${isSelected ? "selected" : ""}`}
                  style={{ left: `${x}px`, top: `${y}px` }}
                  onClick={() => {
                    setSelectedEntityId(entity.instanceId);
                    setExplainTrace(null);
                  }}
                >
                  <span className="v3d-label-title">{entity.name}</span>
                  <span className="v3d-label-sub">{entity.subtitle}</span>
                  {entity.storageRatio !== null && (
                    <span className="v3d-mini-meter">
                      <span
                        className="v3d-mini-meter-fill storage"
                        style={{ width: `${Math.round(entity.storageRatio * 100)}%` }}
                      />
                    </span>
                  )}
                  {entity.growthProgress !== null && (
                    <span className="v3d-mini-meter">
                      <span
                        className="v3d-mini-meter-fill growth"
                        style={{ width: `${Math.round(entity.growthProgress * 100)}%` }}
                      />
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          {/* BOTTOM-LEFT PAINTERLY CAMERA & STYLE CONTROLS OVERLAY */}
          <div className="viewer3d-toolbar-overlay">
            {scene.cameraPresets.map((preset) => (
              <button
                key={preset.id}
                type="button"
                className={activePresetId === preset.id ? "primary" : ""}
                data-testid={`v3d-cam-${preset.id}`}
                onClick={() => {
                  setActivePresetId(preset.id);
                  rendererRef.current?.applyCameraPreset(preset, true);
                }}
              >
                {preset.label}
              </button>
            ))}
            <label className="v3d-chip-toggle">
              <input
                type="checkbox"
                data-testid="v3d-painterly-filter-toggle"
                checked={painterlyFilter}
                onChange={(e) => setPainterlyFilter(e.target.checked)}
              />
              <span>Painterly filter</span>
            </label>
            <label className="v3d-chip-toggle">
              <span>Saturation {saturation.toFixed(2)}</span>
              <input
                type="range"
                data-testid="v3d-saturation-slider"
                min={0.8}
                max={1.9}
                step={0.01}
                value={saturation}
                onChange={(e) => setSaturation(Number(e.target.value))}
                style={{ width: 68 }}
              />
            </label>
            <label className="v3d-chip-toggle">
              <input
                type="checkbox"
                checked={showMoistureOverlay}
                onChange={(e) => setShowMoistureOverlay(e.target.checked)}
              />
              <span>Seasonal Moisture</span>
            </label>
            <label
              className="v3d-chip-toggle"
              title="Deterministic client-side ambient flora — has no world identity, resource mass, or simulation effect"
            >
              <input
                type="checkbox"
                data-testid="v3d-ambient-flora-toggle"
                checked={showAmbientFlora}
                onChange={(e) => setShowAmbientFlora(e.target.checked)}
              />
              <span>Illustrative vegetation — not world state</span>
            </label>
            <label
              className="v3d-chip-toggle"
              title="Deterministic client-side daily rhythm driven by the Sun slider and existing relationships — no position or activity state is stored in the engine"
            >
              <input
                type="checkbox"
                data-testid="v3d-illustrative-routine-toggle"
                checked={showIllustrativeRoutine}
                onChange={(e) => setShowIllustrativeRoutine(e.target.checked)}
              />
              <span>Illustrative routine (not simulated)</span>
            </label>
            <label className="v3d-chip-toggle">
              <input
                type="checkbox"
                checked={showLabels}
                onChange={(e) => setShowLabels(e.target.checked)}
              />
              <span>3D Labels</span>
            </label>
            <span className="muted mono" style={{ fontSize: 11 }}>
              WASD / Arrows: Walk • Drag: Orbit • Right-Drag: Pan • Scroll: Zoom
            </span>
          </div>
        </div>

        {/* RIGHT READ-ONLY 3D INSPECTOR SIDEBAR */}
        <aside className="sidebar sidebar-right viewer3d-sidebar">
          <section className="section-card">
            <h3 className="section-title">
              3D Scene Summary ({isViewingPast ? "Read-Only Snapshot" : "Painterly M4b Three.js"})
            </h3>
            <div className="inline-row">
              <span className="muted">Mode</span>
              {isViewingPast ? (
                <span className="badge badge-pinned">
                  Snapshot: {viewingSnapshot.raw.snapshot.label}
                </span>
              ) : (
                <span className="badge badge-authored">Live World</span>
              )}
            </div>
            <div className="inline-row">
              <span className="muted">Active Chunks</span>
              <span className="mono">{scene.stats.activeChunkCount}</span>
            </div>
            <div className="inline-row">
              <span className="muted">Terrain Mesh</span>
              <span className="mono">{scene.stats.terrainTriangles.toLocaleString()} tris</span>
            </div>
            <div className="inline-row">
              <span className="muted">3D Entities</span>
              <span className="mono">{scene.stats.entityCount}</span>
            </div>
            {showAmbientFlora && (
              <div className="inline-row">
                <span className="muted">Illustrative Vegetation (Not World State)</span>
                <span className="mono">{scene.stats.ambientFloraCount}</span>
              </div>
            )}
            {scene.stats.unknownTerrainCellsSkipped > 0 && (
              <div className="inline-row">
                <span className="muted">Uncharted Cells Masked</span>
                <span className="badge badge-unknown">{scene.stats.unknownTerrainCellsSkipped}</span>
              </div>
            )}
          </section>

          {/* STORAGE & FIELD QUICK MONITOR */}
          <section className="section-card">
            <h3 className="section-title">Storage & Crop Growth</h3>
            {scene.pickables
              .filter((p) => p.visualKind === "storage" || p.visualKind === "field")
              .map((p) => (
                <div
                  key={p.instanceId}
                  className="v3d-monitor-row"
                  onClick={() => {
                    setSelectedEntityId(p.instanceId);
                    const anchor =
                      rendererRef.current?.getLiveEntityAnchor(p.instanceId) ?? p.labelAnchor;
                    rendererRef.current?.focusOnPoint(anchor, 22);
                  }}
                >
                  <div className="inline-row">
                    <strong style={{ fontSize: 12 }}>{p.name}</strong>
                    <span className="muted mono" style={{ fontSize: 11 }}>
                      {p.storageRatio !== null
                        ? `${Math.round(p.storageRatio * 100)}% full`
                        : p.growthProgress !== null
                          ? `${Math.round(p.growthProgress * 100)}% grown`
                          : ""}
                    </span>
                  </div>
                  <div className="muted" style={{ fontSize: 11 }}>
                    {p.subtitle}
                  </div>
                  {(p.storageRatio !== null || p.growthProgress !== null) && (
                    <div className="v3d-mini-meter" style={{ marginTop: 4 }}>
                      <div
                        className={`v3d-mini-meter-fill ${p.storageRatio !== null ? "storage" : "growth"}`}
                        style={{
                          width: `${Math.round((p.storageRatio ?? p.growthProgress ?? 0) * 100)}%`,
                        }}
                      />
                    </div>
                  )}
                </div>
              ))}
            {!scene.pickables.some(
              (p) => p.visualKind === "storage" || p.visualKind === "field",
            ) && <span className="muted">No storage or cultivated fields placed yet.</span>}
          </section>

          {/* SELECTED 3D ENTITY READ-ONLY INSPECTOR */}
          <section className="section-card">
            <h3 className="section-title">Selected 3D Entity</h3>
            {!selectedInstance || !selectedPickable ? (
              <p className="muted" style={{ margin: 0 }}>
                Click any building, field, granary, tree, cart, or villager in the 3D scene (or its
                floating badge) to inspect its properties.
              </p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div className="inline-row">
                  <strong>{selectedInstance.name}</strong>
                  <span className="badge badge-authored">{selectedInstance.archetype_id}</span>
                </div>
                <span className="muted" style={{ fontSize: 11 }}>
                  {selectedPickable.subtitle}
                </span>
                {selectedPickable.visualKind === "inhabitant" && (
                  <div
                    data-testid="v3d-placement-provenance"
                    style={{
                      padding: "5px 7px",
                      borderRadius: 5,
                      fontSize: 11,
                      background: "var(--bg-panel)",
                      border: "1px solid var(--border)",
                    }}
                  >
                    <div className="inline-row">
                      <span className="muted">Spatial Position</span>
                      <span
                        className={`badge ${
                          selectedPickable.placementKind === "authored"
                            ? "badge-authored"
                            : "badge-unknown"
                        }`}
                      >
                        {selectedPickable.placementKind === "authored"
                          ? "Authored position"
                          : "Illustrative placement"}
                      </span>
                    </div>
                    {selectedPickable.placementNote && (
                      <div className="muted" style={{ marginTop: 3 }}>
                        {selectedPickable.placementNote}
                      </div>
                    )}
                  </div>
                )}

                <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                  {Object.entries(selectedInstance.properties).map(([fname, pv]) => {
                    const fspec = selectedArchetype?.spec.instance_fields.find(
                      (f) => f.name === fname,
                    );
                    const canExplain =
                      !isViewingPast &&
                      (Boolean(fspec?.derived_by_rule) || Boolean(pv.producing_rule_id));
                    return (
                      <div
                        key={fname}
                        style={{
                          padding: "5px 6px",
                          background: "var(--bg-panel)",
                          borderRadius: 5,
                          border: "1px solid var(--border)",
                        }}
                      >
                        <div className="inline-row">
                          <span className="mono" style={{ fontSize: 11 }}>
                            {fspec?.label ?? fname}
                          </span>
                          <span className={`badge badge-${pv.epistemic_state}`}>
                            {pv.epistemic_state}
                          </span>
                        </div>
                        <div className="inline-row" style={{ marginTop: 2 }}>
                          <span className="mono" style={{ fontSize: 12 }}>
                            {typeof pv.value === "number"
                              ? pv.value.toFixed(3).replace(/\.?0+$/, "")
                              : pv.value == null
                                ? "unknown"
                                : String(pv.value)}
                            {pv.si_unit && pv.si_unit !== "1" ? ` ${pv.si_unit}` : ""}
                          </span>
                          {canExplain && (
                            <button
                              type="button"
                              style={{ padding: "2px 6px", fontSize: 10 }}
                              onClick={async () => {
                                const tr = await api.explainTarget(world.world_id, {
                                  target_kind: "instance_property",
                                  instance_id: selectedInstance.instance_id,
                                  field_name: fname,
                                });
                                setExplainTrace(tr);
                              }}
                            >
                              Explain
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>

                {!isViewingPast && (
                  <div className="inline-row">
                    <button
                      type="button"
                      onClick={() => onJumpToEntity(selectedInstance.instance_id)}
                    >
                      Open in Entities
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        onJumpTo2DMap(
                          selectedPickable.labelAnchor[0],
                          selectedPickable.labelAnchor[1],
                        )
                      }
                    >
                      View on 2D Map
                    </button>
                  </div>
                )}
              </div>
            )}
          </section>

          {explainTrace && !isViewingPast && (
            <CausalExplanationPanel trace={explainTrace} onClose={() => setExplainTrace(null)} />
          )}
        </aside>
      </div>
    </div>
  );
};
