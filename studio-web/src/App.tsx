import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  type AuthStatus,
  type CalendarReadout,
  type ConsistencyWarning,
  type DefinitionRecord,
  type ExplainTrace,
  type InstanceRecord,
  type NoteAttachment,
  type NoteRecord,
  type PointInspectionResult,
  type RegisteredArchetype,
  type RelationshipRecord,
  type UndoState,
  type WorldClockState,
  type WorldRecord,
  api,
} from "./api";
import { CausalExplanationPanel } from "./components/CausalExplanationPanel";
import { ArchetypePropertyForm } from "./forms/ArchetypePropertyForm";
import {
  type LayerRenderState,
  type MapTool,
  PlanarMapCanvas,
} from "./map/PlanarMapCanvas";
import { chunkKey } from "./map/coords";
import { base64ToBytes, decodeWsr1 } from "./map/wsr1";
import { AdministrationWorkspace } from "./workspaces/AdministrationWorkspace";
import { CatalogWorkspace } from "./workspaces/CatalogWorkspace";
import { EcologyWorkspace } from "./workspaces/EcologyWorkspace";
import { EntitiesWorkspace } from "./workspaces/EntitiesWorkspace";
import { EnvironmentOverview } from "./workspaces/EnvironmentOverview";
import { GeographyEncyclopediaView } from "./workspaces/GeographyEncyclopediaView";
import { HistoryWorkspace } from "./workspaces/HistoryWorkspace";
import { NotesWorkspace } from "./workspaces/NotesWorkspace";
import { RulesWorkspace } from "./workspaces/RulesWorkspace";
import { ShapeWorldWorkspace } from "./workspaces/ShapeWorldWorkspace";
import { Explore3DWorkspace } from "./viewer3d/Explore3DWorkspace";

export type AppSurface = "world" | "studio";

export type StudioSection =
  | "shape_world"
  | "geography"
  | "environment"
  | "ecology"
  | "inhabitants"
  | "settlements"
  | "technology"
  | "cognition"
  | "history"
  | "rules"
  | "notes"
  | "administration";

export type StudioTab =
  | "world"
  | "explore3d"
  | "catalog"
  | "entities"
  | "rules"
  | "history"
  | "notes";

function isAdminPathname(pathname: string): boolean {
  return pathname === "/admin" || pathname.startsWith("/admin/");
}

