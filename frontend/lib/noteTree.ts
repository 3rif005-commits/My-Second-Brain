// The note as a tree of blocks, and the chat's edits as functions tree → tree
// (docs/plans/2026-12-03-agent-note-editing.md). Nothing here touches the editor:
// lib/noteReconcile.ts brings it to the new tree. Blocks that don't change are the
// same objects, so an edit of a long note copies only the path to what it changed.

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Block = any;

export class EditError extends Error {}

/** Where blocks go: the note's ends, or beside / inside a block. */
export type Where = "start" | "end" | { id: string; side: "after" | "before" | "inside" };

export interface Edited {
  doc: Block[];
  /** Blocks added or changed, page order (tinted; told to the AI). */
  landed: string[];
  data?: Record<string, unknown>;
}

export const newId = (): string => crypto.randomUUID();

// ── looking ─────────────────────────────────────────────────────────────────

export interface Place { list: Block[]; at: number; parents: Block[] }

export function locate(doc: Block[], id: string, parents: Block[] = []): Place | null {
  const at = doc.findIndex((b) => b.id === id);
  if (at >= 0) return { list: doc, at, parents };
  for (const b of doc) {
    if (!b.children?.length) continue;
    const r = locate(b.children, id, [...parents, b]);
    if (r) return r;
  }
  return null;
}

export function find(doc: Block[], id: string): Block | undefined {
  const p = locate(doc, id);
  return p ? p.list[p.at] : undefined;
}

export function must(doc: Block[], id: string): Place {
  const p = locate(doc, id);
  if (!p) throw new EditError("That block is no longer in the note.");
  return p;
}

export function walk(blocks: Block[], fn: (b: Block, parents: Block[]) => void, parents: Block[] = []): void {
  for (const b of blocks ?? []) {
    fn(b, parents);
    if (b.children?.length) walk(b.children, fn, [...parents, b]);
  }
}

export const holds = (blocks: Block[], id: string): boolean => !!locate(blocks, id);

export const isEmptyLine = (b: Block): boolean =>
  b.type === "paragraph" && !(b.children ?? []).length
  && (!b.content || (Array.isArray(b.content) && !b.content.some((c: Block) =>
    c.type !== "text" || String(c.text ?? "").trim())));

/** A heading and what stands under it: the blocks after it, up to the next heading of its
 *  level or higher. A toggle heading holds its section inside: it alone. */
export function sectionRun(list: Block[], at: number): Block[] {
  const head = list[at];
  if (head?.type !== "heading" || head.props?.isToggleable) return [head];
  const level = head.props?.level ?? 1;
  let end = at + 1;
  while (end < list.length && !(list[end].type === "heading" && (list[end].props?.level ?? 1) <= level)) end++;
  // The note's last empty line is not part of its last section.
  while (end > at + 1 && end === list.length && isEmptyLine(list[end - 1])) end--;
  return list.slice(at, end);
}

/** Blocks from `first` to `last`, side by side. */
export function runOf(doc: Block[], first: string, last?: string): Block[] {
  const p = must(doc, first);
  if (!last || last === first) return [p.list[p.at]];
  const end = p.list.findIndex((b) => b.id === last);
  if (end < p.at) throw new EditError("The end of that run is no longer beside its start.");
  return p.list.slice(p.at, end + 1);
}

/** The blocks these ids name, with `section` a heading's whole section: one run per id,
 *  in the order given; a block inside another of them goes with it. */
export function unitsOf(doc: Block[], ids: string[], section = false): Block[][] {
  const runs: Block[][] = [];
  const taken = new Set<string>();
  for (const id of ids) {
    if (taken.has(id)) continue;
    const p = must(doc, id);
    const run = (section ? sectionRun(p.list, p.at) : [p.list[p.at]]).filter((b) => !taken.has(b.id));
    for (const b of run) taken.add(b.id);
    runs.push(run);
  }
  const all = new Set(runs.flat().map((b) => b.id));
  const inside = (id: string) => locate(doc, id)!.parents.some((x) => all.has(x.id));
  return runs.map((r) => r.filter((b) => !inside(b.id))).filter((r) => r.length);
}

