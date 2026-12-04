// One open note the chat can change: its operations (services/agent/note_tools.py) applied
// to the editor, remembered, undone and done again. The note pane and the test lab
// (evals/editor.eval.ts) run this same code.
import { type Block, type Edited, EditError, deleteBlocks, emptyLines, find, insertBlocks, locate, moveBlocks, must,
  replaceBlocks, runOf, sectionRun, unitsOf, unwrapBlocks, walk, type Where, wrapBlocks } from "./noteTree";
import { type EditorLike, duplicated, reconcile, swapChange } from "./noteReconcile";
import { editText, type TextEdit } from "./noteText";
import { formatBlocks, type FormatSet } from "./noteFormat";
import { editTable, type TableEdit } from "./noteTable";
import type { NoteOp, OpResult } from "./noteOps";

export interface RunnerEditor extends EditorLike {
  /** The AI's HTML as blocks (source items and kept blocks put back). */
  parse: (html: string, op: NoteOp) => Promise<Block[]>;
  /** Blocks as HTML the AI can write back. */
  html: (blocks: Block[]) => Promise<string>;
  title?: () => string;
  setTitle?: (title: string) => void | Promise<void>;
  icon?: () => string;
  setIcon?: (icon: string) => void | Promise<void>;
}

/** A change the chat made, and what taking it back needs. */
export interface Change {
  /** Its name for the chat ("c3"): some gateways number calls from 0 in every reply. */
  key: string;
  op: NoteOp;
  /** Which request it was part of. */
  turn: string;
  before: Block[];
  after: Block[];
  page?: { title?: [string, string]; icon?: [string, string] };
  landed: string[];
  undone: boolean;
}

const KEPT_CHANGES = 60;

/** A block's words, its inner blocks' too. */
const plainWords = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

function said(b: Block): string {
  const own = (c: unknown): string => Array.isArray(c) ? c.map((x: Block) => x?.text ?? (x?.props?.latex || own(x?.content))).join("") : "";
  return [own(b.content), ...(b.children ?? []).map(said)].join(" ").replace(/\s+/g, " ").trim();
}

export class NoteRunner {
  changes: Change[] = [];
  private count = 0;
  private told = new Set<string>();
  constructor(private ed: RunnerEditor) {}

  /** The blocks of the last changes still standing (the tint). */
  landed(skip: (opId: string) => boolean): string[] {
    return this.changes.flatMap((c) => (c.undone || skip(c.op.id) ? [] : c.landed));
  }

  change(opId: string): Change | undefined { return [...this.changes].reverse().find((c) => c.op.id === opId); }

  async read(op: NoteOp): Promise<OpResult> {
    const doc = this.ed.document;
    let blocks: Block[];
    if (op.ids?.length) {
      // Headings asked for one by one are their sections, as with one.
      blocks = unitsOf(doc, op.ids, op.section !== false).flat();
    } else {
      const target = must(doc, op.target ?? "");
      const b = target.list[target.at];
      blocks = op.through ? runOf(doc, b.id, op.through) : b.type === "heading" ? sectionRun(target.list, target.at) : [b];
    }
    const html = await this.ed.html(blocks);
    const live: Record<string, string> = {};
    if (blocks.length <= 6) walk(blocks, (b) => { if (b.type === "interactive") live[String(b.id).slice(0, 8)] = String(b.props?.html ?? "").slice(0, 12000); });
    return { ok: true, html, ...(Object.keys(live).length ? { data: { live_code: live } } : {}) };
  }

  private where(op: NoteOp): Where | null {
    const say = (id: string, side: "after" | "before" | "inside"): Where => {
      if (side !== "inside" && (id === "start" || id === "end")) return id;
      if (!find(this.ed.document, id)) throw new EditError("The place it was meant for is no longer in the note.");
      return { id, side };
    };
    if (op.inside) return say(op.inside, "inside");
    if (op.before) return say(op.before, "before");
    if (op.after) return say(op.after, "after");
    return null;
  }

  /** "Bring the quote back", done by writing it again: it has a place, a look and an id to come back to. */
  private cameBack(op: NoteOp, blocks: Block[]): void {
    const words = blocks.map(said).filter(Boolean);
    const name = words.join("\n");
    if (name.length < 4 || this.told.has(name)) return;
    for (const c of [...this.changes].reverse()) {
      if (c.undone || c.op.action !== "delete") continue;
      const gone: Block[] = [];
      walk(c.before, (b, parents) => { if (!parents.some((p) => gone.includes(p)) && said(b) && !find(c.after, b.id) && !find(this.ed.document, b.id)) gone.push(b); });
      if (!words.every((w) => gone.some((g) => plainWords(said(g)) === plainWords(w)))) continue;
      if (c.turn === (op.turn || op.id)) return;            // taken out and put elsewhere in one request
      const first = gone.find((g) => words.some((w) => plainWords(w) === plainWords(said(g))))!;
      const at = locate(c.before, first.id)!;
      // The nearest neighbour still there. None: its place is gone too, nothing to say.
      const there = (b?: Block) => !!b && !!find(this.ed.document, b.id);
      const prev = at.list.slice(0, at.at).reverse().find(there), next = at.list.slice(at.at + 1).find(there);
      const parent = at.parents.at(-1);
      if (!prev && !next && !there(parent)) continue;
      const spot = (b: Block) => `${String(b.id).slice(0, 8)} (“${said(b).slice(0, 40)}”)`;
      this.told.add(name);                                  // said once: after that it is what they want
      throw new EditError(gone.length === words.length
        ? `You deleted that in an earlier request (change ${c.key}). To put it back as it was, where it was: note.undo with change "${c.key}".`
        : `You deleted that in an earlier request, with other blocks. Put it back where it was: ${prev ? `after ${spot(prev)}` : next ? `before ${spot(next)}` : `inside ${spot(parent!)}`}.`);
    }
  }

