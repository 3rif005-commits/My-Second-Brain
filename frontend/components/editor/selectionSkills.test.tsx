// @vitest-environment jsdom
import { describe, it, expect, vi } from "vitest";
import { CHAT_REQUESTS, chatPrompt, selectionMenuItems, skillRequest, streamToolsFor, type SelectionSkill } from "./selectionSkills";

const SKILL: SelectionSkill = {
  name: "define-terms", description: "Define every term.",
  output: "insert_below", prompt: "Add a bulleted list…",
};
const DEFAULTS = () => [{ key: "improve_writing", title: "Improve writing",
  onItemClick: () => {} }] as never[];

function editor(selected: boolean, invokeAI = vi.fn()) {
  return {
    getSelection: () => (selected ? { blocks: [{ id: "b1" }] } : undefined),
    getExtension: () => ({ invokeAI }),
  };
}

describe("selection menu skills", () => {
  it("puts skills above the defaults when text is selected", () => {
    const items = selectionMenuItems(editor(true), "user-input", [SKILL], DEFAULTS);
    expect(items.map((i) => i.key)).toEqual(["skill:define-terms", "improve_writing"]);
    expect(items[0].title).toBe("Define terms");
  });

  it("leaves the menu alone with no selection, or once a run is under way", () => {
    for (const [sel, status] of [[false, "user-input"], [true, "user-reviewing"],
                                  [true, "ai-writing"]] as const) {
      const keys = selectionMenuItems(editor(sel), status, [SKILL], DEFAULTS).map((i) => i.key);
      expect(keys).toEqual(["improve_writing"]);
    }
  });

  it("asks the chat for the skill instead of running its own AI", async () => {
    const invokeAI = vi.fn();
    const asked: string[] = [];
    const on = (e: Event) => asked.push((e as CustomEvent).detail.text);
    window.addEventListener("ask-chat", on);
    const [item] = selectionMenuItems(editor(true, invokeAI), "user-input", [SKILL], DEFAULTS);
    await item.onItemClick(() => {});
    window.removeEventListener("ask-chat", on);
    expect(invokeAI).not.toHaveBeenCalled();
    expect(asked[0]).toContain(SKILL.name);
  });

  it("lets the output contract decide what may change — and never delete", () => {
    expect(streamToolsFor("insert_below")).toEqual({ add: true, update: false, delete: false });
    expect(streamToolsFor("rewrite_selection")).toEqual({ add: false, update: true, delete: false });
  });
});

describe("keeping the selection across the menu opening", () => {
  function fakeView(from: number, to: number) {
    const doc = {};
    const mk = (f: number, t: number) => ({ from: f, to: t, empty: f === t,
      eq: (o: { from: number; to: number }) => o.from === f && o.to === t });
    const view = {
      state: { doc, selection: mk(from, to),
               tr: { setSelection: (s: unknown) => ({ sel: s }) } },
      dispatch: vi.fn((tr: { sel: ReturnType<typeof mk> }) => { view.state.selection = tr.sel; }),
    };
    return { view, mk, editor: { prosemirrorView: view } };
  }

  it("puts back a range that collapsed while the document stayed the same", async () => {
    const { rememberSelection, restoreSelection } = await import("./selectionSkills");
    const { view, mk, editor } = fakeView(3, 26);
    rememberSelection(editor);
    view.state.selection = mk(3, 3);                  // the collapse
    expect(restoreSelection(editor)).toBe(true);
    expect(view.state.selection.from).toBe(3);
    expect(view.state.selection.to).toBe(26);
  });

  it("never restores onto a changed document", async () => {
    const { rememberSelection, restoreSelection } = await import("./selectionSkills");
    const { view, mk, editor } = fakeView(3, 26);
    rememberSelection(editor);
    view.state.doc = {};                                  // text changed
    view.state.selection = mk(3, 3);
    expect(restoreSelection(editor)).toBe(false);
    expect(view.dispatch).not.toHaveBeenCalled();
  });
});


describe("a skill clicked in the AI menu", () => {
  it("is asked for in the chat by name, with where its result goes", () => {
    expect(skillRequest({ name: "define-terms", output: "insert_below" })).toMatch(/define-terms skill.*below/);
    expect(skillRequest({ name: "tidy", output: "rewrite_selection" })).toMatch(/tidy skill.*in place/);
  });
});


describe("BlockNote's own items", () => {
  it("are asked for in the chat; prompt-only items and review buttons stay as they were", async () => {
    const invokeAI = vi.fn();
    const asked: string[] = [];
    const on = (e: Event) => asked.push((e as CustomEvent).detail.text);
    window.addEventListener("ask-chat", on);
    const own = (_e: unknown, status: string) => status === "user-input"
      ? [{ key: "improve_writing", title: "Improve Writing", onItemClick: vi.fn() },
         { key: "translate", title: "Translate…", onItemClick: vi.fn() }]
      : [{ key: "accept", title: "Accept", onItemClick: vi.fn() }];
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const items = selectionMenuItems(editor(true, invokeAI), "user-input", [], own as any);
    await items[0].onItemClick(() => {});
    await items[1].onItemClick(() => {});          // "Translate…" only fills the prompt box
    window.removeEventListener("ask-chat", on);
    expect(asked).toEqual([CHAT_REQUESTS.improve_writing]);
    expect(items[1].key).toBe("translate");
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    expect(selectionMenuItems(editor(true), "user-reviewing", [], own as any).map((i) => i.key)).toEqual(["accept"]);
  });
  it("what the student types goes to the chat", () => {
    expect(chatPrompt(" make it a table ", true)).toBe("make it a table (the part I selected)");
    expect(chatPrompt("write a haiku", false)).toBe("write a haiku");
  });
});
