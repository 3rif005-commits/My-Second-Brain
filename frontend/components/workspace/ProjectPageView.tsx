"use client";

// One of a project's pages (charter, plan, status, closeout) in a workspace
// tab: read-only. The page is built by code from the project's records and
// rebuilt after every change the project agents make, so typing in it would be
// lost; the shell remounts this view with the new content when it changes.
import { useCreateBlockNote } from "@blocknote/react";
import { BlockNoteView } from "@blocknote/mantine";
import { Lock } from "lucide-react";
import { useTheme } from "@/app/providers";
import { NoteIdContext } from "@/components/editor/noteIdContext";
import { multiColSchema, sanitizeBlocks, type AnyBlock } from "@/components/editor/noteSchema";

export function ProjectPageView({ noteId, title, blocks }: {
  noteId: string;
  title: string;
  blocks: AnyBlock[];
}) {
  const { resolvedTheme } = useTheme();
  const content = sanitizeBlocks(blocks);
  const editor = useCreateBlockNote({
    schema: multiColSchema,
    initialContent: content.length > 0 ? content : undefined,
  } as Parameters<typeof useCreateBlockNote>[0]);

  return (
    <div className="h-full min-w-0 overflow-y-auto">
      <div className="px-6 py-5">
        <h1 className="mb-1 text-[30px] font-bold leading-[38px] text-ink">{title}</h1>
        <p className="mb-4 flex items-center gap-1.5 text-xs text-ink-tertiary">
          <Lock size={12} /> Built from the project&apos;s records. It updates when the AI panel changes them.
        </p>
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
      </div>
    </div>
  );
}
