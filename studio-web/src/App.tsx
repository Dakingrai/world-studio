import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  type InstanceRecord,
  type PointInspectionResult,
  type RegisteredArchetype,
  type UndoState,
  type WorldRecord,
  api,
} from "./api";
import {
  type LayerRenderState,
  type MapTool,
  PlanarMapCanvas,
} from "./map/PlanarMapCanvas";
import { chunkKey } from "./map/coords";
import { base64ToBytes, decodeWsr1 } from "./map/wsr1";

export const App: React.FC = () => {
  const [worlds, setWorlds] = useState<WorldRecord[]>([]);
  const [activeWorldId, setActiveWorldId] = useState<string | null>(null);
  const [activeWorld, setActiveWorld] = useState<WorldRecord | null>(null);
  const [undoState, setUndoState] = useState<UndoState | null>(null);

  // Empty-workspace New World form state
  const [newWorldName, setNewWorldName] = useState("");
  const [newChunkSize, setNewChunkSize] = useState(256);
  const [newSeed, setNewSeed] = useState(42);
  const [showCreateWorldModal, setShowCreateWorldModal] = useState(false);

  // Spatial & Catalog state
  const [activeChunks, setActiveChunks] = useState<Set<string>>(new Set());
  const [layers, setLayers] = useState<LayerRenderState[]>([]);
  const [activeLayerId, setActiveLayerId] = useState<string | null>(null);
  const [archetypes, setArchetypes] = useState<RegisteredArchetype[]>([]);
  const [instances, setInstances] = useState<InstanceRecord[]>([]);

  // Tool & Brush state
  const [tool, setTool] = useState<MapTool>("pan_inspect");
  const [brushRadiusM, setBrushRadiusM] = useState(24);
  const [brushValue, setBrushValue] = useState(120);

  // Add Layer form
  const [newLayerId, setNewLayerId] = useState("elevation");
  const [newLayerName, setNewLayerName] = useState("Elevation");
  const [newLayerCellM, setNewLayerCellM] = useState(8);
  const [newLayerUnit, setNewLayerUnit] = useState("m");

  // Archetype YAML Registration & Vector Feature Authoring
  const [showYamlDrawer, setShowYamlDrawer] = useState(false);
  const [yamlInput, setYamlInput] = useState("");
  const [selectedSpatialArchId, setSelectedSpatialArchId] = useState<string>("");
  const [vectorGeometryMode, setVectorGeometryMode] = useState<"Point" | "LineString" | "Polygon">(
    "LineString",
  );
  const [draftVertices, setDraftVertices] = useState<Array<[number, number]>>([]);
  const [vectorName, setVectorName] = useState("");
  const [vectorProps, setVectorProps] = useState<Record<string, string>>({});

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
      const [summary, chunkRes, layerRecords, archList, instList] = await Promise.all([
        api.getWorldSummary(worldId),
        api.getActiveChunks(worldId),
        api.listLayers(worldId),
        api.listArchetypes(worldId),
        api.listInstances(worldId),
      ]);
      setActiveWorld(summary.world);
      setUndoState(summary.undo_state);
      setActiveChunks(new Set(chunkRes.active_chunks.map(([cx, cy]) => chunkKey(cx, cy))));
      setArchetypes(archList);
      setInstances(instList.filter((i) => !i.is_singleton));

      // Fetch chunk buffers for each raster layer while preserving existing visibility/opacity settings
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

  // Spatial direct instance_only archetypes eligible for vector/point drawing on the map
  const spatialDirectArchetypes = useMemo(
    () =>
      archetypes.filter(
        (a) =>
          a.spec.kind === "instance_only" &&
          a.spec.geometry.allowed_geometry_types.length > 0,
      ),
    [archetypes],
  );

  useEffect(() => {
    if (spatialDirectArchetypes.length > 0 && !selectedSpatialArchId) {
      const first = spatialDirectArchetypes[0];
      setSelectedSpatialArchId(first.archetype_id);
      setVectorGeometryMode(first.spec.geometry.allowed_geometry_types[0]);
    }
  }, [spatialDirectArchetypes, selectedSpatialArchId]);

  const selectedSpatialArch = useMemo(
    () => spatialDirectArchetypes.find((a) => a.archetype_id === selectedSpatialArchId) ?? null,
    [spatialDirectArchetypes, selectedSpatialArchId],
  );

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
      setInspectedPoint(null);
      setInspectionResult(null);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleActivateChunks = async (chunks: Array<[number, number]>) => {
    if (!activeWorldId) return;
    try {
      await api.activateChunks(activeWorldId, chunks);
      await refreshWorldData(activeWorldId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCreateLayer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeWorldId || !newLayerId.trim() || !newLayerName.trim()) return;
    try {
      setErrorBanner(null);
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
  };

  const handleCommitBrushPatch = async (
    layerId: string,
    mode: "paint" | "erase_unknown",
    chunks: Array<{ cx: number; cy: number; wsr1_b64: string | null }>,
  ) => {
    if (!activeWorldId) return;
    try {
      setErrorBanner(null);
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
        const res = await api.inspectPoint(activeWorldId, inspectedPoint[0], inspectedPoint[1]);
        setInspectionResult(res);
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleInspectPoint = async (xM: number, yM: number) => {
    if (!activeWorldId) return;
    setInspectedPoint([xM, yM]);
    try {
      const res = await api.inspectPoint(activeWorldId, xM, yM);
      setInspectionResult(res);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleRegisterYaml = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeWorldId || !yamlInput.trim()) return;
    try {
      setErrorBanner(null);
      const reg = await api.registerArchetype(activeWorldId, yamlInput);
      setYamlInput("");
      setShowYamlDrawer(false);
      await refreshWorldData(activeWorldId);
      if (
        reg.spec.kind === "instance_only" &&
        reg.spec.geometry.allowed_geometry_types.length > 0
      ) {
        setSelectedSpatialArchId(reg.archetype_id);
        setVectorGeometryMode(reg.spec.geometry.allowed_geometry_types[0]);
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCommitVectorFeature = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeWorldId || !selectedSpatialArch) return;
    if (!vectorName.trim()) {
      setErrorBanner("Provide a name for the spatial feature instance.");
      return;
    }

    let coordinates: unknown;
    if (vectorGeometryMode === "Point") {
      if (draftVertices.length < 1) {
        setErrorBanner("Click on the map to place a Point coordinate.");
        return;
      }
      coordinates = draftVertices[draftVertices.length - 1];
    } else if (vectorGeometryMode === "LineString") {
      if (draftVertices.length < 2) {
        setErrorBanner("LineString requires at least 2 vertices on the map.");
        return;
      }
      coordinates = draftVertices;
    } else {
      if (draftVertices.length < 3) {
        setErrorBanner("Polygon requires at least 3 vertices on the map.");
        return;
      }
      const first = draftVertices[0];
      const last = draftVertices[draftVertices.length - 1];
      const ring =
        first[0] === last[0] && first[1] === last[1]
          ? draftVertices
          : [...draftVertices, first];
      coordinates = [ring];
    }

    const parsedProps: Record<string, unknown> = {};
    for (const f of selectedSpatialArch.spec.instance_fields) {
      if (f.derived_by_rule) continue;
      const raw = vectorProps[f.name];
      if (raw === undefined || raw.trim() === "") continue;
      if (f.field_type === "float") parsedProps[f.name] = Number(raw);
      else if (f.field_type === "int") parsedProps[f.name] = parseInt(raw, 10);
      else if (f.field_type === "bool") parsedProps[f.name] = raw === "true";
      else parsedProps[f.name] = raw;
    }

    try {
      setErrorBanner(null);
      await api.createInstance(activeWorldId, {
        archetype_id: selectedSpatialArch.archetype_id,
        name: vectorName.trim(),
        properties: parsedProps,
        geometry: {
          geometry_type: vectorGeometryMode,
          coordinates,
        },
      });
      setDraftVertices([]);
      setVectorName("");
      await refreshWorldData(activeWorldId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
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

  // Empty Workspace state (zero pre-seeded demo worlds!)
  if (worlds.length === 0 || showCreateWorldModal) {
    return (
      <div className="studio-shell">
        <header className="topbar">
          <div className="topbar-group">
            <span className="brand-title">World Studio</span>
            <span className="muted">Planar Spatial Kernel (M1b)</span>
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
      <header className="topbar">
        <div className="topbar-group">
          <span className="brand-title">World Studio</span>
          <select
            aria-label="Active World"
            value={activeWorldId ?? ""}
            onChange={(e) => setActiveWorldId(e.target.value)}
          >
            {worlds.map((w) => (
              <option key={w.world_id} value={w.world_id}>
                {w.name} ({w.chunk_size_m}m chunks)
              </option>
            ))}
          </select>
          <button onClick={() => setShowCreateWorldModal(true)}>+ New World</button>
        </div>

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

      <div className="workspace-body">
        {/* LEFT SIDEBAR: TOOLS, BRUSH, LAYERS & VECTOR AUTHORING */}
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
                style={{ gridColumn: "1 / -1" }}
                className={tool === "draw_vector" ? "active" : ""}
                onClick={() => {
                  setTool("draw_vector");
                  setDraftVertices([]);
                }}
              >
                Draw Planar Feature
              </button>
            </div>
            <span className="muted" style={{ fontSize: 11 }}>
              Hold <span className="mono">Space</span> + drag or middle-drag to pan anytime. Scroll
              to zoom around cursor.
            </span>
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

          {tool === "draw_vector" && (
            <section className="section-card">
              <div className="inline-row">
                <h3 className="section-title">Draw Spatial Feature</h3>
                <button onClick={() => setShowYamlDrawer((v) => !v)}>+ YAML Archetype</button>
              </div>

              {spatialDirectArchetypes.length === 0 ? (
                <p className="muted" style={{ margin: 0 }}>
                  Register an <span className="mono">instance_only</span> spatial YAML archetype
                  (e.g., watercourse or region) to draw planar vectors.
                </p>
              ) : (
                <form onSubmit={handleCommitVectorFeature} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div className="field-row">
                    <label>Feature Archetype</label>
                    <select
                      value={selectedSpatialArchId}
                      onChange={(e) => {
                        const nextId = e.target.value;
                        setSelectedSpatialArchId(nextId);
                        const arch = spatialDirectArchetypes.find((a) => a.archetype_id === nextId);
                        if (arch) {
                          setVectorGeometryMode(arch.spec.geometry.allowed_geometry_types[0]);
                        }
                        setDraftVertices([]);
                      }}
                    >
                      {spatialDirectArchetypes.map((a) => (
                        <option key={`${a.archetype_id}-${a.archetype_version}`} value={a.archetype_id}>
                          {a.spec.display_name} (v{a.archetype_version})
                        </option>
                      ))}
                    </select>
                  </div>

                  {selectedSpatialArch && (
                    <>
                      <div className="field-row">
                        <label>Geometry Type</label>
                        <select
                          value={vectorGeometryMode}
                          onChange={(e) => {
                            setVectorGeometryMode(e.target.value as "Point" | "LineString" | "Polygon");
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
                        <label>Instance Name</label>
                        <input
                          data-testid="vector-name-input"
                          value={vectorName}
                          onChange={(e) => setVectorName(e.target.value)}
                          placeholder="e.g. West Brook"
                          required
                        />
                      </div>

                      {selectedSpatialArch.spec.instance_fields
                        .filter((f) => !f.derived_by_rule)
                        .map((f) => (
                          <div key={f.name} className="field-row">
                            <label>
                              {f.label} {f.si_unit ? `(${f.si_unit})` : ""} {f.required ? "*" : ""}
                            </label>
                            {f.field_type === "bool" ? (
                              <select
                                value={vectorProps[f.name] ?? ""}
                                onChange={(e) =>
                                  setVectorProps((p) => ({ ...p, [f.name]: e.target.value }))
                                }
                              >
                                <option value="">Unknown (unauthored)</option>
                                <option value="true">True</option>
                                <option value="false">False</option>
                              </select>
                            ) : (
                              <input
                                data-testid={`vector-prop-${f.name}`}
                                type={f.field_type === "float" || f.field_type === "int" ? "number" : "text"}
                                step="any"
                                required={f.required}
                                value={vectorProps[f.name] ?? ""}
                                onChange={(e) =>
                                  setVectorProps((p) => ({ ...p, [f.name]: e.target.value }))
                                }
                              />
                            )}
                          </div>
                        ))}

                      <div className="inline-row">
                        <span className="muted mono">Vertices: {draftVertices.length}</span>
                        <button type="button" onClick={() => setDraftVertices([])}>
                          Clear Pts
                        </button>
                      </div>
                      <button type="submit" className="primary" data-testid="commit-vector-btn">
                        Commit {vectorGeometryMode}
                      </button>
                    </>
                  )}
                </form>
              )}
            </section>
          )}

          {(showYamlDrawer || archetypes.length === 0) && (
            <section className="section-card">
              <h3 className="section-title">Register Archetype from YAML</h3>
              <form onSubmit={handleRegisterYaml} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <textarea
                  data-testid="archetype-yaml-textarea"
                  rows={8}
                  className="mono"
                  placeholder="Paste declarative Archetype YAML..."
                  value={yamlInput}
                  onChange={(e) => setYamlInput(e.target.value)}
                />
                <button type="submit" className="primary" data-testid="register-yaml-submit">
                  Register into World SQLite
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

            <form onSubmit={handleCreateLayer} style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 6, paddingTop: 8, borderTop: "1px solid var(--border)" }}>
              <span className="muted" style={{ fontSize: 11 }}>Add Authored Raster Layer</span>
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

        {/* CENTER: PLANAR 2D CANVAS */}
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
          onInspectPoint={handleInspectPoint}
          onActivateChunks={handleActivateChunks}
          onCommitBrushPatch={handleCommitBrushPatch}
          onAddDraftVertex={(pt) => setDraftVertices((prev) => [...prev, pt])}
        />

        {/* RIGHT SIDEBAR: POINT INSPECTOR & SPATIAL SUMMARY */}
        <aside className="sidebar sidebar-right">
          <section className="section-card">
            <h3 className="section-title">World Spatial Summary</h3>
            <div className="inline-row">
              <span className="muted">Active Chunks</span>
              <span className="mono" data-testid="active-chunk-count">{activeChunks.size}</span>
            </div>
            <div className="inline-row">
              <span className="muted">Spatial Instances</span>
              <span className="mono" data-testid="spatial-instance-count">{instances.length}</span>
            </div>
            <div className="inline-row">
              <span className="muted">Registered Archetypes</span>
              <span className="mono">{archetypes.length}</span>
            </div>
          </section>

          <section className="section-card" data-testid="point-inspector-panel">
            <h3 className="section-title">Point Value Inspector</h3>
            {!inspectionResult ? (
              <p className="muted" style={{ margin: 0 }}>
                Select <strong>Pan / Inspect</strong> and click any planar coordinate{" "}
                <span className="mono">(x, y)</span> to inspect raster values, epistemic states, and
                vector features.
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
                    Nearby Spatial Instances ({inspectionResult.instances.length})
                  </div>
                  {inspectionResult.instances.length === 0 ? (
                    <span className="muted">None within 10 m.</span>
                  ) : (
                    inspectionResult.instances.map((inst) => (
                      <div
                        key={inst.instance_id}
                        style={{
                          padding: "6px 8px",
                          background: "var(--bg-panel)",
                          borderRadius: 6,
                          marginBottom: 6,
                          fontSize: 12,
                        }}
                      >
                        <div className="inline-row">
                          <strong>{inst.name}</strong>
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
    </div>
  );
};