  private async edit(doc: Block[], op: NoteOp): Promise<Edited> {
    const named = op.ids ?? (op.target ? (op.through ? runOf(doc, op.target, op.through).map((b) => b.id) : [op.target]) : []);
    // A column moved, boxed or rewritten: what is in it.
    const parts = named.map((id) => find(doc, id));
    const owner = named.length && parts.every((b) => b?.type === "column") ? locate(doc, named[0])?.parents.at(-1) : undefined;
    // The columns themselves: put in another order, or one beside another.
    if (op.action === "move" && owner && !op.copy && named.every((id) => locate(doc, id)?.parents.at(-1)?.id === owner.id)) {
      const to = this.where(op);
      const beside = to && typeof to !== "string" ? (to.side === "inside" ? null : find(owner.children ?? [], to.id)) : null;
      if (op.sort || !to || beside?.type === "column") return moveBlocks(doc, named, to, { sort: op.sort });
    }
    const ids = !["move", "wrap", "replace", "format"].includes(op.action) ? named : named.flatMap((id) => {
      const b = find(doc, id);
      return b?.type === "column" && !(op.action === "format" && op.set?.width !== undefined) ? (b.children ?? []).map((c: Block) => c.id) : [id];
    });
    const need = () => { if (!ids.length) throw new EditError("Say which blocks (`ids`)."); for (const id of ids) must(doc, id); return ids; };
    switch (op.action) {
      case "insert": {
        const blocks = await this.ed.parse(op.html ?? "", op);
        if (!blocks.length) throw new EditError("Nothing could be added.");
        this.cameBack(op, blocks);
        return insertBlocks(this.ed.document, this.where(op) ?? "end", blocks);
      }
      case "replace": {
        need();
        const run = op.section ? unitsOf(doc, ids, true).flat() : ids.map((id) => { const p = must(doc, id); return p.list[p.at]; });
        const p = must(doc, run[0].id);
        for (const [i, b] of run.entries()) {
          if (p.list[p.at + i]?.id !== b.id) throw new EditError("Those blocks are not side by side: replace them one at a time.");
        }
        const blocks = await this.ed.parse(op.html ?? "", op);
        return replaceBlocks(this.ed.document, run, blocks);
      }
      case "delete": return deleteBlocks(doc, need(), op.section);
      case "move": return moveBlocks(doc, need(), this.where(op), { section: op.section, copy: op.copy, sort: op.sort });
      case "format": {
        // The text in a box "as a normal paragraph", which it is already: without the box.
        const box = op.set?.type === "paragraph" ? locate(doc, need()[0])?.parents.at(-1) : undefined;
        if (box?.type === "callout" && (box.children ?? []).length === ids.length
          && box.children.every((k: Block) => k.type === "paragraph" && ids.includes(k.id))) {
          const r = formatBlocks(doc, [box.id], op.set as FormatSet, op.section);
          return { ...r, data: { ...r.data, note: "The box itself is gone; its text stands in its place. Nothing is left to remove." } };
        }
        return formatBlocks(doc, need(), (op.set ?? {}) as FormatSet, op.section);
      }
      case "text": return editText(doc, { ...(op.text as TextEdit), ...(ids.length ? { ids } : {}) });
      case "table": return editTable(doc, need()[0], (op.table ?? {}) as TableEdit);
      case "wrap": {
        const w = op.wrap ?? { kind: "" };
        // "Hide the code and the formula in a toggle called Details", one call for each: one toggle.
        const last = this.changes.at(-1);
        const made = w.title && last && !last.undone && last.op.action === "wrap" && op.turn && last.turn === op.turn
          && last.op.wrap?.kind === w.kind && last.op.wrap.title === w.title ? locate(doc, last.landed[0] ?? "") : null;
        if (made && need()[0] === made.list[made.at + 1]?.id) {
          const r = moveBlocks(doc, ids, { id: made.list[made.at].id, side: "inside" }, { section: op.section });
          return { ...r, data: { ...r.data, note: `Put in the “${w.title}” made just before it: one ${w.kind}, not two.` } };
        }
        return wrapBlocks(doc, need(), w.kind, w, op.section);
      }
      case "unwrap": {
        const r = unwrapBlocks(doc, need());
        return { ...r, data: { note: "The box itself is gone; what was in it stands in its place. Nothing is left to remove." } };
      }
      default: throw new EditError(`This page can't do “${op.action}” yet: reload it.`);
    }
  }

