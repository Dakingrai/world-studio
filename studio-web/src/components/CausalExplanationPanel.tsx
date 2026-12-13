import React from "react";
import type { ExplainTrace } from "../api";
import { formatUnitNumber } from "../units";

interface CausalExplanationPanelProps {
  trace: ExplainTrace;
  onClose?: () => void;
}

function renderValue(val: unknown, unit: string | null): string {
  if (val === null || val === undefined) return "unknown";
  if (typeof val === "number") {
    const clean = Number.isFinite(val) ? Number(val.toPrecision(6)) : val;
    return `${formatUnitNumber(clean)}${unit ? ` ${unit}` : ""}`;
  }
  if (typeof val === "boolean" || typeof val === "string") {
    return `${String(val)}${unit ? ` ${unit}` : ""}`;
  }
  return JSON.stringify(val);
}

export const CausalExplanationPanel: React.FC<CausalExplanationPanelProps> = ({
  trace,
  onClose,
}) => {
  const pc = trace.pin_comparison;

  return (
    <div
      className="section-card"
      data-testid="causal-explanation-panel"
      style={{ borderColor: "var(--accent)", gap: 8 }}
    >
      <div className="inline-row">
        <div>
          <div className="section-title" style={{ marginBottom: 2 }}>
            Causal Explanation (rule.explain)
          </div>
          <strong style={{ fontSize: 12 }}>{trace.producing_rule_name}</strong>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <span className={`badge badge-${trace.epistemic_state}`} data-testid="explain-state-badge">
            {trace.epistemic_state}
          </span>
          {onClose && (
            <button type="button" onClick={onClose} aria-label="Close explanation">
              ×
            </button>
          )}
        </div>
      </div>

      <div className="muted mono" style={{ fontSize: 11 }}>
        {trace.producing_rule_id}@v{trace.producing_rule_version} • halo: {trace.halo_meters} m
      </div>

      <div
        className="property-card"
        style={{ background: "rgba(56, 189, 248, 0.08)", fontSize: 12, lineHeight: 1.45 }}
        data-testid="explain-summary"
      >
        {trace.summary}
      </div>

      {/* Pin vs Simulated Comparison */}
      <div className="property-card" data-testid="explain-pin-comparison">
        <div className="inline-row">
          <span className="muted" style={{ fontSize: 11 }}>
            Effective Value ({pc.effective_state})
          </span>
          <strong className="mono" style={{ fontSize: 12 }} data-testid="explain-effective-value">
            {renderValue(pc.effective_value, pc.si_unit)}
          </strong>
        </div>
        <div className="inline-row">
          <span className="muted" style={{ fontSize: 11 }}>
            Simulated Value ({pc.simulated_state})
          </span>
          <span className="mono" style={{ fontSize: 12 }} data-testid="explain-simulated-value">
            {renderValue(pc.simulated_value, pc.si_unit)}
          </span>
        </div>
        {pc.is_pinned && (
          <div className="inline-row">
            <span className="muted" style={{ fontSize: 11 }}>
              Author Pin Override
            </span>
            <span className="badge badge-pinned mono" data-testid="explain-pinned-value">
              {renderValue(pc.pinned_value, pc.si_unit)}
            </span>
          </div>
        )}
      </div>

      {/* Inputs & Units */}
      <div>
        <div className="section-title" style={{ marginBottom: 4 }}>
          Inputs ({trace.inputs.length})
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          {trace.inputs.map((inp) => (
            <div key={`${inp.name}-${inp.source}`} className="property-card" style={{ padding: 6 }}>
              <div className="inline-row">
                <span className="mono" style={{ fontSize: 11, fontWeight: 600 }}>
                  {inp.name}
                </span>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <span className="mono" style={{ fontSize: 11 }}>
                    {renderValue(inp.value, inp.si_unit)}
                  </span>
                  <span className={`badge badge-${inp.epistemic_state}`}>
                    {inp.epistemic_state}
                  </span>
                </div>
              </div>
              <div className="muted mono" style={{ fontSize: 10 }}>
                {inp.source}
                {inp.note ? ` • ${inp.note}` : ""}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Intermediate Calculation Terms */}
      {trace.intermediate_terms.length > 0 && (
        <div>
          <div className="section-title" style={{ marginBottom: 4 }}>
            Intermediate Calculation Terms ({trace.intermediate_terms.length})
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {trace.intermediate_terms.map((term) => (
              <div key={term.name} className="property-card" style={{ padding: 6 }}>
                <div className="inline-row">
                  <span style={{ fontSize: 11 }}>{term.label}</span>
                  <span className="mono" style={{ fontSize: 11 }}>
                    {renderValue(term.value, term.si_unit)}
                  </span>
                </div>
                {term.formula && (
                  <div className="muted mono" style={{ fontSize: 10 }}>
                    {term.formula}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Active Rule Parameters */}
      {trace.parameters.length > 0 && (
        <div>
          <div className="section-title" style={{ marginBottom: 4 }}>
            Active Rule Parameters ({trace.parameters.length})
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            {trace.parameters.map((p) => (
              <div key={p.name} className="inline-row" style={{ fontSize: 11 }}>
                <span className="muted">{p.label}</span>
                <span className="mono">{renderValue(p.value, p.si_unit)}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Downstream Dependents */}
      <div>
        <div className="section-title" style={{ marginBottom: 4 }}>
          Downstream Dependents ({trace.downstream_dependents.length})
        </div>
        {trace.downstream_dependents.length === 0 ? (
          <span className="muted" style={{ fontSize: 11 }}>
            Leaf rule (no downstream rule plugins depend on this output).
          </span>
        ) : (
          <ul style={{ margin: 0, paddingLeft: 16, fontSize: 11 }} className="mono muted">
            {trace.downstream_dependents.map((dep) => (
              <li key={dep}>{dep}</li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
};
