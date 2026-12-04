// @vitest-environment jsdom
// What each edit of the chat does, exactly (docs/plans/2026-12-03-agent-note-editing.md).
// noteEdits.matrix.test.ts runs every edit on every kind of block.
import { describe, it, expect, beforeEach } from "vitest";
import { makeLab, type Any, type Lab } from "@/evals/labEditor";
import { CALLOUT_PALETTE } from "@/components/editor/customBlocks";
import { ICON_OF_KIND } from "./noteFormat";
import { noteOutline, type NoteOp, type OpResult } from "./noteOps";
import { walk } from "./noteTree";

let lab: Lab;
let n = 0;
const load = async (html: string) => { lab = await makeLab(html); };
const doc = () => lab.editor.document as Any[];
const words = (b: Any): string => (Array.isArray(b?.content) ? b.content.map((c: Any) => c.text ?? (c.type === "inlineMath" ? `$${c.props.latex}$` : c.content?.map((x: Any) => x.text).join("") ?? "")).join("") : "");
const id = (t: string): string => { let hit = ""; walk(doc(), (b) => { if (!hit && words(b).includes(t)) hit = b.id; }); return hit; };
const of = (type: string): Any[] => { const out: Any[] = []; walk(doc(), (b) => { if (b.type === type) out.push(b); }); return out; };
const run = (o: Partial<NoteOp>): Promise<OpResult> => lab.runner.apply({ id: `c${++n}`, note_id: "n", action: "format", summary: "", ...o });
const format = (ids: string[], set: Record<string, unknown>, section = false) => run({ ids, set, section });
const text = (t: Record<string, unknown>, ids?: string[]) => run({ action: "text", text: t, ids });
const table = (t: Record<string, unknown>) => run({ action: "table", ids: [of("table")[0].id], table: t });
/** The note as an indented list: "h2 Title", "  - item"… */
const tree = (): string[] => {
  const out: string[] = [];
  const names: Record<string, string> = { paragraph: "p", bulletListItem: "-", numberedListItem: "1.", checkListItem: "[]", toggleListItem: ">", codeBlock: "code" };
  walk(doc(), (b, parents) => {
    const k = b.type === "heading" ? `h${b.props.level}${b.props.isToggleable ? ">" : ""}` : names[b.type] ?? b.type;
    out.push(`${"  ".repeat(parents.length)}${k} ${words(b)}`.trimEnd());
  });
  while (out.length && out[out.length - 1] === "p") out.pop();
  return out;
};
const rows = () => of("table")[0].content.rows.map((r: Any) => r.cells.map((c: Any) => words(c)));
const styles = (b: Any, w: string) => b.content.find((c: Any) => c.text === w)?.styles;

describe("a live block", () => {
  const live = (props: object) => `<div data-sb-blocks='${JSON.stringify([{ type: "interactive", props }])}'></div>`;
  it("given new code keeps its title, size and view", async () => {
    await load(live({ title: "States", html: "flowchart LR\n A", height: 300, view: "split" }));
    const b = of("interactive")[0];
    await run({ action: "replace", ids: [b.id], html: live({ title: "Diagram", html: "flowchart LR\n B", view: "preview" }) });
    expect(of("interactive")[0]).toMatchObject({ id: b.id, props: { title: "States", html: "flowchart LR\n B", height: 300, view: "split" } });
    await run({ action: "replace", ids: [b.id], html: live({ title: "New name", html: "flowchart LR\n C" }) });
    expect(of("interactive")[0].props.title).toBe("New name");
  });
});

describe("a section and its title", () => {
  beforeEach(() => load("<h2>Terms</h2><p>Gain: out</p><p>Alias: false</p><h2>Next</h2>"));
  it("made a list: what is under the title", async () => {
    await format([id("Terms")], { type: "numbered" }, true);
    expect(tree()).toEqual(["h2 Terms", "1. Gain: out", "1. Alias: false", "h2 Next"]);
  });
  it("made a callout: one box around it", async () => {
    await format([id("Terms")], { type: "callout", callout: "EXAM" }, true);
    expect(tree()).toEqual(["callout", "  h2 Terms", "  p Gain: out", "  p Alias: false", "h2 Next"]);
  });
  it("bold and italic are looks too", async () => {
    await format([id("Terms")], { level: 4, text_color: "gray", italic: true });
    expect(doc()[0]).toMatchObject({ props: { level: 4, textColor: "gray" }, content: [{ text: "Terms", styles: { italic: true } }] });
  });
  it("words are not made a formula by mistake", async () => {
    await load("<p>Choose the gain below one.</p><p>x^2 + y</p>");
    await expect(format([id("Choose")], { type: "math" })).rejects.toThrow(/callout FORMULA/);
    await format([id("x^2")], { type: "math" });
    expect(of("math")).toHaveLength(1);
  });
});

