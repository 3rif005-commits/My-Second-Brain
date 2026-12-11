import { describe, expect, it } from "vitest";
import { markerText, pageIds, type ProjectState } from "./projectWorkspace";

const base: ProjectState = {
  project: { id: "p", title: "Plant Pals", phase: "Initiate", status: "Proposed", agent: "Initiation" },
  steps: [],
  pages: { charter: "c-1", source: "s-1" },
};

describe("the project marker", () => {
  it("names the phase and the step that waits", () => {
    expect(markerText({ ...base, next: { key: "I.goals", title: "Goals", n: 3, of: 11, state: "missing" } }))
      .toBe("Initiation · step 3 of 11: Goals");
  });

  it("says when a phase only waits for approval, and when work is tracked", () => {
    expect(markerText({ ...base, next: null, gate_ready: true })).toBe("Initiation · ready for approval");
    expect(markerText({ ...base, project: { ...base.project!, phase: "Execute", status: "Active" }, next: null }))
      .toBe("Execution · check-in");
  });

  it("says a finished project is done", () => {
    expect(markerText({ ...base, project: { ...base.project!, phase: "Close", status: "Done" } })).toBe("Done");
  });

  it("is empty when the workspace is not a project", () => {
    expect(markerText({ project: null })).toBe("");
  });
});

describe("the project's pages", () => {
  it("are the agent's pages in reading order, never the proposal", () => {
    expect(pageIds({ ...base, pages: { status: "s", charter: "c", plan: "p", source: "x" } })).toEqual(["c", "p", "s"]);
    expect(pageIds(null)).toEqual([]);
  });
});
