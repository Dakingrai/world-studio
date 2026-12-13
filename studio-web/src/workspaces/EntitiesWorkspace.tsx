import React, { useEffect, useMemo, useState } from "react";
import {
  type ConsistencyWarning,
  type DefinitionRecord,
  type ExplainTrace,
  type InstanceRecord,
  type NoteRecord,
  type RegisteredArchetype,
  type RelationshipRecord,
  api,
} from "../api";
import { CausalExplanationPanel } from "../components/CausalExplanationPanel";
import { ArchetypePropertyForm } from "../forms/ArchetypePropertyForm";

interface EntitiesWorkspaceProps {
  worldId: string;
  archetypes: RegisteredArchetype[];
  definitions: DefinitionRecord[];
  instances: InstanceRecord[];
  relationships: RelationshipRecord[];
  notes: NoteRecord[];
  warnings?: ConsistencyWarning[];
  initialSelectedInstanceId?: string | null;
  onRefresh: () => Promise<void>;
  onJumpToMap: (xM: number, yM: number, instanceId: string) => void;
  onJumpToDefinition: (definitionId: string) => void;
  onJumpToNotes: (targetKind: string, targetId: string) => void;
}

function getRepresentativeCoords(inst: InstanceRecord): [number, number] | null {
  if (!inst.geometry) return null;
  if (inst.geometry.geometry_type === "Point") {
    const [x, y] = inst.geometry.coordinates as [number, number];
    return [x, y];
  }
  if (
    typeof inst.geometry.min_x === "number" &&
    typeof inst.geometry.max_x === "number" &&
    typeof inst.geometry.min_y === "number" &&
    typeof inst.geometry.max_y === "number"
  ) {
    return [
      (inst.geometry.min_x + inst.geometry.max_x) * 0.5,
      (inst.geometry.min_y + inst.geometry.max_y) * 0.5,
    ];
  }
  return null;
}

