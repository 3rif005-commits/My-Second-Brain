// @vitest-environment jsdom
// A worksheet solved unit by unit (lib/units.ts). The skeleton and one written
// exercise are the backend's own output (fixtures written from
// backend/tests/test_units.py's plan), parsed the way BlockEditor's
// parseDraftHtml does — so a key pinned here is pinned the same way live.
import { describe, it, expect, beforeAll } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
// @ts-ignore — @blocknote/core@0.48.0 ships an empty index.d.ts (upstream bug)
import { BlockNoteEditor } from "@blocknote/core";
import { multiColSchema } from "@/components/editor/noteSchema";
import {
  attachCalloutChildren, extractCalloutChildren, inlineMathInTableCells, mergeRedundantToggleHeadings,
} from "@/components/editor/calloutChildren";
import { extractEmbeddedBlocks, restoreEmbeddedBlocks } from "@/lib/embeddedBlocks";
import {
  bindUnits, headingBlocks, isUntouchedSkeleton, markOf, needsOf, progress, readDraftUnits, unitPassages,
  type Unit, guideMissing, guideStep, chapterNo, isGuidePlan, isUntouchedSection,
  ruleBoxes, hasPlan, onPlansChange, setHasPlan,
} from "./units";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

const fixture = (name: string) =>
  readFileSync(join(__dirname, "..", "components", "editor", "fixtures", name), "utf8");

/** BlockEditor.tsx parseDraftHtml, step for step. */
async function parseDraft(draftHtml: string): Promise<AnyBlock[]> {
  const editor = BlockNoteEditor.create({ schema: multiColSchema });
  editor.mount(document.createElement("div"));
  const { html, embedded } = extractEmbeddedBlocks(draftHtml);
  const doc = new window.DOMParser().parseFromString(html, "text/html");
  const { strippedHtml, calloutChildren } = await extractCalloutChildren(
    mergeRedundantToggleHeadings(inlineMathInTableCells(doc.body.innerHTML)),
    async (h: string) => (await editor.tryParseHTMLToBlocks(h)) as AnyBlock[],
  );
  const raw = await editor.tryParseHTMLToBlocks(strippedHtml);
  return restoreEmbeddedBlocks(attachCalloutChildren(raw as AnyBlock[], calloutChildren), embedded);
}

const text = (b: AnyBlock) => (Array.isArray(b.content) ? b.content.map((c: AnyBlock) => c.text ?? "").join("") : "");

let skeleton: AnyBlock[];
let skeletonHtml: string;

beforeAll(async () => {
  skeletonHtml = fixture("worksheet-skeleton.html");
  skeleton = await parseDraft(skeletonHtml);
});

describe("the skeleton, put into a note", () => {
  it("pins every key to the heading it was written on", () => {
    const pairs = bindUnits(skeleton, readDraftUnits(skeletonHtml));
    const byKey = new Map(pairs.map((p) => [p.key, p.block_id]));
    expect([...byKey.keys()]).toEqual(["", "1", "1.1", "1.2", "2", "revision"]);
    const heads = new Map(headingBlocks(skeleton).map((h) => [h.id, h]));
    expect(text(heads.get(byKey.get("1")!))).toBe("Exercise 01 · Laser beam");
    expect(text(heads.get(byKey.get("1.2")!))).toBe("(b) Intensity");
    expect(text(heads.get(byKey.get("revision")!))).toBe("Revision sheet");
  });

  it("nests questions inside their exercise's toggle heading", () => {
    const ex = headingBlocks(skeleton).find((h) => text(h) === "Exercise 01 · Laser beam");
    expect(ex.props.isToggleable).toBe(true);
    expect(headingBlocks(ex.children).map(text)).toEqual(["(a) Frequency", "(b) Intensity"]);
  });

  it("is untouched until the user types in it", () => {
    const ex = headingBlocks(skeleton).find((h) => text(h) === "Exercise 01 · Laser beam");
    expect(isUntouchedSkeleton(ex)).toBe(true);
    const edited = structuredClone(ex);
    edited.children[1].children.push({ type: "paragraph", content: [{ type: "text", text: "my own working", styles: {} }], children: [] });
    expect(isUntouchedSkeleton(edited)).toBe(false);
  });
});

describe("a written exercise, filled into its heading", () => {
  it("brings its keys with it, so the marks follow the new blocks", async () => {
    const html = fixture("worksheet-unit.html");
    const blocks = await parseDraft(html);
    const pairs = bindUnits(blocks, readDraftUnits(html));
    expect(pairs.map((p) => p.key)).toEqual(["1", "1.1", "1.2"]);
    expect(isUntouchedSkeleton(blocks[0])).toBe(false);    // it holds answers now
  });
});

