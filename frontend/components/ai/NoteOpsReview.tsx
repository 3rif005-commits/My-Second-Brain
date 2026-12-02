"use client";

// Under a chat answer that changed the open note: each change, with Undo (lib/noteOps.ts).
// There is nothing to accept: going on keeps the changes (2026-12-02: a Keep click under
// every change). A change that failed is told by its step above, with the reason.
import { Undo2 } from "lucide-react";
import { noteOpsFor } from "@/lib/noteOps";

type Op = { id: string; noteId: string; summary: string; state: "applied" | "kept" | "undone" | "failed"; error?: string };

const btn = "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-gray-500 hover:bg-surface-hover";

export function NoteOpsReview({ ops }: { ops: Op[] }) {
  const done = ops.filter((o) => o.state !== "failed" || o.error);
  const live = ops.filter((o) => o.state === "applied" || o.state === "kept");
  const undo = (o: Op) => noteOpsFor(o.noteId)?.undo(o.id);
  const shown = done.filter((o) => o.state !== "failed");
  if (!shown.length) return null;
  return (
    <div className="mt-1.5 space-y-0.5 text-[11.5px]" data-testid="note-ops">
      {shown.map((o) => (
        <div key={o.id} className="flex flex-wrap items-center gap-1.5">
          <span className={o.state === "undone" ? "text-gray-400 line-through" : "text-emerald-700 dark:text-emerald-400"}>
            {o.state === "undone" ? "" : "✓ "}{o.summary}
          </span>
          {o.state !== "undone" && (
            <button type="button" className={btn} onClick={() => undo(o)}><Undo2 size={11} /> Undo</button>
          )}
          {o.state === "undone" && <span className="text-gray-400">undone</span>}
        </div>
      ))}
      {live.length > 1 && (
        <button type="button" className={btn} onClick={() => [...live].reverse().forEach(undo)}>
          <Undo2 size={11} /> Undo all
        </button>
      )}
    </div>
  );
}
