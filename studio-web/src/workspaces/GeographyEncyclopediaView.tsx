import React, { useEffect, useMemo, useState } from "react";
import {
  type ConsistencyWarning,
  type InstanceRecord,
  type NoteRecord,
  type RegisteredArchetype,
  type WorldRecord,
  api,
} from "../api";
import { type LayerRenderState, PlanarMapCanvas } from "../map/PlanarMapCanvas";

interface GeographyEncyclopediaViewProps {
  world: WorldRecord;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
  archetypes: RegisteredArchetype[];
  instances: InstanceRecord[];
  notes: NoteRecord[];
  warnings: ConsistencyWarning[];
  onRefresh: () => Promise<void>;
  onShapeInWorld: (hint?: string) => void;
  onOpenMapTools: () => void;
  onJumpToMap: (xM: number, yM: number) => void;
}

const GEO_DOMAIN_TAG = "domain:geography";

function instanceCenter(inst: InstanceRecord): [number, number] | null {
  const g = inst.geometry;
  if (!g) return null;
  if (g.min_x != null && g.max_x != null && g.min_y != null && g.max_y != null) {
    return [(g.min_x + g.max_x) / 2, (g.min_y + g.max_y) / 2];
  }
  if (g.geometry_type === "Point" && Array.isArray(g.coordinates)) {
    return [Number(g.coordinates[0]), Number(g.coordinates[1])];
  }
  return null;
}

/**
 * Living Encyclopedia chapter for Geography:
 * Grounded directly in authoritative world state + approved canonical notes,
 * with a separate manually editable author note that AI never overwrites.
 */