const unit = (key: string, over: Partial<Unit> = {}): Unit => ({
  key, parent_key: key.includes(".") ? key.slice(0, key.lastIndexOf(".")) : "", depth: key.split(".").length + 1,
  label: "", title: `Q${key}`, question: "", quote: "", page: null, kind: "", rules: [], importance: "",
  state: "written", problems: [], block_id: `b${key}`, pending: false, resource_id: null,
  position: Number(key.replace(/\./g, "")) || 0, ...over,
});

describe("progress and marks", () => {
  const units = [unit("", { parent_key: null }), unit("1"), unit("1.1", { state: "checked" }),
    unit("1.2", { state: "flagged", problems: ["no answer band"] }), unit("2", { state: "planned" })];

  it("counts answers, not exercises", () => {
    const p = progress(units);
    expect(p).toMatchObject({ total: 3, checked: 1, toLook: 1, written: 2 });
    expect(p.next?.key).toBe("1.2");                     // what to look at comes first
  });

  it("gives an exercise the worst mark of its answers", () => {
    expect(markOf(units[1], units)).toEqual({ kind: "flagged", problems: ["no answer band"] });
    expect(markOf(units[2], units).kind).toBe("checked");
    expect(markOf({ ...units[2], pending: true }, units).kind).toBe("pending");
  });

  it("tints each question's own words in its page of the sheet", () => {
    const withQuote = [unit("1.1", { quote: "Find  the frequency", resource_id: "r1", page: 2 }), unit("1.2")];
    expect(unitPassages(withQuote)).toEqual([{ resourceId: "r1", page: 2, text: "Find the frequency" }]);
  });
});

describe("the Needs line", () => {
  const p = (text: string, styles = {}) => ({ type: "paragraph", content: [{ type: "text", text, styles }], children: [] });
  const part = (needs: AnyBlock) => ({
    type: "heading", props: { level: 3, isToggleable: true }, content: [{ type: "text", text: "(a) PAL", styles: {} }],
    children: [p("Design a PAL.", { textColor: "gray" }), needs, p("Not solved yet.")],
  });

  it("is read as the list the student left", () => {
    expect(needsOf(part(p("Needs: K-map F1 · K-map F2, circuit", { textColor: "gray" }))))
      .toEqual(["K-map F1", "K-map F2", "circuit"]);
    expect(needsOf({ children: [p("Design a PAL.")] })).toBeNull();
  });

  it("can be edited without the part counting as the student's own work", () => {
    expect(isUntouchedSkeleton(part(p("Needs: K-map F1 · PAL table")))).toBe(true);   // typed plain
  });
});

describe("a diagram that arrived as code", () => {
  it("becomes the live diagram block; other code stays code", async () => {
    const { mermaidToDiagrams } = await import("./embeddedBlocks");
    const code = (language: string, text: string) =>
      ({ type: "codeBlock", props: { language }, content: [{ type: "text", text, styles: {} }], children: [] });
    const out = mermaidToDiagrams([{ type: "heading", children: [
      code("mermaid", "flowchart LR\n A --> B"), code("python", "print(1)")] }]);
    expect(out[0].children[0]).toMatchObject({ type: "interactive", props: { html: "flowchart LR\n A --> B" } });
    expect(out[0].children[1].type).toBe("codeBlock");
  });
});

describe("the AI check", () => {
  const units = ["", "1", "1.1", "1.2", "2", "revision"].map((k, i) =>
    unit(k, { position: i, ...(k === "" ? { parent_key: null } : k === "revision" ? { parent_key: "" } : {}) }));

  it("sends the answers under a part, or every answer for the whole sheet", async () => {
    const { answersUnder } = await import("./units");
    expect(answersUnder(units, "1").map((u) => u.key)).toEqual(["1.1", "1.2"]);
    expect(answersUnder(units, "1.2").map((u) => u.key)).toEqual(["1.2"]);
    expect(answersUnder(units, "").map((u) => u.key)).toEqual(["1.1", "1.2", "2"]);
  });

  it("sums up what it found", async () => {
    const { checkSummary } = await import("./units");
    const r = (verdict: "agree" | "differ" | "unsure") => ({ key: "k", verdict, blind: "", note: "", why: "" });
    expect(checkSummary([r("agree"), r("agree"), r("differ"), r("unsure")])).toBe("2 agree · 1 differs · 1 not sure");
  });
});

