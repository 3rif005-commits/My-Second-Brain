"use client";

// The marks beside each part of an AI-solved worksheet, and the progress line
// above it (docs/INTERACTIVE_NOTES_DESIGN.md, Check and Fix).
//
// A mark sits at the right end of a unit's heading — not saved in the note —
// and says where that part stands: ○ not written · ● written, not checked ·
// ✓ checked by you · ! something to look at · ↻ a new version waiting for
// you. An exercise's mark is the worst of its answers, so a closed toggle still
// shows what is inside. Click it for: the question in the sheet, what the checks
// found, Mark checked — and steps that are messages in the chat (lib/askChat.ts).
import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronRight, ExternalLink, Loader2, MessageSquare, RefreshCw, ShieldCheck, Undo2 } from "lucide-react";
import {
  GUIDE, answersUnder, checkSummary, chapterNo, guideMissing, guideStep, childrenOf, markOf, progress, ruleBoxes,
  type CheckResult, type MarkKind, type SolveProgress, type Unit,
} from "@/lib/units";
import { askChat, type ChatStep } from "@/lib/askChat";
import katex from "katex";
import type { NoteUnits } from "./useNoteUnits";

/** Text with $…$ formulas, drawn (the checks quote answers in LaTeX). */
function MathText({ text }: { text: string }) {
  const parts = text.split(/(\$[^$]+\$)/g);
  return (
    <>
      {parts.map((part, i) => {
        if (!(part.length > 2 && part.startsWith("$") && part.endsWith("$"))) return <span key={i}>{part}</span>;
        const html = katex.renderToString(part.slice(1, -1), { throwOnError: false, output: "html" });
        return <span key={i} dangerouslySetInnerHTML={{ __html: html }} />;
      })}
    </>
  );
}

const AI_CHECK = "AI check:";

const GLYPH: Record<MarkKind, { text: string; cls: string; label: string }> = {
  planned: { text: "○", cls: "text-gray-400", label: "Not written yet" },
  written: { text: "●", cls: "text-blue-500", label: "Written — not checked yet" },
  checked: { text: "✓", cls: "text-emerald-600", label: "Checked by you" },
  flagged: { text: "!", cls: "text-amber-600 font-bold", label: "Something to look at" },
  pending: { text: "↻", cls: "text-accent-600", label: "New version" },
};

const btn = "inline-flex items-center gap-1 h-7 px-2.5 rounded-md text-[12px] hover:bg-surface-hover disabled:opacity-50";

/** Where the note's plan stands, in words. Nothing is run from here: every step is a
 *  message in the chat, so the AI knows it happened and how it went (2026-12-02: buttons
 *  here failed in silence, and the chat thought the chapter was written). */
export function UnitProgressLine({ units, guide = false, busy, solving, note, sheetMissing, onGo }: {
  units: Unit[];
  /** A study guide's plan (chapters, then sections). */
  guide?: boolean;
  busy: Set<string>;
  solving?: SolveProgress;
  /** What the last step said, or why it failed. */
  note?: string | null;
  /** Every answer is written but the revision sheet is not in the note. */
  sheetMissing?: boolean;
  onGo: (u: Unit) => void;
}) {
  const p = progress(units);
  const st = guideStep(units, busy);
  if (guide ? !st.chapters.length : !p.total) return null;
  let text: string;
  let spin = false;
  if (guide && st.writing) {
    spin = true;
    text = `Writing chapter ${chapterNo(st, st.writing)} of ${st.chapters.length}…`;
  } else if (solving?.running) {
    spin = true;
    text = solving.finishing ? "Writing the revision sheet…" : `Solving… ${solving.done} of ${solving.total || "…"} exercises`;
  } else if (!guide && busy.size) {
    spin = true;
    text = "Writing…";
  } else if (guide) {
    text = st.written < st.chapters.length
      ? `${st.written} of ${st.chapters.length} chapters written` : `All ${st.chapters.length} chapters written`;
  } else {
    text = [p.written < p.total ? `${p.written} of ${p.total} written` : `All ${p.total} answers written`,
      p.checked ? `${p.checked} checked` : null].filter(Boolean).join(" · ");
  }
  const problems = solving && !solving.running
    ? [...solving.edited.map((e) => `${e}: kept your edits`), ...solving.errors] : [];
  const next: { label: string; text: string; step: ChatStep } | null = spin ? null
    : guide ? (st.next ? { label: `Write chapter ${chapterNo(st, st.next)}`, text: `Write chapter ${chapterNo(st, st.next)}.`,
      step: { tool: "guide.write", args: { part: st.next.key } } } : null)
    : p.written < p.total ? { label: "Solve what is left", text: "Solve all the exercises that are left.",
      step: { tool: "worksheet.solve", args: { part: "all" } } }
    : sheetMissing ? { label: "Write the revision sheet", text: "Write the revision sheet.",
      step: { tool: "worksheet.solve", args: { part: "revision sheet" } } }
    : null;
  return (
    <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-ink-secondary" data-testid="unit-progress">
      <span>{spin && <Loader2 size={12} className="mr-1 inline animate-spin" />}{text}</span>
      {next && (
        <button type="button" className="inline-flex items-center gap-1 text-accent-600 hover:underline"
          title="Asks the AI in the chat" onClick={() => askChat(next.text, { step: next.step })}>
          <MessageSquare size={11} /> {next.label}
        </button>
      )}
      {p.toLook > 0 && p.next && (
        <button type="button" className="inline-flex items-center gap-0.5 text-amber-700 hover:underline dark:text-amber-300"
          onClick={() => onGo(p.next!)}>
          {p.toLook} to look at <ChevronRight size={12} />
        </button>
      )}
      {note && <span>{note}</span>}
      {problems.map((e) => <span key={e} className="w-full text-amber-700 dark:text-amber-300">{e}</span>)}
    </div>
  );
}