describe("titles' numbers", () => {
  const titles = () => of("heading").map(words);
  it("follow the page order, again after a move", async () => {
    await load("<h2>3. Filters</h2><h3>3.1 RC</h3><h2>Intro</h2><h2>1. Sensors</h2><h3>1.1 A</h3><h3>1.2 B</h3><h2>2) Last</h2>");
    await format(of("heading").map((b) => b.id), { number: true });
    expect(titles()).toEqual(["1. Filters", "1.1 RC", "Intro", "2. Sensors", "2.1 A", "2.2 B", "3) Last"]);
    expect((await format(of("heading").map((b) => b.id), { number: true })).data).toEqual({ unchanged: true });
    await format(of("heading").map((b) => b.id), { number: false, text_color: "red" });
    expect(titles()).toEqual(["Filters", "RC", "Intro", "Sensors", "A", "B", "Last"]);
    expect(of("heading")[2].props.textColor).toBe("red");
  });
  it("are given to titles that have none; a word before them stays", async () => {
    await load("<h2>A</h2><h3>a</h3><h3>b</h3><h2><em>B</em></h2>");
    await format(of("heading").map((b) => b.id), { number: true });
    expect(titles()).toEqual(["1. A", "1.1 a", "1.2 b", "2. B"]);
    expect(of("heading")[3].content).toMatchObject([{ text: "2. B", styles: { italic: true } }]);
    await load("<h2>Exercise 4 · One</h2><h2>Exercise 2: Two</h2><p>x</p>");
    await format(of("heading").map((b) => b.id), { number: true });
    expect(titles()).toEqual(["Exercise 1 · One", "Exercise 2: Two"]);
    await expect(format([of("paragraph")[0].id], { number: true })).rejects.toThrow(/headings/);
  });
});

describe("a numbered list", () => {
  it("made of bullets counts 1, 2, 3 even when told to start at 1", async () => {
    await load("<ul><li>a</li><li>b</li><li>c</li></ul>");
    await format(of("bulletListItem").map((b) => b.id), { type: "numbered", start: 1 });
    expect(of("numberedListItem").map((b) => b.props.start)).toEqual([undefined, undefined, undefined]);
    await format(of("numberedListItem").map((b) => b.id), { start: 5 });
    expect(of("numberedListItem").map((b) => b.props.start)).toEqual([5, undefined, undefined]);
  });
  it("goes on counting through an item added to it", async () => {
    await load("<ol><li>a</li><li>b</li></ol>");
    await run({ action: "insert", after: id("b"), html: '<ol start="3"><li>c</li></ol>' });
    expect(of("numberedListItem").map((b) => [words(b), b.props.start])).toEqual([["a", undefined], ["b", undefined], ["c", undefined]]);
  });
});

describe("a list sorted by the app", () => {
  it("from A to Z, from Z to A, reversed; nested items go along", async () => {
    await load("<ul><li>Zebra<ul><li>stripes</li></ul></li><li>apple</li><li>Item 10</li><li>Item 9</li></ul>");
    const top = () => doc().filter((b: Any) => b.type === "bulletListItem").map(words);
    const ids = doc().filter((b: Any) => b.type === "bulletListItem").map((b: Any) => b.id);
    await run({ action: "move", ids, sort: "a-z" });
    expect(top()).toEqual(["apple", "Item 9", "Item 10", "Zebra"]);
    expect(of("bulletListItem").find((b) => words(b) === "Zebra").children.map(words)).toEqual(["stripes"]);
    await run({ action: "move", ids, sort: "reverse" });
    expect(top()).toEqual(["Zebra", "Item 10", "Item 9", "apple"]);
    expect((await run({ action: "move", ids, sort: "z-a" })).data).toEqual({ unchanged: true });
  });
});

