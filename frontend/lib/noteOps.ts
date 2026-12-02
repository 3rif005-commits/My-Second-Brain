// The workspace chat changes the open note block by block
// (docs/NOTE_EDITING_DIAGNOSIS.md, plan docs/plans/2026-11-28-note-ops.md).
//
// The page sends the chat an outline of the note it sits beside — fresh from the
// editor, never the database copy — and the chat's note.* tools come back as
// `note_op` events. Each is applied here, in the open editor, as a proposal: its
// blocks are tinted and what it replaced is kept, so the student can Keep it or
// Undo just that change. Nothing else writes the open note, so there is one copy.

import { knownProblem } from "./pictureProblem";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

/** One line of the outline the chat reads: a block, its depth, type and first words, and
 *  what it looks like (a callout's kind, a toggle, a colour, a code block's language). */
export interface OutlineItem {
  id: string; depth: number; type: string; level?: number; text: string;
  kind?: string; toggle?: boolean; color?: string;
}

/** An operation the chat proposed (services/agent/note_tools.py). */
export interface NoteOp {
  id: string;                       // the tool call's id
  note_id: string;
  action: "insert" | "replace" | "delete" | "move" | "read" | "undo";
  after?: string;                   // insert / move: a block id, "start" or "end"
  target?: string;                  // replace / delete / move / read
  through?: string;                 // the last block of a run from target, same level
  html?: string;
  steps?: number;                   // undo: how many changes
  inserts?: unknown[];              // source items whose [[src:…]] tokens are in html
  ack?: string;                     // the ticket to answer with (lib/chatAck.ts)
  summary: string;
}

/** What happened to one operation, told back to the chat. */
export interface OpResult { ok: boolean; error?: string; landed?: string[]; html?: string; data?: Record<string, unknown> }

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

function inlineText(content: AnyBlock): string {
  if (!Array.isArray(content)) return "";
  return content.map((c: AnyBlock) => {
    if (c?.type === "inlineMath") return `$${c.props?.latex ?? ""}$`;
    if (c?.type === "link") return inlineText(c.content);
    return typeof c?.text === "string" ? c.text : "";
  }).join("");
}