// ── changing lists ──────────────────────────────────────────────────────────

/** The doc with one sibling list changed: the list holding `id`. */
export function editList(doc: Block[], id: string, fn: (list: Block[], at: number) => Block[]): Block[] {
  const at = doc.findIndex((b) => b.id === id);
  if (at >= 0) return fn(doc, at);
  let hit = false;
  const out = doc.map((b) => {
    if (hit || !b.children?.length) return b;
    const kids = editList(b.children, id, fn);
    if (kids === b.children) return b;
    hit = true;
    return { ...b, children: kids };
  });
  return hit ? out : doc;
}

export function editBlock(doc: Block[], id: string, fn: (b: Block) => Block): Block[] {
  return editList(doc, id, (list, at) => {
    const next = fn(list[at]);
    return next === list[at] ? list : [...list.slice(0, at), next, ...list.slice(at + 1)];
  });
}

export function removeIds(doc: Block[], ids: Set<string>): Block[] {
  let changed = false;
  const out: Block[] = [];
  for (const b of doc) {
    if (ids.has(b.id)) { changed = true; continue; }
    if (b.children?.length) {
      const kids = removeIds(b.children, ids);
      if (kids !== b.children) { changed = true; out.push({ ...b, children: kids }); continue; }
    }
    out.push(b);
  }
  return changed ? out : doc;
}

/** Columns whose blocks went away: an empty column goes, a single one opens up. */
export function tidy(doc: Block[]): Block[] {
  let changed = false;
  const out = doc.flatMap((b: Block): Block[] => {
    const kids = b.children?.length ? tidy(b.children) : b.children;
    const me = kids !== b.children ? { ...b, children: kids } : b;
    if (me !== b) changed = true;
    if (b.type !== "columnList") return [me];
    const cols = (me.children ?? []).filter((c: Block) => c.children?.length);
    if (cols.length >= 2) {
      if (cols.length === me.children.length) return [me];
      changed = true;
      return [{ ...me, children: cols }];
    }
    changed = true;
    return cols[0]?.children ?? [];
  });
  return changed ? out : doc;
}

export function withNewIds(b: Block): Block {
  return { ...b, id: newId(), children: (b.children ?? []).map(withNewIds) };
}

/** Blocks as the editor parsed them, every one with an id. */
export function withIds(blocks: Block[]): Block[] {
  return blocks.map((b) => ({ ...b, id: b.id || newId(), children: withIds(b.children ?? []) }));
}

const NO_CHILDREN = new Set(["table", "image", "video", "audio", "file", "interactive", "database", "button",
  "math", "checkpoint", "divider", "codeBlock", "pageBreak", "unknownBlock"]);

/** The doc with `blocks` put there. */
/** Blocks as a column of their own (the columns of columns, as they are). */
function asColumns(blocks: Block[]): Block[] {
  if (blocks.every((b) => b.type === "column")) return blocks;
  if (blocks.every((b) => b.type === "columnList")) return blocks.flatMap((b) => b.children ?? []);
  return [{ id: newId(), type: "column", props: { width: 1 }, children: blocks.flatMap((b) => (b.type === "columnList" ? (b.children ?? []).flatMap((c: Block) => c.children ?? []) : [b])) }];
}

export function place(doc: Block[], where: Where, blocks: Block[]): Block[] {
  if (!blocks.length) return doc;
  if (where === "start") return [...blocks, ...doc];
  if (where === "end") {
    let end = doc.length;
    while (end > 0 && isEmptyLine(doc[end - 1])) end--;
    return [...doc.slice(0, end), ...blocks, ...doc.slice(end)];
  }
  const p = must(doc, where.id);
  const here = p.list[p.at];
  if (where.side === "inside") {
    // In the columns, not in one of them: one column more.
    if (here.type === "columnList") return editBlock(doc, here.id, (b) => ({ ...b, children: [...(b.children ?? []), ...asColumns(blocks)] }));
    if (NO_CHILDREN.has(here.type)) throw new EditError(`Nothing can go inside a ${here.type}: put it before or after.`);
    // A plain heading's section is what follows it: its end.
    if (here.type === "heading" && !here.props?.isToggleable && !(here.children ?? []).length) {
      const run = sectionRun(p.list, p.at);
      return editList(doc, run[run.length - 1].id, (list, at) => [...list.slice(0, at + 1), ...blocks, ...list.slice(at + 1)]);
    }
    return editBlock(doc, here.id, (b) => {
      const kids = b.children ?? [];
      // A box's or toggle's one empty line is where its first words go.
      return { ...b, children: [...(kids.length === 1 && isEmptyLine(kids[0]) ? [] : kids), ...blocks] };
    });
  }
  const off = where.side === "after" ? 1 : 0;
  if (here.type === "column") blocks = asColumns(blocks);
  return editList(doc, where.id, (list, at) => [...list.slice(0, at + off), ...blocks, ...list.slice(at + off)]);
}

