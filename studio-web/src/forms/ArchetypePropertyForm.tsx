import React, { useEffect, useState } from "react";
import type { EpistemicState, FieldSpec, ProvenanceValue } from "../api";
import { formatUnitNumber, fromSi, getCompatibleUnits, toSi } from "../units";

interface ArchetypePropertyFormProps {
  fields: FieldSpec[];
  initialProperties?: Record<string, ProvenanceValue>;
  submitLabel: string;
  allowProgressiveUnknown?: boolean; // True on Singletons so even fields stay unknown until entered
  onSubmit: (authoredPayload: Record<string, unknown>) => Promise<void>;
  onPinProperty?: (fieldName: string, pinnedValue: unknown, unit: string | null) => Promise<void>;
  onUnpinProperty?: (fieldName: string) => Promise<void>;
  onExplainProperty?: (fieldName: string) => Promise<void> | void;
  extraHeaderFields?: React.ReactNode;
  testIdPrefix?: string;
}

interface FieldDraft {
  isUnknown: boolean;
  unit: string | null;
  scalar: string;
  rangeMin: string;
  rangeMax: string;
  boolVal: boolean;
  jsonText: string;
}

export function buildInitialDrafts(
  fields: FieldSpec[],
  props: Record<string, ProvenanceValue> | undefined,
  allowProgressiveUnknown: boolean,
): Record<string, FieldDraft> {
  const out: Record<string, FieldDraft> = {};
  for (const f of fields) {
    const pv = props?.[f.name];
    const activeUnit = f.display_unit ?? f.si_unit;
    const rawIsUnknown =
      !pv || pv.epistemic_state === "unknown" || pv.value === null || pv.value === undefined;
    // Required fields (when not in progressive singleton mode) open their empty input immediately
    // while still refusing submission if left blank (never defaulting to 0!).
    const effectivelyRequired = f.required && !allowProgressiveUnknown;
    const isUnknown = effectivelyRequired ? false : rawIsUnknown;

    let scalar = "";
    let rangeMin = "";
    let rangeMax = "";
    let boolVal = false;
    let jsonText = "";

    if (!isUnknown && pv) {
      if ((f.field_type === "float" || f.field_type === "int") && typeof pv.value === "number") {
        const displayNum =
          f.si_unit && activeUnit && activeUnit !== f.si_unit
            ? fromSi(pv.value, f.si_unit, activeUnit)
            : pv.value;
        scalar = formatUnitNumber(displayNum);
      } else if (f.field_type === "string" || f.field_type === "enum") {
        scalar = String(pv.value);
      } else if (f.field_type === "bool") {
        boolVal = Boolean(pv.value);
      } else if (f.field_type === "range_float" && typeof pv.value === "object" && pv.value !== null) {
        const r = pv.value as { min: number; max: number };
        const lo =
          f.si_unit && activeUnit && activeUnit !== f.si_unit
            ? fromSi(r.min, f.si_unit, activeUnit)
            : r.min;
        const hi =
          f.si_unit && activeUnit && activeUnit !== f.si_unit
            ? fromSi(r.max, f.si_unit, activeUnit)
            : r.max;
        rangeMin = formatUnitNumber(lo);
        rangeMax = formatUnitNumber(hi);
      } else if (f.field_type === "season_list" || f.field_type === "json") {
        jsonText = JSON.stringify(pv.value, null, 2);
      }
    } else if (f.field_type === "enum" && f.enum_values && f.enum_values.length > 0) {
      scalar = f.enum_values[0];
    }

    out[f.name] = {
      isUnknown,
      unit: activeUnit,
      scalar,
      rangeMin,
      rangeMax,
      boolVal,
      jsonText,
    };
  }
  return out;
}

