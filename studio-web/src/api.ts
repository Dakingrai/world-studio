export interface WorldRecord {
  world_id: string;
  name: string;
  description: string;
  schema_format_version: number;
  chunk_size_m: number;
  prng_seed: number;
  created_at: string;
  updated_at: string;
}

export interface UndoState {
  world_id: string;
  undo_stack: number[];
  redo_stack: number[];
  last_event_seq: number;
}

export interface FieldSpec {
  name: string;
  label: string;
  field_type: "float" | "int" | "string" | "bool" | "enum" | "range_float" | "season_list" | "json";
  si_unit: string | null;
  display_unit: string | null;
  min_value: number | null;
  max_value: number | null;
  enum_values: string[] | null;
  derived_by_rule: string | null;
  required: boolean;
  description: string;
}

export interface RegisteredArchetype {
  world_id: string;
  archetype_id: string;
  archetype_version: number;
  spec: {
    archetype_id: string;
    kind: "entity_pair" | "standalone_definition" | "instance_only" | "singleton";
    display_name: string;
    description: string;
    definition_fields: FieldSpec[];
    instance_fields: FieldSpec[];
    allowed_relationships: string[];
    geometry: {
      allowed_geometry_types: Array<"Point" | "LineString" | "Polygon">;
      geometry_required: boolean;
    };
  };
  spec_sha256: string;
}

export interface DefinitionRecord {
  world_id: string;
  definition_id: string;
  definition_version: number;
  archetype_id: string;
  archetype_version: number;
  name: string;
  slug: string;
  properties: Record<string, ProvenanceValue>;
}

export interface ProvenanceValue {
  value: unknown;
  si_unit: string | null;
  epistemic_state: "unknown" | "authored" | "derived" | "constrained" | "pinned";
  simulated_value: unknown;
  producing_rule_id: string | null;
  producing_rule_version: string | null;
}

export interface PlanarGeometry {
  geometry_type: "Point" | "LineString" | "Polygon";
  coordinates: unknown;
  min_x?: number;
  min_y?: number;
  max_x?: number;
  max_y?: number;
}

export interface InstanceRecord {
  world_id: string;
  instance_id: string;
  archetype_id: string;
  archetype_version: number;
  definition_id: string | null;
  definition_version: number | null;
  is_singleton: boolean;
  name: string;
  properties: Record<string, ProvenanceValue>;
  geometry: PlanarGeometry | null;
  distance_m?: number;
}

export interface RasterLayerRecord {
  world_id: string;
  layer_id: string;
  name: string;
  kind: "authored" | "derived";
  cell_size_m: number;
  si_unit: string;
  value_min: number | null;
  value_max: number | null;
}

export interface PointInspectionResult {
  x_m: number;
  y_m: number;
  chunk: [number, number];
  is_chunk_active: boolean;
  rasters: Record<
    string,
    {
      layer_id: string;
      name: string;
      si_unit: string;
      epistemic_state: "unknown" | "authored" | "derived" | "pinned";
      value: number | null;
      simulated_value: number | null;
      cell: [number, number];
    }
  >;
  instances: InstanceRecord[];
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      // ignore JSON parse failure
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  listWorlds: () => requestJson<WorldRecord[]>("/api/worlds"),
  createWorld: (payload: { name: string; description?: string; chunk_size_m: number; prng_seed: number }) =>
    requestJson<WorldRecord>("/api/worlds", { method: "POST", body: JSON.stringify(payload) }),
  getWorldSummary: (worldId: string) =>
    requestJson<{ world: WorldRecord; undo_state: UndoState }>(`/api/worlds/${worldId}`),

  listArchetypes: (worldId: string) =>
    requestJson<RegisteredArchetype[]>(`/api/worlds/${worldId}/archetypes`),
  registerArchetype: (worldId: string, yamlContent: string) =>
    requestJson<RegisteredArchetype>(`/api/worlds/${worldId}/archetypes`, {
      method: "POST",
      body: JSON.stringify({ yaml_content: yamlContent }),
    }),

  listDefinitions: (worldId: string) =>
    requestJson<DefinitionRecord[]>(`/api/worlds/${worldId}/definitions`),

  listInstances: (worldId: string) =>
    requestJson<InstanceRecord[]>(`/api/worlds/${worldId}/instances`),
  createInstance: (
    worldId: string,
    payload: {
      archetype_id?: string;
      definition_id?: string;
      name: string;
      properties: Record<string, unknown>;
      geometry: PlanarGeometry | null;
    },
  ) =>
    requestJson<InstanceRecord>(`/api/worlds/${worldId}/instances`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getActiveChunks: (worldId: string) =>
    requestJson<{ chunk_size_m: number; active_chunks: Array<[number, number]> }>(
      `/api/worlds/${worldId}/spatial/chunks`,
    ),
  activateChunks: (worldId: string, chunks: Array<[number, number]>) =>
    requestJson<{ event_seq: number; active_chunks: Array<[number, number]> }>(
      `/api/worlds/${worldId}/spatial/chunks/activate`,
      { method: "POST", body: JSON.stringify({ chunks }) },
    ),

  listLayers: (worldId: string) =>
    requestJson<RasterLayerRecord[]>(`/api/worlds/${worldId}/spatial/layers`),
  createLayer: (
    worldId: string,
    payload: { layer_id: string; name: string; cell_size_m: number; si_unit: string },
  ) =>
    requestJson<RasterLayerRecord>(`/api/worlds/${worldId}/spatial/layers`, {
      method: "POST",
      body: JSON.stringify({ ...payload, kind: "authored" }),
    }),
  getLayerChunks: (worldId: string, layerId: string) =>
    requestJson<{ layer_id: string; chunks: Array<{ cx: number; cy: number; wsr1_b64: string }> }>(
      `/api/worlds/${worldId}/spatial/layers/${layerId}/chunks`,
    ),
  patchLayerChunks: (
    worldId: string,
    layerId: string,
    payload: {
      plane?: "authored" | "pin_override";
      brush_meta: Record<string, unknown>;
      chunks: Array<{ cx: number; cy: number; wsr1_b64: string | null }>;
    },
  ) =>
    requestJson<{ event_seq: number }>(`/api/worlds/${worldId}/spatial/layers/${layerId}/patch`, {
      method: "POST",
      body: JSON.stringify({ plane: "authored", ...payload }),
    }),

  inspectPoint: (worldId: string, xM: number, yM: number, hitRadiusM = 10.0) =>
    requestJson<PointInspectionResult>(
      `/api/worlds/${worldId}/spatial/inspect?x_m=${encodeURIComponent(xM)}&y_m=${encodeURIComponent(yM)}&hit_radius_m=${encodeURIComponent(hitRadiusM)}`,
    ),

  undo: (worldId: string) =>
    requestJson<{ event_seq: number }>(`/api/worlds/${worldId}/history/undo`, { method: "POST" }),
  redo: (worldId: string) =>
    requestJson<{ event_seq: number }>(`/api/worlds/${worldId}/history/redo`, { method: "POST" }),
};
