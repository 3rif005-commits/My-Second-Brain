// @vitest-environment jsdom
// The chat's changes to the open note, applied and undone on a real BlockNote
// editor, through the same parse path the note uses (BlockEditor.parseDraftHtml).
import { describe, it, expect, beforeEach } from "vitest";
// @ts-ignore — @blocknote/core ships an empty index.d.ts (upstream bug)
import { BlockNoteEditor } from "@blocknote/core";
import { multiColSchema } from "@/components/editor/noteSchema";
import {
  attachCalloutChildren, extractCalloutChildren, inlineMathInTableCells, mergeRedundantToggleHeadings,
} from "@/components/editor/calloutChildren";
import { extractEmbeddedBlocks, mermaidToDiagrams, restoreEmbeddedBlocks } from "./embeddedBlocks";
import { applyOp, noteOutline, readBlocks, undoOp, type NoteOp, type OpTarget } from "./noteOps";
import { placeSourceItems } from "./answerToHtml";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

async function parse(editor: AnyBlock, draft: string): Promise<AnyBlock[]> {
  const { html, embedded } = extractEmbeddedBlocks(draft);
  const doc = new window.DOMParser().parseFromString(html, "text/html");
  const { strippedHtml, calloutChildren } = await extractCalloutChildren(
    mergeRedundantToggleHeadings(inlineMathInTableCells(doc.body.innerHTML)),
    async (h: string) => (await editor.tryParseHTMLToBlocks(h)) as AnyBlock[]);
  const raw = await editor.tryParseHTMLToBlocks(strippedHtml);
  return mermaidToDiagrams(restoreEmbeddedBlocks(attachCalloutChildren(raw, calloutChildren), embedded));
}

/** BlockEditorHandle's note-op methods, on a bare editor. */
function target(editor: AnyBlock): OpTarget {
  return {
    getDocument: () => editor.document,
    getBlock: (id) => editor.getBlock(id),
    insertHtmlAfter: async (id, html) => editor.insertBlocks(await parse(editor, html), id, "after"),
    insertHtmlBefore: async (id, html) => editor.insertBlocks(await parse(editor, html), id, "before"),
    insertHtmlAtEnd: async (html) => {
      const doc = editor.document; const last = doc[doc.length - 1];
      return editor.insertBlocks(await parse(editor, html), last.id, "after");
    },
    replaceBlockWithHtml: async (id, html) => editor.replaceBlocks([id], await parse(editor, html)).insertedBlocks,
    replaceBlockWithBlocks: (id, blocks) => editor.replaceBlocks([id], blocks).insertedBlocks,
    insertBlocksAt: (id, blocks, where) => editor.insertBlocks(blocks, id, where),
    removeBlockIds: (ids) => { const live = ids.filter((i) => editor.getBlock(i)); if (live.length) editor.removeBlocks(live); },
  };
}

/** The document without BlockNote's trailing empty line. */
const blocks = () => (editor.document as AnyBlock[]).filter((b) => !(b.type === "paragraph" && !text(b) && !b.children?.length));
const text = (b: AnyBlock) => (Array.isArray(b.content) ? b.content.map((c: AnyBlock) => c.text ?? "").join("") : "");
const PAGE = "<canvas id=c></canvas>\n<script>\nvar wd=wn*Math.sqrt(1-z*z);\n</script>";
// Exactly what services/agent/note_tools.live_block sends.
const envelope = (block: object) =>
  `<div data-sb-blocks="${JSON.stringify([block]).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;")}"></div>`;

let editor: AnyBlock;
let t: OpTarget;
beforeEach(async () => {
  editor = BlockNoteEditor.create({ schema: multiColSchema });
  editor.mount(document.createElement("div"));
  editor.replaceBlocks(editor.document, await parse(editor,
    "<h2>Exercise 1</h2><p>Peak 42.05 °C at 88 s.</p><table><tr><th>T0</th><th>Tf</th></tr><tr><td>30</td><td>40</td></tr></table><h2>Exercise 2</h2>"));
  t = target(editor);
});

