export interface WorldRecord {
  world_id: string;
  name: string;
  description: string;
  schema_format_version: number;
  chunk_size_m: number;
  prng_seed: number;
  parent_world_id: string | null;
  branched_from_event_seq: number | null;
  branched_from_snapshot_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorldClockState {
  world_id: string;
  current_tick: number;
  seconds_per_tick: number;
  is_paused: boolean;
  prng_seed: number;
  prng_step_counter: number;
  auto_snapshot_interval_ticks?: number | null;
  auto_snapshot_keep_recent?: number;
  auto_snapshot_keep_one_per_season?: boolean;
}

export interface CalendarReadout {
  current_tick: number;
  elapsed_seconds: number;
  epistemic_state: "unknown" | "derived";
  year: number | null;
  day_of_year: number | null;
  day_fraction: number | null;
  time_of_day_s: number | null;
  active_season_id: string | null;
  active_season_name: string | null;
}

export interface UndoState {
  world_id: string;
  undo_stack: number[];
  redo_stack: number[];
  last_event_seq: number;
  event_chain_sha256: string;
}

export type EpistemicState =
  | "unknown"
  | "authored"
  | "simulated"
  | "derived"
  | "constrained"
  | "pinned";

export interface ProvenanceValue {
  value: unknown;
  si_unit: string | null;
  epistemic_state: EpistemicState;
  simulated_value: unknown;
  producing_rule_id: string | null;
  producing_rule_version: string | null;
  constraint_note?: string | null;
}

export interface FieldSpec {
  name: string;
  label: string;
  field_type: "float" | "int" | "string" | "bool" | "enum" | "range_float" | "season_list" | "json";
  semantics?: string | null;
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
    roles?: string[];
    display_name: string;
    description: string;
    definition_fields: FieldSpec[];
    instance_fields: FieldSpec[];
    relationships?: Array<{
      name: string;
      semantics: string | null;
      description: string;
    }>;
    allowed_relationships: string[];
    geometry: {
      allowed_geometry_types: Array<"Point" | "LineString" | "Polygon">;
      geometry_required: boolean;
    };
  };
  spec_sha256: string;
  source_filename: string | null;
  registered_event_seq: number;
  registered_at: string;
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
  is_archived: boolean;
  bound_instance_count: number;
  created_event_seq: number;
  created_at: string;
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
  created_event_seq: number;
  updated_event_seq: number;
  distance_m?: number;
}

export interface RelationshipRecord {
  world_id: string;
  relationship_id: string;
  rel_type: string;
  source_kind: "world" | "definition" | "instance" | "rule";
  source_id: string;
  target_kind: "world" | "definition" | "instance" | "rule";
  target_id: string;
  properties: Record<string, unknown>;
  is_deleted?: boolean;
  created_event_seq: number;
  updated_event_seq: number;
}

export interface NoteAttachment {
  target_kind: "world" | "definition" | "instance" | "rule" | "archetype";
  target_id: string;
}

export interface NoteRecord {
  world_id: string;
  note_id: string;
  title: string;
  body_md: string;
  tags: string[];
  attachments: NoteAttachment[];
  created_event_seq: number;
  updated_event_seq: number;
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
  producing_rule_id?: string | null;
  producing_rule_version?: string | null;
  target_definition_id?: string | null;
  target_definition_version?: number | null;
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
      epistemic_state: "unknown" | "authored" | "simulated" | "derived" | "pinned";
      value: number | null;
      simulated_value: number | null;
      producing_rule_id?: string | null;
      cell: [number, number];
    }
  >;
  instances: InstanceRecord[];
}

export interface EventRecord {
  world_id: string;
  seq: number;
  event_id: string;
  command_type: string;
  actor_kind: "author" | "simulation" | "system";
  simulation_mode: "stateless_derived" | "stateful_tick" | null;
  world_tick: number;
  created_at: string;
  undoable: boolean;
  reverts_seq: number | null;
  reapplies_seq: number | null;
  affected_targets: string[];
  forward_payload: Record<string, unknown>;
  inverse_payload: Record<string, unknown> | null;
  event_sha256: string;
}

export interface AuthStatus {
  auth_enabled: boolean;
  authenticated: boolean;
  email: string | null;
  login_url: string | null;
  logout_url: string | null;
}

export interface AssistantStatus {
  configured: boolean;
  provider: string;
  model: string | null;
  available_models?: string[];
  message: string;
}

export interface ClarificationQuestion {
  id: string;
  question: string;
  why_it_matters: string;
  suggested_default: string;
}

