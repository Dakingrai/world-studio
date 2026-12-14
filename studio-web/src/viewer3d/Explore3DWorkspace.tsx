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
  worlds?: WorldRecord[];
  onSelectWorld?: (worldId: string) => void;
  onEnterStudio?: () => void;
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
  worlds,
  onSelectWorld,
  onEnterStudio,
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
  const [ambientSoundEnabled, setAmbientSoundEnabled] = useState(false);
  const [showLabels, setShowLabels] = useState(false);
  const [painterlyFilter, setPainterlyFilter] = useState(
    DEFAULT_VIEWER_CONFIG.defaultPainterlyFilter,
  );
  const [saturation, setSaturation] = useState(DEFAULT_VIEWER_CONFIG.defaultSaturation);
  const [activePresetId, setActivePresetId] = useState<string>("village_square");
  const [timeOfDayHours, setTimeOfDayHours] = useState(10.5);
  const [selectedEntityId, setSelectedEntityId] = useState<string | null>(null);
  const [explainTrace, setExplainTrace] = useState<ExplainTrace | null>(null);
  const [webglError, setWebglError] = useState<string | null>(null);
  const [showDisplayPopover, setShowDisplayPopover] = useState(false);
  const [showTimePopover, setShowTimePopover] = useState(false);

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
    const hasWorldGeometry = effectiveLayers.length > 0 || effectiveInstances.length > 0;
    if (
      hasWorldGeometry &&
      initializedCameraRef.current !== world.world_id &&
      scene.cameraPresets.length > 0
    ) {
      initializedCameraRef.current = world.world_id;
      const defaultPreset =
        scene.cameraPresets.find((p) => p.id === "village_square") ?? scene.cameraPresets[0];
      setActivePresetId(defaultPreset.id);
      renderer.applyCameraPreset(defaultPreset, false);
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

  useEffect(() => {
    rendererRef.current?.setAmbientAudioEnabled(ambientSoundEnabled);
  }, [ambientSoundEnabled]);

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
        p.visualKind === "house" ||
        p.visualKind === "barn" ||
        p.visualKind === "well" ||
        p.visualKind === "bridge" ||
        p.visualKind === "pasture"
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
    <div className="world-experience-root" data-testid="explore3d-workspace">
      {/* FULL-BLEED 100vw × 100vh PAINTERLY 3D WORLD */}
      <div ref={containerRef} className="world-canvas-stage">
        {webglError && (
          <div className="error-banner" style={{ margin: 24, position: "relative", zIndex: 20 }}>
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

        {/* FLOATING 3D ENTITY LABELS (only shown when selected or 3D Labels toggled on) */}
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

        {/* READ-ONLY PAST SNAPSHOT BANNER (floating top-center when inspecting history) */}
        {viewingSnapshot && (
          <div className="world-snapshot-pill" data-testid="v3d-viewing-snapshot-banner">
            <span className="world-pill-badge">Past View</span>
            <span>{viewingSnapshot.raw.snapshot.label}</span>
            <button
              type="button"
              className="world-pill-action primary"
              data-testid="v3d-return-live-btn"
              onClick={() => {
                setViewingSnapshot(null);
                setExplainTrace(null);
              }}
            >
              Return to Live
            </button>
          </div>
        )}

        {/* TOP-LEFT FLOATING PLACE & TIME BAR */}
        <div className="world-hud-top-left">
          <div className="world-glass-pill world-place-pill">
            {worlds && worlds.length > 1 && onSelectWorld ? (
              <select
                aria-label="Active World"
                data-testid="world-selector"
                className="world-select-clean"
                value={world.world_id}
                onChange={(e) => onSelectWorld(e.target.value)}
              >
                {worlds.map((w) => (
                  <option key={w.world_id} value={w.world_id}>
                    {w.name}
                  </option>
                ))}
              </select>
            ) : (
              <span className="world-place-name">{world.name}</span>
            )}
            <span className="world-pill-sep" />
            <button
              type="button"
              className="world-date-trigger"
              data-testid="v3d-calendar-pill"
              onClick={() => setShowTimePopover((v) => !v)}
              title="Adjust orbital day, season, or inspect past snapshots"
            >
              {effectiveCalendar?.epistemic_state === "derived" ? (
                <>
                  Yr {effectiveCalendar.year}, Day {effectiveCalendar.day_of_year}
                  {effectiveCalendar.active_season_name
                    ? ` · ${effectiveCalendar.active_season_name}`
                    : ""}
                </>
              ) : (
                <>Tick {effectiveClock?.current_tick ?? 0}</>
              )}
            </button>
            <span className="world-pill-sep" />
            <button
              type="button"
              className={`world-icon-btn ${isPlayingClock ? "active" : ""}`}
              disabled={isViewingPast}
              data-testid="v3d-play-pause-btn"
              onClick={onTogglePlayClock}
              title={isPlayingClock ? "Pause world clock" : "Play world clock"}
            >
              {isPlayingClock ? "⏸" : "▶"}
            </button>
            <button
              type="button"
              className="world-text-btn"
              disabled={isViewingPast || clockBusy || isPlayingClock}
              data-testid="v3d-step-day-btn"
              onClick={() => void onAdvanceClock({ ticks: calendarMeta.ticksPerDay })}
            >
              +1d
            </button>
            <button
              type="button"
              className="world-text-btn"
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
              Next Season
            </button>
          </div>

          {/* COLLAPSIBLE ORBITAL SEASON & SNAPSHOT POPOVER */}
          {showTimePopover && (
            <div className="world-glass-popover world-time-popover">
              <div className="world-popover-label">Orbital Year & Seasons</div>
              <div className="viewer3d-season-track" style={{ minWidth: 260 }}>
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
                  className="world-pill-action primary"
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
              {snapshots.length > 0 && (
                <div style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 4 }}>
                  <div className="world-popover-label">Read-Only Past Snapshots</div>
                  <select
                    aria-label="Inspect Historical Snapshot (Read-Only)"
                    data-testid="v3d-snapshot-view-select"
                    className="world-popover-select"
                    value={viewingSnapshot?.raw.snapshot.snapshot_id ?? ""}
                    disabled={snapshotLoading || clockBusy}
                    onChange={(e) => void handleSelectSnapshotView(e.target.value)}
                  >
                    <option value="">
                      Live World (Tick {clock?.current_tick ?? 0})
                    </option>
                    {[...snapshots].reverse().map((s) => (
                      <option key={s.snapshot_id} value={s.snapshot_id}>
                        {s.label} (Tick {s.world_tick})
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>
          )}
        </div>

        {/* TOP-RIGHT STUDIO ENTRY BUTTON */}
        {onEnterStudio && (
          <div className="world-hud-top-right">
            <button
              type="button"
              className="world-studio-entry-btn"
              data-testid="enter-studio-btn"
              onClick={onEnterStudio}
              title="Open World Studio (Geography, Environment, Ecology, Rules & Administration)"
            >
              <svg
                width="15"
                height="15"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="3" />
                <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z" />
              </svg>
              <span>Studio</span>
            </button>
          </div>
        )}

        {/* FLOATING ON-CLICK ENTITY INSPECTOR CARD (only shown when user clicks something in-world) */}
        {selectedInstance && selectedPickable && (
          <aside className="world-entity-card" data-testid="v3d-selected-entity-card">
            <div className="world-entity-card-header">
              <div>
                <div className="world-entity-card-title">{selectedInstance.name}</div>
                <div className="world-entity-card-sub">{selectedPickable.subtitle}</div>
              </div>
              <button
                type="button"
                className="world-card-close"
                aria-label="Close inspector"
                onClick={() => {
                  setSelectedEntityId(null);
                  setExplainTrace(null);
                }}
              >
                ×
              </button>
            </div>

            {selectedPickable.visualKind === "inhabitant" && (
              <div className="world-entity-note" data-testid="v3d-placement-provenance">
                <span>
                  {selectedPickable.placementKind === "authored"
                    ? "Authored position"
                    : "Illustrative placement"}
                </span>
                {selectedPickable.placementNote && (
                  <p style={{ margin: "3px 0 0", opacity: 0.78 }}>{selectedPickable.placementNote}</p>
                )}
              </div>
            )}

            <div className="world-entity-props">
              {Object.entries(selectedInstance.properties).map(([fname, pv]) => {
                const fspec = selectedArchetype?.spec.instance_fields.find((f) => f.name === fname);
                const canExplain =
                  !isViewingPast &&
                  (Boolean(fspec?.derived_by_rule) || Boolean(pv.producing_rule_id));
                return (
                  <div key={fname} className="world-entity-prop-row">
                    <span className="world-entity-prop-label">{fspec?.label ?? fname}</span>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <span className="mono" style={{ fontSize: 12 }}>
                        {typeof pv.value === "number"
                          ? pv.value.toFixed(2).replace(/\.?0+$/, "")
                          : pv.value == null
                            ? "unknown"
                            : String(pv.value)}
                        {pv.si_unit && pv.si_unit !== "1" ? ` ${pv.si_unit}` : ""}
                      </span>
                      {canExplain && (
                        <button
                          type="button"
                          className="world-mini-btn"
                          onClick={async () => {
                            const tr = await api.explainTarget(world.world_id, {
                              target_kind: "instance_property",
                              instance_id: selectedInstance.instance_id,
                              field_name: fname,
                            });
                            setExplainTrace(tr);
                          }}
                        >
                          Why?
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            {explainTrace && !isViewingPast && (
              <div style={{ marginTop: 8 }}>
                <CausalExplanationPanel trace={explainTrace} onClose={() => setExplainTrace(null)} />
              </div>
            )}

            {!isViewingPast && (
              <div className="world-entity-card-actions">
                <button
                  type="button"
                  className="world-pill-action"
                  onClick={() => onJumpToEntity(selectedInstance.instance_id)}
                >
                  Open in Studio
                </button>
                <button
                  type="button"
                  className="world-pill-action"
                  onClick={() =>
                    onJumpTo2DMap(
                      selectedPickable.labelAnchor[0],
                      selectedPickable.labelAnchor[1],
                    )
                  }
                >
                  Show on Map
                </button>
              </div>
            )}
          </aside>
        )}

        {/* BOTTOM-CENTER FLOATING CAMERA, SUN & DISPLAY DOCK */}
        <div className="world-hud-bottom">
          {showDisplayPopover && (
            <div className="world-glass-popover world-display-popover">
              <label className="world-toggle-row">
                <input
                  type="checkbox"
                  data-testid="v3d-painterly-filter-toggle"
                  checked={painterlyFilter}
                  onChange={(e) => setPainterlyFilter(e.target.checked)}
                />
                <span>Painterly filter</span>
              </label>
              <label className="world-toggle-row">
                <span>Saturation {saturation.toFixed(2)}</span>
                <input
                  type="range"
                  data-testid="v3d-saturation-slider"
                  min={0.8}
                  max={1.9}
                  step={0.01}
                  value={saturation}
                  onChange={(e) => setSaturation(Number(e.target.value))}
                  style={{ width: 92 }}
                />
              </label>
              <label className="world-toggle-row">
                <input
                  type="checkbox"
                  checked={showMoistureOverlay}
                  onChange={(e) => setShowMoistureOverlay(e.target.checked)}
                />
                <span>Seasonal moisture</span>
              </label>
              <label
                className="world-toggle-row"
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
                className="world-toggle-row"
                title="Deterministic client-side daily rhythm driven by the Sun slider and existing relationships"
              >
                <input
                  type="checkbox"
                  data-testid="v3d-illustrative-routine-toggle"
                  checked={showIllustrativeRoutine}
                  onChange={(e) => setShowIllustrativeRoutine(e.target.checked)}
                />
                <span>Illustrative routine (not simulated)</span>
              </label>
              <label className="world-toggle-row">
                <input
                  type="checkbox"
                  data-testid="v3d-ambient-sound-toggle"
                  checked={ambientSoundEnabled}
                  onChange={(e) => setAmbientSoundEnabled(e.target.checked)}
                />
                <span>Ambient soundscape</span>
              </label>
              <label className="world-toggle-row">
                <input
                  type="checkbox"
                  checked={showLabels}
                  onChange={(e) => setShowLabels(e.target.checked)}
                />
                <span>3D labels</span>
              </label>
              <div className="world-controls-hint">
                WASD / Arrows: Walk · Drag: Orbit · Right-Drag: Pan · Scroll: Zoom
              </div>
            </div>
          )}

          <div className="world-glass-pill world-bottom-dock">
            <div className="world-cam-group">
              {scene.cameraPresets.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  className={`world-cam-btn ${activePresetId === preset.id ? "active" : ""}`}
                  data-testid={`v3d-cam-${preset.id}`}
                  onClick={() => {
                    setActivePresetId(preset.id);
                    rendererRef.current?.applyCameraPreset(preset, true);
                  }}
                >
                  {preset.label}
                </button>
              ))}
            </div>
            <span className="world-pill-sep" />
            <label className="world-sun-inline">
              <span>
                ☀ {Math.floor(timeOfDayHours).toString().padStart(2, "0")}:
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
                style={{ width: 82 }}
              />
            </label>
            <span className="world-pill-sep" />
            <button
              type="button"
              className={`world-cam-btn ${showDisplayPopover ? "active" : ""}`}
              data-testid="v3d-display-popover-btn"
              onClick={() => setShowDisplayPopover((v) => !v)}
            >
              Display
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