describe("columns", () => {
  const texts = () => of("column").map((c: Any) => c.children.map(words).join("+"));
  beforeEach(() => load('<div data-type="columns"><div data-type="column"><p>left</p></div><div data-type="column"><p>right</p></div></div><p>below</p>'));
  it("gain a column: inside them, or beside one", async () => {
    await run({ action: "insert", inside: of("columnList")[0].id, html: '<div data-type="column"><p>third</p></div>' });
    expect(texts()).toEqual(["left", "right", "third"]);
    await run({ action: "insert", before: of("column")[0].id, html: "<p>zero</p><p>more</p>" });
    expect(texts()).toEqual(["zero+more", "left", "right", "third"]);
    await run({ action: "insert", inside: of("column")[1].id, html: "<p>under left</p>" });
    expect(texts()).toEqual(["zero+more", "left+under left", "right", "third"]);
  });
  it("are swapped however it is asked, and keep their ids", async () => {
    const ids = of("column").map((c: Any) => c.id);
    await run({ action: "move", ids, sort: "reverse" });
    expect(texts()).toEqual(["right", "left"]);
    await run({ action: "move", ids: [...ids] });                              // "in this order"
    expect(texts()).toEqual(["left", "right"]);
    await run({ action: "move", ids: [ids[0]], after: ids[1] });
    expect(texts()).toEqual(["right", "left"]);
    expect(of("column").map((c: Any) => c.id)).toEqual([ids[1], ids[0]]);
    await run({ action: "move", ids: [ids[0]], after: id("below") });           // out of the columns
    expect(tree()).toEqual(["p right", "p below", "p left"]);
  });
  it("are swapped by moving one before the other", async () => {
    await run({ action: "move", ids: [of("column")[1].id], before: of("column")[0].id });
    expect(texts()).toEqual(["right", "left"]);
  });
  it("take in a block from outside, as a column", async () => {
    await run({ action: "move", ids: [id("below")], inside: of("columnList")[0].id });
    expect(texts()).toEqual(["left", "right", "below"]);
  });
  it("are opened whichever of their parts is named", async () => {
    await run({ action: "unwrap", ids: of("column").map((c: Any) => c.id) });
    expect(tree()).toEqual(["p left", "p right", "p below"]);
  });
});

