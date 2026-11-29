// The workspace chat changes the open note block by block
// (docs/NOTE_EDITING_DIAGNOSIS.md, plan docs/plans/2026-11-28-note-ops.md).
//
// The page sends the chat an outline of the note it sits beside — fresh from the
// editor, never the database copy — and the chat's note.* tools come back as
// `note_op` events. Each is applied here, in the open editor, as a proposal: its
// blocks are tinted and what it replaced is kept, so the student can Keep it or
// Undo just that change. Nothing else writes the open note, so there is one copy.

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

/** One line of the outline the chat reads: a block, its depth, type and first words. */
export interface OutlineItem { id: string; depth: number; type: string; level?: number; text: string }

/** An operation the chat proposed (services/agent/note_tools.py). */
export interface NoteOp {
  id: string;                       // the tool call's id
  note_id: string;
  action: "insert" | "replace" | "delete";
  after?: string;                   // insert: a block id, "start" or "end"
  target?: string;                  // replace / delete
  through?: string;                 // delete: the last block of a run from target, same level
  html?: string;
  summary: string;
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

/** The note as the chat reads it: every block, page order, with its depth. Capped. */
export function noteOutline(doc: AnyBlock[], cap = 2500): OutlineItem[] {
  const out: OutlineItem[] = [];
  const walk = (blocks: AnyBlock[], depth: number) => {
    for (const b of blocks ?? []) {
      if (out.length >= cap) return;
      const text = describe(b).replace(/\s+/g, " ").trim().slice(0, 160);
      // An empty line (BlockNote keeps one at the end) is noise to the model.
      const empty = b.type === "paragraph" && !text && !(b.children ?? []).length;
      if (!empty) out.push({ id: b.id, depth, type: b.type, ...(b.type === "heading" ? { level: b.props?.level } : {}), text });
      if (Array.isArray(b.children) && b.children.length) walk(b.children, depth + 1);
    }
  };
  walk(doc, 0);
  return out;
}

// ── applying and undoing ────────────────────────────────────────────────────

/** What undoing one applied operation needs. */
export interface Applied {
  op: NoteOp;
  /** Blocks the operation put in the note (insert / replace). */
  landed: string[];
  /** What it replaced or deleted, and where it sat. */
  old?: AnyBlock;
  /** A run deleted at once (`through`): its blocks, in order. */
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
  if (op.action === "replace") {
    const landed = await t.replaceBlockWithHtml(target.id, html);
    if (!landed.length) throw new Error("The new version could not be read.");
    return { op, landed: ids(landed), old };
  }
  const anchor = anchorOf(t.getDocument(), target.id);
  if (op.through && op.through !== target.id) {
    // A run (live 2026-11-29: 49 blocks of a failed attempt, one call and one Keep/Undo each).
    const here = siblingsOf(t.getDocument(), target.id);
    const end = here ? here.list.findIndex((b) => b.id === op.through) : -1;
    if (!here || end < here.at) throw new Error("The end of that run is no longer beside its start.");
    const run = here.list.slice(here.at, end + 1);
    const olds = run.map((b) => structuredClone(b));
    t.removeBlockIds(run.map((b) => b.id));
    return { op, landed: [], old, olds, anchor };
  }
  t.removeBlockIds([target.id]);
  return { op, landed: [], old, anchor };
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
    t.replaceBlockWithBlocks(first, [a.old]);
    t.removeBlockIds(rest);
    return;
  }
  if (a.op.action === "delete" && a.old) {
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
  apply: (op: NoteOp) => Promise<void>;
  keep: (opId: string) => void;
  undo: (opId: string) => void;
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