export const App: React.FC = () => {
  const [worlds, setWorlds] = useState<WorldRecord[]>([]);
  const [worldsLoaded, setWorldsLoaded] = useState(false);
  const [activeWorldId, setActiveWorldId] = useState<string | null>(null);
  const [activeWorld, setActiveWorld] = useState<WorldRecord | null>(null);
  const [clockState, setClockState] = useState<WorldClockState | null>(null);
  const [calendarReadout, setCalendarReadout] = useState<CalendarReadout | null>(null);
  const [undoState, setUndoState] = useState<UndoState | null>(null);
  const [appSurface, setAppSurfaceState] = useState<AppSurface>(() => {
    if (typeof window !== "undefined") {
      if (isAdminPathname(window.location.pathname)) return "studio";
      const params = new URLSearchParams(window.location.search);
      if (params.get("studio") === "1") return "studio";
    }
    return "world";
  });
  const setAppSurface = useCallback((next: AppSurface) => {
    setAppSurfaceState(next);
    if (typeof window !== "undefined") {
      const targetPath = next === "studio" ? "/admin" : "/";
      if (window.location.pathname !== targetPath) {
        window.history.pushState({}, "", targetPath);
      }
    }
  }, []);
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [studioSection, setStudioSection] = useState<StudioSection>("shape_world");
  const [shapePromptHint, setShapePromptHint] = useState<string | null>(null);
  const [geographyMode, setGeographyMode] = useState<"description" | "map_tools">("description");
  const setActiveTab = useCallback((tab: StudioTab) => {
    if (tab === "explore3d") {
      setAppSurface("world");
      return;
    }
    setAppSurface("studio");
    if (tab === "world") setStudioSection("geography");
    else if (tab === "catalog") setStudioSection("ecology");
    else if (tab === "entities") setStudioSection("inhabitants");
    else if (tab === "rules") setStudioSection("rules");
    else if (tab === "history") setStudioSection("history");
    else if (tab === "notes") setStudioSection("notes");
  }, []);

  // Empty-workspace New World form
  const [newWorldName, setNewWorldName] = useState("");
  const [newChunkSize, setNewChunkSize] = useState(256);
  const [newSeed, setNewSeed] = useState(42);
  const [showCreateWorldModal, setShowCreateWorldModal] = useState(false);

  // Loaded World Data
  const [activeChunks, setActiveChunks] = useState<Set<string>>(new Set());
  const [layers, setLayers] = useState<LayerRenderState[]>([]);
  const [activeLayerId, setActiveLayerId] = useState<string | null>(null);
  const [archetypes, setArchetypes] = useState<RegisteredArchetype[]>([]);
  const [definitions, setDefinitions] = useState<DefinitionRecord[]>([]);
  const [singletons, setSingletons] = useState<InstanceRecord[]>([]);
  const [instances, setInstances] = useState<InstanceRecord[]>([]);
  const [relationships, setRelationships] = useState<RelationshipRecord[]>([]);
  const [notes, setNotes] = useState<NoteRecord[]>([]);
  const [warnings, setWarnings] = useState<ConsistencyWarning[]>([]);
  const [dirtyRuleCount, setDirtyRuleCount] = useState(0);
  const [recalcBusy, setRecalcBusy] = useState(false);
  const [clockBusy, setClockBusy] = useState(false);
  const [isPlayingClock, setIsPlayingClock] = useState(false);
  const playLoopActiveRef = useRef(false);
  const [showRetentionConfig, setShowRetentionConfig] = useState(false);
  const [autoSnapIntervalDraft, setAutoSnapIntervalDraft] = useState<string>("");
  const [autoSnapKeepRecentDraft, setAutoSnapKeepRecentDraft] = useState<number>(10);
  const [autoSnapPerSeasonDraft, setAutoSnapPerSeasonDraft] = useState<boolean>(true);

  // Vector layer visibility & opacity + Sky/Climate Fundamentals drawer
  const [vectorsVisible, setVectorsVisible] = useState(true);
  const [vectorsOpacity, setVectorsOpacity] = useState(1.0);
  const [showFundamentals, setShowFundamentals] = useState(false);
  const [selectedSingletonArchId, setSelectedSingletonArchId] = useState("");

  // Cross-workspace navigation state
  const [focusMapTarget, setFocusMapTarget] = useState<{ x: number; y: number; seq: number } | null>(
    null,
  );
  const [focusedEntityId, setFocusedEntityId] = useState<string | null>(null);
  const [focusedDefinitionId, setFocusedDefinitionId] = useState<string | null>(null);
  const [notesFilterTarget, setNotesFilterTarget] = useState<{
    targetKind: string;
    targetId: string;
  } | null>(null);

  // World Map Tool & Brush state
  const [tool, setTool] = useState<MapTool>("pan_inspect");
  const [brushRadiusM, setBrushRadiusM] = useState(24);
  const [brushValue, setBrushValue] = useState(120);
  const [newLayerId, setNewLayerId] = useState("elevation");
  const [newLayerName, setNewLayerName] = useState("Elevation");
  const [newLayerCellM, setNewLayerCellM] = useState(8);
  const [newLayerUnit, setNewLayerUnit] = useState("m");

  // Direct spatial vector drawing & Map-placed paired instance authoring
  const [showYamlDrawer, setShowYamlDrawer] = useState(false);
  const [yamlInput, setYamlInput] = useState("");
  const [selectedSpatialArchId, setSelectedSpatialArchId] = useState<string>("");
  const [vectorGeometryMode, setVectorGeometryMode] = useState<"Point" | "LineString" | "Polygon">(
    "LineString",
  );
  const [draftVertices, setDraftVertices] = useState<Array<[number, number]>>([]);
  const [vectorName, setVectorName] = useState("");

  // Map-placed paired Definition instance state
  const [placeDefKey, setPlaceDefKey] = useState("");
  const [placeInstName, setPlaceInstName] = useState("");
  const [pendingPlacedCoords, setPendingPlacedCoords] = useState<[number, number] | null>(null);

  // Point Inspection & Causal Explanation state
  const [inspectedPoint, setInspectedPoint] = useState<[number, number] | null>(null);
  const [inspectionResult, setInspectionResult] = useState<PointInspectionResult | null>(null);
  const [pointExplainTrace, setPointExplainTrace] = useState<ExplainTrace | null>(null);
  const [cellPinDrafts, setCellPinDrafts] = useState<Record<string, string>>({});
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const loadWorlds = useCallback(async () => {
    try {
      const list = await api.listWorlds();
      setWorlds(list);
      if (list.length > 0 && !activeWorldId) {
        setActiveWorldId(list[0].world_id);
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    } finally {
      setWorldsLoaded(true);
    }
  }, [activeWorldId]);

  useEffect(() => {
    const onPopState = () => {
      setAppSurfaceState(isAdminPathname(window.location.pathname) ? "studio" : "world");
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    void loadWorlds();
    void api
      .getAuthMe()
      .then((st) => setAuthStatus(st))
      .catch(() => setAuthStatus(null));
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      if (params.get("studio") === "1") {
        params.delete("studio");
        window.history.replaceState({}, "", "/admin");
      }
    }
  }, [loadWorlds]);

  const refreshWorldData = useCallback(async (worldId: string) => {
    try {
      setErrorBanner(null);
      const [
        summary,
        chunkRes,
        layerRecords,
        archList,
        defList,
        singList,
        instList,
        relList,
        noteList,
        rulesRes,
      ] = await Promise.all([
        api.getWorldSummary(worldId),
        api.getActiveChunks(worldId),
        api.listLayers(worldId),
        api.listArchetypes(worldId),
        api.listDefinitions(worldId, true),
        api.listSingletons(worldId),
        api.listInstances(worldId),
        api.listRelationships(worldId),
        api.listNotes(worldId),
        api.getRulesOverview(worldId),
      ]);

      setActiveWorld(summary.world);
      setClockState(summary.clock);
      setAutoSnapIntervalDraft(
        summary.clock.auto_snapshot_interval_ticks != null
          ? String(summary.clock.auto_snapshot_interval_ticks)
          : "",
      );
      setAutoSnapKeepRecentDraft(summary.clock.auto_snapshot_keep_recent ?? 10);
      setAutoSnapPerSeasonDraft(summary.clock.auto_snapshot_keep_one_per_season ?? true);
      setCalendarReadout(summary.calendar);
      setUndoState(summary.undo_state);
      setActiveChunks(new Set(chunkRes.active_chunks.map(([cx, cy]) => chunkKey(cx, cy))));
      setArchetypes(archList);
      setDefinitions(defList);
      setSingletons(singList);
      setInstances(instList.filter((i) => !i.is_singleton));
      setRelationships(relList);
      setNotes(noteList);
      setWarnings(rulesRes.warnings);
      setDirtyRuleCount(rulesRes.dag.total_dirty_rules);

      const chunkMaps = await Promise.all(
        layerRecords.map(async (ly) => {
          const res = await api.getLayerChunks(worldId, ly.layer_id);
          const m = new Map<string, ReturnType<typeof decodeWsr1>>();
          for (const c of res.chunks) {
            m.set(chunkKey(c.cx, c.cy), decodeWsr1(base64ToBytes(c.wsr1_b64)));
          }
          return { layerId: ly.layer_id, map: m };
        }),
      );
      const byId = new Map(chunkMaps.map((x) => [x.layerId, x.map]));

      setLayers((prev) => {
        const prevOrder = prev.map((p) => p.layer.layer_id);
        const prevMeta = new Map(prev.map((p) => [p.layer.layer_id, p]));
        const sortedRecords = [...layerRecords].sort((a, b) => {
          const ia = prevOrder.indexOf(a.layer_id);
          const ib = prevOrder.indexOf(b.layer_id);
          if (ia !== -1 && ib !== -1) return ia - ib;
          if (ia !== -1) return -1;
          if (ib !== -1) return 1;
          if (a.kind !== b.kind) return a.kind === "authored" ? -1 : 1;
          return a.layer_id.localeCompare(b.layer_id);
        });
        return sortedRecords.map((ly) => {
          const existing = prevMeta.get(ly.layer_id);
          const defaultVisible = ly.kind === "authored" || ly.layer_id === "soil_moisture";
          const defaultOpacity = ly.kind === "authored" ? 0.9 : 0.65;
          return {
            layer: ly,
            visible: existing?.visible ?? defaultVisible,
            opacity: existing?.opacity ?? defaultOpacity,
            chunks: byId.get(ly.layer_id) ?? new Map(),
          };
        });
      });

      setActiveLayerId((prev) => {
        if (prev && layerRecords.some((l) => l.layer_id === prev)) return prev;
        const firstAuthored = layerRecords.find((l) => l.kind === "authored");
        return firstAuthored ? firstAuthored.layer_id : null;
      });
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    if (activeWorldId) {
      void refreshWorldData(activeWorldId);
    }
  }, [activeWorldId, refreshWorldData]);

  const refreshActive = useCallback(async () => {
    if (activeWorldId) {
      await refreshWorldData(activeWorldId);
    }
  }, [activeWorldId, refreshWorldData]);

  const stopClockPlayback = useCallback(() => {
    playLoopActiveRef.current = false;
    setIsPlayingClock(false);
  }, []);

  useEffect(() => {
    if (tool !== "pan_inspect") {
      stopClockPlayback();
    }
  }, [tool, stopClockPlayback]);

  useEffect(() => {
    stopClockPlayback();
  }, [activeWorldId, stopClockPlayback]);

  const handleAdvanceClock = useCallback(
    async (payload: { ticks?: number; until?: "next_day" | "next_season" }) => {
      if (!activeWorldId || clockBusy) return;
      stopClockPlayback();
      setClockBusy(true);
      try {
        setErrorBanner(null);
        await api.advanceClock(activeWorldId, payload);
        await refreshWorldData(activeWorldId);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : String(err));
      } finally {
        setClockBusy(false);
      }
    },
    [activeWorldId, clockBusy, refreshWorldData, stopClockPlayback],
  );

  useEffect(() => {
    if (!isPlayingClock || !activeWorldId) return;
    playLoopActiveRef.current = true;
    let cancelled = false;
    const runLoop = async () => {
      while (!cancelled && playLoopActiveRef.current) {
        setClockBusy(true);
        try {
          await api.advanceClock(activeWorldId, { ticks: 1 });
          await refreshWorldData(activeWorldId);
        } catch (err) {
          setErrorBanner(err instanceof Error ? err.message : String(err));
          stopClockPlayback();
          setClockBusy(false);
          break;
        }
        setClockBusy(false);
        await new Promise((r) => window.setTimeout(r, 150));
      }
    };
    void runLoop();
    return () => {
      cancelled = true;
      playLoopActiveRef.current = false;
    };
  }, [isPlayingClock, activeWorldId, refreshWorldData, stopClockPlayback]);

  const singletonArchetypes = useMemo(() => {
    const latestById = new Map<string, RegisteredArchetype>();
    for (const a of archetypes) {
      if (a.spec.kind !== "singleton") continue;
      const cur = latestById.get(a.archetype_id);
      if (!cur || a.archetype_version > cur.archetype_version) {
        latestById.set(a.archetype_id, a);
      }
    }
    return [...latestById.values()];
  }, [archetypes]);

  useEffect(() => {
    if (singletonArchetypes.length > 0 && !selectedSingletonArchId) {
      setSelectedSingletonArchId(singletonArchetypes[0].archetype_id);
    }
  }, [singletonArchetypes, selectedSingletonArchId]);

  const activeSingletonArch = useMemo(
    () => singletonArchetypes.find((a) => a.archetype_id === selectedSingletonArchId) ?? null,
    [singletonArchetypes, selectedSingletonArchId],
  );
  const activeSingletonInstance = useMemo(
    () =>
      activeSingletonArch
        ? (singletons.find((s) => s.archetype_id === activeSingletonArch.archetype_id) ?? null)
        : null,
    [singletons, activeSingletonArch],
  );

  const spatialDirectArchetypes = useMemo(
    () =>
      archetypes.filter(
        (a) =>
          a.spec.kind === "instance_only" &&
          a.spec.geometry.allowed_geometry_types.length > 0,
      ),
    [archetypes],
  );

  const mapPlaceableDefinitions = useMemo(() => {
    return definitions.filter((d) => {
      if (d.is_archived) return false;
      const arch = archetypes.find(
        (a) => a.archetype_id === d.archetype_id && a.archetype_version === d.archetype_version,
      );
      return arch?.spec.kind === "entity_pair" && arch.spec.geometry.allowed_geometry_types.includes("Point");
    });
  }, [definitions, archetypes]);

  useEffect(() => {
    if (spatialDirectArchetypes.length > 0 && !selectedSpatialArchId) {
      const first = spatialDirectArchetypes[0];
      setSelectedSpatialArchId(first.archetype_id);
      setVectorGeometryMode(first.spec.geometry.allowed_geometry_types[0]);
    }
    if (mapPlaceableDefinitions.length > 0 && !placeDefKey) {
      const first = mapPlaceableDefinitions[0];
      setPlaceDefKey(`${first.definition_id}@${first.definition_version}`);
    }
  }, [spatialDirectArchetypes, selectedSpatialArchId, mapPlaceableDefinitions, placeDefKey]);

  const selectedSpatialArch = useMemo(
    () => spatialDirectArchetypes.find((a) => a.archetype_id === selectedSpatialArchId) ?? null,
    [spatialDirectArchetypes, selectedSpatialArchId],
  );

  const selectedPlaceDefArch = useMemo(() => {
    const [did, verS] = placeDefKey.split("@");
    const def = mapPlaceableDefinitions.find(
      (d) => d.definition_id === did && d.definition_version === Number(verS),
    );
    if (!def) return null;
    return (
      archetypes.find(
        (a) => a.archetype_id === def.archetype_id && a.archetype_version === def.archetype_version,
      ) ?? null
    );
  }, [placeDefKey, mapPlaceableDefinitions, archetypes]);

  const handleCreateWorld = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newWorldName.trim()) return;
    try {
      setErrorBanner(null);
      const created = await api.createWorld({
        name: newWorldName.trim(),
        chunk_size_m: newChunkSize,
        prng_seed: newSeed,
      });
      setNewWorldName("");
      setShowCreateWorldModal(false);
      const list = await api.listWorlds();
      setWorlds(list);
      setActiveWorldId(created.world_id);
      setActiveTab("world");
      setInspectedPoint(null);
      setInspectionResult(null);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleInspectPoint = useCallback(
    async (xM: number, yM: number) => {
      if (!activeWorldId) return;
      setInspectedPoint([xM, yM]);
      setPointExplainTrace(null);
      try {
        const res = await api.inspectPoint(activeWorldId, xM, yM);
        setInspectionResult(res);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : String(err));
      }
    },
    [activeWorldId],
  );

  const handleQuickRecalculate = async () => {
    if (!activeWorldId) return;
    try {
      setRecalcBusy(true);
      setErrorBanner(null);
      await api.recalculateRules(activeWorldId, { only_dirty: true });
      await refreshWorldData(activeWorldId);
      if (inspectedPoint) {
        setInspectionResult(
          await api.inspectPoint(activeWorldId, inspectedPoint[0], inspectedPoint[1]),
        );
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    } finally {
      setRecalcBusy(false);
    }
  };

  const handleUndo = async () => {
    if (!activeWorldId) return;
    try {
      await api.undo(activeWorldId);
      await refreshWorldData(activeWorldId);
      if (inspectedPoint) {
        setInspectionResult(await api.inspectPoint(activeWorldId, inspectedPoint[0], inspectedPoint[1]));
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleRedo = async () => {
    if (!activeWorldId) return;
    try {
      await api.redo(activeWorldId);
      await refreshWorldData(activeWorldId);
      if (inspectedPoint) {
        setInspectionResult(await api.inspectPoint(activeWorldId, inspectedPoint[0], inspectedPoint[1]));
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  // On public "/", never flash Studio chrome or empty-workspace forms while loading the 3D world.
  if (appSurface === "world") {
    if (!worldsLoaded || (activeWorldId && !activeWorld)) {
      return (
        <div
          style={{
            width: "100vw",
            height: "100vh",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            background: "linear-gradient(180deg, #dceaf2 0%, #eef5ef 100%)",
            color: "#334155",
            fontFamily: "-apple-system, BlinkMacSystemFont, 'Inter', sans-serif",
            fontSize: 15,
            fontWeight: 500,
          }}
        >
          Loading world…
        </div>
      );
    }
    if (!activeWorld) {
      return (
        <div
          style={{
            width: "100vw",
            height: "100vh",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            background: "linear-gradient(180deg, #dceaf2 0%, #eef5ef 100%)",
            color: "#334155",
            fontFamily: "-apple-system, BlinkMacSystemFont, 'Inter', sans-serif",
            fontSize: 15,
          }}
        >
          {errorBanner || "No world is available yet."}
        </div>
      );
    }
    return (
      <Explore3DWorkspace
        world={activeWorld}
        worlds={worlds}
        onSelectWorld={(wid) => {
          setActiveWorldId(wid);
          setInspectedPoint(null);
          setInspectionResult(null);
        }}
        clock={clockState}
        calendar={calendarReadout}
        activeChunks={activeChunks}
        layers={layers}
        archetypes={archetypes}
        definitions={definitions}
        singletons={singletons}
        instances={instances}
        relationships={relationships}
        clockBusy={clockBusy}
        isPlayingClock={isPlayingClock}
        onTogglePlayClock={() => {
          if (isPlayingClock) {
            stopClockPlayback();
          } else {
            setTool("pan_inspect");
            setIsPlayingClock(true);
          }
        }}
        onPausePlayClock={stopClockPlayback}
        onAdvanceClock={handleAdvanceClock}
        onJumpToEntity={(instId) => {
          setFocusedEntityId(instId);
          setAppSurface("studio");
          setStudioSection("inhabitants");
        }}
        onJumpTo2DMap={(xM, yM) => {
          setFocusMapTarget({ x: xM, y: yM, seq: Date.now() });
          setAppSurface("studio");
          setStudioSection("geography");
        }}
      />
    );
  }

  if (worlds.length === 0 || showCreateWorldModal) {
    return (
      <div className="studio-shell">
        <header className="topbar">
          <div className="topbar-group">
            <span className="brand-title">World Studio</span>
            <span className="muted">Extensible Living Worldbuilding Platform</span>
          </div>
          {worlds.length > 0 && (
            <button onClick={() => setShowCreateWorldModal(false)}>Back to Workspace</button>
          )}
        </header>
        <main className="empty-workspace" data-testid="empty-workspace-view">
          <form className="empty-card" onSubmit={handleCreateWorld}>
            <h2 style={{ margin: 0, fontSize: 18 }}>
              {worlds.length === 0 ? "Empty Studio Workspace" : "Create New World"}
            </h2>
            <p className="muted" style={{ margin: 0, lineHeight: 1.5 }}>
              No demo worlds are pre-seeded. Create a fresh world anchored at planar metric origin{" "}
              <span className="mono">(0, 0) m</span> expanding freely across negative and positive
              coordinates.
            </p>
            {errorBanner && <div className="error-banner">{errorBanner}</div>}
            <div className="field-row">
              <label htmlFor="world-name-input">World Name</label>
              <input
                id="world-name-input"
                data-testid="world-name-input"
                value={newWorldName}
                onChange={(e) => setNewWorldName(e.target.value)}
                placeholder="Enter world name..."
                required
              />
            </div>
            <div className="inline-row">
              <div className="field-row" style={{ flex: 1 }}>
                <label htmlFor="chunk-size-select">Chunk Size (m)</label>
                <select
                  id="chunk-size-select"
                  value={newChunkSize}
                  onChange={(e) => setNewChunkSize(Number(e.target.value))}
                >
                  <option value={64}>64 m × 64 m</option>
                  <option value={128}>128 m × 128 m</option>
                  <option value={256}>256 m × 256 m</option>
                  <option value={512}>512 m × 512 m</option>
                </select>
              </div>
              <div className="field-row" style={{ flex: 1 }}>
                <label htmlFor="seed-input">PRNG Seed</label>
                <input
                  id="seed-input"
                  type="number"
                  value={newSeed}
                  onChange={(e) => setNewSeed(Number(e.target.value))}
                />
              </div>
            </div>
            <button type="submit" className="primary" data-testid="create-world-submit">
              Create Empty World
            </button>
          </form>
        </main>
      </div>
    );
  }

  const STUDIO_NAV: Array<{ id: StudioSection; label: string; badge?: string; icon: React.ReactNode }> = [
    {
      id: "shape_world",
      label: "Shape World",
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 3l1.9 4.9L19 9.8l-5.1 1.9L12 17l-1.9-5.3L5 9.8l5.1-1.9L12 3Z" />
          <path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15Z" />
        </svg>
      ),
    },
    {
      id: "geography",
      label: "Geography",
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <polygon points="1 6 1 22 8 18 16 22 23 18 23 2 16 6 8 2 1 6" />
          <line x1="8" y1="2" x2="8" y2="18" />
          <line x1="16" y1="6" x2="16" y2="22" />
        </svg>
      ),
    },
    {
      id: "environment",
      label: "Environment",
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 2v2M4.93 4.93l1.41 1.41M20 12h2M17.66 6.34l1.41-1.41M15.5 13a4.5 4.5 0 0 0-8.66-1.5A3.5 3.5 0 0 0 6.5 18h9a3 3 0 0 0 0-5Z" />
        </svg>
      ),
    },
    {
      id: "ecology",
      label: "Ecology",
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 22v-7" />
          <path d="M17 15h-10l5-12 5 12Z" />
          <path d="M19 19H5l3-4h8l3 4Z" />
        </svg>
      ),
    },
    {
      id: "inhabitants",
      label: "Inhabitants",
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
          <circle cx="9" cy="7" r="4" />
          <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
          <path d="M16 3.13a4 4 0 0 1 0 7.75" />
        </svg>
      ),
    },
    {
      id: "settlements",
      label: "Settlements",
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 10.5 12 3l9 7.5" />
          <path d="M5 9.5V20h14V9.5" />
          <path d="M9 20v-6h6v6" />
        </svg>
      ),
    },
    {
      id: "technology",
      label: "Technology",
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76Z" />
        </svg>
      ),
    },
    {
      id: "cognition",
      label: "Cognition",
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M9.5 2A2.5 2.5 0 0 1 12 4.5v15a2.5 2.5 0 0 1-4.96.44 2.5 2.5 0 0 1-2.96-3.08 3 3 0 0 1-.34-5.58 2.5 2.5 0 0 1 1.32-4.24 2.5 2.5 0 0 1 4.44-1.54Z" />
          <path d="M14.5 2A2.5 2.5 0 0 0 12 4.5v15a2.5 2.5 0 0 0 4.96.44 2.5 2.5 0 0 0 2.96-3.08 3 3 0 0 0 .34-5.58 2.5 2.5 0 0 0-1.32-4.24 2.5 2.5 0 0 0-4.44-1.54Z" />
        </svg>
      ),
    },
    {
      id: "history",
      label: "History",
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
          <path d="M3 3v5h5" />
          <path d="M12 7v5l3 2" />
        </svg>
      ),
    },
    {
      id: "rules",
      label: "Rules",
      badge: warnings.length > 0 ? String(warnings.length) : undefined,
      icon: (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="3" />
          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z" />
        </svg>
      ),
    },
  ];

  return (
    <div className="studio-shell studio-light-theme" data-testid="studio-workspace-shell">
      {/* CLEAN LIGHT-MODE WORLD STUDIO HEADER */}
      <header className="studio-topbar">
        <div className="topbar-group" style={{ gap: 12 }}>
          <div className="studio-brand">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="3" />
              <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z" />
            </svg>
            <span className="studio-brand-title">World Studio</span>
          </div>
          <select
            aria-label="Active World"
            data-testid="world-selector"
            className="studio-world-select"
            value={activeWorldId ?? ""}
            onChange={(e) => {
              setActiveWorldId(e.target.value);
              setInspectedPoint(null);
              setInspectionResult(null);
            }}
          >
            {worlds.map((w) => (
              <option key={w.world_id} value={w.world_id}>
                {w.name} ({w.chunk_size_m}m)
              </option>
            ))}
          </select>
          <button type="button" className="studio-btn" onClick={() => setShowCreateWorldModal(true)}>
            + World
          </button>
        </div>

        <div className="topbar-group" style={{ gap: 8 }}>
          <button
            type="button"
            className={`studio-btn ${dirtyRuleCount > 0 ? "primary" : ""}`}
            disabled={recalcBusy}
            data-testid="topbar-recalculate-btn"
            onClick={() => void handleQuickRecalculate()}
          >
            {recalcBusy
              ? "Recalculating..."
              : dirtyRuleCount > 0
                ? `Recalculate (${dirtyRuleCount})`
                : "Recalculate"}
          </button>
          <button
            type="button"
            className="studio-btn"
            data-testid="undo-button"
            disabled={!undoState || undoState.undo_stack.length === 0}
            onClick={handleUndo}
          >
            Undo ({undoState?.undo_stack.length ?? 0})
          </button>
          <button
            type="button"
            className="studio-btn"
            data-testid="redo-button"
            disabled={!undoState || undoState.redo_stack.length === 0}
            onClick={handleRedo}
          >
            Redo ({undoState?.redo_stack.length ?? 0})
          </button>
          <button
            type="button"
            className={`studio-btn ${studioSection === "administration" ? "primary" : ""}`}
            data-testid="studio-nav-administration"
            title={`Schemas & Platform Configuration (Events: ${undoState?.last_event_seq ?? 0})`}
            onClick={() => setStudioSection("administration")}
          >
            Administration
          </button>
          {authStatus?.auth_enabled &&
            (authStatus.authenticated ? (
              <a
                href={authStatus.logout_url ?? "/cdn-cgi/access/logout"}
                className="studio-btn"
                style={{ textDecoration: "none" }}
                title={`Signed in as ${authStatus.email ?? "authorized user"} — click to sign out`}
                data-testid="studio-signout-link"
              >
                {authStatus.email ? `${authStatus.email.split("@")[0]} · Sign out` : "Sign out"}
              </a>
            ) : (
              <a
                href={authStatus.login_url ?? "/admin"}
                className="studio-btn primary"
                style={{ textDecoration: "none" }}
                data-testid="studio-signin-link"
              >
                Sign in to Edit
              </a>
            ))}
          <button
            type="button"
            className="studio-enter-world-btn"
            data-testid="enter-world-btn"
            onClick={() => setAppSurface("world")}
          >
            Enter World →
          </button>
        </div>
      </header>

      {/* STUDIO BODY: LEFT DOMAIN RAIL + MAIN CONTENT */}
      <div className="studio-body-layout">
        <nav className="studio-left-nav" aria-label="World Studio Domains">
          {STUDIO_NAV.map((item) => (
            <button
              key={item.id}
              type="button"
              data-testid={`studio-nav-${item.id}`}
              className={`studio-nav-item ${studioSection === item.id ? "active" : ""}`}
              onClick={() => setStudioSection(item.id)}
            >
              <span className="studio-nav-icon">{item.icon}</span>
              <span className="studio-nav-label">{item.label}</span>
              {item.badge && <span className="studio-nav-badge">{item.badge}</span>}
            </button>
          ))}
          <div className="studio-nav-divider" />
          <button
            type="button"
            data-testid="studio-nav-notes"
            className={`studio-nav-item ${studioSection === "notes" ? "active" : ""}`}
            onClick={() => setStudioSection("notes")}
          >
            <span className="studio-nav-icon">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z" />
                <polyline points="14 2 14 8 20 8" />
                <line x1="16" y1="13" x2="8" y2="13" />
                <line x1="16" y1="17" x2="8" y2="17" />
              </svg>
            </span>
            <span className="studio-nav-label">Notes</span>
            {notes.length > 0 && <span className="studio-nav-count">{notes.length}</span>}
          </button>
        </nav>

        <main className="studio-main-stage">
          {/* SHAPE WORLD (Central Natural-Language Authoring Surface) */}
          {studioSection === "shape_world" && activeWorld && (
            <ShapeWorldWorkspace
              world={activeWorld}
              activeChunks={activeChunks}
              layers={layers}
              instances={instances}
              notes={notes}
              warnings={warnings}
              initialPromptHint={shapePromptHint}
              onRefresh={refreshActive}
              onEnterWorld3D={() => setAppSurface("world")}
              onOpenSection={(sec) => {
                if (sec === "geography") setGeographyMode("description");
                setStudioSection(sec as StudioSection);
              }}
            />
          )}

          {/* ENVIRONMENT OVERVIEW (Default Studio Landing matching mockup) */}
          {studioSection === "environment" && activeWorld && (
            <EnvironmentOverview
              world={activeWorld}
              calendar={calendarReadout}
              activeChunks={activeChunks}
              layers={layers}
              archetypes={archetypes}
              singletons={singletons}
              instances={instances}
              onOpenGeography={() => {
                setGeographyMode("map_tools");
                setStudioSection("geography");
              }}
              onOpenFundamentals={() => {
                setGeographyMode("map_tools");
                setStudioSection("geography");
                setShowFundamentals(true);
              }}
            />
          )}

          {/* GEOGRAPHY (Text-First Description + 2D Planar Spatial Map & Tools) */}
          {studioSection === "geography" && activeWorld && (
            <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
              <div className="ecology-header-bar" data-testid="geography-header">
                <div>
                  <h1 className="studio-page-title" style={{ margin: 0, fontSize: 22 }}>
                    Geography
                  </h1>
                  <p className="muted" style={{ margin: "2px 0 0", fontSize: 13 }}>
                    Describe terrain, hills, rivers, bridges, and map expansions in {activeWorld.name}, or edit directly on the 2D map.
                  </p>
                </div>
                <div className="ecology-mode-tabs" role="tablist" aria-label="Geography view mode">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={geographyMode === "description"}
                    data-testid="geography-tab-description"
                    className={`ecology-mode-btn ${geographyMode === "description" ? "active" : ""}`}
                    onClick={() => setGeographyMode("description")}
                  >
                    Encyclopedia
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={geographyMode === "map_tools"}
                    data-testid="geography-tab-map"
                    className={`ecology-mode-btn ${geographyMode === "map_tools" ? "active" : ""}`}
                    onClick={() => setGeographyMode("map_tools")}
                  >
                    Map &amp; Tools
                  </button>
                </div>
              </div>

              {geographyMode === "description" ? (
                <GeographyEncyclopediaView
                  world={activeWorld}
                  activeChunks={activeChunks}
                  layers={layers}
                  archetypes={archetypes}
                  instances={instances}
                  notes={notes}
                  warnings={warnings}
                  onRefresh={refreshActive}
                  onShapeInWorld={(hint) => {
                    setShapePromptHint(hint ?? null);
                    setStudioSection("shape_world");
                  }}
                  onOpenMapTools={() => setGeographyMode("map_tools")}
                  onJumpToMap={(xM, yM) => {
                    setFocusMapTarget({ x: xM, y: yM, seq: Date.now() });
                    setGeographyMode("map_tools");
                    void handleInspectPoint(xM, yM);
                  }}
                />
              ) : (
            <div className="workspace-body" style={{ flex: 1, minHeight: 0 }} data-testid="world-workspace">
          <aside className="sidebar">
            {errorBanner && <div className="error-banner">{errorBanner}</div>}

            <section className="section-card">
              <h3 className="section-title">Spatial Tools</h3>
              <div className="tool-grid">
                <button
                  data-testid="tool-pan-inspect"
                  className={tool === "pan_inspect" ? "active" : ""}
                  onClick={() => setTool("pan_inspect")}
                >
                  Pan / Inspect
                </button>
                <button
                  data-testid="tool-activate-chunk"
                  className={tool === "activate_chunk" ? "active" : ""}
                  onClick={() => setTool("activate_chunk")}
                >
                  Activate Chunks
                </button>
                <button
                  data-testid="tool-brush-paint"
                  className={tool === "brush_paint" ? "active" : ""}
                  disabled={!activeLayerId}
                  onClick={() => setTool("brush_paint")}
                >
                  Paint Raster
                </button>
                <button
                  data-testid="tool-brush-erase"
                  className={tool === "brush_erase" ? "active" : ""}
                  disabled={!activeLayerId}
                  onClick={() => setTool("brush_erase")}
                >
                  Erase → Unknown
                </button>
                <button
                  data-testid="tool-draw-vector"
                  className={tool === "draw_vector" ? "active" : ""}
                  onClick={() => {
                    setTool("draw_vector");
                    setDraftVertices([]);
                  }}
                >
                  Draw Feature
                </button>
                <button
                  data-testid="tool-place-entity"
                  className={tool === "place_definition_instance" ? "active" : ""}
                  disabled={mapPlaceableDefinitions.length === 0}
                  onClick={() => {
                    setTool("place_definition_instance");
                    setPendingPlacedCoords(null);
                  }}
                >
                  Place Entity
                </button>
              </div>
            </section>

            {(tool === "brush_paint" || tool === "brush_erase") && (
              <section className="section-card">
                <h3 className="section-title">Raster Brush (Stroke-Level Patch)</h3>
                <div className="field-row">
                  <label>Target Layer</label>
                  <select
                    value={activeLayerId ?? ""}
                    onChange={(e) => setActiveLayerId(e.target.value)}
                  >
                    {layers
                      .filter((l) => l.layer.kind === "authored")
                      .map((l) => (
                        <option key={l.layer.layer_id} value={l.layer.layer_id}>
                          {l.layer.name} ({l.layer.cell_size_m}m/cell, {l.layer.si_unit})
                        </option>
                      ))}
                  </select>
                </div>
                <div className="field-row">
                  <label>Brush Radius: {brushRadiusM} m</label>
                  <input
                    type="range"
                    min={2}
                    max={128}
                    step={2}
                    value={brushRadiusM}
                    onChange={(e) => setBrushRadiusM(Number(e.target.value))}
                  />
                </div>
                {tool === "brush_paint" && (
                  <div className="field-row">
                    <label>Paint Value (SI)</label>
                    <input
                      data-testid="brush-value-input"
                      type="number"
                      step="0.5"
                      value={brushValue}
                      onChange={(e) => setBrushValue(Number(e.target.value))}
                    />
                  </div>
                )}
              </section>
            )}

            {tool === "place_definition_instance" && (
              <section className="section-card">
                <h3 className="section-title">Place Definition Instance on Map</h3>
                <div className="field-row">
                  <label>Catalog Definition</label>
                  <select value={placeDefKey} onChange={(e) => setPlaceDefKey(e.target.value)}>
                    {mapPlaceableDefinitions.map((d) => (
                      <option
                        key={`${d.definition_id}@${d.definition_version}`}
                        value={`${d.definition_id}@${d.definition_version}`}
                      >
                        {d.name} (v{d.definition_version})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="muted mono" style={{ fontSize: 11 }}>
                  {pendingPlacedCoords
                    ? `Target Point: (${pendingPlacedCoords[0]} m, ${pendingPlacedCoords[1]} m)`
                    : "Click any point on the 2D Canvas to set coordinates."}
                </div>
                {pendingPlacedCoords && selectedPlaceDefArch && activeWorldId && (
                  <ArchetypePropertyForm
                    fields={selectedPlaceDefArch.spec.instance_fields}
                    submitLabel="Place Instance Here"
                    testIdPrefix="map-place"
                    extraHeaderFields={
                      <div className="field-row">
                        <label>Instance Name *</label>
                        <input
                          data-testid="map-place-name-input"
                          value={placeInstName}
                          onChange={(e) => setPlaceInstName(e.target.value)}
                          required
                        />
                      </div>
                    }
                    onSubmit={async (props) => {
                      const [did, verS] = placeDefKey.split("@");
                      await api.createInstance(activeWorldId, {
                        definition_id: did,
                        definition_version: Number(verS),
                        name: placeInstName.trim(),
                        properties: props,
                        geometry: {
                          geometry_type: "Point",
                          coordinates: pendingPlacedCoords,
                        },
                      });
                      setPlaceInstName("");
                      setPendingPlacedCoords(null);
                      await refreshWorldData(activeWorldId);
                    }}
                  />
                )}
              </section>
            )}

            {tool === "draw_vector" && activeWorldId && (
              <section className="section-card">
                <div className="inline-row">
                  <h3 className="section-title">Draw Direct Feature</h3>
                  <button onClick={() => setShowYamlDrawer((v) => !v)}>+ YAML</button>
                </div>
                {spatialDirectArchetypes.length === 0 ? (
                  <p className="muted" style={{ margin: 0 }}>
                    Register an <span className="mono">instance_only</span> spatial YAML archetype
                    to draw planar vectors.
                  </p>
                ) : (
                  selectedSpatialArch && (
                    <ArchetypePropertyForm
                      fields={selectedSpatialArch.spec.instance_fields}
                      submitLabel={`Commit ${vectorGeometryMode}`}
                      testIdPrefix="vector-prop"
                      extraHeaderFields={
                        <>
                          <div className="field-row">
                            <label>Feature Archetype</label>
                            <select
                              value={selectedSpatialArchId}
                              onChange={(e) => {
                                const nextId = e.target.value;
                                setSelectedSpatialArchId(nextId);
                                const arch = spatialDirectArchetypes.find(
                                  (a) => a.archetype_id === nextId,
                                );
                                if (arch) {
                                  setVectorGeometryMode(arch.spec.geometry.allowed_geometry_types[0]);
                                }
                                setDraftVertices([]);
                              }}
                            >
                              {spatialDirectArchetypes.map((a) => (
                                <option
                                  key={`${a.archetype_id}-${a.archetype_version}`}
                                  value={a.archetype_id}
                                >
                                  {a.spec.display_name} (v{a.archetype_version})
                                </option>
                              ))}
                            </select>
                          </div>
                          <div className="field-row">
                            <label>Geometry Type</label>
                            <select
                              value={vectorGeometryMode}
                              onChange={(e) => {
                                setVectorGeometryMode(
                                  e.target.value as "Point" | "LineString" | "Polygon",
                                );
                                setDraftVertices([]);
                              }}
                            >
                              {selectedSpatialArch.spec.geometry.allowed_geometry_types.map((g) => (
                                <option key={g} value={g}>
                                  {g}
                                </option>
                              ))}
                            </select>
                          </div>
                          <div className="field-row">
                            <label>Instance Name *</label>
                            <input
                              data-testid="vector-name-input"
                              value={vectorName}
                              onChange={(e) => setVectorName(e.target.value)}
                              required
                            />
                          </div>
                          <div className="inline-row">
                            <span className="muted mono">Vertices: {draftVertices.length}</span>
                            <button type="button" onClick={() => setDraftVertices([])}>
                              Clear Pts
                            </button>
                          </div>
                        </>
                      }
                      onSubmit={async (props) => {
                        let coordinates: unknown;
                        if (vectorGeometryMode === "Point") {
                          if (draftVertices.length < 1) throw new Error("Click map to place Point.");
                          coordinates = draftVertices[draftVertices.length - 1];
                        } else if (vectorGeometryMode === "LineString") {
                          if (draftVertices.length < 2) throw new Error("Add at least 2 vertices.");
                          coordinates = draftVertices;
                        } else {
                          if (draftVertices.length < 3) throw new Error("Add at least 3 vertices.");
                          const f0 = draftVertices[0];
                          const fl = draftVertices[draftVertices.length - 1];
                          const ring =
                            f0[0] === fl[0] && f0[1] === fl[1]
                              ? draftVertices
                              : [...draftVertices, f0];
                          coordinates = [ring];
                        }
                        await api.createInstance(activeWorldId, {
                          archetype_id: selectedSpatialArch.archetype_id,
                          name: vectorName.trim(),
                          properties: props,
                          geometry: { geometry_type: vectorGeometryMode, coordinates },
                        });
                        setDraftVertices([]);
                        setVectorName("");
                        await refreshWorldData(activeWorldId);
                      }}
                    />
                  )
                )}
              </section>
            )}

            {showYamlDrawer && activeWorldId && (
              <section className="section-card">
                <h3 className="section-title">Register Archetype from YAML</h3>
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!yamlInput.trim()) return;
                    try {
                      await api.registerArchetype(activeWorldId, yamlInput);
                      setYamlInput("");
                      setShowYamlDrawer(false);
                      await refreshWorldData(activeWorldId);
                    } catch (err) {
                      setErrorBanner(err instanceof Error ? err.message : String(err));
                    }
                  }}
                  style={{ display: "flex", flexDirection: "column", gap: 8 }}
                >
                  <textarea
                    data-testid="archetype-yaml-textarea"
                    rows={7}
                    className="mono"
                    value={yamlInput}
                    onChange={(e) => setYamlInput(e.target.value)}
                  />
                  <button type="submit" className="primary" data-testid="register-yaml-submit">
                    Register into SQLite
                  </button>
                </form>
              </section>
            )}

            {/* SKY, CALENDAR & REGIONAL CLIMATE FUNDAMENTALS */}
            <section className="section-card" data-testid="world-fundamentals-card">
              <div className="inline-row">
                <h3 className="section-title" style={{ margin: 0 }}>
                  Sky & Climate Fundamentals ({singletonArchetypes.length})
                </h3>
                <div style={{ display: "flex", gap: 6 }}>
                  <button
                    type="button"
                    data-testid="world-yaml-drawer-btn"
                    onClick={() => setShowYamlDrawer((v) => !v)}
                  >
                    + YAML
                  </button>
                  <button
                    type="button"
                    data-testid="toggle-fundamentals-btn"
                    onClick={() => setShowFundamentals((v) => !v)}
                  >
                    {showFundamentals ? "Hide" : "Edit"}
                  </button>
                </div>
              </div>
              {showFundamentals && activeWorldId && (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {singletonArchetypes.length === 0 ? (
                    <p className="muted" style={{ margin: 0, fontSize: 12 }}>
                      No <span className="mono">singleton</span> YAML archetypes registered yet.
                      Click <strong>+ YAML</strong> to register sky/calendar or regional climate
                      fundamentals.
                    </p>
                  ) : (
                    <>
                      <select
                        data-testid="world-singleton-select"
                        value={selectedSingletonArchId}
                        onChange={(e) => setSelectedSingletonArchId(e.target.value)}
                      >
                        {singletonArchetypes.map((a) => (
                          <option key={a.archetype_id} value={a.archetype_id}>
                            {a.spec.display_name} ({a.archetype_id}@v{a.archetype_version})
                          </option>
                        ))}
                      </select>

                      {activeSingletonArch && (
                        <ArchetypePropertyForm
                          fields={activeSingletonArch.spec.instance_fields}
                          initialProperties={activeSingletonInstance?.properties}
                          allowProgressiveUnknown={true}
                          submitLabel={`Save ${activeSingletonArch.spec.display_name}`}
                          testIdPrefix="world-singleton"
                          onSubmit={async (props) => {
                            await api.upsertSingleton(
                              activeWorldId,
                              activeSingletonArch.archetype_id,
                              {
                                archetype_version: activeSingletonArch.archetype_version,
                                properties: props,
                              },
                            );
                            await refreshWorldData(activeWorldId);
                          }}
                          onPinProperty={
                            activeSingletonInstance
                              ? async (fieldName, val, unit) => {
                                  await api.pinInstanceProperty(
                                    activeWorldId,
                                    activeSingletonInstance.instance_id,
                                    fieldName,
                                    val,
                                    unit,
                                  );
                                  await refreshWorldData(activeWorldId);
                                }
                              : undefined
                          }
                          onUnpinProperty={
                            activeSingletonInstance
                              ? async (fieldName) => {
                                  await api.unpinInstanceProperty(
                                    activeWorldId,
                                    activeSingletonInstance.instance_id,
                                    fieldName,
                                  );
                                  await refreshWorldData(activeWorldId);
                                }
                              : undefined
                          }
                          onExplainProperty={async (fieldName) => {
                            try {
                              const tr = await api.explainTarget(activeWorldId, {
                                target_kind: "singleton_field",
                                instance_id: activeSingletonInstance?.instance_id,
                                field_name: fieldName,
                              });
                              setPointExplainTrace(tr);
                            } catch (err) {
                              setErrorBanner(err instanceof Error ? err.message : String(err));
                            }
                          }}
                        />
                      )}
                    </>
                  )}
                </div>
              )}
            </section>

            <section className="section-card">
              <h3 className="section-title">Layer Stack ({layers.length} Rasters + Vectors)</h3>
              {/* Vector & Instance Layer Toggle + Opacity */}
              <div className="property-card" style={{ padding: 6 }}>
                <div className="inline-row">
                  <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={vectorsVisible}
                      data-testid="toggle-vectors-layer"
                      onChange={(e) => setVectorsVisible(e.target.checked)}
                    />
                    <span>Vectors & Placed Entities</span>
                  </label>
                  <span className="muted mono" style={{ fontSize: 10 }}>
                    {instances.filter((i) => i.geometry !== null).length} feat
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={vectorsOpacity}
                  onChange={(e) => setVectorsOpacity(Number(e.target.value))}
                />
              </div>

              {layers.map((ls, idx) => (
                <div
                  key={ls.layer.layer_id}
                  className="property-card"
                  style={{ padding: 6, gap: 4 }}
                  data-testid={`layer-item-${ls.layer.layer_id}`}
                >
                  <div className="inline-row">
                    <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                      <input
                        type="checkbox"
                        checked={ls.visible}
                        data-testid={`layer-visible-${ls.layer.layer_id}`}
                        onChange={(e) =>
                          setLayers((prev) =>
                            prev.map((p) =>
                              p.layer.layer_id === ls.layer.layer_id
                                ? { ...p, visible: e.target.checked }
                                : p,
                            ),
                          )
                        }
                      />
                      <span>{ls.layer.name}</span>
                    </label>
                    <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                      <span
                        className={`badge ${ls.layer.kind === "derived" ? "badge-derived" : "badge-authored"}`}
                      >
                        {ls.layer.kind}
                      </span>
                      <button
                        type="button"
                        disabled={idx === 0}
                        aria-label={`Move ${ls.layer.name} down`}
                        onClick={() =>
                          setLayers((prev) => {
                            const copy = [...prev];
                            [copy[idx - 1], copy[idx]] = [copy[idx], copy[idx - 1]];
                            return copy;
                          })
                        }
                        style={{ padding: "1px 5px", fontSize: 10 }}
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        disabled={idx === layers.length - 1}
                        aria-label={`Move ${ls.layer.name} up`}
                        onClick={() =>
                          setLayers((prev) => {
                            const copy = [...prev];
                            [copy[idx], copy[idx + 1]] = [copy[idx + 1], copy[idx]];
                            return copy;
                          })
                        }
                        style={{ padding: "1px 5px", fontSize: 10 }}
                      >
                        ↓
                      </button>
                    </div>
                  </div>
                  <div className="inline-row">
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={ls.opacity}
                      style={{ flex: 1 }}
                      onChange={(e) =>
                        setLayers((prev) =>
                          prev.map((p) =>
                            p.layer.layer_id === ls.layer.layer_id
                              ? { ...p, opacity: Number(e.target.value) }
                              : p,
                          ),
                        )
                      }
                    />
                    <span className="muted mono" style={{ fontSize: 10 }}>
                      {ls.layer.cell_size_m}m | {ls.layer.si_unit}
                    </span>
                  </div>
                </div>
              ))}

              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!activeWorldId || !newLayerId.trim() || !newLayerName.trim()) return;
                  try {
                    const created = await api.createLayer(activeWorldId, {
                      layer_id: newLayerId.trim(),
                      name: newLayerName.trim(),
                      cell_size_m: newLayerCellM,
                      si_unit: newLayerUnit.trim(),
                    });
                    await refreshWorldData(activeWorldId);
                    setActiveLayerId(created.layer_id);
                  } catch (err) {
                    setErrorBanner(err instanceof Error ? err.message : String(err));
                  }
                }}
                style={{
                  display: "flex",
                  flexDirection: "column",
                  gap: 6,
                  marginTop: 6,
                  paddingTop: 8,
                  borderTop: "1px solid var(--border)",
                }}
              >
                <span className="muted" style={{ fontSize: 11 }}>
                  Add Authored Raster Layer
                </span>
                <div className="inline-row">
                  <input
                    data-testid="new-layer-id"
                    value={newLayerId}
                    onChange={(e) => setNewLayerId(e.target.value)}
                    placeholder="layer_id"
                    style={{ width: "50%" }}
                  />
                  <input
                    data-testid="new-layer-name"
                    value={newLayerName}
                    onChange={(e) => setNewLayerName(e.target.value)}
                    placeholder="Display Name"
                    style={{ width: "50%" }}
                  />
                </div>
                <div className="inline-row">
                  <select
                    value={newLayerCellM}
                    onChange={(e) => setNewLayerCellM(Number(e.target.value))}
                    style={{ flex: 1 }}
                  >
                    {[1, 2, 4, 8, 16, 32].map((s) => (
                      <option key={s} value={s}>
                        {s} m/cell
                      </option>
                    ))}
                  </select>
                  <input
                    value={newLayerUnit}
                    onChange={(e) => setNewLayerUnit(e.target.value)}
                    placeholder="SI unit"
                    style={{ width: 70 }}
                  />
                  <button type="submit" data-testid="add-layer-btn">
                    Add
                  </button>
                </div>
              </form>
            </section>
          </aside>

          <PlanarMapCanvas
            chunkSizeM={activeWorld?.chunk_size_m ?? 256}
            activeChunks={activeChunks}
            layers={layers}
            activeLayerId={activeLayerId}
            instances={instances}
            warnings={warnings}
            vectorsVisible={vectorsVisible}
            vectorsOpacity={vectorsOpacity}
            tool={tool}
            brushRadiusM={brushRadiusM}
            brushValue={brushValue}
            vectorGeometryMode={vectorGeometryMode}
            draftVertices={draftVertices}
            inspectedPoint={inspectedPoint}
            focusTarget={focusMapTarget}
            onInspectPoint={(xM, yM) => void handleInspectPoint(xM, yM)}
            onActivateChunks={async (chunks) => {
              if (!activeWorldId) return;
              await api.activateChunks(activeWorldId, chunks);
              await refreshWorldData(activeWorldId);
            }}
            onCommitBrushPatch={async (layerId, mode, chunks) => {
              if (!activeWorldId) return;
              await api.patchLayerChunks(activeWorldId, layerId, {
                brush_meta: {
                  mode,
                  radius_m: brushRadiusM,
                  paint_value: mode === "paint" ? brushValue : null,
                },
                chunks,
              });
              await refreshWorldData(activeWorldId);
              if (inspectedPoint) {
                setInspectionResult(
                  await api.inspectPoint(activeWorldId, inspectedPoint[0], inspectedPoint[1]),
                );
              }
            }}
            onAddDraftVertex={(pt) => setDraftVertices((prev) => [...prev, pt])}
            onPlaceDefinitionPoint={(pt) => setPendingPlacedCoords(pt)}
          />

          <aside className="sidebar sidebar-right">
            <section className="section-card" data-testid="world-clock-panel">
              <div className="inline-row">
                <h3 className="section-title">World Clock & Calendar</h3>
                <button
                  type="button"
                  data-testid="toggle-clock-retention-btn"
                  onClick={() => setShowRetentionConfig((v) => !v)}
                >
                  {showRetentionConfig ? "Hide Policy" : "Snapshots"}
                </button>
              </div>
              <div className="inline-row" style={{ flexWrap: "wrap", gap: 4 }}>
                <button
                  type="button"
                  className={isPlayingClock ? "primary" : ""}
                  data-testid="clock-play-pause-btn"
                  onClick={() => {
                    if (isPlayingClock) {
                      stopClockPlayback();
                    } else {
                      setTool("pan_inspect");
                      setIsPlayingClock(true);
                    }
                  }}
                >
                  {isPlayingClock ? "Pause" : "Play"}
                </button>
                <button
                  type="button"
                  disabled={clockBusy || isPlayingClock}
                  data-testid="clock-advance-tick-btn"
                  onClick={() => void handleAdvanceClock({ ticks: 1 })}
                >
                  +1 Tick
                </button>
                <button
                  type="button"
                  disabled={clockBusy || isPlayingClock || calendarReadout?.epistemic_state !== "derived"}
                  data-testid="clock-next-day-btn"
                  onClick={() => void handleAdvanceClock({ until: "next_day" })}
                >
                  Next Day
                </button>
                <button
                  type="button"
                  disabled={
                    clockBusy ||
                    isPlayingClock ||
                    calendarReadout?.epistemic_state !== "derived" ||
                    !calendarReadout?.active_season_id
                  }
                  data-testid="clock-next-season-btn"
                  onClick={() => void handleAdvanceClock({ until: "next_season" })}
                >
                  Next Season
                </button>
              </div>
              <div className="inline-row">
                <span className="muted">Simulation Tick</span>
                <span className="mono" data-testid="clock-tick-readout">
                  {clockState?.current_tick ?? 0}
                </span>
              </div>
              <div className="inline-row">
                <span className="muted">Calendar Date</span>
                {calendarReadout?.epistemic_state === "derived" ? (
                  <span className="mono" data-testid="clock-calendar-readout">
                    Yr {calendarReadout.year}, Day {calendarReadout.day_of_year}
                    {calendarReadout.active_season_name
                      ? ` (${calendarReadout.active_season_name})`
                      : ""}
                  </span>
                ) : (
                  <span className="badge badge-unknown">Unknown</span>
                )}
              </div>
              {showRetentionConfig && activeWorldId && (
                <form
                  style={{
                    borderTop: "1px solid var(--border)",
                    paddingTop: 8,
                    display: "flex",
                    flexDirection: "column",
                    gap: 6,
                  }}
                  onSubmit={async (e) => {
                    e.preventDefault();
                    stopClockPlayback();
                    const trimmed = autoSnapIntervalDraft.trim();
                    const intervalVal = trimmed === "" ? undefined : Math.max(1, Number(trimmed));
                    await api.configureClock(activeWorldId, {
                      auto_snapshot_interval_ticks: intervalVal,
                      clear_auto_snapshot_interval: trimmed === "",
                      auto_snapshot_keep_recent: Math.max(1, autoSnapKeepRecentDraft),
                      auto_snapshot_keep_one_per_season: autoSnapPerSeasonDraft,
                    });
                    await refreshWorldData(activeWorldId);
                  }}
                >
                  <div className="field-row">
                    <label>Auto-Snapshot Interval (ticks, blank = off)</label>
                    <input
                      type="number"
                      min={1}
                      placeholder="Off"
                      value={autoSnapIntervalDraft}
                      onChange={(e) => setAutoSnapIntervalDraft(e.target.value)}
                    />
                  </div>
                  <div className="field-row">
                    <label>Keep Recent Auto-Snapshots (K)</label>
                    <input
                      type="number"
                      min={1}
                      value={autoSnapKeepRecentDraft}
                      onChange={(e) => setAutoSnapKeepRecentDraft(Number(e.target.value))}
                    />
                  </div>
                  <label className="inline-row" style={{ fontSize: 12 }}>
                    <span>Keep 1 Anchor per Season</span>
                    <input
                      type="checkbox"
                      checked={autoSnapPerSeasonDraft}
                      onChange={(e) => setAutoSnapPerSeasonDraft(e.target.checked)}
                    />
                  </label>
                  <button type="submit" className="primary">
                    Save Snapshot Policy
                  </button>
                </form>
              )}
              <div className="inline-row">
                <span className="muted">Active Chunks</span>
                <span className="mono" data-testid="active-chunk-count">
                  {activeChunks.size}
                </span>
              </div>
              <div className="inline-row">
                <span className="muted">Spatial Instances</span>
                <span className="mono" data-testid="spatial-instance-count">
                  {instances.filter((i) => i.geometry !== null).length}
                </span>
              </div>
            </section>

            <section className="section-card" data-testid="point-inspector-panel">
              <h3 className="section-title">Point Value Inspector</h3>
              {!inspectionResult ? (
                <p className="muted" style={{ margin: 0 }}>
                  Select <strong>Pan / Inspect</strong> and click any planar coordinate{" "}
                  <span className="mono">(x, y)</span> to inspect raster values, epistemic states,
                  and spatial entities.
                </p>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  <div className="mono" style={{ fontSize: 12 }}>
                    ({inspectionResult.x_m.toFixed(2)} m, {inspectionResult.y_m.toFixed(2)} m)
                  </div>
                  <div className="inline-row">
                    <span className="muted">
                      Chunk ({inspectionResult.chunk[0]}, {inspectionResult.chunk[1]})
                    </span>
                    <span
                      className={`badge ${inspectionResult.is_chunk_active ? "badge-authored" : "badge-unknown"}`}
                    >
                      {inspectionResult.is_chunk_active ? "Active" : "Uncharted"}
                    </span>
                  </div>

                  <div style={{ borderTop: "1px solid var(--border)", paddingTop: 8 }}>
                    <div className="section-title" style={{ marginBottom: 6 }}>
                      Raster Values
                    </div>
                    {Object.keys(inspectionResult.rasters).length === 0 ? (
                      <span className="muted">No raster layers created.</span>
                    ) : (
                      Object.values(inspectionResult.rasters).map((r) => {
                        const layerMeta = layers.find((l) => l.layer.layer_id === r.layer_id)?.layer;
                        const isDerivedLayer =
                          layerMeta?.kind === "derived" || Boolean(r.producing_rule_id);
                        const pinDraft = cellPinDrafts[r.layer_id] ?? "";

                        return (
                          <div
                            key={r.layer_id}
                            className="property-card"
                            style={{ marginBottom: 6, padding: 8 }}
                            data-testid={`inspect-raster-${r.layer_id}`}
                          >
                            <div className="inline-row">
                              <span style={{ fontWeight: 500, fontSize: 12 }}>{r.name}</span>
                              <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                                {r.value !== null && (
                                  <span className="mono" style={{ fontSize: 12 }}>
                                    {r.value.toFixed(3)} {r.si_unit}
                                  </span>
                                )}
                                <span className={`badge badge-${r.epistemic_state}`}>
                                  {r.epistemic_state}
                                </span>
                                {isDerivedLayer && activeWorldId && (
                                  <button
                                    type="button"
                                    data-testid={`explain-raster-btn-${r.layer_id}`}
                                    style={{ padding: "2px 6px", fontSize: 11 }}
                                    onClick={async () => {
                                      try {
                                        setErrorBanner(null);
                                        const tr = await api.explainTarget(activeWorldId, {
                                          target_kind: "raster_point",
                                          layer_id: r.layer_id,
                                          x_m: inspectionResult.x_m,
                                          y_m: inspectionResult.y_m,
                                        });
                                        setPointExplainTrace(tr);
                                      } catch (err) {
                                        setErrorBanner(
                                          err instanceof Error ? err.message : String(err),
                                        );
                                      }
                                    }}
                                  >
                                    Explain
                                  </button>
                                )}
                              </div>
                            </div>

                            {r.epistemic_state === "pinned" && r.simulated_value !== null && (
                              <div
                                className="muted mono"
                                style={{ fontSize: 11 }}
                                data-testid={`inspect-sim-val-${r.layer_id}`}
                              >
                                Underlying Simulated: {r.simulated_value.toFixed(3)} {r.si_unit}
                              </div>
                            )}

                            {isDerivedLayer && inspectionResult.is_chunk_active && activeWorldId && (
                              <div className="inline-row" style={{ marginTop: 4, gap: 4 }}>
                                <input
                                  type="number"
                                  step="any"
                                  placeholder={`Pin cell (${r.si_unit})...`}
                                  data-testid={`pin-cell-input-${r.layer_id}`}
                                  value={pinDraft}
                                  onChange={(e) =>
                                    setCellPinDrafts((prev) => ({
                                      ...prev,
                                      [r.layer_id]: e.target.value,
                                    }))
                                  }
                                  style={{ flex: 1, padding: "3px 6px", fontSize: 11 }}
                                />
                                <button
                                  type="button"
                                  data-testid={`pin-cell-btn-${r.layer_id}`}
                                  style={{ padding: "3px 7px", fontSize: 11 }}
                                  onClick={async () => {
                                    const num = Number(pinDraft);
                                    if (pinDraft.trim() === "" || !Number.isFinite(num)) {
                                      setErrorBanner(`Enter a finite number to pin '${r.name}'.`);
                                      return;
                                    }
                                    try {
                                      setErrorBanner(null);
                                      await api.pinRasterCell(activeWorldId, r.layer_id, {
                                        x_m: inspectionResult.x_m,
                                        y_m: inspectionResult.y_m,
                                        pinned_value: num,
                                      });
                                      setCellPinDrafts((prev) => ({ ...prev, [r.layer_id]: "" }));
                                      await refreshWorldData(activeWorldId);
                                      setInspectionResult(
                                        await api.inspectPoint(
                                          activeWorldId,
                                          inspectionResult.x_m,
                                          inspectionResult.y_m,
                                        ),
                                      );
                                      if (pointExplainTrace?.target.layer_id === r.layer_id) {
                                        setPointExplainTrace(
                                          await api.explainTarget(activeWorldId, {
                                            target_kind: "raster_point",
                                            layer_id: r.layer_id,
                                            x_m: inspectionResult.x_m,
                                            y_m: inspectionResult.y_m,
                                          }),
                                        );
                                      }
                                    } catch (err) {
                                      setErrorBanner(
                                        err instanceof Error ? err.message : String(err),
                                      );
                                    }
                                  }}
                                >
                                  Pin
                                </button>
                                {r.epistemic_state === "pinned" && (
                                  <button
                                    type="button"
                                    data-testid={`unpin-cell-btn-${r.layer_id}`}
                                    style={{ padding: "3px 7px", fontSize: 11 }}
                                    onClick={async () => {
                                      try {
                                        setErrorBanner(null);
                                        await api.pinRasterCell(activeWorldId, r.layer_id, {
                                          x_m: inspectionResult.x_m,
                                          y_m: inspectionResult.y_m,
                                          pinned_value: null,
                                        });
                                        await refreshWorldData(activeWorldId);
                                        setInspectionResult(
                                          await api.inspectPoint(
                                            activeWorldId,
                                            inspectionResult.x_m,
                                            inspectionResult.y_m,
                                          ),
                                        );
                                        if (pointExplainTrace?.target.layer_id === r.layer_id) {
                                          setPointExplainTrace(
                                            await api.explainTarget(activeWorldId, {
                                              target_kind: "raster_point",
                                              layer_id: r.layer_id,
                                              x_m: inspectionResult.x_m,
                                              y_m: inspectionResult.y_m,
                                            }),
                                          );
                                        }
                                      } catch (err) {
                                        setErrorBanner(
                                          err instanceof Error ? err.message : String(err),
                                        );
                                      }
                                    }}
                                  >
                                    Unpin
                                  </button>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })
                    )}
                  </div>

                  <div style={{ borderTop: "1px solid var(--border)", paddingTop: 8 }}>
                    <div className="section-title" style={{ marginBottom: 6 }}>
                      Nearby Spatial Entities ({inspectionResult.instances.length})
                    </div>
                    {inspectionResult.instances.length === 0 ? (
                      <span className="muted">None within 10 m.</span>
                    ) : (
                      inspectionResult.instances.map((inst) => {
                        const instWarn = warnings.find(
                          (w) => w.target_kind === "instance" && w.target_id === inst.instance_id,
                        );
                        return (
                          <div
                            key={inst.instance_id}
                            className="property-card"
                            style={{ marginBottom: 6 }}
                          >
                            <div className="inline-row">
                              <button
                                type="button"
                                className="pill-link"
                                onClick={() => {
                                  setFocusedEntityId(inst.instance_id);
                                  setActiveTab("entities");
                                }}
                              >
                                {inst.name} →
                              </button>
                              <span className="muted mono">{inst.geometry?.geometry_type}</span>
                            </div>
                            <div className="muted mono" style={{ fontSize: 11 }}>
                              {inst.archetype_id} • dist: {inst.distance_m?.toFixed(2)} m
                            </div>
                            {instWarn && (
                              <div
                                className="badge badge-pinned"
                                style={{ alignSelf: "flex-start" }}
                                data-testid={`nearby-warning-${instWarn.code}`}
                              >
                                ⚠ {instWarn.code}
                              </div>
                            )}
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>
              )}
            </section>

            {pointExplainTrace && (
              <CausalExplanationPanel
                trace={pointExplainTrace}
                onClose={() => setPointExplainTrace(null)}
              />
            )}
          </aside>
        </div>
              )}
            </div>
      )}

      {/* ECOLOGY (Text-First, AI-Assisted Vertical Slice with Level 3 Technical Details) */}
      {studioSection === "ecology" && activeWorldId && activeWorld && (
        <EcologyWorkspace
          world={activeWorld}
          activeChunks={activeChunks}
          layers={layers}
          archetypes={archetypes}
          definitions={definitions}
          singletons={singletons}
          instances={instances}
          relationships={relationships}
          notes={notes}
          warnings={warnings}
          initialSelectedDefId={focusedDefinitionId}
          onRefresh={refreshActive}
          onEnterWorld3D={() => setAppSurface("world")}
          onJumpToMap={(xM, yM) => {
            setFocusMapTarget({ x: xM, y: yM, seq: Date.now() });
            setGeographyMode("map_tools");
            setStudioSection("geography");
            void handleInspectPoint(xM, yM);
          }}
          onJumpToNotes={(targetKind, targetId) => {
            setNotesFilterTarget({ targetKind, targetId });
            setStudioSection("notes");
          }}
        />
      )}

      {/* TECHNOLOGY (Catalog / Archetypes / Definitions) */}
      {studioSection === "technology" && activeWorldId && (
        <CatalogWorkspace
          worldId={activeWorldId}
          archetypes={archetypes}
          definitions={definitions}
          singletons={singletons}
          notes={notes}
          initialSelectedDefId={focusedDefinitionId}
          onRefresh={refreshActive}
          onJumpToNotes={(targetKind, targetId) => {
            setNotesFilterTarget({ targetKind, targetId });
            setStudioSection("notes");
          }}
        />
      )}

      {/* ADMINISTRATION (Schemas, Archetypes & Platform Configuration) */}
      {studioSection === "administration" && activeWorldId && (
        <AdministrationWorkspace
          worldId={activeWorldId}
          archetypes={archetypes}
          definitions={definitions}
          singletons={singletons}
          notes={notes}
          onRefresh={refreshActive}
          onJumpToNotes={(targetKind, targetId) => {
            setNotesFilterTarget({ targetKind, targetId });
            setStudioSection("notes");
          }}
        />
      )}

      {/* INHABITANTS & SETTLEMENTS (Entities & Relationships) */}
      {(studioSection === "inhabitants" || studioSection === "settlements") && activeWorldId && (
        <EntitiesWorkspace
          worldId={activeWorldId}
          archetypes={archetypes}
          definitions={definitions}
          instances={instances}
          relationships={relationships}
          notes={notes}
          warnings={warnings}
          initialSelectedInstanceId={focusedEntityId}
          onRefresh={refreshActive}
          onJumpToMap={(xM, yM) => {
            setFocusMapTarget({ x: xM, y: yM, seq: Date.now() });
            setGeographyMode("map_tools");
            setStudioSection("geography");
            void handleInspectPoint(xM, yM);
          }}
          onJumpToDefinition={(defId) => {
            setFocusedDefinitionId(defId);
            setStudioSection("ecology");
          }}
          onJumpToNotes={(targetKind, targetId) => {
            setNotesFilterTarget({ targetKind, targetId });
            setStudioSection("notes");
          }}
        />
      )}

      {/* COGNITION (M5 Roadmap Boundary) */}
      {studioSection === "cognition" && (
        <div className="studio-editorial-page" data-testid="studio-cognition-overview">
          <div className="studio-page-header">
            <div>
              <h1 className="studio-page-title">Cognition</h1>
              <p className="studio-page-subtitle">
                Subjective memory graphs &amp; tiered autonomous cognition (Milestone 5)
              </p>
            </div>
          </div>
          <div className="studio-info-card">
            <h3>Not yet simulated</h3>
            <p>
              Inhabitants currently operate under deterministic M3 settlement mechanisms and
              client-side illustrative routines. Per-inhabitant subjective memory, perception
              filters, and tiered autonomous cognition (<code>rules → SLMs → LLMs</code>) under the{" "}
              <em>Agent Proposes, World Engine Validates</em> contract arrive in Milestone 5.
            </p>
          </div>
        </div>
      )}

      {/* RULES WORKSPACE */}
      {studioSection === "rules" && activeWorldId && (
        <RulesWorkspace
          worldId={activeWorldId}
          onAfterRecalculate={refreshActive}
          onJumpToMap={(xM, yM) => {
            setFocusMapTarget({ x: xM, y: yM, seq: Date.now() });
            setActiveTab("world");
            void handleInspectPoint(xM, yM);
          }}
          onJumpToEntity={(instId) => {
            setFocusedEntityId(instId);
            setActiveTab("entities");
          }}
        />
      )}

      {/* 5. HISTORY WORKSPACE */}
      {studioSection === "history" && activeWorldId && (
        <HistoryWorkspace
          worldId={activeWorldId}
          undoState={undoState}
          onRefreshWorld={refreshActive}
          onSwitchToBranchedWorld={async (newId) => {
            const list = await api.listWorlds();
            setWorlds(list);
            setActiveWorldId(newId);
            setAppSurface("world");
          }}
        />
      )}

      {/* 6. NOTES & REFERENCES WORKSPACE */}
      {studioSection === "notes" && activeWorldId && activeWorld && (
        <NotesWorkspace
          worldId={activeWorldId}
          worldName={activeWorld.name}
          archetypes={archetypes}
          definitions={definitions}
          instances={instances}
          notes={notes}
          filterTarget={notesFilterTarget}
          onClearFilterTarget={() => setNotesFilterTarget(null)}
          onRefresh={refreshActive}
          onNavigateAttachment={(att: NoteAttachment) => {
            if (att.target_kind === "world") {
              setActiveTab("world");
            } else if (att.target_kind === "definition") {
              setFocusedDefinitionId(att.target_id);
              setActiveTab("catalog");
            } else if (att.target_kind === "archetype") {
              setActiveTab("catalog");
            } else if (att.target_kind === "instance") {
              setFocusedEntityId(att.target_id);
              setActiveTab("entities");
            } else if (att.target_kind === "rule") {
              setActiveTab("rules");
            }
          }}
        />
      )}
        </main>
      </div>
    </div>
  );
};