describe("the revision sheet's rule boxes", () => {
  const p = (text: string, bold = false) => ({ type: "paragraph", content: [{ type: "text", text, styles: bold ? { bold: true } : {} }], children: [] });
  const h = (id: string, level: number, text: string, children: unknown[] = []) =>
    ({ id, type: "heading", props: { level }, content: [{ type: "text", text, styles: {} }], children });
  const box = (id: string, name: string, level = "NOTE") => ({ id, type: "callout", props: { calloutType: level }, content: [],
    children: [{ ...p(name, true), content: [{ type: "text", text: name, styles: { bold: true } }, { type: "text", text: " (Ex. 01)", styles: {} }] }] });

  it("finds the boxes after Rules & formulas, up to the next heading, by name and colour", () => {
    const doc = [h("ex1", 2, "Exercise 01"), box("trap", "Not a rule box"),
      h("sheet", 2, "Revision sheet"), h("rules", 3, "Rules & formulas"), p("🟥 must know · 🟧 core"),
      box("b1", "Static gain", "WARNING"), box("b2", "Broïda graphical identification"),
      h("key", 3, "Answer key"), box("b3", "Not a rule box either"), h("next", 2, "Notes")];
    expect(ruleBoxes(doc, "sheet")).toEqual([
      { id: "b1", name: "Static gain", level: "WARNING" },
      { id: "b2", name: "Broïda graphical identification", level: "NOTE" }]);
  });

  it("reads a sheet nested under its heading too, and nothing without one", () => {
    const doc = [h("sheet", 2, "Revision sheet", [h("rules", 3, "Rules & formulas"), box("b1", "Static gain")])];
    expect(ruleBoxes(doc, "sheet").map((b) => b.id)).toEqual(["b1"]);
    expect(ruleBoxes(doc, null)).toEqual([]);
  });
});

describe("which open notes have a worksheet plan", () => {
  it("the viewer hears when a note gains or loses its plan", () => {
    let heard = 0;
    const off = onPlansChange(() => { heard += 1; });
    setHasPlan("n1", true);
    setHasPlan("n1", true);                               // no change, no news
    expect(hasPlan("n1")).toBe(true);
    expect(hasPlan(null)).toBe(false);
    setHasPlan("n1", false);
    expect(hasPlan("n1")).toBe(false);
    expect(heard).toBe(2);
    off();
  });
});


// ---- Phase 3: a study guide's chapters (backend services/workspace/guide_units.py) ----

const GREY = '<span data-style-type="textColor" data-value="gray">';
const GUIDE_SKELETON = `<h1 data-unit="">Step response</h1>
<h2 data-unit="1">Second-order systems</h2>
<p>${GREY}damping and natural frequency</span></p>
<p>${GREY}Lecture 3 p. 1–2</span></p>
<p><em>Not written yet.</em></p>
<h2 data-unit="2">Step response</h2>
<p>${GREY}overshoot, settling</span></p>
<p><em>Not written yet.</em></p>`;

const GUIDE_CHAPTER = `<h2 data-unit="1">Second-order systems</h2>
<div data-type="callout" data-callout-type="OVERVIEW"><details><summary>Overview</summary><p>What this chapter covers.</p></details></div>
<h3 data-anchor="1:p:1" data-unit="1.1">Damping</h3>
<details><summary><h5>Zeta</h5></summary><p>The damping ratio sets the shape.</p></details>
<h3 data-anchor="1:p:2" data-unit="1.2">Natural frequency</h3>
<p>They oscillate at omega n.</p>`;

const gu = (over: Partial<Unit>): Unit => ({
  key: "1", skill: "study-guide", parent_key: "", depth: 2, label: "", title: "Ch", question: "", quote: "",
  page: 1, kind: "chapter", rules: [], needs: [], importance: "", state: "planned", problems: [],
  block_id: null, pending: false, resource_id: "s1", position: 1000, ...over,
});

