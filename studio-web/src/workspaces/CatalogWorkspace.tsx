import React, { useEffect, useMemo, useState } from "react";
import {
  type DefinitionRecord,
  type InstanceRecord,
  type NoteRecord,
  type RegisteredArchetype,
  api,
} from "../api";
import { ArchetypePropertyForm } from "../forms/ArchetypePropertyForm";

interface CatalogWorkspaceProps {
  worldId: string;
  archetypes: RegisteredArchetype[];
  definitions: DefinitionRecord[];
  singletons: InstanceRecord[];
  notes: NoteRecord[];
  initialSelectedDefId?: string | null;
  onRefresh: () => Promise<void>;
  onJumpToNotes: (targetKind: string, targetId: string) => void;
}

export const CatalogWorkspace: React.FC<CatalogWorkspaceProps> = ({
  worldId,
  archetypes,
  definitions,
  singletons,
  notes,
  initialSelectedDefId,
  onRefresh,
  onJumpToNotes,
}) => {
  const [selectedArchKey, setSelectedArchKey] = useState<string>("");
  const [showYamlModal, setShowYamlModal] = useState(false);
  const [yamlText, setYamlText] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Definition selection & creation state
  const [showArchived, setShowArchived] = useState(true);
  const [selectedDefId, setSelectedDefId] = useState<string | null>(initialSelectedDefId ?? null);
  const [selectedDefVer, setSelectedDefVer] = useState<number | null>(null);
  const [creatingNewDef, setCreatingNewDef] = useState(false);
  const [newDefName, setNewDefName] = useState("");
  const [editDefName, setEditDefName] = useState("");

  useEffect(() => {
    if (initialSelectedDefId) {
      setSelectedDefId(initialSelectedDefId);
    }
  }, [initialSelectedDefId]);

  useEffect(() => {
    if (archetypes.length > 0 && !selectedArchKey) {
      const latest = archetypes[archetypes.length - 1];
      setSelectedArchKey(`${latest.archetype_id}@${latest.archetype_version}`);
    }
  }, [archetypes, selectedArchKey]);

  const selectedArchetype = useMemo(() => {
    return (
      archetypes.find((a) => `${a.archetype_id}@${a.archetype_version}` === selectedArchKey) ??
      archetypes[0] ??
      null
    );
  }, [archetypes, selectedArchKey]);

  // Group definitions by definition_id
  const groupedDefs = useMemo(() => {
    const map = new Map<string, DefinitionRecord[]>();
    for (const d of definitions) {
      if (!showArchived && d.is_archived) continue;
      const list = map.get(d.definition_id) ?? [];
      list.push(d);
      map.set(d.definition_id, list);
    }
    for (const list of map.values()) {
      list.sort((a, b) => b.definition_version - a.definition_version);
    }
    return map;
  }, [definitions, showArchived]);

  const activeDefVersions = selectedDefId ? groupedDefs.get(selectedDefId) ?? [] : [];
  const inspectedDef = useMemo(() => {
    if (activeDefVersions.length === 0) return null;
    if (selectedDefVer !== null) {
      const found = activeDefVersions.find((v) => v.definition_version === selectedDefVer);
      if (found) return found;
    }
    return activeDefVersions[0];
  }, [activeDefVersions, selectedDefVer]);

  useEffect(() => {
    if (inspectedDef) {
      setEditDefName(inspectedDef.name);
    }
  }, [inspectedDef]);

  const inspectedDefArch = useMemo(() => {
    if (!inspectedDef) return null;
    return (
      archetypes.find(
        (a) =>
          a.archetype_id === inspectedDef.archetype_id &&
          a.archetype_version === inspectedDef.archetype_version,
      ) ?? null
    );
  }, [archetypes, inspectedDef]);

  const matchingSingleton = useMemo(() => {
    if (!selectedArchetype || selectedArchetype.spec.kind !== "singleton") return null;
    return singletons.find((s) => s.archetype_id === selectedArchetype.archetype_id) ?? null;
  }, [selectedArchetype, singletons]);

  const handleRegisterYaml = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!yamlText.trim()) return;
    try {
      setErrorMsg(null);
      const reg = await api.registerArchetype(worldId, yamlText);
      setYamlText("");
      setShowYamlModal(false);
      await onRefresh();
      setSelectedArchKey(`${reg.archetype_id}@${reg.archetype_version}`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const canAuthorDefs =
    selectedArchetype &&
    (selectedArchetype.spec.kind === "entity_pair" ||
      selectedArchetype.spec.kind === "standalone_definition");

  return (
    <div className="pane-grid-3" data-testid="catalog-workspace">
      {/* COLUMN 1: REGISTERED ARCHETYPES + YAML REGISTRATION */}
      <div className="pane-col">
        <div className="inline-row">
          <h3 className="section-title">Registered Archetypes ({archetypes.length})</h3>
          <button
            className="primary"
            data-testid="catalog-open-yaml-btn"
            onClick={() => setShowYamlModal((v) => !v)}
          >
            + Register YAML
          </button>
        </div>

        {errorMsg && <div className="error-banner">{errorMsg}</div>}

        {(showYamlModal || archetypes.length === 0) && (
          <form className="section-card" onSubmit={handleRegisterYaml}>
            <span className="section-title">Register Archetype into SQLite</span>
            <textarea
              data-testid="catalog-yaml-textarea"
              rows={9}
              className="mono"
              placeholder="Paste declarative YAML/JSON Archetype specification..."
              value={yamlText}
              onChange={(e) => setYamlText(e.target.value)}
            />
            <button type="submit" className="primary" data-testid="catalog-yaml-submit">
              Ingest Immutable Version
            </button>
          </form>
        )}

        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {archetypes.map((a) => {
            const key = `${a.archetype_id}@${a.archetype_version}`;
            return (
              <button
                key={key}
                data-testid={`arch-item-${a.archetype_id}-v${a.archetype_version}`}
                className={`list-item-btn ${selectedArchKey === key ? "active" : ""}`}
                onClick={() => {
                  setSelectedArchKey(key);
                  setCreatingNewDef(false);
                }}
              >
                <div className="inline-row" style={{ width: "100%" }}>
                  <strong>{a.spec.display_name}</strong>
                  <span className="badge badge-derived">v{a.archetype_version}</span>
                </div>
                <div className="inline-row" style={{ width: "100%" }}>
                  <span className="muted mono" style={{ fontSize: 11 }}>
                    {a.archetype_id}
                  </span>
                  <span className="muted mono" style={{ fontSize: 10 }}>
                    {a.spec.kind}
                    {(a.spec.roles ?? []).length > 0 ? ` • ${(a.spec.roles ?? []).join(", ")}` : ""}
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* COLUMN 2: READ-ONLY ARCHETYPE SCHEMA INSPECTOR (+ SINGLETON FUNDAMENTALS EDITOR) */}
      <div className="pane-col" data-testid="archetype-schema-inspector">
        <h3 className="section-title">Read-Only Archetype Schema Inspector</h3>
        {!selectedArchetype ? (
          <p className="muted">Register a YAML Archetype to inspect its immutable SQLite schema.</p>
        ) : (
          <div className="section-card">
            <div className="inline-row">
              <strong style={{ fontSize: 15 }}>{selectedArchetype.spec.display_name}</strong>
              <span className="badge badge-authored">
                {selectedArchetype.archetype_id}@v{selectedArchetype.archetype_version}
              </span>
            </div>
            {selectedArchetype.spec.description && (
              <p className="muted" style={{ margin: 0 }}>
                {selectedArchetype.spec.description}
              </p>
            )}
            <div className="muted mono" style={{ fontSize: 11 }}>
              Kind: {selectedArchetype.spec.kind} • SHA-256:{" "}
              {selectedArchetype.spec_sha256.slice(0, 16)}…
            </div>
            <div
              className="inline-row"
              style={{ justifyContent: "flex-start", gap: 6, flexWrap: "wrap" }}
              data-testid="archetype-roles-row"
            >
              <span className="muted mono" style={{ fontSize: 11 }}>
                Roles:
              </span>
              {(selectedArchetype.spec.roles ?? []).length > 0 ? (
                (selectedArchetype.spec.roles ?? []).map((role) => (
                  <span key={role} className="badge badge-derived mono">
                    {role}
                  </span>
                ))
              ) : (
                <span className="muted mono" style={{ fontSize: 11 }}>
                  none
                </span>
              )}
            </div>
            {selectedArchetype.spec.geometry.allowed_geometry_types.length > 0 && (
              <div className="muted mono" style={{ fontSize: 11 }}>
                Geometry: {selectedArchetype.spec.geometry.allowed_geometry_types.join(", ")}{" "}
                ({selectedArchetype.spec.geometry.geometry_required ? "required" : "optional"})
              </div>
            )}

            {selectedArchetype.spec.definition_fields.length > 0 && (
              <div style={{ marginTop: 8 }}>
                <div className="section-title" style={{ marginBottom: 4 }}>
                  Definition Schema Fields
                </div>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Field</th>
                      <th>Type</th>
                      <th>Semantic</th>
                      <th>SI / Display</th>
                      <th>Bounds</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedArchetype.spec.definition_fields.map((f) => (
                      <tr key={f.name}>
                        <td className="mono">
                          {f.name} {f.required ? "*" : ""}
                        </td>
                        <td>{f.field_type}</td>
                        <td className="mono">
                          {f.semantics ? (
                            <span className="badge badge-derived mono">{f.semantics}</span>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="mono">
                          {f.si_unit ?? "—"}
                          {f.display_unit ? ` (${f.display_unit})` : ""}
                        </td>
                        <td className="mono">
                          {f.min_value !== null || f.max_value !== null
                            ? `[${f.min_value ?? "-∞"}, ${f.max_value ?? "+∞"}]`
                            : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {selectedArchetype.spec.instance_fields.length > 0 && (
              <div style={{ marginTop: 8 }}>
                <div className="section-title" style={{ marginBottom: 4 }}>
                  Instance Schema Fields
                </div>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Field</th>
                      <th>Type</th>
                      <th>Semantic</th>
                      <th>SI / Display</th>
                      <th>Authority</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedArchetype.spec.instance_fields.map((f) => (
                      <tr key={f.name}>
                        <td className="mono">
                          {f.name} {f.required ? "*" : ""}
                        </td>
                        <td>{f.field_type}</td>
                        <td className="mono">
                          {f.semantics ? (
                            <span className="badge badge-derived mono">{f.semantics}</span>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="mono">
                          {f.si_unit ?? "—"}
                          {f.display_unit ? ` (${f.display_unit})` : ""}
                        </td>
                        <td className="mono">
                          {f.derived_by_rule ? `derived (${f.derived_by_rule})` : "authored"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {selectedArchetype.spec.kind === "singleton" && (
              <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--border)" }}>
                <div className="section-title" style={{ marginBottom: 8 }}>
                  World Singleton Fundamentals ({selectedArchetype.spec.display_name})
                </div>
                <ArchetypePropertyForm
                  fields={selectedArchetype.spec.instance_fields}
                  initialProperties={matchingSingleton?.properties}
                  allowProgressiveUnknown={true}
                  submitLabel="Save Singleton Fundamentals"
                  testIdPrefix="singleton-prop"
                  onSubmit={async (props) => {
                    await api.upsertSingleton(worldId, selectedArchetype.archetype_id, {
                      archetype_version: selectedArchetype.archetype_version,
                      properties: props,
                    });
                    await onRefresh();
                  }}
                  onPinProperty={
                    matchingSingleton
                      ? async (fieldName, val, unit) => {
                          await api.pinInstanceProperty(
                            worldId,
                            matchingSingleton.instance_id,
                            fieldName,
                            val,
                            unit,
                          );
                          await onRefresh();
                        }
                      : undefined
                  }
                  onUnpinProperty={
                    matchingSingleton
                      ? async (fieldName) => {
                          await api.unpinInstanceProperty(
                            worldId,
                            matchingSingleton.instance_id,
                            fieldName,
                          );
                          await onRefresh();
                        }
                      : undefined
                  }
                />
              </div>
            )}
          </div>
        )}
      </div>

      {/* COLUMN 3: REUSABLE VERSIONED DEFINITIONS CRUD */}
      <div className="pane-col">
        <div className="inline-row">
          <h3 className="section-title">Catalog Definitions ({groupedDefs.size})</h3>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <label className="muted" style={{ fontSize: 11, display: "flex", alignItems: "center", gap: 4 }}>
              <input
                type="checkbox"
                checked={showArchived}
                onChange={(e) => setShowArchived(e.target.checked)}
              />
              Archived
            </label>
            {canAuthorDefs && (
              <button
                className="primary"
                data-testid="catalog-new-def-btn"
                onClick={() => {
                  setCreatingNewDef(true);
                  setNewDefName("");
                }}
              >
                + New {selectedArchetype.spec.display_name}
              </button>
            )}
          </div>
        </div>

        {creatingNewDef && canAuthorDefs && selectedArchetype && (
          <div className="section-card" data-testid="create-definition-card">
            <div className="inline-row">
              <strong>
                Create {selectedArchetype.spec.display_name} (v1 on Archetype v
                {selectedArchetype.archetype_version})
              </strong>
              <button onClick={() => setCreatingNewDef(false)}>Cancel</button>
            </div>
            <ArchetypePropertyForm
              fields={selectedArchetype.spec.definition_fields}
              submitLabel="Create Definition v1"
              testIdPrefix="new-def"
              extraHeaderFields={
                <div className="field-row">
                  <label>Definition Name *</label>
                  <input
                    data-testid="new-def-name-input"
                    value={newDefName}
                    onChange={(e) => setNewDefName(e.target.value)}
                    placeholder="Enter catalog definition name..."
                    required
                  />
                </div>
              }
              onSubmit={async (props) => {
                if (!newDefName.trim()) throw new Error("Definition name is required.");
                const created = await api.createDefinition(worldId, {
                  archetype_id: selectedArchetype.archetype_id,
                  archetype_version: selectedArchetype.archetype_version,
                  name: newDefName.trim(),
                  properties: props,
                });
                setCreatingNewDef(false);
                await onRefresh();
                setSelectedDefId(created.definition_id);
                setSelectedDefVer(created.definition_version);
              }}
            />
          </div>
        )}

        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {[...groupedDefs.entries()].map(([defId, vers]) => {
            const latest = vers[0];
            return (
              <button
                key={defId}
                data-testid={`def-list-item-${latest.slug}`}
                className={`list-item-btn ${selectedDefId === defId ? "active" : ""}`}
                onClick={() => {
                  setSelectedDefId(defId);
                  setSelectedDefVer(latest.definition_version);
                  setCreatingNewDef(false);
                }}
              >
                <div className="inline-row" style={{ width: "100%" }}>
                  <strong>{latest.name}</strong>
                  <span className="badge badge-authored">
                    v{latest.definition_version} ({vers.length} ver)
                  </span>
                </div>
                <div className="inline-row" style={{ width: "100%" }}>
                  <span className="muted mono" style={{ fontSize: 11 }}>
                    {latest.archetype_id}@v{latest.archetype_version}
                  </span>
                  {latest.is_archived && <span className="badge badge-unknown">Archived</span>}
                </div>
              </button>
            );
          })}
        </div>

        {inspectedDef && inspectedDefArch && (
          <div className="section-card" data-testid="definition-version-editor">
            <div className="inline-row">
              <strong>{inspectedDef.name}</strong>
              <select
                data-testid="def-version-selector"
                value={inspectedDef.definition_version}
                onChange={(e) => setSelectedDefVer(Number(e.target.value))}
              >
                {activeDefVersions.map((v) => (
                  <option key={v.definition_version} value={v.definition_version}>
                    v{v.definition_version} {v.is_archived ? "(Archived)" : ""} —{" "}
                    {v.bound_instance_count} inst
                  </option>
                ))}
              </select>
            </div>

            <div className="inline-row">
              <span className="muted mono" style={{ fontSize: 11 }}>
                Bound Instances: {inspectedDef.bound_instance_count}
              </span>
              <div style={{ display: "flex", gap: 6 }}>
                <button
                  onClick={async () => {
                    await api.setDefinitionArchival(
                      worldId,
                      inspectedDef.definition_id,
                      inspectedDef.definition_version,
                      !inspectedDef.is_archived,
                    );
                    await onRefresh();
                  }}
                >
                  {inspectedDef.is_archived ? "Unarchive Version" : "Archive Version"}
                </button>
                <button
                  onClick={() => onJumpToNotes("definition", inspectedDef.definition_id)}
                >
                  Notes (
                  {
                    notes.filter((n) =>
                      n.attachments.some(
                        (a) =>
                          a.target_kind === "definition" &&
                          a.target_id === inspectedDef.definition_id,
                      ),
                    ).length
                  }
                  )
                </button>
              </div>
            </div>

            <ArchetypePropertyForm
              fields={inspectedDefArch.spec.definition_fields}
              initialProperties={inspectedDef.properties}
              submitLabel={`Save as New Immutable Version (v${activeDefVersions[0].definition_version + 1})`}
              testIdPrefix="edit-def"
              extraHeaderFields={
                <div className="field-row">
                  <label>Name</label>
                  <input
                    value={editDefName}
                    onChange={(e) => setEditDefName(e.target.value)}
                    required
                  />
                </div>
              }
              onSubmit={async (props) => {
                const nextVer = await api.createDefinitionVersion(
                  worldId,
                  inspectedDef.definition_id,
                  {
                    name: editDefName.trim(),
                    properties: props,
                  },
                );
                await onRefresh();
                setSelectedDefVer(nextVer.definition_version);
              }}
            />
          </div>
        )}
      </div>
    </div>
  );
};