const op = (o: Partial<NoteOp>): NoteOp => ({ id: "c1", note_id: "n", action: "insert", summary: "", ...o });

describe("the outline the chat reads", () => {
  it("names every block with its id, type and first words; a table by its header", () => {
    const o = noteOutline(editor.document);
    expect(o.map((x) => x.type)).toEqual(["heading", "paragraph", "table", "heading"]);
    expect(o[0]).toMatchObject({ level: 2, text: "Exercise 1", depth: 0 });
    expect(o[2].text).toBe("T0 | Tf (2 rows)");
    expect(o.every((x) => typeof x.id === "string" && x.id.length > 8)).toBe(true);
  });
});

describe("a change, applied and undone", () => {
  it("a live page goes in after the table, its code untouched, and Undo takes it out", async () => {
    const tableId = editor.document[2].id;
    const a = await applyOp(t, op({ after: tableId, html: envelope({ type: "interactive", props: { title: "Step", html: PAGE } }) }));
    const doc = editor.document;
    expect(doc[3].type).toBe("interactive");
    expect(doc[3].props.html).toBe(PAGE);                        // every * kept
    expect(a.landed).toEqual([doc[3].id]);
    undoOp(t, a);
    expect(blocks().map((b: AnyBlock) => b.type)).toEqual(["heading", "paragraph", "table", "heading"]);
  });

  it("a replaced block comes back as it was", async () => {
    const p = editor.document[1];
    const a = await applyOp(t, op({ action: "replace", target: p.id,
      html: '<p>Overshoot <span data-inline-content-type="inlineMath" data-latex="M_p = 0.205"></span>.</p>' }));
    expect(editor.document[1].content.some((c: AnyBlock) => c.type === "inlineMath")).toBe(true);
    undoOp(t, a);
    expect(text(editor.document[1])).toBe("Peak 42.05 °C at 88 s.");
  });

  it("a deleted block goes back in its place", async () => {
    const a = await applyOp(t, op({ action: "delete", target: editor.document[1].id }));
    expect(blocks()).toHaveLength(3);
    undoOp(t, a);
    expect(text(editor.document[1])).toBe("Peak 42.05 °C at 88 s.");
    expect(editor.document[2].content.type).toBe("tableContent");
  });

  it("a run of blocks goes in one delete, and one Undo puts the whole run back", async () => {
    // Live 2026-11-29: 49 blocks of a failed attempt took one call (and one Keep/Undo) each.
    const [, peak, table] = editor.document;
    const a = await applyOp(t, op({ action: "delete", target: peak.id, through: table.id }));
    expect(blocks().map(text)).toEqual(["Exercise 1", "Exercise 2"]);
    undoOp(t, a);
    expect(text(editor.document[1])).toBe("Peak 42.05 °C at 88 s.");
    expect(editor.document[2].content.type).toBe("tableContent");
    expect(text(editor.document[3])).toBe("Exercise 2");
  });

  it("start and end are places too", async () => {
    await applyOp(t, op({ after: "start", html: "<p>First</p>" }));
    await applyOp(t, op({ id: "c2", after: "end", html: "<p>Last</p>" }));
    expect(text(editor.document[0])).toBe("First");
    expect(text(blocks()[blocks().length - 1])).toBe("Last");
  });

  it("a block that is gone is said, not guessed", async () => {
    await expect(applyOp(t, op({ after: "no-such-block", html: "<p>x</p>" }))).rejects.toThrow(/no longer in the note/);
    await expect(applyOp(t, op({ action: "delete", target: "no-such-block" }))).rejects.toThrow(/no longer/);
  });
});

