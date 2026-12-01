"use client";

// The marks beside each part of an AI-solved worksheet, and the progress line
// above it (docs/INTERACTIVE_NOTES_DESIGN.md, Check and Fix).
//
// A mark sits at the right end of a unit's heading — not saved in the note —
// and says where that part stands: ○ not written · ● written, not checked ·
// ✓ checked by you · ! something to look at · ↻ a new version waiting for
// Keep or Back. An exercise's mark is the worst of its answers, so a closed
// toggle still shows what is inside. Click it for: the question in the sheet,
// Mark checked, Check with AI, Redo, Redo with a note.
import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronRight, ExternalLink, Loader2, RefreshCw, RotateCcw, ShieldCheck, Sparkles, Undo2 } from "lucide-react";
import {
  GUIDE, answersUnder, checkSummary, chapterNo, guideMissing, guideStep, childrenOf, markOf, progress, ruleBoxes,
  type CheckResult, type MarkKind, type SolveProgress, type Unit,
} from "@/lib/units";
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
  pending: { text: "↻", cls: "text-accent-600", label: "New version — keep it or go back" },
};

const PRESETS = ["More steps", "Shorter", "Use the course's notation"];
const GUIDE_PRESETS = ["More examples", "Shorter", "Put the page's table in"];

const btn = "inline-flex items-center gap-1 h-7 px-2.5 rounded-md text-[12px] hover:bg-surface-hover disabled:opacity-50";

const stepBtn = "inline-flex h-6 items-center gap-1 rounded-md bg-accent-600 px-2 text-white hover:bg-accent-500 disabled:opacity-60";
const quietBtn = "inline-flex h-6 items-center gap-1 rounded-md px-2 ring-1 ring-border hover:bg-surface-hover disabled:opacity-60";

/** A study guide, part by part: one chapter is written, the student reads and
 *  edits it, Validate marks it checked and writes the next, which builds on it.
 *  "Write the rest" writes every chapter left at once. */
export function GuideStepLine({ units, busy, onWriteNext, onValidate, onSolve, onNext }: {
  units: Unit[]; busy: Set<string>;
  onWriteNext: () => Promise<unknown>; onValidate: (key: string) => Promise<void>;
  onSolve?: () => void; onNext: (u: Unit) => void;
}) {
  const st = guideStep(units, busy);
  const [error, setError] = useState<string | null>(null);
  const [going, setGoing] = useState(false);
  const total = st.chapters.length;
  if (!total) return null;
  const run = async (fn: () => Promise<unknown>) => {
    setError(null); setGoing(true);
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : "That didn't work — try again."); }
    finally { setGoing(false); }
  };
  const nextNo = chapterNo(st, st.next);
  const write = () => run(onWriteNext);
  const validateAndGo = (key: string) => run(async () => { await onValidate(key); if (st.next) await onWriteNext(); });
  let line: React.ReactNode;
  if (st.writing) {
    line = <span><Loader2 size={12} className="mr-1 inline animate-spin" />
      Writing chapter {chapterNo(st, st.writing)} of {total}…</span>;
  } else if (st.current) {
    const no = chapterNo(st, st.current);
    const pending = units.some((u) => (u.key === st.current!.key || u.parent_key === st.current!.key) && u.pending);
    line = <>
      <span>Chapter {no} of {total}: read it, edit what you want, then</span>
      <button type="button" disabled={going || pending} onClick={() => validateAndGo(st.current!.key)}
        title={pending ? "Keep or go back to old on the part you redid first" : undefined}
        className={stepBtn} data-testid="guide-validate">
        <Check size={11} /> {st.next ? `Validate, write chapter ${nextNo}` : "Validate — last chapter"}
      </button>
      <button type="button" className="inline-flex items-center gap-0.5 text-ink hover:underline"
        onClick={() => onNext(st.current!)}>Go to it <ChevronRight size={12} /></button>
    </>;
  } else if (st.next) {
    line = <>
      <span>{st.written ? `${st.validated} of ${total} chapters validated` : `${total} chapters planned — one at a time:`}</span>
      <button type="button" disabled={going} onClick={write} className={stepBtn} data-testid="guide-write-next">
        <Sparkles size={11} /> Write chapter {nextNo}
      </button>
    </>;
  } else {
    line = <span><Check size={12} className="mr-1 inline text-emerald-600" />All {total} chapters validated</span>;
  }
  // While a chapter waits to be read (or is being written) the line stays in view:
  // Validate is clicked after reading to the end of a long chapter (live 2026-12-01:
  // it sat 1,300 px above the reader).
  const stick = !!(st.current || st.writing);
  return (
    <div data-testid="unit-progress" className={`mb-2 flex flex-wrap items-center gap-2 text-[12px] text-ink-secondary ${
      stick ? "sticky top-0 z-20 -mx-6 border-b border-border/60 bg-surface px-6 py-1.5" : ""}`}>
      {line}
      {st.next && !st.writing && onSolve && (
        <button type="button" disabled={going} onClick={onSolve} className={quietBtn}
          title="Write every chapter left at once, without stopping to read each one">
          {st.written ? "Write the rest" : "Write all"}
        </button>
      )}
      {error && <span className="w-full text-amber-700 dark:text-amber-300">{error}</span>}
    </div>
  );
}

