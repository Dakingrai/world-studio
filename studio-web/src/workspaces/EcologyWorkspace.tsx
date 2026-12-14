import React, { useEffect, useMemo, useState } from "react";
import {
  type AssistantStatus,
  type ClarificationAnswer,
  type ConsistencyWarning,
  type DefinitionRecord,
  type EcologyProposal,
  type InstanceRecord,
  type NoteRecord,
  type PlanarGeometry,
  type RegisteredArchetype,
  type RelationshipRecord,
  type WorldRecord,
  api,
} from "../api";
import {
  type LayerRenderState,
  type MapPreviewOverlay,
  PlanarMapCanvas,
} from "../map/PlanarMapCanvas";
import { CatalogWorkspace } from "./CatalogWorkspace";
import { EntitiesWorkspace } from "./EntitiesWorkspace";

type EcologyMode = "description" | "contents" | "technical";
type TechnicalSubTab = "catalog" | "entities";

interface EcologyWorkspaceProps {
  world: WorldRecord;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
  archetypes: RegisteredArchetype[];
  definitions: DefinitionRecord[];
  singletons: InstanceRecord[];
  instances: InstanceRecord[];
  relationships: RelationshipRecord[];
  notes: NoteRecord[];
  warnings: ConsistencyWarning[];
  initialSelectedDefId?: string | null;
  onRefresh: () => Promise<void>;
  onEnterWorld3D: () => void;
  onJumpToMap: (xM: number, yM: number) => void;
  onJumpToNotes: (targetKind: string, targetId: string) => void;
}

const ECOLOGY_DESC_TAG = "domain:ecology";
const WORLD_DESC_TAG = "world-description";

function classifyEcologyGroup(
  inst: InstanceRecord,
  defn: DefinitionRecord | undefined,
): "pasture" | "livestock" | "plant" | "shelter" | null {
  const text = [inst.archetype_id, defn?.name, inst.name]
    .filter((v): v is string => Boolean(v))
    .join(" ")
    .toLowerCase();
  if (/\b(pasture|paddock|meadow|pen|enclosure|corral|grazing)\b/.test(text)) return "pasture";
  if (/\b(cow|cattle|calf|goat|horse|livestock|sheep|herd)\b/.test(text)) return "livestock";
  if (/\b(shed|shelter|barn|stable|lean_to)\b/.test(text)) return "shelter";
  if (/\b(plant|tree|crop|willow|orchard|shrub|flora|wheat|rice|field|species)\b/.test(text)) {
    return "plant";
  }
  return null;
}

function summarizePlainProperties(inst: InstanceRecord): string {
  const parts: string[] = [];
  for (const [k, pv] of Object.entries(inst.properties)) {
    if (pv.epistemic_state === "unknown" || pv.value === null || pv.value === undefined) continue;
    if (typeof pv.value === "string" || typeof pv.value === "number" || typeof pv.value === "boolean") {
      const label = k.replace(/_/g, " ");
      const inferred = pv.constraint_note?.startsWith("AI-inferred:") ? " (inferred)" : "";
      parts.push(`${label}: ${String(pv.value)}${inferred}`);
    }
    if (parts.length >= 3) break;
  }
  return parts.join(" · ");
}