describe("a study guide's chapters", () => {
  it("the skeleton's title and chapters are pinned by key", async () => {
    const blocks = await parseDraft(GUIDE_SKELETON);
    const pairs = bindUnits(blocks, readDraftUnits(GUIDE_SKELETON));
    expect(pairs.map((p) => p.key)).toEqual(["", "1", "2"]);
  });

  it("a chapter's skeleton section counts as untouched; a written line does not", async () => {
    const blocks = await parseDraft(GUIDE_SKELETON);
    const at = blocks.findIndex((b: AnyBlock) => b.type === "heading" && b.props?.level === 2);
    const next = blocks.findIndex((b: AnyBlock, i: number) => i > at && b.type === "heading");
    const section = blocks.slice(at, next);
    expect(section.length).toBe(4);
    expect(isUntouchedSection(section)).toBe(true);
    const edited = [...section, { type: "paragraph", content: [{ type: "text", text: "my own note", styles: {} }], children: [] }];
    expect(isUntouchedSection(edited)).toBe(false);
  });

  it("a written chapter's sections are pinned; its concepts carry no key", async () => {
    const blocks = await parseDraft(GUIDE_CHAPTER);
    const keys = readDraftUnits(GUIDE_CHAPTER);
    expect(headingBlocks(blocks).length).toBe(keys.length);
    expect(bindUnits(blocks, keys).map((p) => p.key)).toEqual(["1", "1.1", "1.2"]);
  });

  it("progress counts chapters, and a flagged chapter is one to look at", () => {
    const units = [
      gu({ key: "", parent_key: null, depth: 1, kind: "guide", position: 0 }),
      gu({ key: "1", state: "flagged", problems: ["no Overview box"] }),
      gu({ key: "1.1", parent_key: "1", depth: 3, kind: "section", state: "written", position: 1001 }),
      gu({ key: "2", position: 2000 }),
    ];
    expect(isGuidePlan(units)).toBe(true);
    const p = progress(units);
    expect(p.toLook).toBe(1);
    expect(p.next?.key).toBe("1");
  });

  it("what a chapter left out is marked on its page in the viewer", () => {
    const u = gu({ state: "flagged", needs: [
      { resource_id: "s1", page: 2, text: "Overshoot", what: "table" },
    ] as unknown as string[] });
    expect(guideMissing(u)).toHaveLength(1);
    expect(unitPassages([u])).toEqual([{ resourceId: "s1", page: 2, text: "Overshoot" }]);
    // a worksheet's Needs line is not a guide's
    expect(guideMissing({ ...u, skill: "solve-worksheet", needs: ["K-map F1"] })).toEqual([]);
  });
});

describe("a study guide, part by part", () => {
  const plan = (states: Unit["state"][]) => [
    gu({ key: "", parent_key: null, kind: "guide", depth: 1, position: 0 }),
    ...states.map((state, i) => gu({ key: String(i + 1), state, position: (i + 1) * 1000 })),
    gu({ key: "1.1", parent_key: "1", kind: "section", depth: 3, state: "written", position: 1001 }),
  ];

  it("before anything: chapter 1 is next", () => {
    const st = guideStep(plan(["planned", "planned", "planned"]));
    expect(st.chapters).toHaveLength(3);
    expect(st.current).toBeUndefined();
    expect(chapterNo(st, st.next)).toBe("1");
  });

  it("a written chapter waits for Validate; the next one is the first not written", () => {
    const st = guideStep(plan(["checked", "flagged", "planned"]));
    expect(st.current?.key).toBe("2");
    expect(chapterNo(st, st.next)).toBe("3");
    expect(st.validated).toBe(1);
    expect(st.written).toBe(2);
  });

  it("a chapter being written is shown as writing; sections are not chapters", () => {
    const st = guideStep(plan(["checked", "planned"]), new Set(["2"]));
    expect(st.writing?.key).toBe("2");
    expect(st.chapters.map((c) => c.key)).toEqual(["1", "2"]);
  });

  it("all validated: nothing current, nothing next", () => {
    const st = guideStep(plan(["checked", "checked"]));
    expect(st.current).toBeUndefined();
    expect(st.next).toBeUndefined();
    expect(st.validated).toBe(2);
  });
});

describe("a source figure placed in a guide chapter", () => {
  it("lands as an image block with its caption, inside its section", async () => {
    const blocks = await parseDraft(
      '<h2 data-unit="1">Ch</h2><h3 data-anchor="1:p:3" data-unit="1.1">Sec</h3><p>words</p>'
      + '<figure><img src="https://s.test/f3.png?t=a&amp;b=c" alt="Example 1 (p. 3)">'
      + '<figcaption>Example 1 (p. 3)</figcaption></figure>'
      + '<h3 data-anchor="1:p:4" data-unit="1.2">Next</h3>');
    const types = blocks.map((b: AnyBlock) => b.type);
    const img = blocks.find((b: AnyBlock) => b.type === "image");
    expect(img?.props.url).toBe("https://s.test/f3.png?t=a&b=c");
    expect(img?.props.caption).toBe("Example 1 (p. 3)");
    expect(types.indexOf("image")).toBeLessThan(types.lastIndexOf("heading"));
  });
});