const idsOf = (blocks: Block[]) => blocks.map((b) => b.id);

// ── the edits ───────────────────────────────────────────────────────────────

/** A numbered item put after another one is its next: it carries no number of its own. */
function counted(list: Block[], fresh: Set<string>): Block[] {
  return list.map((b, i) => {
    const kids = b.children?.length ? counted(b.children, fresh) : b.children;
    const next = kids === b.children ? b : { ...b, children: kids };
    if (!fresh.has(b.id) || b.type !== "numberedListItem" || b.props?.start === undefined || list[i - 1]?.type !== "numberedListItem") return next;
    const props = { ...b.props };
    delete props.start;
    return { ...next, props };
  });
}

export function insertBlocks(doc: Block[], where: Where, blocks: Block[]): Edited {
  const fresh = withIds(blocks);
  // An empty note is one empty line: what is added takes its place.
  const base = doc.length && doc.every(isEmptyLine) && (where === "start" || where === "end"
    || doc.some((b) => b.id === (where as { id: string }).id)) ? [] : null;
  const out = base ? fresh : place(doc, where, fresh);
  return { doc: base ? out : counted(out, new Set(idsOf(fresh))), landed: idsOf(fresh) };
}

export function deleteBlocks(doc: Block[], ids: string[], section = false): Edited {
  const runs = unitsOf(doc, ids, section).flat();
  if (!runs.length) throw new EditError("There is nothing to remove.");
  return { doc: tidy(removeIds(doc, new Set(idsOf(runs)))), landed: [] };
}

/** The note's empty lines (the one at its end stays: the editor keeps it). */
export function emptyLines(doc: Block[], within?: Set<string>): string[] {
  const out: string[] = [];
  walk(doc, (b, parents) => {
    if (isEmptyLine(b) && (!within || within.has(b.id))
      && !parents.some((p) => ["callout", "column"].includes(p.type) && (p.children ?? []).length === 1)) out.push(b.id);
  });
  if (doc.length && out[out.length - 1] === doc[doc.length - 1].id) out.pop();
  return out;
}

/** Blocks moved (or copied) to a place, in the order given. Without a place: put in this
 *  order where they are now, each in a place one of them had (a sort, a swap). */
