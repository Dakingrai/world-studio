import React, { useEffect, useState } from "react";
import { type ConsistencyWarning, type RuleConfigRecord, api } from "../api";

interface RulesWorkspaceProps {
  worldId: string;
}

export const RulesWorkspace: React.FC<RulesWorkspaceProps> = ({ worldId }) => {
  const [configs, setConfigs] = useState<RuleConfigRecord[]>([]);
  const [warnings, setWarnings] = useState<ConsistencyWarning[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .getRulesOverview(worldId)
      .then((res) => {
        if (!active) return;
        setConfigs(res.rule_configs);
        setWarnings(res.warnings);
      })
      .catch((err) => {
        if (active) setErrorMsg(err instanceof Error ? err.message : String(err));
      });
    return () => {
      active = false;
    };
  }, [worldId]);

  return (
    <div className="pane-grid-2" data-testid="rules-workspace">
      <div className="pane-col">
        <h3 className="section-title">Registered Rule Plugins</h3>
        {errorMsg && <div className="error-banner">{errorMsg}</div>}
        <div className="section-card">
          <strong>0 Active Simulation Rule Plugins Loaded</strong>
          <p className="muted" style={{ margin: 0, lineHeight: 1.5 }}>
            No Python <span className="mono">RulePlugin</span> modules are registered yet in
            Milestone 1c. The halo-aware dependency DAG, soil moisture, growing-season, and species
            suitability rules connect here in Milestone 2.
          </p>
        </div>

        <h3 className="section-title">Persisted Typed Rule Configs ({configs.length})</h3>
        {configs.length === 0 ? (
          <p className="muted">No rule parameter overrides stored in this world.</p>
        ) : (
          configs.map((rc) => (
            <div key={rc.rule_id} className="section-card">
              <div className="inline-row">
                <strong className="mono">{rc.rule_id}</strong>
                <span className={`badge ${rc.enabled ? "badge-authored" : "badge-unknown"}`}>
                  v{rc.rule_version} • {rc.enabled ? "Enabled" : "Disabled"}
                </span>
              </div>
              <pre className="mono muted" style={{ margin: 0, fontSize: 11, overflowX: "auto" }}>
                {JSON.stringify(rc.parameters, null, 2)}
              </pre>
            </div>
          ))
        )}
      </div>

      <div className="pane-col">
        <h3 className="section-title">Global Consistency Warnings ({warnings.length})</h3>
        {warnings.length === 0 ? (
          <div className="section-card">
            <span className="muted">No consistency warnings present.</span>
          </div>
        ) : (
          warnings.map((w) => (
            <div key={w.warning_id} className="section-card">
              <div className="inline-row">
                <strong>{w.code}</strong>
                <span className="badge badge-pinned">{w.severity}</span>
              </div>
              <span>{w.message}</span>
              <span className="muted mono" style={{ fontSize: 11 }}>
                Rule: {w.rule_id} • Target: {w.target_kind}:{w.target_id}
              </span>
            </div>
          ))
        )}
      </div>
    </div>
  );
};
