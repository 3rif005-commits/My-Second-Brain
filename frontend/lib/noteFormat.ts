// How blocks look and what they are, changed without rewriting their words
// (lib/noteTree.ts): type, level, toggle, colour, alignment, tick, box, language, size.
import {
  type Block, type Edited, EditError, editBlock, editList, locate, must, newId, removeIds, sectionRun, tidy, walk, wrapBlocks,
} from "./noteTree";
import { editText, fromUnits, toUnits } from "./noteText";

export interface FormatSet {
  type?: "paragraph" | "heading" | "bullet" | "numbered" | "todo" | "toggle" | "quote" | "code" | "callout" | "math";
  level?: number;
  toggle?: boolean;
  text_color?: string;
  background?: string;
  align?: string;
  checked?: boolean;
  callout?: string;
  icon?: string;
  language?: string;
  caption?: string;
  title?: string;
  width?: number;                // percent of the page
  height?: number;               // a live block's, px
  view?: string;                 // a live block's: preview, code, split
  wrap?: boolean;                // long lines of code
  start?: number;                // a numbered list's first number
  number?: boolean;              // titles: numbered in page order (again); false: their numbers taken off
  bold?: boolean; italic?: boolean; underline?: boolean; strike?: boolean;   // all its words
}

/** The page's text column, for sizes in percent. */
export const PAGE_WIDTH = 700;

const TYPES: Record<string, string> = { paragraph: "paragraph", heading: "heading", bullet: "bulletListItem",
  numbered: "numberedListItem", todo: "checkListItem", toggle: "toggleListItem", quote: "quote", code: "codeBlock",
  callout: "callout", math: "math" };
const LISTS = new Set(["bulletListItem", "numberedListItem", "checkListItem", "toggleListItem"]);
const TEXT = new Set(["paragraph", "heading", "quote", ...LISTS]);
const MEDIA = new Set(["image", "video", "audio", "file"]);
const ALIGNED = new Set(["paragraph", "heading", "bulletListItem", "numberedListItem", "checkListItem", "toggleListItem", "image", "video"]);
const COLORED = new Set(["paragraph", "heading", "quote", ...LISTS]);
const WITH_BACKGROUND = new Set([...COLORED, "image", "video", "audio", "file"]);

/** A box's colour is its kind (components/editor/customBlocks.tsx, CALLOUT_PALETTE). */
const KIND_OF_COLOR: Record<string, string> = { blue: "OVERVIEW", gray: "NOTE", default: "NOTE", green: "TIP", yellow: "IMPORTANT",
  orange: "WARNING", red: "CAUTION", purple: "FORMULA", brown: "ANALOGY", pink: "EXAM" };
export const ICON_OF_KIND: Record<string, string> = { OVERVIEW: "📋", NOTE: "ℹ️", TIP: "💡", IMPORTANT: "❗", WARNING: "⚠️",
  CAUTION: "🛑", FORMULA: "📐", ANALOGY: "💭", EXAM: "🎯" };

const NAMES: Record<string, string> = { paragraph: "a paragraph", heading: "a heading", bulletListItem: "a bullet",
  numberedListItem: "a numbered item", checkListItem: "a to-do", toggleListItem: "a toggle", quote: "a quote",
  codeBlock: "code", callout: "a callout", math: "a formula", image: "a picture", table: "a table", divider: "a divider",
  interactive: "a live block", columnList: "columns", database: "a database", button: "a button", checkpoint: "a source pill" };
const name = (b: Block) => NAMES[b.type] ?? b.type;

const MATH_FUNCS = new Set(["sin", "cos", "tan", "log", "ln", "exp", "max", "min", "lim", "sum", "det", "mod"]);
/** A line written in words made a formula: its words stay words. Read as LaTeX, "waiting time" became
 *  the italic letters w·a·i·t…, spaces gone (live 2026-12-04). Already LaTeX (a backslash): as it is. */
export function wordsAsText(latex: string): string {
  if (latex.includes("\\")) return latex;
  return latex.replace(/[A-Za-z\u00C0-\u024F]{2,}(?:\s+[A-Za-z\u00C0-\u024F]{2,})*/g,
    (m) => (MATH_FUNCS.has(m) ? `\\${m}` : `\\text{${m}}`));
}