  async apply(op: NoteOp): Promise<OpResult> {
    if (op.action === "read") return this.read(op);
    if (op.action === "undo") return this.takeBack(op);
    if (op.action === "page") return this.page(op);
    const r = await this.edit(this.ed.document, op);
    const before = this.ed.document;
    const twice = duplicated(r.doc);
    if (twice.length) throw new EditError("That would put a block in the note twice.");
    reconcile(this.ed, r.doc);
    const after = this.ed.document;
    if (after === before || JSON.stringify(after) === JSON.stringify(before)) {
      return { ok: true, landed: [], data: { ...r.data, unchanged: true } };
    }
    const landed = r.landed.filter((id) => locate(after, id));
    if (r.landed.length && !landed.length) throw new EditError("The editor did not take it.");
    const key = this.remember({ op, turn: op.turn || op.id, before, after, landed, undone: false });
    return { ok: true, landed, data: { ...r.data, change: key } };
  }

  private async page(op: NoteOp): Promise<OpResult> {
    const p = op.page ?? {};
    const was: NonNullable<Change["page"]> = {};
    if (p.title !== undefined) {
      if (!this.ed.setTitle || !this.ed.title) throw new EditError("This page's title can't be changed from here.");
      if (p.title === this.ed.title()) throw new EditError("That is its title already.");
      was.title = [this.ed.title(), p.title];
      await this.ed.setTitle(p.title);
    }
    if (p.icon !== undefined) {
      if (!this.ed.setIcon || !this.ed.icon) throw new EditError("This page's icon can't be changed from here.");
      was.icon = [this.ed.icon(), p.icon];
      await this.ed.setIcon(p.icon);
    }
    if (!was.title && !was.icon) throw new EditError("Say the new title.");
    const doc = this.ed.document;
    this.remember({ op, turn: op.turn || op.id, before: doc, after: doc, page: was, landed: [], undone: false });
    return { ok: true, landed: [], data: { ...p } };
  }

  private remember(c: Omit<Change, "key">): string {
    const key = `c${++this.count}`;
    this.changes.push({ key, ...c });
    if (this.changes.length > KEPT_CHANGES) this.changes.shift();
    return key;
  }

  /** One change taken back, or done again. Throws when that part was changed since. */
  async swap(c: Change): Promise<void> {
    const [from, to] = c.undone ? [c.before, c.after] : [c.after, c.before];
    if (c.page) {
      const pick = c.undone ? 1 : 0;
      if (c.page.title) await this.ed.setTitle?.(c.page.title[pick]);
      if (c.page.icon) await this.ed.setIcon?.(c.page.icon[pick]);
    } else {
      const next = swapChange(this.ed.document, from, to);
      if (duplicated(next).length) throw new EditError("What it would put back is in the note already.");
      reconcile(this.ed, next);
    }
    c.undone = !c.undone;
  }

  private async takeBack(op: NoteOp): Promise<OpResult> {
    const redo = !!op.redo;
    const pool = [...this.changes].reverse().filter((c) => c.undone === redo);
    if (redo) pool.reverse();
    let list: Change[];
    if (op.change) {
      list = pool.filter((c) => c.key === op.change || c.op.id === op.change);
      // Named by something else ("last", its block): the last change of this request.
      if (!list.length && !/^c\d+$/.test(op.change) && pool[0] && pool[0].turn === op.turn) list = pool.slice(0, 1);
      if (!list.length) return { ok: false, error: redo ? "that change is not one that was undone" : "there is no such change to take back (it was undone already, or the page was reloaded)" };
    } else if (op.steps) list = pool.slice(0, op.steps);
    else {
      // What the last request changed; its own last change when this request made some.
      const turn = pool[0]?.turn;
      list = !redo && turn === op.turn ? pool.slice(0, 1) : pool.filter((c) => c.turn === turn);
    }
    if (!list.length) {
      return { ok: false, error: redo ? "nothing was undone that could be done again"
        : "there is no change of yours left to take back since this page was opened (the student can use Ctrl+Z, or the page's version history)" };
    }
    const done: string[] = [], ids: string[] = [];
    for (const c of list) {
      try { await this.swap(c); done.push(c.op.summary); ids.push(c.op.id); }
      catch (e) {
        const error = e instanceof Error ? e.message : "it could not be undone";
        if (!done.length) return { ok: false, error };
        return { ok: true, data: { [redo ? "done_again" : "taken_back"]: done, not_done: error }, ids };
      }
    }
    return { ok: true, data: { [redo ? "done_again" : "taken_back"]: done }, ids };
  }

  /** The note's empty lines, for the chat. */
  empties(): string[] { return emptyLines(this.ed.document); }
}
