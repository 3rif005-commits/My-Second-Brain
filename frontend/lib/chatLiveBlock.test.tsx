// @vitest-environment jsdom
// A chat answer with a live page, inserted into a note (live 2026-11-28: "draw that
// graph" / "make an html block and write this code there" came out as text, and the
// Markdown ate every `*` of the script: wn*Math.sqrt(1-z*z) became wnMath.sqrt(1-zz)).
import { it, expect } from "vitest";
// @ts-ignore — @blocknote/core ships an empty index.d.ts (upstream bug)
import { BlockNoteEditor } from "@blocknote/core";
import { multiColSchema } from "@/components/editor/noteSchema";
import { answerToHtml } from "./answerToHtml";
import { mermaidToDiagrams } from "./embeddedBlocks";

const PAGE = `<style>canvas{display:block}</style>
<canvas id="cv" width="760" height="420"></canvas>
<script>
function step(t,wn,z){var wd=wn*Math.sqrt(1-z*z); return 1-Math.exp(-z*wn*t)*Math.cos(wd*t);}
</script>`;

async function inserted(answer: string) {
  const editor = BlockNoteEditor.create({ schema: multiColSchema });
  editor.mount(document.createElement("div"));
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  return mermaidToDiagrams((await editor.tryParseHTMLToBlocks(answerToHtml(answer))) as any[]);
}

it("a live fence becomes the live block, its code untouched", async () => {
  const blocks = await inserted("Step response of Exercise 1:\n\n```live\n" + PAGE + "\n```");
  const live = blocks.find((b) => b.type === "interactive");
  expect(live).toBeTruthy();
  expect(live.props.html).toContain("var wd=wn*Math.sqrt(1-z*z)");
  expect(live.props.html).toContain("Math.exp(-z*wn*t)");
});

it("a plain HTML snippet being discussed stays code", async () => {
  const blocks = await inserted("A link looks like:\n\n```html\n<a href=\"#\">x</a>\n```");
  expect(blocks.some((b) => b.type === "interactive")).toBe(false);
  expect(blocks.some((b) => b.type === "codeBlock")).toBe(true);
});

it("an html fence stays code even when it is a whole page (asked for code, not a page)", async () => {
  const blocks = await inserted("Here is the HTML:\n\n```html\n" + PAGE + "\n```");
  expect(blocks.some((b) => b.type === "interactive")).toBe(false);
  const code = blocks.find((b) => b.type === "codeBlock");
  expect(code.props.language).toBe("html");
  expect(code.content.map((c: { text: string }) => c.text).join("")).toContain("<script>");
});