describe("words", () => {
  beforeEach(() => load(`<p>The <strong>Kernel</strong> runs. A kernel panic, two kernels.</p>
    <p>See <a href="https://x.test">the kernel page</a> and <span data-inline-content-type="inlineMath" data-latex="\\frac{a}{b}"></span>.</p>
    <table><tr><th>Part</th></tr><tr><td>kernel</td></tr></table>
    <pre><code class="language-python">kernel = 1
Kernel = 2</code></pre>`));

  it("are replaced everywhere, whole words, the case and the styles kept", async () => {
    const r = await text({ find: "kernel", replace: "core" });
    expect(r.data).toMatchObject({ replaced: "5 times" });
    expect(words(doc()[0])).toBe("The Core runs. A core panic, two kernels.");
    expect(styles(doc()[0], "Core")).toEqual({ bold: true });
    expect(doc()[1].content.find((c: Any) => c.type === "link")).toMatchObject({ href: "https://x.test" });
    expect(words(doc()[1])).toContain("the core page");
    expect(rows()[1]).toEqual(["core"]);
    expect(words(of("codeBlock")[0])).toBe("core = 1\nKernel = 2");          // code is exact
  });

  it("inside longer words only when asked, and a near miss is told", async () => {
    await expect(text({ find: "kern", replace: "x" })).rejects.toThrow(/inside longer words 6 times|inside longer words \d+ times/);
    await text({ find: "kern", replace: "KERN", wholeWord: false, matchCase: true });
    expect(words(doc()[0])).toContain("two KERNels");
  });

  it("are found as the outline shows them: a line break, a formula's dollars", async () => {
    await load('<pre><code class="language-python">a = 1\nb = 2</code></pre><div data-type="math">f = \\frac{1}{RC}</div>');
    await text({ find: "a = 1 ⏎ b = 2", replace: "a = 1 ⏎ b = 2 ⏎ c = 3" });
    expect(words(of("codeBlock")[0])).toBe("a = 1\nb = 2\nc = 3");
    await text({ find: "$$f = \\frac{1}{RC}$$", replace: "$$f = \\frac{1}{LC}$$" });
    expect(of("math")[0].props.latex).toBe("f = \\frac{1}{LC}");
  });

  it("of several blocks are rewritten in one change, each keeping its type and look", async () => {
    await load('<h2>Memory</h2><p data-text-color="red">Virtual memory.</p><div data-type="callout" data-callout-type="TIP"><p>Page size.</p></div><table><tr><th>A</th><th>B</th></tr><tr><td>fast</td><td>slow</td></tr></table>');
    const t = of("table")[0].id;
    await text({ texts: [{ id: id("Memory"), replace: "Mémoire" }, { id: id("Virtual"), replace: "Mémoire virtuelle." },
      { id: of("callout")[0].id, replace: "Taille de page." }, { id: t, replace: "A | B / rapide | lent" }] });
    expect(tree()).toEqual(["h2 Mémoire", "p Mémoire virtuelle.", "callout", "  p Taille de page.", "table"]);
    expect(doc()[1].props.textColor).toBe("red");
    expect(rows()).toEqual([["A", "B"], ["rapide", "lent"]]);
    await expect(text({ texts: [{ id: t, replace: "x | y" }] })).rejects.toThrow(/2 rows/);
  });
  it("grow to the sentence or the block they are in", async () => {
    await load("<p>First one, 4.5 V. The details <strong>matter</strong> a lot: see p.3 for more! Last one.</p><p>The details matter here too.</p>");
    await text({ find: "details matter", whole: "sentence", style: { textColor: "red" } });
    expect(styles(doc()[0], "First one, 4.5 V. ")).toEqual({});
    expect(words(doc()[0]).startsWith("First one")).toBe(true);
    const r = await text({ find: "The details", whole: "sentence", replace: "" });
    expect(r.data).toMatchObject({ replaced: "2 times" });
    expect(words(doc()[0])).toBe("First one, 4.5 V. Last one.");
    await text({ find: "Last", whole: "block", replace: "All new." });
    expect(words(doc()[0])).toBe("All new.");
  });

  it("one block given a whole new text keeps its kind and its look", async () => {
    await load('<h2 data-text-color="blue"><em>1. Old</em></h2><ul><li><input type="checkbox" checked>do it</li></ul><div data-type="callout" data-callout-type="TIP"><p>tip</p></div><pre><code class="language-python">x = 1</code></pre>');
    await text({ replace: "2. New" }, [doc()[0].id]);
    expect(doc()[0]).toMatchObject({ type: "heading", props: { level: 2, textColor: "blue" } });
    expect(styles(doc()[0], "2. New")).toEqual({ italic: true });
    await text({ replace: "done" }, [of("checkListItem")[0].id]);
    expect(of("checkListItem")[0].props.checked).toBe(true);
    await text({ replace: "new tip" }, [of("callout")[0].id]);
    expect(words(of("callout")[0].children[0])).toBe("new tip");
    await text({ replace: "y = 2" }, [of("codeBlock")[0].id]);
    expect(words(of("codeBlock")[0])).toBe("y = 2");
    await expect(text({ replace: "x" })).rejects.toThrow(/the one block/);
  });

  it("one occurrence, a pattern, or nothing left of them", async () => {
    await text({ find: "kernel", replace: "first", nth: 1 });
    expect(words(doc()[0])).toBe("The First runs. A kernel panic, two kernels.");
    await text({ find: "(\\w+) panic", replace: "panic of $1", regex: true });
    expect(words(doc()[0])).toContain("A panic of kernel, two");
    await text({ find: "two kernels", replace: "" });
    expect(words(doc()[0])).toBe("The First runs. A panic of kernel,.");
  });

  it("are styled, linked and unstyled where they are, across styles", async () => {
    await text({ find: "The Kernel runs", style: { textColor: "green", italic: true } });
    expect(styles(doc()[0], "Kernel")).toEqual({ bold: true, italic: true, textColor: "green" });
    expect(words(doc()[0])).toBe("The Kernel runs. A kernel panic, two kernels.");
    await text({ find: "Kernel", style: { bold: false }, matchCase: true }, [doc()[0].id]);
    expect(styles(doc()[0], "The Kernel runs")).toEqual({ italic: true, textColor: "green" });
    await text({ find: "panic", style: { link: "https://p.test" } });
    expect(doc()[0].content.find((c: Any) => c.type === "link")).toMatchObject({ href: "https://p.test" });
    await text({ find: "panic", style: { link: "" } });
    expect(doc()[0].content.some((c: Any) => c.type === "link")).toBe(false);
  });

  it("become formulas with $…$, and a formula is changed inside", async () => {
    await text({ find: "two kernels", replace: "$k = 2$" });
    expect(doc()[0].content.find((c: Any) => c.type === "inlineMath").props.latex).toBe("k = 2");
    await text({ find: "\\frac{a}{b}", replace: "\\frac{a}{c}" , wholeWord: false });
    expect(doc()[1].content.find((c: Any) => c.type === "inlineMath").props.latex).toBe("\\frac{a}{c}");
  });

  it("that are not there are said, and nothing changes", async () => {
    const before = JSON.stringify(doc());
    await expect(text({ find: "quantum", replace: "x" })).rejects.toThrow(/“quantum” is not in the note/);
    expect(JSON.stringify(doc())).toBe(before);
  });
});

