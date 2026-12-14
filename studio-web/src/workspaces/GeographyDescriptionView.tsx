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

interface GeographyDescriptionViewProps {
  world: WorldRecord;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
  instances: InstanceRecord[];
  notes: NoteRecord[];
  warnings: ConsistencyWarning[];
  onRefresh: () => Promise<void>;
  onEnterWorld3D: () => void;
  onOpenMapTools: () => void;
}

const GEO_DESC_TAG = "domain:geography";
const WORLD_DESC_TAG = "world-description";

export const GeographyDescriptionView: React.FC<GeographyDescriptionViewProps> = ({
  world,
  activeChunks,
  layers,
  instances,
  notes,
  warnings,
  onRefresh,
  onEnterWorld3D,
  onOpenMapTools,
}) => {
  const geoDescNote = useMemo(
    () =>
      notes.find((n) => n.tags.includes(GEO_DESC_TAG) && n.tags.includes(WORLD_DESC_TAG)) ?? null,
    [notes],
  );

  const [descriptionText, setDescriptionText] = useState("");
  const [dirtyDescription, setDirtyDescription] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

  const [assistantStatus, setAssistantStatus] = useState<AssistantStatus | null>(null);
  const [selectedModel, setSelectedModel] = useState<string>("");
  const [interpretBusy, setInterpretBusy] = useState(false);
  const [applyBusy, setApplyBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [appliedBanner, setAppliedBanner] = useState<string | null>(null);

  const [proposal, setProposal] = useState<EcologyProposal | null>(null);
  const [answersById, setAnswersById] = useState<Record<string, string>>({});
  const [refinementText, setRefinementText] = useState("");

  const [showSpatialPicker, setShowSpatialPicker] = useState(false);
  const [selectedPoint, setSelectedPoint] = useState<[number, number] | null>(null);

  useEffect(() => {
    setDescriptionText(geoDescNote?.body_md ?? "");
    setDirtyDescription(false);
    setProposal(null);
    setAnswersById({});
    setRefinementText("");
    setAppliedBanner(null);
    setErrorMsg(null);
  }, [world.world_id, geoDescNote?.note_id]);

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
        note_id: geoDescNote?.note_id,
        title: "Geography Description",
        body_md: descriptionText,
        tags: [GEO_DESC_TAG, WORLD_DESC_TAG],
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

  const runInterpretation = async (opts?: { withAnswers?: boolean; refinement?: string }) => {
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
        domain: "geography",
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
        domain: "geography",
        description: descriptionText,
        description_note_id: geoDescNote?.note_id ?? null,
        label: proposal.summary.slice(0, 60) || "Geography update",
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
        "Applied geography updates to the world. Use Undo in the top bar to revert this update in one click.",
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setApplyBusy(false);
    }
  };

  return (
    <div className="ecology-doc-scroll" data-testid="geography-description-view">
      <div className="ecology-doc-container">
        {errorMsg && <div className="error-banner">{errorMsg}</div>}

        {appliedBanner && (
          <div className="ecology-success-banner" data-testid="geography-applied-banner">
            <span>{appliedBanner}</span>
            <div className="inline-row" style={{ gap: 8 }}>
              <button type="button" className="studio-btn" onClick={onOpenMapTools}>
                Inspect on 2D Map
              </button>
              <button type="button" className="studio-enter-world-btn" onClick={onEnterWorld3D}>
                Experience in 3D →
              </button>
            </div>
          </div>
        )}

        <section className="ecology-paper-card">
          <div className="inline-row" style={{ marginBottom: 10 }}>
            <div>
              <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>
                {world.name} — Geography Chapter
              </h2>
              <span className="muted" style={{ fontSize: 12 }}>
                Describe landscapes, hills, floodplains, rivers, bridges, and map expansions in
                natural language.
              </span>
            </div>
            <div className="inline-row" style={{ gap: 8 }}>
              {dirtyDescription && <span className="badge badge-pinned">Unsaved edits</span>}
              {savedNotice && !dirtyDescription && (
                <span className="muted" style={{ fontSize: 12 }}>
                  {savedNotice}
                </span>
              )}
            </div>
          </div>

          <textarea
            data-testid="geography-description-textarea"
            className="ecology-prose-editor"
            rows={8}
            value={descriptionText}
            onChange={(e) => {
              setDescriptionText(e.target.value);
              setDirtyDescription(true);
              setSavedNotice(null);
            }}
            placeholder="e.g., Fill in the newly activated western bank across the river with a gentle riverside floodplain rising smoothly into rolling hills toward the west, and add a stone bridge crossing the river..."
          />

          <div className="inline-row" style={{ marginTop: 12, flexWrap: "wrap", gap: 10 }}>
            <div className="inline-row" style={{ gap: 8 }}>
              <button
                type="button"
                className="studio-btn"
                data-testid="geography-save-description-btn"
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
                  AI not configured (manual map tools still work)
                </span>
              )}
              {assistantStatus?.configured && (assistantStatus.available_models?.length ?? 0) > 0 && (
                <select
                  aria-label="AI Model"
                  data-testid="geography-model-select"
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
                data-testid="geography-interpret-btn"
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
                Click any point on the map to anchor your geographic description.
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

        {proposal && (
          <section className="ecology-proposal-card" data-testid="geography-proposal-panel">
            <div className="inline-row" style={{ marginBottom: 8 }}>
              <h2 style={{ margin: 0, fontSize: 17, fontWeight: 600 }}>
                Proposed Geography Changes to {world.name}
              </h2>
              <button type="button" className="studio-btn" onClick={() => setProposal(null)}>
                Dismiss
              </button>
            </div>

            <p style={{ margin: "0 0 14px", fontSize: 14, lineHeight: 1.55 }}>{proposal.summary}</p>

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

            {proposal.questions.length > 0 && (
              <div className="ecology-subcard">
                <h3 className="ecology-subcard-title">Unresolved Questions</h3>
                <p className="muted" style={{ margin: "0 0 10px", fontSize: 12 }}>
                  Answer in natural language, or leave blank to let the assistant use its suggested
                  default.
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

            {proposal.changes.length > 0 && (
              <div className="ecology-subcard">
                <h3 className="ecology-subcard-title">
                  Proposed Geography Updates ({proposal.changes.length})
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

            {previewOverlays.length > 0 && (
              <div className="ecology-subcard">
                <h3 className="ecology-subcard-title">
                  Spatial Preview ({previewOverlays.length} region
                  {previewOverlays.length === 1 ? "" : "s"} / feature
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

            <div className="ecology-subcard">
              <label style={{ fontWeight: 500, fontSize: 13, display: "block", marginBottom: 6 }}>
                Want to adjust this proposal?
              </label>
              <div className="inline-row" style={{ gap: 8 }}>
                <input
                  type="text"
                  style={{ flex: 1 }}
                  placeholder="e.g., Make the western hills steeper and add a wooden footbridge..."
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
                data-testid="geography-apply-proposal-btn"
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
  );
};
