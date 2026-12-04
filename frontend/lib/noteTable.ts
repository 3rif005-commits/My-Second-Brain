// A table changed where it is (lib/noteTree.ts): its other cells, their styles, colours
// and the column widths are left alone. Rows and columns go by name ("Paging", "Speed")
// or by number (row 1 is the first under the header).
import { type Block, type Edited, EditError, editBlock, must } from "./noteTree";
import { cellProps } from "./noteFormat";
import { fromUnits, toUnits, wordsToUnits } from "./noteText";

type Ref = string | number;

export interface TableEdit {
  set?: { row: Ref; column: Ref; text: string }[];
  add_rows?: string[][];
  add_columns?: { header?: string; cells?: string[] }[];
  after_row?: Ref;                 // where rows are added ("start", a row); the end otherwise
  after_column?: Ref;
  delete_rows?: Ref[];
  delete_columns?: Ref[];
  order_rows?: Ref[];              // the rows in this order (those not named keep theirs, after)
  order_columns?: Ref[];
  sort_by?: Ref;
  descending?: boolean;
  style?: { rows?: Ref[]; columns?: Ref[]; background?: string; text_color?: string; align?: string;
            bold?: boolean; italic?: boolean }[];
  header_row?: boolean;
  header_column?: boolean;
  merge?: { row: Ref; column: Ref; rows?: number; columns?: number }[];
  transpose?: boolean;
}

const clean = (s: string) => s.replace(/\s+/g, " ").trim().toLowerCase();
const contentOf = (cell: Block): Block => (Array.isArray(cell) ? cell : cell?.content ?? []);
export const cellText = (cell: Block): string => toUnits(contentOf(cell)).map((u) => u.s).join("").trim();

interface Row { cells: Block[]; key: number }

/** Which row (column) `ref` names, an index in the table as it is. */
function named(ref: Ref, labels: string[], head: number, what: "row" | "column"): number {
  const word = String(ref).trim();
  const low = clean(word);
  const list = `${what === "row" ? "Rows" : "Columns"}: ${labels.map((l, i) => `${head && i === 0 && what === "row" ? "header" : i + 1 - (what === "row" ? head : 0)} “${l.slice(0, 40)}”`).join(", ")}`;
  if (what === "row" && head && low === "0") return 0;
  if (low === "last" || low === "-1") return labels.length - 1;
  if (low === "first") return what === "row" ? head : 0;
  const exact = labels.map((l, i) => [clean(l), i] as const).filter(([l]) => l === low);
  if (exact.length === 1) return exact[0][1];
  // "The header row" is the top row, marked as a header or not (a cell called so wins, above):
  // refused, the AI coloured the whole table instead (live 2026-12-04).
  if (what === "row" && /^(?:the )?(?:header|heading|top|title)s?(?: row| line)?$/.test(low)) return 0;
  const n = /^#?\d+$/.test(low) ? Number(low.replace("#", "")) : NaN;
  if (!Number.isNaN(n) && !exact.length) {
    const i = what === "row" ? n - 1 + head : n - 1;
    if (i >= 0 && i < labels.length) return i;
    throw new EditError(`There is no ${what} ${word} in that table. ${list}.`);
  }
  if (exact.length > 1) throw new EditError(`${exact.length} ${what}s are called “${word}”: use the number. ${list}.`);
  const part = labels.map((l, i) => [clean(l), i] as const).filter(([l]) => l && (l.includes(low) || low.includes(l)));
  if (part.length === 1) return part[0][1];
  throw new EditError(`${part.length ? `More than one ${what} matches` : `No ${what} is called`} “${word}” in that table. ${list}.`);
}

const inline = (words: string): Block[] => fromUnits(wordsToUnits(String(words ?? ""), {}));

/** Column colours under a new cell are those of the cells beside it. */
function like(cell: Block | undefined, words: string): Block {
  const p = cell && !Array.isArray(cell) ? cell.props ?? {} : {};
  return cellProps({ type: "tableCell", content: inline(words), props: {} }, {
    backgroundColor: p.backgroundColor ?? "default", textColor: p.textColor ?? "default", textAlignment: p.textAlignment ?? "left" });
}