describe("a table", () => {
  beforeEach(() => load("<table><tr><th>Name</th><th>Speed</th><th>Cost</th></tr><tr><td>Paging</td><td>10</td><td>a</td></tr><tr><td>Swap</td><td>9</td><td>b</td></tr></table>"));
  it("changes a cell by the names of its row and column", async () => {
    await table({ set: [{ row: "swap", column: "speed", text: "very $x^2$ slow" }, { row: "1", column: "3", text: "A" }, { row: "header", column: "Cost", text: "Price" }] });
    expect(rows()).toEqual([["Name", "Speed", "Price"], ["Paging", "10", "A"], ["Swap", "very $x^2$ slow", "b"]]);
  });
  it("gains, loses and reorders rows and columns", async () => {
    await table({ add_rows: [["Seg", "5"]], after_row: "Paging", add_columns: [{ header: "Use", cells: ["u1", "u2"] }], after_column: "Name", delete_columns: ["Cost"] });
    expect(rows()).toEqual([["Name", "Use", "Speed"], ["Paging", "u1", "10"], ["Seg", "u2", "5"], ["Swap", "", "9"]]);
    await table({ order_columns: ["Speed", "Name"] });
    expect(rows()[1]).toEqual(["10", "u1", "Paging"]);
    await table({ delete_rows: ["1", "last"] });
    expect(rows()).toEqual([["Speed", "Use", "Name"], ["5", "u2", "Seg"]]);
  });
  it("gains a row, loses a column and is sorted in one go", async () => {
    await table({ add_rows: [["Seg", "9.5"]], delete_columns: ["Cost"], sort_by: "Speed", descending: true });
    expect(rows()).toEqual([["Name", "Speed"], ["Paging", "10"], ["Seg", "9.5"], ["Swap", "9"]]);
    await table({ add_rows: [["7"]], delete_columns: ["Name"] });               // the cells of the columns that stay
    expect(rows()).toEqual([["Speed"], ["10"], ["9.5"], ["9"], ["7"]]);
  });
  it("is sorted as numbers when they are, the header staying", async () => {
    await table({ sort_by: "Speed" });
    expect(rows().map((r: string[]) => r[0])).toEqual(["Name", "Swap", "Paging"]);
    await table({ sort_by: "Name" });
    expect(rows().map((r: string[]) => r[0])).toEqual(["Name", "Paging", "Swap"]);
    await table({ sort_by: "Name", descending: true });
    expect(rows().map((r: string[]) => r[0])).toEqual(["Name", "Swap", "Paging"]);
    await table({ order_rows: ["Paging", "Swap"] });
    expect(rows().map((r: string[]) => r[0])).toEqual(["Name", "Paging", "Swap"]);
  });
  it("is coloured and styled by row, by column, or where they cross", async () => {
    await table({ style: [{ rows: ["header"], background: "blue" }, { columns: ["Speed"], rows: ["Swap"], text_color: "red", bold: true }] });
    const c = of("table")[0].content.rows;
    expect(c[0].cells.map((x: Any) => x.props.backgroundColor)).toEqual(["blue", "blue", "blue"]);
    expect(c[2].cells[1].props.textColor).toBe("red");
    expect(c[2].cells[1].content[0].styles).toMatchObject({ bold: true });
    expect(c[1].cells[1].props.textColor).toBe("default");
  });
  it("says which rows and columns there are", async () => {
    await expect(table({ set: [{ row: "Nope", column: "Speed", text: "x" }] })).rejects.toThrow(/No row is called “Nope”.*Paging.*Swap/);
    await expect(table({ delete_columns: ["9"] })).rejects.toThrow(/no column 9.*Name.*Speed/i);
    await expect(table({ add_rows: [["a", "b", "c", "d"]] })).rejects.toThrow(/4 cells; the table has 3 columns/);
  });
  it("merges cells, their words together", async () => {
    await table({ merge: [{ row: "Paging", column: "Speed", columns: 2 }] });
    expect(of("table")[0].content.rows[1].cells).toHaveLength(2);
    expect(words(of("table")[0].content.rows[1].cells[1])).toBe("10 a");
  });
  it("turns", async () => {
    await table({ transpose: true });
    expect(rows()).toEqual([["Name", "Paging", "Swap"], ["Speed", "10", "9"], ["Cost", "a", "b"]]);
  });
});

