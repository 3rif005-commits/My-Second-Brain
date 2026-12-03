// The AI's HTML → blocks of this editor: its own blocks, callout bodies, columns and
// formulas in table cells included, which BlockNote's parser would drop. Used by the
// editor and by the test lab (evals/editor.eval.ts).
import { attachCalloutChildren, extractCalloutChildren, inlineMathInTableCells, mergeRedundantToggleHeadings } from "./calloutChildren";
import { embedBlocksHtml, extractEmbeddedBlocks, mermaidToDiagrams, restoreEmbeddedBlocks } from "@/lib/embeddedBlocks";
import { restoreKept } from "@/lib/writableHtml";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

interface Parser {
  tryParseHTMLToBlocks: (html: string) => AnyBlock[] | Promise<AnyBlock[]>;
  forEachBlock: (fn: (b: AnyBlock) => boolean) => void;
}

/** `keepIds`: a block standing for itself (`data-keep`) comes back under its own id. */
export async function parseDraft(editor: Parser, draft: string, keepIds = false): Promise<AnyBlock[]> {
  const blockStarting = (idStart: string) => {
    let hit: AnyBlock | undefined;
    editor.forEachBlock((b: AnyBlock) => {
      if (String(b.id).toLowerCase().startsWith(idStart)) hit = b;
      return !hit;
    });
    return hit;
  };
  // Ready-made blocks (source inserts, citation pills) skip the HTML parser.
  const kept = restoreKept(draft, blockStarting, keepIds);
  const { html, embedded } = extractEmbeddedBlocks(await columnsToBlocks(editor, kept, keepIds));
  const doc = new window.DOMParser().parseFromString(html, "text/html");
  const { strippedHtml, calloutChildren } = await extractCalloutChildren(
    mergeRedundantToggleHeadings(inlineMathInTableCells(doc.body.innerHTML)),
    async (h: string) => (await editor.tryParseHTMLToBlocks(h)) as AnyBlock[],
  );
  const raw = await editor.tryParseHTMLToBlocks(strippedHtml);
  return mermaidToDiagrams(restoreEmbeddedBlocks(attachCalloutChildren(raw as AnyBlock[], calloutChildren), embedded));
}

/** `<div data-type="columns"><div data-type="column">…` → the columns block. */
async function columnsToBlocks(editor: Parser, html: string, keepIds: boolean): Promise<string> {
  if (!html.includes('data-type="columns"')) return html;
  const doc = new window.DOMParser().parseFromString(html, "text/html");
  for (const el of [...doc.querySelectorAll('[data-type="columns"]')]) {
    if (!doc.contains(el) || el.parentElement?.closest('[data-type="columns"]')) continue;
    const columns: AnyBlock[] = [];
    for (const c of [...el.children]) {
      const inner = await parseDraft(editor, c.getAttribute("data-type") === "column" ? c.innerHTML : c.outerHTML, keepIds);
      const width = Number(c.getAttribute("data-width"));
      columns.push({ type: "column", props: { width: width > 0 ? width : 1 }, children: inner.length ? inner : [{ type: "paragraph" }] });
    }
    if (!columns.length) { el.remove(); continue; }
    const holder = doc.createElement("div");
    holder.innerHTML = embedBlocksHtml(columns.length > 1 ? [{ type: "columnList", props: {}, children: columns }] : columns[0].children);
    el.replaceWith(holder.firstElementChild!);
  }
  return doc.body.innerHTML;
}