export function moveBlocks(doc: Block[], ids: string[], to: Where | null,
                           opts: { section?: boolean; copy?: boolean; sort?: string } = {}): Edited {
  let units = unitsOf(doc, ids, opts.section);
  if (opts.sort && units.length) {
    const words = new Map<Block[], string>(units.map((u) => [u, wordsOf(u[0]).trim()]));
    units = [...units].sort((a, b) => order(doc, a[0].id) - order(doc, b[0].id));
    if (opts.sort === "reverse") units.reverse();
    else units.sort((a, b) => (opts.sort === "z-a" ? -1 : 1) * words.get(a)!.localeCompare(words.get(b)!, undefined, { numeric: true, sensitivity: "base" }));
    if (units.length > 1 && units.some((u) => u.some((b) => locate(doc, b.id)?.list !== locate(doc, units[0][0].id)?.list))) {
      throw new EditError("Those blocks are not in one list: sort one list at a time.");
    }
  }
  if (!units.length) throw new EditError("There is nothing to move.");
  if (opts.copy) {
    // Without a place, a copy goes right below what it copies.
    const last = units[units.length - 1];
    const copies = units.flat().map(withNewIds);
    return { doc: place(doc, to ?? { id: last[last.length - 1].id, side: "after" }, copies), landed: idsOf(copies) };
  }
  const moving = new Set(units.flat().map((b) => b.id));
  if (!to) {
    if (units.length < 2) throw new EditError("Say where it goes: after, before or inside which block.");
    const inPage = [...units].sort((a, b) => order(doc, a[0].id) - order(doc, b[0].id));
    const marks = inPage.map((u) => ({ id: `mark-${newId()}`, type: "paragraph", props: {}, content: [], children: [] as Block[], for: u[0].id }));
    let out = doc;
    marks.forEach((m, i) => { out = editList(out, inPage[i][0].id, (list, at) => [...list.slice(0, at), m, ...list.slice(at)]); });
    out = removeIds(out, moving);
    marks.forEach((m, i) => { out = editList(out, m.id, (list, at) => [...list.slice(0, at), ...units[i], ...list.slice(at + 1)]); });
    return { doc: tidy(out), landed: idsOf(units.flat()) };
  }
  let dest: Where = to;
  if (typeof to !== "string") {
    if (units.flat().some((b) => b.id !== to.id && holds([b], to.id)) || (to.side === "inside" && moving.has(to.id))) {
      throw new EditError("It can't be moved into itself.");
    }
    if (moving.has(to.id)) {
      // Beside one of the moved blocks: the nearest one that stays put says where.
      const p = must(doc, to.id);
      const prev = p.list.slice(0, p.at).reverse().find((b) => !moving.has(b.id));
      const next = p.list.slice(p.at).find((b) => !moving.has(b.id));
      if (prev) dest = { id: prev.id, side: "after" };
      else if (next) dest = { id: next.id, side: "before" };
      else return moveBlocks(doc, ids, null, opts);
    } else if (to.side === "inside") {
      // The section's end is found without what is being moved.
      const p = must(doc, to.id);
      const here = p.list[p.at];
      if (here.type === "heading" && !here.props?.isToggleable && !(here.children ?? []).length) {
        const run = sectionRun(p.list, p.at).filter((b) => !moving.has(b.id));
        dest = { id: run[run.length - 1].id, side: "after" };
      }
    }
  }
  const without = removeIds(doc, moving);
  const gone = typeof dest !== "string" && !holds(without, dest.id);
  if (gone) throw new EditError("It can't be moved into itself.");
  return { doc: tidy(place(without, dest, units.flat())), landed: idsOf(units.flat()) };
}

/** A block's words; a box's, its first line's. */
function wordsOf(b: Block): string {
  const own = Array.isArray(b.content) ? b.content.map((c: Block) => c.text ?? (c.type === "link" ? (Array.isArray(c.content) ? c.content : []).map((x: Block) => x.text ?? "").join("") : c.props?.latex ?? "")).join("") : "";
  return own || (b.children?.length ? wordsOf(b.children[0]) : String(b.props?.title ?? b.props?.caption ?? b.props?.latex ?? ""));
}

function order(doc: Block[], id: string): number {
  let n = 0, at = -1;
  walk(doc, (b) => { if (b.id === id) at = n; n++; });
  return at;
}

/** What a rewrite should not lose of the block it rewrites: its colours, alignment, tick. */
const KEEP_PROPS = ["textColor", "backgroundColor", "textAlignment", "checked", "calloutIcon", "start"];
const DEFAULTS: Record<string, unknown> = { textColor: "default", backgroundColor: "default", textAlignment: "left",
  checked: false, calloutIcon: "", start: undefined };

function carry(old: Block, fresh: Block): Block {
  if (old.type !== fresh.type) return fresh;
  const props = { ...fresh.props };
  for (const k of KEEP_PROPS) {
    if (old.props?.[k] !== undefined && (props[k] === undefined || props[k] === DEFAULTS[k])) props[k] = old.props[k];
  }
  if (old.type === "interactive") {
    // New code in a live block: its title (when no new one is given), size and view stay.
    const named = props.title && !["Diagram", "Interactive"].includes(String(props.title));
    const { title, height, width, view } = { ...fresh.props, ...old.props };
    return { ...fresh, props: { ...props, title: named ? props.title : title,
      ...Object.fromEntries(Object.entries({ height, width, view }).filter(([, v]) => v !== undefined)) } };
  }
  if (old.type === "table" && old.content?.columnWidths && fresh.content?.columnWidths?.length === old.content.columnWidths.length) {
    return { ...fresh, props, content: { ...fresh.content, columnWidths: old.content.columnWidths } };
  }
  return { ...fresh, props };
}

