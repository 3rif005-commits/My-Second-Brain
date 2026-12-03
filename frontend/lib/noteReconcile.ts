// The editor brought to an edited note (lib/noteTree.ts) by the smallest change, in one
// step: blocks that stay keep their place, ids, open toggles and running pages. And the
// way back: an edit undone (or redone) in a note that may have changed since.
import { type Block, EditError, isEmptyLine, walk } from "./noteTree";

// ── same or not ─────────────────────────────────────────────────────────────

const plain = (v: unknown): unknown => {
  if (Array.isArray(v)) return v.map(plain);
  if (v && typeof v === "object") {
    const out: Record<string, unknown> = {};
    for (const k of Object.keys(v as object).sort()) {
      const x = (v as Record<string, unknown>)[k];
      if (x !== undefined) out[k] = plain(x);
    }
    return out;
  }
  return v;
};
const same = (a: unknown, b: unknown): boolean => a === b || JSON.stringify(plain(a)) === JSON.stringify(plain(b));

/** A live block takes its own picture when it has run: that is nobody's change. */
const own = (p: Block): Block => (p && "snapshot" in p ? { ...p, snapshot: "" } : p ?? {});

/** Type, props and own content equal (children aside). */
export const ownSame = (a: Block, b: Block): boolean =>
  a === b || (a.type === b.type && same(own(a.props), own(b.props)) && same(a.content ?? null, b.content ?? null));

export const blockSame = (a: Block, b: Block): boolean =>
  a === b || (a.id === b.id && ownSame(a, b) && listSame(a.children ?? [], b.children ?? []));

export const listSame = (a: Block[], b: Block[]): boolean =>
  a === b || (a.length === b.length && a.every((x, i) => blockSame(x, b[i])));

const shape = (list: Block[]): string => list.map((b) => `${b.id}(${shape(b.children ?? [])})`).join(",");

/** The longest set of ids in the same order in both lists. */
function steady(a: string[], b: string[]): Set<string> {
  const at = new Map(b.map((id, i) => [id, i]));
  const seq = a.filter((id) => at.has(id));
  const tails: number[] = [], prev: number[] = [];
  seq.forEach((id, i) => {
    const v = at.get(id)!;
    let lo = 0, hi = tails.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (at.get(seq[tails[m]])! < v) lo = m + 1; else hi = m; }
    prev[i] = lo > 0 ? tails[lo - 1] : -1;
    tails[lo] = i;
  });
  const out = new Set<string>();
  for (let i = tails.length ? tails[tails.length - 1] : -1; i >= 0; i = prev[i]) out.add(seq[i]);
  return out;
}

// ── the editor ──────────────────────────────────────────────────────────────

/** What the editor fills in by itself: every prop of the block's type. */
export interface EditorLike {
  document: Block[];
  transact: <T>(fn: () => T) => T;
  getBlock: (id: string) => Block | undefined;
  insertBlocks: (blocks: Block[], ref: string, where: "before" | "after") => Block[];
  removeBlocks: (ids: string[]) => void;
  replaceBlocks: (remove: Block[] | string[], insert: Block[]) => unknown;
  updateBlock: (id: string, update: Block) => unknown;
  schema?: { blockSchema?: Record<string, { propSchema: Record<string, { default?: unknown }> }> };
}

/** The doc as the editor will hold it: every prop present, none it doesn't know. */
export function complete(doc: Block[], schema?: EditorLike["schema"]): Block[] {
  const specs = schema?.blockSchema;
  if (!specs) return doc;
  const one = (b: Block): Block => {
    const spec = specs[b.type]?.propSchema;
    const kids = (b.children ?? []).map(one);
    const sameKids = kids.every((k: Block, i: number) => k === (b.children ?? [])[i]);
    let props = b.props ?? {};
    if (spec) {
      const full: Record<string, unknown> = {};
      for (const k of Object.keys(spec)) full[k] = props[k] !== undefined ? props[k] : spec[k].default;
      if (!same(full, props)) props = full;
    }
    return sameKids && props === b.props && b.children ? b : { ...b, props, children: kids };
  };
  return doc.map(one);
}

/** The editor can turn one into the other where it stands: the same kind of block, and no
 *  property to take away (it sets them, it never clears one). */
const canStay = (c: Block, w: Block): boolean => c.id === w.id && c.type === w.type
  && !Object.keys(c.props ?? {}).some((k) => c.props[k] !== undefined && w.props?.[k] === undefined);
const allStay = (c: Block, w: Block): boolean => canStay(c, w) && (c.children ?? []).length === (w.children ?? []).length
  && (c.children ?? []).every((x: Block, i: number) => allStay(x, w.children[i]));

