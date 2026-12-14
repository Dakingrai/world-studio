import React, { useEffect, useState } from "react";
import {
  type AssistantStatus,
  type DefinitionRecord,
  type InstanceRecord,
  type NoteRecord,
  type RegisteredArchetype,
  api,
} from "../api";
import { CatalogWorkspace } from "./CatalogWorkspace";

interface AdministrationWorkspaceProps {
  worldId: string;
  archetypes: RegisteredArchetype[];
  definitions: DefinitionRecord[];
  singletons: InstanceRecord[];
  notes: NoteRecord[];
  onRefresh: () => Promise<void>;
  onJumpToNotes: (targetKind: string, targetId: string) => void;
}

/**
 * Thin relocation of platform-level technical controls:
 * YAML archetype registration, read-only schema/semantics inspection, and AI assistant status.
 */
export const AdministrationWorkspace: React.FC<AdministrationWorkspaceProps> = ({
  worldId,
  archetypes,
  definitions,
  singletons,
  notes,
  onRefresh,
  onJumpToNotes,
}) => {
  const [assistantStatus, setAssistantStatus] = useState<AssistantStatus | null>(null);

  useEffect(() => {
    let active = true;
    void api
      .getAssistantStatus()
      .then((st) => {
        if (active) setAssistantStatus(st);
      })
      .catch(() => {
        if (active) setAssistantStatus(null);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      <div
        className="inline-row"
        style={{
          padding: "12px 20px",
          borderBottom: "1px solid var(--border)",
          background: "var(--bg-surface)",
          flexWrap: "wrap",
          gap: 12,
        }}
        data-testid="administration-header"
      >
        <div>
          <strong style={{ fontSize: 15 }}>Administration — Schemas &amp; Platform Configuration</strong>
          <div className="muted" style={{ fontSize: 12 }}>
            Register YAML archetypes, inspect field semantics, and view AI assistant connectivity.
          </div>
        </div>
        {assistantStatus && (
          <div className="inline-row" style={{ gap: 8 }}>
            <span
              className={`badge ${assistantStatus.configured ? "badge-authored" : "badge-unknown"}`}
              data-testid="admin-assistant-status"
            >
              AI Assistant: {assistantStatus.configured ? assistantStatus.model ?? "Ready" : "Not configured"}
            </span>
          </div>
        )}
      </div>
      <div style={{ flex: 1, minHeight: 0, overflow: "hidden" }}>
        <CatalogWorkspace
          worldId={worldId}
          archetypes={archetypes}
          definitions={definitions}
          singletons={singletons}
          notes={notes}
          onRefresh={onRefresh}
          onJumpToNotes={onJumpToNotes}
        />
      </div>
    </div>
  );
};
