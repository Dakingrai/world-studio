import React, { useEffect, useMemo, useState } from "react";
import {
  type AssistantStatus,
  type ClarificationAnswer,
  type ConsistencyWarning,
  type EcologyProposal,
  type InstanceRecord,
  type NoteRecord,
  type PlanarGeometry,
  type WorldRecord,
  api,
} from "../api";
import {
  type LayerRenderState,
  type MapPreviewOverlay,
  PlanarMapCanvas,
} from "../map/PlanarMapCanvas";

interface ShapeWorldWorkspaceProps {
  world: WorldRecord;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
  instances: InstanceRecord[];
  notes: NoteRecord[];
  warnings: ConsistencyWarning[];
  initialPromptHint?: string | null;
  onRefresh: () => Promise<void>;
  onEnterWorld3D: () => void;
  onOpenSection: (section: string) => void;
}

export const ShapeWorldWorkspace: React.FC<ShapeWorldWorkspaceProps> = ({
  world,
  activeChunks,
  layers,
  instances,
  notes,
  warnings,
  initialPromptHint,
  onRefresh,
  onEnterWorld3D,
  onOpenSection,
}) => {
  const [instructionText, setInstructionText] = useState(initialPromptHint ?? "");
  const [assistantStatus, setAssistantStatus] = useState<AssistantStatus | null>(null);
  const [selectedModel, setSelectedModel] = useState<string>("");
  const [interpretBusy, setInterpretBusy] = useState(false);
  const [applyBusy, setApplyBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [appliedInfo, setAppliedInfo] = useState<{
    message: string;
    sections: string[];
  } | null>(null);

  const [proposal, setProposal] = useState<EcologyProposal | null>(null);
  const [answersById, setAnswersById] = useState<Record<string, string>>({});
  const [refinementText, setRefinementText] = useState("");

  const [showSpatialPicker, setShowSpatialPicker] = useState(false);
  const [selectedPoint, setSelectedPoint] = useState<[number, number] | null>(null);

  useEffect(() => {
    setProposal(null);
    setAnswersById({});
    setRefinementText("");
    setAppliedInfo(null);
    setErrorMsg(null);
  }, [world.world_id]);

  useEffect(() => {
    if (initialPromptHint) {
      setInstructionText(initialPromptHint);
    }
  }, [initialPromptHint]);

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

  const recentInstructions = useMemo(
    () =>
      notes
        .filter((n) => n.tags.includes("kind:author-instruction"))
        .slice(-5)
        .reverse(),
    [notes],
  );

  const newKindChanges = useMemo(
    () => (proposal?.changes ?? []).filter((c) => c.command_type === "RegisterArchetype"),
    [proposal],
  );
  const worldUpdateChanges = useMemo(
    () => (proposal?.changes ?? []).filter((c) => c.command_type !== "RegisterArchetype"),
    [proposal],
  );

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

  const runInterpretation = async (opts?: { withAnswers?: boolean; refinement?: string }) => {
    if (!instructionText.trim()) return;
    setInterpretBusy(true);
    setErrorMsg(null);
    setAppliedInfo(null);
    try {
      const clarification_answers: ClarificationAnswer[] =
        opts?.withAnswers && proposal
          ? proposal.questions.map((q) => ({
              question_id: q.id,
              question: q.question,
              answer:
                (answersById[q.id] ?? "").trim() ||
                `Delegate to assistant (${q.suggested_default || "reasonable default"})`,
            }))
          : [];

      const spatial_context: { geometry: PlanarGeometry; label?: string } | null = selectedPoint
        ? {
            geometry: { geometry_type: "Point", coordinates: selectedPoint },
            label: `Selected point (${selectedPoint[0].toFixed(0)}m, ${selectedPoint[1].toFixed(0)}m)`,
          }
        : null;

      const nextProposal = await api.interpretEcology(world.world_id, {
        domain: "world",
        description: instructionText,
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
        domain: "world",
        description: instructionText,
        label: proposal.summary.slice(0, 60) || "Shape World update",
        summary: proposal.summary,
        assumptions: proposal.assumptions,
        canonical_updates: proposal.canonical_updates ?? [],
        changes: proposal.changes,
      });
      await onRefresh();
      const updatedSections = proposal.affected_sections ?? [];
      setProposal(null);
      setAnswersById({});
      setRefinementText("");
      setInstructionText("");
      setAppliedInfo({
        message:
          "Changes applied to the world and canonical encyclopedia. Use Undo in the top bar to revert this entire update in one click.",
        sections: updatedSections,
      });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setApplyBusy(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      <div className="ecology-header-bar" data-testid="shape-world-header">
        <div>
          <h1 className="studio-page-title" style={{ margin: 0, fontSize: 22 }}>
            Shape World
          </h1>
          <p className="muted" style={{ margin: "2px 0 0", fontSize: 13 }}>
            Describe any addition, terrain expansion, pasture, orchard, bridge, building, or
            refinement for {world.name} in natural language.
          </p>
        </div>
      </div>

      <div className="ecology-doc-scroll" data-testid="shape-world-view">
        <div className="ecology-doc-container">
          {errorMsg && <div className="error-banner">{errorMsg}</div>}

          {appliedInfo && (
            <div className="ecology-success-banner" data-testid="shape-world-applied-banner">
              <span>{appliedInfo.message}</span>
              <div className="inline-row" style={{ gap: 8, flexWrap: "wrap" }}>
                {appliedInfo.sections.includes("geography") && (
                  <button
                    type="button"
                    className="studio-btn"
                    onClick={() => onOpenSection("geography")}
                  >
                    View Geography Chapter
                  </button>
                )}
                <button type="button" className="studio-enter-world-btn" onClick={onEnterWorld3D}>
                  Experience in 3D →
                </button>
              </div>
            </div>
          )}

          {/* AUTHOR INSTRUCTION COMPOSER */}
          <section className="ecology-paper-card">
            <div style={{ marginBottom: 10 }}>
              <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>
                What would you like to shape in {world.name}?
              </h2>
              <span className="muted" style={{ fontSize: 12 }}>
                Author instructions are preserved separately from canonical descriptions and never
                silently overwrite your manual notes.
              </span>
            </div>

            <textarea
              data-testid="shape-world-textarea"
              className="ecology-prose-editor"
              rows={6}
              value={instructionText}
              onChange={(e) => setInstructionText(e.target.value)}
              placeholder="e.g., Introduce a small orchard of fruit trees on the sunny slope east of the village, expand the lower meadow pasture with two more cows, or add a stone bridge crossing the river..."
            />

            <div className="inline-row" style={{ marginTop: 12, flexWrap: "wrap", gap: 10 }}>
              <div className="inline-row" style={{ gap: 8 }}>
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
                    AI not configured (manual editors remain available)
                  </span>
                )}
                {assistantStatus?.configured &&
                  (assistantStatus.available_models?.length ?? 0) > 0 && (
                    <select
                      aria-label="AI Model"
                      data-testid="shape-world-model-select"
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
                  data-testid="shape-world-interpret-btn"
                  disabled={
                    interpretBusy ||
                    !instructionText.trim() ||
                    (assistantStatus !== null && !assistantStatus.configured)
                  }
                  onClick={() => void runInterpretation()}
                >
                  {interpretBusy ? "Interpreting..." : "Interpret Changes"}
                </button>
              </div>
            </div>

            {showSpatialPicker && (
              <div style={{ marginTop: 14 }}>
                <div className="muted" style={{ fontSize: 12, marginBottom: 6 }}>
                  Click any spot on the map to anchor your instruction to that location.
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

          {/* PROPOSAL REVIEW */}
          {proposal && (
            <section className="ecology-proposal-card" data-testid="shape-world-proposal-panel">
              <div className="inline-row" style={{ marginBottom: 8 }}>
                <div className="inline-row" style={{ gap: 8, flexWrap: "wrap" }}>
                  <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>
                    Proposed Changes to {world.name}
                  </h2>
                  {(proposal.affected_sections ?? []).map((sec) => (
                    <span key={sec} className="badge badge-derived">
                      {sec}
                    </span>
                  ))}
                </div>
                <button type="button" className="studio-btn" onClick={() => setProposal(null)}>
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
                <div className="ecology-subcard">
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
                      disabled={interpretBusy}
                      onClick={() => void runInterpretation({ withAnswers: true })}
                    >
                      {interpretBusy ? "Updating proposal..." : "Update Proposal with Answers"}
                    </button>
                  </div>
                </div>
              )}

              {/* NEW KINDS (SCHEMAS) VS WORLD UPDATES */}
              {newKindChanges.length > 0 && (
                <div className="ecology-subcard">
                  <h3 className="ecology-subcard-title">
                    New World Kinds to Register ({newKindChanges.length})
                  </h3>
                  <ul className="ecology-change-list">
                    {newKindChanges.map((ch, idx) => (
                      <li key={idx}>{ch.summary}</li>
                    ))}
                  </ul>
                </div>
              )}

              {worldUpdateChanges.length > 0 && (
                <div className="ecology-subcard">
                  <h3 className="ecology-subcard-title">
                    Proposed World Updates ({worldUpdateChanges.length})
                  </h3>
                  <ul className="ecology-change-list">
                    {worldUpdateChanges.map((ch, idx) => (
                      <li key={idx}>{ch.summary}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* SPATIAL PREVIEW */}
              {previewOverlays.length > 0 && (
                <div className="ecology-subcard">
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

              {/* CANONICAL ENCYCLOPEDIA UPDATES PREVIEW */}
              {(proposal.canonical_updates?.length ?? 0) > 0 && (
                <div className="ecology-subcard">
                  <h3 className="ecology-subcard-title">Encyclopedia Description Updates</h3>
                  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    {(proposal.canonical_updates ?? []).map((cu, idx) => (
                      <div key={idx} className="ecology-entity-row">
                        <strong style={{ fontSize: 12, textTransform: "capitalize" }}>
                          {cu.section}
                        </strong>
                        <span style={{ fontSize: 13, lineHeight: 1.5 }}>{cu.summary_md}</span>
                      </div>
                    ))}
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
                  <h3 className="ecology-subcard-title">
                    Simulation vs. Descriptive-Only Notes
                  </h3>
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
                    placeholder="e.g., Make the bridge stone instead of wood, or place the orchard closer to the houses..."
                    value={refinementText}
                    onChange={(e) => setRefinementText(e.target.value)}
                  />
                  <button
                    type="button"
                    className="studio-btn"
                    disabled={interpretBusy || !refinementText.trim()}
                    onClick={() => void runInterpretation({ refinement: refinementText })}
                  >
                    {interpretBusy ? "Refining..." : "Refine"}
                  </button>
                </div>
              </div>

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

              <div className="inline-row" style={{ justifyContent: "flex-end", gap: 10 }}>
                <button type="button" className="studio-btn" onClick={() => setProposal(null)}>
                  Reject
                </button>
                <button
                  type="button"
                  className="studio-btn primary"
                  data-testid="shape-world-apply-btn"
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

          {/* RECENT AUTHOR INSTRUCTIONS */}
          {recentInstructions.length > 0 && (
            <details className="ecology-paper-card" style={{ padding: "14px 20px" }}>
              <summary style={{ cursor: "pointer", fontWeight: 600, fontSize: 14 }}>
                Recent Author Instructions ({recentInstructions.length})
              </summary>
              <div style={{ display: "flex", flexDirection: "column", gap: 8, marginTop: 10 }}>
                {recentInstructions.map((n) => (
                  <div key={n.note_id} className="ecology-entity-row">
                    <strong style={{ fontSize: 13 }}>{n.title}</strong>
                    <span className="muted" style={{ fontSize: 12.5, lineHeight: 1.5 }}>
                      {n.body_md}
                    </span>
                  </div>
                ))}
              </div>
            </details>
          )}
        </div>
      </div>
    </div>
  );
};
