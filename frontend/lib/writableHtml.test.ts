// @vitest-environment jsdom
// What the AI reads of a note, it can write back: the same blocks come out.
import { beforeEach, describe, expect, it, vi } from "vitest";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push() {} }), usePathname: () => "/", useSearchParams: () => new URLSearchParams(),
}));
import { BlockNoteEditor } from "@blocknote/core";
import { multiColSchema } from "@/components/editor/noteSchema";
import {
  attachCalloutChildren, extractCalloutChildren, inlineMathInTableCells, mergeRedundantToggleHeadings,
} from "@/components/editor/calloutChildren";
import { embedBlocksHtml, extractEmbeddedBlocks, restoreEmbeddedBlocks } from "./embeddedBlocks";
import { restoreKept, writableHtml } from "./writableHtml";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

let editor: Any;
const own = async (b: Any): Promise<string> => editor.blocksToHTMLLossy([b]);
const find = (id: string) => (editor.document as Any[]).find((b) => b.id.startsWith(id));

/** As BlockEditor.parseDraftHtml. */
async function parse(draft: string): Promise<Any[]> {
  const { html, embedded } = extractEmbeddedBlocks(restoreKept(draft, find));
  const doc = new window.DOMParser().parseFromString(html, "text/html");
  const { strippedHtml, calloutChildren } = await extractCalloutChildren(
    mergeRedundantToggleHeadings(inlineMathInTableCells(doc.body.innerHTML)),
    async (h: string) => (await editor.tryParseHTMLToBlocks(h)) as Any[]);
  const raw = await editor.tryParseHTMLToBlocks(strippedHtml);
  return restoreEmbeddedBlocks(attachCalloutChildren(raw as Any[], calloutChildren), embedded);
}

async function load(html: string): Promise<Any[]> {
  editor.replaceBlocks(editor.document, await parse(html));
  const doc = editor.document as Any[];
  const last = doc[doc.length - 1];
  return last?.type === "paragraph" && !last.content.length ? doc.slice(0, -1) : doc;
}

/** The shape of blocks: type, what matters of props, text with styles, children. */
const shape = (blocks: Any[]): Any => blocks.map((b) => [b.type,
  { level: b.props?.level, toggle: b.props?.isToggleable || undefined, kind: b.props?.calloutType, color: b.props?.textColor },
  JSON.stringify(b.content ?? null).replace(/"id":"[^"]*"/g, ""), shape(b.children ?? [])]);

beforeEach(() => {
  editor = BlockNoteEditor.create({ schema: multiColSchema } as Any);
  editor.mount(document.createElement("div"));
});

const DRAFT = '<h3>Sec</h3><p>Some <strong>bold</strong>, <code>a</code> and '
  + '<span data-style-type="textColor" data-value="red">red</span>.</p>'
  + '<div data-type="callout" data-callout-type="FORMULA"><p><strong>Gain</strong></p><p>K is the gain</p>'
  + '<ul><li>one</li><li>two</li></ul></div>'
  + '<details><summary><h5>Why</h5></summary><p>Because.</p><blockquote>Remember</blockquote></details>'
  + '<details><summary>Plain toggle</summary><p>Inside.</p></details>'
  + '<ul><li>one<ul><li>deep</li></ul></li><li>two</li></ul><ol><li>first</li><li>second</li></ol>'
  + '<table><tr><th>A</th><th>B</th></tr><tr><td>y</td><td>2</td></tr></table>'
  + '<pre><code class="language-python">x = 1\ny = 2</code></pre>';

describe("what the AI reads, it can write back", () => {
  it("callouts, toggles, lists, tables, code and colours come back the same", async () => {
    const before = await load(DRAFT);
    const html = await writableHtml(before, own);
    expect(html).toContain('<div data-type="callout" data-callout-type="FORMULA"><p><strong>Gain</strong></p>');
    expect(html).toMatch(/<details><summary><h5>Why<\/h5><\/summary><p>Because\.<\/p><blockquote>Remember<\/blockquote><\/details>/);
    expect(html).toContain("<ul><li>one<ul><li>deep</li></ul></li><li>two</li></ul>");
    expect(html).not.toMatch(/data-nesting-level|data-is-toggleable|📐/);
    const wanted = shape(before);
    expect(shape(await load(html))).toEqual(wanted);
  });

  it("a section kept to be put back later keeps its boxes' content too", async () => {
    const before = await load(DRAFT);
    const wanted = shape(before);
    expect(shape(await load(await writableHtml(before, own, false)))).toEqual(wanted);
  });

  it("a picture is a placeholder, and comes back as itself", async () => {
    await load("<p>Before</p>" + embedBlocksHtml([
      { type: "image", props: { url: "https://x.test/secret-token.png", caption: "Step response" } },
      { type: "math", props: { latex: "a < b" } }]) + "<p>After</p>");
    const doc = (editor.document as Any[]).slice(0, 4);
    const html = await writableHtml(doc, own);
    expect(html).not.toContain("secret-token");
    expect(html).toContain(`data-keep="${doc[1].id.slice(0, 8)}"`);
    expect(html).toContain("picture: Step response");
    expect(await writableHtml(doc, own, true, async () => "BLANK")).toContain("picture: Step response — BLANK");
    expect(html).toContain("$$a &lt; b$$");
    const back = await parse(`<h4>New title</h4><div data-keep="${doc[1].id.slice(0, 8)}"></div><p>Rewritten</p>`);
    expect(back.map((b) => b.type)).toEqual(["heading", "image", "paragraph"]);
    expect(back[1].props.url).toBe("https://x.test/secret-token.png");
    expect(back[1].id).not.toBe(doc[1].id);
  });

  it("a placeholder for a block that is gone is an error, not a lost picture", () => {
    expect(() => restoreKept('<div data-keep="deadbeef"></div>', () => undefined)).toThrow(/no block/);
  });
});