describe("sections, toggles and boxes", () => {
  beforeEach(() => load(`<h2>A</h2><p>a1</p><h3>A.1</h3><p>a2</p><h2>B</h2><p>b1</p>
    <details><summary><h3>T</h3></summary><p>t1</p></details>
    <div data-type="callout" data-callout-type="TIP"><p>c1</p><p>c2</p></div>`));
  const all = ["h2 A", "p a1", "h3 A.1", "p a2", "h2 B", "p b1", "h3> T", "  p t1", "callout", "  p c1", "  p c2"];

  it("a section is its heading and what follows it, to the next of its level", async () => {
    expect(tree()).toEqual(all);
    await run({ action: "delete", ids: [id("A.1")], section: true });
    expect(tree().slice(0, 3)).toEqual(["h2 A", "p a1", "h2 B"]);
  });
  it("moves after, before, into; is copied; is put in another order", async () => {
    await run({ action: "move", ids: [id("B")], section: true, before: id("A") });
    expect(tree()).toEqual([...all.slice(4), ...all.slice(0, 4)]);
    await run({ action: "move", ids: [id("A"), id("B")], section: true });
    expect(tree()).toEqual(all);
    await run({ action: "move", ids: [id("b1")], inside: id("A") });
    expect(tree().slice(3, 6)).toEqual(["p a2", "p b1", "h2 B"]);
    await run({ action: "move", ids: [id("b1")], inside: id("T") });
    expect(tree().slice(5, 8)).toEqual(["h3> T", "  p t1", "  p b1"]);
    await run({ action: "move", ids: [id("a1")], copy: true, after: "end" });
    expect(tree().slice(-1)).toEqual(["p a1"]);
  });
  it("becomes a toggle with its section inside, and opens again", async () => {
    await format([id("A")], { toggle: true });
    expect(tree().slice(0, 5)).toEqual(["h2> A", "  p a1", "  h3 A.1", "  p a2", "h2 B"]);
    await format([id("A")], { toggle: false });
    expect(tree()).toEqual(all);
    await format([id("A")], { toggle: true, level: 2 }, true);                 // "section" said too
    expect(tree().slice(0, 5)).toEqual(["h2> A", "  p a1", "  h3 A.1", "  p a2", "h2 B"]);
    await format([id("A")], { toggle: false });
    await format([id("A")], { type: "heading", toggle: true });                // its type said too
    expect(tree().slice(0, 5)).toEqual(["h2> A", "  p a1", "  h3 A.1", "  p a2", "h2 B"]);
    await format([id("A")], { toggle: false });
    await format([id("A")], { type: "toggle" });
    expect(tree()[0]).toBe("h2> A");
  });
  it("a callout: made, changed, opened, filled; its colour is its kind", async () => {
    await format([id("a1")], { type: "callout", callout: "WARNING" });
    expect(tree().slice(1, 3)).toEqual(["callout", "  p a1"]);
    const box = of("callout")[0];
    await format([box.id], { callout: "EXAM", icon: "🔥" });
    expect(of("callout")[0].props).toMatchObject({ calloutType: "EXAM", calloutIcon: "🔥" });
    await format([box.id], { background: "green" });
    expect(of("callout")[0].props).toMatchObject({ calloutType: "TIP", calloutIcon: "🔥" });
    await run({ action: "insert", inside: box.id, html: "<p>more</p>" });
    expect(tree().slice(1, 4)).toEqual(["callout", "  p a1", "  p more"]);
    await run({ action: "unwrap", ids: [box.id] });
    expect(tree().slice(0, 4)).toEqual(["h2 A", "p a1", "p more", "h3 A.1"]);
    await run({ action: "unwrap", ids: [id("c1")] });                          // one line taken out of it
    expect(tree().slice(-3)).toEqual(["callout", "  p c2", "p c1"]);
    await run({ action: "unwrap", ids: [id("c2")] });                          // all it holds: the box opens
    expect(tree().slice(-2)).toEqual(["p c2", "p c1"]);
  });
  it("blocks go in a box in page order, and columns side by side", async () => {
    await run({ action: "wrap", ids: [id("b1"), id("a1")], wrap: { kind: "toggle", title: "More" } });
    expect(tree().slice(0, 4)).toEqual(["h2 A", "> More", "  p a1", "  p b1"]);
    await run({ action: "wrap", ids: [id("a2"), of("callout")[0].id], wrap: { kind: "columns" } });
    expect(of("columnList")[0].children.map((c: Any) => c.children.map((x: Any) => x.type))).toEqual([["paragraph"], ["callout"]]);
    await run({ action: "unwrap", ids: [of("columnList")[0].id] });
    expect(of("columnList")).toHaveLength(0);
  });
  it("the icons of the callouts are the editor's", () => {
    for (const [k, v] of Object.entries(CALLOUT_PALETTE)) expect(ICON_OF_KIND[k]).toBe(v.icon);
  });
});

describe("type and look", () => {
  beforeEach(() => load(`<ul><li>one<ul><li>under</li></ul></li><li>two</li></ul><p>plain</p>
    <p><span data-style-type="backgroundColor" data-value="yellow">lit</span></p><pre><code class="language-python">a
b</code></pre><blockquote>q</blockquote>`));
  it("a list is another list, its nesting kept; a list in a box is one box", async () => {
    await format([id("one"), id("two")], { type: "todo" });
    expect(tree().slice(0, 3)).toEqual(["[] one", "  - under", "[] two"]);
    await format([id("one"), id("two")], { type: "callout", callout: "NOTE" });
    expect(tree().slice(0, 4)).toEqual(["callout", "  [] one", "    - under", "  [] two"]);
  });
  it("code becomes a list line by line, lines become one piece of code", async () => {
    await format([id("a\nb")], { type: "numbered" });
    expect(tree().filter((x) => x.startsWith("1."))).toEqual(["1. a", "1. b"]);
    await format([id("plain"), id("lit")], { type: "code", language: "java" });
    expect(words(of("codeBlock")[0])).toBe("plain\nlit");
    expect(of("codeBlock")[0].props.language).toBe("java");
  });
  it("a highlight is recoloured as a highlight; default takes every colour off", async () => {
    await format([id("lit")], { background: "pink" });
    expect(styles(doc().find((b) => words(b) === "lit"), "lit")).toEqual({ backgroundColor: "pink" });
    await format([id("lit")], { background: "default" });
    expect(styles(doc().find((b) => words(b) === "lit"), "lit")).toEqual({});
  });
  it("says what a block cannot be, and does the others", async () => {
    await expect(format([id("plain")], { checked: true })).rejects.toThrow(/only a to-do has a tick/);
    const r = await format([id("q"), id("plain")], { align: "center" });
    expect(r.data!.could_not_change).toHaveLength(1);
    expect(doc().find((b) => words(b) === "plain")!.props.textAlignment).toBe("center");
  });
  it("nothing to change is said, never claimed", async () => {
    const n = lab.runner.changes.length;
    expect((await format([id("plain")], { text_color: "default" })).data).toEqual({ unchanged: true });
    expect(lab.runner.changes).toHaveLength(n);                                // nothing to take back
  });
});