export function UnitProgressLine({ units, guide = false, onNext, onSolve, solving, onCheckAll, checkingAll, checkNote,
  sheetMissing, onWriteSheet, writingSheet, step }: {
  units: Unit[]; onNext: (u: Unit) => void;
  /** A guide, part by part (GuideStepLine). */
  step?: { busy: Set<string>; onWriteNext: () => Promise<unknown>; onValidate: (key: string) => Promise<void> };
  /** A study guide's plan (chapters, then sections): "Write all", no AI check. */
  guide?: boolean;
  /** Solve all from the note itself: the AI panel's card is gone after a reload. */
  onSolve?: () => void;
  solving?: SolveProgress;
  /** Check every written answer with AI, in one call. */
  onCheckAll?: () => void;
  checkingAll?: boolean;
  /** What the last Check all found, or why it failed. */
  checkNote?: string | null;
  /** Every answer is written but the revision sheet is not in the note. */
  sheetMissing?: boolean;
  onWriteSheet?: () => void;
  writingSheet?: boolean;
}) {
  const p = progress(units);
  if (guide && step && !solving?.running) {
    return <GuideStepLine units={units} busy={step.busy} onWriteNext={step.onWriteNext}
      onValidate={step.onValidate} onSolve={onSolve} onNext={onNext} />;
  }
  if (!p.total) return null;
  if (solving?.running) {
    return (
      <div className="mb-2 text-[12px] text-ink-secondary" data-testid="unit-progress">
        <Loader2 size={12} className="mr-1 inline animate-spin" />
        {guide ? `Writing… ${solving.done} of ${solving.total || "…"} chapters`
          : solving.finishing ? "Writing the revision sheet…" : `Solving… ${solving.done} of ${solving.total || "…"} exercises`}
      </div>
    );
  }
  // A guide counts chapters written: its sections only exist once their chapter is.
  const chapters = units.filter((u) => u.parent_key === "");
  const chaptersWritten = chapters.filter((u) => u.state !== "planned").length;
  const unwritten = guide ? chaptersWritten < chapters.length : p.written < p.total;
  const parts = (guide
    ? [unwritten ? `${chaptersWritten} of ${chapters.length} chapters written` : null,
      chaptersWritten ? `${p.checked} of ${p.total} sections checked` : null]
    : [p.written < p.total ? `${p.written} of ${p.total} written` : null, `${p.checked} of ${p.total} checked`])
    .concat(p.toLook ? [`${p.toLook} to look at`] : []).filter(Boolean);
  return (
    <div className="mb-2 flex flex-wrap items-center gap-2 text-[12px] text-ink-secondary" data-testid="unit-progress">
      <span>{parts.join(" · ")}</span>
      {unwritten && onSolve && (
        <button type="button" onClick={onSolve}
          className="inline-flex h-6 items-center gap-1 rounded-md bg-accent-600 px-2 text-white hover:bg-accent-500">
          <Sparkles size={11} /> {guide ? (chaptersWritten ? "Write the rest" : "Write all")
            : p.written ? "Solve the rest" : "Solve all"}
        </button>
      )}
      {solving && !solving.running && [...solving.edited.map((e) => `${e}: kept your edits (Redo it for the AI's version)`),
        ...solving.errors].map((e) => (
        <span key={e} className="w-full text-amber-700 dark:text-amber-300">{e}</span>
      ))}
      {p.written > 0 && onCheckAll && !guide && (
        <button type="button" onClick={onCheckAll} disabled={checkingAll}
          title="A second, blind solve of every answer, compared with the note. It only flags."
          className="inline-flex h-6 items-center gap-1 rounded-md px-2 ring-1 ring-border hover:bg-surface-hover disabled:opacity-60">
          {checkingAll ? <Loader2 size={11} className="animate-spin" /> : <ShieldCheck size={11} />}
          {checkingAll ? "Checking…" : "Check all with AI"}
        </button>
      )}
      {checkNote && !checkingAll && <span>{checkNote}</span>}
      {sheetMissing && onWriteSheet && (
        <button type="button" onClick={onWriteSheet} disabled={writingSheet}
          title="The Overview and the revision sheet (rules, answer key), from the answers in the note."
          className="inline-flex h-6 items-center gap-1 rounded-md px-2 ring-1 ring-border hover:bg-surface-hover disabled:opacity-60">
          {writingSheet ? <Loader2 size={11} className="animate-spin" /> : <Sparkles size={11} />}
          {writingSheet ? "Writing the revision sheet…" : "Write the revision sheet"}
        </button>
      )}
      {p.next && p.written > 0 && (
        <button type="button" className="inline-flex items-center gap-0.5 text-ink hover:underline"
          onClick={() => onNext(p.next!)}>
          Next <ChevronRight size={12} />
        </button>
      )}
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
  const [asking, setAsking] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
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

  async function check() {
    setError(null);
    try {
      await api.check(u.key);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not check it.");
    }
  }

  async function redo(withNote: string) {
    setError(null);
    try {
      await api.redo(u.key, withNote);
      setAsking(false);
      setNote("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not write it again.");
    }
  }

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
      {u.pending && (
        <div className="my-1.5 flex items-center gap-1 rounded-md bg-accent-500/10 px-2 py-1">
          <span className="mr-auto text-accent-600">New version</span>
          <button type="button" className={btn} onClick={() => void api.keep(u.key)}><Check size={12} /> Keep</button>
          <button type="button" className={btn} onClick={() => { api.backToOld(u.key).catch((e) => setError(e instanceof Error ? e.message : "Could not go back.")); }}><Undo2 size={12} /> Back to old</button>
        </div>
      )}
      <div className="flex flex-wrap gap-1">
        {isLeaf && u.state !== "planned" && (
          <button type="button" className={btn} onClick={() => void api.setChecked(u.key, u.state !== "checked")}>
            <Check size={12} /> {u.state === "checked" ? "Not checked" : "Mark checked"}
          </button>
        )}
        <button type="button" className={btn} disabled={busy} onClick={() => void redo("")}>
          <RotateCcw size={12} /> {u.state === "planned" ? (guide ? "Write" : "Solve") : "Redo"}
        </button>
        {u.state !== "planned" && (
          <button type="button" className={btn} disabled={busy} onClick={() => setAsking((a) => !a)}>
            Redo with a note…
          </button>
        )}
        {u.state !== "planned" && !guide && (
          <button type="button" className={btn} disabled={busy || checking} onClick={() => void check()}
            title="A second, blind solve compared with the answer in the note. It only flags.">
            <ShieldCheck size={12} /> Check with AI
          </button>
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
      {asking && (
        <div className="mt-1.5 space-y-1.5">
          <div className="flex flex-wrap gap-1">
            {(guide ? GUIDE_PRESETS : PRESETS).map((p) => (
              <button key={p} type="button" className={`${btn} ring-1 ring-border`} disabled={busy}
                onClick={() => void redo(p)}>{p}</button>
            ))}
          </div>
          <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} autoFocus
            placeholder={guide ? "What should change? e.g. derive it step by step, as on the slide"
              : "What should change? e.g. use Gauss's law as in the course"}
            className="w-full resize-none rounded-md border border-border bg-transparent px-2 py-1 text-[12.5px] outline-none" />
          <button type="button" className={`${btn} ring-1 ring-border`} disabled={busy || !note.trim()}
            onClick={() => void redo(note.trim())}>Redo with this note</button>
        </div>
      )}
      {busy && <p className="mt-1.5 text-ink-secondary"><Loader2 size={11} className="mr-1 inline animate-spin" />Writing it again…</p>}
      {error && <p className="mt-1.5 text-red-600">{error}</p>}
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
