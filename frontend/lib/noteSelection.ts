// What the student means by "this": the blocks or words selected in the open note, or the
// block their cursor was last in (clicking in the chat takes the focus, not the selection).

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyEditor = any;

export interface NoteSelection {
  /** The selected blocks; empty when nothing is selected. */
  ids: string[];
  /** The selected words, when part of one block. */
  text?: string;
  /** The block the cursor is in. */
  cursor?: string;
}

export function noteSelection(editor: AnyEditor, cursor: string | null): NoteSelection | null {
  try {
    const sel = editor.getSelection?.();
    const ids: string[] = (sel?.blocks ?? []).map((b: { id: string }) => b.id);
    const words = String(editor.getSelectedText?.() ?? "").trim();
    if (ids.length) {
      const own = ids.length === 1 ? textOf(editor.getBlock(ids[0])) : "";
      return { ids, ...(words && ids.length === 1 && words !== own ? { text: words.slice(0, 400) } : {}) };
    }
    // Words selected inside one block: the editor reports no block selection.
    if (words && cursor) return { ids: [cursor], text: words.slice(0, 400) };
  } catch { /* the editor isn't ready: nothing is selected */ }
  return cursor && editor.getBlock?.(cursor) ? { ids: [], cursor } : null;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const textOf = (b: any): string => (Array.isArray(b?.content) ? b.content.map((c: any) => c?.text ?? "").join("").trim() : "");