const textOf = (b: Block): string => (b.type === "math" ? String(b.props?.latex ?? "")
  : toUnits(b.content).map((u) => u.s).join(""));

// ── type ────────────────────────────────────────────────────────────────────

const sharedProps = (b: Block) => {
  const { textColor, backgroundColor, textAlignment } = b.props ?? {};
  return { ...(textColor ? { textColor } : {}), ...(backgroundColor ? { backgroundColor } : {}), ...(textAlignment ? { textAlignment } : {}) };
};

/** A text block as another kind of text block: its words, colours and id stay. */
function retype(b: Block, type: string, set: FormatSet): Block {
  const props: Record<string, unknown> = { ...sharedProps(b) };
  if (type === "heading") {
    props.level = set.level ?? (b.type === "heading" ? b.props?.level ?? 2 : 2);
    props.isToggleable = set.toggle ?? (b.type === "toggleListItem" ? !!(b.children ?? []).length : !!b.props?.isToggleable);
  }
  if (type === "checkListItem") props.checked = set.checked ?? b.props?.checked ?? false;
  if (type === "quote") delete props.textAlignment;
  return { ...b, type, props };
}

interface Out { doc: Block[]; landed: string[]; skipped: string[] }

/** What was under a block that can't show it as its own comes after it. */
function release(doc: Block[], id: string): Block[] {
  return editList(doc, id, (list, at) => {
    const b = list[at];
    return [...list.slice(0, at), { ...b, children: [] }, ...(b.children ?? []), ...list.slice(at + 1)];
  });
}

/** A plain heading's section goes inside it: a toggle heading. */
function adopt(doc: Block[], id: string): Block[] {
  return editList(doc, id, (list, at) => {
    const run = sectionRun(list, at);
    const head = list[at];
    return [...list.slice(0, at), { ...head, props: { ...head.props, isToggleable: true }, children: [...(head.children ?? []), ...run.slice(1)] },
      ...list.slice(at + run.length)];
  });
}

const para = (content: Block[]): Block => ({ id: newId(), type: "paragraph", props: {}, content, children: [] });
const textRun = (t: string): Block[] => (t ? [{ type: "text", text: t, styles: {} }] : []);

const MATH_ONLY = /^\s*\$\$?([\s\S]+?)\$?\$\s*$/;

