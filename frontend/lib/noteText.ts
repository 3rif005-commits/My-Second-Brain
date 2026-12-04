// Words of the note changed or styled where they are (lib/noteTree.ts): the rest of each
// block, its other styles, links and formulas are left alone.
import { type Block, type Edited, EditError, find, walk } from "./noteTree";
import { editTable } from "./noteTable";

export interface TextStyle {
  bold?: boolean; italic?: boolean; underline?: boolean; strike?: boolean; code?: boolean;
  textColor?: string; backgroundColor?: string; link?: string;
}
export interface TextEdit {
  ids?: string[];                       // these blocks (a box: what is in it); all when absent
  find?: string;                        // absent: the blocks' whole text (styles only)
  replace?: string;                     // plain text, $…$ formulas, or inline html
  style?: TextStyle;
  matchCase?: boolean; wholeWord?: boolean; regex?: boolean;
  whole?: "sentence" | "block";         // what is found grows to the sentence it is in, or to the whole text
  texts?: { id: string; replace: string }[];   // several blocks, each given its whole new text
  nth?: number;                         // only this match, counted from 1 (-1: the last)
  cells?: { rows?: number[]; columns?: number[] };   // only these cells of a table
}

type Styles = Record<string, unknown>;
interface Unit { s: string; styles: Styles; href?: string; atom?: Block }

// ── inline content ⇄ units ──────────────────────────────────────────────────

export function toUnits(content: Block): Unit[] {
  const out: Unit[] = [];
  const add = (list: Block[], href?: string) => {
    for (const c of list ?? []) {
      if (typeof c === "string") { for (const ch of c) out.push({ s: ch, styles: {}, href }); continue; }
      if (c.type === "link") add(typeof c.content === "string" ? [{ type: "text", text: c.content, styles: {} }] : c.content, c.href);
      else if (c.type === "text") { for (const ch of String(c.text ?? "")) out.push({ s: ch, styles: c.styles ?? {}, href }); }
      else if (c.type === "inlineMath") out.push({ s: `$${c.props?.latex ?? ""}$`, styles: {}, href, atom: c });
      else out.push({ s: c.type === "mention" ? `@${c.props?.noteName ?? ""}` : "\uFFFC", styles: {}, href, atom: c });
    }
  };
  add(typeof content === "string" ? [content] : Array.isArray(content) ? content : []);
  return out;
}

const key = (s: Styles) => JSON.stringify(Object.keys(s).sort().map((k) => [k, s[k]]));

export function fromUnits(units: Unit[]): Block[] {
  const out: Block[] = [];
  let link: Block | null = null;
  for (const u of units) {
    if (!u.s && !u.atom) continue;
    if (u.href === undefined || u.atom) link = null;
    else if (!link || link.href !== u.href) { link = { type: "link", href: u.href, content: [] }; out.push(link); }
    const list: Block[] = link ? link.content : out;
    if (u.atom) { out.push(u.atom); continue; }
    const last = list[list.length - 1];
    if (last?.type === "text" && key(last.styles) === key(u.styles)) last.text += u.s;
    else list.push({ type: "text", text: u.s, styles: u.styles });
  }
  return out;
}

const STYLE_TAGS: Record<string, string> = { STRONG: "bold", B: "bold", EM: "italic", I: "italic", U: "underline",
  S: "strike", DEL: "strike", STRIKE: "strike", CODE: "code" };

