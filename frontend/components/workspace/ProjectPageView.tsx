"use client";

// A project's pages (charter, plan, status, closeout), read-only. They are
// built by code from the project's records and rebuilt after every change the
// project agents make, so typing in them would be lost.
//
// ProjectDocument (2026-12-11): in a project workspace the pages are shown at
// the top of the workspace note itself, the way a study guide is written into
// the note; the user's own writing goes under "My notes" below them.
// ProjectPageView: one page on its own, for a page opened as a tab.
import { useCreateBlockNote } from "@blocknote/react";
import { BlockNoteView } from "@blocknote/mantine";
import { Lock, MessageSquare } from "lucide-react";
import { useTheme } from "@/app/providers";
import { NoteIdContext } from "@/components/editor/noteIdContext";
import { multiColSchema, sanitizeBlocks, type AnyBlock } from "@/components/editor/noteSchema";
import { markerText, type PageKind, type ProjectState } from "@/lib/projectWorkspace";

/** Where a page's section starts in the workspace note (the marker scrolls to it). */
export const pageAnchor = (noteId: string) => `pm-page-${noteId}`;

export function ReadOnlyBlocks({ noteId, blocks }: { noteId: string; blocks: AnyBlock[] }) {
  const { resolvedTheme } = useTheme();
  const content = sanitizeBlocks(blocks);
  const editor = useCreateBlockNote({
    schema: multiColSchema,
    initialContent: content.length > 0 ? content : undefined,
  } as Parameters<typeof useCreateBlockNote>[0]);
  return (
    <NoteIdContext.Provider value={noteId}>
      <BlockNoteView
        editor={editor}
        editable={false}
        slashMenu={false}
        formattingToolbar={false}
        sideMenu={false}
        filePanel={false}
        tableHandles={false}
        theme={resolvedTheme === "dark" ? "dark" : "light"}
      />
    </NoteIdContext.Provider>
  );
}

export function ProjectPageView({ noteId, title, blocks }: {
  noteId: string;
  title: string;
  blocks: AnyBlock[];
}) {
  return (
    <div className="h-full min-w-0 overflow-y-auto">
      <div className="px-6 py-5">
        <h1 className="mb-1 text-[30px] font-bold leading-[38px] text-ink">{title}</h1>
        <p className="mb-4 flex items-center gap-1.5 text-xs text-ink-tertiary">
          <Lock size={12} /> Built from the project&apos;s records. It updates when the AI panel changes them.
        </p>
        <ReadOnlyBlocks noteId={noteId} blocks={blocks} />
      </div>
    </div>
  );
}

export interface DocPage {
  kind: PageKind;
  id: string;
  blocks: AnyBlock[];
  rev: number;
}

/** The project at the top of its workspace note: where it is, what to answer
 *  next, then each page built so far, in reading order; "My notes" closes it. */
export function ProjectDocument({ state, pages, onAsk }: {
  state: ProjectState;
  pages: DocPage[];
  onAsk: () => void;
}) {
  return (
    <div className="mb-2" aria-label="Project document">
      <div className="mb-4 rounded-md border border-line bg-surface-sidebar px-3 py-2 text-sm">
        <div className="font-medium text-ink">{markerText(state)}</div>
        {state.say && <div className="mt-0.5 text-ink-secondary">Next: {state.say}</div>}
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-tertiary">
          <span className="flex items-center gap-1.5">
            <Lock size={12} /> Written by the project agent from the records; it updates after each change.
          </span>
          <button type="button" onClick={onAsk}
            className="flex items-center gap-1 text-accent-500 hover:underline">
            <MessageSquare size={12} /> Answer in the AI panel
          </button>
        </div>
      </div>
      {pages.length === 0 && (
        <p className="text-sm text-ink-tertiary">The charter appears here once its first step is drafted.</p>
      )}
      {pages.map((p) => (
        <section key={`${p.id}:${p.rev}`} id={pageAnchor(p.id)} className="mb-6 scroll-mt-4">
          <ReadOnlyBlocks noteId={p.id} blocks={p.blocks} />
        </section>
      ))}
      <h2 className="mt-8 border-t border-line pt-6 text-[22px] font-semibold text-ink">My notes</h2>
      <p className="mb-2 text-xs text-ink-tertiary">Yours to write in: the project agent never changes this part.</p>
    </div>
  );
}
