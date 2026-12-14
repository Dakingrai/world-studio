import React, { useCallback, useEffect, useState } from "react";
import { type EventRecord, type SnapshotSummary, type UndoState, api } from "../api";

interface HistoryWorkspaceProps {
  worldId: string;
  undoState: UndoState | null;
  onRefreshWorld: () => Promise<void>;
  onSwitchToBranchedWorld: (newWorldId: string) => Promise<void>;
}

export const HistoryWorkspace: React.FC<HistoryWorkspaceProps> = ({
  worldId,
  undoState,
  onRefreshWorld,
  onSwitchToBranchedWorld,
}) => {
  const [actorFilter, setActorFilter] = useState<"" | "author" | "simulation" | "system">("");
  const [events, setEvents] = useState<EventRecord[]>([]);
  const [currentStateSha, setCurrentStateSha] = useState("");
  const [snapshots, setSnapshots] = useState<SnapshotSummary[]>([]);
  const [expandedSeq, setExpandedSeq] = useState<number | null>(null);

  const [snapLabel, setSnapLabel] = useState("");
  const [snapDesc, setSnapDesc] = useState("");
  const [branchTargetId, setBranchTargetId] = useState<string | null>(null);
  const [branchWorldName, setBranchWorldName] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadHistory = useCallback(async () => {
    try {
      setErrorMsg(null);
      const [hist, snaps] = await Promise.all([
        api.getHistory(worldId, actorFilter || undefined),
        api.listSnapshots(worldId),
      ]);
      setEvents([...hist.events].reverse());
      setCurrentStateSha(hist.current_state_sha256);
      setSnapshots([...snaps].reverse());
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  }, [worldId, actorFilter]);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory, undoState?.last_event_seq]);

  return (
    <div className="pane-grid-2" data-testid="history-workspace">
      {/* LEFT: SNAPSHOT MANAGER & BRANCHING */}
      <div className="pane-col">
        <h3 className="section-title">State & Chain Integrity</h3>
        {errorMsg && <div className="error-banner">{errorMsg}</div>}
        <div className="section-card">
          <div className="field-row">
            <label>Current State Fingerprint (SHA-256)</label>
            <div className="mono" style={{ fontSize: 11, wordBreak: "break-all" }}>
              {currentStateSha || "—"}
            </div>
          </div>
          <div className="field-row">
            <label>Running Event-Chain Commitment</label>
            <div className="mono" style={{ fontSize: 11, wordBreak: "break-all" }}>
              {undoState?.event_chain_sha256 ?? "—"}
            </div>
          </div>
        </div>

        <h3 className="section-title">Snapshots & Branching ({snapshots.length})</h3>
        <form
          className="section-card"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!snapLabel.trim()) return;
            try {
              setErrorMsg(null);
              await api.createSnapshot(worldId, {
                label: snapLabel.trim(),
                description: snapDesc.trim(),
              });
              setSnapLabel("");
              setSnapDesc("");
              await onRefreshWorld();
              await loadHistory();
            } catch (err) {
              setErrorMsg(err instanceof Error ? err.message : String(err));
            }
          }}
        >
          <input
            data-testid="snapshot-label-input"
            placeholder="Snapshot label (e.g. Pre-River Diversion)..."
            value={snapLabel}
            onChange={(e) => setSnapLabel(e.target.value)}
            required
          />
          <input
            placeholder="Optional description..."
            value={snapDesc}
            onChange={(e) => setSnapDesc(e.target.value)}
          />
          <button type="submit" className="primary" data-testid="create-snapshot-btn">
            Capture Checkpoint Snapshot
          </button>
        </form>

        {snapshots.map((s) => (
          <div key={s.snapshot_id} className="section-card" data-testid={`snapshot-card-${s.label}`}>
            <div className="inline-row" style={{ flexWrap: "wrap", gap: 4 }}>
              <strong>{s.label}</strong>
              <span className={`badge ${s.is_auto ? "badge-simulated" : "badge-authored"}`}>
                {s.is_auto ? "Auto" : "Manual"}
              </span>
              {s.season_key && <span className="badge badge-derived">{s.season_key}</span>}
              <span className="badge badge-derived">@ Event #{s.event_seq}</span>
            </div>
            {s.description && <span className="muted">{s.description}</span>}
            <span className="muted mono" style={{ fontSize: 10 }}>
              Tick {s.world_tick} • State SHA: {s.canonical_root_sha256.slice(0, 16)}…
            </span>
            <div className="inline-row">
              <button
                data-testid={`restore-snapshot-btn-${s.label}`}
                onClick={async () => {
                  try {
                    setErrorMsg(null);
                    await api.restoreSnapshot(worldId, s.snapshot_id);
                    await onRefreshWorld();
                    await loadHistory();
                  } catch (err) {
                    setErrorMsg(err instanceof Error ? err.message : String(err));
                  }
                }}
              >
                Restore (Undoable)
              </button>
              <button
                onClick={() => {
                  setBranchTargetId(branchTargetId === s.snapshot_id ? null : s.snapshot_id);
                  setBranchWorldName(`${s.label} Branch`);
                }}
              >
                Branch World…
              </button>
            </div>

            {branchTargetId === s.snapshot_id && (
              <form
                className="inline-row"
                style={{ marginTop: 6 }}
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!branchWorldName.trim()) return;
                  const created = await api.branchWorldFromSnapshot(worldId, s.snapshot_id, {
                    new_world_name: branchWorldName.trim(),
                  });
                  setBranchTargetId(null);
                  await onSwitchToBranchedWorld(created.world_id);
                }}
              >
                <input
                  data-testid="branch-world-name-input"
                  value={branchWorldName}
                  onChange={(e) => setBranchWorldName(e.target.value)}
                  style={{ flex: 1 }}
                  required
                />
                <button type="submit" className="primary" data-testid="confirm-branch-btn">
                  Create Branch
                </button>
              </form>
            )}
          </div>
        ))}
      </div>

      {/* RIGHT: UNIFIED IMMUTABLE COMMAND / EVENT TIMELINE */}
      <div className="pane-col">
        <div className="inline-row">
          <h3 className="section-title">Immutable Command & Event Journal ({events.length})</h3>
          <div style={{ display: "flex", gap: 4 }}>
            {(
              [
                ["", "All"],
                ["author", "Author"],
                ["simulation", "Simulation"],
                ["system", "System"],
              ] as const
            ).map(([val, label]) => (
              <button
                key={label}
                className={actorFilter === val ? "active" : ""}
                onClick={() => setActorFilter(val)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {events.map((ev) => (
            <div key={ev.seq} className="property-card" data-testid={`history-event-${ev.seq}`}>
              <div className="inline-row">
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span className="mono" style={{ fontWeight: 600 }}>
                    #{ev.seq}
                  </span>
                  <strong>{ev.command_type}</strong>
                  {ev.reverts_seq !== null && (
                    <span className="badge badge-pinned">Reverts #{ev.reverts_seq}</span>
                  )}
                  {ev.reapplies_seq !== null && (
                    <span className="badge badge-derived">Reapplies #{ev.reapplies_seq}</span>
                  )}
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <span className="muted mono" style={{ fontSize: 10 }}>
                    Tick {ev.world_tick}
                  </span>
                  <span
                    className={`badge ${ev.actor_kind === "author" ? "badge-authored" : "badge-derived"}`}
                  >
                    {ev.actor_kind}
                  </span>
                  <button
                    type="button"
                    style={{ padding: "2px 6px", fontSize: 10 }}
                    onClick={() => setExpandedSeq(expandedSeq === ev.seq ? null : ev.seq)}
                  >
                    {expandedSeq === ev.seq ? "Hide" : "JSON"}
                  </button>
                </div>
              </div>

              {ev.affected_targets.length > 0 && (
                <div className="muted mono" style={{ fontSize: 10 }}>
                  Targets: {ev.affected_targets.join(", ")}
                </div>
              )}

              {expandedSeq === ev.seq && (
                <pre
                  className="mono muted"
                  style={{
                    margin: 0,
                    padding: 8,
                    background: "var(--bg-void)",
                    borderRadius: 6,
                    fontSize: 11,
                    overflowX: "auto",
                  }}
                >
                  {JSON.stringify(
                    {
                      event_id: ev.event_id,
                      event_sha256: ev.event_sha256,
                      created_at: ev.created_at,
                      forward_payload: ev.forward_payload,
                    },
                    null,
                    2,
                  )}
                </pre>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
