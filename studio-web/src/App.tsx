import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  type CalendarReadout,
  type DefinitionRecord,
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
import { ArchetypePropertyForm } from "./forms/ArchetypePropertyForm";
import {
  type LayerRenderState,
  type MapTool,
  PlanarMapCanvas,
} from "./map/PlanarMapCanvas";
import { chunkKey } from "./map/coords";
import { base64ToBytes, decodeWsr1 } from "./map/wsr1";
import { CatalogWorkspace } from "./workspaces/CatalogWorkspace";
import { EntitiesWorkspace } from "./workspaces/EntitiesWorkspace";
import { HistoryWorkspace } from "./workspaces/HistoryWorkspace";
import { NotesWorkspace } from "./workspaces/NotesWorkspace";
import { RulesWorkspace } from "./workspaces/RulesWorkspace";

export type StudioTab = "world" | "catalog" | "entities" | "rules" | "history" | "notes";

export const App: React.FC = () => {
  const [worlds, setWorlds] = useState<WorldRecord[]>([]);
  const [activeWorldId, setActiveWorldId] = useState<string | null>(null);
  const [activeWorld, setActiveWorld] = useState<WorldRecord | null>(null);
  const [clockState, setClockState] = useState<WorldClockState | null>(null);
  const [calendarReadout, setCalendarReadout] = useState<CalendarReadout | null>(null);
  const [undoState, setUndoState] = useState<UndoState | null>(null);
  const [activeTab, setActiveTab] = useState<StudioTab>("world");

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

  // Point Inspection state
  const [inspectedPoint, setInspectedPoint] = useState<[number, number] | null>(null);
  const [inspectionResult, setInspectionResult] = useState<PointInspectionResult | null>(null);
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
    }
  }, [activeWorldId]);

  useEffect(() => {
    void loadWorlds();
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
      ]);

      setActiveWorld(summary.world);
      setClockState(summary.clock);
      setCalendarReadout(summary.calendar);
      setUndoState(summary.undo_state);
      setActiveChunks(new Set(chunkRes.active_chunks.map(([cx, cy]) => chunkKey(cx, cy))));
      setArchetypes(archList);
      setDefinitions(defList);
      setSingletons(singList);
      setInstances(instList.filter((i) => !i.is_singleton));
      setRelationships(relList);
      setNotes(noteList);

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
        const prevMeta = new Map(prev.map((p) => [p.layer.layer_id, p]));
        return layerRecords.map((ly) => ({
          layer: ly,
          visible: prevMeta.get(ly.layer_id)?.visible ?? true,
          opacity: prevMeta.get(ly.layer_id)?.opacity ?? 0.88,
          chunks: byId.get(ly.layer_id) ?? new Map(),
        }));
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
      try {
        const res = await api.inspectPoint(activeWorldId, xM, yM);
        setInspectionResult(res);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : String(err));
      }
    },
    [activeWorldId],
  );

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

  return (
    <div className="studio-shell">
      {/* GLOBAL STUDIO HEADER + FIVE WORKSPACES + NOTES NAVIGATION */}
      <header className="topbar">
        <div className="topbar-group">
          <span className="brand-title">World Studio</span>
          <select
            aria-label="Active World"
            data-testid="world-selector"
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
          <button onClick={() => setShowCreateWorldModal(true)}>+ World</button>
        </div>

        <nav className="workspace-tabs" aria-label="Studio Workspaces">
          {(
            [
              ["world", "World"],
              ["catalog", `Catalog (${definitions.length})`],
              ["entities", `Entities (${instances.length})`],
              ["rules", "Rules"],
              ["history", "History"],
              ["notes", `Notes (${notes.length})`],
            ] as Array<[StudioTab, string]>
          ).map(([tabId, label]) => (
            <button
              key={tabId}
              data-testid={`tab-${tabId}`}
              className={`tab-btn ${activeTab === tabId ? "active" : ""}`}
              onClick={() => setActiveTab(tabId)}
            >
              {label}
            </button>
          ))}
        </nav>

        <div className="topbar-group">
          <span className="muted mono" data-testid="event-seq-badge">
            Events: {undoState?.last_event_seq ?? 0}
          </span>
          <button
            data-testid="undo-button"
            disabled={!undoState || undoState.undo_stack.length === 0}
            onClick={handleUndo}
          >
            Undo ({undoState?.undo_stack.length ?? 0})
          </button>
          <button
            data-testid="redo-button"
            disabled={!undoState || undoState.redo_stack.length === 0}
            onClick={handleRedo}
          >
            Redo ({undoState?.redo_stack.length ?? 0})
          </button>
        </div>
      </header>

      {/* 1. WORLD WORKSPACE */}
      {activeTab === "world" && (
        <div className="workspace-body" data-testid="world-workspace">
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

            <section className="section-card">
              <h3 className="section-title">Raster Layers ({layers.length})</h3>
              {layers.map((ls) => (
                <div key={ls.layer.layer_id} style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                  <div className="inline-row">
                    <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                      <input
                        type="checkbox"
                        checked={ls.visible}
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
                    <span className="muted mono" style={{ fontSize: 10 }}>
                      {ls.layer.cell_size_m}m | {ls.layer.si_unit}
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={1}
                    step={0.05}
                    value={ls.opacity}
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
            <section className="section-card">
              <div className="inline-row">
                <h3 className="section-title">World Clock & Calendar</h3>
                <button
                  onClick={async () => {
                    if (!activeWorldId) return;
                    await api.stepClock(activeWorldId, 1);
                    await refreshWorldData(activeWorldId);
                  }}
                >
                  +1 Tick
                </button>
              </div>
              <div className="inline-row">
                <span className="muted">Simulation Tick</span>
                <span className="mono">{clockState?.current_tick ?? 0}</span>
              </div>
              <div className="inline-row">
                <span className="muted">Calendar Date</span>
                {calendarReadout?.epistemic_state === "derived" ? (
                  <span className="mono">
                    Yr {calendarReadout.year}, Day {calendarReadout.day_of_year}
                    {calendarReadout.active_season_name
                      ? ` (${calendarReadout.active_season_name})`
                      : ""}
                  </span>
                ) : (
                  <span className="badge badge-unknown">Unknown</span>
                )}
              </div>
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
                      Object.values(inspectionResult.rasters).map((r) => (
                        <div
                          key={r.layer_id}
                          className="inline-row"
                          style={{ marginBottom: 6 }}
                          data-testid={`inspect-raster-${r.layer_id}`}
                        >
                          <span>{r.name}</span>
                          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                            {r.value !== null && (
                              <span className="mono">
                                {r.value.toFixed(2)} {r.si_unit}
                              </span>
                            )}
                            <span className={`badge badge-${r.epistemic_state}`}>
                              {r.epistemic_state}
                            </span>
                          </div>
                        </div>
                      ))
                    )}
                  </div>

                  <div style={{ borderTop: "1px solid var(--border)", paddingTop: 8 }}>
                    <div className="section-title" style={{ marginBottom: 6 }}>
                      Nearby Spatial Entities ({inspectionResult.instances.length})
                    </div>
                    {inspectionResult.instances.length === 0 ? (
                      <span className="muted">None within 10 m.</span>
                    ) : (
                      inspectionResult.instances.map((inst) => (
                        <div key={inst.instance_id} className="property-card" style={{ marginBottom: 6 }}>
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
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </section>
          </aside>
        </div>
      )}

      {/* 2. CATALOG WORKSPACE */}
      {activeTab === "catalog" && activeWorldId && (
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
            setActiveTab("notes");
          }}
        />
      )}

      {/* 3. ENTITIES WORKSPACE */}
      {activeTab === "entities" && activeWorldId && (
        <EntitiesWorkspace
          worldId={activeWorldId}
          archetypes={archetypes}
          definitions={definitions}
          instances={instances}
          relationships={relationships}
          notes={notes}
          initialSelectedInstanceId={focusedEntityId}
          onRefresh={refreshActive}
          onJumpToMap={(xM, yM) => {
            setFocusMapTarget({ x: xM, y: yM, seq: Date.now() });
            setActiveTab("world");
            void handleInspectPoint(xM, yM);
          }}
          onJumpToDefinition={(defId) => {
            setFocusedDefinitionId(defId);
            setActiveTab("catalog");
          }}
          onJumpToNotes={(targetKind, targetId) => {
            setNotesFilterTarget({ targetKind, targetId });
            setActiveTab("notes");
          }}
        />
      )}

      {/* 4. RULES WORKSPACE */}
      {activeTab === "rules" && activeWorldId && <RulesWorkspace worldId={activeWorldId} />}

      {/* 5. HISTORY WORKSPACE */}
      {activeTab === "history" && activeWorldId && (
        <HistoryWorkspace
          worldId={activeWorldId}
          undoState={undoState}
          onRefreshWorld={refreshActive}
          onSwitchToBranchedWorld={async (newId) => {
            const list = await api.listWorlds();
            setWorlds(list);
            setActiveWorldId(newId);
            setActiveTab("world");
          }}
        />
      )}

      {/* 6. NOTES & REFERENCES WORKSPACE */}
      {activeTab === "notes" && activeWorldId && activeWorld && (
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
    </div>
  );
};
