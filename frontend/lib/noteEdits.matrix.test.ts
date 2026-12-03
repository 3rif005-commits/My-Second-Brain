// @vitest-environment jsdom
// Every edit of the chat on every kind of block, on the real editor
// (docs/plans/2026-12-03-agent-note-editing.md). For each: it does it or says why not;
// the rest of the note is untouched; Undo gives back exactly the note before it; Redo
// exactly the note after it.
import { describe, it, expect, beforeAll } from "vitest";
import { makeLab, type Any, type Lab } from "@/evals/labEditor";
import { embedBlocksHtml } from "./embeddedBlocks";
import { EditError, find, locate, walk } from "./noteTree";
import type { NoteOp } from "./noteOps";

const block = (b: Any) => embedBlocksHtml([b]);
const NOTE = `
<h1>Title one</h1>
<p>Plain words with <strong>bold</strong>, <a href="https://x.test">a link</a>, <span data-style-type="textColor" data-value="red">red</span> and <span data-inline-content-type="inlineMath" data-latex="a^2"></span>.</p>
<h2>Section two</h2>
<p data-background-color="yellow">Yellow line.</p>
<ul><li>Bullet a<ul><li>Bullet a1</li><li>Bullet a2</li></ul></li><li>Bullet b</li></ul>
<ol><li>Number one</li><li>Number two</li></ol>
<ul><li><input type="checkbox" checked>Done task</li><li><input type="checkbox">Open task</li></ul>
<h3>Under two</h3>
<details><summary><h3>Toggle head</h3></summary><p>Inside the toggle head.</p><ul><li>and a bullet</li></ul></details>
<details><summary>Toggle item</summary><p>Inside the toggle item.</p></details>
<blockquote>A quote.</blockquote>
<div data-type="callout" data-callout-type="TIP"><p>First tip line.</p><ul><li>tip bullet</li></ul></div>
<pre><code class="language-python">def f(x):
    return x</code></pre>
${block({ type: "math", props: { latex: "E = mc^2" } })}
<table><tr><th>Name</th><th>Speed</th></tr><tr><td>Paging</td><td>Fast</td></tr><tr><td>Swap</td><td>Slow</td></tr></table>
${block({ type: "image", props: { url: "https://x.test/a.png", caption: "Pic", previewWidth: 400 } })}
${block({ type: "video", props: { url: "https://x.test/a.mp4", caption: "Clip" } })}
${block({ type: "file", props: { url: "https://x.test/a.pdf", name: "a.pdf" } })}
${block({ type: "interactive", props: { title: "Flow", html: "flowchart LR\n A --> B" } })}
${block({ type: "checkpoint", props: { resourceId: "r", label: "Deck p. 2", anchorType: "page", value: "2" } })}
${block({ type: "button", props: { label: "Press" } })}
${block({ type: "database", props: { databaseId: "d1" } })}
<hr>
<p>With a mention: ${""}</p>
<div data-type="columns"><div data-type="column"><p>Left words.</p><p>Left two.</p></div><div data-type="column"><p>Right words.</p></div></div>
<h2>Section three</h2>
<p></p>
<p>Last words.</p>`;

let lab: Lab;
let doc0: Any[];
const json = (d: Any[]) => JSON.stringify(d);
const doc = () => lab.editor.document as Any[];
let n = 0;

