// The note around a diagram, sent with its Ask AI (live 2026-11-28: with only its own
// code, "check this circuit" was a guess and a right diagram was made wrong).
import { describe, it, expect } from "vitest";
import { blockContext, liveBlockRequest } from "./liveBlock";

const t = (text: string, styles = {}) => ({ type: "text", text, styles });
const p = (...content: unknown[]) => ({ type: "paragraph", content, children: [] });
const doc = [
  { id: "h", type: "heading", props: { level: 2 }, content: [t("Exercise 1 · PLA Design")], children: [
    p(t("Design a PLA for "), { type: "inlineMath", props: { latex: "F_1 = x_1x_2 + x_1\\bar{x}_3" } }),
    { id: "sol", type: "toggleListItem", content: [t("Solution")], children: [
      { type: "table", content: { type: "tableContent", rows: [
        { cells: [[t("Term")], [t("F1")]] }, { cells: [[t("x1")], [t("×")]] }] }, children: [] },
      { id: "d", type: "interactive", props: { html: "flowchart LR" }, children: [] },
      p(t("Answer: "), { type: "inlineMath", props: { latex: "F_1 = x_1" } }),
    ] },
  ] },
  { id: "h2", type: "heading", props: { level: 2 }, content: [t("Exercise 2")], children: [] },
];

describe("the note around a block", () => {
  it("is the whole part it sits in: question, tables and answer, not other diagrams", () => {
    const c = blockContext(doc, "d");
    expect(c).toContain("## Exercise 1 · PLA Design");
    expect(c).toContain("$F_1 = x_1x_2 + x_1\\bar{x}_3$");      // the question, from beside the Solution toggle
    expect(c).toContain("| x1 | × |");
    expect(c).toContain("$F_1 = x_1$");
    expect(c).not.toContain("flowchart");
    expect(c).not.toContain("Exercise 2");
  });

  it("is empty for a block it can't find", () => {
    expect(blockContext(doc, "nope")).toBe("");
  });
});

it("a check request may leave the block unchanged", () => {
  expect(liveBlockRequest("", "check it", "flowchart LR")).toContain("return it UNCHANGED when it is right");
});
