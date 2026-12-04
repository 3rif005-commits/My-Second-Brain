import { describe, it, expect } from "vitest";
import { wordsAsText } from "./noteFormat";

describe("a line made a formula", () => {
  it("keeps its words as words, its letters and functions as maths", () => {
    expect(wordsAsText("Average waiting time = total waiting time / number of processes"))
      .toBe("\\text{Average waiting time} = \\text{total waiting time} / \\text{number of processes}");
    expect(wordsAsText("y = sin x + 2n")).toBe("y = \\sin x + 2n");
    expect(wordsAsText("\\frac{a}{b} = c")).toBe("\\frac{a}{b} = c");
  });
});
