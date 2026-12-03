"use client";

// The note half of the compact workspace shell.
//
// Everything that used to live in SplitView, moved here unchanged in substance:
// the editor host, the synthesis-HTML → blocks handoff, anchor collection and
// registration, forward/reverse sync, the send-to-note bus, autosave + debounced
// reindex. What changed is that anchors are now source-indexed ("2:p:14"), so a
// single note's sections can point at several different sources.
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import type { BlockEditorHandle, ExtraSlashItem } from "@/components/editor/BlockEditor";
import {
  anchorLabel, sourceColor, wsApi,
  type NoteAnchor, type NoteSource, type SendAction,
} from "@/lib/workspace";
import { anchorRows, findLevelHeadings, readDraftAnchors, type DraftAnchor } from "./anchorHeadings";
import { markdownTableToBlock } from "@/lib/sourceInserts";
import { hasContent, textBlocks } from "./sendBlocks";
import { quotedPassages, type Passage } from "./viewers/passageMarks";
import { UNIT_RUN_EVENT, UNIT_RUN_STATE, UNIT_ADDED_EVENT, ADD_QUESTION_EVENT, unitsApi, setHasPlan, type UnitAdded, type ChapterSkeleton, type AddQuestionDetail, type UnitRunDetail, type UnitRunState, checkSummary, needsOf, progress, solveAll, unitPassages, isGuidePlan, type FillOutcome, type SolveProgress } from "@/lib/units";
import { askChat } from "@/lib/askChat";
import { sendAck } from "@/lib/chatAck";
import { placeSourceItems } from "@/lib/answerToHtml";
import type { SourceInsert } from "@/lib/sourceInserts";
import { compactBlockHtml } from "@/components/editor/editorAI";
import { useNoteUnits, type UnitHooks } from "./useNoteUnits";
import { createOrderedSave } from "@/lib/orderedSave";
import {
  noteOutline, registerNoteOps, NOTE_OP_EVENT,
  type NoteOpStateDetail, type OpResult, type OpState,
  pictureUrls,
} from "@/lib/noteOps";
import { NoteRunner } from "@/lib/noteRunner";
import { pictureProblem } from "@/lib/pictureProblem";
import { UnitMarks, UnitProgressLine, RuleMarks } from "./UnitMarks";

const BlockEditor = dynamic(
  () => import("@/components/editor/BlockEditor").then((m) => m.BlockEditor),
  { ssr: false, loading: () => <div className="h-40 animate-pulse bg-gray-50 dark:bg-gray-800 rounded-lg m-4" /> }
) as React.ForwardRefExoticComponent<
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  any & React.RefAttributes<BlockEditorHandle>
>;

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

export interface NoteData {
  id: string;
  title: string;
  content: AnyBlock[];
}

export interface NoteApplyApi {
  /** Apply a synthesis draft. `sourceIds` is the draft's source order — the
   *  1-based source index inside each data-anchor indexes into it. */
  /** `before`: a plan key (lib/units.ts) whose heading the draft goes in front of —
   *  a worksheet's added exercises go before its revision sheet. */
  apply: (html: string, sourceIds: string[], mode: "replace" | "append", before?: string) => void;
  /** True when the note holds content that did not come from the last applied
   *  draft — i.e. the user's own work is in there and must not be clobbered. */
  hasUserEdits: () => boolean;
  /** Put the note back as it was before the last applied draft. False — and
   *  nothing changed — when there is no snapshot or the user has typed since:
   *  restoring then would throw their edits away. */
  undoApply: () => boolean;
  /** What the editor holds right now (null before it is ready), so a note moved
   *  to another pane or window opens with it rather than with what it opened with. */
  document: () => AnyBlock[] | null;
  /** Put a solved part (an exercise, "overview", "revision") into its place
   *  (lib/units.ts). "edited": the user changed that part, so it was left alone. */
  fillUnit: (key: string, html: string, sourceIds?: string[]) => Promise<FillOutcome>;
}

type PendingAnchor = DraftAnchor;

interface NotePaneProps {
  note: NoteData;
  sources: NoteSource[];
  activeSourceId: string | null;
  /** Switch the viewer to a source (if needed) and seek it once it is ready.
   *  The shell owns the ordering — clearing the outgoing viewer's seek function
   *  and setting the active source have to happen together. */
  onJump: (sourceId: string, value: number) => void;
  /** NotePane publishes its send-to-note sink here so the viewer can push blocks. */
  actionSinkRef: React.MutableRefObject<((a: SendAction) => void) | null>;
  /** NotePane publishes its forward-sync handler here (source position → block). */
  positionSinkRef: React.MutableRefObject<((value: number) => void) | null>;
  applyRef: React.MutableRefObject<NoteApplyApi | null>;
  onApplied: () => void;
  onSavingChange?: (saving: boolean) => void;
  /** Slash-menu entries the workspace supplies — its skills. */
  extraSlashItems?: ExtraSlashItem[];
  /** The source passages the note quotes, on open and after each save (tinted in the PDF). */
  onPassages?: (passages: Passage[]) => void;
  /** Scroll the note along with the source's page or playhead. */
  follow?: boolean;
  /** Shown under the editor while the note is empty: the session's first steps. */
  starters?: (focusEditor: () => void) => React.ReactNode;
}

