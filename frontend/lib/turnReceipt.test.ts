import { describe, expect, it } from "vitest";
import { turnReceipt, withReceipts } from "./turnReceipt";

describe("what a past reply really did, in the history", () => {
  it("a reply that changed nothing says so; an older reply says nothing", () => {
    expect(turnReceipt({ actions: [] })).toBe("[App note, not the student: your previous reply changed nothing.]");
    expect(turnReceipt({})).toBe("");
  });

  it("each change is named, with what the student did with it", () => {
    const line = turnReceipt({
      actions: [{ id: "c1", what: "Remove the heading “Exercise 03”" }, { id: "c2", what: "Add a live block" },
                { id: "c3", what: "Write Exercise 3 in the note (the note is writing it)" }],
      noteOps: [{ id: "c1", state: "kept" }, { id: "c2", state: "undone" }],
      unitRuns: [{ id: "c3", state: "failed" }],
    });
    expect(line).toBe("[App note, not the student: your previous reply did: Remove the heading “Exercise 03”; "
      + "Add a live block — undone since; Write Exercise 3 in the note (the note is writing it) — failed.]");
  });

  it("rides on the next user message, never on the reply itself", () => {
    const out = withReceipts([
      { role: "user", content: "draw the graph" },
      { role: "assistant", content: "Done! I've inserted it.", receipt: "[App note: changed nothing.]" },
      { role: "user", content: "where is it?" },
    ]);
    expect(out).toEqual([
      { role: "user", content: "draw the graph" },
      { role: "assistant", content: "Done! I've inserted it." },
      { role: "user", content: "[App note: changed nothing.]\n\nwhere is it?" },
    ]);
  });
});

describe("what the app did is a note, never the assistant's words", () => {
  const job = { role: "assistant", content: "", aside: true, receipt: "[App note, not the student: the job finished.]" };
  it("a job before a reply: only its note goes on, with the next question", () => {
    expect(withReceipts([{ role: "user", content: "solve 1" }, job,
      { role: "assistant", content: "Solved. Exercise 2?", receipt: "[App note: wrote it.]" }, { role: "user", content: "yes" }]))
      .toEqual([{ role: "user", content: "solve 1" }, { role: "assistant", content: "Solved. Exercise 2?" },
        { role: "user", content: "[App note, not the student: the job finished.]\n[App note: wrote it.]\n\nyes" }]);
  });
  it("a job alone still separates two questions", () => {
    expect(withReceipts([{ role: "user", content: "/study-guide" }, job, { role: "user", content: "go on" }])
      .map((m) => m.role)).toEqual(["user", "assistant", "user"]);
  });
});