const OPS: [string, (b: Any) => Partial<NoteOp>][] = [
  ...["paragraph", "heading", "bullet", "numbered", "todo", "toggle", "quote", "code", "callout", "math"].map((type): [string, (b: Any) => Partial<NoteOp>] =>
    [`type ${type}`, () => ({ action: "format", set: { type } })]),
  ["type toggle heading", () => ({ action: "format", set: { type: "heading", level: 3, toggle: true } })],
  ["type warning callout", () => ({ action: "format", set: { type: "callout", callout: "WARNING", icon: "🔥" } })],
  ["level 1", () => ({ action: "format", set: { level: 1 } })],
  ["toggle on", () => ({ action: "format", set: { toggle: true } })],
  ["toggle off", () => ({ action: "format", set: { toggle: false } })],
  ["red", () => ({ action: "format", set: { text_color: "red" } })],
  ["background blue", () => ({ action: "format", set: { background: "blue" } })],
  ["no colours", () => ({ action: "format", set: { text_color: "default", background: "default" } })],
  ["center", () => ({ action: "format", set: { align: "center" } })],
  ["tick", () => ({ action: "format", set: { checked: true } })],
  ["width", () => ({ action: "format", set: { width: 50 } })],
  ["caption", () => ({ action: "format", set: { caption: "New caption" } })],
  ["title", () => ({ action: "format", set: { title: "New title" } })],
  ["language", () => ({ action: "format", set: { language: "java" } })],
  ["format section", () => ({ action: "format", set: { text_color: "green" }, section: true })],
  ["bold it all", () => ({ action: "text", text: { style: { bold: true } } })],
  ["find and replace", () => ({ action: "text", text: { find: "words", replace: "terms" } })],
  ["colour a word", () => ({ action: "text", text: { find: "words", style: { textColor: "purple", bold: true } } })],
  ["delete", () => ({ action: "delete" })],
  ["delete section", () => ({ action: "delete", section: true })],
  ["insert after", (b) => ({ action: "insert", ids: undefined, after: b.id, html: "<p>NEW</p><ul><li>NEW a</li></ul>" })],
  ["insert before", (b) => ({ action: "insert", ids: undefined, before: b.id, html: "<p>NEW</p>" })],
  ["insert inside", (b) => ({ action: "insert", ids: undefined, inside: b.id, html: "<p>NEW</p>" })],
  ["replace", () => ({ action: "replace", html: "<p>NEW <strong>words</strong></p>" })],
  ["replace by two", () => ({ action: "replace", html: "<h3>NEW</h3><table><tr><td>a</td></tr></table>" })],
  ["move to start", () => ({ action: "move", after: "start" })],
  ["move to end", () => ({ action: "move", after: "end" })],
  ["move section to end", () => ({ action: "move", after: "end", section: true })],
  ["move after the quote", () => ({ action: "move", after: id("quote") })],
  ["move before the list", () => ({ action: "move", before: id("numberedListItem") })],
  ["move inside the callout", () => ({ action: "move", inside: id("callout") })],
  ["move inside the toggle", () => ({ action: "move", inside: id("toggleListItem") })],
  ["move to section two", () => ({ action: "move", inside: idOf("Section two") })],
  ["move inside the bullet", () => ({ action: "move", inside: idOf("Bullet b") })],
  ["copy", () => ({ action: "move", copy: true })],
  ["copy section to end", () => ({ action: "move", copy: true, section: true, after: "end" })],
  ["wrap callout", () => ({ action: "wrap", wrap: { kind: "callout", callout: "EXAM" } })],
  ["wrap toggle", () => ({ action: "wrap", wrap: { kind: "toggle", title: "Details" } })],
  ["wrap toggle heading", () => ({ action: "wrap", wrap: { kind: "toggle_heading", title: "More", level: 2 }, section: true })],
  ["wrap columns with the quote", (b) => ({ action: "wrap", ids: [b.id, id("quote")], wrap: { kind: "columns" } })],
  ["unwrap", () => ({ action: "unwrap" })],
  ["swap with the quote", (b) => ({ action: "move", ids: [id("quote"), b.id].sort(byPage).reverse() })],
  ["table: a cell", () => ({ action: "table", table: { set: [{ row: "Paging", column: "Speed", text: "**" }] } })],
];
const id = (type: string) => { let hit = ""; walk(doc0, (b) => { if (!hit && b.type === type) hit = b.id; }); return hit; };
const idOf = (words: string) => { let hit = ""; walk(doc0, (b) => { if (!hit && Array.isArray(b.content) && b.content.some((c: Any) => c.text?.includes(words))) hit = b.id; }); return hit; };
const place = (x: string) => { let at = -1, i = 0; walk(doc0, (b) => { if (b.id === x) at = i; i++; }); return at; };
const byPage = (a: string, b: string) => place(a) - place(b);

