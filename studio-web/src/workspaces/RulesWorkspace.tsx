import React, { useCallback, useEffect, useState } from "react";
import {
  type RegisteredRulePlugin,
  type RuleParameterSpec,
  type RulesOverviewResponse,
  api,
} from "../api";
import { formatUnitNumber, fromSi, getCompatibleUnits, toSi } from "../units";

interface RulesWorkspaceProps {
  worldId: string;
  onAfterRecalculate?: () => Promise<void>;
  onJumpToMap?: (xM: number, yM: number) => void;
  onJumpToEntity?: (instanceId: string) => void;
}

interface ParamDraft {
  value: string;
  boolVal: boolean;
  unit: string | null;
}

function buildRuleParamDrafts(plugin: RegisteredRulePlugin): Record<string, ParamDraft> {
  const out: Record<string, ParamDraft> = {};
  for (const spec of plugin.parameters) {
    const rawVal = plugin.resolved_parameters[spec.name] ?? spec.default;
    const activeUnit = spec.display_unit ?? spec.si_unit;
    if (spec.param_type === "bool") {
      out[spec.name] = { value: "", boolVal: Boolean(rawVal), unit: null };
    } else if (spec.param_type === "enum") {
      out[spec.name] = { value: String(rawVal), boolVal: false, unit: null };
    } else {
      const num = typeof rawVal === "number" ? rawVal : Number(rawVal);
      const disp =
        spec.si_unit && activeUnit && activeUnit !== spec.si_unit
          ? fromSi(num, spec.si_unit, activeUnit)
          : num;
      out[spec.name] = {
        value: formatUnitNumber(disp),
        boolVal: false,
        unit: activeUnit,
      };
    }
  }
  return out;
}

