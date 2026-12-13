import { describe, expect, it } from "vitest";
import type { FieldSpec } from "../api";
import { buildInitialDrafts, shouldShowFormSubmitButton } from "./ArchetypePropertyForm";

const sampleFields: FieldSpec[] = [
  {
    name: "max_height_m",
    label: "Maximum Height",
    description: "",
    field_type: "float",
    required: true,
    si_unit: "m",
    display_unit: "cm",
    min_value: 0.01,
    max_value: 150.0,
    enum_values: null,
    derived_by_rule: null,
  },
  {
    name: "soil_moisture_range",
    label: "Preferred Soil Moisture",
    description: "",
    field_type: "range_float",
    required: false,
    si_unit: "fraction",
    display_unit: "%",
    min_value: 0,
    max_value: 1,
    enum_values: null,
    derived_by_rule: null,
  },
];

describe("buildInitialDrafts", () => {
  it("opens required fields immediately with empty inputs while keeping optional fields unknown", () => {
    const drafts = buildInitialDrafts(sampleFields, undefined, false);
    expect(drafts.max_height_m.isUnknown).toBe(false);
    expect(drafts.max_height_m.scalar).toBe("");
    expect(drafts.max_height_m.unit).toBe("cm");

    expect(drafts.soil_moisture_range.isUnknown).toBe(true);
    expect(drafts.soil_moisture_range.rangeMin).toBe("");
    expect(drafts.soil_moisture_range.rangeMax).toBe("");
  });

  it("keeps fields unknown when allowProgressiveUnknown is enabled (singleton progressive authoring)", () => {
    const drafts = buildInitialDrafts(sampleFields, undefined, true);
    expect(drafts.max_height_m.isUnknown).toBe(true);
    expect(drafts.soil_moisture_range.isUnknown).toBe(true);
  });

  it("renders submit button when extraHeaderFields exist even if all schema fields are derived", () => {
    const derivedOnly: FieldSpec[] = [
      {
        name: "habitat_suitability",
        label: "Habitat Suitability",
        description: "",
        field_type: "float",
        required: false,
        si_unit: "1",
        display_unit: null,
        min_value: 0,
        max_value: 1,
        enum_values: null,
        derived_by_rule: "eco.plant_instance_check",
      },
    ];
    expect(shouldShowFormSubmitButton(derivedOnly, false)).toBe(false);
    expect(shouldShowFormSubmitButton(derivedOnly, true)).toBe(true);
  });
});