export function UnitMarks({ api, contentRef, sourceTitle, onOpenSource, openKey, setOpenKey }: {
  api: NoteUnits;
  contentRef: React.RefObject<HTMLDivElement | null>;
  sourceTitle: (resourceId: string) => string;
  onOpenSource: (resourceId: string, page: number) => void;
  /** The unit whose menu is open (the progress line's Next opens one too). */
  openKey: string | null;
  setOpenKey: (k: string | null) => void;
}) {
  const { units } = api;
  const shown = useMemo(() => units.filter((u) => u.block_id && u.key !== "" && u.key !== "revision"), [units]);
  const [places, setPlaces] = useState<{ u: Unit; top: number }[]>([]);

  useEffect(() => {
    const box = contentRef.current;
    if (!box) return;
    const place = () => {
      const base = box.getBoundingClientRect().top;
      const next: { u: Unit; top: number }[] = [];
      for (const u of shown) {
        const el = box.querySelector(`[data-id="${CSS.escape(u.block_id!)}"] .bn-inline-content`);
        const r = el?.getBoundingClientRect();
        // Inside a closed toggle a heading has no box: no mark until it opens.
        if (r && r.height > 0) next.push({ u, top: r.top - base });
      }
      setPlaces((prev) => (JSON.stringify(prev.map((d) => [d.u.key, d.top, d.u.state, d.u.pending]))
        === JSON.stringify(next.map((d) => [d.u.key, d.top, d.u.state, d.u.pending])) ? prev : next));
    };
    place();
    const ro = new ResizeObserver(place);
    ro.observe(box);
    const mo = new MutationObserver(place);
    mo.observe(box, { attributes: true, subtree: true, attributeFilter: ["data-show-children", "class"] });
    return () => { ro.disconnect(); mo.disconnect(); };
  }, [shown, contentRef]);

  return (
    <>
      {places.map(({ u, top }) => {
        const m = markOf(u, units);
        const g = GLYPH[m.kind];
        const busy = api.busy.has(u.key);
        return (
          <div key={u.key} className="absolute right-0" style={{ top: top + 2 }}>
            <button type="button" data-unit-mark onClick={() => setOpenKey(openKey === u.key ? null : u.key)}
              aria-label={`${u.title}: ${g.label}`} title={m.problems.length ? m.problems.join("\n") : g.label}
              className={`flex size-5 items-center justify-center rounded-full text-[12px] hover:bg-surface-hover ${g.cls}`}>
              {busy ? <Loader2 size={12} className="animate-spin" /> : g.text}
            </button>
            {openKey === u.key && (
              <UnitMenu u={u} api={api} problems={m.problems} isLeaf={childrenOf(units, u.key).length === 0}
                sourceTitle={sourceTitle} onOpenSource={onOpenSource} onClose={() => setOpenKey(null)} />
            )}
          </div>
        );
      })}
    </>
  );
}