export interface ClarificationAnswer {
  question_id: string;
  question: string;
  answer: string;
}

export type PreviewVisualKind =
  | "pasture"
  | "livestock"
  | "shelter"
  | "plant"
  | "water"
  | "terrain"
  | "other";

export interface CanonicalSummaryUpdate {
  section: "geography" | "environment" | "ecology" | "inhabitants" | "settlements" | "technology";
  summary_md: string;
}

export interface ProposedChange {
  ref: string | null;
  summary: string;
  command_type:
    | "RegisterArchetype"
    | "ActivateChunks"
    | "PaintTerrainRegion"
    | "CreateDefinition"
    | "UpdateDefinition"
    | "CreateInstance"
    | "UpdateInstance"
    | "UpsertSingletonInstance"
    | "CreateRelationship";
  payload: Record<string, unknown>;
  spatial_preview: PlanarGeometry | null;
  preview_label: string | null;
  preview_kind: PreviewVisualKind;
}

export interface ValidationIssue {
  step_index: number | null;
  message: string;
}

export interface EcologyProposal {
  world_id: string;
  base_event_seq: number;
  summary: string;
  affected_sections?: string[];
  changes: ProposedChange[];
  canonical_updates?: CanonicalSummaryUpdate[];
  assumptions: string[];
  questions: ClarificationQuestion[];
  limitations: string[];
  validation_issues: ValidationIssue[];
}

export interface SnapshotSummary {
  snapshot_id: string;
  label: string;
  description: string;
  event_seq: number;
  world_tick: number;
  is_auto?: boolean;
  season_key?: string | null;
  canonical_root_sha256: string;
  created_at: string;
}

export interface SnapshotWorldState {
  snapshot: SnapshotSummary;
  clock: WorldClockState;
  calendar: CalendarReadout;
  active_chunks: Array<[number, number]>;
  archetypes: RegisteredArchetype[];
  definitions: DefinitionRecord[];
  singletons: InstanceRecord[];
  instances: InstanceRecord[];
  relationships: RelationshipRecord[];
  layers: Array<{
    layer: RasterLayerRecord;
    chunks: Array<{ cx: number; cy: number; wsr1_b64: string }>;
  }>;
}

export interface RuleConfigRecord {
  world_id: string;
  rule_id: string;
  rule_version: string;
  enabled: boolean;
  parameters: Record<string, boolean | number | string>;
  updated_event_seq: number;
}

export interface ConsistencyWarning {
  warning_id: string;
  rule_id: string;
  severity: "info" | "warning" | "error";
  target_kind: string;
  target_id: string;
  x_m: number | null;
  y_m: number | null;
  code: string;
  message: string;
  details?: Record<string, unknown>;
}

export interface RuleParameterSpec {
  name: string;
  label: string;
  param_type: "float" | "int" | "bool" | "enum";
  default: boolean | number | string;
  si_unit: string | null;
  display_unit: string | null;
  min_value: number | null;
  max_value: number | null;
  enum_values: string[] | null;
  description: string;
}

export interface InputBindingStatus {
  kind: string;
  key: string;
  status: "bound" | "bound_unknown" | "optional_unbound" | "unbound";
  matched_sources: string[];
  message: string;
}

export interface RegisteredRulePlugin {
  rule_id: string;
  version: string;
  display_name: string;
  description: string;
  update_mode: "stateless_derived" | "stateful_tick";
  halo_meters: number;
  halo_param_name: string | null;
  effective_halo_meters: number;
  enabled: boolean;
  inputs: Array<{ kind: string; key: string; description?: string }>;
  outputs: Array<{
    kind: string;
    key: string;
    cell_size_m?: number | null;
    si_unit?: string | null;
    description?: string;
  }>;
  parameters: RuleParameterSpec[];
  resolved_parameters: Record<string, boolean | number | string>;
  input_bindings?: InputBindingStatus[];
  has_unbound_inputs?: boolean;
  dirty_chunks: Array<[number, number]>;
  dirty_chunk_count: number;
  needs_layer_sync?: boolean;
  needs_entity_evaluation: boolean;
  is_dirty: boolean;
  direct_upstream: string[];
  direct_downstream: string[];
  last_computed_event_seq: number | null;
}

export interface RulesOverviewResponse {
  registered_plugins: RegisteredRulePlugin[];
  dag: {
    topological_order: string[];
    edges: Array<[string, string]>;
    total_dirty_rules: number;
  };
  rule_configs: RuleConfigRecord[];
  warnings: ConsistencyWarning[];
}

