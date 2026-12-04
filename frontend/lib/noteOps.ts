// The workspace chat changes the open note block by block
// (docs/NOTE_EDITING_DIAGNOSIS.md, plan docs/plans/2026-11-28-note-ops.md).
//
// The page sends the chat an outline of the note it sits beside — fresh from the
// editor, never the database copy — and the chat's note.* tools come back as
// `note_op` events. Each is applied in the open editor (lib/noteRunner.ts): its
// blocks are tinted and what it replaced is kept, so the student can Keep it or
// Undo just that change. Nothing else writes the open note, so there is one copy.

import { knownProblem } from "./pictureProblem";
import { PAGE_WIDTH } from "./noteFormat";
import type { NoteSelection } from "./noteSelection";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

/** One line of the outline the chat reads: a block, its depth, type and words, and what it
 *  looks like (a callout's kind, a toggle, colours, a tick, a code block's language). */
export interface OutlineItem {
  id: string; depth: number; type: string; level?: number; text: string;
  kind?: string; toggle?: boolean; color?: string;
  bg?: string; align?: string; checked?: boolean; icon?: string; width?: number; empty?: boolean;
}

/** What this page can apply (the backend offers only those tools): 2 = blocks changed in
 *  place (format, text, table, wrap, page) and several at once. */
export const NOTE_OPS_VERSION = 2;

/** An operation the chat asked for (services/agent/note_tools.py). */
export interface NoteOp {
  id: string;                       // the tool call's id
  note_id: string;
  action: "insert" | "replace" | "delete" | "move" | "read" | "undo"
    | "format" | "text" | "table" | "wrap" | "unwrap" | "page";
  turn?: string;                    // which request it is part of
  ids?: string[];                   // the blocks
  section?: boolean;                // headings: their whole sections
  target?: string;                  // one block (an older backend)
  through?: string;                 // the last block of a run from target, same level
  after?: string;                   // insert / move: a block id, "start" or "end"
  before?: string;
  inside?: string;
  copy?: boolean;
  /** move: put in this order ("a-z", "z-a", "reverse"), in the places they have. */
  sort?: string;                   // move: leave the blocks where they are too
  html?: string;
  /** The sources a skill's page was written from: `data-anchor` on its sections points into this list. */
  source_ids?: string[];
  set?: Record<string, unknown>;    // format (lib/noteFormat.ts)
  text?: Record<string, unknown>;   // text (lib/noteText.ts)
  table?: Record<string, unknown>;  // table (lib/noteTable.ts)
  wrap?: { kind: string; title?: string; callout?: string; icon?: string; level?: number };
  page?: { title?: string; icon?: string };
  steps?: number;                   // undo: how many changes
  change?: string;                  // undo: that very change
  redo?: boolean;                   // undo: done again
  inserts?: unknown[];              // source items whose [[src:…]] tokens are in html
  ack?: string;                     // the ticket to answer with (lib/chatAck.ts)
  summary: string;
}

/** What happened to one operation, told back to the chat. */
export interface OpResult {
  ok: boolean; error?: string; landed?: string[]; html?: string; data?: Record<string, unknown>;
  /** undo: the changes taken back (or done again). */
  ids?: string[];
}

export type OpState = "applied" | "kept" | "undone" | "failed";

/** What the note needs to apply and undo an operation (BlockEditorHandle has all of it). */
export interface OpTarget {
  getDocument: () => AnyBlock[];
  getBlock: (id: string) => AnyBlock | undefined;
  insertHtmlAfter: (id: string, html: string) => Promise<AnyBlock[]>;
  insertHtmlBefore: (id: string, html: string) => Promise<AnyBlock[]>;
  insertHtmlAtEnd: (html: string) => Promise<AnyBlock[]>;
  replaceBlockWithHtml: (id: string, html: string) => Promise<AnyBlock[]>;
  replaceBlockWithBlocks: (id: string, blocks: AnyBlock[]) => AnyBlock[];
  insertBlocksAt: (id: string, blocks: AnyBlock[], where: "after" | "before") => AnyBlock[];
  removeBlockIds: (ids: string[]) => void;
}

// ── the outline ─────────────────────────────────────────────────────────────

const SMALL_TABLE = 600;

function inlineText(content: AnyBlock): string {
  if (!Array.isArray(content)) return "";
  return content.map((c: AnyBlock) => {
    if (c?.type === "inlineMath") return `$${c.props?.latex ?? ""}$`;
    if (c?.type === "mention") return `@${c.props?.noteName ?? ""}`;
    if (c?.type === "link") return inlineText(c.content);
    return typeof c?.text === "string" ? c.text : "";
  }).join("");
}

function describe(b: AnyBlock): string {
  if (b.content?.type === "tableContent") {
    const rows = (b.content.rows ?? []).map((r: AnyBlock) => (r.cells ?? []).map((cell: AnyBlock) =>
      inlineText(Array.isArray(cell) ? cell : cell?.content).replace(/\s+/g, " ").trim()).join(" | "));
    const all = rows.join(" / ");
    // A small table is shown whole: one cell can be changed without reading it first.
    return all.length <= SMALL_TABLE ? all : `${rows[0] ?? ""} (${rows.length} rows)`;
  }
  if (b.type === "interactive") {
    const code = String(b.props?.html ?? "").trim();
    const first = code.split("\n")[0].slice(0, 40);
    return `${b.props?.title ?? "live block"} — ${/^(flowchart|graph|sequenceDiagram|mindmap|timeline|pie|gantt)/.test(code) ? "diagram" : "page"}: ${first}`;
  }
  if (b.type === "math") return `$$${b.props?.latex ?? ""}$$`;
  if (b.type === "image" || b.type === "video" || b.type === "audio" || b.type === "file") {
    return String(b.props?.caption || b.props?.name || b.type);
  }
  return inlineText(b.content);
}