function UnitMenu({ u, api, problems, isLeaf, sourceTitle, onOpenSource, onClose }: {
  u: Unit; api: NoteUnits; problems: string[]; isLeaf: boolean;
  sourceTitle: (resourceId: string) => string;
  onOpenSource: (resourceId: string, page: number) => void;
  onClose: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  // Close on Escape anywhere and on a click outside (the mark itself toggles).
  // Then bring the menu into view: opened by Next, it can sit off-screen
  // while the toggles above it are still opening (live 2026-11-24).
  useEffect(() => {
    const down = (e: MouseEvent) => {
      const t = e.target as HTMLElement;
      if (box.current?.contains(t) || t.closest?.("[data-unit-mark]")) return;
      closeRef.current();
    };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") closeRef.current(); };
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key);
    const t = setTimeout(() => box.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }), 700);
    return () => {
      document.removeEventListener("mousedown", down);
      document.removeEventListener("keydown", key);
      clearTimeout(t);
    };
  }, []);
  const busy = api.busy.has(u.key);
  const checking = api.checking.has(u.key) || api.checking.has("");
  const answers = answersUnder(api.units, u.key);
  const verdicts = answers.map((a) => ({ a, r: api.checks.get(a.key) })).filter((x) => x.r) as
    { a: Unit; r: CheckResult }[];
  // A difference the check just found is listed with its verdict below, not twice.
  const shownProblems = verdicts.length ? problems.filter((p) => !p.startsWith(AI_CHECK)) : problems;
  // A guide's chapter or section: written, not solved; checked by code only (Phase 3).
  const guide = u.skill === GUIDE;
  const missing = guideMissing(u);

  const name = guide && u.kind === "chapter"
    ? `chapter ${chapterNo(guideStep(api.units), u)}` : u.title;
  const ask = (text: string, opts: Parameters<typeof askChat>[1]) => { askChat(text, opts); onClose(); };

  return (
    <div ref={box} className="absolute right-6 top-0 z-30 w-72 rounded-lg border border-border bg-surface p-2.5 text-[12.5px] shadow-lg"
      data-testid="unit-menu">
      <p className="mb-1.5 font-medium text-ink">{u.title}</p>
      {shownProblems.length > 0 && (
        <ul className="mb-2 space-y-0.5 text-amber-700 dark:text-amber-300">
          {shownProblems.map((p) => <li key={p}>• <MathText text={p} /></li>)}
        </ul>
      )}
      {missing.length > 0 && (
        <div className="mb-1.5 flex flex-wrap gap-1">
          {missing.slice(0, 6).map((m, i) => (
            <button key={`${m.resource_id}-${m.page}-${i}`} type="button" className={`${btn} ring-1 ring-border`}
              title={`Open the page: its ${m.what} is marked there`} onClick={() => onOpenSource(m.resource_id, m.page)}>
              <ExternalLink size={12} /> {m.what} · p.{m.page}
            </button>
          ))}
        </div>
      )}
      {u.resource_id && u.page && (
        <button type="button" className={btn} onClick={() => onOpenSource(u.resource_id!, u.page!)}>
          <ExternalLink size={12} /> {sourceTitle(u.resource_id)} · p.{u.page}
        </button>
      )}
      {/* Each step is a message in the chat: the AI does it, and says how it went. */}
      <div className="flex flex-wrap gap-1">
        {isLeaf && u.state !== "planned" && (
          <button type="button" className={btn} onClick={() => void api.setChecked(u.key, u.state !== "checked")}>
            <Check size={12} /> {u.state === "checked" ? "Not checked" : "Mark checked"}
          </button>
        )}
        {u.pending && (
          <button type="button" className={btn} onClick={() => void api.keep(u.key)}><Check size={12} /> Keep the new version</button>
        )}
        {u.state === "planned" ? (
          <button type="button" className={btn} disabled={busy} onClick={() => ask(`${guide ? "Write" : "Solve"} ${name}.`,
            { step: { tool: guide ? "guide.write" : "worksheet.solve", args: { part: u.key } } })}>
            <MessageSquare size={12} /> {guide ? "Write" : "Solve"} it
          </button>
        ) : (
          <>
            <button type="button" className={btn} disabled={busy}
              onClick={() => ask(`${guide ? "In" : "About"} ${name}: `, { draft: true })}>
              <MessageSquare size={12} /> Change it…
            </button>
            {(u.versions ?? []).length > 0 && (
              <button type="button" className={btn} disabled={busy}
                onClick={() => ask(`Put back the earlier version of ${name}.`,
                  { step: { tool: guide ? "guide.restore" : "worksheet.restore", args: { part: u.key } } })}>
                <Undo2 size={12} /> Earlier version
              </button>
            )}
            {!guide && (
              <button type="button" className={btn} disabled={busy || checking}
                title="A second, blind solve compared with the answer in the note. It only flags."
                onClick={() => ask(`Check ${name}.`, { step: { tool: "worksheet.check", args: { part: u.key } } })}>
                <ShieldCheck size={12} /> Check it
              </button>
            )}
          </>
        )}
      </div>
      {checking && <p className="mt-1.5 text-ink-secondary"><Loader2 size={11} className="mr-1 inline animate-spin" />Solving it again, blind…</p>}
      {!checking && verdicts.length > 0 && (
        <div className="mt-2 space-y-1 border-t border-border pt-1.5" data-testid="unit-checks">
          <p className="text-ink-secondary">AI check: {checkSummary(verdicts.map((v) => v.r))}</p>
          {verdicts.map(({ a, r }) => (
            <div key={a.key} className="leading-snug">
              <span className={r.verdict === "agree" ? "text-emerald-600" : r.verdict === "differ" ? "font-bold text-amber-600" : "text-ink-secondary"}>
                {r.verdict === "agree" ? "✓" : r.verdict === "differ" ? "≠" : "?"}
              </span>{" "}
              {answers.length > 1 && <span className="font-medium">{a.label || a.title} </span>}
              {r.verdict === "agree" && <span className="text-ink-secondary">agrees{r.blind ? ": " : ""}<MathText text={r.blind} /></span>}
              {r.verdict === "differ" && (
                <span>
                  second solve: <MathText text={r.blind} />
                  <span className="block text-ink-secondary">the note: <MathText text={r.note} /></span>
                  {r.why ? <span className="block text-ink-secondary">{r.why}</span> : null}
                </span>
              )}
              {r.verdict === "unsure" && <span className="text-ink-secondary">{r.why || "could not compare"}</span>}
            </div>
          ))}
        </div>
      )}
      {busy && <p className="mt-1.5 text-ink-secondary"><Loader2 size={11} className="mr-1 inline animate-spin" />Writing it again…</p>}
    </div>
  );
}


