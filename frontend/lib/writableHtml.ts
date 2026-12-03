// A block's HTML in the form the AI writes it: what it reads, it can write back.
//
// The editor's own export is for the clipboard: a callout comes out EMPTY with its
// content after it, a formula as KaTeX, a picture as a signed URL. The chat copied
// that form: an empty callout, a toggle with its content outside, a lost picture
// (live 2026-12-02). Here nesting is kept, formulas are $…$, and what can't be
// written as HTML (a picture, a live block, a source pill) is a placeholder
// `<div data-keep="id">…</div>` that stands for the block itself (restoreKept).
import { compactBlockHtml } from "@/components/editor/editorAI";
import { embedBlocksHtml } from "./embeddedBlocks";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

/** Blocks the AI can't write as HTML: they travel as a placeholder. */
const KEPT: Record<string, string> = {
  image: "picture", video: "video", audio: "audio", file: "file", checkpoint: "source pill",
  interactive: "live block",
};
const LISTS = new Set(["bulletListItem", "numberedListItem", "checkListItem"]);
const DROP = ["data-nesting-level", "data-level", "data-is-toggleable", "data-is-open", "open",
  "data-language", "data-index", "data-callout-icon", "data-checked", "target", "rel"];

const keptLabel = (b: AnyBlock): string => {
  const p = b.props ?? {};
  const name = String(p.caption || p.title || p.label || p.name || "").trim();
  return KEPT[b.type] + (name ? `: ${name.slice(0, 120)}` : "");
};

/** Blocks → HTML, nesting kept. `own` gives the editor's HTML of one block without its
 *  children. `chat`: for the AI (formulas as $…$, placeholders; `look` says what is wrong
 *  with a picture); without it every block is written as the editor exports it (a section
 *  kept to be put back later). */
export async function writableHtml(blocks: AnyBlock[], own: (b: AnyBlock) => Promise<string>,
                                   chat = true, look?: (url: string) => Promise<string>): Promise<string> {
  const doc = new DOMParser().parseFromString("<body></body>", "text/html");

  const one = async (b: AnyBlock): Promise<Node[]> => {
    if (chat && KEPT[b.type]) {
      const d = doc.createElement("div");
      d.setAttribute("data-keep", String(b.id).slice(0, 8));
      const wrong = b.type === "image" && look && b.props?.url ? await look(String(b.props.url)) : "";
      d.textContent = keptLabel(b) + (wrong ? ` — ${wrong}` : "");
      return [d];
    }
    if (chat && b.type === "math") {
      const p = doc.createElement("p");
      p.textContent = `$$${String(b.props?.latex ?? "").trim()}$$`;
      return [p];
    }
    if (b.type === "columnList") {
      // Columns export only with what is in them: written here, side by side.
      const list = doc.createElement("div");
      list.setAttribute("data-type", "columns");
      for (const c of b.children ?? []) {
        const col = doc.createElement("div");
        col.setAttribute("data-type", "column");
        if (c.props?.width && c.props.width !== 1) col.setAttribute("data-width", String(c.props.width));
        col.append(...await many(c.children ?? []));
        list.append(col);
      }
      return [list];
    }
    if (b.type === "column") return many(b.children ?? []);
    if (chat && b.type === "codeBlock") {
      const pre = doc.createElement("pre");
      const code = doc.createElement("code");
      code.className = `language-${b.props?.language || "text"}`;
      code.textContent = (b.content ?? []).map((c: AnyBlock) => c.text ?? "").join("");
      pre.append(code);
      return [pre];
    }
    const made = doc.createElement("div");
    made.innerHTML = compactBlockHtml(await own({ ...b, children: [] }));
    // The editor ends an export with an empty paragraph when the last block isn't text.
    for (let last = made.lastElementChild; made.children.length > 1 && last?.tagName === "P"
      && !last.textContent && !last.children.length; last = made.lastElementChild) {
      made.removeChild(last);
    }
    if (chat) {
      for (const el of made.querySelectorAll('[data-inline-content-type="inlineMath"]')) {
        el.replaceWith(doc.createTextNode(`$${el.getAttribute("data-latex") ?? ""}$`));
      }
      for (const el of made.querySelectorAll("*")) {
        for (const a of DROP) el.removeAttribute(a);
        // The alignment in the form the editor reads it.
        const side = el.getAttribute("data-text-alignment");
        if (side) { el.removeAttribute("data-text-alignment"); el.setAttribute("style", `text-align:${side}`); }
      }
      if (b.type === "callout" && b.props?.calloutIcon) made.firstElementChild?.setAttribute("data-callout-icon", b.props.calloutIcon);
      for (const p of made.querySelectorAll("li > p, td > p, th > p, summary > p")) {
        p.replaceWith(...p.childNodes);
      }
    }
    const kids = await many(b.children ?? []);
    const root = made.firstElementChild;
    if (!root) return kids;
    if (b.type === "callout") {
      root.replaceChildren(...kids);
      return [root];
    }
    const details = root.tagName === "DETAILS" ? root : root.querySelector("li > details");
    if (details) {
      details.append(...kids);
      // A toggle exports as a list item holding the toggle.
      return root === details || !chat ? [...made.childNodes] : [details];
    }
    if (b.type === "heading" && b.props?.isToggleable) {
      const d = doc.createElement("details");
      const s = doc.createElement("summary");
      s.append(...made.childNodes);
      d.append(s, ...kids);
      return [d];
    }
    if (LISTS.has(b.type) && kids.length) {
      (root.querySelector("li:last-child") ?? root).append(...kids);
      return [...made.childNodes];
    }
    return [...made.childNodes, ...kids];
  };

  const many = async (list: AnyBlock[]): Promise<Node[]> => {
    const out: Node[] = [];
    let prev = "";
    for (const b of list) {
      const nodes = await one(b);
      const last = out[out.length - 1] as Element | undefined;
      const first = nodes[0] as Element | undefined;
      // One list, not one list per item.
      if (prev === b.type && LISTS.has(b.type) && nodes.length === 1 && last && first
          && last.tagName === first.tagName) {
        last.append(...first.childNodes);
      } else {
        out.push(...nodes);
      }
      prev = b.type;
    }
    return out;
  };

  doc.body.append(...await many(blocks));
  return doc.body.innerHTML;
}

/** Put the blocks back that `data-keep` placeholders stand for. Throws when one names
 *  a block the note no longer has: the AI is told, rather than a picture lost. */
export function restoreKept(html: string, find: (idStart: string) => AnyBlock | undefined, keepIds = false): string {
  if (!html.includes("data-keep")) return html;
  const doc = new DOMParser().parseFromString(html, "text/html");
  for (const el of [...doc.querySelectorAll("[data-keep]")]) {
    const id = (el.getAttribute("data-keep") ?? "").replace(/[^\w-]/g, "").toLowerCase();
    const block = id.length >= 4 ? find(id) : undefined;
    if (!block) throw new Error(`data-keep="${id}" names no block of the note`);
    const holder = doc.createElement("div");
    holder.innerHTML = embedBlocksHtml([keepIds ? block : withoutIds(block)]);
    el.replaceWith(holder.firstElementChild!);
  }
  return doc.body.innerHTML;
}

function withoutIds(b: AnyBlock): AnyBlock {
  const copy = structuredClone(b);
  const strip = (x: AnyBlock): AnyBlock => {
    const { id: _id, ...rest } = x;
    return { ...rest, children: (rest.children ?? []).map(strip) };
  };
  return strip(copy);
}