function getPlainText(blocks: AnyBlock[]): string {
  return blocks
    .map((b: AnyBlock) => {
      const inline = Array.isArray(b.content)
        ? b.content.map((c: AnyBlock) => (c?.type === "text" ? c.text ?? "" : "")).join("")
        : "";
      const child = b.children?.length ? getPlainText(b.children) : "";
      return [inline, child].filter(Boolean).join("\n");
    })
    .join("\n");
}

function normalize(s: string): string {
  return s.replace(/\s+/g, " ").trim();
}

export function NotePane({
  note, sources, activeSourceId, onJump, actionSinkRef,
  positionSinkRef, applyRef, onApplied, onSavingChange, extraSlashItems, onPassages,
  follow = true, starters,
}: NotePaneProps) {
  const [anchors, setAnchors] = useState<NoteAnchor[]>([]);
  const [ingestHtml, setIngestHtml] = useState<string | undefined>();
  const syncOn = follow;
  const [empty, setEmpty] = useState(() => !hasContent(note.content ?? []));
  const editorRef = useRef<BlockEditorHandle>(null);
  // Filled in below, once the anchor helpers exist: a guide chapter's page links.
  const unitHooks = useMemo<UnitHooks>(() => ({}), []);
  const units = useNoteUnits(note.id, editorRef, unitHooks);
  const unitsRef = useRef(units);
  unitsRef.current = units;
  // The source viewer offers "Add as a question" only beside a note with a plan.
  const planned = units.units.some((u) => u.parent_key === "") && !isGuidePlan(units.units);
  useEffect(() => {
    setHasPlan(note.id, planned);
    return () => setHasPlan(note.id, false);
  }, [note.id, planned]);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const getDocument = useCallback((): any[] => editorRef.current?.getDocument() ?? [], []);
  const [openUnit, setOpenUnit] = useState<string | null>(null);
  // Only the parts still in the note count: a part whose heading was deleted
  // (or replaced) has no mark and no place in "N of M checked".
  const [docTick, setDocTick] = useState(0);
  const liveUnits = useMemo(() => ({
    ...units,
    units: units.units.filter((u) => !!u.block_id && !!editorRef.current?.getBlock(u.block_id)),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [units, docTick]);
  const liveRef = useRef(liveUnits.units);
  liveRef.current = liveUnits.units;
  // The editor mounts after the units arrive: look again until it can answer.
  useEffect(() => {
    if (!units.units.length || liveUnits.units.length || docTick > 8) return;
    const t = setTimeout(() => setDocTick((n) => n + 1), 800);
    return () => clearTimeout(t);
  }, [units.units, liveUnits.units, docTick]);
  const [solving, setSolving] = useState<SolveProgress | undefined>();
  const [checkNote, setCheckNote] = useState<string | null>(null);
  // Every answer written, the revision sheet never arrived (or was lost): offer it.
  const sheetMissing = useMemo(() => {
    const rev = units.units.find((u) => u.key === "revision");
    const p = progress(liveUnits.units);
    return !!rev && rev.state !== "written" && p.total > 0 && p.written === p.total && !solving?.running;
  }, [units.units, liveUnits.units, solving]);
  const solvingRef = useRef(false);
  /** Everything left, each part as it lands → what could not be written, and what was
   *  left alone because it was edited. Throws when nothing could be. */
  const solveHere = useCallback(async (tell: (progress: string) => void = () => {}) => {
    if (solvingRef.current) throw new Error("It is already being written.");
    solvingRef.current = true;
    let last: SolveProgress = { running: true, total: 0, done: 0, errors: [], edited: [] };
    setSolving(last);
    // What each part must show, as its "Needs:" line says now: the student
    // may have added "K-map F2" or removed "circuit" before solving.
    const needs: Record<string, string[]> = {};
    for (const u of unitsRef.current.units) {
      const block = u.block_id ? editorRef.current?.getBlock(u.block_id) : undefined;
      if (!block) continue;
      const line = needsOf(block);
      if (line) needs[u.key] = line;
      else if (u.needs?.length) needs[u.key] = [];
    }
    try {
      await solveAll(note.id, (fn) => {
        last = fn(last);
        setSolving(last);
        tell(last.finishing ? "the revision sheet" : `${last.done} of ${last.total || "…"}`);
      }, needs);
      await unitsRef.current.refresh();
      // A run that wrote the last missing answers does not write the sheet itself.
      const rev = unitsRef.current.units.find((u) => u.key === "revision");
      const p = progress(unitsRef.current.units);
      if (rev && rev.state !== "written" && p.total > 0 && p.written === p.total) {
        tell("the revision sheet");
        await unitsRef.current.writeSheet().catch((e) => {
          last = { ...last, errors: [...last.errors, `Revision sheet: ${e instanceof Error ? e.message : "not written"}`] };
        });
      }
    } finally {
      solvingRef.current = false;
      setSolving({ ...last, running: false });
    }
    if (last.errors.length && !last.done) throw new Error(last.errors.join(" · "));
    return { written: last.done, ...(last.errors.length ? { not_written: last.errors } : {}),
             ...(last.edited.length ? { left_alone_edited_by_the_student: last.edited } : {}) };
  }, [note.id]);
  // The page's title heads the pane, as it heads the note page: without it the
  // pane opened on bare text (or nothing) and you couldn't tell which note it was.
  const [title, setTitle] = useState(note.title);
  const titleRef = useRef(note.title);
  titleRef.current = title;
  const titleTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveTitle = useCallback((val: string) => {
    if (titleTimer.current) clearTimeout(titleTimer.current);
    titleTimer.current = setTimeout(async () => {
      await fetch(`/api/notes/${note.id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: val }),
      });
      window.dispatchEvent(new Event("notes-changed"));
    }, 600);
  }, [note.id]);
  const pendingRef = useRef<{ anchors: (PendingAnchor | null)[]; sourceIds: string[] } | null>(null);
  const anchorsRef = useRef<NoteAnchor[]>([]);
  const lastSyncedBlock = useRef<string | null>(null);
  const reindexDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const currentTextRef = useRef<string>(getPlainText(note.content ?? []));
  const userEditedRef = useRef(false);   // a real user keystroke since the last applied draft
  const applyingRef = useRef(false);     // a programmatic apply is in flight
  const beforeApplyRef = useRef<AnyBlock[] | null>(null);  // the note before the last draft
  const appliedOnceRef = useRef(false);  // a draft has been applied in THIS session

  // ── anchors ───────────────────────────────────────────────────────────────
  useEffect(() => {
    let cancelled = false;
    wsApi.getAnchors(note.id)
      .then((a) => { if (!cancelled) { anchorsRef.current = a; setAnchors(a); } })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [note.id]);

  const sourceById = useMemo(
    () => new Map(sources.map((s) => [s.id, s])), [sources]);

  const registerAnchors = useCallback((blocks: AnyBlock[], mode: "replace" | "append") => {
    const pending = pendingRef.current;
    pendingRef.current = null;
    if (!pending || pending.anchors.length === 0) return;
    const headings = findLevelHeadings(blocks, 3);
    if (headings.length !== pending.anchors.length) {
      // The positional zip only holds while parsed level-3 headings line up 1:1
      // with the draft's <h3>s. Say so loudly rather than pinning anchors to the
      // wrong sections.
      console.warn(
        `[workspace] anchor/heading mismatch: ${pending.anchors.length} <h3> in the draft ` +
        `vs ${headings.length} level-3 heading blocks — anchoring the first ` +
        `${Math.min(headings.length, pending.anchors.length)} only`);
    }
    const rows = anchorRows(blocks, pending.anchors, pending.sourceIds);
    if (rows.length === 0) return;
    // Read through the ref, not state: two appends can land before React
    // re-renders, and PUT replaces every row, so a stale list would erase the
    // earlier one. Drop anchors whose block the user has since deleted.
    const live = new Set(editorRef.current?.blockIds() ?? []);
    const kept = mode === "append"
      ? anchorsRef.current.filter((a) => live.has(a.block_id))
      : [];
    const merged = [...kept, ...rows];
    anchorsRef.current = merged;
    setAnchors(merged);
    wsApi.putAnchors(note.id, merged).catch(() => {});
  }, [note.id]);

  // A guide chapter or section landing (Write all, Redo): its <h3> page links are
  // pinned like a whole guide's; Back to old puts the old ones back.
  unitHooks.landed = (blocks, html, sourceIds) => {
    const ids = sourceIds?.length ? sourceIds
      : [...sources].sort((a, b) => (a.order_index ?? 0) - (b.order_index ?? 0)).map((x) => x.id);
    pendingRef.current = { anchors: readDraftAnchors(html), sourceIds: ids };
    registerAnchors(blocks, "append");
  };
  unitHooks.anchorsOf = (ids) => anchorsRef.current.filter((a) => ids.includes(a.block_id));
  unitHooks.restoreAnchors = (saved) => {
    const rows = Array.isArray(saved) ? (saved as NoteAnchor[]) : [];
    const live = new Set(editorRef.current?.blockIds() ?? []);
    const merged = [...anchorsRef.current.filter((a) => live.has(a.block_id)
      && !rows.some((r) => r.block_id === a.block_id)), ...rows.filter((r) => live.has(r.block_id))];
    anchorsRef.current = merged;
    setAnchors(merged);
    wsApi.putAnchors(note.id, merged).catch(() => {});
  };

  // ── save ──────────────────────────────────────────────────────────────────
  const passagesRef = useRef(onPassages);
  passagesRef.current = onPassages;
  // The note's quotes and, for a solved worksheet, each question's own words.
  const emitPassages = useCallback((blocks: AnyBlock[]) => {
    passagesRef.current?.([...quotedPassages(blocks), ...unitPassages(liveRef.current)]);
  }, []);
  useEffect(() => { emitPassages(editorRef.current?.getDocument() ?? note.content); },
    [note.id, liveUnits.units, emitPassages]); // eslint-disable-line react-hooks/exhaustive-deps

  // Saves reach the server one at a time, newest last (lib/orderedSave.ts): two
  // whole-note saves in flight could land in the wrong order and lose the newer
  // one — live 2026-11-28, a solved worksheet's revision sheet.
  const saveInOrder = useMemo(() => {
    const save = createOrderedSave((it: { blocks: AnyBlock[]; text: string }) =>
      fetch(`/api/notes/${note.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: it.blocks, content_text: it.text }),
      }).then((r) => r.ok));
    return (blocks: AnyBlock[], text: string) => save({ blocks, text });
  }, [note.id]);

  const handleSave = useCallback(async (blocks: AnyBlock[], plainText: string) => {
    currentTextRef.current = plainText;
    setEmpty(!hasContent(blocks));
    setDocTick((t) => t + 1);
    emitPassages(blocks);
    onSavingChange?.(true);
    // Returns whether the note is durably stored — `persistApplied` below only
    // marks a synthesis draft applied once this has actually succeeded.
    const ok = await saveInOrder(blocks, plainText);
    onSavingChange?.(false);
    if (reindexDebounceRef.current) clearTimeout(reindexDebounceRef.current);
    reindexDebounceRef.current = setTimeout(() => {
      fetch("/api/internal/reindex-note", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note_id: note.id }),
      }).catch(() => {});
    }, 30_000);
    return ok;
  }, [note.id, onSavingChange, emitPassages, saveInOrder]);

  /** Save a freshly applied draft, and only then tell the caller it landed.
   *
   *  `onApplied` sets `applied_at` server-side, which is the permanent "this
   *  draft is done" flag — the client never applies a draft again once it is
   *  set. Firing it as soon as the blocks hit the EDITOR (which is what used to
   *  happen) meant the flag could be recorded while the content was still
   *  sitting in BlockNote's ~2s autosave debounce: navigate away inside that
   *  window and the note was never PATCHed, yet the draft was marked applied and
   *  became unreachable. Observed live — a re-synthesis was silently discarded
   *  and the note kept the previous draft. Saving explicitly here, and marking
   *  only on a confirmed write, closes that window. */
  const persistApplied = useCallback(async () => {
    // Always the editor's own document. The append path's callback resolves with
    // only the appended slice, and this PATCHes whatever it is handed — writing
    // that slice would replace the note with just the new tail.
    const blocks = editorRef.current?.getDocument() ?? [];
    // A draft never applies to nothing. An empty document here means the editor
    // was not ready, and saving it would wipe the note.
    if (blocks.length === 0) return;
    const ok = await handleSave(blocks, getPlainText(blocks));
    if (ok) onApplied();
  }, [handleSave, onApplied]);

  // ── synthesis apply API (used by useSynthesis) ─────────────────────────────
  const collect = useCallback((html: string, sourceIds: string[]) => {
    pendingRef.current = { anchors: readDraftAnchors(html), sourceIds };
    unitsRef.current.collect(html);
  }, []);

  // Close the apply window on a later tick: BlockNote's change events for the
  // apply can arrive after the apply callback returns.
  const finishApply = useCallback(() => {
    userEditedRef.current = false;
    appliedOnceRef.current = true;
    setTimeout(() => { applyingRef.current = false; }, 400);
  }, []);

  useEffect(() => {
    applyRef.current = {
      apply: (html, sourceIds, mode, before) => {
        // What the note held before this draft, for Undo.
        beforeApplyRef.current = structuredClone(editorRef.current?.getDocument() ?? []);
        collect(html, sourceIds);
        applyingRef.current = true;
        // In front of a part's heading (a worksheet's new exercises before its revision
        // sheet), when that heading is in the note; otherwise appended as usual.
        const anchorUnit = before ? unitsRef.current.units.find((u) => u.key === before) : undefined;
        let anchor = anchorUnit?.block_id ? editorRef.current?.getBlock(anchorUnit.block_id) : undefined;
        if (before === "revision" && !anchor) {
          const heads = (editorRef.current?.getDocument() ?? []).filter((b: AnyBlock) => b.type === "heading"
            && (Array.isArray(b.content) ? b.content.map((c: AnyBlock) => c.text ?? "").join("") : "").trim() === "Revision sheet");
          anchor = heads[heads.length - 1];
        }
        if (anchor && editorRef.current) {
          editorRef.current.insertHtmlBefore(anchor.id, html).then((blocks) => {
            registerAnchors(blocks, "append");
            unitsRef.current.bindApplied(blocks);
            userEditedRef.current = true;          // the solved parts above are the student's note
            finishApply();
            void persistApplied();
          }).catch(() => { applyingRef.current = false; });
        } else if (mode === "append") {
          editorRef.current?.insertHtmlAtEnd(html).then((blocks) => {
            registerAnchors(blocks, "append");
            unitsRef.current.bindApplied(blocks);
            finishApply();
            void persistApplied();
          }).catch(() => { applyingRef.current = false; });
        } else {
          setIngestHtml(html);   // BlockEditor's proven replace path
        }
      },
      undoApply: () => {
        const before = beforeApplyRef.current;
        if (!before || userEditedRef.current || !editorRef.current) return false;
        beforeApplyRef.current = null;
        applyingRef.current = true;           // not the user's typing
        editorRef.current.replaceDocument(before);
        setTimeout(() => { applyingRef.current = false; }, 400);
        // The draft's section anchors went with its blocks; left in place they
        // stayed as "Jump to" chips pointing at nothing.
        const live = new Set(editorRef.current.blockIds());
        const kept = anchorsRef.current.filter((a) => live.has(a.block_id));
        if (kept.length !== anchorsRef.current.length) {
          anchorsRef.current = kept;
          setAnchors(kept);
          wsApi.putAnchors(note.id, kept).catch(() => {});
        }
        const blocks = editorRef.current.getDocument();
        void handleSave(blocks, getPlainText(blocks));
        return true;
      },
      document: () => editorRef.current?.getDocument() ?? null,
      fillUnit: async (key, html, sourceIds) => {
        applyingRef.current = true;             // the AI's writing, not the user's typing
        try {
          const out = await unitsRef.current.fill(key, html, sourceIds);
          // A solved worksheet is work to keep: the next Insert must append
          // to it, never replace it, and Undo of the list must not wipe it.
          // (Live 2026-11-24: an Insert after Solve all replaced the whole note.)
          if (out === "filled") { userEditedRef.current = true; beforeApplyRef.current = null; }
          return out;
        } finally { setTimeout(() => { applyingRef.current = false; }, 400); }
      },
      hasUserEdits: () => {
        // Without a draft applied in this session we cannot prove where the
        // note's content came from, so treat any content as the user's —
        // judged by blocks, not text: captured frames and clips have no text.
        if (userEditedRef.current) return true;
        if (!appliedOnceRef.current) return hasContent(editorRef.current?.getDocument() ?? []);
        return false;
      },
    };
    return () => { applyRef.current = null; };
  }, [applyRef, collect, registerAnchors, persistApplied, finishApply, handleSave, note.id]);

  // ── a part added to the plan (Add as a question, or the chat's worksheet.add_question) ──
  // Its skeleton goes after the last part of its exercise (inside the exercise's
  // section), or before the revision sheet for a new exercise; then it is bound,
  // and Solve on its mark writes it.
  const insertUnit = useCallback(async (u: UnitAdded) => {
    const ed = editorRef.current;
    if (!ed) throw new Error("The note isn't open.");
    await unitsRef.current.refresh();
    const blockOf = (key: string) => {
      const b = unitsRef.current.units.find((x) => x.key === key)?.block_id;
      return b ? ed.getBlock(b) : undefined;
    };
    unitsRef.current.collect(u.html);
    let landed: AnyBlock[] = [];
    const after = u.after ? blockOf(u.after) : undefined;
    const before = u.before ? blockOf(u.before) : undefined;
    if (after) landed = await ed.insertHtmlAfter(after.id, u.html);
    else if (before) landed = await ed.insertHtmlBefore(before.id, u.html);
    else landed = await ed.insertHtmlAtEnd(u.html);
    unitsRef.current.bindApplied(landed);
    if (landed[0]?.id) ed.scrollToBlock(landed[0].id);
  }, []);
  /** A guide chapter's heading, put back where it belongs: after the whole section of the
   *  nearest chapter before it, or before the next one. */
  const insertChapter = useCallback(async (sk: ChapterSkeleton) => {
    const ed = editorRef.current;
    if (!ed) throw new Error("The note isn't open.");
    const blockOf = (key: string) => {
      const b = unitsRef.current.units.find((x) => x.key === key)?.block_id;
      return b ? ed.getBlock(b) : undefined;
    };
    unitsRef.current.collect(sk.html);
    const prev = sk.after.map(blockOf).find(Boolean);
    const next = sk.before.map(blockOf).find(Boolean);
    let landed: AnyBlock[] = [];
    if (prev) {
      const section = ed.sectionBlocks(prev.id);
      landed = await ed.insertHtmlAfter((section[section.length - 1] ?? prev).id, sk.html);
    } else if (next) landed = await ed.insertHtmlBefore(next.id, sk.html);
    else landed = await ed.insertHtmlAtEnd(sk.html);
    if (!landed.length) throw new Error("Its heading could not be put back in the note.");
    unitsRef.current.bindApplied(landed);
  }, []);
  useEffect(() => {
    const onAdded = (e: Event) => {
      const d = (e as CustomEvent<UnitAdded & { noteId: string }>).detail;
      if (!d || d.noteId !== note.id) return;
      insertUnit(d).then(() => setCheckNote(`Added ${d.title}.`))
        .catch((err) => setCheckNote(err instanceof Error ? err.message : "It could not be added."));
    };
    const onAsk = (e: Event) => {
      const d = (e as CustomEvent<AddQuestionDetail>).detail;
      if (!d || d.noteId !== note.id) return;
      setCheckNote("Adding it to the plan…");
      unitsApi.addQuestion(note.id, d.text, d.page)
        .then(async (u) => { await insertUnit(u); setCheckNote(`Added ${u.title}.`); askChat(`Solve ${u.title}.`, { draft: true }); })
        .catch((err) => setCheckNote(err instanceof Error ? err.message : "It could not be added."));
    };
    window.addEventListener(UNIT_ADDED_EVENT, onAdded);
    window.addEventListener(ADD_QUESTION_EVENT, onAsk);
    return () => {
      window.removeEventListener(UNIT_ADDED_EVENT, onAdded);
      window.removeEventListener(ADD_QUESTION_EVENT, onAsk);
    };
  }, [note.id, insertUnit]);

  // ── a part the chat handed to this note (guide.write, worksheet.solve…) ──
  // Written by the note's own writer (the guide's or the worksheet's, with its checks);
  // then the note says how it went, to the chat and, with the ticket, to the AI.
  const outlineNow = useCallback(() => noteOutline(editorRef.current?.getDocument() ?? []), []);
  /** A part whose heading left the note goes back in its place first (a job's skeleton
   *  may also still be landing: wait for it, briefly). */
  const partReady = useCallback(async (key: string) => {
    const inNote = () => {
      const u = unitsRef.current.units.find((x) => x.key === key);
      return !!u?.block_id && !!editorRef.current?.getBlock(u.block_id);
    };
    for (let i = 0; i < 8; i++) {
      if (inNote()) return;
      if (i % 2 === 0) await unitsRef.current.refresh().catch(() => {});
      await new Promise((r) => setTimeout(r, 400));
    }
    const sk = await unitsApi.skeleton(note.id, key);
    if ("guide" in sk && sk.guide) await insertChapter(sk);
    else await insertUnit(sk as UnitAdded);
    for (let i = 0; i < 20 && !inNote(); i++) await new Promise((r) => setTimeout(r, 300));
    if (!inNote()) throw new Error("Its heading could not be put back in the note.");
  }, [note.id, insertUnit, insertChapter]);

  //: Runs by their id (a message whose time is up asks for its run again), and the
  //: parts being written now: asked for twice, a part is written once.
  const runsRef = useRef<Map<string, Promise<Record<string, unknown> | undefined>>>(new Map());
  const partRuns = useRef<Map<string, Promise<void>>>(new Map());

  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<UnitRunDetail>).detail;
      if (!d || d.noteId !== note.id) return;
      const say = (state: UnitRunState["state"], more: Partial<UnitRunState> = {}) =>
        window.dispatchEvent(new CustomEvent<UnitRunState>(UNIT_RUN_STATE, { detail: { id: d.id, state, ...more } }));
      const api = () => unitsRef.current;
      const write = (key: string, what: string): Promise<void> => {
        const going = partRuns.current.get(key);
        if (going) return going;
        const p = (async () => {
          await partReady(key);
          applyingRef.current = true;               // the AI's writing, not the student's typing
          try { await api().redo(key, what); await api().settle(key); }
          finally { setTimeout(() => { applyingRef.current = false; }, 400); }
          userEditedRef.current = true;             // a later Insert appends, never replaces this
        })().finally(() => partRuns.current.delete(key));
        partRuns.current.set(key, p);
        return p;
      };
      const run = async (): Promise<Record<string, unknown> | undefined> => {
        if (!editorRef.current) throw new Error("The note isn't open.");
        if (!api().units.length) await api().refresh();
        if (d.action === "restore") {
          await api().backToOld(d.key);
          return undefined;
        }
        if (d.action === "check") {
          const results = await api().check(d.key === "*" ? "" : d.key);
          say("writing", { said: checkSummary(results) });
          return { summary: checkSummary(results), results: results.slice(0, 30).map((r) => ({
            part: api().units.find((u) => u.key === r.key)?.title ?? r.key, verdict: r.verdict,
            ...(r.verdict === "differ" ? { second_solve: r.blind, in_the_note: r.note, why: r.why } : {}) })) };
        }
        if (d.action === "sheet") { await api().writeSheet(); return undefined; }
        if (d.action === "all" && isGuidePlan(api().units)) {
          // One chapter after the other: each builds on the ones before it, and one
          // that fails does not stop the rest from being reported.
          const left = api().units.filter((u) => u.kind === "chapter" && u.parent_key === "" && u.state === "planned")
            .sort((a, b) => a.position - b.position);
          const failed: string[] = [];
          for (const [i, u] of left.entries()) {
            say("writing", { progress: `${i + 1} of ${left.length}: ${u.title}` });
            try { await write(u.key, d.note); }
            catch (err) { failed.push(`${u.title}: ${err instanceof Error ? err.message : "not written"}`); }
            if (failed.length > 1) break;             // the writer is down: don't ask it ten times
          }
          if (failed.length && failed.length >= Math.min(left.length, 2)) throw new Error(failed.join(" · "));
          return { written: left.length - failed.length, ...(failed.length ? { not_written: failed } : {}) };
        }
        if (d.action === "all") return await solveHere((progress) => say("writing", { progress }));
        await write(d.key, d.note);
        return undefined;
      };
      say("writing");
      const going = d.resume ? runsRef.current.get(d.resume)
        ?? Promise.reject(new Error("The page was reloaded while it was being written: look at the note before asking again."))
        : run();
      runsRef.current.set(d.id, going);
      going.then((data) => {
        say("done", data?.summary ? { said: String(data.summary) } : data?.not_written
          ? { said: `not written: ${(data.not_written as string[]).join(" · ")}` } : {});
        void sendAck(note.id, d.ack, { ok: true, outline: outlineNow(), data });
      }).catch((err) => {
        const error = err instanceof Error ? err.message : "It could not be written.";
        say("failed", { error });
        void sendAck(note.id, d.ack, { ok: false, error, outline: outlineNow() });
      });
    };
    window.addEventListener(UNIT_RUN_EVENT, on);
    return () => window.removeEventListener(UNIT_RUN_EVENT, on);
  }, [note.id, partReady, solveHere, outlineNow]);

  // ── the chat's changes to this note (lib/noteRunner.ts) ──
  // Applied here, in the open editor; the chat is told what happened (lib/chatAck.ts).
  // New blocks are tinted until the student goes on; each change can be undone.
  const runnerRef = useRef<NoteRunner | null>(null);
  const keptOps = useRef<Set<string>>(new Set());
  const sourceItems = useRef<Map<string, SourceInsert>>(new Map());
  const [pendingIds, setPendingIds] = useState<string[]>([]);
  useEffect(() => {
    const announce = (opId: string, state: OpState, error?: string) =>
      window.dispatchEvent(new CustomEvent<NoteOpStateDetail>(NOTE_OP_EVENT,
        { detail: { opId, noteId: note.id, state, error } }));
    const tinted = () => setPendingIds(runnerRef.current?.landed((id) => keptOps.current.has(id)) ?? []);
    const runner = (): NoteRunner => {
      if (!editorRef.current) throw new Error("The note isn't open.");
      if (runnerRef.current) return runnerRef.current;
      const made = editorRef.current.runner();
      const now = () => editorRef.current?.runner() ?? made;
      runnerRef.current = new NoteRunner({
        get document() { return now().document; },
        schema: made.schema,
        transact: (fn) => now().transact(fn),
        getBlock: (id) => now().getBlock(id),
        insertBlocks: (blocks, id, where) => now().insertBlocks(blocks, id, where),
        removeBlocks: (blockIds) => now().removeBlocks(blockIds),
        replaceBlocks: (remove, insert) => now().replaceBlocks(remove, insert),
        updateBlock: (id, update) => now().updateBlock(id, update),
        html: async (blocks) => compactBlockHtml(await now().html(blocks)),
        parse: (html, op) => {
          for (const r of (op.inserts ?? []) as SourceInsert[]) sourceItems.current.set(r.token, r);
          return now().parse(html.includes("[[src:") ? placeSourceItems(html, [...sourceItems.current.values()], note.id) : html, op);
        },
        title: () => titleRef.current,
        setTitle: (val) => { setTitle(val); titleRef.current = val; saveTitle(val); },
      });
      return runnerRef.current;
    };
    return registerNoteOps(note.id, {
      outline: outlineNow,
      context: () => {
        const r = runnerRef.current;
        return {
          title: titleRef.current,
          selection: editorRef.current?.selection() ?? undefined,
          changes: (r?.changes ?? []).slice(-12).map((c) => ({ id: c.op.id, what: c.op.summary.slice(0, 160), undone: c.undone })),
        };
      },
      look: async () => {
        await Promise.all(pictureUrls(editorRef.current?.getDocument() ?? []).slice(0, 80).map(pictureProblem));
      },
      apply: async (op) => {
        applyingRef.current = true;                 // the AI's writing, not the student's typing
        const quiet = op.action === "read" || op.action === "undo";
        let r: OpResult;
        try {
          r = await runner().apply(op);
          if (r.ok && op.action !== "read") {
            userEditedRef.current = true;           // a later Insert appends, never replaces this
            for (const id of r.ids ?? []) announce(id, runner().change(id)?.undone ? "undone" : "applied");
            tinted();
            if (r.landed?.[0]) editorRef.current?.scrollToBlock(r.landed[0]);
          }
        } catch (e) { r = { ok: false, error: e instanceof Error ? e.message : "It could not be applied." }; }
        finally { setTimeout(() => { applyingRef.current = false; }, 400); }
        if (!quiet) announce(op.id, r.ok ? "applied" : "failed", r.error);
        void sendAck(note.id, op.ack, { ...r, ...(op.action === "read" ? {} : { outline: outlineNow() }) });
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
        applyingRef.current = true;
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
          } finally { setTimeout(() => { applyingRef.current = false; }, 400); }
        })();
      },
    });
  }, [note.id, outlineNow, saveTitle]);

  const handleBlocksApplied = useCallback((blocks: AnyBlock[]) => {
    registerAnchors(blocks, "replace");
    unitsRef.current.bindApplied(blocks);
    finishApply();
    void persistApplied();
  }, [registerAnchors, persistApplied, finishApply]);

  const markDirty = useCallback(() => {
    // BlockNote fires onChange for our own replaceBlocks/insertBlocks too, and
    // may do so after the apply callback has run — so an apply window, not a
    // post-hoc reset, is what keeps a programmatic change from looking like typing.
    if (!applyingRef.current) userEditedRef.current = true;
  }, []);

  // ── forward sync: active source position → highlight the matching block ───
  const activeAnchors = useMemo(
    () => anchors.filter((a) => a.resource_id === activeSourceId)
      .sort((a, b) => a.anchor_start - b.anchor_start),
    [anchors, activeSourceId]);

  const handlePosition = useCallback((value: number) => {
    if (!syncOn || activeAnchors.length === 0) return;
    let match: NoteAnchor | null = null;
    for (const a of activeAnchors) {
      if (a.anchor_start <= value + 0.01) match = a;
      else break;
    }
    if (match && match.block_id !== lastSyncedBlock.current) {
      lastSyncedBlock.current = match.block_id;
      editorRef.current?.scrollToBlock(match.block_id);
    }
  }, [syncOn, activeAnchors]);

  useEffect(() => {
    positionSinkRef.current = handlePosition;
    return () => { positionSinkRef.current = null; };
  }, [positionSinkRef, handlePosition]);

  // ── reverse sync: section chip → switch source, seek, scroll the note ─────
  const jumpToAnchor = useCallback((a: NoteAnchor) => {
    onJump(a.resource_id, a.anchor_start);
    editorRef.current?.scrollToBlock(a.block_id);
    lastSyncedBlock.current = a.block_id;
  }, [onJump]);

  // ── send-to-note bus ──────────────────────────────────────────────────────
  const handleAction = useCallback((action: SendAction) => {
    const ed = editorRef.current;
    if (!ed) return;
    const blocks: AnyBlock[] = [];
    if (action.type === "text") {
      blocks.push(...textBlocks(action.text, action.page,
        { noteId: note.id, resourceId: activeSourceId ?? "" }));
    } else if (action.type === "image") {
      blocks.push({ type: "image", props: { url: action.url, caption: action.caption ?? "" } });
    } else if (action.type === "table") {
      const t = markdownTableToBlock(action.markdown);
      if (t) blocks.push(t);
      else if (action.markdown.trim()) blocks.push({ type: "paragraph", content: action.markdown });
    } else if (action.type === "latex") {
      blocks.push({ type: "math", props: { latex: action.latex } });
    } else if (action.type === "checkpoint") {
      blocks.push({
        type: "checkpoint",
        props: {
          noteId: note.id,
          resourceId: activeSourceId ?? "",
          anchorType: action.anchorType,
          value: String(action.value),
          label: action.label ?? "",
        },
      });
    } else if (action.type === "clip") {
      blocks.push({ type: "video", props: { url: action.url, caption: action.label ?? "" } });
    } else if (action.type === "audio") {
      blocks.push({ type: "audio", props: { url: action.url, caption: action.label ?? "" } });
    }
    // Lands under the block the user last had their cursor in, not at the end
    // of the note — sending a table from page 12 while reading section 3 should
    // put it in section 3. Falls back to appending when the editor has never
    // been focused.
    if (blocks.length) ed.insertBlocksAtCursor(blocks);
  }, [note.id, activeSourceId]);

  useEffect(() => {
    actionSinkRef.current = handleAction;
    return () => { actionSinkRef.current = null; };
  }, [actionSinkRef, handleAction]);

  // ── render ────────────────────────────────────────────────────────────────
  // Each anchored heading gets its source's colour as a dot in the margin;
  // clicking it opens that place in the source. (Was a "Jump to §2 §2 §4" chip
  // bar, which named nothing.)
  const dotAnchors = useMemo(() => {
    const live = new Set(sources.map((s) => s.id));
    return anchors.filter((a) => live.has(a.resource_id));
  }, [anchors, sources]);
  const contentRef = useRef<HTMLDivElement>(null);
  const [dots, setDots] = useState<{ a: NoteAnchor; top: number }[]>([]);
  useEffect(() => {
    const box = contentRef.current;
    if (!box) return;
    const place = () => {
      const base = box.getBoundingClientRect().top;
      const next: { a: NoteAnchor; top: number }[] = [];
      for (const a of dotAnchors) {
        const el = box.querySelector(`[data-id="${CSS.escape(a.block_id)}"] .bn-inline-content`);
        if (el) next.push({ a, top: el.getBoundingClientRect().top - base });
      }
      setDots((prev) => (JSON.stringify(prev.map((d) => [d.a.block_id, d.top]))
        === JSON.stringify(next.map((d) => [d.a.block_id, d.top])) ? prev : next));
    };
    place();
    const ro = new ResizeObserver(place);
    ro.observe(box);
    return () => ro.disconnect();
  }, [dotAnchors]);

  const focusEditor = useCallback(() => {
    contentRef.current?.querySelector<HTMLElement>(".bn-editor")?.focus();
  }, []);

  return (
    <div className="h-full min-w-0 flex flex-col">
      <div className="flex-1 min-h-0 overflow-y-auto">
        <div ref={contentRef} className="relative px-6 py-5">
          {dots.map(({ a, top }) => {
            const src = sourceById.get(a.resource_id);
            const where = `${src?.title ?? "source"} · ${anchorLabel(a.anchor_type, a.anchor_start)}`;
            return (
              <button
                key={a.block_id}
                type="button"
                onClick={() => jumpToAnchor(a)}
                aria-label={`Open ${where}`}
                title={`From ${where}`}
                className="absolute left-1 flex size-4 items-center justify-center rounded-full hover:bg-surface-hover"
                style={{ top: top + 4 }}
              >
                <span className="size-2 rounded-full" style={{ backgroundColor: sourceColor(src?.order_index ?? 0) }} />
              </button>
            );
          })}
          {pendingIds.length > 0 && (
            // The chat's proposed changes, tinted until kept or undone (not saved in the note).
            <style>{pendingIds.map((id) => `[data-id="${CSS.escape(id)}"] > .bn-block-content`).join(",")
              + "{background:color-mix(in srgb, var(--accent-500, #3b82f6) 9%, transparent);"
              + "box-shadow:inset 3px 0 0 var(--accent-500, #3b82f6);border-radius:4px}"}</style>
          )}
          <UnitMarks api={liveUnits} contentRef={contentRef} openKey={openUnit} setOpenKey={setOpenUnit}
            sourceTitle={(id) => sourceById.get(id)?.title ?? "source"}
            onOpenSource={(id, page) => onJump(id, page)} />
          <RuleMarks api={units} contentRef={contentRef} getDocument={getDocument} />
          <label htmlFor={`pane-title-${note.id}`} className="sr-only">Note title</label>
          <input
            id={`pane-title-${note.id}`}
            className="mb-3 w-full border-none bg-transparent px-0 text-[30px] font-bold leading-[38px] text-ink outline-none placeholder:text-ink-placeholder"
            value={title}
            placeholder="Untitled"
            onChange={(e) => { setTitle(e.target.value); saveTitle(e.target.value); }}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); focusEditor(); } }}
          />
          <UnitProgressLine units={liveUnits.units} guide={isGuidePlan(units.units)} solving={solving}
            busy={units.busy} note={checkNote} sheetMissing={sheetMissing} onGo={(u) => {
            if (u.block_id) editorRef.current?.scrollToBlock(u.block_id);
            setOpenUnit(u.key);
          }} />
          <BlockEditor
            ref={editorRef}
            noteId={note.id}
            initialContent={
              Array.isArray(note.content) && note.content.length > 0
                ? note.content : undefined
            }
            onSave={handleSave}
            ingestHtml={ingestHtml}
            onBlocksApplied={handleBlocksApplied}
            onDirty={markDirty}
            extraSlashItems={extraSlashItems}
          />
          {empty && starters?.(focusEditor)}
        </div>
      </div>
    </div>
  );
}