/** Bring the editor to `want`. Throws when it would not take it (nothing changed then). */
export function reconcile(editor: EditorLike, target: Block[]): void {
  const want = complete(target.length ? target : [{ type: "paragraph", id: crypto.randomUUID(), props: {}, content: [], children: [] }], editor.schema);
  const before = editor.document;
  if (listSame(before, want)) return;
  editor.transact(() => {
    const cur = editor.document;
    // Which blocks stay where they are: same parent, same order, same kind.
    const stays = new Map<string, Block>();               // id → as it should be
    const plan = (a: Block[], b: Block[]) => {
      const keep = steady(a.map((x) => x.id), b.map((x) => x.id));
      const byId = new Map(a.map((x) => [x.id, x]));
      for (const w of b) {
        const c = byId.get(w.id);
        if (!c || !keep.has(w.id) || !canStay(c, w)) continue;
        // Columns open up by themselves when one empties: changed inside, they go in whole.
        if (c.type === "columnList" && !allStay(c, w)) continue;
        stays.set(w.id, w);
        plan(c.children ?? [], w.children ?? []);
      }
    };
    plan(cur, want);
    if (!want.some((w) => stays.has(w.id))) { editor.replaceBlocks(cur.map((b) => b.id), want); return; }
    const gone: string[] = [];
    const sweep = (list: Block[]) => { for (const b of list) if (stays.has(b.id)) sweep(b.children ?? []); else gone.push(b.id); };
    sweep(cur);
    if (gone.length) editor.removeBlocks(gone);
    const fill = (list: Block[], parent: Block | null) => {
      if (parent && list.length && !list.some((b) => stays.has(b.id))) {
        editor.updateBlock(parent.id, { children: list });
        return;
      }
      let last: string | null = null;
      let pending: Block[] = [];
      const flush = (next: string | null) => {
        if (!pending.length) return;
        if (last) editor.insertBlocks(pending, last, "after");
        else if (next) editor.insertBlocks(pending, next, "before");
        pending = [];
      };
      for (const w of list) {
        if (!stays.has(w.id)) { pending.push(w); continue; }
        flush(w.id);
        const c = editor.getBlock(w.id);
        if (c && !ownSame(c, w)) {
          editor.updateBlock(w.id, { type: w.type, props: w.props, ...(w.content !== undefined ? { content: w.content } : {}) });
        }
        fill(w.children ?? [], w);
        last = w.id;
      }
      flush(null);
    };
    fill(want, null);
  });
  // The editor has the last word: what it holds must be what was meant.
  const now = editor.document;
  if (!listSame(trim(now), trim(want)) && shape(trim(now)) !== shape(trim(want))) {
    editor.replaceBlocks(editor.document.map((b) => b.id), want);
  }
}

const trim = (doc: Block[]): Block[] => {
  let end = doc.length;
  while (end > 0 && isEmptyLine(doc[end - 1])) end--;
  return doc.slice(0, end);
};

// ── the way back ────────────────────────────────────────────────────────────

const CONFLICT = "That part of the note was changed since.";

/** What changed from `from` to `to`, done again in `cur` (the note now). Parts of the note
 *  nobody touched in between, or touched elsewhere, stay as they are; a part changed since
 *  is never overwritten: EditError. */
export function swapChange(cur: Block[], from: Block[], to: Block[]): Block[] {
  if (listSame(trim(cur), trim(from))) return to;
  return swapList(cur, from, to);
}

function swapList(cur: Block[], from: Block[], to: Block[]): Block[] {
  if (listSame(from, to)) return cur;
  if (listSame(cur, from)) return to;
  const keep = steady(from.map((b) => b.id), to.map((b) => b.id));
  const F = new Map(from.map((b) => [b.id, b]));
  const T = new Map(to.map((b) => [b.id, b]));
  const here = new Map(cur.map((b) => [b.id, b]));
  let out = [...cur];
  // 1. Blocks in both: their own change, then what is under them.
  for (const id of keep) {
    const f = F.get(id)!, t = T.get(id)!, c = here.get(id);
    if (blockSame(f, t)) continue;
    if (!c) throw new EditError(CONFLICT);
    let next = c;
    if (!ownSame(f, t)) {
      if (!ownSame(c, f)) throw new EditError(CONFLICT);
      next = { ...t, children: c.children };
    }
    next = { ...next, children: swapList(c.children ?? [], f.children ?? [], t.children ?? []) };
    out = out.map((b) => (b.id === id ? next : b));
  }
  // 2. Blocks only in `from` go; blocks only in `to` come, where they stood.
  const goes = from.filter((b) => !keep.has(b.id));
  for (const b of goes) {
    const c = here.get(b.id);
    if (!c) { if (isEmptyLine(b)) continue; throw new EditError(CONFLICT); }
    if (!blockSame(c, b)) throw new EditError(CONFLICT);
  }
  // Where each run of new blocks goes: after the block that stays before it, or before the
  // one after it, or where the old ones are.
  const fresh = new Set<Block>();
  for (let i = 0; i < to.length;) {
    if (keep.has(to[i].id)) { i++; continue; }
    let j = i;
    while (j < to.length && !keep.has(to[j].id)) j++;
    const at = (b?: Block) => (b ? out.findIndex((x) => x.id === b.id && !fresh.has(x)) : -1);
    const stays = (b: Block) => keep.has(b.id) && at(b) >= 0;
    const prev = at([...to.slice(0, i)].reverse().find(stays));
    const next = at(to.slice(j).find(stays));
    const old = at(goes.find((b) => at(b) >= 0));
    let pos = prev >= 0 ? prev + 1 : next >= 0 ? next : old >= 0 ? old : out.length;
    while (prev < 0 && next < 0 && old < 0 && pos > 0 && isEmptyLine(out[pos - 1])) pos--;
    const run = to.slice(i, j).map((b) => ({ ...b }));
    run.forEach((b) => fresh.add(b));
    out = [...out.slice(0, pos), ...run, ...out.slice(pos)];
    i = j;
  }
  const goneIds = new Set(goes.map((b) => b.id));
  return out.filter((b) => fresh.has(b) || !goneIds.has(b.id));
}

/** Ids twice in a doc (a block moved back while a copy stayed): never given to the editor. */
export function duplicated(doc: Block[]): string[] {
  const seen = new Set<string>(), twice = new Set<string>();
  walk(doc, (b) => (seen.has(b.id) ? twice.add(b.id) : seen.add(b.id)));
  return [...twice];
}
