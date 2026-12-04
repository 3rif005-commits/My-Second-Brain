"use client";

// The chat's changes to an open note (lib/noteRunner.ts), for ANY page that shows a
// note in the editor: the workspace pane, the plain note page, and whatever comes next.
// The page registers its editor with the chat (lib/noteOps); the chat's note.* tools
// then edit it, every change acknowledged (lib/chatAck.ts), tinted until the student
// goes on, and undoable. Nothing here knows about skills: any skill's result arrives
// as the same operations.

import React, { useEffect, useRef, useState } from "react";
import type { BlockEditorHandle } from "./BlockEditor";
import { sendAck } from "@/lib/chatAck";
import { placeSourceItems } from "@/lib/answerToHtml";
import type { SourceInsert } from "@/lib/sourceInserts";
import {
  noteOutline, registerNoteOps, NOTE_OP_EVENT, pictureUrls,
  type NoteOpStateDetail, type OpResult, type OpState,
} from "@/lib/noteOps";
import { NoteRunner } from "@/lib/noteRunner";
import { pictureProblem } from "@/lib/pictureProblem";

export interface ChatEditsHost {
  noteId: string;
  editorRef: React.RefObject<BlockEditorHandle | null>;
  /** The note's title now, and how the page changes (and saves) it. */
  title: () => string;
  setTitle: (val: string) => void;
  /** True while the AI writes: the page's change handler must not take it for typing. */
  applyingRef: React.MutableRefObject<boolean>;
  /** Called after each change the AI made (the page may mark the note as edited). */
  onChanged?: () => void;
  /** New blocks from a page written from sources, with the html they came from: the page may link
   *  their sections to the sources (the workspace does; a page without sources need not). */
  onSourced?: (blocks: AnyBlock[], html: string, sourceIds: string[]) => void;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

const outlineOf = (ed: BlockEditorHandle | null) => noteOutline(ed?.getDocument() ?? []);

/** Registers the open editor with the chat. Returns the tint for the blocks just changed. */
export function useChatEdits(host: ChatEditsHost): React.ReactNode {
  const hostRef = useRef(host);
  hostRef.current = host;
  const { noteId } = host;
  const runnerRef = useRef<NoteRunner | null>(null);
  const keptOps = useRef<Set<string>>(new Set());
  const sourceItems = useRef<Map<string, SourceInsert>>(new Map());
  const [pendingIds, setPendingIds] = useState<string[]>([]);

  useEffect(() => {
    const h = () => hostRef.current;
    const editor = () => h().editorRef.current;
    const outlineNow = () => outlineOf(editor());
    const busy = (on: boolean) => {
      if (on) h().applyingRef.current = true;
      else setTimeout(() => { h().applyingRef.current = false; }, 400);
    };
    const announce = (opId: string, state: OpState, error?: string) =>
      window.dispatchEvent(new CustomEvent<NoteOpStateDetail>(NOTE_OP_EVENT,
        { detail: { opId, noteId, state, error } }));
    const tinted = () => setPendingIds(runnerRef.current?.landed((id) => keptOps.current.has(id)) ?? []);
    const runner = (): NoteRunner => {
      if (!editor()) throw new Error("The note isn't open.");
      if (runnerRef.current) return runnerRef.current;
      const made = editor()!.runner();
      const now = () => editor()?.runner() ?? made;
      runnerRef.current = new NoteRunner({
        get document() { return now().document; },
        schema: made.schema,
        transact: (fn) => now().transact(fn),
        getBlock: (id) => now().getBlock(id),
        insertBlocks: (blocks, id, where) => now().insertBlocks(blocks, id, where),
        removeBlocks: (blockIds) => now().removeBlocks(blockIds),
        replaceBlocks: (remove, insert) => now().replaceBlocks(remove, insert),
        updateBlock: (id, update) => now().updateBlock(id, update),
        html: (blocks) => now().html(blocks),
        parse: (html, op) => {
          for (const r of (op.inserts ?? []) as SourceInsert[]) sourceItems.current.set(r.token, r);
          return now().parse(html.includes("[[src:") ? placeSourceItems(html, [...sourceItems.current.values()], noteId) : html, op);
        },
        title: () => h().title(),
        setTitle: (val) => h().setTitle(val),
      });
      return runnerRef.current;
    };
    return registerNoteOps(noteId, {
      outline: outlineNow,
      ready: () => !!editor(),
      context: () => {
        const r = runnerRef.current;
        return {
          title: h().title(),
          selection: editor()?.selection() ?? undefined,
          changes: (r?.changes ?? []).slice(-12).map((c) => ({ id: c.key, what: c.op.summary.slice(0, 160), undone: c.undone })),
        };
      },
      look: async () => {
        await Promise.all(pictureUrls(editor()?.getDocument() ?? []).slice(0, 80).map(pictureProblem));
      },
      apply: async (op) => {
        busy(true);
        const quiet = op.action === "read" || op.action === "undo";
        let r: OpResult;
        try {
          r = await runner().apply(op);
          if (r.ok && op.action !== "read") {
            h().onChanged?.();
            if (op.html && op.source_ids?.length && op.html.includes("data-anchor") && r.landed?.length) {
              const ed = editor();
              const blocks = r.landed.map((id) => ed?.getDocument().find((b: AnyBlock) => b.id === id)).filter(Boolean);
              h().onSourced?.(blocks, op.html, op.source_ids);
            }
            for (const id of r.ids ?? []) announce(id, runner().change(id)?.undone ? "undone" : "applied");
            tinted();
            if (r.landed?.[0]) editor()?.scrollToBlock(r.landed[0]);
          }
        } catch (e) { r = { ok: false, error: e instanceof Error ? e.message : "It could not be applied." }; }
        finally { busy(false); }
        // Nothing to change: no line for it in the chat.
        if (!quiet) announce(op.id, r.ok && !r.data?.unchanged ? "applied" : "failed", r.error);
        void sendAck(noteId, op.ack, { ...r, ...(op.action === "read" ? {} : { outline: outlineNow() }) });
        return r;
      },
      keep: (opId) => {
        keptOps.current.add(opId);
        tinted();
        announce(opId, "kept");
      },
      keepAll: () => {
        for (const c of runnerRef.current?.changes ?? []) keptOps.current.add(c.op.id);
        tinted();
      },
      undo: (opId) => {
        busy(true);
        void (async () => {
          try {
            const c = runner().change(opId);
            if (!c || c.undone) throw new Error("Nothing to undo here any more: use Ctrl+Z in the note.");
            await runner().swap(c);
            keptOps.current.delete(opId);
            tinted();
            announce(opId, "undone");
          } catch (e) {
            announce(opId, "failed", e instanceof Error ? e.message : "It could not be undone.");
          } finally { busy(false); }
        })();
      },
    });
  }, [noteId]);

  if (!pendingIds.length) return null;
  // The chat's changes, tinted until kept or undone (not saved in the note).
  return (
    <style>{pendingIds.map((id) => `[data-id="${CSS.escape(id)}"] > .bn-block-content`).join(",")
      + "{background:color-mix(in srgb, var(--accent-500, #3b82f6) 9%, transparent);"
      + "box-shadow:inset 3px 0 0 var(--accent-500, #3b82f6);border-radius:4px}"}</style>
  );
}
