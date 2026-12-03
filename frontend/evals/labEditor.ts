// A real BlockNote editor with this app's schema, and the runner the note pane uses.
// For the unit tests and the chat's test lab; never shipped.
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
// @ts-ignore — @blocknote/core ships an empty index.d.ts (upstream bug)
import { BlockNoteEditor } from "@blocknote/core";
import { multiColSchema } from "@/components/editor/noteSchema";
import { compactBlockHtml } from "@/components/editor/editorAI";
import { parseDraft } from "@/components/editor/draftHtml";
import { NoteRunner } from "@/lib/noteRunner";
import { writableHtml } from "@/lib/writableHtml";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Any = any;

export interface Lab { editor: Any; runner: NoteRunner; title: string }

export function makeEditor(): Any {
  const editor: Any = BlockNoteEditor.create({ schema: multiColSchema } as Any);
  editor.mount(document.createElement("div"));
  // What BlockNoteView gives the editor: React blocks rendered for export.
  editor.elementRenderer = (node: Any, container: HTMLElement) => {
    const root = createRoot(container);
    flushSync(() => root.render(node));
  };
  return editor;
}

export async function makeLab(html: string | Any[], title = "Lab note"): Promise<Lab> {
  const editor = makeEditor();
  const own = async (b: Any): Promise<string> => editor.blocksToHTMLLossy([b]);
  const lab: Lab = { editor, title, runner: null as unknown as NoteRunner };
  lab.runner = new NoteRunner({
    get document() { return editor.document; },
    schema: editor.schema,
    transact: (fn) => editor.transact(() => fn()),
    getBlock: (id) => editor.getBlock(id),
    insertBlocks: (blocks, id, where) => editor.insertBlocks(blocks, id, where),
    removeBlocks: (ids) => { editor.removeBlocks(ids); },
    replaceBlocks: (remove, insert) => editor.replaceBlocks(remove, insert),
    updateBlock: (id, update) => editor.updateBlock(id, update),
    parse: (draft) => parseDraft(editor, draft, true),
    html: async (blocks) => compactBlockHtml(await writableHtml(blocks, own, true)),
    title: () => lab.title,
    setTitle: (t) => { lab.title = t; },
  });
  editor.replaceBlocks(editor.document, typeof html === "string" ? await parseDraft(editor, html) : html);
  return lab;
}