// docs/AGENT_RELIABILITY_DIAGNOSIS.md: the chat sees what things look like, reads a
// section in full, moves and rewrites runs, and puts source items straight in.
describe("what the chat can see and do since 2026-12-02", () => {
  const put = async (html: string) => editor.replaceBlocks(editor.document, await parse(editor, html));
  // A callout's words are in its children.
  const all = () => blocks().map((b: AnyBlock) => text(b) || text(b.children?.[0] ?? {}));

  it("the outline tells a callout's kind, a toggle, a code block's language, a colour", async () => {
    await put('<div data-type="callout" data-callout-type="TIP">Read it off.</div>'
      + "<details><summary><h5>Why</h5></summary><p>Because.</p></details>"
      + '<pre><code class="language-python">x = 1</code></pre>'
      + '<blockquote><span data-style-type="textColor" data-value="red">Remember</span></blockquote>');
    const o = noteOutline(editor.document);
    expect(o.find((x) => x.type === "callout")).toMatchObject({ kind: "TIP" });
    expect(o.find((x) => x.type === "heading")).toMatchObject({ toggle: true });
    expect(o.find((x) => x.type === "codeBlock")).toMatchObject({ kind: "python" });
    expect(o.find((x) => x.type === "quote")?.color).toBe("red");
  });

  it("reading a heading gives its whole section; with `through`, the run", async () => {
    await put("<h2>A</h2><p>one</p><h3>A1</h3><p>two</p><h2>B</h2><p>three</p>");
    const doc = editor.document;
    const heads = readBlocks(t, op({ action: "read", target: doc[0].id }));
    expect(heads.map(text)).toEqual(["A", "one", "A1", "two"]);
    expect(readBlocks(t, op({ action: "read", target: doc[1].id })).map(text)).toEqual(["one"]);
    expect(readBlocks(t, op({ action: "read", target: doc[1].id, through: doc[3].id })).map(text))
      .toEqual(["one", "A1", "two"]);
  });

  it("a run is rewritten in one change, and Undo brings every block back", async () => {
    await put("<p>one</p><p>two</p><p>three</p><p>four</p>");
    const doc = editor.document;
    const a = await applyOp(t, op({ action: "replace", target: doc[1].id, through: doc[2].id, html: "<p>2 and 3</p>" }));
    expect(all()).toEqual(["one", "2 and 3", "four"]);
    undoOp(t, a);
    expect(all()).toEqual(["one", "two", "three", "four"]);
  });

  it("a block moves unchanged, never into itself, and goes back on Undo", async () => {
    await put('<p>one</p><div data-type="callout" data-callout-type="TIP">tip</div><p>three</p>');
    const doc = editor.document;
    await expect(applyOp(t, op({ action: "move", target: doc[1].id, after: doc[1].id }))).rejects.toThrow("into itself");
    const a = await applyOp(t, op({ action: "move", target: doc[1].id, after: doc[2].id }));
    expect(all()).toEqual(["one", "three", "tip"]);
    expect(blocks()[2]).toMatchObject({ type: "callout", props: { calloutType: "TIP" } });
    undoOp(t, a);
    expect(all()).toEqual(["one", "tip", "three"]);
    const first = editor.document[0].id;
    const up = await applyOp(t, op({ action: "move", target: editor.document[2].id, after: "start" }));
    expect(all()[0]).toBe("three");
    undoOp(t, up);
    expect(all()).toEqual(["one", "tip", "three"]);
    expect(editor.getBlock(first)).toBeTruthy();
  });

  it("a source token in a change becomes the real figure, with its page pill", async () => {
    const html = placeSourceItems("<p>The step response:</p><p>[[src:ab12cd]]</p>", [{
      token: "[[src:ab12cd]]", kind: "figure", source_id: "s1", note_id: "n", title: "Deck",
      anchor_type: "page", value: 2, label: "Deck p. 2", url: "https://x.test/f.png", caption: "Fig. 1" }], "n");
    await applyOp(t, op({ after: "end", html }));
    const tail = blocks().slice(-3);
    expect(tail.map((b: AnyBlock) => b.type)).toEqual(["paragraph", "image", "checkpoint"]);
    expect(tail[1].props.url).toBe("https://x.test/f.png");
  });
});