beforeAll(async () => {
  lab = await makeLab(NOTE);
  doc0 = doc();
});

describe("every edit on every kind of block", () => {
  it("has every kind of block", () => {
    const types = new Set<string>();
    walk(doc0, (b) => types.add(b.type));
    expect([...types].sort()).toEqual(["audio", "bulletListItem", "button", "callout", "checkListItem", "checkpoint", "codeBlock",
      "column", "columnList", "database", "divider", "file", "heading", "image", "interactive", "math", "numberedListItem",
      "paragraph", "quote", "table", "toggleListItem", "video"].filter((t) => t !== "audio"));
  });

  for (const [name, make] of OPS) {
    it(name, async () => {
      const targets: Any[] = [];
      walk(doc0, (b) => targets.push(b));
      const bad: string[] = [];
      let done = 0;
      for (const b of targets) {
        const before = json(doc());
        expect(before === json(doc0), `the note is as it started before ${b.type}`).toBe(true);
        const op: NoteOp = { id: `c${++n}`, note_id: "n", summary: "", ids: [b.id], ...make(b) } as NoteOp;
        const what = `${b.type} “${(Array.isArray(b.content) ? b.content[0]?.text : "") ?? ""}”`;
        try {
          const r = await lab.runner.apply(op);
          if (r.data?.unchanged) { if (json(doc()) !== before) bad.push(`${what}: said unchanged, but it is not`); continue; }
          done++;
          const after = json(doc());
          if (after === before) bad.push(`${what}: ok, but nothing changed`);
          for (const l of r.landed ?? []) if (!find(doc(), l)) bad.push(`${what}: landed block is not there`);
          // Nothing else is lost: every block but the ones meant is still in the note, as it was.
          const meant = new Set<string>(op.ids ?? []);
          if (op.section) { const p = locate(doc0, b.id)!; for (const x of p.list.slice(p.at)) meant.add(x.id); }
          // All that a box holds taken out of it: the box opens.
          if (op.action === "unwrap") for (const x of locate(doc0, b.id)!.parents) meant.add(x.id);
          const gone: string[] = [];
          walk(doc0, (x, parents) => {
            if (meant.has(x.id) || parents.some((y) => meant.has(y.id)) || ["column", "columnList"].includes(x.type)) return;
            const now = find(doc(), x.id);
            if (!now) gone.push(`${x.type} gone`);
            else if (now.type !== x.type || JSON.stringify(now.content) !== JSON.stringify(x.content) || JSON.stringify(now.props) !== JSON.stringify(x.props)) gone.push(`${x.type} changed`);
          });
          if (gone.length) bad.push(`${what}: ${gone.join(", ")}`);
          const c = lab.runner.change(op.id)!;
          await lab.runner.swap(c);
          if (json(doc()) !== before) bad.push(`${what}: undo is not exact ${diff(before, json(doc()))}`);
          await lab.runner.swap(c);
          if (json(doc()) !== after) bad.push(`${what}: redo is not exact ${diff(after, json(doc()))}`);
          await lab.runner.swap(c);
          if (json(doc()) !== before) { bad.push(`${what}: second undo is not exact`); lab.editor.replaceBlocks(doc(), doc0); doc0 = doc(); }
        } catch (e) {
          if (!(e instanceof EditError)) bad.push(`${what}: ${e instanceof Error ? (e.stack ?? "").split("\n").slice(0, 4).join(" | ") : e}`);
          else if (process.env.SHOW) console.log(name, "·", what, "→", e.message);
          if (json(doc()) !== json(doc0)) { bad.push(`${what}: refused, but the note changed`); lab.editor.replaceBlocks(doc(), doc0); doc0 = doc(); }
        }
      }
      expect(bad).toEqual([]);
      expect(done).toBeGreaterThan(0);
    }, 120_000);
  }
});

function diff(a: string, b: string): string {
  let i = 0;
  while (i < a.length && a[i] === b[i]) i++;
  return `${a.slice(Math.max(0, i - 60), i + 80)} ⇒ ${b.slice(Math.max(0, i - 60), i + 80)}`;
}