const LIST_TYPES = new Set(["bulletListItem", "numberedListItem", "checkListItem", "toggleListItem"]);

/** One block (or a run of them, or a section) rewritten. The first new block keeps the old
 *  one's id, so its page link and its mark in a plan stay. */
export function replaceBlocks(doc: Block[], run: Block[], blocks: Block[]): Edited {
  if (!blocks.length) throw new EditError("The new version could not be read.");
  const old = run[0];
  let fresh = withIds(blocks);
  if (run.length === 1) {
    const kids = old.children ?? [];
    if (old.type === "heading" && old.props?.isToggleable && fresh[0].type === "heading"
        && !(fresh[0].children ?? []).length) {
      // A toggle heading rewritten as a plain one with its text after it: still a toggle.
      const [head, ...rest] = fresh;
      fresh = [{ ...head, props: { ...head.props, isToggleable: true }, children: rest.length ? rest : kids }];
    } else if (fresh.length === 1 && kids.length && !(fresh[0].children ?? []).length
        && (fresh[0].type === old.type || (LIST_TYPES.has(old.type) && LIST_TYPES.has(fresh[0].type)))) {
      fresh = [{ ...fresh[0], children: kids }];         // its own line changed: what is under it stays
    }
    if (fresh.length === 1) fresh = [carry(old, fresh[0])];
  }
  // Blocks put back as themselves (pictures, live blocks) keep their ids when they are free.
  const used = new Set<string>();
  const free = new Set<string>();
  walk(doc, (b) => used.add(b.id));
  walk(run, (b) => free.add(b.id));
  const settle = (list: Block[]): Block[] => list.map((b) => ({
    ...b, id: used.has(b.id) && !free.has(b.id) ? newId() : b.id, children: settle(b.children ?? []) }));
  fresh = settle(fresh);
  let taken = false;
  walk(fresh, (b) => { if (b.id === old.id) taken = true; });
  if (!taken) fresh = [{ ...fresh[0], id: old.id }, ...fresh.slice(1)];
  const gone = new Set(idsOf(run.slice(1)));
  let out = editList(doc, old.id, (list, at) => [...list.slice(0, at), ...fresh, ...list.slice(at + 1)]);
  if (gone.size) out = removeIds(out, new Set([...gone].filter((id) => !holds(fresh, id))));
  return { doc: tidy(out), landed: idsOf(fresh) };
}

// ── boxes: callouts, toggles, columns ───────────────────────────────────────

export interface WrapOptions { title?: string; callout?: string; icon?: string; level?: number; color?: string }

const text = (t: string): Block[] => (t ? [{ type: "text", text: t, styles: {} }] : []);