export const EcologyWorkspace: React.FC<EcologyWorkspaceProps> = ({
  world,
  activeChunks,
  layers,
  archetypes,
  definitions,
  singletons,
  instances,
  relationships,
  notes,
  warnings,
  initialSelectedDefId,
  onRefresh,
  onEnterWorld3D,
  onJumpToMap,
  onJumpToNotes,
}) => {
  const [mode, setMode] = useState<EcologyMode>("description");
  const [techTab, setTechTab] = useState<TechnicalSubTab>("catalog");

  // Persistent Ecology description note (reuses existing Notes system)
  const ecologyDescNote = useMemo(
    () =>
      notes.find(
        (n) => n.tags.includes(ECOLOGY_DESC_TAG) && n.tags.includes(WORLD_DESC_TAG),
      ) ?? null,
    [notes],
  );

  const ecologyAssumptionNotes = useMemo(
    () =>
      notes.filter(
        (n) => n.tags.includes(ECOLOGY_DESC_TAG) && n.tags.includes("ai-assumptions"),
      ),
    [notes],
  );

  const [descriptionText, setDescriptionText] = useState("");
  const [dirtyDescription, setDirtyDescription] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

  // Assistant state
  const [assistantStatus, setAssistantStatus] = useState<AssistantStatus | null>(null);
  const [selectedModel, setSelectedModel] = useState<string>("");
  const [interpretBusy, setInterpretBusy] = useState(false);
  const [applyBusy, setApplyBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [appliedBanner, setAppliedBanner] = useState<string | null>(null);

  // Proposal + clarification + refinement state
  const [proposal, setProposal] = useState<EcologyProposal | null>(null);
  const [answersById, setAnswersById] = useState<Record<string, string>>({});
  const [refinementText, setRefinementText] = useState("");

  // Optional spatial focus pin on map
  const [showSpatialPicker, setShowSpatialPicker] = useState(false);
  const [selectedPoint, setSelectedPoint] = useState<[number, number] | null>(null);

  // Sync draft description when switching worlds or loading the persisted note
  useEffect(() => {
    setDescriptionText(ecologyDescNote?.body_md ?? "");
    setDirtyDescription(false);
    setProposal(null);
    setAnswersById({});
    setRefinementText("");
    setAppliedBanner(null);
    setErrorMsg(null);
  }, [world.world_id, ecologyDescNote?.note_id]);

  // Load assistant connectivity status
  useEffect(() => {
    let active = true;
    void api
      .getAssistantStatus()
      .then((st) => {
        if (active) {
          setAssistantStatus(st);
          setSelectedModel((prev) => prev || st.model || st.available_models?.[0] || "");
        }
      })
      .catch(() => {
        if (active) setAssistantStatus(null);
      });
    return () => {
      active = false;
    };
  }, []);

  const defById = useMemo(() => {
    const map = new Map<string, DefinitionRecord>();
    for (const d of definitions) {
      const cur = map.get(d.definition_id);
      if (!cur || d.definition_version > cur.definition_version) {
        map.set(d.definition_id, d);
      }
    }
    return map;
  }, [definitions]);

  const ecologyContents = useMemo(() => {
    const groups = {
      pasture: [] as InstanceRecord[],
      livestock: [] as InstanceRecord[],
      shelter: [] as InstanceRecord[],
      plant: [] as InstanceRecord[],
    };
    for (const inst of instances) {
      const defn = inst.definition_id ? defById.get(inst.definition_id) : undefined;
      const g = classifyEcologyGroup(inst, defn);
      if (g) groups[g].push(inst);
    }
    return groups;
  }, [instances, defById]);

  const previewOverlays = useMemo<MapPreviewOverlay[]>(() => {
    if (!proposal) return [];
    const list: MapPreviewOverlay[] = [];
    for (const ch of proposal.changes) {
      if (ch.spatial_preview) {
        list.push({
          label: ch.preview_label ?? ch.summary,
          geometry: ch.spatial_preview,
          kind: ch.preview_kind,
        });
      }
    }
    return list;
  }, [proposal]);

  const previewFocusTarget = useMemo(() => {
    if (previewOverlays.length === 0) return null;
    const g = previewOverlays[0].geometry;
    if (g.min_x != null && g.max_x != null && g.min_y != null && g.max_y != null) {
      return { x: (g.min_x + g.max_x) / 2, y: (g.min_y + g.max_y) / 2, seq: 1 };
    }
    if (g.geometry_type === "Point" && Array.isArray(g.coordinates)) {
      const [x, y] = g.coordinates as [number, number];
      return { x, y, seq: 1 };
    }
    return null;
  }, [previewOverlays]);

  const handleSaveDescription = async () => {
    if (!descriptionText.trim()) return;
    setSaveBusy(true);
    setErrorMsg(null);
    setSavedNotice(null);
    try {
      await api.upsertNote(world.world_id, {
        note_id: ecologyDescNote?.note_id,
        title: "Ecology Description",
        body_md: descriptionText,
        tags: [ECOLOGY_DESC_TAG, WORLD_DESC_TAG],
        attachments: [{ target_kind: "world", target_id: world.world_id }],
      });
      await onRefresh();
      setDirtyDescription(false);
      setSavedNotice("Description saved.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setSaveBusy(false);
    }
  };

  const runInterpretation = async (opts?: {
    withAnswers?: boolean;
    refinement?: string;
  }) => {
    if (!descriptionText.trim()) return;
    setInterpretBusy(true);
    setErrorMsg(null);
    setAppliedBanner(null);
    try {
      const clarification_answers: ClarificationAnswer[] =
        opts?.withAnswers && proposal
          ? proposal.questions.map((q) => ({
              question_id: q.id,
              question: q.question,
              answer: (answersById[q.id] ?? "").trim() || `Delegate to assistant (${q.suggested_default || "reasonable default"})`,
            }))
          : [];

      const spatial_context: { geometry: PlanarGeometry; label?: string } | null = selectedPoint
        ? {
            geometry: { geometry_type: "Point", coordinates: selectedPoint },
            label: `Selected point (${selectedPoint[0].toFixed(0)}m, ${selectedPoint[1].toFixed(0)}m)`,
          }
        : null;

      const nextProposal = await api.interpretEcology(world.world_id, {
        description: descriptionText,
        model: selectedModel || null,
        spatial_context,
        clarification_answers,
        refinement_instruction: opts?.refinement?.trim() || null,
        previous_proposal_summary: opts?.refinement && proposal ? proposal.summary : null,
      });
      setProposal(nextProposal);
      setAnswersById({});
      if (opts?.refinement) {
        setRefinementText("");
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setInterpretBusy(false);
    }
  };

  const handleApplyProposal = async () => {
    if (!proposal || proposal.changes.length === 0) return;
    setApplyBusy(true);
    setErrorMsg(null);
    try {
      await api.applyEcologyProposal(world.world_id, {
        description: descriptionText,
        description_note_id: ecologyDescNote?.note_id ?? null,
        label: proposal.summary.slice(0, 60) || "Ecology update",
        summary: proposal.summary,
        assumptions: proposal.assumptions,
        changes: proposal.changes,
      });
      await onRefresh();
      setDirtyDescription(false);
      setProposal(null);
      setAnswersById({});
      setRefinementText("");
      setAppliedBanner(
        "Applied changes to the world. Use Undo in the top bar to revert this entire update in one click.",
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setApplyBusy(false);
    }
  };

  const totalEcologyEntities =
    ecologyContents.pasture.length +
    ecologyContents.livestock.length +
    ecologyContents.shelter.length +
    ecologyContents.plant.length;

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      {/* CALM ECOLOGY HEADER + PROGRESSIVE DISCLOSURE SWITCHER */}
      <div className="ecology-header-bar" data-testid="ecology-header">
        <div>
          <h1 className="studio-page-title" style={{ margin: 0, fontSize: 22 }}>
            Ecology
          </h1>
          <p className="muted" style={{ margin: "2px 0 0", fontSize: 13 }}>
            Describe pastures, animals, plants, and habitats in {world.name} in natural language.
          </p>
        </div>

        <div className="ecology-mode-tabs" role="tablist" aria-label="Ecology detail level">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "description"}
            data-testid="ecology-tab-description"
            className={`ecology-mode-btn ${mode === "description" ? "active" : ""}`}
            onClick={() => setMode("description")}
          >
            Description
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "contents"}
            data-testid="ecology-tab-contents"
            className={`ecology-mode-btn ${mode === "contents" ? "active" : ""}`}
            onClick={() => setMode("contents")}
          >
            World Contents ({totalEcologyEntities})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "technical"}
            data-testid="ecology-tab-technical"
            className={`ecology-mode-btn ${mode === "technical" ? "active" : ""}`}
            onClick={() => setMode("technical")}
          >
            Technical Details
          </button>
        </div>
      </div>

      {/* LEVEL 1 + LEVEL 2: NATURAL-LANGUAGE AUTHORING & PROPOSAL REVIEW */}
      {mode === "description" && (
        <div className="ecology-doc-scroll" data-testid="ecology-description-view">
          <div className="ecology-doc-container">
            {errorMsg && <div className="error-banner">{errorMsg}</div>}

            {appliedBanner && (
              <div className="ecology-success-banner" data-testid="ecology-applied-banner">
                <span>{appliedBanner}</span>
                <button
                  type="button"
                  className="studio-enter-world-btn"
                  onClick={onEnterWorld3D}
                >
                  Experience in 3D →
                </button>
              </div>
            )}

            {/* PERSISTENT ECOLOGY CHAPTER */}
            <section className="ecology-paper-card">
              <div className="inline-row" style={{ marginBottom: 10 }}>
                <div>
                  <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>
                    {world.name} — Ecology Chapter
                  </h2>
                  <span className="muted" style={{ fontSize: 12 }}>
                    Persisted in your world&apos;s notes. Write freely about atmosphere, animals,
                    pastures, trees, and habitats.
                  </span>
                </div>
                <div className="inline-row" style={{ gap: 8 }}>
                  {dirtyDescription && (
                    <span className="badge badge-pinned">Unsaved edits</span>
                  )}
                  {savedNotice && !dirtyDescription && (
                    <span className="muted" style={{ fontSize: 12 }}>
                      {savedNotice}
                    </span>
                  )}
                </div>
              </div>

              <textarea
                data-testid="ecology-description-textarea"
                className="ecology-prose-editor"
                rows={8}
                value={descriptionText}
                onChange={(e) => {
                  setDescriptionText(e.target.value);
                  setDirtyDescription(true);
                  setSavedNotice(null);
                }}
                placeholder="Describe the pastures, livestock, trees, crops, shelters, and ecological atmosphere of your world..."
              />

              {/* OPTIONAL SPATIAL CONTEXT PICKER */}
              <div className="inline-row" style={{ marginTop: 12, flexWrap: "wrap", gap: 10 }}>
                <div className="inline-row" style={{ gap: 8 }}>
                  <button
                    type="button"
                    className="studio-btn"
                    data-testid="ecology-save-description-btn"
                    disabled={saveBusy || !descriptionText.trim()}
                    onClick={() => void handleSaveDescription()}
                  >
                    {saveBusy ? "Saving..." : "Save Description"}
                  </button>
                  <button
                    type="button"
                    className="studio-btn"
                    onClick={() => setShowSpatialPicker((v) => !v)}
                  >
                    {showSpatialPicker ? "Hide Map Pin" : "Pick Map Location (Optional)"}
                  </button>
                  {selectedPoint && (
                    <span className="badge badge-authored">
                      Pin: ({selectedPoint[0].toFixed(0)}m, {selectedPoint[1].toFixed(0)}m){" "}
                      <button
                        type="button"
                        style={{
                          border: "none",
                          background: "transparent",
                          padding: "0 0 0 4px",
                          cursor: "pointer",
                          color: "inherit",
                        }}
                        onClick={() => setSelectedPoint(null)}
                      >
                        ×
                      </button>
                    </span>
                  )}
                </div>

                <div className="inline-row" style={{ gap: 8 }}>
                  {assistantStatus && !assistantStatus.configured && (
                    <span className="muted" style={{ fontSize: 12 }}>
                      AI not configured (manual editing still works)
                    </span>
                  )}
                  {assistantStatus?.configured &&
                    (assistantStatus.available_models?.length ?? 0) > 0 && (
                      <select
                        aria-label="AI Model"
                        data-testid="ecology-model-select"
                        className="studio-world-select"
                        value={selectedModel}
                        disabled={interpretBusy}
                        onChange={(e) => setSelectedModel(e.target.value)}
                      >
                        {(assistantStatus.available_models ?? []).map((m) => (
                          <option key={m} value={m}>
                            {m}
                          </option>
                        ))}
                      </select>
                    )}
                  <button
                    type="button"
                    className="studio-btn primary"
                    data-testid="ecology-interpret-btn"
                    disabled={
                      interpretBusy ||
                      !descriptionText.trim() ||
                      (assistantStatus !== null && !assistantStatus.configured)
                    }
                    onClick={() => void runInterpretation()}
                  >
                    {interpretBusy ? "Interpreting..." : "Interpret Description"}
                  </button>
                </div>
              </div>

              {showSpatialPicker && (
                <div style={{ marginTop: 14 }}>
                  <div className="muted" style={{ fontSize: 12, marginBottom: 6 }}>
                    Click any location on the map to give the assistant spatial context for your
                    description.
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
                      inspectedPoint={selectedPoint}
                      onInspectPoint={(xM, yM) => setSelectedPoint([xM, yM])}
                      onActivateChunks={async () => {}}
                      onCommitBrushPatch={async () => {}}
                      onAddDraftVertex={() => {}}
                    />
                  </div>
                </div>
              )}
            </section>

            {/* LEVEL 2: PROPOSAL REVIEW, CLARIFICATIONS & SPATIAL PREVIEW */}
            {proposal && (
              <section className="ecology-proposal-card" data-testid="ecology-proposal-panel">
                <div className="inline-row" style={{ marginBottom: 8 }}>
                  <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>
                    Proposed Changes to {world.name}
                  </h2>
                  <button
                    type="button"
                    className="studio-btn"
                    onClick={() => setProposal(null)}
                  >
                    Dismiss
                  </button>
                </div>

                <p style={{ margin: "0 0 14px", fontSize: 14, lineHeight: 1.55 }}>
                  {proposal.summary}
                </p>

                {proposal.validation_issues.length > 0 && (
                  <div className="error-banner" style={{ marginBottom: 14 }}>
                    <strong>Validation issues found (refine before applying):</strong>
                    <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                      {proposal.validation_issues.map((iss, i) => (
                        <li key={i}>{iss.message}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* CLARIFICATION QUESTIONS */}
                {proposal.questions.length > 0 && (
                  <div className="ecology-subcard" data-testid="ecology-clarification-box">
                    <h3 className="ecology-subcard-title">Unresolved Questions</h3>
                    <p className="muted" style={{ margin: "0 0 10px", fontSize: 12 }}>
                      Answer in natural language, or leave blank to let the assistant use its
                      suggested default.
                    </p>
                    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                      {proposal.questions.map((q) => (
                        <div key={q.id} className="field-row">
                          <label style={{ fontWeight: 500, fontSize: 13 }}>{q.question}</label>
                          {q.why_it_matters && (
                            <span className="muted" style={{ fontSize: 12 }}>
                              {q.why_it_matters}
                            </span>
                          )}
                          <input
                            type="text"
                            data-testid={`clarification-input-${q.id}`}
                            placeholder={
                              q.suggested_default
                                ? `Default: ${q.suggested_default}`
                                : "Type your preference..."
                            }
                            value={answersById[q.id] ?? ""}
                            onChange={(e) =>
                              setAnswersById((prev) => ({ ...prev, [q.id]: e.target.value }))
                            }
                          />
                        </div>
                      ))}
                    </div>
                    <div style={{ marginTop: 10 }}>
                      <button
                        type="button"
                        className="studio-btn"
                        data-testid="ecology-submit-answers-btn"
                        disabled={interpretBusy}
                        onClick={() => void runInterpretation({ withAnswers: true })}
                      >
                        {interpretBusy ? "Updating proposal..." : "Update Proposal with Answers"}
                      </button>
                    </div>
                  </div>
                )}

                {/* PROPOSED CHANGES LIST */}
                {proposal.changes.length > 0 && (
                  <div className="ecology-subcard">
                    <h3 className="ecology-subcard-title">
                      Proposed World Updates ({proposal.changes.length})
                    </h3>
                    <ul className="ecology-change-list">
                      {proposal.changes.map((ch, idx) => (
                        <li key={idx}>
                          <span>{ch.summary}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* SIMPLE SPATIAL PREVIEW REUSING PLANARMAPCANVAS */}
                {previewOverlays.length > 0 && (
                  <div className="ecology-subcard" data-testid="ecology-spatial-preview">
                    <h3 className="ecology-subcard-title">
                      Spatial Preview ({previewOverlays.length} placement
                      {previewOverlays.length === 1 ? "" : "s"})
                    </h3>
                    <div className="ecology-map-frame">
                      <PlanarMapCanvas
                        chunkSizeM={world.chunk_size_m}
                        activeChunks={activeChunks}
                        layers={layers}
                        activeLayerId={null}
                        instances={instances}
                        warnings={warnings}
                        previewOverlays={previewOverlays}
                        tool="pan_inspect"
                        brushRadiusM={16}
                        brushValue={0}
                        vectorGeometryMode="Point"
                        draftVertices={[]}
                        inspectedPoint={null}
                        focusTarget={previewFocusTarget}
                        onInspectPoint={() => {}}
                        onActivateChunks={async () => {}}
                        onCommitBrushPatch={async () => {}}
                        onAddDraftVertex={() => {}}
                      />
                    </div>
                  </div>
                )}

                {/* ASSUMPTIONS */}
                {proposal.assumptions.length > 0 && (
                  <div className="ecology-subcard">
                    <h3 className="ecology-subcard-title">Assumptions (AI-Inferred Details)</h3>
                    <ul className="ecology-change-list">
                      {proposal.assumptions.map((a, idx) => (
                        <li key={idx}>{a}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* LIMITATIONS */}
                {proposal.limitations.length > 0 && (
                  <div className="ecology-subcard">
                    <h3 className="ecology-subcard-title">Current Capabilities &amp; Notes</h3>
                    <ul className="ecology-change-list">
                      {proposal.limitations.map((lim, idx) => (
                        <li key={idx} className="muted">
                          {lim}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* NATURAL-LANGUAGE REFINEMENT */}
                <div className="ecology-subcard">
                  <label style={{ fontWeight: 500, fontSize: 13, display: "block", marginBottom: 6 }}>
                    Want to adjust this proposal?
                  </label>
                  <div className="inline-row" style={{ gap: 8 }}>
                    <input
                      type="text"
                      style={{ flex: 1 }}
                      data-testid="ecology-refine-input"
                      placeholder="e.g., Use a stone wall for the goat pasture and add two more cows..."
                      value={refinementText}
                      onChange={(e) => setRefinementText(e.target.value)}
                    />
                    <button
                      type="button"
                      className="studio-btn"
                      data-testid="ecology-refine-btn"
                      disabled={interpretBusy || !refinementText.trim()}
                      onClick={() => void runInterpretation({ refinement: refinementText })}
                    >
                      {interpretBusy ? "Refining..." : "Refine"}
                    </button>
                  </div>
                </div>

                {/* STRUCTURED DETAILS DISCLOSURE */}
                <details style={{ marginBottom: 14 }}>
                  <summary className="muted" style={{ cursor: "pointer", fontSize: 12 }}>
                    Inspect underlying structured commands ({proposal.changes.length})
                  </summary>
                  <pre className="ecology-json-preview">
                    {JSON.stringify(
                      proposal.changes.map((c) => ({
                        ref: c.ref,
                        command_type: c.command_type,
                        payload: c.payload,
                      })),
                      null,
                      2,
                    )}
                  </pre>
                </details>

                {/* WHOLE-PROPOSAL APPROVAL */}
                <div className="inline-row" style={{ justifyContent: "flex-end", gap: 10 }}>
                  <button
                    type="button"
                    className="studio-btn"
                    onClick={() => setProposal(null)}
                  >
                    Reject
                  </button>
                  <button
                    type="button"
                    className="studio-btn primary"
                    data-testid="ecology-apply-proposal-btn"
                    disabled={
                      applyBusy ||
                      proposal.changes.length === 0 ||
                      proposal.validation_issues.length > 0
                    }
                    onClick={() => void handleApplyProposal()}
                  >
                    {applyBusy ? "Applying..." : "Approve & Apply Changes"}
                  </button>
                </div>
              </section>
            )}
          </div>
        </div>
      )}

      {/* LEVEL 2: HUMAN-READABLE WORLD CONTENTS SUMMARY */}
      {mode === "contents" && (
        <div className="ecology-doc-scroll" data-testid="ecology-contents-view">
          <div className="ecology-doc-container">
            <div className="ecology-contents-grid">
              {(
                [
                  ["Pastures & Grazing Areas", ecologyContents.pasture],
                  ["Livestock & Fauna", ecologyContents.livestock],
                  ["Animal Shelters", ecologyContents.shelter],
                  ["Plants, Trees & Crops", ecologyContents.plant],
                ] as const
              ).map(([heading, items]) => (
                <section key={heading} className="ecology-paper-card">
                  <h2 style={{ margin: "0 0 10px", fontSize: 16, fontWeight: 600 }}>
                    {heading} ({items.length})
                  </h2>
                  {items.length === 0 ? (
                    <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                      None established yet. Describe them in the Ecology chapter to add them.
                    </p>
                  ) : (
                    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                      {items.map((inst) => {
                        const summary = summarizePlainProperties(inst);
                        const linked = relationships.filter(
                          (r) => r.source_id === inst.instance_id || r.target_id === inst.instance_id,
                        );
                        return (
                          <div key={inst.instance_id} className="ecology-entity-row">
                            <div className="inline-row">
                              <strong style={{ fontSize: 14 }}>{inst.name}</strong>
                              {inst.geometry && (
                                <button
                                  type="button"
                                  className="pill-link"
                                  style={{ fontSize: 12 }}
                                  onClick={() => {
                                    const g = inst.geometry!;
                                    const x =
                                      g.min_x != null && g.max_x != null
                                        ? (g.min_x + g.max_x) / 2
                                        : Array.isArray(g.coordinates)
                                          ? Number(g.coordinates[0])
                                          : 0;
                                    const y =
                                      g.min_y != null && g.max_y != null
                                        ? (g.min_y + g.max_y) / 2
                                        : Array.isArray(g.coordinates)
                                          ? Number(g.coordinates[1])
                                          : 0;
                                    onJumpToMap(x, y);
                                  }}
                                >
                                  View on map →
                                </button>
                              )}
                            </div>
                            {summary && (
                              <div className="muted" style={{ fontSize: 12 }}>
                                {summary}
                              </div>
                            )}
                            {linked.length > 0 && (
                              <div className="muted" style={{ fontSize: 11 }}>
                                {linked.length} relationship{linked.length === 1 ? "" : "s"}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>
              ))}
            </div>

            {ecologyAssumptionNotes.length > 0 && (
              <section className="ecology-paper-card" style={{ marginTop: 16 }}>
                <h2 style={{ margin: "0 0 8px", fontSize: 16, fontWeight: 600 }}>
                  Recorded AI Assumptions ({ecologyAssumptionNotes.length})
                </h2>
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {ecologyAssumptionNotes.map((n) => (
                    <div key={n.note_id} className="ecology-entity-row">
                      <strong style={{ fontSize: 13 }}>{n.title}</strong>
                      <div className="muted" style={{ fontSize: 12, whiteSpace: "pre-line" }}>
                        {n.body_md}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            )}
          </div>
        </div>
      )}

      {/* LEVEL 3: TECHNICAL DETAILS (EXISTING STRUCTURED EDITORS) */}
      {mode === "technical" && (
        <div style={{ display: "flex", flexDirection: "column", flex: 1, minHeight: 0 }}>
          <div
            className="inline-row"
            style={{
              padding: "8px 20px",
              borderBottom: "1px solid var(--border)",
              background: "var(--bg-surface)",
              justifyContent: "flex-start",
              gap: 8,
            }}
          >
            <button
              type="button"
              className={`studio-btn ${techTab === "catalog" ? "primary" : ""}`}
              onClick={() => setTechTab("catalog")}
            >
              Definitions &amp; Schemas
            </button>
            <button
              type="button"
              className={`studio-btn ${techTab === "entities" ? "primary" : ""}`}
              onClick={() => setTechTab("entities")}
            >
              Instances &amp; Relationships
            </button>
          </div>
          <div style={{ flex: 1, minHeight: 0, overflow: "hidden" }}>
            {techTab === "catalog" ? (
              <CatalogWorkspace
                worldId={world.world_id}
                archetypes={archetypes}
                definitions={definitions}
                singletons={singletons}
                notes={notes}
                initialSelectedDefId={initialSelectedDefId}
                onRefresh={onRefresh}
                onJumpToNotes={onJumpToNotes}
              />
            ) : (
              <EntitiesWorkspace
                worldId={world.world_id}
                archetypes={archetypes}
                definitions={definitions}
                instances={instances}
                relationships={relationships}
                notes={notes}
                warnings={warnings}
                onRefresh={onRefresh}
                onJumpToMap={onJumpToMap}
                onJumpToDefinition={() => setTechTab("catalog")}
                onJumpToNotes={onJumpToNotes}
              />
            )}
          </div>
        </div>
      )}
    </div>
  );
};