function describe(b: AnyBlock): string {
  if (b.content?.type === "tableContent") {
    const rows = b.content.rows ?? [];
    const head = (rows[0]?.cells ?? []).map((cell: AnyBlock) =>
      inlineText(Array.isArray(cell) ? cell : cell?.content).trim()).join(" | ");
    return `${head} (${rows.length} rows)`;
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
  const color = [p.textColor, p.backgroundColor].filter((c) => c && c !== "default")[0]
    ?? (Array.isArray(b.content) && b.content.length
      && b.content.every((c: AnyBlock) => c?.styles?.textColor && c.styles.textColor === b.content[0]?.styles?.textColor)
      ? b.content[0].styles.textColor : undefined);
  if (color && color !== "default") out.color = String(color);
  return out;
}

/** The note as the chat reads it: every block, page order, with its depth. Capped. */
export function noteOutline(doc: AnyBlock[], cap = 2500): OutlineItem[] {
  const out: OutlineItem[] = [];
  const walk = (blocks: AnyBlock[], depth: number) => {
    for (const b of blocks ?? []) {
      if (out.length >= cap) return;
      const text = describe(b).replace(/\s+/g, " ").trim().slice(0, 160);
      // An empty line (BlockNote keeps one at the end) is noise to the model.
      const empty = b.type === "paragraph" && !text && !(b.children ?? []).length;
      if (!empty) out.push({ id: b.id, depth, type: b.type, ...(b.type === "heading" ? { level: b.props?.level } : {}), ...looks(b), text });
      if (Array.isArray(b.children) && b.children.length) walk(b.children, depth + 1);
    }
  };
  walk(doc, 0);
  return out;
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

// ── applying and undoing ────────────────────────────────────────────────────

/** What undoing one applied operation needs. */
export interface Applied {
  op: NoteOp;
  /** Blocks the operation put in the note (insert / replace). */
  landed: string[];
  /** What it replaced or deleted, and where it sat. */
  old?: AnyBlock;
  /** A run changed at once (`through`): its blocks, in order. */
  olds?: AnyBlock[];
  anchor?: { id: string; where: "after" | "before" } | null;
}

/** The sibling list holding `id`, and its place there. */
function siblingsOf(doc: AnyBlock[], id: string): { list: AnyBlock[]; at: number } | null {
  const i = doc.findIndex((b) => b.id === id);
  if (i >= 0) return { list: doc, at: i };
  for (const b of doc) {
    const r = siblingsOf(b.children ?? [], id);
    if (r) return r;
  }
  return null;
}

/** The block before (or after) `id` among its siblings — where a deleted block goes back. */
function anchorOf(doc: AnyBlock[], id: string): { id: string; where: "after" | "before" } | null {
  const find = (list: AnyBlock[]): { id: string; where: "after" | "before" } | null | undefined => {
    const i = list.findIndex((b) => b.id === id);
    if (i > 0) return { id: list[i - 1].id, where: "after" };
    if (i === 0) return list[1] ? { id: list[1].id, where: "before" } : null;
    for (const b of list) {
      const r = find(b.children ?? []);
      if (r !== undefined) return r;
    }
    return undefined;
  };
  return find(doc) ?? null;
}

const ids = (blocks: AnyBlock[]) => blocks.map((b) => b.id).filter(Boolean);

/** The target and, with `through`, every sibling from it to there. */
function runOf(t: OpTarget, target: AnyBlock, through?: string): AnyBlock[] {
  if (!through || through === target.id) return [target];
  // A run (live 2026-11-29: 49 blocks of a failed attempt, one call and one Keep/Undo each).
  const here = siblingsOf(t.getDocument(), target.id);
  const end = here ? here.list.findIndex((b) => b.id === through) : -1;
  if (!here || end < here.at) throw new Error("The end of that run is no longer beside its start.");
  return here.list.slice(here.at, end + 1);
}

const holds = (blocks: AnyBlock[], id: string): boolean =>
  blocks.some((b) => b.id === id || holds(b.children ?? [], id));

/** What note.read shows: the block, the run to `through`, or a heading's whole section. */
export function readBlocks(t: Pick<OpTarget, "getDocument" | "getBlock">, op: NoteOp): AnyBlock[] {
  const target = op.target ? t.getBlock(op.target) : undefined;
  if (!target) throw new Error("That block is no longer in the note.");
  if (op.through) return runOf(t as OpTarget, target, op.through);
  if (target.type !== "heading" || (target.children ?? []).length) return [target];
  const here = siblingsOf(t.getDocument(), target.id);
  if (!here) return [target];
  const level = target.props?.level ?? 1;
  let end = here.at + 1;
  while (end < here.list.length && !(here.list[end].type === "heading"
    && (here.list[end].props?.level ?? 1) <= level)) end++;
  return here.list.slice(here.at, end);
}

export async function applyOp(t: OpTarget, op: NoteOp): Promise<Applied> {
  const html = op.html ?? "";
  if (op.action === "insert") {
    let landed: AnyBlock[] = [];
    const doc = t.getDocument();
    if (op.after === "end" || (op.after === "start" && !doc.length)) landed = await t.insertHtmlAtEnd(html);
    else if (op.after === "start") landed = await t.insertHtmlBefore(doc[0].id, html);
    else if (op.after && t.getBlock(op.after)) landed = await t.insertHtmlAfter(op.after, html);
    else throw new Error("The place it was meant for is no longer in the note.");
    if (!landed.length) throw new Error("Nothing could be added.");
    return { op, landed: ids(landed) };
  }
  const target = op.target ? t.getBlock(op.target) : undefined;
  if (!target) throw new Error("That block is no longer in the note.");
  const old = structuredClone(target);
  const run = runOf(t, target, op.through);
  const olds = run.map((b) => structuredClone(b));
  if (op.action === "replace") {
    const landed = await t.replaceBlockWithHtml(target.id, html);
    if (!landed.length) throw new Error("The new version could not be read.");
    if (run.length > 1) t.removeBlockIds(run.slice(1).map((b) => b.id));
    return { op, landed: ids(landed), old, ...(run.length > 1 ? { olds } : {}) };
  }
  // Where the run sits: after the block before it, or before the one after it.
  const doc = t.getDocument();
  const first = anchorOf(doc, target.id);
  const last = run[run.length - 1];
  let anchor = first;
  if (first?.where === "before") {
    const here = siblingsOf(doc, last.id);
    const next = here?.list[here.at + 1];
    anchor = next ? { id: next.id, where: "before" } : null;
  }
  if (op.action === "move") {
    let to: { id: string; where: "after" | "before" };
    if (op.after === "start") to = { id: doc[0].id, where: "before" };
    else if (op.after === "end") to = { id: doc[doc.length - 1].id, where: "after" };
    else if (op.after && t.getBlock(op.after)) to = { id: op.after, where: "after" };
    else throw new Error("The place it was meant for is no longer in the note.");
    if (holds(run, to.id)) throw new Error("It can't be moved into itself.");
    t.removeBlockIds(run.map((b) => b.id));
    const landed = t.insertBlocksAt(to.id, olds, to.where);
    if (!landed.length) {                       // never lose what was being moved
      if (anchor) t.insertBlocksAt(anchor.id, olds, anchor.where);
      throw new Error("It could not be put there.");
    }
    return { op, landed: ids(landed), old, olds, anchor };
  }
  t.removeBlockIds(run.map((b) => b.id));
  return { op, landed: [], old, ...(run.length > 1 ? { olds } : {}), anchor };
}

/** Put the note back as it was before this one operation. */
export function undoOp(t: OpTarget, a: Applied): void {
  if (a.op.action === "insert") {
    t.removeBlockIds(a.landed);
    return;
  }
  if (a.op.action === "replace" && a.old) {
    const [first, ...rest] = a.landed.filter((id) => t.getBlock(id));
    if (!first) throw new Error("Its new version was removed already.");
    t.replaceBlockWithBlocks(first, a.olds?.length ? a.olds : [a.old]);
    t.removeBlockIds(rest);
    return;
  }
  if ((a.op.action === "delete" || a.op.action === "move") && a.old) {
    if (a.op.action === "move") t.removeBlockIds(a.landed);
    const back = a.olds?.length ? a.olds : [a.old];
    if (a.anchor && t.getBlock(a.anchor.id)) t.insertBlocksAt(a.anchor.id, back, a.anchor.where);
    else {
      const doc = t.getDocument();
      if (doc.length) t.insertBlocksAt(doc[doc.length - 1].id, back, "after");
      else throw new Error("There is nowhere to put it back.");
    }
  }
}

// ── the open notes the chat can reach ───────────────────────────────────────

export interface NoteOpsHandle {
  outline: () => OutlineItem[];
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