describe("a box and a toggle", () => {
  it("the only text of a box made a normal paragraph: the box is opened", async () => {
    await load('<p>a</p><div data-type="callout" data-callout-type="TIP"><p>Page size.</p></div><p>b</p>');
    const r = await format([id("Page size")], { type: "paragraph" });
    expect(tree()).toEqual(["p a", "p Page size.", "p b"]);
    expect(String(r.data?.note)).toContain("box itself is gone");
  });
  it("all the paragraphs of the note made paragraphs: boxes stay", async () => {
    await load('<p>a</p><div data-type="callout" data-callout-type="TIP"><p>Page size.</p></div>');
    await format([id("a"), id("Page size")], { type: "paragraph", text_color: "gray" });
    expect(of("callout")).toHaveLength(1);
  });
  it("two wraps in the same toggle in one request: one toggle", async () => {
    await load("<p>a</p><pre><code>x = 1</code></pre><p>z</p><p>b</p>");
    const w = (t: string, turn = "t") => run({ action: "wrap", ids: [id(t)], wrap: { kind: "toggle", title: "Details" }, turn });
    await w("x = 1"); await w("z"); await w("b", "later");
    expect(tree()).toEqual(["p a", "> Details", "  code x = 1", "  p z", "> Details", "  p b"]);
  });
  it("a change is named in its result, and undone by that name or any other of this request", async () => {
    await load("<p>a</p><p>b</p>");
    const r = await run({ action: "delete", ids: [id("a")], turn: "t" });
    expect(r.data?.change).toBe("c1");
    await run({ action: "undo", change: "the last one", turn: "t" });
    expect(tree()).toEqual(["p a", "p b"]);
    expect((await run({ action: "undo", change: "c9", turn: "t" })).ok).toBe(false);
  });
});

describe("undo and redo", () => {
  it("a block deleted in an earlier request and written again: told to undo it, once", async () => {
    await load("<p>one</p><blockquote>A filter is a compromise.</blockquote><p>three</p>");
    await run({ action: "delete", ids: [of("quote")[0].id], turn: "t1" });
    const again = { action: "insert" as const, after: "end", html: "<blockquote>A filter is a compromise.</blockquote>" };
    await expect(run({ ...again, turn: "t2" })).rejects.toThrow(/note\.undo with change "c1"/);
    await run({ action: "undo", change: "c1", turn: "t2" });
    expect(tree()).toEqual(["p one", "quote A filter is a compromise.", "p three"]);
    await run({ ...again, turn: "t3" });                                        // another one, wanted
    expect(of("quote")).toHaveLength(2);
  });
  it("one of several deleted blocks: told where it stood; deleted and written again in one request: a move", async () => {
    await load("<p>one</p><p>two two</p><p>three</p>");
    const where = id("one").slice(0, 8);
    await run({ action: "delete", ids: [id("two"), id("three")], turn: "t1" });
    await expect(run({ action: "insert", after: "end", html: "<p>three</p>", turn: "t2" })).rejects.toThrow(/You deleted that/);
    await expect(run({ action: "insert", after: "end", html: "<p>two two</p>", turn: "t2" })).rejects.toThrow(where);
    await run({ action: "delete", ids: [id("one")], turn: "t3" });
    await run({ action: "insert", after: "end", html: "<p>one</p>", turn: "t3" });
    expect(tree()).toContain("p one");
  });
  beforeEach(() => load("<h2>A</h2><p>one</p><p>two</p><p>three</p>"));
  const undo = (o: Partial<NoteOp> = {}) => run({ action: "undo", turn: "now", ...o });

  it("all that the last request changed, then again", async () => {
    await format([id("one")], { text_color: "red" });
    await run({ action: "delete", ids: [id("two")], turn: "t2" });
    await run({ action: "move", ids: [id("three")], before: id("one"), turn: "t2" });
    expect(tree()).toEqual(["h2 A", "p three", "p one"]);
    const r = await undo();
    expect((r.data!.taken_back as string[])).toHaveLength(2);
    expect(tree()).toEqual(["h2 A", "p one", "p two", "p three"]);
    expect(doc()[1].props.textColor).toBe("red");
    await undo({ redo: true });
    expect(tree()).toEqual(["h2 A", "p three", "p one"]);
  });
  it("one change among others, the later ones staying", async () => {
    const a = await run({ action: "delete", ids: [id("one")], turn: "t1" });
    expect(a.ok).toBe(true);
    const first = lab.runner.changes[0].key;
    await format([id("two")], { type: "quote" });
    await run({ action: "insert", after: "end", html: "<p>four</p>" });
    await undo({ change: first });
    expect(tree()).toEqual(["h2 A", "p one", "quote two", "p three", "p four"]);
  });
  it("never over what the student typed since", async () => {
    await text({ find: "two", replace: "2" });
    lab.editor.updateBlock(id("2"), { content: [{ type: "text", text: "2 and mine", styles: {} }] });
    const r = await undo();
    expect(r).toMatchObject({ ok: false });
    expect(r.error).toMatch(/changed since/);
    expect(tree()[2]).toBe("p 2 and mine");
  });
  it("the page's title too", async () => {
    await run({ action: "page", page: { title: "New" } });
    expect(lab.title).toBe("New");
    await undo();
    expect(lab.title).toBe("Lab note");
  });
  it("one step of the editor's own undo", async () => {
    const before = JSON.stringify(doc());
    await run({ action: "wrap", ids: [id("one"), id("two")], wrap: { kind: "callout" } });
    lab.editor.undo();
    expect(JSON.stringify(doc())).toBe(before);
  });
});