/** A cell rewritten: a style all its words had stays, like someone typing over it. */
function rewritten(cell: Block, words: string): Block {
  const old = toUnits(contentOf(cell)).filter((u) => !u.atom && u.s.trim());
  const keep: Record<string, unknown> = {};
  if (old.length) for (const [k, v] of Object.entries(old[0].styles)) if (old.every((u) => u.styles[k] === v)) keep[k] = v;
  const units = /<\w/.test(words) ? wordsToUnits(words, {}) : wordsToUnits(words, keep);
  return { ...cellProps(cell, {}), content: fromUnits(units) };
}

const NUM = /^[-+]?\s*[\d.,]+\s*%?$/;
const num = (s: string) => Number(s.replace(/[^\d.,-]/g, "").replace(/,(?=\d{3}\b)/g, "").replace(",", "."));

export function editTable(doc: Block[], id: string, e: TableEdit): Edited {
  const p = must(doc, id);
  const table = p.list[p.at];
  if (table.type !== "table" || table.content?.type !== "tableContent") throw new EditError("That block is not a table.");
  const content = table.content;
  const merged = content.rows.some((r: Block) => r.cells.some((c: Block) => !Array.isArray(c) && ((c.props?.colspan ?? 1) > 1 || (c.props?.rowspan ?? 1) > 1)));
  let rows: Row[] = content.rows.map((r: Block, i: number) => ({ cells: [...r.cells], key: i }));
  const width = Math.max(0, ...rows.map((r) => r.cells.length));
  let head = Math.min(content.headerRows ?? 0, rows.length);
  // A table without a marked header whose first row reads as one is still named by it.
  const rowLabels = rows.map((r) => cellText(r.cells[0]));
  const colLabels = Array.from({ length: width }, (_, c) => cellText(rows[0]?.cells[c]));
  const row = (ref: Ref) => named(ref, rowLabels, head, "row");
  const col = (ref: Ref) => {
    // "Speed" may be the header of a column; a number is its place.
    return named(ref, colLabels, 0, "column");
  };
  if (merged && (e.delete_columns?.length || e.add_columns?.length || e.order_columns?.length || e.transpose)) {
    throw new EditError("That table has merged cells: rewrite it with note.replace to change its columns.");
  }
  // Everything is found in the table as the model read it, before anything moves.
  const sets = (e.set ?? []).map((x) => ({ r: row(x.row), c: col(x.column), text: x.text }));
  const dropRows = new Set((e.delete_rows ?? []).map(row));
  const dropCols = new Set((e.delete_columns ?? []).map(col));
  const orderRows = (e.order_rows ?? []).map(row);
  const orderCols = (e.order_columns ?? []).map(col);
  const styles = (e.style ?? []).map((s) => ({ ...s, r: s.rows?.length ? s.rows.map(row) : null, c: s.columns?.length ? s.columns.map(col) : null }));
  const merges = (e.merge ?? []).map((m) => ({ r: row(m.row), c: col(m.column), rows: m.rows ?? 1, columns: m.columns ?? 1 }));
  const afterRow = e.after_row === undefined ? null : /^(start|top)$/i.test(String(e.after_row)) ? head - 1 : /^end$/i.test(String(e.after_row)) ? null : row(e.after_row);
  const afterCol = e.after_column === undefined ? null : /^start$/i.test(String(e.after_column)) ? -1 : /^end$/i.test(String(e.after_column)) ? null : col(e.after_column);
  const sortBy = e.sort_by === undefined ? null : col(e.sort_by);

  for (const s of sets) rows[s.r] = { ...rows[s.r], cells: rows[s.r].cells.map((c, i) => (i === s.c ? rewritten(c, s.text) : c)) };
  for (const s of styles) {
    if (!s.r && !s.c) s.r = rows.map((_, i) => i);
    rows = rows.map((r, ri) => (s.r && !s.r.includes(ri) ? r : { ...r, cells: r.cells.map((cell, ci) => {
      if (s.c && !s.c.includes(ci)) return cell;
      let out = cellProps(cell, { ...(s.background ? { backgroundColor: s.background } : {}), ...(s.text_color ? { textColor: s.text_color } : {}), ...(s.align ? { textAlignment: s.align } : {}) });
      const off = new Set([s.background === "default" ? "backgroundColor" : "", s.text_color ? "textColor" : ""]);
      if (s.bold !== undefined || s.italic !== undefined || off.size > 1) {
        out = { ...out, content: fromUnits(toUnits(out.content).map((u) => {
          if (u.atom) return u;
          const st: Record<string, unknown> = { ...u.styles };
          for (const k of off) if (k) delete st[k];
          for (const k of ["bold", "italic"] as const) if (s[k] !== undefined) { if (s[k]) st[k] = true; else delete st[k]; }
          return { ...u, styles: st };
        })) };
      }
      return out;
    }) }));
  }
  for (const m of merges) {
    rows = rows.map((r, ri) => (ri !== m.r ? r : { ...r, cells: r.cells.map((c, ci) => (ci === m.c ? cellProps(c, { colspan: m.columns, rowspan: m.rows }) : c)) }));
    // The cells it covers give it their words and go.
    const words: Block[] = [];
    rows = rows.map((r, ri) => (ri < m.r || ri >= m.r + m.rows ? r : { ...r, cells: r.cells.filter((c, ci) => {
      const covered = ci >= m.c && ci < m.c + m.columns && !(ri === m.r && ci === m.c);
      if (covered && cellText(c)) words.push(c);
      return !covered;
    }) }));
    if (words.length) {
      rows = rows.map((r, ri) => (ri !== m.r ? r : { ...r, cells: r.cells.map((c, ci) => (ci !== m.c ? c
        : { ...c, content: fromUnits(words.reduce((u, w) => [...u, ...(u.length ? [{ s: " ", styles: {} }] : []), ...toUnits(contentOf(w))], toUnits(contentOf(c)))) })) }));
    }
  }

  // Rows.
  let list = rows;
  if (orderRows.length) {
    const named2 = new Set(orderRows);
    const headRows = list.slice(0, head).filter((r) => !named2.has(r.key));
    const slots = list.filter((r) => named2.has(r.key)).map((r) => list.indexOf(r));
    // All the rows named: that order. Only some: they take each other's places.
    const next = [...list];
    orderRows.forEach((k, i) => { next[slots[i]] = list.find((r) => r.key === k)!; });
    list = next;
    if (headRows.length !== head) head = Math.min(head, list.length);
  }
  const fresh: Row[] = (e.add_rows ?? []).map((cells, i) => {
    // As many cells as columns stay: the cells of those.
    if (dropCols.size && cells.length === width - dropCols.size) {
      const given = [...cells];
      cells = Array.from({ length: width }, (_, c) => (dropCols.has(c) ? "" : given.shift() ?? ""));
    }
    if (cells.length > width) throw new EditError(`That row has ${cells.length} cells; the table has ${width} columns (${colLabels.join(", ")}).`);
    const model = afterRow !== null && afterRow >= head ? list.find((r) => r.key === afterRow) : [...list].reverse().find((r) => r.key >= head);
    return { key: 1e6 + i, cells: Array.from({ length: width }, (_, c) => like(model?.cells[c], cells[c] ?? "")) };
  });
  if (fresh.length) {
    const at = afterRow === null ? list.length : afterRow < 0 ? 0 : list.findIndex((r) => r.key === afterRow) + 1;
    list = [...list.slice(0, at), ...fresh, ...list.slice(at)];
  }
  // Last: new rows are sorted with the others.
  if (sortBy !== null) {
    const top = head || (rowsLookHeaded(list) ? 1 : 0);
    const body = list.slice(top);
    const val = (r: Row) => cellText(r.cells[sortBy]);
    const numeric = body.every((r) => !val(r) || NUM.test(val(r)));
    body.sort((a, b) => (numeric ? num(val(a)) - num(val(b)) : val(a).localeCompare(val(b), undefined, { numeric: true, sensitivity: "base" })));
    if (e.descending) body.reverse();
    list = [...list.slice(0, top), ...body];
  }
  if (dropRows.size) {
    head -= [...dropRows].filter((k) => k < (content.headerRows ?? 0)).length;
    list = list.filter((r) => !dropRows.has(r.key));
  }
  if (!list.length) throw new EditError("That would leave no rows: note.delete removes the whole table.");

  // Columns.
  let widths: (number | undefined)[] = Array.from({ length: width }, (_, i) => content.columnWidths?.[i]);
  let colKeys = Array.from({ length: width }, (_, i) => i);
  if (orderCols.length) {
    const inOrder = new Set(orderCols);
    const slots = colKeys.filter((k) => inOrder.has(k));
    const next = [...colKeys];
    orderCols.forEach((k, i) => { next[slots[i]] = k; });
    colKeys = next;
  }
  colKeys = colKeys.filter((k) => !dropCols.has(k));
  const added = e.add_columns ?? [];
  if (added.length) {
    const at = afterCol === null ? colKeys.length : afterCol < 0 ? 0 : colKeys.indexOf(afterCol) + 1;
    colKeys = [...colKeys.slice(0, at), ...added.map((_, i) => 1e6 + i), ...colKeys.slice(at)];
  }
  if (!colKeys.length) throw new EditError("That would leave no columns: note.delete removes the whole table.");
  if (added.length || dropCols.size || orderCols.length) {
    const headed = head || (rowsLookHeaded(list) ? 1 : 0) || (added.some((a) => a.header) ? 1 : 0);
    list = list.map((r, ri) => ({ ...r, cells: colKeys.map((k) => {
      if (k < 1e6) return r.cells[k] ?? like(undefined, "");
      const a = added[k - 1e6];
      const words = a.header !== undefined ? (ri < headed ? a.header : a.cells?.[ri - headed] ?? "")
        : a.cells?.[ri - ((a.cells?.length ?? 0) >= list.length ? 0 : headed)] ?? "";
      const cell = like(r.cells[r.cells.length - 1], words);
      // A header's words look like the other headers'.
      if (ri < headed && r.cells.length && r.cells.every((c) => { const u = toUnits(contentOf(c)).filter((x) => !x.atom && x.s.trim()); return !u.length || u.every((x) => x.styles.bold); })
        && r.cells.some((c) => cellText(c)) && words && !/<\w/.test(words)) cell.content = fromUnits(wordsToUnits(words, { bold: true }));
      return cell;
    }) }));
    widths = colKeys.map((k) => (k < 1e6 ? widths[k] : undefined));
  }
  let out = list.map((r) => ({ cells: r.cells }));
  let headerRows = e.header_row === undefined ? head || undefined : e.header_row ? 1 : undefined;
  let headerCols = e.header_column === undefined ? content.headerCols : e.header_column ? 1 : undefined;
  if (e.transpose) {
    out = colKeys.map((_, c) => ({ cells: out.map((r) => r.cells[c]) }));
    widths = out[0].cells.map(() => undefined);
    [headerRows, headerCols] = [headerCols, headerRows];
  }
  const next = { ...table, content: { ...content, columnWidths: widths, headerRows, headerCols, rows: out } };
  return { doc: editBlock(doc, id, () => next), landed: [id], data: { table: `${out.length} rows × ${out[0].cells.length} columns` } };
}

/** The first row reads as a header: all its words bold, the others' not. */
function rowsLookHeaded(list: Row[]): boolean {
  const bold = (r: Row) => r.cells.every((c) => { const u = toUnits(contentOf(c)).filter((x) => !x.atom && x.s.trim()); return u.length > 0 && u.every((x) => x.styles.bold); });
  return list.length > 1 && bold(list[0]) && !bold(list[1]);
}
