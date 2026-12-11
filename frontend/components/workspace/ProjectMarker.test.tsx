import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ProjectMarker } from "./ProjectMarker";
import { ProjectDocument } from "./ProjectPageView";
import { NoteStarters } from "./SessionChrome";
import type { ProjectState } from "@/lib/projectWorkspace";

const STATE: ProjectState = {
  project: { id: "p", title: "Plant Pals", phase: "Initiate", status: "Proposed", agent: "Initiation" },
  phases: ["Initiate", "Plan", "Execute", "Close"],
  steps: [
    { key: "I.case", title: "Business case", required: true, state: "validated" },
    { key: "I.landscape", title: "Landscape and benchmarks", required: true, state: "ready" },
    { key: "I.goals", title: "Goals", required: true, state: "missing" },
  ],
  next: { key: "I.landscape", title: "Landscape and benchmarks", n: 2, of: 3, state: "ready" },
  say: "Read the draft of \"Landscape and benchmarks\"; say \"yes\" or correct it in your own words",
  pages: { charter: "c-1" },
};

describe("ProjectMarker", () => {
  it("says where the project is, and opens to every step, what to say next and the pages", async () => {
    const onAsk = vi.fn();
    const onOpenPage = vi.fn();
    render(<ProjectMarker state={STATE} onAsk={onAsk} onOpenPage={onOpenPage} />);
    await userEvent.click(screen.getByRole("button", { name: /Initiation · step 2 of 3: Landscape/ }));
    const steps = screen.getByRole("list", { name: "Steps of this phase" });
    expect(steps.textContent).toContain("1. Business case");
    expect(steps.textContent).toContain("done");
    expect(steps.textContent).toContain("draft waits for your OK");
    expect(screen.getByText(/correct it in your own words/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Charter/ }));
    expect(onOpenPage).toHaveBeenCalledWith("c-1");
  });

  it("shows nothing for a workspace that is not a project", () => {
    const { container } = render(<ProjectMarker state={{ project: null }} onAsk={() => {}} onOpenPage={() => {}} />);
    expect(container.textContent).toBe("");
  });
});

describe("NoteStarters", () => {
  it("offers to start a project only when the workspace is not one", async () => {
    const onProject = vi.fn();
    const { rerender } = render(<NoteStarters jobs={[]} sourceCount={1} onJob={() => {}} onWrite={() => {}} onProject={onProject} />);
    await userEvent.click(screen.getByRole("button", { name: /Start a project/ }));
    expect(onProject).toHaveBeenCalled();
    rerender(<NoteStarters jobs={[]} sourceCount={1} onJob={() => {}} onWrite={() => {}} />);
    expect(screen.queryByRole("button", { name: /Start a project/ })).toBeNull();
  });
});

describe("ProjectDocument", () => {
  it("heads the workspace note with where the project is and what to answer, then My notes", async () => {
    const onAsk = vi.fn();
    render(<ProjectDocument state={STATE} pages={[]} onAsk={onAsk} />);
    const doc = screen.getByLabelText("Project document");
    expect(doc.textContent).toContain("Initiation · step 2 of 3: Landscape and benchmarks");
    expect(doc.textContent).toContain("Next: Read the draft");
    expect(doc.textContent).toContain("The charter appears here");
    expect(screen.getByRole("heading", { name: "My notes" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /Answer in the AI panel/ }));
    expect(onAsk).toHaveBeenCalled();
  });
});
