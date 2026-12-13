import React, { useEffect, useMemo, useState } from "react";
import {
  type DefinitionRecord,
  type InstanceRecord,
  type NoteAttachment,
  type NoteRecord,
  type RegisteredArchetype,
  api,
} from "../api";

interface NotesWorkspaceProps {
  worldId: string;
  worldName: string;
  archetypes: RegisteredArchetype[];
  definitions: DefinitionRecord[];
  instances: InstanceRecord[];
  notes: NoteRecord[];
  filterTarget?: { targetKind: string; targetId: string } | null;
  onClearFilterTarget: () => void;
  onRefresh: () => Promise<void>;
  onNavigateAttachment: (att: NoteAttachment) => void;
}

export const NotesWorkspace: React.FC<NotesWorkspaceProps> = ({
  worldId,
  worldName,
  archetypes,
  definitions,
  instances,
  notes,
  filterTarget,
  onClearFilterTarget,
  onRefresh,
  onNavigateAttachment,
}) => {
  const [tagFilter, setTagFilter] = useState<string>("");
  const [selectedNoteId, setSelectedNoteId] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [bodyMd, setBodyMd] = useState("");
  const [tagsText, setTagsText] = useState("open-question");
  const [attachments, setAttachments] = useState<NoteAttachment[]>([
    { target_kind: "world", target_id: worldId },
  ]);
  const [newAttKind, setNewAttKind] = useState<NoteAttachment["target_kind"]>("instance");
  const [newAttId, setNewAttId] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const allTags = useMemo(() => {
    const s = new Set<string>(["open-question", "canon"]);
    for (const n of notes) {
      for (const t of n.tags) s.add(t);
    }
    return [...s];
  }, [notes]);

  const filteredNotes = useMemo(() => {
    return notes.filter((n) => {
      if (tagFilter && !n.tags.includes(tagFilter)) return false;
      if (
        filterTarget &&
        !n.attachments.some(
          (a) =>
            a.target_kind === filterTarget.targetKind && a.target_id === filterTarget.targetId,
        )
      ) {
        return false;
      }
      return true;
    });
  }, [notes, tagFilter, filterTarget]);

  const startNewNote = () => {
    setSelectedNoteId(null);
    setTitle("");
    setBodyMd("");
    setTagsText("open-question");
    if (filterTarget) {
      setAttachments([
        {
          target_kind: filterTarget.targetKind as NoteAttachment["target_kind"],
          target_id: filterTarget.targetId,
        },
      ]);
    } else {
      setAttachments([{ target_kind: "world", target_id: worldId }]);
    }
  };

  useEffect(() => {
    if (!selectedNoteId) return;
    const found = notes.find((n) => n.note_id === selectedNoteId);
    if (found) {
      setTitle(found.title);
      setBodyMd(found.body_md);
      setTagsText(found.tags.join(", "));
      setAttachments(found.attachments);
    }
  }, [selectedNoteId, notes]);

  const handleSaveNote = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    const parsedTags = tagsText
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    try {
      setErrorMsg(null);
      const saved = await api.upsertNote(worldId, {
        note_id: selectedNoteId ?? undefined,
        title: title.trim(),
        body_md: bodyMd,
        tags: parsedTags,
        attachments,
      });
      await onRefresh();
      setSelectedNoteId(saved.note_id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const toggleQuickTag = (tag: string) => {
    const cur = tagsText
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    if (cur.includes(tag)) {
      setTagsText(cur.filter((t) => t !== tag).join(", "));
    } else {
      setTagsText([...cur, tag].join(", "));
    }
  };

  return (
    <div className="pane-grid-2" data-testid="notes-workspace">
      {/* LEFT: NOTES LIST & TAG FILTERS */}
      <div className="pane-col">
        <div className="inline-row">
          <h3 className="section-title">Notes & Open Questions ({filteredNotes.length})</h3>
          <button className="primary" data-testid="notes-new-btn" onClick={startNewNote}>
            + New Note
          </button>
        </div>

        {filterTarget && (
          <div className="inline-row property-card" style={{ flexDirection: "row" }}>
            <span className="mono" style={{ fontSize: 11 }}>
              Filtered to {filterTarget.targetKind}:{filterTarget.targetId}
            </span>
            <button onClick={onClearFilterTarget}>Clear</button>
          </div>
        )}

        <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
          <button className={tagFilter === "" ? "active" : ""} onClick={() => setTagFilter("")}>
            All
          </button>
          {allTags.map((t) => (
            <button
              key={t}
              data-testid={`notes-filter-tag-${t}`}
              className={tagFilter === t ? "active" : ""}
              onClick={() => setTagFilter(t)}
            >
              #{t}
            </button>
          ))}
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {filteredNotes.map((n) => (
            <button
              key={n.note_id}
              data-testid={`note-item-${n.title}`}
              className={`list-item-btn ${selectedNoteId === n.note_id ? "active" : ""}`}
              onClick={() => setSelectedNoteId(n.note_id)}
            >
              <strong>{n.title}</strong>
              <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                {n.tags.map((t) => (
                  <span
                    key={t}
                    className={`badge ${t === "open-question" ? "badge-pinned" : "badge-authored"}`}
                  >
                    #{t}
                  </span>
                ))}
              </div>
              <span className="muted" style={{ fontSize: 11 }}>
                {n.attachments.length} attachment(s)
              </span>
            </button>
          ))}
        </div>
      </div>

      {/* RIGHT: MARKDOWN NOTE & ATTACHMENTS EDITOR */}
      <div className="pane-col">
        {errorMsg && <div className="error-banner">{errorMsg}</div>}
        <form className="section-card" onSubmit={handleSaveNote}>
          <div className="inline-row">
            <h3 className="section-title">
              {selectedNoteId ? `Editing Note (${selectedNoteId})` : "Create Markdown Note"}
            </h3>
            {selectedNoteId && (
              <button
                type="button"
                onClick={async () => {
                  await api.deleteNote(worldId, selectedNoteId);
                  startNewNote();
                  await onRefresh();
                }}
              >
                Delete Note
              </button>
            )}
          </div>

          <div className="field-row">
            <label>Title *</label>
            <input
              data-testid="note-title-input"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Millpond Drainage Open Question"
              required
            />
          </div>

          <div className="field-row">
            <label>Tags (comma-separated)</label>
            <div className="inline-row">
              <input
                data-testid="note-tags-input"
                value={tagsText}
                onChange={(e) => setTagsText(e.target.value)}
                style={{ flex: 1 }}
              />
              <button type="button" onClick={() => toggleQuickTag("open-question")}>
                + open-question
              </button>
              <button type="button" onClick={() => toggleQuickTag("canon")}>
                + canon
              </button>
            </div>
          </div>

          <div className="field-row">
            <label>Markdown Body</label>
            <textarea
              data-testid="note-body-textarea"
              rows={9}
              className="mono"
              value={bodyMd}
              onChange={(e) => setBodyMd(e.target.value)}
              placeholder="Write world canon, hypotheses, or open questions in Markdown..."
            />
          </div>

          <div className="field-row">
            <label>Attached World References ({attachments.length})</label>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 4 }}>
              {attachments.map((att, idx) => (
                <span key={`${att.target_kind}:${att.target_id}:${idx}`} className="pill-link">
                  <span onClick={() => onNavigateAttachment(att)}>
                    {att.target_kind}:{att.target_id}
                  </span>
                  <strong
                    style={{ marginLeft: 4 }}
                    onClick={() => setAttachments((prev) => prev.filter((_, i) => i !== idx))}
                  >
                    ×
                  </strong>
                </span>
              ))}
            </div>

            <div className="inline-row">
              <select
                value={newAttKind}
                onChange={(e) => {
                  setNewAttKind(e.target.value as NoteAttachment["target_kind"]);
                  setNewAttId("");
                }}
              >
                <option value="world">World</option>
                <option value="archetype">Archetype</option>
                <option value="definition">Definition</option>
                <option value="instance">Instance</option>
              </select>

              <select
                value={newAttId}
                onChange={(e) => setNewAttId(e.target.value)}
                style={{ flex: 1 }}
              >
                <option value="">Select target to attach...</option>
                {newAttKind === "world" && <option value={worldId}>{worldName}</option>}
                {newAttKind === "archetype" &&
                  [...new Set(archetypes.map((a) => a.archetype_id))].map((aid) => (
                    <option key={aid} value={aid}>
                      {aid}
                    </option>
                  ))}
                {newAttKind === "definition" &&
                  [...new Set(definitions.map((d) => d.definition_id))].map((did) => {
                    const d = definitions.find((x) => x.definition_id === did)!;
                    return (
                      <option key={did} value={did}>
                        {d.name} ({did})
                      </option>
                    );
                  })}
                {newAttKind === "instance" &&
                  instances.map((i) => (
                    <option key={i.instance_id} value={i.instance_id}>
                      {i.name} ({i.instance_id})
                    </option>
                  ))}
              </select>

              <button
                type="button"
                onClick={() => {
                  const idToUse = newAttKind === "world" ? worldId : newAttId;
                  if (!idToUse) return;
                  if (
                    !attachments.some(
                      (a) => a.target_kind === newAttKind && a.target_id === idToUse,
                    )
                  ) {
                    setAttachments((prev) => [
                      ...prev,
                      { target_kind: newAttKind, target_id: idToUse },
                    ]);
                  }
                }}
              >
                Attach
              </button>
            </div>
          </div>

          <button type="submit" className="primary" data-testid="save-note-btn">
            Save Markdown Note
          </button>
        </form>
      </div>
    </div>
  );
};