export interface ExplainTrace {
  target: {
    target_kind: "raster_point" | "instance_property" | "singleton_field";
    layer_id: string | null;
    x_m: number | null;
    y_m: number | null;
    instance_id: string | null;
    field_name: string | null;
  };
  producing_rule_id: string;
  producing_rule_version: string;
  producing_rule_name: string;
  halo_meters: number;
  epistemic_state: EpistemicState;
  effective_value: unknown;
  si_unit: string | null;
  summary: string;
  inputs: Array<{
    name: string;
    source: string;
    epistemic_state: EpistemicState;
    value: unknown;
    si_unit: string | null;
    note: string;
  }>;
  parameters: Array<{
    name: string;
    label: string;
    value: boolean | number | string;
    si_unit: string | null;
    display_unit: string | null;
  }>;
  intermediate_terms: Array<{
    name: string;
    label: string;
    value: unknown;
    si_unit: string | null;
    formula: string;
  }>;
  pin_comparison: {
    is_pinned: boolean;
    effective_state: EpistemicState;
    effective_value: unknown;
    simulated_state: EpistemicState;
    simulated_value: unknown;
    pinned_value: unknown;
    si_unit: string | null;
  };
  downstream_dependents: string[];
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
      // ignore JSON parse error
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
    requestJson<{
      world: WorldRecord;
      clock: WorldClockState;
      calendar: CalendarReadout;
      undo_state: UndoState;
    }>(`/api/worlds/${worldId}`),
  stepClock: (worldId: string, ticks: number) =>
    requestJson<{ clock: WorldClockState; calendar: CalendarReadout }>(
      `/api/worlds/${worldId}/clock/step`,
      { method: "POST", body: JSON.stringify({ ticks }) },
    ),
  advanceClock: (
    worldId: string,
    payload: { ticks?: number; until?: "next_day" | "next_season" },
  ) =>
    requestJson<{
      advance: {
        world_id: string;
        start_tick: number;
        end_tick: number;
        advanced_ticks: number;
        proposal_count: number;
        auto_snapshots_created: number;
        calendar: CalendarReadout;
      };
      clock: WorldClockState;
      calendar: CalendarReadout;
      undo_state: UndoState;
    }>(`/api/worlds/${worldId}/clock/advance`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  configureClock: (
    worldId: string,
    payload: {
      seconds_per_tick?: number;
      is_paused?: boolean;
      auto_snapshot_interval_ticks?: number;
      clear_auto_snapshot_interval?: boolean;
      auto_snapshot_keep_recent?: number;
      auto_snapshot_keep_one_per_season?: boolean;
    },
  ) =>
    requestJson<{ clock: WorldClockState; calendar: CalendarReadout }>(
      `/api/worlds/${worldId}/clock`,
      { method: "PATCH", body: JSON.stringify(payload) },
    ),

  listArchetypes: (worldId: string) =>
    requestJson<RegisteredArchetype[]>(`/api/worlds/${worldId}/archetypes`),
  registerArchetype: (worldId: string, yamlContent: string) =>
    requestJson<RegisteredArchetype>(`/api/worlds/${worldId}/archetypes`, {
      method: "POST",
      body: JSON.stringify({ yaml_content: yamlContent }),
    }),

  listDefinitions: (worldId: string, includeArchived = true) =>
    requestJson<DefinitionRecord[]>(
      `/api/worlds/${worldId}/definitions?include_archived=${includeArchived}`,
    ),
  createDefinition: (
    worldId: string,
    payload: {
      definition_id?: string;
      archetype_id: string;
      archetype_version?: number;
      name: string;
      properties: Record<string, unknown>;
    },
  ) =>
    requestJson<DefinitionRecord>(`/api/worlds/${worldId}/definitions`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  createDefinitionVersion: (
    worldId: string,
    definitionId: string,
    payload: {
      archetype_version?: number;
      name?: string;
      properties: Record<string, unknown>;
    },
  ) =>
    requestJson<DefinitionRecord>(`/api/worlds/${worldId}/definitions/${definitionId}/versions`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  setDefinitionArchival: (
    worldId: string,
    definitionId: string,
    version: number,
    isArchived: boolean,
  ) =>
    requestJson<DefinitionRecord>(
      `/api/worlds/${worldId}/definitions/${definitionId}/versions/${version}/archival`,
      { method: "PATCH", body: JSON.stringify({ is_archived: isArchived }) },
    ),

  listSingletons: (worldId: string) =>
    requestJson<InstanceRecord[]>(`/api/worlds/${worldId}/singletons`),
  upsertSingleton: (
    worldId: string,
    archetypeId: string,
    payload: { archetype_version?: number; name?: string; properties: Record<string, unknown> },
  ) =>
    requestJson<InstanceRecord>(`/api/worlds/${worldId}/singletons/${archetypeId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  listInstances: (worldId: string) =>
    requestJson<InstanceRecord[]>(`/api/worlds/${worldId}/instances`),
  createInstance: (
    worldId: string,
    payload: {
      instance_id?: string;
      archetype_id?: string;
      archetype_version?: number;
      definition_id?: string;
      definition_version?: number;
      name: string;
      properties: Record<string, unknown>;
      geometry: PlanarGeometry | null;
    },
  ) =>
    requestJson<InstanceRecord>(`/api/worlds/${worldId}/instances`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateInstance: (
    worldId: string,
    instanceId: string,
    payload: {
      name?: string;
      properties?: Record<string, unknown>;
      geometry?: PlanarGeometry | null;
      clear_geometry?: boolean;
    },
  ) =>
    requestJson<InstanceRecord>(`/api/worlds/${worldId}/instances/${instanceId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteInstance: (worldId: string, instanceId: string) =>
    requestJson<{ event_seq: number }>(`/api/worlds/${worldId}/instances/${instanceId}`, {
      method: "DELETE",
    }),
  migrateInstance: (worldId: string, instanceId: string, targetDefinitionVersion: number) =>
    requestJson<InstanceRecord>(`/api/worlds/${worldId}/instances/${instanceId}/migrate`, {
      method: "POST",
      body: JSON.stringify({ target_definition_version: targetDefinitionVersion }),
    }),
  pinInstanceProperty: (
    worldId: string,
    instanceId: string,
    fieldName: string,
    pinnedValue: unknown,
    inputUnit?: string | null,
  ) =>
    requestJson<InstanceRecord>(`/api/worlds/${worldId}/instances/${instanceId}/pin`, {
      method: "POST",
      body: JSON.stringify({
        field_name: fieldName,
        pinned_value: pinnedValue,
        input_unit: inputUnit ?? null,
      }),
    }),
  unpinInstanceProperty: (worldId: string, instanceId: string, fieldName: string) =>
    requestJson<InstanceRecord>(`/api/worlds/${worldId}/instances/${instanceId}/unpin`, {
      method: "POST",
      body: JSON.stringify({ field_name: fieldName }),
    }),

  listRelationships: (worldId: string) =>
    requestJson<RelationshipRecord[]>(`/api/worlds/${worldId}/relationships`),
  createRelationship: (
    worldId: string,
    payload: {
      rel_type: string;
      source_kind: "world" | "definition" | "instance" | "rule";
      source_id: string;
      target_kind: "world" | "definition" | "instance" | "rule";
      target_id: string;
      properties?: Record<string, unknown>;
    },
  ) =>
    requestJson<RelationshipRecord>(`/api/worlds/${worldId}/relationships`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteRelationship: (worldId: string, relationshipId: string) =>
    requestJson<{ event_seq: number }>(`/api/worlds/${worldId}/relationships/${relationshipId}`, {
      method: "DELETE",
    }),

  listNotes: (worldId: string, params?: { tag?: string; target_kind?: string; target_id?: string }) => {
    const qs = new URLSearchParams();
    if (params?.tag) qs.set("tag", params.tag);
    if (params?.target_kind) qs.set("target_kind", params.target_kind);
    if (params?.target_id) qs.set("target_id", params.target_id);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<NoteRecord[]>(`/api/worlds/${worldId}/notes${suffix}`);
  },
  upsertNote: (
    worldId: string,
    payload: {
      note_id?: string;
      title: string;
      body_md: string;
      tags: string[];
      attachments: NoteAttachment[];
    },
  ) =>
    requestJson<NoteRecord>(`/api/worlds/${worldId}/notes`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteNote: (worldId: string, noteId: string) =>
    requestJson<{ event_seq: number }>(`/api/worlds/${worldId}/notes/${noteId}`, {
      method: "DELETE",
    }),

  getRulesOverview: (worldId: string) =>
    requestJson<RulesOverviewResponse>(`/api/worlds/${worldId}/rules`),
  updateRuleConfig: (
    worldId: string,
    ruleId: string,
    payload: { rule_version?: string; enabled: boolean; parameters: Record<string, unknown> },
  ) =>
    requestJson<RuleConfigRecord>(`/api/worlds/${worldId}/rules/${encodeURIComponent(ruleId)}/config`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  recalculateRules: (
    worldId: string,
    payload?: { only_dirty?: boolean; rule_ids?: string[] | null },
  ) =>
    requestJson<{ executed: Array<Record<string, unknown>>; warnings: ConsistencyWarning[] }>(
      `/api/worlds/${worldId}/rules/recalculate`,
      {
        method: "POST",
        body: JSON.stringify({
          only_dirty: payload?.only_dirty ?? true,
          rule_ids: payload?.rule_ids ?? null,
        }),
      },
    ),
  pinRasterCell: (
    worldId: string,
    layerId: string,
    payload: { x_m: number; y_m: number; pinned_value: number | null },
  ) =>
    requestJson<{ event_seq: number }>(
      `/api/worlds/${worldId}/spatial/layers/${encodeURIComponent(layerId)}/pin-cell`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),
  explainTarget: (
    worldId: string,
    params: {
      target_kind: "raster_point" | "instance_property" | "singleton_field";
      layer_id?: string;
      x_m?: number;
      y_m?: number;
      instance_id?: string;
      field_name?: string;
    },
  ) => {
    const qs = new URLSearchParams({ target_kind: params.target_kind });
    if (params.layer_id !== undefined) qs.set("layer_id", params.layer_id);
    if (params.x_m !== undefined) qs.set("x_m", String(params.x_m));
    if (params.y_m !== undefined) qs.set("y_m", String(params.y_m));
    if (params.instance_id !== undefined) qs.set("instance_id", params.instance_id);
    if (params.field_name !== undefined) qs.set("field_name", params.field_name);
    return requestJson<ExplainTrace>(`/api/worlds/${worldId}/explain?${qs.toString()}`);
  },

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

  getHistory: (worldId: string, actorKind?: "author" | "simulation" | "system") =>
    requestJson<{
      undo_state: UndoState;
      current_state_sha256: string;
      events: EventRecord[];
    }>(`/api/worlds/${worldId}/history${actorKind ? `?actor_kind=${actorKind}` : ""}`),
  undo: (worldId: string) =>
    requestJson<{ event_seq: number }>(`/api/worlds/${worldId}/history/undo`, { method: "POST" }),
  redo: (worldId: string) =>
    requestJson<{ event_seq: number }>(`/api/worlds/${worldId}/history/redo`, { method: "POST" }),

  listSnapshots: (worldId: string) =>
    requestJson<SnapshotSummary[]>(`/api/worlds/${worldId}/snapshots`),
  getSnapshotState: (worldId: string, snapshotId: string) =>
    requestJson<SnapshotWorldState>(`/api/worlds/${worldId}/snapshots/${snapshotId}/state`),
  createSnapshot: (worldId: string, payload: { label: string; description?: string }) =>
    requestJson<SnapshotSummary>(`/api/worlds/${worldId}/snapshots`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  restoreSnapshot: (worldId: string, snapshotId: string) =>
    requestJson<{ event_seq: number }>(`/api/worlds/${worldId}/snapshots/${snapshotId}/restore`, {
      method: "POST",
    }),
  branchWorldFromSnapshot: (
    worldId: string,
    snapshotId: string,
    payload: { new_world_name: string; description?: string },
  ) =>
    requestJson<WorldRecord>(`/api/worlds/${worldId}/snapshots/${snapshotId}/branch`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getAuthMe: () => requestJson<AuthStatus>("/api/auth/me"),
  getAssistantStatus: () => requestJson<AssistantStatus>("/api/assistant/status"),
  interpretEcology: (
    worldId: string,
    payload: {
      domain?: "world" | "ecology" | "geography";
      description: string;
      model?: string | null;
      spatial_context?: { geometry: PlanarGeometry; label?: string } | null;
      clarification_answers?: ClarificationAnswer[];
      refinement_instruction?: string | null;
      previous_proposal_summary?: string | null;
    },
  ) =>
    requestJson<EcologyProposal>(`/api/worlds/${worldId}/assistant/interpret`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  applyEcologyProposal: (
    worldId: string,
    payload: {
      domain?: "world" | "ecology" | "geography";
      description?: string | null;
      description_note_id?: string | null;
      label?: string;
      summary?: string;
      assumptions?: string[];
      canonical_updates?: CanonicalSummaryUpdate[];
      changes: ProposedChange[];
    },
  ) =>
    requestJson<{ event_seq: number; data: Record<string, unknown> }>(
      `/api/worlds/${worldId}/assistant/apply`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),
};