export const EntitiesWorkspace: React.FC<EntitiesWorkspaceProps> = ({
  worldId,
  archetypes,
  definitions,
  instances,
  relationships,
  notes,
  warnings = [],
  initialSelectedInstanceId,
  onRefresh,
  onJumpToMap,
  onJumpToDefinition,
  onJumpToNotes,
}) => {
  const [searchQuery, setSearchQuery] = useState("");
  const [archFilter, setArchFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(initialSelectedInstanceId ?? null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Create Instance form
  const [showCreate, setShowCreate] = useState(false);
  const [createMode, setCreateMode] = useState<"paired" | "direct">("paired");
  const [createDefKey, setCreateDefKey] = useState("");
  const [createDirectArchId, setCreateDirectArchId] = useState("");
  const [createName, setCreateName] = useState("");
  const [createPlacePoint, setCreatePlacePoint] = useState(false);
  const [createX, setCreateX] = useState("0");
  const [createY, setCreateY] = useState("0");

  // Migration target state
  const [migrationTargetVer, setMigrationTargetVer] = useState<number | null>(null);
  const [explainTrace, setExplainTrace] = useState<ExplainTrace | null>(null);

  // New Relationship form
  const [relType, setRelType] = useState("related_to");
  const [relTargetKind, setRelTargetKind] = useState<"instance" | "definition">("instance");
  const [relTargetId, setRelTargetId] = useState("");

  useEffect(() => {
    setExplainTrace(null);
  }, [selectedId]);

  useEffect(() => {
    if (initialSelectedInstanceId) {
      setSelectedId(initialSelectedInstanceId);
    }
  }, [initialSelectedInstanceId]);

  const filteredInstances = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return instances.filter((inst) => {
      if (archFilter && inst.archetype_id !== archFilter) return false;
      if (
        q &&
        !inst.name.toLowerCase().includes(q) &&
        !inst.instance_id.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [instances, searchQuery, archFilter]);

  const selectedInstance = useMemo(() => {
    return instances.find((i) => i.instance_id === selectedId) ?? filteredInstances[0] ?? null;
  }, [instances, selectedId, filteredInstances]);

  const selectedInstArch = useMemo(() => {
    if (!selectedInstance) return null;
    return (
      archetypes.find(
        (a) =>
          a.archetype_id === selectedInstance.archetype_id &&
          a.archetype_version === selectedInstance.archetype_version,
      ) ?? null
    );
  }, [archetypes, selectedInstance]);

  const boundDefinition = useMemo(() => {
    if (!selectedInstance?.definition_id || !selectedInstance?.definition_version) return null;
    return (
      definitions.find(
        (d) =>
          d.definition_id === selectedInstance.definition_id &&
          d.definition_version === selectedInstance.definition_version,
      ) ?? null
    );
  }, [definitions, selectedInstance]);

  // Same-archetype-version Definition migration candidates (M1a/M1c scope)
  const sameSchemaMigrationCandidates = useMemo(() => {
    if (!selectedInstance?.definition_id || !boundDefinition) return [];
    return definitions
      .filter(
        (d) =>
          d.definition_id === selectedInstance.definition_id &&
          d.definition_version !== selectedInstance.definition_version &&
          d.archetype_version === boundDefinition.archetype_version,
      )
      .sort((a, b) => b.definition_version - a.definition_version);
  }, [definitions, selectedInstance, boundDefinition]);

  useEffect(() => {
    if (sameSchemaMigrationCandidates.length > 0) {
      setMigrationTargetVer(sameSchemaMigrationCandidates[0].definition_version);
    } else {
      setMigrationTargetVer(null);
    }
  }, [sameSchemaMigrationCandidates]);

  const pairedDefs = useMemo(() => {
    return definitions.filter((d) => {
      const arch = archetypes.find(
        (a) => a.archetype_id === d.archetype_id && a.archetype_version === d.archetype_version,
      );
      return arch?.spec.kind === "entity_pair" && !d.is_archived;
    });
  }, [definitions, archetypes]);

  const directArchetypes = useMemo(
    () => archetypes.filter((a) => a.spec.kind === "instance_only"),
    [archetypes],
  );

  useEffect(() => {
    if (pairedDefs.length > 0 && !createDefKey) {
      setCreateDefKey(`${pairedDefs[0].definition_id}@${pairedDefs[0].definition_version}`);
    }
    if (directArchetypes.length > 0 && !createDirectArchId) {
      setCreateDirectArchId(directArchetypes[0].archetype_id);
    }
  }, [pairedDefs, directArchetypes, createDefKey, createDirectArchId]);

  const activeCreateArch = useMemo(() => {
    if (createMode === "paired") {
      const [did, verS] = createDefKey.split("@");
      const def = pairedDefs.find(
        (d) => d.definition_id === did && d.definition_version === Number(verS),
      );
      if (!def) return null;
      return (
        archetypes.find(
          (a) => a.archetype_id === def.archetype_id && a.archetype_version === def.archetype_version,
        ) ?? null
      );
    }
    return directArchetypes.find((a) => a.archetype_id === createDirectArchId) ?? null;
  }, [createMode, createDefKey, createDirectArchId, pairedDefs, directArchetypes, archetypes]);

  const relatedEdges = useMemo(() => {
    if (!selectedInstance) return [];
    return relationships.filter(
      (r) =>
        (r.source_kind === "instance" && r.source_id === selectedInstance.instance_id) ||
        (r.target_kind === "instance" && r.target_id === selectedInstance.instance_id),
    );
  }, [relationships, selectedInstance]);

  return (
    <div className="pane-grid-2" data-testid="entities-workspace">
      {/* LEFT: SEARCHABLE / FILTERABLE INSTANCES TABLE */}
      <div className="pane-col">
        <div className="inline-row">
          <h3 className="section-title">World Entities ({filteredInstances.length})</h3>
          <button
            className="primary"
            data-testid="entities-new-btn"
            onClick={() => setShowCreate((v) => !v)}
          >
            + New Instance
          </button>
        </div>

        {errorMsg && <div className="error-banner">{errorMsg}</div>}

        <div className="inline-row">
          <input
            data-testid="entities-search-input"
            placeholder="Search name or ID..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            style={{ flex: 1 }}
          />
          <select value={archFilter} onChange={(e) => setArchFilter(e.target.value)}>
            <option value="">All Archetypes</option>
            {[...new Set(archetypes.filter((a) => a.spec.kind !== "singleton").map((a) => a.archetype_id))].map(
              (aid) => (
                <option key={aid} value={aid}>
                  {aid}
                </option>
              ),
            )}
          </select>
        </div>

        {showCreate && (
          <div className="section-card" data-testid="create-instance-card">
            <div className="inline-row">
              <strong>Create Entity Instance</strong>
              <button onClick={() => setShowCreate(false)}>Cancel</button>
            </div>
            <div className="inline-row">
              <button
                type="button"
                className={createMode === "paired" ? "active" : ""}
                onClick={() => setCreateMode("paired")}
                style={{ flex: 1 }}
              >
                From Catalog Definition
              </button>
              <button
                type="button"
                className={createMode === "direct" ? "active" : ""}
                onClick={() => setCreateMode("direct")}
                style={{ flex: 1 }}
              >
                Direct (instance_only)
              </button>
            </div>

            {createMode === "paired" ? (
              <div className="field-row">
                <label>Definition & Version</label>
                <select value={createDefKey} onChange={(e) => setCreateDefKey(e.target.value)}>
                  {pairedDefs.map((d) => (
                    <option
                      key={`${d.definition_id}@${d.definition_version}`}
                      value={`${d.definition_id}@${d.definition_version}`}
                    >
                      {d.name} (v{d.definition_version})
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <div className="field-row">
                <label>Direct Archetype</label>
                <select
                  value={createDirectArchId}
                  onChange={(e) => setCreateDirectArchId(e.target.value)}
                >
                  {directArchetypes.map((a) => (
                    <option key={a.archetype_id} value={a.archetype_id}>
                      {a.spec.display_name} (v{a.archetype_version})
                    </option>
                  ))}
                </select>
              </div>
            )}

            {activeCreateArch && (
              <ArchetypePropertyForm
                fields={activeCreateArch.spec.instance_fields}
                submitLabel="Create Instance"
                testIdPrefix="new-inst"
                extraHeaderFields={
                  <>
                    <div className="field-row">
                      <label>Instance Name *</label>
                      <input
                        data-testid="new-inst-name-input"
                        value={createName}
                        onChange={(e) => setCreateName(e.target.value)}
                        required
                      />
                    </div>
                    {activeCreateArch.spec.geometry.allowed_geometry_types.includes("Point") && (
                      <div className="property-card">
                        <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                          <input
                            type="checkbox"
                            data-testid="new-inst-place-point-checkbox"
                            checked={
                              createPlacePoint || activeCreateArch.spec.geometry.geometry_required
                            }
                            onChange={(e) => setCreatePlacePoint(e.target.checked)}
                          />
                          <span>Place Point on Planar Map (m)</span>
                        </label>
                        {(createPlacePoint || activeCreateArch.spec.geometry.geometry_required) && (
                          <div className="inline-row">
                            <input
                              data-testid="new-inst-x-input"
                              type="number"
                              step="any"
                              value={createX}
                              onChange={(e) => setCreateX(e.target.value)}
                              placeholder="X (m)"
                              style={{ width: "50%" }}
                            />
                            <input
                              data-testid="new-inst-y-input"
                              type="number"
                              step="any"
                              value={createY}
                              onChange={(e) => setCreateY(e.target.value)}
                              placeholder="Y (m)"
                              style={{ width: "50%" }}
                            />
                          </div>
                        )}
                      </div>
                    )}
                  </>
                }
                onSubmit={async (props) => {
                  const shouldPlace =
                    activeCreateArch.spec.geometry.allowed_geometry_types.includes("Point") &&
                    (createPlacePoint || activeCreateArch.spec.geometry.geometry_required);
                  const geometry = shouldPlace
                    ? {
                        geometry_type: "Point" as const,
                        coordinates: [Number(createX), Number(createY)],
                      }
                    : null;

                  let created: InstanceRecord;
                  if (createMode === "paired") {
                    const [did, verS] = createDefKey.split("@");
                    created = await api.createInstance(worldId, {
                      definition_id: did,
                      definition_version: Number(verS),
                      name: createName.trim(),
                      properties: props,
                      geometry,
                    });
                  } else {
                    created = await api.createInstance(worldId, {
                      archetype_id: activeCreateArch.archetype_id,
                      archetype_version: activeCreateArch.archetype_version,
                      name: createName.trim(),
                      properties: props,
                      geometry,
                    });
                  }
                  setCreateName("");
                  setShowCreate(false);
                  await onRefresh();
                  setSelectedId(created.instance_id);
                }}
              />
            )}
          </div>
        )}

        <table className="data-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Binding</th>
              <th>Geometry</th>
            </tr>
          </thead>
          <tbody>
            {filteredInstances.map((inst) => {
              const coords = getRepresentativeCoords(inst);
              return (
                <tr
                  key={inst.instance_id}
                  data-testid={`entity-row-${inst.instance_id}`}
                  className={`clickable-row ${selectedInstance?.instance_id === inst.instance_id ? "selected-row" : ""}`}
                  onClick={() => setSelectedId(inst.instance_id)}
                >
                  <td>
                    <strong>{inst.name}</strong>
                    <div className="muted mono" style={{ fontSize: 10 }}>
                      {inst.instance_id}
                    </div>
                  </td>
                  <td className="mono" style={{ fontSize: 11 }}>
                    {inst.definition_id ? (
                      <span>
                        {inst.definition_id} <span className="badge badge-authored">v{inst.definition_version}</span>
                      </span>
                    ) : (
                      <span>{inst.archetype_id} (direct)</span>
                    )}
                  </td>
                  <td className="mono" style={{ fontSize: 11 }}>
                    {inst.geometry
                      ? `${inst.geometry.geometry_type}${coords ? ` (${coords[0].toFixed(0)}, ${coords[1].toFixed(0)})` : ""}`
                      : "—"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* RIGHT: INSTANCE DETAIL INSPECTOR, MIGRATION, PROVENANCE PINS & RELATIONSHIPS */}
      <div className="pane-col" data-testid="entity-detail-inspector">
        {!selectedInstance || !selectedInstArch ? (
          <p className="muted">Select or create an entity instance to inspect its properties, provenance, and relationships.</p>
        ) : (
          <>
            <div className="section-card">
              <div className="inline-row">
                <div>
                  <h2 style={{ margin: 0, fontSize: 17 }}>{selectedInstance.name}</h2>
                  <div className="muted mono" style={{ fontSize: 11 }}>
                    ID: {selectedInstance.instance_id} • Archetype: {selectedInstance.archetype_id}@v
                    {selectedInstance.archetype_version}
                  </div>
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  {getRepresentativeCoords(selectedInstance) && (
                    <button
                      className="primary"
                      data-testid="jump-to-map-btn"
                      onClick={() => {
                        const pt = getRepresentativeCoords(selectedInstance)!;
                        onJumpToMap(pt[0], pt[1], selectedInstance.instance_id);
                      }}
                    >
                      Jump to Map →
                    </button>
                  )}
                  <button
                    onClick={() => onJumpToNotes("instance", selectedInstance.instance_id)}
                  >
                    Notes (
                    {
                      notes.filter((n) =>
                        n.attachments.some(
                          (a) =>
                            a.target_kind === "instance" &&
                            a.target_id === selectedInstance.instance_id,
                        ),
                      ).length
                    }
                    )
                  </button>
                  <button
                    onClick={async () => {
                      await api.deleteInstance(worldId, selectedInstance.instance_id);
                      setSelectedId(null);
                      await onRefresh();
                    }}
                  >
                    Delete
                  </button>
                </div>
              </div>

              {/* DEFINITION BINDING & SAME-SCHEMA V1 -> V2 MIGRATION */}
              {selectedInstance.definition_id && boundDefinition && (
                <div
                  className="property-card"
                  style={{ marginTop: 4 }}
                  data-testid="instance-definition-binding-card"
                >
                  <div className="inline-row">
                    <span>
                      Bound Definition:{" "}
                      <button
                        type="button"
                        className="pill-link"
                        onClick={() => onJumpToDefinition(boundDefinition.definition_id)}
                      >
                        {boundDefinition.name} (v{boundDefinition.definition_version})
                      </button>
                    </span>
                    <span className="badge badge-authored" data-testid="bound-def-version-badge">
                      v{boundDefinition.definition_version}
                    </span>
                  </div>

                  {sameSchemaMigrationCandidates.length > 0 && migrationTargetVer !== null && (
                    <div className="inline-row" style={{ marginTop: 6 }}>
                      <span className="muted" style={{ fontSize: 12 }}>
                        Upgrade / Switch Same-Schema Version:
                      </span>
                      <div style={{ display: "flex", gap: 6 }}>
                        <select
                          data-testid="migrate-version-select"
                          value={migrationTargetVer}
                          onChange={(e) => setMigrationTargetVer(Number(e.target.value))}
                        >
                          {sameSchemaMigrationCandidates.map((c) => (
                            <option key={c.definition_version} value={c.definition_version}>
                              v{c.definition_version}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          className="primary"
                          data-testid="migrate-instance-btn"
                          onClick={async () => {
                            try {
                              setErrorMsg(null);
                              await api.migrateInstance(
                                worldId,
                                selectedInstance.instance_id,
                                migrationTargetVer,
                              );
                              await onRefresh();
                            } catch (err) {
                              setErrorMsg(err instanceof Error ? err.message : String(err));
                            }
                          }}
                        >
                          Migrate to v{migrationTargetVer}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* INSTANCE CONSISTENCY WARNINGS */}
            {warnings
              .filter((w) => w.target_kind === "instance" && w.target_id === selectedInstance.instance_id)
              .map((w) => (
                <div
                  key={w.warning_id}
                  className="section-card"
                  style={{ borderColor: "#f59e0b" }}
                  data-testid={`entity-warning-${w.code}`}
                >
                  <div className="inline-row">
                    <strong>⚠ {w.code}</strong>
                    <span className="badge badge-pinned">{w.severity}</span>
                  </div>
                  <span style={{ fontSize: 12 }}>{w.message}</span>
                </div>
              ))}

            {/* INSTANCE PROPERTIES + PROVENANCE / PIN OVERRIDES */}
            <div className="section-card">
              <h3 className="section-title">Instance Properties & Provenance</h3>
              {selectedInstArch.spec.instance_fields.length === 0 ? (
                <span className="muted">This archetype defines no instance-level fields.</span>
              ) : (
                <ArchetypePropertyForm
                  fields={selectedInstArch.spec.instance_fields}
                  initialProperties={selectedInstance.properties}
                  submitLabel="Save Instance Properties"
                  testIdPrefix="edit-inst"
                  onSubmit={async (props) => {
                    await api.updateInstance(worldId, selectedInstance.instance_id, {
                      properties: props,
                    });
                    await onRefresh();
                  }}
                  onPinProperty={async (fieldName, val, unit) => {
                    await api.pinInstanceProperty(
                      worldId,
                      selectedInstance.instance_id,
                      fieldName,
                      val,
                      unit,
                    );
                    await onRefresh();
                  }}
                  onUnpinProperty={async (fieldName) => {
                    await api.unpinInstanceProperty(
                      worldId,
                      selectedInstance.instance_id,
                      fieldName,
                    );
                    await onRefresh();
                  }}
                  onExplainProperty={async (fieldName) => {
                    try {
                      setErrorMsg(null);
                      const tr = await api.explainTarget(worldId, {
                        target_kind: "instance_property",
                        instance_id: selectedInstance.instance_id,
                        field_name: fieldName,
                      });
                      setExplainTrace(tr);
                    } catch (err) {
                      setErrorMsg(err instanceof Error ? err.message : String(err));
                    }
                  }}
                />
              )}
            </div>

            {explainTrace && (
              <CausalExplanationPanel
                trace={explainTrace}
                onClose={() => setExplainTrace(null)}
              />
            )}

            {/* NAVIGABLE RELATIONSHIPS */}
            <div className="section-card" data-testid="relationships-card">
              <h3 className="section-title">Navigable Relationships ({relatedEdges.length})</h3>
              {relatedEdges.map((rel) => {
                const isOutgoing =
                  rel.source_kind === "instance" && rel.source_id === selectedInstance.instance_id;
                const otherKind = isOutgoing ? rel.target_kind : rel.source_kind;
                const otherId = isOutgoing ? rel.target_id : rel.source_id;
                const otherInst =
                  otherKind === "instance"
                    ? instances.find((i) => i.instance_id === otherId)
                    : null;
                const otherLabel = otherInst ? `${otherInst.name} (${otherId})` : `${otherKind}:${otherId}`;

                return (
                  <div key={rel.relationship_id} className="inline-row property-card" style={{ flexDirection: "row" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                      <span className="mono" style={{ fontSize: 11 }}>
                        {isOutgoing ? `—[${rel.rel_type}]→` : `←[${rel.rel_type}]—`}
                      </span>
                      <button
                        type="button"
                        className="pill-link"
                        data-testid={`rel-jump-${otherId}`}
                        onClick={() => {
                          if (otherKind === "instance") setSelectedId(otherId);
                          else if (otherKind === "definition") onJumpToDefinition(otherId);
                        }}
                      >
                        {otherLabel}
                      </button>
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        await api.deleteRelationship(worldId, rel.relationship_id);
                        await onRefresh();
                      }}
                    >
                      ×
                    </button>
                  </div>
                );
              })}

              <form
                style={{ display: "flex", gap: 6, marginTop: 6, flexWrap: "wrap" }}
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!relTargetId.trim() || !relType.trim()) return;
                  try {
                    setErrorMsg(null);
                    await api.createRelationship(worldId, {
                      rel_type: relType.trim(),
                      source_kind: "instance",
                      source_id: selectedInstance.instance_id,
                      target_kind: relTargetKind,
                      target_id: relTargetId.trim(),
                    });
                    setRelTargetId("");
                    await onRefresh();
                  } catch (err) {
                    setErrorMsg(err instanceof Error ? err.message : String(err));
                  }
                }}
              >
                <input
                  data-testid="new-rel-type-input"
                  value={relType}
                  onChange={(e) => setRelType(e.target.value)}
                  placeholder="rel_type (e.g. grows_near)"
                  style={{ width: 140 }}
                />
                <select
                  value={relTargetKind}
                  onChange={(e) => setRelTargetKind(e.target.value as "instance" | "definition")}
                >
                  <option value="instance">Instance</option>
                  <option value="definition">Definition</option>
                </select>
                <select
                  data-testid="new-rel-target-select"
                  value={relTargetId}
                  onChange={(e) => setRelTargetId(e.target.value)}
                  style={{ flex: 1 }}
                >
                  <option value="">Select target...</option>
                  {relTargetKind === "instance"
                    ? instances
                        .filter((i) => i.instance_id !== selectedInstance.instance_id)
                        .map((i) => (
                          <option key={i.instance_id} value={i.instance_id}>
                            {i.name} ({i.instance_id})
                          </option>
                        ))
                    : [...new Set(definitions.map((d) => d.definition_id))].map((did) => {
                        const d = definitions.find((x) => x.definition_id === did)!;
                        return (
                          <option key={did} value={did}>
                            {d.name} ({did})
                          </option>
                        );
                      })}
                </select>
                <button type="submit" data-testid="add-rel-btn">
                  Link
                </button>
              </form>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