/** New words → units: plain text, formulas in $…$, and the note's inline tags. */
export function wordsToUnits(words: string, styles: Styles, href?: string): Unit[] {
  const out: Unit[] = [];
  const plainWords = (t: string, st: Styles, h?: string) => {
    let at = 0;
    for (const m of t.matchAll(/(?<![$\\])\$(?!\s)((?:[^$\n\\]|\\.)+?)(?<!\s)\$(?![$\d])/g)) {
      for (const ch of t.slice(at, m.index)) out.push({ s: ch, styles: st, href: h });
      out.push({ s: m[0], styles: {}, atom: { type: "inlineMath", props: { latex: m[1].trim() } } });
      at = m.index! + m[0].length;
    }
    for (const ch of t.slice(at)) out.push({ s: ch, styles: st, href: h });
  };
  if (!/<\/?(?:strong|b|em|i|u|s|del|code|a|span|br)\b/i.test(words)) { plainWords(words, styles, href); return out; }
  const doc = new DOMParser().parseFromString(`<body>${words}</body>`, "text/html");
  const visit = (n: Node, st: Styles, h?: string) => {
    if (n.nodeType === 3) { plainWords(n.textContent ?? "", st, h); return; }
    if (n.nodeType !== 1) return;
    const el = n as Element;
    if (el.tagName === "BR") { out.push({ s: "\n", styles: st, href: h }); return; }
    if (el.getAttribute("data-inline-content-type") === "inlineMath") {
      const latex = el.getAttribute("data-latex") ?? el.textContent ?? "";
      out.push({ s: `$${latex}$`, styles: {}, atom: { type: "inlineMath", props: { latex } } });
      return;
    }
    let next = st, link = h;
    if (STYLE_TAGS[el.tagName]) next = { ...st, [STYLE_TAGS[el.tagName]]: true };
    if (el.tagName === "A") link = el.getAttribute("href") ?? h;
    const type = el.getAttribute("data-style-type");
    if (type && el.getAttribute("data-value")) next = { ...next, [type]: el.getAttribute("data-value") };
    el.childNodes.forEach((c) => visit(c, next, link));
  };
  doc.body.childNodes.forEach((c) => visit(c, styles, href));
  return out;
}

function styled(u: Unit, st: TextStyle): Unit {
  const styles: Styles = { ...u.styles };
  for (const k of ["bold", "italic", "underline", "strike", "code"] as const) {
    if (st[k] === true) styles[k] = true;
    else if (st[k] === false) delete styles[k];
  }
  for (const k of ["textColor", "backgroundColor"] as const) {
    if (st[k] === undefined) continue;
    if (st[k] === "default") delete styles[k];
    else styles[k] = st[k];
  }
  const href = st.link === undefined ? u.href : st.link || undefined;
  return u.atom ? { ...u, ...(href !== u.href ? { href } : {}) } : { ...u, styles, href };
}

// ── finding ─────────────────────────────────────────────────────────────────

const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The search as a RegExp. Spaces match any run of them; whole words are letters and
 *  digits on neither side. */
export function searchFor(e: TextEdit): RegExp {
  const flags = e.matchCase ? "gu" : "giu";
  if (e.regex) {
    try { return new RegExp(e.find!, flags); }
    catch { throw new EditError(`“${e.find}” is not a valid pattern.`); }
  }
  // The outline shows a line break as ⏎.
  let src = esc(e.find!.replace(/\s*⏎\s*/g, "\n").trim() || e.find!).replace(/\s+/g, "\\s+").replace(/['’]/g, "['’]").replace(/["“”]/g, "[\"“”]");
  if (e.wholeWord !== false) {
    if (/^[\p{L}\p{N}]/u.test(e.find!.trim())) src = `(?<![\\p{L}\\p{N}])${src}`;
    if (/[\p{L}\p{N}]$/u.test(e.find!.trim())) src = `${src}(?![\\p{L}\\p{N}])`;
  }
  // The sentence the words are in: "4.5" and "e.g" do not end one.
  if (e.whole === "sentence") {
    const in1 = "(?:[^.!?…\\n]|[.!?…](?=[^\\s]))";
    src = `(?=\\S)${in1}*?${src}${in1}*[.!?…]*`;
  } else if (e.whole === "block") src = `(?<![\\s\\S])[\\s\\S]*?${src}[\\s\\S]*`;
  return new RegExp(src, flags);
}

/** "Kernel" replaced by "core" is "Core". */
function cased(found: string, words: string, asked: string): string {
  if (found === asked || !words || /[<$]/.test(words[0])) return words;
  if (found.length > 1 && found === found.toUpperCase() && found !== found.toLowerCase() && asked !== asked.toUpperCase()) return words.toUpperCase();
  if (found[0] === found[0].toUpperCase() && found[0] !== found[0].toLowerCase() && asked[0] === asked[0].toLowerCase()) {
    return words[0].toUpperCase() + words.slice(1);
  }
  return words;
}

// ── editing one piece of inline content ─────────────────────────────────────

interface Counter { seen: number; done: number; near: number }

