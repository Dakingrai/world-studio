/**
 * Client-side visual presentation configuration for the M4a Rough 3D Viewer (ADR-006 §2.2).
 *
 * Maps existing roles, definitions, and plain descriptive fields to rough 3D shapes, dimensions,
 * and colors strictly on the client—never introducing engine FieldSemantics or ArchetypeRoles.
 */

export type RGBA = [number, number, number, number];

export interface MaterialVisualStyle {
  wallColor: RGBA;
  roofColor: RGBA;
  trimColor: RGBA;
}

export interface BuildingVisualDimensions {
  widthM: number;
  depthM: number;
  wallHeightM: number;
  roofHeightM: number;
}

export interface ViewerPresentationConfig {
  defaultVerticalExaggeration: number;
  defaultSaturation: number;
  defaultPainterlyFilter: boolean;
  walkingEyeHeightM: number;
  defaultRiverWidthM: number;
  riverSurfaceOffsetM: number;
  riverBedDepthFactor: number;
  riverBedMaxDepthM: number;
  riverBankBlendFactor: number;
  riverWaterColor: RGBA;
  unchartedGridColor: RGBA;
  materials: {
    wood: MaterialVisualStyle;
    stone: MaterialVisualStyle;
    defaultMaterial: MaterialVisualStyle;
  };
  buildings: {
    house: BuildingVisualDimensions;
    school: BuildingVisualDimensions;
    storage: BuildingVisualDimensions;
  };
  plants: {
    minCropStalkHeightM: number;
    maxCropStalkHeightM: number;
    cropRowSpacingM: number;
    wildTreeHeightM: number;
    wildTreeCrownRadiusM: number;
  };
  inhabitants: {
    minHeightM: number;
    maxHeightM: number;
    adultScaleAgeYr: number;
    coLocatedClusterSpacingM: number;
    dwellingClearanceM: number;
  };
  ambientFlora: {
    gridSpacingM: number;
    minSuitability: number;
    maxProbability: number;
    exclusionMarginM: number;
    treeHeightMinM: number;
    treeHeightMaxM: number;
  };
}

export const DEFAULT_VIEWER_CONFIG: ViewerPresentationConfig = {
  defaultVerticalExaggeration: 1.0,
  defaultSaturation: 1.15,
  defaultPainterlyFilter: true,
  walkingEyeHeightM: 1.78,
  defaultRiverWidthM: 12.0,
  riverSurfaceOffsetM: 0.25,
  riverBedDepthFactor: 0.16,
  riverBedMaxDepthM: 2.8,
  riverBankBlendFactor: 0.85,
  riverWaterColor: [0.16, 0.56, 0.74, 0.86],
  unchartedGridColor: [0.16, 0.19, 0.23, 1.0],
  materials: {
    wood: {
      wallColor: [0.58, 0.39, 0.23, 1.0],
      roofColor: [0.40, 0.26, 0.15, 1.0],
      trimColor: [0.74, 0.56, 0.36, 1.0],
    },
    stone: {
      wallColor: [0.64, 0.65, 0.67, 1.0],
      roofColor: [0.36, 0.41, 0.46, 1.0],
      trimColor: [0.80, 0.81, 0.83, 1.0],
    },
    defaultMaterial: {
      wallColor: [0.69, 0.62, 0.52, 1.0],
      roofColor: [0.45, 0.34, 0.26, 1.0],
      trimColor: [0.82, 0.76, 0.66, 1.0],
    },
  },
  buildings: {
    house: { widthM: 7.5, depthM: 6.0, wallHeightM: 3.4, roofHeightM: 2.1 },
    school: { widthM: 12.0, depthM: 8.5, wallHeightM: 4.2, roofHeightM: 2.6 },
    storage: { widthM: 9.0, depthM: 9.0, wallHeightM: 4.8, roofHeightM: 2.2 },
  },
  plants: {
    minCropStalkHeightM: 0.18,
    maxCropStalkHeightM: 1.85,
    cropRowSpacingM: 3.2,
    wildTreeHeightM: 8.5,
    wildTreeCrownRadiusM: 3.4,
  },
  inhabitants: {
    minHeightM: 1.05,
    maxHeightM: 1.78,
    adultScaleAgeYr: 17.0,
    coLocatedClusterSpacingM: 2.1,
    dwellingClearanceM: 2.2,
  },
  ambientFlora: {
    gridSpacingM: 16.0,
    minSuitability: 0.42,
    maxProbability: 0.48,
    exclusionMarginM: 4.0,
    treeHeightMinM: 4.2,
    treeHeightMaxM: 7.8,
  },
};