/** Blocks put in a box, in page order, where the first of them is. */
export function wrapBlocks(doc: Block[], ids: string[], kind: string, o: WrapOptions = {}, section = false): Edited {
  const units = unitsOf(doc, ids, section).sort((a, b) => order(doc, a[0].id) - order(doc, b[0].id));
  const inner = units.flat();
  if (!inner.length) throw new EditError("There is nothing to put in it.");
  let box: Block;
  if (kind === "columns") {
    const many = units.length > 1 ? units : inner.map((b) => [b]);
    if (many.length < 2) throw new EditError("Columns need two blocks or more.");
    if (inner.some((b) => ["columnList", "column"].includes(b.type))) throw new EditError("They are in columns already: move blocks between the columns.");
    if (inner.some((b) => locate(doc, b.id)!.parents.length)) {
      if (inner.some((b) => locate(doc, b.id)!.parents.some((p) => p.type === "column"))) throw new EditError("They are in columns already: move blocks between the columns.");
      throw new EditError("Columns stand at the note's own level: move the blocks out first.");
    }
    box = { id: newId(), type: "columnList", props: {}, children: many.map((u) => ({ id: newId(), type: "column", props: { width: 1 }, children: u })) };
  } else if (kind === "callout") {
    box = { id: newId(), type: "callout", props: { calloutType: o.callout || "NOTE", calloutIcon: o.icon || "" }, children: inner };
    if (o.title) box = { ...box, children: [{ id: newId(), type: "paragraph", props: {}, content: [{ type: "text", text: o.title, styles: { bold: true } }], children: [] }, ...inner] };
  } else if (kind === "toggle") {
    box = { id: newId(), type: "toggleListItem", props: {}, content: text(o.title || "Details"), children: inner };
  } else if (kind === "toggle_heading") {
    box = { id: newId(), type: "heading", props: { level: o.level || 3, isToggleable: true }, content: text(o.title || "Details"), children: inner };
  } else throw new EditError(`Nothing is called ${kind}.`);
  const at = `mark-${newId()}`;
  const mark = { id: at, type: "paragraph", props: {}, content: [], children: [] };
  let out = editList(doc, inner[0].id, (list, i) => [...list.slice(0, i), mark, ...list.slice(i)]);
  out = removeIds(out, new Set(idsOf(inner)));
  out = editList(out, at, (list, i) => [...list.slice(0, i), box, ...list.slice(i + 1)]);
  return { doc: tidy(out), landed: [box.id] };
}

/** A box opened: what is in it takes its place (a toggle's title stays as a line). */
export function unwrapBlocks(doc: Block[], ids: string[]): Edited {
  let out = doc;
  const landed: string[] = [];
  const asked = new Set(ids);
  for (const id of ids) {
    const p = must(out, id);
    const b = p.list[p.at];
    const isBox = ["columnList", "column", "callout"].includes(b.type) || (b.children ?? []).length;
    const box = [...p.parents].reverse().find((x) => x.type !== "column");
    if (!isBox && box) {
      // What is in a box, named instead of the box: the box opened when that is all it
      // holds, else the block taken out of it.
      const inside = box.type === "columnList" ? box.children.flatMap((c: Block) => c.children ?? []) : box.children;
      if (inside.every((x: Block) => asked.has(x.id))) {
        if (id === inside[0].id) {
          const r = unwrapBlocks(out, [box.id]);
          out = r.doc;
          landed.push(...r.landed.filter((x) => !landed.includes(x)));
        }
      } else {
        const last = [...ids].slice(0, ids.indexOf(id)).reverse().find((x) => landed.includes(x));
        out = tidy(place(removeIds(out, new Set([id])), { id: last ?? box.id, side: "after" }, [b]));
        landed.push(id);
      }
      continue;
    }
    let inner: Block[];
    if (b.type === "columnList") inner = (b.children ?? []).flatMap((c: Block) => c.children ?? []);
    else if (b.type === "column") {
      // Some of the columns, or one: the columns they are.
      const list = p.parents[p.parents.length - 1];
      const r = unwrapBlocks(out, [list.id]);
      const left = ids.filter((x) => x !== id && !list.children.some((c: Block) => c.id === x));
      return left.length ? (() => { const more = unwrapBlocks(r.doc, left); return { doc: more.doc, landed: [...r.landed, ...more.landed] }; })() : r;
    }
    else if (b.type === "callout") inner = b.children ?? [];
    else if ((b.children ?? []).length) {
      const plain = b.type === "toggleListItem" ? { ...b, type: "paragraph" }
        : b.type === "heading" ? { ...b, props: { ...b.props, isToggleable: false } } : b;
      inner = [{ ...plain, children: [] }, ...b.children];
    } else throw new EditError("That block is not a box: there is nothing in it.");
    if (!inner.length) inner = [{ id: newId(), type: "paragraph", props: {}, content: [], children: [] }];
    landed.push(...idsOf(inner));
    out = editList(out, id, (list, at) => [...list.slice(0, at), ...inner, ...list.slice(at + 1)]);
  }
  return { doc: out, landed };
}
