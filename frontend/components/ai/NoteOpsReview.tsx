"use client";

// Under a chat answer that changed the open note: each change, with Keep / Undo
// (lib/noteOps.ts). The change is already in the note, tinted; Keep clears the
// tint, Undo puts the note back for that one change.
import { Check, Undo2 } from "lucide-react";
import { noteOpsFor } from "@/lib/noteOps";

type Op = { id: string; noteId: string; summary: string; state: "applied" | "kept" | "undone" | "failed"; error?: string };

const btn = "inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-surface-hover";

export function NoteOpsReview({ ops }: { ops: Op[] }) {
  const open = ops.filter((o) => o.state === "applied");
  const act = (o: Op, how: "keep" | "undo") => {
    const h = noteOpsFor(o.noteId);
    if (h) h[how](o.id);
  };
  return (
    <div className="mt-1.5 space-y-1 text-[11.5px]" data-testid="note-ops">
      {ops.map((o) => (
        <div key={o.id} className="flex flex-wrap items-center gap-1.5">
          <span className={o.state === "failed" ? "text-red-500" : o.state === "undone"
            ? "text-gray-400 line-through" : o.state === "kept" ? "text-emerald-600" : "text-ink"}>
            {o.state === "kept" ? "✓ " : o.state === "failed" ? "✕ " : ""}{o.summary}
          </span>
          {o.state === "applied" && (
            <>
              <button type="button" className={`${btn} text-emerald-700`} onClick={() => act(o, "keep")}>
                <Check size={11} /> Keep
              </button>
              <button type="button" className={`${btn} text-gray-500`} onClick={() => act(o, "undo")}>
                <Undo2 size={11} /> Undo
              </button>
            </>
          )}
          {o.state === "undone" && <span className="text-gray-400">undone</span>}
          {o.error && <span className="text-red-500">{o.error}</span>}
        </div>
      ))}
      {open.length > 1 && (
        <div className="flex gap-1.5 pt-0.5">
          <button type="button" className={`${btn} text-emerald-700`} onClick={() => open.forEach((o) => act(o, "keep"))}>
            <Check size={11} /> Keep all
          </button>
          <button type="button" className={`${btn} text-gray-500`}
            onClick={() => [...open].reverse().forEach((o) => act(o, "undo"))}>
            <Undo2 size={11} /> Undo all
          </button>
        </div>
      )}
    </div>
  );
}