/** One block as another kind. Returns the new doc; throws why when there is no such way. */
function change(doc: Block[], id: string, set: FormatSet): { doc: Block[]; ids: string[] } {
  const p = must(doc, id);
  const b = p.list[p.at];
  const want = TYPES[set.type!] ?? set.type!;
  const put = (blocks: Block[]) => ({
    doc: editList(doc, id, (list: Block[], at: number) => [...list.slice(0, at), ...blocks, ...list.slice(at + 1)]),
    ids: blocks.map((x) => x.id),
  });

  if (b.type === "column" || b.type === "columnList") throw new EditError("columns hold blocks: format the blocks in them");
  // A section made "a toggle": a toggle heading, or a toggle with the section in it.
  if (want === "toggleListItem" && b.type === "heading") {
    if (b.props?.isToggleable) return { doc, ids: [id] };
    return { doc: adopt(doc, id), ids: [id] };
  }
  if (want === "callout") {
    const kind = set.callout ?? (b.type === "callout" ? b.props?.calloutType : "NOTE");
    const icon = set.icon ?? (b.type === "callout" ? b.props?.calloutIcon ?? "" : "");
    const box = (children: Block[]): Block => ({ id: b.id, type: "callout", props: { calloutType: kind, calloutIcon: icon }, children });
    if (b.type === "callout") return put([{ ...b, props: { ...b.props, calloutType: kind, calloutIcon: icon } }]);
    if (LISTS.has(b.type) && b.type !== "toggleListItem") return put([box([{ ...b, id: newId() }])]);
    if (b.type === "paragraph" || b.type === "quote") {
      return put([box([{ ...para(b.content ?? []), props: b.type === "paragraph" ? b.props : sharedProps(b) }, ...(b.children ?? [])])]);
    }
    if (b.type === "heading") {
      const bold = fromUnits(toUnits(b.content).map((u) => (u.atom ? u : { ...u, styles: { ...u.styles, bold: true } })));
      return put([box([{ ...para(bold), props: sharedProps(b) }, ...(b.children ?? [])])]);
    }
    return put([box([{ ...b, id: newId() }])]);                    // a picture, code, a table… in a box
  }
  if (b.type === "callout") {
    const kids: Block[] = b.children ?? [];
    if (want === "toggleListItem") {
      const [head, ...rest] = kids;
      const title = head && TEXT.has(head.type) ? head : null;
      return put([{ id: b.id, type: "toggleListItem", props: {}, content: title?.content ?? textRun("Details"), children: title ? [...(title.children ?? []), ...rest] : kids }]);
    }
    if (!kids.length) return put([{ ...para([]), id: b.id, type: want }]);
    let out: Block[] = kids.flatMap((k, i) => (TEXT.has(k.type) && (kids.length === 1 || k.type === "paragraph" || want !== "heading" || i === 0)
      && (k.type === "paragraph" || kids.length === 1) ? changeLoose(k, set) : [k]));
    if (!out.some((x) => x.id === b.id)) out = [{ ...out[0], id: b.id }, ...out.slice(1)];
    return put(out);
  }
  if (want === "codeBlock") {
    if (b.type === "codeBlock") return { doc, ids: [id] };
    if (!TEXT.has(b.type) && b.type !== "math") throw new EditError(`${name(b)} can't become code`);
    const lines = [textOf(b)];
    const under = (list: Block[], pad: string) => { for (const c of list) { lines.push(pad + textOf(c)); under(c.children ?? [], pad + "  "); } };
    under(b.children ?? [], "  ");
    return put([{ id: b.id, type: "codeBlock", props: { language: set.language || "text" }, content: textRun(lines.join("\n")), children: [] }]);
  }
  if (want === "math") {
    if (b.type === "math") return { doc, ids: [id] };
    const words = textOf(b).trim();
    if (!TEXT.has(b.type) && b.type !== "codeBlock") throw new EditError(`${name(b)} can't become a formula`);
    const latex = (MATH_ONLY.exec(words)?.[1] ?? words).trim();
    if (b.type !== "codeBlock" && !/[=\\^_{}+/*<>]|\d\s*-/.test(latex) && (latex.match(/[A-Za-z\u00C0-\u024F]{3,}/g) ?? []).length >= 3) {
      throw new EditError("those are words, not a formula (a formula BOX is a callout: type callout, callout FORMULA)");
    }
    return put([{ id: b.id, type: "math", props: { latex: wordsAsText(latex) }, children: [] }, ...(b.children ?? [])]);
  }
  if (b.type === "codeBlock") {
    const lines = textOf(b).split("\n");
    if (LISTS.has(want) && want !== "toggleListItem") {
      const items = lines.filter((l) => l.trim()).map((l, i) => ({ id: i ? newId() : b.id, type: want, props: {}, content: textRun(l.trim()), children: [] }));
      return put(items.length ? items : [{ ...para([]), id: b.id, type: want }]);
    }
    if (want === "toggleListItem") return put([{ id: b.id, type: want, props: {}, content: textRun(set.title || "Code"), children: [{ ...b, id: newId() }] }]);
    return put([retype({ ...b, props: {}, content: textRun(lines.join("\n")) }, want, set)]);
  }
  if (b.type === "math") {
    if (want === "toggleListItem") return put([{ id: b.id, type: want, props: {}, content: textRun(set.title || "Formula"), children: [{ ...b, id: newId() }] }]);
    return put([retype({ ...b, props: {}, content: [{ type: "inlineMath", props: { latex: b.props?.latex ?? "" } }] }, want, set)]);
  }
  if (b.type === "divider" && want === "paragraph") return put([{ ...para([]), id: b.id }]);
  if (!TEXT.has(b.type)) {
    if (want === "toggleListItem") return put([{ id: b.id, type: want, props: {}, content: textRun(set.title || String(b.props?.caption || b.props?.title || "Details")), children: [{ ...b, id: newId() }] }]);
    throw new EditError(`${name(b)} can't become ${NAMES[want] ?? want} by itself: write the new form with note.replace`);
  }
  const next = retype(b, want, set);
  // Made a toggle heading: its section is found while it is still a plain one.
  const opens = want === "heading" && set.toggle === true && b.type !== "toggleListItem" && !(b.type === "heading" && b.props?.isToggleable);
  let out = put([opens ? { ...next, props: { ...next.props, isToggleable: false } } : next]);
  const kids: Block[] = b.children ?? [];
  // Only lists and toggles show what is under them; a heading only when it is a toggle.
  const shows = LISTS.has(want) || (want === "heading" && next.props.isToggleable);
  const showed = LISTS.has(b.type) || (b.type === "heading" && b.props?.isToggleable);
  if (kids.length && showed && !shows) out = { ...out, doc: release(out.doc, id) };
  if (opens) out = { ...out, doc: adopt(out.doc, id) };
  return out;
}

/** A block on its own (what was in a box) as another kind. */
function changeLoose(b: Block, set: FormatSet): Block[] {
  return change([b], b.id, set).doc;
}

// ── colour ──────────────────────────────────────────────────────────────────

const runsOf = (content: Block): Block[] => (Array.isArray(content) ? content.flatMap((c: Block) => (c.type === "link" ? c.content ?? [] : [c])) : []);

function inlineSet(content: Block, kind: "textColor" | "backgroundColor", value: string | null): Block {
  if (!Array.isArray(content)) return content;
  return fromUnits(toUnits(content).map((u) => {
    if (u.atom) return u;
    const styles = { ...u.styles };
    if (value === null) delete styles[kind]; else styles[kind] = value;
    return { ...u, styles };
  }));
}

/** Colour on a block's own line. The text's own colours: all of it one colour is that
 *  colour changed; a few words with theirs keep it, unless colours are taken off. */
function paintOwn(b: Block, kind: "textColor" | "backgroundColor", value: string): Block {
  const runs = runsOf(b.content).filter((r) => r.type === "text" && String(r.text ?? "").trim());
  const all = runs.length > 0 && runs.every((r) => r.styles?.[kind] && r.styles[kind] !== "default");
  if (value === "default") return { ...b, props: { ...b.props, [kind]: "default" }, content: inlineSet(b.content, kind, null) };
  if (kind === "backgroundColor" && all) return { ...b, content: inlineSet(b.content, kind, value), props: { ...b.props, [kind]: "default" } };
  return { ...b, props: { ...b.props, [kind]: value }, ...(all ? { content: inlineSet(b.content, kind, null) } : {}) };
}

function paint(b: Block, kind: "textColor" | "backgroundColor", value: string, told?: string[]): Block | string {
  if (b.type === "callout") {
    if (kind === "backgroundColor") {
      const was = String(b.props?.calloutType ?? "NOTE");
      // Its colour is its kind: the kind that has this colour, with the icon it had.
      if (told && KIND_OF_COLOR[value]) told.push(`a callout's colour is its kind: ${value} is the kind ${KIND_OF_COLOR[value]}. The box is ${value} now, with the icon it had: done.`);
      return { ...b, props: { ...b.props, calloutType: KIND_OF_COLOR[value] ?? was, calloutIcon: b.props?.calloutIcon || ICON_OF_KIND[was] || "" } };
    }
    return { ...b, children: (b.children ?? []).map((c: Block) => { const r = paint(c, kind, value); return typeof r === "string" ? c : r; }) };
  }
  if (b.type === "table") {
    const rows = b.content.rows.map((r: Block) => ({ ...r, cells: r.cells.map((c: Block) => cellProps(c, { [kind]: value })) }));
    return { ...b, content: { ...b.content, rows } };
  }
  if (b.type === "columnList" || b.type === "column") {
    return { ...b, children: (b.children ?? []).map((c: Block) => { const r = paint(c, kind, value); return typeof r === "string" ? c : r; }) };
  }
  if (kind === "backgroundColor" ? !WITH_BACKGROUND.has(b.type) : !COLORED.has(b.type)) return `${name(b)} has no ${kind === "textColor" ? "text" : "background"} colour`;
  return paintOwn(b, kind, value);
}

export function cellProps(cell: Block, props: Record<string, unknown>): Block {
  const full = Array.isArray(cell) ? { type: "tableCell", content: cell, props: {} } : cell;
  return { ...full, props: { colspan: 1, rowspan: 1, backgroundColor: "default", textColor: "default", textAlignment: "left", ...full.props, ...props } };
}

function align(b: Block, value: string): Block | string {
  if (b.type === "table") {
    return { ...b, content: { ...b.content, rows: b.content.rows.map((r: Block) => ({ ...r, cells: r.cells.map((c: Block) => cellProps(c, { textAlignment: value })) })) } };
  }
  if (b.type === "callout") return { ...b, children: (b.children ?? []).map((c: Block) => { const r = align(c, value); return typeof r === "string" ? c : r; }) };
  if (!ALIGNED.has(b.type)) return `${name(b)} can't be aligned in this editor`;
  return { ...b, props: { ...b.props, textAlignment: value } };
}

// ── all of it ───────────────────────────────────────────────────────────────

const WHAT: [keyof FormatSet, (b: Block) => boolean, string][] = [
  ["checked", (b) => b.type === "checkListItem", "only a to-do has a tick (type: todo makes it one)"],
  ["language", (b) => b.type === "codeBlock", "only a code block has a language"],
  ["caption", (b) => MEDIA.has(b.type), "only a picture or a file has a caption"],
  ["view", (b) => b.type === "interactive", "only a live block has a view"],
  ["height", (b) => b.type === "interactive", "only a live block has a height"],
  ["wrap", (b) => b.type === "codeBlock" || b.type === "interactive", "only code has long lines to wrap"],
  ["start", (b) => b.type === "numberedListItem", "only a numbered list has a first number"],
];

const LABEL = /^((?:(?:chapter|part|section|unit|lecture|week|step|exercise|question|chapitre|partie|exercice|étape|semaine|cours)\s+)?)(\d+(?:\.\d+)*)([.):]?)(?=\s|$|[·:–—-])/iu;

const todoOf = (doc: Block[], ids: string[], section: boolean): string[] => ids.flatMap((id) => {
  const p = must(doc, id);
  const out: string[] = [];
  walk(section ? sectionRun(p.list, p.at) : [p.list[p.at]], (b) => out.push(b.id));
  return section ? out : [id];
});

/** Titles numbered in page order: 1., 1.1, 1.2, 2. … Those that carry numbers keep their
 *  way of writing them; when none does, all get one. `false`: the numbers go. */
function numberTitles(doc: Block[], ids: string[], on: boolean): { doc: Block[]; landed: string[] } {
  const want = new Set(ids);
  const heads: Block[] = [];
  walk(doc, (b) => { if (b.type === "heading" && want.has(b.id)) heads.push(b); });
  if (!heads.length) throw new EditError("only titles are numbered: give headings");
  const words = (b: Block) => toUnits(b.content).map((u) => u.s).join("");
  const labelled = heads.filter((b) => LABEL.test(words(b)));
  if (!on && !labelled.length) throw new EditError("those titles have no numbers");
  const levels = [...new Set((labelled.length ? labelled : heads).map((b) => Number(b.props?.level ?? 2)))].sort();
  const count: number[] = [];
  let out = doc;
  const landed: string[] = [];
  for (const b of labelled.length ? labelled : heads) {
    const units = toUnits(b.content);
    const m = LABEL.exec(words(b));
    const depth = m ? m[2].split(".").length - 1 : levels.indexOf(Number(b.props?.level ?? 2));
    while (count.length < depth) count.push(1);
    count.length = depth + 1;
    count[depth] = (count[depth] ?? 0) + 1;
    const label = on ? `${m?.[1] ?? ""}${count.join(".")}${m ? m[3] : depth ? "" : "."}${m ? "" : " "}` : "";
    let cut = m ? m[0].length : 0;
    if (!on) while (cut < units.length && /[\s.:)·–—-]/.test(units[cut].s)) cut++;
    const styles = units.find((u) => !u.atom)?.styles ?? {};
    const next = fromUnits([...[...label].map((s) => ({ s, styles })), ...units.slice(cut)]);
    if (words({ ...b, content: next }) === words(b)) continue;
    out = editBlock(out, b.id, (x) => ({ ...x, content: next }));
    landed.push(b.id);
  }
  return { doc: out, landed };
}

/** Set how these blocks look, or what they are. `section`: each heading's whole section. */
export function formatBlocks(doc: Block[], ids: string[], set: FormatSet, section = false): Edited {
  const out: Out = { doc, landed: [], skipped: [] };
  let todo: string[] = [];
  const told: string[] = [];
  const s: FormatSet = { ...set };
  // A section made collapsible, or given a level: its heading's business alone.
  const whole = section && s.toggle === undefined && s.level === undefined && s.type !== "heading" && s.type !== "toggle";
  // A numbered list counts by itself.
  if (s.number && todo.length && todo.every((id) => find(doc, id)?.type === "numberedListItem")) delete s.number;
  if (s.number !== undefined) {
    const r = numberTitles(doc, todoOf(doc, ids, section), s.number);
    const rest = { ...s };
    delete rest.number;
    if (!Object.keys(rest).length) return r;
    const more = formatBlocks(r.doc, ids, rest, section);
    return { ...more, landed: [...new Set([...r.landed, ...more.landed])] };
  }
  // A section put in a box: one box around it.
  if (whole && s.type === "callout") {
    const w = wrapBlocks(doc, ids, "callout", { callout: s.callout, icon: s.icon }, true);
    return { doc: w.doc, landed: w.landed };
  }
  for (const id of ids) {
    const p = must(doc, id);
    // A section made a list (or quotes…): what is under its title, not the title.
    const run = whole ? sectionRun(p.list, p.at) : [p.list[p.at]];
    for (const b of whole && s.type && run.length > 1 ? run.slice(1) : run) if (!todo.includes(b.id)) todo.push(b.id);
  }
  if (s.callout && !s.type && !todo.some((id) => find(doc, id)?.type === "callout")) s.type = "callout";
  if (s.level !== undefined && !s.type && todo.some((id) => find(doc, id)?.type !== "heading")) s.type = "heading";
  // A list put in a box goes in one box, as the list it is.
  if (s.type === "callout") {
    const runs = consecutive(doc, todo).filter((r) => r.length > 1 && r.every((b) => LISTS.has(b.type)));
    for (const run of runs) {
      const w = wrapBlocks(out.doc, run.map((b) => b.id), "callout", { callout: s.callout, icon: s.icon });
      out.doc = w.doc;
      out.landed.push(...w.landed);
      todo = todo.filter((id) => !run.some((b) => b.id === id));
    }
  }
  // Lines made code next to each other are one piece of code.
  if (s.type === "code") {
    for (const run of consecutive(doc, todo).filter((r) => r.length > 1 && r.every((b) => TEXT.has(b.type)))) {
      const lines: string[] = [];
      for (const b of run) lines.push(textOf(b));
      out.doc = editBlock(out.doc, run[0].id, (b) => ({ ...b, type: "codeBlock", props: { language: s.language || "text" }, content: textRun(lines.join("\n")), children: [] }));
      out.doc = removeIds(out.doc, new Set(run.slice(1).map((b) => b.id)));
      out.landed.push(run[0].id);
      todo = todo.filter((id) => !run.some((b) => b.id === id));
    }
  }
  for (const id of todo) {
    if (!locate(out.doc, id)) continue;
    const before = out.doc;
    const why: string[] = [];
    let mine = [id];
    if (s.type) {
      try { const r = change(out.doc, id, s); out.doc = r.doc; mine = r.ids; }
      catch (e) { out.skipped.push(`${id.slice(0, 8)}: ${(e as Error).message}`); continue; }
    }
    for (const one of mine) {
      const set1 = (fn: (b: Block) => Block | string) => {
        let word = "";
        out.doc = editBlock(out.doc, one, (b) => { const r = fn(b); if (typeof r === "string") { word = r; return b; } return r; });
        if (word) why.push(word);
      };
      if (!s.type && s.level !== undefined) set1((b) => (b.type === "heading" ? { ...b, props: { ...b.props, level: s.level } } : b));
      if (!s.type && s.toggle !== undefined) {
        const b = find(out.doc, one)!;
        if (b.type === "heading") {
          if (s.toggle && !b.props?.isToggleable) out.doc = adopt(out.doc, one);
          else if (!s.toggle && b.props?.isToggleable) {
            out.doc = release(editBlock(out.doc, one, (x) => ({ ...x, props: { ...x.props, isToggleable: false } })), one);
          }
        } else if (s.toggle) {
          try { out.doc = change(out.doc, one, { type: "toggle" }).doc; } catch (e) { why.push((e as Error).message); }
        } else if (b.type === "toggleListItem") out.doc = release(editBlock(out.doc, one, (x) => retype(x, "paragraph", {})), one);
      }
      if (s.text_color) set1((b) => paint(b, "textColor", s.text_color!));
      if (s.background) set1((b) => paint(b, "backgroundColor", s.background!, told));
      if (s.align) set1((b) => align(b, s.align!));
      if (!s.type && s.callout) set1((b) => (b.type === "callout" ? { ...b, props: { ...b.props, calloutType: s.callout, ...(s.icon === undefined && b.props?.calloutIcon && Object.values(ICON_OF_KIND).includes(b.props.calloutIcon) ? { calloutIcon: "" } : {}) } } : "only a callout has a kind"));
      if (s.icon !== undefined && s.type !== "callout") set1((b) => (b.type === "callout" ? { ...b, props: { ...b.props, calloutIcon: s.icon } } : "only a callout has an icon"));
      for (const [key, ok, word] of WHAT) {
        if (s[key] === undefined || (key === "language" && s.type === "code")) continue;
        // A list's first number is its first item's; 1 is what it is without.
        if (key === "start") {
          const at = locate(out.doc, one)!;
          if (at.list[at.at].type === "numberedListItem" && (at.list[at.at - 1]?.type === "numberedListItem" || (s.start === 1 && !at.list[at.at].props?.start))) continue;
        }
        set1((b) => (!ok(b) ? word : key === "view" && !["preview", "code", "split"].includes(String(s.view)) ? "view is preview, code or split"
          : { ...b, props: { ...b.props, [key]: s[key] } }));
      }
      if (s.title !== undefined && !s.type) set1((b) => (b.type === "interactive" ? { ...b, props: { ...b.props, title: s.title } }
        : b.type === "button" || b.type === "checkpoint" ? { ...b, props: { ...b.props, label: s.title } }
        : MEDIA.has(b.type) ? { ...b, props: { ...b.props, name: s.title } } : "only a live block, a button or a file has a title; a heading's words change with note.text or note.replace"));
      if (s.width !== undefined) set1((b) => sized(b, s.width!));
      const look = Object.fromEntries((["bold", "italic", "underline", "strike"] as const).filter((k) => s[k] !== undefined).map((k) => [k, s[k]]));
      if (Object.keys(look).length) {
        try { out.doc = editText(out.doc, { ids: [one], style: look }).doc; } catch { why.push("there are no words in it to style"); }
      }
    }
    if (why.length) out.skipped.push(`${id.slice(0, 8)}: ${[...new Set(why)].join("; ")}`);
    if (out.doc !== before) out.landed.push(...mine.filter((x) => locate(out.doc, x)));
  }
  if (!out.landed.length && out.skipped.length) throw new EditError([...new Set(out.skipped.map((x) => x.replace(/^\w+: /, "")))].join("; ")
    + (out.skipped.some((x) => /note\.|\(type/.test(x)) ? "." : ". There is no other way here: leave it as it is and tell the student."));
  const data = { ...(told.length ? { note: told[0] } : {}), ...(out.skipped.length ? { could_not_change: out.skipped.slice(0, 8), so: "the others are done; leave these as they are and tell the student why" } : {}) };
  return { doc: tidy(out.doc), landed: out.landed, ...(Object.keys(data).length ? { data } : {}) };
}

function sized(b: Block, percent: number): Block | string {
  const part = Math.max(5, Math.min(100, percent)) / 100;
  if (b.type === "image" || b.type === "video") return { ...b, props: { ...b.props, previewWidth: Math.round(part * PAGE_WIDTH) } };
  if (b.type === "interactive") return { ...b, props: { ...b.props, width: Math.max(0.25, part) } };
  if (b.type === "column") return { ...b, props: { ...b.props, width: Number((part * 2).toFixed(2)) } };
  return `${name(b)} has no width of its own`;
}

const find = (doc: Block[], id: string): Block | undefined => { const p = locate(doc, id); return p ? p.list[p.at] : undefined; };

/** The blocks grouped in runs that stand side by side. */
function consecutive(doc: Block[], ids: string[]): Block[][] {
  const want = new Set(ids);
  const runs: Block[][] = [];
  const one = (list: Block[]) => {
    let run: Block[] = [];
    for (const b of list) {
      if (want.has(b.id)) { run.push(b); continue; }
      if (run.length) runs.push(run);
      run = [];
    }
    if (run.length) runs.push(run);
  };
  one(doc);
  walk(doc, (b) => { if (b.children?.length) one(b.children); });
  return runs;
}
