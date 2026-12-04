"use client";

// Skills in the editor's selection menu.
//
// Select text, open the AI menu, and the skills that declared
// `surfaces: [selection]` sit above BlockNote's own "Improve writing" family.
// A click sends the skill's body as the prompt through xl-ai's own invokeAI —
// the same transport, passthrough, run log and budget every other editor AI
// request uses — and the result lands in xl-ai's accept/reject review, so a
// skill cannot change the user's text without them seeing the diff first.
//
// The output contract decides what the model may touch: `insert_below` may
// only ADD blocks, `rewrite_selection` may only UPDATE the selected ones.
// Neither may delete.

import { useEffect, useState } from "react";
import { useBlockNoteEditor } from "@blocknote/react";
import {
  AIExtension, AIMenu, AIToolbarButton, getDefaultAIMenuItems,
  type AIMenuSuggestionItem,
} from "@blocknote/xl-ai";
import { askChat } from "@/lib/askChat";

export type SelectionSkill = {
  name: string;
  description: string;
  output: "insert_below" | "rewrite_selection";
  prompt: string;
};

type Status = Parameters<typeof getDefaultAIMenuItems>[1];
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyEditor = any;

// ── keeping the selection ────────────────────────────────────────────────────
//
// Opening the AI menu makes the editor read-only, and that sometimes
// collapses ProseMirror's selection to its head — measured live, [3,26] →
// [3,3], not on every click. xl-ai decides which items to show, and what
// `useSelection` acts on, from that selection, so a collapsed one silently
// turns "act on what I selected" into "continue writing at the cursor". The
// range is remembered when the button is pressed and put back after the menu
// opens and again right before a run — only while the document is unchanged,
// because a stale range would point at different text.

let saved: { sel: AnyEditor; doc: AnyEditor } | null = null;

export function rememberSelection(editor: AnyEditor): void {
  const state = editor.prosemirrorView?.state;
  saved = state && !state.selection.empty ? { sel: state.selection, doc: state.doc } : null;
}

export function restoreSelection(editor: AnyEditor): boolean {
  const view = editor.prosemirrorView;
  if (!saved || !view) return false;
  if (view.state.doc !== saved.doc) { saved = null; return false; }
  if (!view.state.selection.eq(saved.sel)) {
    view.dispatch(view.state.tr.setSelection(saved.sel));
  }
  return true;
}

/** xl-ai's toolbar button, with the selection held across the menu opening. */
export function SelectionKeepingAIButton() {
  const editor = useBlockNoteEditor();
  return (
    <span
      className="contents"
      onPointerDownCapture={() => rememberSelection(editor)}
      onClick={() => {
        // After xl-ai's own handler has opened the menu; once more on the
        // next tick, because the collapse can land after the click.
        restoreSelection(editor);
        setTimeout(() => restoreSelection(editor), 0);
      }}
    >
      <AIToolbarButton />
    </span>
  );
}

/** Which edits a skill's output contract allows. */
export function streamToolsFor(output: SelectionSkill["output"]) {
  return output === "rewrite_selection"
    ? { add: false, delete: false, update: true }
    : { add: true, delete: false, update: false };
}

/** What a click on a skill says in the chat: its name, so the chat loads exactly that skill. */
export function skillRequest(s: Pick<SelectionSkill, "name" | "output">): string {
  return s.output === "rewrite_selection"
    ? `Use the ${s.name} skill on the part I selected (change it in place).`
    : `Use the ${s.name} skill on the part I selected (put the result just below it).`;
}