function formatProvenanceReadout(field: FieldSpec, rawVal: unknown, displayUnit: string | null): string {
  if (rawVal === null || rawVal === undefined) return "unknown";
  if (typeof rawVal === "number") {
    const converted =
      field.si_unit && displayUnit && displayUnit !== field.si_unit
        ? fromSi(rawVal, field.si_unit, displayUnit)
        : rawVal;
    return `${formatUnitNumber(converted)}${displayUnit ? ` ${displayUnit}` : ""}`;
  }
  if (typeof rawVal === "boolean" || typeof rawVal === "string") {
    return String(rawVal);
  }
  return JSON.stringify(rawVal);
}

export function shouldShowFormSubmitButton(
  fields: FieldSpec[],
  hasExtraHeaderFields: boolean,
): boolean {
  return hasExtraHeaderFields || fields.some((f) => !f.derived_by_rule);
}

export const ArchetypePropertyForm: React.FC<ArchetypePropertyFormProps> = ({
  fields,
  initialProperties,
  submitLabel,
  allowProgressiveUnknown = false,
  onSubmit,
  onPinProperty,
  onUnpinProperty,
  onExplainProperty,
  extraHeaderFields,
  testIdPrefix = "prop",
}) => {
  const [drafts, setDrafts] = useState<Record<string, FieldDraft>>(() =>
    buildInitialDrafts(fields, initialProperties, allowProgressiveUnknown),
  );
  const [pinInputs, setPinInputs] = useState<Record<string, string>>({});
  const [localError, setLocalError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    setDrafts(buildInitialDrafts(fields, initialProperties, allowProgressiveUnknown));
  }, [fields, initialProperties, allowProgressiveUnknown]);

  const handleUnitChange = (field: FieldSpec, nextUnit: string) => {
    setDrafts((prev) => {
      const cur = prev[field.name];
      if (!cur || !field.si_unit || !cur.unit || cur.unit === nextUnit) return prev;
      let nextScalar = cur.scalar;
      let nextMin = cur.rangeMin;
      let nextMax = cur.rangeMax;

      if (!cur.isUnknown) {
        if ((field.field_type === "float" || field.field_type === "int") && cur.scalar.trim() !== "") {
          const num = Number(cur.scalar);
          if (Number.isFinite(num)) {
            const si = toSi(num, cur.unit, field.si_unit);
            nextScalar = formatUnitNumber(fromSi(si, field.si_unit, nextUnit));
          }
        } else if (field.field_type === "range_float") {
          if (cur.rangeMin.trim() !== "") {
            const lo = Number(cur.rangeMin);
            if (Number.isFinite(lo)) {
              nextMin = formatUnitNumber(fromSi(toSi(lo, cur.unit, field.si_unit), field.si_unit, nextUnit));
            }
          }
          if (cur.rangeMax.trim() !== "") {
            const hi = Number(cur.rangeMax);
            if (Number.isFinite(hi)) {
              nextMax = formatUnitNumber(fromSi(toSi(hi, cur.unit, field.si_unit), field.si_unit, nextUnit));
            }
          }
        }
      }
      return {
        ...prev,
        [field.name]: {
          ...cur,
          unit: nextUnit,
          scalar: nextScalar,
          rangeMin: nextMin,
          rangeMax: nextMax,
        },
      };
    });
  };

  const handleFormSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);
    const payload: Record<string, unknown> = {};

    try {
      for (const f of fields) {
        if (f.derived_by_rule) {
          // Derived fields are single-authority (updated via simulation or Pin Override, never dual-authored)
          continue;
        }
        const d = drafts[f.name];
        if (!d) continue;
        const existingPv = initialProperties?.[f.name];
        if (existingPv?.epistemic_state === "pinned") {
          // Preserve pinned property untouched unless unpinned explicitly
          continue;
        }

        const effectivelyRequired = f.required && !allowProgressiveUnknown;
        if (d.isUnknown) {
          if (effectivelyRequired) {
            throw new Error(`Required field '${f.label}' cannot be left Unknown.`);
          }
          payload[f.name] = null;
          continue;
        }

        if (f.field_type === "float" || f.field_type === "int") {
          if (d.scalar.trim() === "") {
            if (effectivelyRequired) throw new Error(`Enter a value for '${f.label}'.`);
            payload[f.name] = null;
            continue;
          }
          const num = f.field_type === "int" ? parseInt(d.scalar, 10) : Number(d.scalar);
          if (!Number.isFinite(num)) throw new Error(`Invalid number for '${f.label}'.`);
          if (f.si_unit && d.unit && d.unit !== f.si_unit) {
            payload[f.name] = { value: num, unit: d.unit };
          } else {
            payload[f.name] = num;
          }
        } else if (f.field_type === "string" || f.field_type === "enum") {
          if (f.field_type === "string" && d.scalar.trim() === "" && effectivelyRequired) {
            throw new Error(`Enter a value for '${f.label}'.`);
          }
          payload[f.name] = d.scalar;
        } else if (f.field_type === "bool") {
          payload[f.name] = d.boolVal;
        } else if (f.field_type === "range_float") {
          if (d.rangeMin.trim() === "" || d.rangeMax.trim() === "") {
            if (effectivelyRequired) throw new Error(`Enter min and max for '${f.label}'.`);
            payload[f.name] = null;
            continue;
          }
          let lo = Number(d.rangeMin);
          let hi = Number(d.rangeMax);
          if (!Number.isFinite(lo) || !Number.isFinite(hi)) {
            throw new Error(`Invalid range numbers for '${f.label}'.`);
          }
          if (f.si_unit && d.unit && d.unit !== f.si_unit) {
            lo = toSi(lo, d.unit, f.si_unit);
            hi = toSi(hi, d.unit, f.si_unit);
          }
          payload[f.name] = { min: lo, max: hi };
        } else if (f.field_type === "season_list" || f.field_type === "json") {
          if (d.jsonText.trim() === "") {
            payload[f.name] = null;
          } else {
            payload[f.name] = JSON.parse(d.jsonText);
          }
        }
      }

      setSubmitting(true);
      await onSubmit(payload);
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handlePinClick = async (f: FieldSpec) => {
    if (!onPinProperty) return;
    const raw = (pinInputs[f.name] ?? "").trim();
    if (!raw) {
      setLocalError(`Enter an override value before pinning '${f.label}'.`);
      return;
    }
    try {
      setLocalError(null);
      const unit = drafts[f.name]?.unit ?? f.si_unit;
      let parsed: unknown = raw;
      if (f.field_type === "float") parsed = Number(raw);
      else if (f.field_type === "int") parsed = parseInt(raw, 10);
      else if (f.field_type === "bool") parsed = raw === "true";
      else if (f.field_type === "season_list" || f.field_type === "json" || f.field_type === "range_float") {
        parsed = JSON.parse(raw);
      }
      await onPinProperty(
        f.name,
        parsed,
        f.field_type === "float" || f.field_type === "int" ? unit : null,
      );
      setPinInputs((p) => ({ ...p, [f.name]: "" }));
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <form onSubmit={handleFormSubmit} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {localError && <div className="error-banner">{localError}</div>}
      {extraHeaderFields}

      {fields.map((f) => {
        const d =
          drafts[f.name] ??
          buildInitialDrafts([f], initialProperties, allowProgressiveUnknown)[f.name];
        const pv = initialProperties?.[f.name];
        const state: EpistemicState = pv?.epistemic_state ?? (d.isUnknown ? "unknown" : "authored");
        const compatibleUnits = getCompatibleUnits(f.si_unit);
        const activeUnit = d.unit ?? f.si_unit;

        const minHint =
          f.min_value !== null && f.si_unit && activeUnit
            ? formatUnitNumber(fromSi(f.min_value, f.si_unit, activeUnit))
            : f.min_value;
        const maxHint =
          f.max_value !== null && f.si_unit && activeUnit
            ? formatUnitNumber(fromSi(f.max_value, f.si_unit, activeUnit))
            : f.max_value;

        return (
          <div
            key={f.name}
            className="property-card"
            data-testid={`${testIdPrefix}-card-${f.name}`}
          >
            <div className="inline-row">
              <label style={{ fontWeight: 500, fontSize: 12 }}>
                {f.label} {f.required && !allowProgressiveUnknown ? "*" : ""}
              </label>
              <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                {compatibleUnits.length > 1 && (
                  <select
                    aria-label={`${f.label} unit`}
                    value={activeUnit ?? ""}
                    onChange={(e) => handleUnitChange(f, e.target.value)}
                    style={{ padding: "2px 6px", fontSize: 11 }}
                  >
                    {compatibleUnits.map((u) => (
                      <option key={u} value={u}>
                        {u} {u === f.si_unit ? "(SI)" : ""}
                      </option>
                    ))}
                  </select>
                )}
                {compatibleUnits.length <= 1 && f.si_unit && (
                  <span className="muted mono" style={{ fontSize: 10 }}>
                    {f.si_unit}
                  </span>
                )}
                <span className={`badge badge-${state}`} data-testid={`${testIdPrefix}-badge-${f.name}`}>
                  {state}
                </span>
              </div>
            </div>

            {f.derived_by_rule ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <div className="inline-row">
                  <div className="muted" style={{ fontSize: 11 }}>
                    Derived by <span className="mono">{f.derived_by_rule}</span>:
                  </div>
                  {onExplainProperty && (
                    <button
                      type="button"
                      data-testid={`${testIdPrefix}-explain-btn-${f.name}`}
                      onClick={() => void onExplainProperty(f.name)}
                      style={{ padding: "2px 7px", fontSize: 11 }}
                    >
                      Explain
                    </button>
                  )}
                </div>
                <div className="mono" style={{ fontSize: 12 }}>
                  Effective: {formatProvenanceReadout(f, pv?.value ?? null, activeUnit)}
                </div>
                {(state === "pinned" || (pv?.simulated_value !== null && pv?.simulated_value !== undefined)) && (
                  <div className="muted mono" style={{ fontSize: 11 }}>
                    Simulated: {formatProvenanceReadout(f, pv?.simulated_value ?? null, activeUnit)}
                  </div>
                )}

                {onPinProperty && (
                  <div className="inline-row" style={{ marginTop: 2 }}>
                    <input
                      data-testid={`${testIdPrefix}-pin-input-${f.name}`}
                      placeholder={
                        f.field_type === "season_list" || f.field_type === "json"
                          ? "Override JSON..."
                          : `Pin override (${activeUnit ?? f.field_type})...`
                      }
                      value={pinInputs[f.name] ?? ""}
                      onChange={(e) => setPinInputs((p) => ({ ...p, [f.name]: e.target.value }))}
                      style={{ flex: 1 }}
                    />
                    <button
                      type="button"
                      data-testid={`${testIdPrefix}-pin-btn-${f.name}`}
                      onClick={() => void handlePinClick(f)}
                    >
                      Pin
                    </button>
                    {state === "pinned" && onUnpinProperty && (
                      <button
                        type="button"
                        data-testid={`${testIdPrefix}-unpin-btn-${f.name}`}
                        onClick={() => void onUnpinProperty(f.name)}
                      >
                        Unpin
                      </button>
                    )}
                  </div>
                )}
              </div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {(!f.required || allowProgressiveUnknown) && (
                  <label className="muted" style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11 }}>
                    <input
                      type="checkbox"
                      data-testid={`${testIdPrefix}-known-toggle-${f.name}`}
                      checked={!d.isUnknown}
                      onChange={(e) =>
                        setDrafts((prev) => ({
                          ...prev,
                          [f.name]: { ...d, isUnknown: !e.target.checked },
                        }))
                      }
                    />
                    <span>{d.isUnknown ? "Unauthored (Unknown) — check to author" : "Authored"}</span>
                  </label>
                )}

                {!d.isUnknown && (
                  <>
                    {(f.field_type === "float" || f.field_type === "int") && (
                      <input
                        data-testid={`${testIdPrefix}-input-${f.name}`}
                        type="number"
                        step={f.field_type === "int" ? "1" : "any"}
                        value={d.scalar}
                        placeholder={
                          minHint !== null || maxHint !== null
                            ? `[${minHint ?? "-∞"} .. ${maxHint ?? "+∞"}]`
                            : ""
                        }
                        onChange={(e) =>
                          setDrafts((prev) => ({
                            ...prev,
                            [f.name]: { ...d, isUnknown: false, scalar: e.target.value },
                          }))
                        }
                      />
                    )}

                    {f.field_type === "string" && (
                      <input
                        data-testid={`${testIdPrefix}-input-${f.name}`}
                        type="text"
                        value={d.scalar}
                        onChange={(e) =>
                          setDrafts((prev) => ({
                            ...prev,
                            [f.name]: { ...d, isUnknown: false, scalar: e.target.value },
                          }))
                        }
                      />
                    )}

                    {f.field_type === "enum" && (
                      <select
                        data-testid={`${testIdPrefix}-input-${f.name}`}
                        value={d.scalar}
                        onChange={(e) =>
                          setDrafts((prev) => ({
                            ...prev,
                            [f.name]: { ...d, isUnknown: false, scalar: e.target.value },
                          }))
                        }
                      >
                        {(f.enum_values ?? []).map((opt) => (
                          <option key={opt} value={opt}>
                            {opt}
                          </option>
                        ))}
                      </select>
                    )}

                    {f.field_type === "bool" && (
                      <select
                        data-testid={`${testIdPrefix}-input-${f.name}`}
                        value={d.boolVal ? "true" : "false"}
                        onChange={(e) =>
                          setDrafts((prev) => ({
                            ...prev,
                            [f.name]: { ...d, isUnknown: false, boolVal: e.target.value === "true" },
                          }))
                        }
                      >
                        <option value="true">True</option>
                        <option value="false">False</option>
                      </select>
                    )}

                    {f.field_type === "range_float" && (
                      <div className="inline-row">
                        <input
                          data-testid={`${testIdPrefix}-min-${f.name}`}
                          type="number"
                          step="any"
                          placeholder={`Min (${minHint ?? ""})`}
                          value={d.rangeMin}
                          onChange={(e) =>
                            setDrafts((prev) => ({
                              ...prev,
                              [f.name]: { ...d, isUnknown: false, rangeMin: e.target.value },
                            }))
                          }
                          style={{ width: "50%" }}
                        />
                        <input
                          data-testid={`${testIdPrefix}-max-${f.name}`}
                          type="number"
                          step="any"
                          placeholder={`Max (${maxHint ?? ""})`}
                          value={d.rangeMax}
                          onChange={(e) =>
                            setDrafts((prev) => ({
                              ...prev,
                              [f.name]: { ...d, isUnknown: false, rangeMax: e.target.value },
                            }))
                          }
                          style={{ width: "50%" }}
                        />
                      </div>
                    )}

                    {(f.field_type === "season_list" || f.field_type === "json") && (
                      <textarea
                        data-testid={`${testIdPrefix}-input-${f.name}`}
                        rows={4}
                        className="mono"
                        value={d.jsonText}
                        onChange={(e) =>
                          setDrafts((prev) => ({
                            ...prev,
                            [f.name]: { ...d, isUnknown: false, jsonText: e.target.value },
                          }))
                        }
                      />
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        );
      })}

      {shouldShowFormSubmitButton(fields, Boolean(extraHeaderFields)) && (
        <button
          type="submit"
          className="primary"
          disabled={submitting}
          data-testid={`${testIdPrefix}-submit`}
        >
          {submitting ? "Saving..." : submitLabel}
        </button>
      )}
    </form>
  );
};