export function resolveMaterialStyle(
  materialHint: string | null,
  cfg: ViewerPresentationConfig = DEFAULT_VIEWER_CONFIG,
): MaterialVisualStyle {
  if (!materialHint) return cfg.materials.defaultMaterial;
  const norm = materialHint.toLowerCase();
  if (norm.includes("stone") || norm.includes("mason") || norm.includes("rock")) {
    return cfg.materials.stone;
  }
  if (norm.includes("wood") || norm.includes("timber") || norm.includes("lumber")) {
    return cfg.materials.wood;
  }
  return cfg.materials.defaultMaterial;
}

export function terrainSurfaceColor(
  elevationM: number,
  soilMoisture: number | null,
  showMoistureOverlay: boolean,
): RGBA {
  // Base elevation relief tint
  const elevNorm = Math.max(0, Math.min(1, elevationM / 140.0));
  const baseR = 0.36 + 0.30 * elevNorm;
  const baseG = 0.48 - 0.08 * elevNorm;
  const baseB = 0.28 + 0.06 * elevNorm;

  if (!showMoistureOverlay || soilMoisture === null || !Number.isFinite(soilMoisture)) {
    return [baseR, baseG, baseB, 1.0];
  }

  const m = Math.max(0, Math.min(1, soilMoisture));
  // Dry (< 0.3): warm dry savanna ochre; Moist (0.4..0.75): lush floodplain green; Saturated (> 0.8): deep riparian green-teal
  let wetR: number;
  let wetG: number;
  let wetB: number;
  if (m < 0.35) {
    const t = m / 0.35;
    wetR = 0.66 - 0.24 * t;
    wetG = 0.52 + 0.06 * t;
    wetB = 0.27 - 0.02 * t;
  } else if (m < 0.78) {
    const t = (m - 0.35) / 0.43;
    wetR = 0.42 - 0.16 * t;
    wetG = 0.58 + 0.07 * t;
    wetB = 0.25 + 0.08 * t;
  } else {
    const t = (m - 0.78) / 0.22;
    wetR = 0.26 - 0.06 * t;
    wetG = 0.65 - 0.07 * t;
    wetB = 0.33 + 0.14 * t;
  }

  return [
    0.25 * baseR + 0.75 * wetR,
    0.25 * baseG + 0.75 * wetG,
    0.25 * baseB + 0.75 * wetB,
    1.0,
  ];
}

export function cropCanopyColor(progress: number, health: number, ripeYieldKg: number): RGBA {
  const h = Math.max(0, Math.min(1, health));
  const p = Math.max(0, Math.min(1, progress));
  const isRipe = ripeYieldKg > 1e-3 || p >= 0.99;

  // Healthy target: fresh sprout lime -> deep lush green -> ripe golden amber
  let r: number;
  let g: number;
  let b: number;
  if (isRipe) {
    r = 0.86;
    g = 0.73;
    b = 0.22;
  } else {
    r = 0.24 + 0.12 * p;
    g = 0.62 + 0.14 * p;
    b = 0.20;
  }

  // Blend toward drought-stressed dry ochre when health < 1.0
  const stress = 1.0 - h;
  return [
    r * (1 - 0.65 * stress) + 0.68 * (0.65 * stress),
    g * (1 - 0.65 * stress) + 0.49 * (0.65 * stress),
    b * (1 - 0.65 * stress) + 0.24 * (0.65 * stress),
    1.0,
  ];
}