/** A mark on each rule box of the revision sheet: Refresh this box from the
 *  solutions that use it (phase 2 §2), with Back to old. A Redo that changed an
 *  answer left its rule's box showing the old formula; only a whole new sheet
 *  could fix it. */
export function RuleMarks({ api, contentRef, getDocument }: {
  api: NoteUnits;
  contentRef: React.RefObject<HTMLDivElement | null>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  getDocument: () => any[];
}) {
  const sheetId = api.units.find((u) => u.key === "revision")?.block_id ?? null;
  const [places, setPlaces] = useState<{ id: string; name: string; level: string; top: number }[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [fresh, setFresh] = useState<string | null>(null);     // the box just written: Back offered
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const box = contentRef.current;
    if (!box || !sheetId) { setPlaces([]); return; }
    let frame = 0;
    const place = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const base = box.getBoundingClientRect().top;
        const next = ruleBoxes(getDocument(), sheetId).flatMap((b) => {
          const r = box.querySelector(`[data-id="${CSS.escape(b.id)}"]`)?.getBoundingClientRect();
          return r && r.height > 0 ? [{ ...b, top: r.top - base }] : [];
        });
        setPlaces((prev) => JSON.stringify(prev) === JSON.stringify(next) ? prev : next);
      });
    };
    place();
    const ro = new ResizeObserver(place);
    ro.observe(box);
    const mo = new MutationObserver(place);
    mo.observe(box, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-show-children", "class"] });
    return () => { cancelAnimationFrame(frame); ro.disconnect(); mo.disconnect(); };
  }, [sheetId, contentRef, getDocument]);

  async function refresh(b: { id: string; name: string; level: string }) {
    setError(null);
    try {
      const id = await api.refreshRule(b.id, b.name, b.level);
      setFresh(id);
      setOpen(id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not write it again.");
    }
  }

  return (
    <>
      {places.map((b) => (
        <div key={b.id} className="absolute right-0" style={{ top: b.top + 2 }}>
          <button type="button" data-unit-mark onClick={() => { setError(null); setOpen(open === b.id ? null : b.id); }}
            aria-label={`${b.name}: refresh this box`} title="Refresh this box from the solutions that use it"
            className="flex size-5 items-center justify-center rounded-full text-ink-secondary hover:bg-surface-hover"
            data-testid="rule-mark">
            {api.refreshing === b.id ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={11} />}
          </button>
          {open === b.id && (
            <div className="absolute right-6 top-0 z-30 w-64 rounded-lg border border-border bg-surface p-2.5 text-[12.5px] shadow-lg"
              data-testid="rule-menu">
              <p className="mb-1.5 font-medium text-ink">{b.name}</p>
              {fresh === b.id ? (
                <div className="flex items-center gap-1">
                  <span className="mr-auto text-accent-600">New version</span>
                  <button type="button" className={btn} onClick={() => { setFresh(null); setOpen(null); }}><Check size={12} /> Keep</button>
                  <button type="button" className={btn} onClick={() => {
                    try { api.ruleBack(b.id); setFresh(null); setOpen(null); }
                    catch (e) { setError(e instanceof Error ? e.message : "Could not go back."); }
                  }}><Undo2 size={12} /> Back to old</button>
                </div>
              ) : (
                <button type="button" className={btn} disabled={api.refreshing !== null} onClick={() => void refresh(b)}>
                  <RefreshCw size={12} /> Refresh this box from the solutions
                </button>
              )}
              {api.refreshing === b.id && <p className="mt-1.5 text-ink-secondary"><Loader2 size={11} className="mr-1 inline animate-spin" />Writing it again…</p>}
              {error && <p className="mt-1.5 text-red-600">{error}</p>}
            </div>
          )}
        </div>
      ))}
    </>
  );
}
