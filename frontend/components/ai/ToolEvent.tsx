"use client";

// One step the AI took, in words: what it did once it is done, what it is doing while it
// runs, and why when it could not (never just "denied": that told nobody anything).
import { useState } from "react";
import { Loader2 } from "lucide-react";

interface Props {
  tool: string;
  args: Record<string, unknown>;
  summary?: string;
  deniedReason?: string;
  /** The call is legal but waiting on the user — the assistant cannot grant
   * this itself, which is the whole point of the gate. */
  requiresApproval?: boolean;
  onApprove?: () => void;
  /** The answer it belongs to is still being written. */
  running?: boolean;
}

/** [icon, what it is doing] */
const TOOLS: Record<string, [string, string]> = {
  "brain.search_brain": ["🔍", "search your notes"],
  "brain.get_note":     ["📖", "read a note"],
  "brain.list_notes":   ["📚", "list your notes"],
  "brain.create_note":  ["✨", "create a note"],
  "brain.update_note":  ["✏️", "update a note"],
  "brain.delete_note":  ["🗑️", "delete a note"],
  "brain.link_notes":   ["🔗", "link notes"],
  "brain.set_mastery":  ["🎯", "set mastery"],
  "brain.get_backlinks":["🪞", "read backlinks"],
  "memory.remember":    ["🧠", "remember"],      // About you (Settings → About you)
  "web.search_web":     ["🌐", "search the web"],   // HACKATHON-TAVILY: web research (Tavily)
  "skill.load":         ["📐", "read its instructions"],
  // The open note, block by block (lib/noteOps.ts)
  "note.read":          ["👁️", "read the note"],
  "note.insert":        ["➕", "add to the note"],
  "note.replace":       ["✏️", "rewrite in the note"],
  "note.delete":        ["➖", "remove from the note"],
  "note.move":          ["↕️", "move in the note"],
  "note.format":        ["🎨", "format the note"],
  "note.text":          ["🔤", "change words in the note"],
  "note.table":         ["▦", "change a table"],
  "note.wrap":          ["🗂️", "put blocks in a box"],
  "note.page":          ["🏷️", "rename the note"],
  "note.undo":          ["↩️", "take a change back"],
  "note.insert_live":   ["📈", "add a live block"],
  // Its study guide or worksheet, written by the note's own writer
  "guide.write":        ["📖", "write the study guide"],
  "guide.restore":      ["↩️", "put a version back"],
  "worksheet.solve":    ["✏️", "solve in the note"],
  "worksheet.check":    ["🛡️", "check answers"],
  "worksheet.restore":  ["↩️", "put a version back"],
  // Its sources
  "workspace.read_pages": ["📄", "read the source's pages"],
  "workspace.search":     ["🔍", "search the sources"],
  "workspace.find_elements": ["🔍", "look for figures, tables and formulas"],
  "workspace.look_at":    ["👁️", "look at a picture"],
  "workspace.run_job":    ["⚙️", "run a job"],
};

export function ToolEvent({ tool, args, summary, deniedReason,
                            requiresApproval, onApprove, running }: Props) {
  const [open, setOpen] = useState(false);
  const [sent, setSent] = useState(false);
  const mcp = tool.startsWith("mcp.");
  const [icon, doing] = TOOLS[tool] ?? [mcp ? "🔌" : "🛠️", ""];
  // mcp.<server>.<tool> reads "server · tool"; brain.<tool> reads "tool".
  const parts = tool.split(".").slice(1);
  const label = doing || (mcp && parts.length > 1
    ? `${parts[0]} · ${parts.slice(1).join(".")}`
    : parts.join(".")).replace(/_/g, " ");
  const pending = requiresApproval && !sent;
  const working = running && summary === undefined && !deniedReason;

  return (
    <div className="-my-2.5 pl-[30px]">
      <button
        onClick={() => setOpen((v) => !v)}
        className={`flex max-w-full items-start gap-2 rounded-md px-2 py-1 text-left text-xs transition-colors ${
          pending
            ? "bg-amber-50 dark:bg-amber-900/20 text-amber-800 dark:text-amber-200 hover:bg-amber-100"
            : deniedReason
              ? "bg-amber-50/60 dark:bg-amber-900/10 text-amber-800 dark:text-amber-200 hover:bg-amber-100"
              : "text-ink-tertiary hover:bg-surface-hover"
        }`}
      >
        <span className="shrink-0">{icon}</span>
        <span className="min-w-0">
          <span>{label}</span>
          {summary && <span className="text-ink-tertiary">{` — ${summary}`}</span>}
          {deniedReason && <span>{pending ? " · needs your OK" : ` · not done: ${deniedReason.slice(0, 180)}`}</span>}
        </span>
        {working && <Loader2 size={11} className="mt-0.5 shrink-0 animate-spin" />}
        <span className="shrink-0 text-ink-disabled">{open ? "▾" : "▸"}</span>
      </button>

      {pending && (
        <div className="mt-1 ml-6 flex items-center gap-2 text-[11px]">
          <span className="text-amber-700 dark:text-amber-300">{deniedReason}</span>
          {onApprove && (
            <button
              onClick={() => { setSent(true); onApprove(); }}
              className="px-2 py-0.5 rounded-full font-medium bg-amber-500/20 hover:bg-amber-500/30
                text-amber-900 dark:text-amber-100 transition-colors"
            >
              Confirm
            </button>
          )}
        </div>
      )}
      {open && (
        <div className="mt-1 ml-6 p-2 rounded-md bg-gray-50 dark:bg-gray-800 text-[11px] font-mono text-gray-600 dark:text-gray-300 break-words">
          <div><b>{tool}:</b> {JSON.stringify(args)}</div>
          {deniedReason && <div className="text-amber-700 mt-1"><b>why:</b> {deniedReason}</div>}
        </div>
      )}
    </div>
  );
}