describe("what it reads it can write", () => {
  it("every format comes back the same", async () => {
    await load(`<h2 data-text-color="blue">A</h2><p data-background-color="yellow">lit</p>
      <p style="text-align: center">mid</p><ul><li><input type="checkbox" checked>done</li><li><input type="checkbox">open</li></ul><hr>
      <ol><li>n1<ul><li>under</li></ul></li><li>n2</li></ol>
      <div data-type="callout" data-callout-type="TIP" data-callout-icon="🔥"><p>tip</p><ul><li>b</li></ul></div>
      <details><summary>tog</summary><p>in</p></details><details><summary><h4>head</h4></summary><p>in 2</p></details>
      <div data-type="columns"><div data-type="column"><p>left</p></div><div data-type="column" data-width="1.5"><p>right</p></div></div>
      <blockquote data-text-color="red">q</blockquote><pre><code class="language-java">x
y</code></pre>
      <p>a <strong>b</strong> <em>i</em> <u>u</u> <s>s</s> <code>c</code> <a href="https://x.test">l</a> <span data-style-type="textColor" data-value="red">r</span> <span data-inline-content-type="inlineMath" data-latex="x^2"></span></p>
      <table><tr><th>h</th><th>k</th></tr><tr><td data-background-color="green">v</td><td>w</td></tr></table>`);
    const strip = (d: Any[]): Any => JSON.parse(JSON.stringify(d, (k, v) => (k === "id" ? undefined : v)));
    const before = strip(doc());
    const html = (await run({ action: "read", ids: doc().map((b) => b.id) })).html!;
    lab.editor.replaceBlocks(doc(), [{ type: "paragraph" }]);
    // The backend turns $…$ into formulas (note_tools.convert).
    await run({ action: "insert", after: "start", html: html.replace("$x^2$", "<span data-inline-content-type=\"inlineMath\" data-latex=\"x^2\"></span>") });
    const trim = (d: Any[]) => { const x = [...d]; while (x.length && x[x.length - 1].type === "paragraph" && !x[x.length - 1].content.length) x.pop(); return x; };
    expect(trim(strip(doc()))).toEqual(trim(before));
  });
});

describe("the outline", () => {
  it("tells ticks, colours, empties, icons, sizes; a short note whole", async () => {
    await load(`<p data-background-color="yellow">lit</p><p></p><ul><li><input type="checkbox" checked>done</li></ul>
      <div data-type="callout" data-callout-type="TIP" data-callout-icon="🔥"><p>x</p></div><p>${"long words ".repeat(40)}</p>`);
    lab.editor.insertBlocks([{ type: "paragraph" }], doc()[0].id, "after");
    const o = noteOutline(doc());
    expect(o[0]).toMatchObject({ bg: "yellow" });
    expect(o[1]).toMatchObject({ empty: true });
    expect(o.find((x) => x.type === "checkListItem")).toMatchObject({ checked: true });
    expect(o.find((x) => x.type === "callout")).toMatchObject({ kind: "TIP", icon: "🔥" });
    expect(o[o.length - 1].text.length).toBeGreaterThan(400);
  });
});