function editUnits(units: Unit[], e: TextEdit, re: RegExp | null, n: Counter): Unit[] | null {
  if (!re) {                                        // the whole text: styles only
    if (!units.length || !e.style) return null;
    n.done++;
    return units.map((u) => styled(u, e.style!));
  }
  let str = "";
  const at: { unit: number; off: number }[] = [];
  units.forEach((u, i) => { for (let k = 0; k < u.s.length; k++) at.push({ unit: i, off: k }); str += u.s; });
  const out: Unit[] = [];
  let next = 0;                                     // first unit not yet copied
  let changed = false;
  let inner = new Map<number, string>();            // formulas changed from inside
  for (const m of str.matchAll(re)) {
    if (!m[0]) continue;
    const a = at[m.index!], z = at[m.index! + m[0].length - 1];
    const U = units[a.unit];
    const inAtom = U.atom?.type === "inlineMath" && a.unit === z.unit
      && !(a.off === 0 && z.off === U.s.length - 1);
    if (inAtom && str[m.index! - 1] === "\\") continue;          // \frac is not the word "frac"
    if (!inAtom && (U.atom && a.off !== 0 || units[z.unit].atom && z.off !== units[z.unit].s.length - 1)) continue;
    n.seen++;
    if (e.nth !== undefined && e.nth !== n.seen) continue;
    if (a.unit < next && !inAtom) continue;
    if (inAtom) {
      if (e.replace === undefined) continue;
      const latex = inner.get(a.unit) ?? U.s;
      inner.set(a.unit, latex.slice(0, a.off + latex.length - U.s.length) + e.replace + latex.slice(a.off + latex.length - U.s.length + m[0].length));
      n.done++; changed = true;
      continue;
    }
    out.push(...units.slice(next, a.unit));
    const old = units.slice(a.unit, z.unit + 1);
    const base = old.find((u) => !u.atom) ?? { s: "", styles: {} as Styles, href: old[0].href };
    let fresh = e.replace === undefined ? old
      : wordsToUnits(e.regex ? m[0].replace(new RegExp(re.source, re.flags.replace("g", "")), e.replace)
        : cased(m[0], e.replace, e.find!.trim() || e.find!), base.styles, base.href);
    if (e.style) fresh = fresh.map((u) => styled(u, e.style!));
    out.push(...fresh);
    next = z.unit + 1;
    n.done++; changed = true;
  }
  if (!changed) return null;
  out.push(...units.slice(next));
  if (inner.size) {
    const byRef = new Map([...inner].map(([i, s]) => [units[i], s]));
    const fixed = out.map((u) => {
      const s = byRef.get(u);
      return s === undefined ? u : { ...u, s, atom: { ...u.atom, props: { ...u.atom.props, latex: s.replace(/^\$|\$$/g, "") } } };
    });
    inner = new Map();
    return fixed;
  }
  return out;
}

/** A removed word leaves one space, not two, and none before a comma. */
function neat(units: Unit[], e: TextEdit): Unit[] {
  if (e.replace !== "") return units;
  const out: Unit[] = [];
  for (const u of units) {
    const last = out[out.length - 1];
    if (u.s === " " && (!last || last.s === " ")) continue;
    if (/^[.,;:!?)]$/.test(u.s) && last?.s === " ") out.pop();
    out.push(u);
  }
  while (out.length && out[out.length - 1].s === " ") out.pop();
  return out;
}

const PLAIN_PROPS: Record<string, string[]> = { math: ["latex"], interactive: ["html", "title"], image: ["caption", "name"],
  video: ["caption", "name"], audio: ["caption", "name"], file: ["caption", "name"], button: ["label"], checkpoint: ["label"] };

/** Blocks whose text is in what they hold. */
const BOXES = new Set(["callout", "columnList", "column"]);

/** One block's whole text: its kind, its colours and a style all its words had stay. */
function rewriteText(doc: Block[], e: TextEdit): Edited {
  const b = e.ids?.length === 1 ? find(doc, e.ids[0]) : null;
  if (!b) throw new EditError("Say which words to replace (`find`), or the one block this is the whole new text of.");
  const words = e.replace!;
  const key = ({ math: "latex", image: "caption", video: "caption", audio: "caption", file: "caption", button: "label", checkpoint: "label" } as Record<string, string>)[b.type];
  let next: Block;
  if (b.type === "callout" && b.children?.length === 1) return rewriteText(doc, { ...e, ids: [b.children[0].id] });
  if (key) next = { ...b, props: { ...b.props, [key]: b.type === "math" ? words.replace(/^\s*\$+|\$+\s*$/g, "").trim() : words } };
  else if (b.type === "codeBlock") next = { ...b, content: [{ type: "text", text: words, styles: {} }] };
  else if (Array.isArray(b.content)) {
    const own = toUnits(b.content).filter((u) => !u.atom && u.s.trim());
    const same = own.length && own.every((u) => JSON.stringify(u.styles) === JSON.stringify(own[0].styles)) ? own[0].styles : {};
    next = { ...b, content: fromUnits(wordsToUnits(words, same)) };
  } else throw new EditError("That block has no words of its own: give the block that holds them.");
  const put = (list: Block[]): Block[] => list.map((x) => (x.id === b.id ? next : x.children?.length ? { ...x, children: put(x.children) } : x));
  const out = put(doc);
  if (!e.style) return { doc: out, landed: [b.id] };
  const styled = editText(out, { ids: [b.id], style: e.style });
  return { ...styled, landed: [b.id] };
}