function title(name: string) {
  return name.replace(/-/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

/** BlockNote's own menu items, said as requests to the chat: the chat makes the change with
 *  its note tools, in its change list, with its Undo, on the model the student chose. An item
 *  not listed here ("Translate…", "Write anything") only fills the prompt box, whose text
 *  goes to the chat too (`chatPrompt`). */
export const CHAT_REQUESTS: Record<string, string> = {
  improve_writing: "Improve the writing of the part I selected. Change it in place; keep its meaning.",
  fix_spelling: "Fix the spelling and grammar of the part I selected. Change it in place, nothing else.",
  simplify: "Make the part I selected simpler to read. Change it in place; keep its meaning.",
  continue_writing: "Continue writing from where my cursor is, in the same style.",
  summarize: "Write a short summary of this note where my cursor is.",
  action_items: "List the action items of this note where my cursor is, as a to-do list.",
};

/** What the student typed in the AI menu, as a message to the chat. */
export function chatPrompt(typed: string, selected: boolean): string {
  const t = typed.trim();
  return selected ? `${t} (the part I selected)` : t;
}

function toChat(editor: AnyEditor, item: AIMenuSuggestionItem): AIMenuSuggestionItem {
  const asked = CHAT_REQUESTS[item.key];
  if (!asked) return item;
  return {
    ...item,
    onItemClick: () => {
      restoreSelection(editor);
      editor.getExtension(AIExtension)?.closeAIMenu?.();
      askChat(asked);
    },
  };
}

/** The AI menu's items: skills first when text is selected, then BlockNote's
 *  own. With no selection, or once a run is under way, the menu is exactly
 *  what it was — a skill never appears where it has nothing to act on. */
export function selectionMenuItems(
  editor: AnyEditor,
  status: Status,
  skills: SelectionSkill[],
  defaults: (e: AnyEditor, s: Status) => AIMenuSuggestionItem[] = getDefaultAIMenuItems,
): AIMenuSuggestionItem[] {
  const own = defaults(editor, status);
  // Only while asking: a run's review buttons (accept, revert…) stay BlockNote's.
  const base = status === "user-input" ? own.map((i) => toChat(editor, i)) : own;
  if (status !== "user-input" || !editor.getSelection?.() || skills.length === 0) {
    return base;
  }
  const items: AIMenuSuggestionItem[] = skills.map((s) => ({
    key: `skill:${s.name}`,
    title: title(s.name),
    subtext: s.description,
    aliases: [s.name],
    group: "Skills",
    size: "small",
    // One editing layer (docs/plans/2026-12-04-one-editing-layer.md): a skill runs in the chat,
    // which reads the selection and edits the note with its own tools, in its change list,
    // with its Undo — the same whether the skill is clicked here or asked for in words.
    onItemClick: async () => {
      restoreSelection(editor);
      editor.getExtension(AIExtension)?.closeAIMenu?.();
      askChat(skillRequest(s));
    },
  }));
  return [...items, ...base];
}

let cached: Promise<SelectionSkill[]> | null = null;

/** Fetched once per page load: the list is bundled files, not user data. */
export function useSelectionSkills(): SelectionSkill[] {
  const [skills, setSkills] = useState<SelectionSkill[]>([]);
  useEffect(() => {
    let live = true;
    cached ??= fetch("/api/skills/surface/selection")
      .then((r) => (r.ok ? r.json() : { skills: [] }))
      .then((d) => d.skills ?? [])
      .catch(() => { cached = null; return []; });
    cached.then((s) => { if (live) setSkills(s); });
    return () => { live = false; };
  }, []);
  return skills;
}

/** Drop-in for AIMenuController's `aiMenu` prop. */
export function SkillAIMenu(props: React.ComponentProps<typeof AIMenu>) {
  const skills = useSelectionSkills();
  const editor = useBlockNoteEditor();
  // The menu may render before the button's restore runs, and AIMenu
  // memoises its items on the `items` function — a new render with a new
  // function is what makes it look at the restored selection.
  const [, setRestored] = useState(0);
  useEffect(() => {
    if (restoreSelection(editor)) setRestored((n) => n + 1);
  }, [editor]);
  return (
    <AIMenu
      {...props}
      items={(ed, status) => selectionMenuItems(ed, status, skills)}
      onManualPromptSubmit={(typed) => {
        if (!typed.trim()) return;
        const selected = !!editor.getSelection?.();
        restoreSelection(editor);
        editor.getExtension(AIExtension)?.closeAIMenu?.();
        askChat(chatPrompt(typed, selected));
      }}
    />
  );
}