/** What the block looks like beyond its type: a callout's kind, a toggle, a colour. */
function looks(b: AnyBlock): Partial<OutlineItem> {
  const p = b.props ?? {};
  const out: Partial<OutlineItem> = {};
  if (b.type === "callout" && p.calloutType) out.kind = String(p.calloutType);
  if (b.type === "codeBlock" && p.language) out.kind = String(p.language);
  if (b.type === "image" && p.url) {
    const wrong = knownProblem(String(p.url));
    if (wrong) out.kind = wrong.replace(/ \(.*/, "");
  }
  if (b.type === "heading" && p.isToggleable) out.toggle = true;
  if (b.type === "checkListItem") out.checked = !!p.checked;
  if (b.type === "callout" && p.calloutIcon) out.icon = String(p.calloutIcon);
  if (p.textAlignment && p.textAlignment !== "left" && b.type !== "table") out.align = String(p.textAlignment);
  if (b.type === "image" && p.previewWidth) out.width = Math.round(Number(p.previewWidth) / PAGE_WIDTH * 100);
  const color = shown(b, "textColor");
  if (color) out.color = color;
  const bg = shown(b, "backgroundColor");
  if (bg) out.bg = bg;
  return out;
}

/** A block's colour: its own, or the one all its words have. */
function shown(b: AnyBlock, kind: "textColor" | "backgroundColor"): string | undefined {
  const own = b.props?.[kind];
  if (own && own !== "default") return String(own);
  const runs = Array.isArray(b.content) ? b.content.filter((c: AnyBlock) => c?.type === "text" && String(c.text ?? "").trim()) : [];
  const first = runs[0]?.styles?.[kind];
  return first && first !== "default" && runs.every((c: AnyBlock) => c.styles?.[kind] === first) ? String(first) : undefined;
}

/** A note short enough to send whole: then the chat can change words it has not read. */
const WHOLE_NOTE = 9000;

/** The note as the chat reads it: every block, page order, with its depth. Capped. */
export function noteOutline(doc: AnyBlock[], cap = 2500): OutlineItem[] {
  const out: OutlineItem[] = [];
  const full: string[] = [];
  const walk = (blocks: AnyBlock[], depth: number) => {
    for (const b of blocks ?? []) {
      if (out.length >= cap) return;
      const code = b.type === "codeBlock";
      const text = code ? describe(b).trim() : describe(b).replace(/\s+/g, " ").trim();
      // The empty line BlockNote keeps at the end is noise to the model; others are told.
      const empty = b.type === "paragraph" && !text && !(b.children ?? []).length;
      full.push(text);
      out.push({ id: b.id, depth, type: b.type, ...(b.type === "heading" ? { level: b.props?.level } : {}), ...looks(b),
        ...(empty ? { empty: true } : {}), text: "" });
      if (Array.isArray(b.children) && b.children.length) walk(b.children, depth + 1);
    }
  };
  walk(doc, 0);
  const whole = full.reduce((n, t) => n + t.length, 0) <= WHOLE_NOTE;
  const items = out.map((o, i) => ({ ...o, text: full[i].slice(0, whole ? 1500 : o.type === "table" ? SMALL_TABLE + 20 : 160) }));
  while (items.length && items[items.length - 1].empty && items[items.length - 1].depth === 0) items.pop();
  return items;
}

/** The addresses of the note's pictures. */
export function pictureUrls(doc: AnyBlock[]): string[] {
  const out: string[] = [];
  const walk = (blocks: AnyBlock[]) => {
    for (const b of blocks ?? []) {
      if (b.type === "image" && b.props?.url) out.push(String(b.props.url));
      walk(b.children ?? []);
    }
  };
  walk(doc);
  return [...new Set(out)];
}

// ── the open notes the chat can reach ───────────────────────────────────────

/** What else the chat knows of the open note. */
export interface NoteContext {
  title: string;
  selection?: NoteSelection;
  changes: { id: string; what: string; undone: boolean }[];
}

export interface NoteOpsHandle {
  outline: () => OutlineItem[];
  /** False while the page's editor is still loading: its outline would read as an empty note. */
  ready?: () => boolean;
  context?: () => NoteContext;
  /** Look at the note's pictures (cached), so the outline can say which show nothing. */
  look: () => Promise<void>;
  apply: (op: NoteOp) => Promise<OpResult>;
  keep: (opId: string) => void;
  undo: (opId: string) => void;
  /** The student went on: every change so far stays (its tint goes; Undo still works). */
  keepAll: () => void;
}

const handles = new Map<string, NoteOpsHandle>();

/** A note pane offers its note to the chat; returns the cleanup. */
export function registerNoteOps(noteId: string, h: NoteOpsHandle): () => void {
  handles.set(noteId, h);
  return () => { if (handles.get(noteId) === h) handles.delete(noteId); };
}

export function noteOpsFor(noteId: string): NoteOpsHandle | undefined {
  return handles.get(noteId);
}

/** The state of each proposed change, by tool-call id (the chat's review list reads it). */
export const NOTE_OP_EVENT = "note-op-state";
export interface NoteOpStateDetail { opId: string; noteId: string; state: OpState; error?: string }