/** Several blocks rewritten at once (a part translated, reworded): each keeps its type, look and place.
 *  A table's text is written as the outline shows it: "a | b / c | d". */
function rewriteMany(doc: Block[], texts: { id: string; replace: string }[]): Edited {
  let out = doc;
  const landed: string[] = [];
  for (const t of texts) {
    const b = find(out, t.id);
    if (!b) throw new EditError(`Block ${t.id.slice(0, 8)} is not in the note.`);
    if (b.type === "table") {
      const rows = t.replace.split(/\s*(?:\n| \/ )\s*/).map((r) => r.split("|").map((c) => c.trim()));
      const have: Block[] = b.content.rows;
      if (rows.length !== have.length || rows.some((r, i) => r.length !== have[i].cells.length)) {
        throw new EditError(`The table ${t.id.slice(0, 8)} has ${have.length} rows of ${have[0]?.cells.length} cells: write them all, "a | b / c | d", or use note.table.`);
      }
      const set = rows.flatMap((r, i) => r.map((text, j) => ({ row: i === 0 && b.content.headerRows ? "header" : String(b.content.headerRows ? i : i + 1), column: String(j + 1), text })));
      out = editTable(out, b.id, { set } as never).doc;
    } else if (b.type === "interactive" || b.type === "columnList" || b.type === "column") {
      throw new EditError(`Block ${t.id.slice(0, 8)} has no text of its own: give the blocks in it.`);
    } else out = rewriteText(out, { ids: [b.id], replace: t.replace.replace(/ ?⏎ ?/g, "\n") }).doc;
    landed.push(b.id);
  }
  return { doc: out, landed, data: { rewritten: `${landed.length} blocks` } };
}

export function editText(doc: Block[], e: TextEdit): Edited {
  if (e.texts?.length) return rewriteMany(doc, e.texts);
  if (e.replace?.includes("⏎")) e = { ...e, replace: e.replace.replace(/ ?⏎ ?/g, "\n") };
  if (e.find === undefined && e.replace !== undefined) return rewriteText(doc, e);
  if (e.find !== undefined && !e.find) throw new EditError("`find` is empty.");
  if (!e.style && e.replace === undefined) throw new EditError("Say what to put instead (`replace_with`) or how to show it (bold, color…).");
  const re = e.find === undefined ? null : searchFor(e);
  let only: Set<string> | null = null;
  if (e.ids) {
    only = new Set(e.ids);
    for (const id of e.ids) {
      const b = find(doc, id);
      if (!b) throw new EditError("That block is no longer in the note.");
      if (BOXES.has(b.type)) walk(b.children ?? [], (x) => only!.add(x.id));
    }
  }
  if (e.nth === -1) {                               // the last one: count them first
    const all = { ...e, nth: undefined, style: e.style, replace: e.replace };
    const count: Counter = { seen: 0, done: 0, near: 0 };
    run(doc, all, re, only, count, []);
    e = { ...e, nth: count.seen };
  }
  const n: Counter = { seen: 0, done: 0, near: 0 };
  const landed: string[] = [];
  const out = run(doc, e, re, only, n, landed);
  if (!n.done) {
    if (!re) throw new EditError("Those blocks have no text to style.");
    let inside = 0;
    if (e.wholeWord !== false && !e.regex) {
      const loose = searchFor({ ...e, wholeWord: false });
      const count: Counter = { seen: 0, done: 0, near: 0 };
      run(doc, { ...e, wholeWord: false }, loose, only, count, []);
      inside = count.seen;
    }
    throw new EditError(`“${e.find}” is not ${only ? "in those blocks" : "in the note"}`
      + (e.nth && n.seen ? ` ${e.nth} times (${n.seen} found)` : "")
      + (inside ? ` as a whole word; it is inside longer words ${inside} time${inside > 1 ? "s" : ""} (whole_word: false changes those too)` : "")
      + ". Read the block (note.read) and copy the words exactly; a piece that spans two blocks is changed one block at a time.");
  }
  return { doc: out, landed, data: { [e.replace !== undefined ? "replaced" : "styled"]: re ? `${n.done} time${n.done > 1 ? "s" : ""}` : `${n.done} block${n.done > 1 ? "s" : ""}`, blocks: landed.length } };
}