export const RulesWorkspace: React.FC<RulesWorkspaceProps> = ({
  worldId,
  onAfterRecalculate,
  onJumpToMap,
  onJumpToEntity,
}) => {
  const [overview, setOverview] = useState<RulesOverviewResponse | null>(null);
  const [enabledDrafts, setEnabledDrafts] = useState<Record<string, boolean>>({});
  const [paramDrafts, setParamDrafts] = useState<Record<string, Record<string, ParamDraft>>>({});
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadOverview = useCallback(async () => {
    try {
      setErrorMsg(null);
      const res = await api.getRulesOverview(worldId);
      setOverview(res);
      const nextEnabled: Record<string, boolean> = {};
      const nextParams: Record<string, Record<string, ParamDraft>> = {};
      for (const p of res.registered_plugins) {
        nextEnabled[p.rule_id] = p.enabled;
        nextParams[p.rule_id] = buildRuleParamDrafts(p);
      }
      setEnabledDrafts(nextEnabled);
      setParamDrafts(nextParams);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  }, [worldId]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const handleRecalculate = async (onlyDirty: boolean) => {
    try {
      setBusy(true);
      setErrorMsg(null);
      setStatusMsg(null);
      const res = await api.recalculateRules(worldId, { only_dirty: onlyDirty });
      await loadOverview();
      if (onAfterRecalculate) {
        await onAfterRecalculate();
      }
      setStatusMsg(
        res.executed.length === 0
          ? "All derived chunks and entity checks are already up to date."
          : `Executed ${res.executed.length} rule stage(s); ${res.warnings.length} active warning(s).`,
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleUnitSwitch = (ruleId: string, spec: RuleParameterSpec, nextUnit: string) => {
    setParamDrafts((prev) => {
      const ruleMap = prev[ruleId] ?? {};
      const cur = ruleMap[spec.name];
      if (!cur || !spec.si_unit || !cur.unit || cur.unit === nextUnit) return prev;
      let nextVal = cur.value;
      if (cur.value.trim() !== "") {
        const num = Number(cur.value);
        if (Number.isFinite(num)) {
          const si = toSi(num, cur.unit, spec.si_unit);
          nextVal = formatUnitNumber(fromSi(si, spec.si_unit, nextUnit));
        }
      }
      return {
        ...prev,
        [ruleId]: {
          ...ruleMap,
          [spec.name]: { ...cur, unit: nextUnit, value: nextVal },
        },
      };
    });
  };

  const handleSaveRuleConfig = async (plugin: RegisteredRulePlugin) => {
    try {
      setBusy(true);
      setErrorMsg(null);
      setStatusMsg(null);
      const drafts = paramDrafts[plugin.rule_id] ?? {};
      const payloadParams: Record<string, unknown> = {};
      for (const spec of plugin.parameters) {
        const d = drafts[spec.name];
        if (!d) continue;
        if (spec.param_type === "bool") {
          payloadParams[spec.name] = d.boolVal;
        } else if (spec.param_type === "enum") {
          payloadParams[spec.name] = d.value;
        } else {
          const num =
            spec.param_type === "int" ? parseInt(d.value, 10) : Number(d.value);
          if (!Number.isFinite(num)) {
            throw new Error(`Invalid numeric value for parameter '${spec.label}'.`);
          }
          if (spec.si_unit && d.unit && d.unit !== spec.si_unit) {
            payloadParams[spec.name] = { value: num, unit: d.unit };
          } else {
            payloadParams[spec.name] = num;
          }
        }
      }

      await api.updateRuleConfig(worldId, plugin.rule_id, {
        rule_version: plugin.version,
        enabled: enabledDrafts[plugin.rule_id] ?? true,
        parameters: payloadParams,
      });
      await loadOverview();
      if (onAfterRecalculate) {
        await onAfterRecalculate();
      }
      setStatusMsg(`Saved configuration for ${plugin.rule_id} (downstream chunks marked dirty).`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const plugins = overview?.registered_plugins ?? [];
  const warnings = overview?.warnings ?? [];
  const totalDirtyRules = overview?.dag.total_dirty_rules ?? 0;

  return (
    <div className="pane-grid-2" data-testid="rules-workspace">
      <div className="pane-col">
        {errorMsg && <div className="error-banner">{errorMsg}</div>}
        {statusMsg && (
          <div
            className="section-card"
            style={{ borderColor: "var(--accent)", fontSize: 12 }}
            data-testid="rules-status-banner"
          >
            {statusMsg}
          </div>
        )}

        {/* HALO-AWARE DEPENDENCY DAG & RECALCULATION CONTROLS */}
        <div className="section-card" data-testid="rules-dag-card">
          <div className="inline-row">
            <h3 className="section-title" style={{ margin: 0 }}>
              Halo-Aware Dependency DAG ({plugins.length} Plugins)
            </h3>
            <span
              className={`badge ${totalDirtyRules > 0 ? "badge-pinned" : "badge-authored"}`}
              data-testid="dag-dirty-badge"
            >
              {totalDirtyRules > 0 ? `${totalDirtyRules} Dirty Stage(s)` : "All Clean"}
            </span>
          </div>

          <div className="inline-row" style={{ gap: 8 }}>
            <button
              type="button"
              className="primary"
              disabled={busy}
              data-testid="recalculate-dirty-btn"
              onClick={() => void handleRecalculate(true)}
            >
              {busy ? "Running DAG..." : `Recalculate Dirty (${totalDirtyRules})`}
            </button>
            <button
              type="button"
              disabled={busy}
              data-testid="recalculate-all-btn"
              onClick={() => void handleRecalculate(false)}
            >
              Force Full Recalculate
            </button>
          </div>

          {/* Topological DAG Nodes & Edges */}
          <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 4 }}>
            {plugins.map((p, idx) => (
              <div
                key={p.rule_id}
                className="property-card"
                data-testid={`dag-node-${p.rule_id}`}
                style={{ padding: 8 }}
              >
                <div className="inline-row">
                  <span className="mono" style={{ fontSize: 12, fontWeight: 600 }}>
                    {idx + 1}. {p.rule_id}
                  </span>
                  <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                    {p.has_unbound_inputs && (
                      <span
                        className="badge badge-pinned mono"
                        data-testid={`dag-unbound-${p.rule_id}`}
                        title="One or more declared role/semantic/layer inputs are unbound or unknown"
                      >
                        unbound inputs
                      </span>
                    )}
                    <span className="badge badge-derived mono">
                      halo: {p.effective_halo_meters} m
                    </span>
                    <span
                      className={`badge ${
                        !p.enabled
                          ? "badge-unknown"
                          : p.is_dirty
                            ? "badge-pinned"
                            : "badge-authored"
                      }`}
                    >
                      {!p.enabled
                        ? "disabled"
                        : p.dirty_chunk_count > 0
                          ? `${p.dirty_chunk_count} dirty chunk(s)`
                          : p.needs_entity_evaluation
                            ? "dirty entities"
                            : "clean"}
                    </span>
                  </div>
                </div>
                <div className="muted mono" style={{ fontSize: 10 }}>
                  {p.direct_upstream.length > 0
                    ? `← depends on: ${p.direct_upstream.join(", ")}`
                    : "← root stage (fundamentals / authored layers)"}
                  {p.direct_downstream.length > 0
                    ? `  •  feeds → ${p.direct_downstream.join(", ")}`
                    : "  •  leaf check"}
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* REGISTERED RULE PLUGIN PARAMETER EDITORS */}
        <h3 className="section-title">Rule Plugins & Typed Parameter Editors</h3>
        {plugins.map((plugin) => {
          const pDrafts = paramDrafts[plugin.rule_id] ?? {};
          const isEnabled = enabledDrafts[plugin.rule_id] ?? true;

          return (
            <div
              key={plugin.rule_id}
              className="section-card"
              data-testid={`rule-card-${plugin.rule_id}`}
            >
              <div className="inline-row">
                <div>
                  <strong>{plugin.display_name}</strong>
                  <div className="muted mono" style={{ fontSize: 11 }}>
                    {plugin.rule_id}@v{plugin.version} • {plugin.update_mode} • halo:{" "}
                    {plugin.effective_halo_meters} m
                  </div>
                </div>
                <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                  <input
                    type="checkbox"
                    checked={isEnabled}
                    data-testid={`rule-enable-${plugin.rule_id}`}
                    onChange={(e) =>
                      setEnabledDrafts((prev) => ({
                        ...prev,
                        [plugin.rule_id]: e.target.checked,
                      }))
                    }
                  />
                  <span>Enabled</span>
                </label>
              </div>

              <p className="muted" style={{ margin: 0, fontSize: 12, lineHeight: 1.45 }}>
                {plugin.description}
              </p>

              <div className="muted mono" style={{ fontSize: 10 }}>
                Inputs: {plugin.inputs.map((i) => `${i.kind}:${i.key}`).join(", ")}
                <br />
                Outputs: {plugin.outputs.map((o) => `${o.kind}:${o.key}`).join(", ")}
                {plugin.dirty_chunks.length > 0 && (
                  <>
                    <br />
                    Dirty chunks:{" "}
                    {plugin.dirty_chunks.map(([cx, cy]) => `(${cx},${cy})`).join(", ")}
                  </>
                )}
              </div>

              {(plugin.input_bindings ?? []).length > 0 && (
                <div
                  className="property-card"
                  style={{ padding: 8, display: "flex", flexDirection: "column", gap: 4 }}
                  data-testid={`rule-bindings-${plugin.rule_id}`}
                >
                  <div className="inline-row">
                    <span className="section-title" style={{ margin: 0, fontSize: 11 }}>
                      Declared Input Bindings
                    </span>
                    {plugin.has_unbound_inputs ? (
                      <span className="badge badge-pinned">missing / unknown inputs</span>
                    ) : (
                      <span className="badge badge-authored">all inputs bound</span>
                    )}
                  </div>
                  {(plugin.input_bindings ?? []).map((b) => (
                    <div
                      key={`${b.kind}:${b.key}`}
                      style={{
                        display: "flex",
                        flexDirection: "column",
                        gap: 2,
                        fontSize: 11,
                        paddingTop: 3,
                        borderTop: "1px solid var(--border)",
                      }}
                      data-testid={`input-binding-${plugin.rule_id}-${b.kind}-${b.key}`}
                    >
                      <div className="inline-row">
                        <span className="mono">
                          {b.kind}:{b.key}
                        </span>
                        <span
                          className={`badge ${
                            b.status === "bound"
                              ? "badge-authored"
                              : b.status === "optional_unbound"
                                ? "badge-derived"
                                : b.status === "bound_unknown"
                                  ? "badge-unknown"
                                  : "badge-pinned"
                          }`}
                        >
                          {b.status === "bound"
                            ? "bound"
                            : b.status === "optional_unbound"
                              ? "optional"
                              : b.status === "bound_unknown"
                                ? "unknown value"
                                : "unbound"}
                        </span>
                      </div>
                      <span className="muted" style={{ fontSize: 10 }}>
                        {b.status === "bound" && b.matched_sources.length > 0
                          ? `Matched: ${b.matched_sources.join(", ")}`
                          : b.message}
                      </span>
                    </div>
                  ))}
                </div>
              )}

              {plugin.parameters.map((spec) => {
                const d = pDrafts[spec.name] ?? {
                  value: String(spec.default),
                  boolVal: Boolean(spec.default),
                  unit: spec.display_unit ?? spec.si_unit,
                };
                const compat = getCompatibleUnits(spec.si_unit);
                const minHint =
                  spec.min_value !== null && spec.si_unit && d.unit
                    ? formatUnitNumber(fromSi(spec.min_value, spec.si_unit, d.unit))
                    : spec.min_value;
                const maxHint =
                  spec.max_value !== null && spec.si_unit && d.unit
                    ? formatUnitNumber(fromSi(spec.max_value, spec.si_unit, d.unit))
                    : spec.max_value;

                return (
                  <div key={spec.name} className="property-card" style={{ padding: 8 }}>
                    <div className="inline-row">
                      <label style={{ fontSize: 12, fontWeight: 500 }}>{spec.label}</label>
                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        {compat.length > 1 && (
                          <select
                            aria-label={`${spec.label} unit`}
                            value={d.unit ?? ""}
                            onChange={(e) =>
                              handleUnitSwitch(plugin.rule_id, spec, e.target.value)
                            }
                            style={{ padding: "2px 6px", fontSize: 11 }}
                          >
                            {compat.map((u) => (
                              <option key={u} value={u}>
                                {u} {u === spec.si_unit ? "(SI)" : ""}
                              </option>
                            ))}
                          </select>
                        )}
                        {compat.length <= 1 && spec.si_unit && (
                          <span className="muted mono" style={{ fontSize: 10 }}>
                            {spec.si_unit}
                          </span>
                        )}
                        {(minHint !== null || maxHint !== null) && (
                          <span className="muted mono" style={{ fontSize: 10 }}>
                            [{minHint ?? "-∞"}..{maxHint ?? "+∞"}]
                          </span>
                        )}
                      </div>
                    </div>

                    {(spec.param_type === "float" || spec.param_type === "int") && (
                      <input
                        type="number"
                        step={spec.param_type === "int" ? "1" : "any"}
                        data-testid={`rule-param-${plugin.rule_id}-${spec.name}`}
                        value={d.value}
                        onChange={(e) =>
                          setParamDrafts((prev) => ({
                            ...prev,
                            [plugin.rule_id]: {
                              ...(prev[plugin.rule_id] ?? {}),
                              [spec.name]: { ...d, value: e.target.value },
                            },
                          }))
                        }
                      />
                    )}

                    {spec.param_type === "bool" && (
                      <select
                        data-testid={`rule-param-${plugin.rule_id}-${spec.name}`}
                        value={d.boolVal ? "true" : "false"}
                        onChange={(e) =>
                          setParamDrafts((prev) => ({
                            ...prev,
                            [plugin.rule_id]: {
                              ...(prev[plugin.rule_id] ?? {}),
                              [spec.name]: { ...d, boolVal: e.target.value === "true" },
                            },
                          }))
                        }
                      >
                        <option value="true">True</option>
                        <option value="false">False</option>
                      </select>
                    )}

                    {spec.param_type === "enum" && (
                      <select
                        data-testid={`rule-param-${plugin.rule_id}-${spec.name}`}
                        value={d.value}
                        onChange={(e) =>
                          setParamDrafts((prev) => ({
                            ...prev,
                            [plugin.rule_id]: {
                              ...(prev[plugin.rule_id] ?? {}),
                              [spec.name]: { ...d, value: e.target.value },
                            },
                          }))
                        }
                      >
                        {(spec.enum_values ?? []).map((opt) => (
                          <option key={opt} value={opt}>
                            {opt}
                          </option>
                        ))}
                      </select>
                    )}
                  </div>
                );
              })}

              <button
                type="button"
                disabled={busy}
                data-testid={`save-rule-config-${plugin.rule_id}`}
                onClick={() => void handleSaveRuleConfig(plugin)}
              >
                Save Rule Configuration
              </button>
            </div>
          );
        })}
      </div>

      {/* GLOBAL CONSISTENCY WARNINGS */}
      <div className="pane-col" data-testid="consistency-warnings-list">
        <h3 className="section-title">Global Consistency Warnings ({warnings.length})</h3>
        {warnings.length === 0 ? (
          <div className="section-card">
            <span className="muted">
              No consistency warnings active. Placed instances in uncharted or unsuitable cells
              surface non-blocking warnings here after recalculation.
            </span>
          </div>
        ) : (
          warnings.map((w) => (
            <div
              key={w.warning_id}
              className="section-card"
              data-testid={`warning-card-${w.code}`}
            >
              <div className="inline-row">
                <strong>{w.code}</strong>
                <span className="badge badge-pinned">{w.severity}</span>
              </div>
              <span style={{ fontSize: 12, lineHeight: 1.45 }}>{w.message}</span>
              <div className="inline-row">
                <span className="muted mono" style={{ fontSize: 11 }}>
                  {w.rule_id} • {w.target_kind}:{w.target_id}
                </span>
                <div style={{ display: "flex", gap: 6 }}>
                  {typeof w.x_m === "number" && typeof w.y_m === "number" && onJumpToMap && (
                    <button
                      type="button"
                      className="pill-link"
                      data-testid={`warning-jump-map-${w.target_id}`}
                      onClick={() => onJumpToMap(w.x_m!, w.y_m!)}
                    >
                      Map ({w.x_m.toFixed(0)}, {w.y_m.toFixed(0)}) →
                    </button>
                  )}
                  {w.target_kind === "instance" && onJumpToEntity && (
                    <button
                      type="button"
                      className="pill-link"
                      data-testid={`warning-jump-entity-${w.target_id}`}
                      onClick={() => onJumpToEntity(w.target_id)}
                    >
                      Inspect Entity →
                    </button>
                  )}
                </div>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
};