export const GeographyEncyclopediaView: React.FC<GeographyEncyclopediaViewProps> = ({
  world,
  activeChunks,
  layers,
  archetypes,
  instances,
  notes,
  warnings,
  onRefresh,
  onShapeInWorld,
  onOpenMapTools,
  onJumpToMap,
}) => {
  const canonicalSummaryNote = useMemo(
    () =>
      notes.find(
        (n) => n.tags.includes(GEO_DOMAIN_TAG) && n.tags.includes("kind:canonical-summary"),
      ) ?? null,
    [notes],
  );

  const manualAuthorNote = useMemo(
    () =>
      notes.find(
        (n) =>
          n.tags.includes(GEO_DOMAIN_TAG) &&
          (n.tags.includes("kind:author-note") || n.tags.includes("world-description")),
      ) ?? null,
    [notes],
  );

  const [authorNoteText, setAuthorNoteText] = useState("");
  const [noteDirty, setNoteDirty] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    setAuthorNoteText(manualAuthorNote?.body_md ?? "");
    setNoteDirty(false);
    setSavedMsg(null);
  }, [world.world_id, manualAuthorNote?.note_id]);

  const archMap = useMemo(
    () => new Map(archetypes.map((a) => [`${a.archetype_id}@${a.archetype_version}`, a])),
    [archetypes],
  );

  // Derive accurate, grounded geographic facts strictly from authoritative world state
  const geoFacts = useMemo(() => {
    const elevLayer = layers.find((l) => l.layer.layer_id === "elevation");
    let minZ = Infinity;
    let maxZ = -Infinity;
    let validCells = 0;
    let paintedChunks = 0;

    if (elevLayer) {
      for (const tile of elevLayer.chunks.values()) {
        let chunkHasValid = false;
        for (let i = 0; i < tile.values.length; i++) {
          if (tile.valid[i]) {
            chunkHasValid = true;
            validCells++;
            if (tile.values[i] < minZ) minZ = tile.values[i];
            if (tile.values[i] > maxZ) maxZ = tile.values[i];
          }
        }
        if (chunkHasValid) paintedChunks++;
      }
    }

    const totalChunks = activeChunks.size;
    const unpaintedChunks = Math.max(0, totalChunks - paintedChunks);
    const areaHectares = (totalChunks * world.chunk_size_m * world.chunk_size_m) / 10000;

    const rivers: InstanceRecord[] = [];
    const bridges: InstanceRecord[] = [];
    const landmarks: InstanceRecord[] = [];

    for (const inst of instances) {
      const arch = archMap.get(`${inst.archetype_id}@${inst.archetype_version}`);
      const idAndName = `${inst.archetype_id} ${inst.name}`.toLowerCase();
      if (arch?.spec.roles?.includes("surface_water") || /\b(river|stream|creek|pond)\b/.test(idAndName)) {
        rivers.push(inst);
      } else if (/\b(bridge|footbridge)\b/.test(idAndName)) {
        bridges.push(inst);
      } else if (/\b(path|road|trail|hill|ridge|valley|meadow|landmark)\b/.test(idAndName)) {
        landmarks.push(inst);
      }
    }

    const paragraphs: string[] = [];
    if (totalChunks === 0) {
      paragraphs.push(
        `${world.name} does not have any charted terrain regions yet. Use Shape World to establish a valley, river, or hillside.`,
      );
    } else {
      const extentStr = `${world.name} spans ${totalChunks} charted region${totalChunks === 1 ? "" : "s"} (approximately ${areaHectares.toFixed(1)} hectares).`;
      let reliefStr = " Terrain elevation has not yet been sculpted.";
      if (validCells > 0 && Number.isFinite(minZ) && Number.isFinite(maxZ)) {
        const relief = maxZ - minZ;
        const landform =
          relief < 10
            ? "a gently level lowland"
            : relief < 50
              ? "a rolling valley with modest slopes"
              : "a valley rising into prominent surrounding hills";
        reliefStr = ` The sculpted terrain forms ${landform}, ranging from ${minZ.toFixed(0)} m at its lowest ground to ${maxZ.toFixed(0)} m on higher slopes.`;
      }
      const unchartedStr =
        unpaintedChunks > 0
          ? ` ${unpaintedChunks} activated region${unpaintedChunks === 1 ? " still has" : "s still have"} unpainted elevation (explicitly unknown).`
          : "";
      paragraphs.push(`${extentStr}${reliefStr}${unchartedStr}`);
    }

    if (rivers.length > 0 || bridges.length > 0) {
      const riverNames = rivers.map((r) => r.name).join(", ");
      const bridgeNames = bridges
        .map((b) => {
          const mat =
            b.properties.material?.value ?? b.properties.primary_material_id?.value ?? "";
          const matLabel = String(mat).toLowerCase().includes("stone")
            ? "stone"
            : String(mat).toLowerCase().includes("wood") || String(mat).toLowerCase().includes("timber")
              ? "wooden"
              : "";
          return matLabel ? `${b.name} (${matLabel})` : b.name;
        })
        .join(", ");
      const parts: string[] = [];
      if (rivers.length > 0) {
        parts.push(`Surface water flows through ${riverNames}`);
      }
      if (bridges.length > 0) {
        parts.push(
          rivers.length > 0
            ? `crossed by ${bridgeNames}`
            : `Crossings include ${bridgeNames}`,
        );
      }
      paragraphs.push(`${parts.join(", ")}.`);
    }

    return {
      totalChunks,
      paintedChunks,
      unpaintedChunks,
      hasElevation: validCells > 0 && Number.isFinite(minZ),
      minZ,
      maxZ,
      rivers,
      bridges,
      landmarks,
      paragraphs,
    };
  }, [world, activeChunks, layers, instances, archMap]);

  const handleSaveAuthorNote = async () => {
    setSaveBusy(true);
    setErrorMsg(null);
    setSavedMsg(null);
    try {
      await api.upsertNote(world.world_id, {
        note_id: manualAuthorNote?.note_id,
        title: "Geography — Author Notes",
        body_md: authorNoteText,
        tags: [GEO_DOMAIN_TAG, "kind:author-note"],
        attachments: [{ target_kind: "world", target_id: world.world_id }],
      });
      await onRefresh();
      setNoteDirty(false);
      setSavedMsg("Notes saved.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setSaveBusy(false);
    }
  };

  return (
    <div className="ecology-doc-scroll" data-testid="geography-encyclopedia-view">
      <div className="ecology-doc-container">
        {errorMsg && <div className="error-banner">{errorMsg}</div>}

        {/* AUTHORITATIVE CURRENT-STATE DESCRIPTION */}
        <section className="ecology-paper-card">
          <div className="inline-row" style={{ marginBottom: 10, flexWrap: "wrap", gap: 8 }}>
            <div>
              <h2 style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>
                {world.name} — Geography
              </h2>
              <span className="muted" style={{ fontSize: 12 }}>
                Objective description grounded in current authoritative terrain, water, and
                spatial features.
              </span>
            </div>
            <button
              type="button"
              className="studio-btn primary"
              onClick={() => onShapeInWorld()}
            >
              Shape in Shape World →
            </button>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 10, fontSize: 15, lineHeight: 1.65 }}>
            {geoFacts.paragraphs.map((p, idx) => (
              <p key={idx} style={{ margin: 0 }}>
                {p}
              </p>
            ))}
            {canonicalSummaryNote && (
              <p
                style={{
                  margin: 0,
                  paddingTop: 10,
                  borderTop: "1px solid #eef0f3",
                  color: "#2c3340",
                }}
              >
                {canonicalSummaryNote.body_md}
              </p>
            )}
          </div>

          {/* READ-ONLY MAP OVERVIEW */}
          <div style={{ marginTop: 16 }}>
            <div className="inline-row" style={{ marginBottom: 6 }}>
              <span className="muted" style={{ fontSize: 12 }}>
                Current Terrain &amp; Waterways
              </span>
              <button type="button" className="pill-link" style={{ fontSize: 12 }} onClick={onOpenMapTools}>
                Open Map &amp; Tools →
              </button>
            </div>
            <div className="ecology-map-frame">
              <PlanarMapCanvas
                chunkSizeM={world.chunk_size_m}
                activeChunks={activeChunks}
                layers={layers}
                activeLayerId={null}
                instances={instances}
                warnings={warnings}
                tool="pan_inspect"
                brushRadiusM={16}
                brushValue={0}
                vectorGeometryMode="Point"
                draftVertices={[]}
                inspectedPoint={null}
                onInspectPoint={() => {}}
                onActivateChunks={async () => {}}
                onCommitBrushPatch={async () => {}}
                onAddDraftVertex={() => {}}
              />
            </div>
          </div>
        </section>

        {/* GEOGRAPHIC FEATURES BY CATEGORY */}
        <div className="ecology-contents-grid">
          <section className="ecology-paper-card">
            <h3 style={{ margin: "0 0 10px", fontSize: 15, fontWeight: 600 }}>
              Waterways &amp; Crossings ({geoFacts.rivers.length + geoFacts.bridges.length})
            </h3>
            {geoFacts.rivers.length === 0 && geoFacts.bridges.length === 0 ? (
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                No rivers or bridges recorded yet.
              </p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {[...geoFacts.rivers, ...geoFacts.bridges].map((inst) => {
                  const center = instanceCenter(inst);
                  return (
                    <div key={inst.instance_id} className="ecology-entity-row">
                      <div className="inline-row">
                        <strong style={{ fontSize: 13.5 }}>{inst.name}</strong>
                        {center && (
                          <button
                            type="button"
                            className="pill-link"
                            style={{ fontSize: 12 }}
                            onClick={() => onJumpToMap(center[0], center[1])}
                          >
                            Locate →
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section className="ecology-paper-card">
            <h3 style={{ margin: "0 0 10px", fontSize: 15, fontWeight: 600 }}>
              Charted Regions &amp; Landmarks
            </h3>
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <div className="ecology-entity-row">
                <strong style={{ fontSize: 13.5 }}>
                  {geoFacts.paintedChunks} sculpted / {geoFacts.totalChunks} charted regions
                </strong>
                <span className="muted" style={{ fontSize: 12 }}>
                  {geoFacts.hasElevation
                    ? `Elevation ${geoFacts.minZ.toFixed(0)} m – ${geoFacts.maxZ.toFixed(0)} m`
                    : "No sculpted elevation yet"}
                </span>
              </div>
              {geoFacts.landmarks.map((inst) => {
                const center = instanceCenter(inst);
                return (
                  <div key={inst.instance_id} className="ecology-entity-row">
                    <div className="inline-row">
                      <strong style={{ fontSize: 13.5 }}>{inst.name}</strong>
                      {center && (
                        <button
                          type="button"
                          className="pill-link"
                          style={{ fontSize: 12 }}
                          onClick={() => onJumpToMap(center[0], center[1])}
                        >
                          Locate →
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        </div>

        {/* SEPARATE MANUAL CANONICAL NOTES (NEVER OVERWRITTEN BY AI) */}
        <section className="ecology-paper-card">
          <div className="inline-row" style={{ marginBottom: 8 }}>
            <div>
              <h3 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>
                Canonical Geography Notes
              </h3>
              <span className="muted" style={{ fontSize: 12 }}>
                Your own descriptive notes about atmosphere, regional lore, or landmarks. Shape
                World never overwrites these.
              </span>
            </div>
            <div className="inline-row" style={{ gap: 8 }}>
              {noteDirty && <span className="badge badge-pinned">Unsaved</span>}
              {savedMsg && !noteDirty && (
                <span className="muted" style={{ fontSize: 12 }}>
                  {savedMsg}
                </span>
              )}
            </div>
          </div>
          <textarea
            data-testid="geography-author-notes-textarea"
            className="ecology-prose-editor"
            style={{ minHeight: 110 }}
            rows={4}
            value={authorNoteText}
            onChange={(e) => {
              setAuthorNoteText(e.target.value);
              setNoteDirty(true);
              setSavedMsg(null);
            }}
            placeholder="Record qualitative geography details, regional names, seasonal river behavior, or visual intentions..."
          />
          <div className="inline-row" style={{ marginTop: 10, justifyContent: "flex-end" }}>
            <button
              type="button"
              className="studio-btn"
              disabled={saveBusy || !noteDirty}
              onClick={() => void handleSaveAuthorNote()}
            >
              {saveBusy ? "Saving..." : "Save Notes"}
            </button>
          </div>
        </section>
      </div>
    </div>
  );
};