function run(doc: Block[], e: TextEdit, re: RegExp | null, only: Set<string> | null, n: Counter, landed: string[]): Block[] {
  return doc.map((b) => {
    let next = b;
    if (!only || only.has(b.id)) {
      const own = editOwn(b, e, re, n);
      if (own !== b) { next = own; landed.push(b.id); }
    }
    if (b.children?.length) {
      const kids = run(b.children, e, re, only, n, landed);
      if (kids.some((k, i) => k !== b.children[i])) next = { ...next, children: kids };
    }
    return next;
  });
}

function editOwn(b: Block, e: TextEdit, re: RegExp | null, n: Counter): Block {
  if (b.content?.type === "tableContent") {
    let changed = false;
    const rows = b.content.rows.map((r: Block, ri: number) => {
      if (e.cells?.rows && !e.cells.rows.includes(ri)) return r;
      const cells = r.cells.map((cell: Block, ci: number) => {
        if (e.cells?.columns && !e.cells.columns.includes(ci)) return cell;
        const content = Array.isArray(cell) ? cell : cell?.content;
        const got = editUnits(toUnits(content), e, re, n);
        if (!got) return cell;
        changed = true;
        const fresh = fromUnits(neat(got, e));
        return Array.isArray(cell) ? fresh : { ...cell, content: fresh };
      });
      return { ...r, cells };
    });
    return changed ? { ...b, content: { ...b.content, rows } } : b;
  }
  const props = PLAIN_PROPS[b.type];
  if (props) {
    if (!re || e.replace === undefined) return b;
    let out = b;
    // A formula block's words, given with the $ around them.
    const bare = b.type === "math" && /^\s*\$|\$\s*$/.test(e.find ?? "") ? { ...e, find: noDollars(e.find!), replace: noDollars(e.replace) } : null;
    for (const k of props) {
      const v = String(out.props?.[k] ?? "");
      const s = bare ? replaceIn(v, bare, searchFor(bare), n, true) : replaceIn(v, e, re, n, b.type === "math" || k === "html");
      if (s !== v) out = { ...out, props: { ...out.props, [k]: s, ...(k === "html" ? { snapshot: "" } : {}) } };
    }
    return out;
  }
  if (b.type === "codeBlock") {
    if (!re || e.replace === undefined) return b;
    const v = toUnits(b.content).map((u) => u.s).join("");
    const s = replaceIn(v, e, re, n, true);
    return s === v ? b : { ...b, content: [{ type: "text", text: s, styles: {} }] };
  }
  if (!Array.isArray(b.content)) return b;
  const units = toUnits(b.content);
  const got = editUnits(units, e, re, n);
  if (!got) return b;
  // All its words without a colour: the block's own colour goes too.
  let own = b.props;
  for (const k of ["textColor", "backgroundColor"] as const) {
    const whole = !re || (units.length > 0 && units.map((u) => u.s).join("").trim() === e.find?.trim());
    if (whole && e.style?.[k] === "default" && own?.[k] && own[k] !== "default") own = { ...own, [k]: "default" };
  }
  return { ...b, props: own, content: fromUnits(neat(got, e)) };
}

const noDollars = (s: string): string => s.replace(/^\s*\$+|\$+\s*$/g, "").trim();

/** In code or a formula: the words as they are (its case kept), \frac is not "frac". */
function replaceIn(v: string, e: TextEdit, re: RegExp, n: Counter, exact: boolean): string {
  return v.replace(re, (...m) => {
    const found = m[0] as string;
    const at = m[m.findIndex((x) => typeof x === "number")] as number;
    if (!found || (exact && v[at - 1] === "\\")) return found;
    if (exact && !e.regex && !/\s/.test(found) && found !== (e.find!.trim() || e.find!)) return found;
    n.seen++;
    if (e.nth !== undefined && e.nth !== n.seen) return found;
    n.done++;
    if (e.regex) return found.replace(new RegExp(re.source, re.flags.replace("g", "")), e.replace!);
    return exact ? e.replace! : cased(found, e.replace!, e.find!.trim() || e.find!);
  });
}
