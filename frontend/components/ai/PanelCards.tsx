"use client";

// The side panel's job and upload cards. A job's result is a preview first
// (user decision: Preview + Insert); like Notion AI's answer bar, the user
// then chooses where it goes, retries it, copies it, or throws it away.
import { useEffect, useState } from "react";
import {
  AlertCircle, Check, CheckCircle2, Copy, Eye, EyeOff, FileText, Layers,
  Loader2, RotateCcw, Sparkles, Undo2, X,
} from "lucide-react";
import { PREVIEW_CSS, resultSummary, type JobResult } from "@/lib/chatJobs";
import type { SolveProgress } from "@/lib/units";
import type { UploadFile } from "./panelSources";

export interface PanelJob {
  skill: string;
  title: string;
  focus: string;
  startedAt: number;
  /** The note whose sources it ran on — where "Put in note" sends it. */
  noteId: string;
  noteTitle: string;
  result?: JobResult;
  error?: string;
  /** Where the result went, once the user sent it somewhere. */
  applied?: { noteId: string; title: string };
  /** What Undo said, when it could not undo. */
  undoNote?: string;
  /** A units result put itself into its note once (decision 1, 2026-11-24). */
  autoApplied?: boolean;
  /** Solve all, while it runs and after. */
  solving?: SolveProgress;
}

export type { SolveProgress };

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const s = Math.max(0, Math.round((now - since) / 1000));
  return <>{s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`}</>;
}

const chip = "inline-flex items-center gap-1 h-7 px-2.5 rounded-full text-[12px] transition-colors";
const quiet = `${chip} text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-white/10`;

async function copyResult(html: string) {
  const text = new DOMParser().parseFromString(html, "text/html").body.innerText;
  try {
    await navigator.clipboard.write([new ClipboardItem({
      "text/html": new Blob([html], { type: "text/html" }),
      "text/plain": new Blob([text], { type: "text/plain" }),
    })]);
  } catch {
    await navigator.clipboard.writeText(text).catch(() => {});
  }
}

/** The study guide's check (E9): quiet when all is well; names a thin source
 *  and offers to write it chapter by chapter — the user decides. */
export function GuideCheckLine({ result, busy, onRetryDeep }: {
  result: JobResult;
  busy: boolean;
  onRetryDeep?: () => void;
}) {
  const c = result.check;
  if (!c) return null;
  const how = result.method === "chapters" ? "Written chapter by chapter" : "Written in one pass";
  if (!c.thin.length && !c.problems.length) {
    return (
      <p className="text-[11.5px] text-gray-400" data-testid="guide-check">
        <CheckCircle2 size={11} className="inline -mt-0.5 text-emerald-500" /> {how} · every source covered
      </p>
    );
  }
  const names = c.thin.map((t) => `“${t}”`).join(", ");
  return (
    <div className="rounded-lg bg-amber-50 dark:bg-amber-500/10 px-2.5 py-2 space-y-1.5" data-testid="guide-check">
      <p className="text-[11.5px] text-amber-700/80 dark:text-amber-300/80">{how}</p>
      {c.thin.length > 0 && (
        <p className="text-[12px] text-amber-800 dark:text-amber-200">
          {names} got less depth than {c.thin.length === 1 ? "it" : "they"} would on {c.thin.length === 1 ? "its" : "their"} own.
        </p>
      )}
      {c.problems.map((p) => (
        <p key={p} className="text-[12px] text-amber-800 dark:text-amber-200">Check: {p}.</p>
      ))}
      {c.thin.length > 0 && result.method !== "chapters" && onRetryDeep && (
        <button onClick={onRetryDeep} disabled={busy} className={`${chip} ring-1 ring-amber-300/70 text-amber-900 dark:text-amber-100 hover:bg-amber-100 dark:hover:bg-amber-500/20`}>
          <RotateCcw size={12} /> Try again chapter by chapter
        </button>
      )}
    </div>
  );
}

export function PanelJobCard({ job, pageNoteId, insertLabel, inWorkspace, busy, badge, warning, onApply, onUndo, onRetry, onRetryDeep, onDiscard, onOpen, onSolve, onStep }: {
  job: PanelJob;
  /** The note open behind the panel, if any. */
  pageNoteId: string | null;
  /** A session's own wording for Insert ("Insert into Lecture 10"). */
  insertLabel?: string;
  /** Shown inside the workspace — no need to offer the way there. */
  inWorkspace?: boolean;
  /** Another turn is running: actions that start one wait. */
  busy: boolean;
  /** A quiet label for where it came from, e.g. "Background · ready 3h ago". */
  badge?: string;
  /** The sources have changed since this was made — shown before it is put in a note. */
  warning?: string;
  onApply: (noteId: string) => void;
  onUndo: () => void;
  onRetry: () => void;
  /** Rerun the study guide chapter by chapter (the check's offer). */
  onRetryDeep?: () => void;
  onDiscard: () => void;
  onOpen: (href: string) => void;
  /** A worksheet's map: write every exercise into the note. */
  onSolve?: () => void;
  /** A guide's map: write chapter 1 only; the rest one at a time, after Validate. */
  onStep?: () => void;
}) {
  const [preview, setPreview] = useState(false);
  const [copied, setCopied] = useState(false);
  const r = job.result;
  const onItsNote = pageNoteId === job.noteId;
  const elsewhere = pageNoteId && !onItsNote ? pageNoteId : null;

  return (
    <div className="rounded-2xl ring-1 ring-gray-200/80 dark:ring-white/10 bg-white dark:bg-gray-800/60 overflow-hidden shadow-sm"
      data-testid="panel-job-card">
      <div className="flex items-center gap-2 px-3 py-2 border-b border-gray-100 dark:border-white/5">
        <Sparkles size={13} className="text-accent-500 shrink-0" />
        <span className="text-[12.5px] font-semibold text-gray-800 dark:text-gray-100 truncate">{job.title}</span>
        {job.focus && <span className="text-[11px] text-gray-400 truncate">· {job.focus}</span>}
        <span className="ml-auto text-[11px] text-gray-400 shrink-0">
          {!r && !job.error && <>{job.skill === "study-guide" && !/^quick\b/i.test(job.focus ?? "")
            ? "Planning…" : "Writing…"} <Elapsed since={job.startedAt} /></>}
          {r && badge && <span data-testid="job-badge">{badge}</span>}
        </span>
        {r && (
          <button onClick={() => { void copyResult(r.html); setCopied(true); setTimeout(() => setCopied(false), 1500); }}
            title="Copy" aria-label="Copy"
            className="p-1 -my-1 rounded-md text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 hover:bg-gray-100 dark:hover:bg-white/10">
            {copied ? <Check size={12} /> : <Copy size={12} />}
          </button>
        )}
        {(r || job.error) && !job.applied && (
          <button onClick={onDiscard} title="Discard" aria-label="Discard"
            className="p-1 -my-1 -mr-1 rounded-md text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 hover:bg-gray-100 dark:hover:bg-white/10">
            <X size={12} />
          </button>
        )}
      </div>

      {job.error && (
        <div className="px-3 py-2 space-y-1.5">
          <p className="text-[12px] text-amber-700 dark:text-amber-300">{job.error}</p>
          <button onClick={onRetry} disabled={busy} className={quiet}>
            <RotateCcw size={12} /> Try again
          </button>
        </div>
      )}

      {r && r.kind === "units" && (
        <UnitsBody job={job} busy={busy} onSolve={onSolve} onStep={onStep} onRetry={onRetry} onApply={onApply} onUndo={onUndo} />
      )}

      {r && r.kind !== "units" && (
        <div className="px-3 py-2 space-y-2">
          <p className="text-[12px] text-gray-500 dark:text-gray-400">
            From <span className="font-medium text-gray-700 dark:text-gray-200">{job.noteTitle}</span>
            {resultSummary(r.html) ? ` · ${resultSummary(r.html)}` : ""}
            {r.truncated && <span className="text-amber-600"> · cut off at the length limit</span>}
          </p>
          {!job.applied && warning && (
            <p className="text-[11.5px] text-amber-700 dark:text-amber-300" data-testid="stale-warning">{warning}</p>
          )}
          {!job.applied && <GuideCheckLine result={r} busy={busy} onRetryDeep={onRetryDeep} />}
          {preview && (
            <iframe
              title={`${job.title} preview`}
              sandbox=""
              className="w-full h-72 rounded-xl ring-1 ring-gray-200 dark:ring-white/10 bg-white"
              srcDoc={`<style>${PREVIEW_CSS}</style>${r.html}`}
            />
          )}

          {!job.applied ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <button onClick={() => onApply(job.noteId)}
                title={onItsNote ? "Add it to the note that is open" : `Write it into "${job.noteTitle}" and open it`}
                className={`${chip} font-medium bg-accent-600 text-white hover:bg-accent-500`}>
                <FileText size={12} /> {onItsNote ? (insertLabel ?? "Insert into this note") : "Put in note"}
              </button>
              {elsewhere && (
                <button onClick={() => onApply(elsewhere)} title="Add it at the end of the note that is open"
                  className={`${chip} ring-1 ring-gray-200 dark:ring-white/10 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-white/5`}>
                  Insert here
                </button>
              )}
              <button onClick={() => setPreview((v) => !v)} className={quiet}>
                {preview ? <EyeOff size={12} /> : <Eye size={12} />} {preview ? "Hide" : "Preview"}
              </button>
              <button onClick={onRetry} disabled={busy} title="Write it again" className={quiet}>
                <RotateCcw size={12} /> Try again
              </button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="inline-flex items-center gap-1 text-[12px] text-emerald-600">
                <CheckCircle2 size={12} /> In “{job.applied.title}”
              </span>
              {pageNoteId !== job.applied.noteId && (
                <button onClick={() => onOpen(`/brain/${job.applied!.noteId}`)} className={quiet}>Open</button>
              )}
              {pageNoteId === job.applied.noteId && (
                <button onClick={onUndo} className={`${chip} text-accent-600 hover:bg-accent-500/10`}>
                  <Undo2 size={12} /> Undo
                </button>
              )}
              <button onClick={() => setPreview((v) => !v)} className={quiet}>
                {preview ? <EyeOff size={12} /> : <Eye size={12} />} {preview ? "Hide" : "Preview"}
              </button>
            </div>
          )}
          {job.undoNote && <p className="text-[11.5px] text-gray-500">{job.undoNote}</p>}

          {!inWorkspace && <button onClick={() => onOpen(`/brain/workspace/${job.noteId}`)}
            className="inline-flex items-center gap-1 text-[11.5px] text-gray-400 hover:text-accent-500">
            <Layers size={11} /> Open in workspace — the note beside its sources
          </button>}
        </div>
      )}
    </div>
  );
}

/** A worksheet's map (lib/units.ts): what was found, then Solve all and its progress. */
/** A study guide's chapter map (Phase 3): the chapters are in the note as headings;
 *  Write all writes them there, one call each, with its checks on each heading's mark. */
function GuideMapBody({ job, busy, price, onSolve, onStep, onRetry, onApply, onUndo }: {
  job: PanelJob; busy: boolean; price: string; onSolve?: () => void; onStep?: () => void; onRetry: () => void;
  onApply: (noteId: string) => void; onUndo: () => void;
}) {
  const n = job.result?.found?.chapters ?? 0;
  const s = job.solving;
  return (
    <div className="px-3 py-2 space-y-2" data-testid="guide-map-card">
      <p className="text-[12px] text-gray-600 dark:text-gray-300">
        Planned <b>{n}</b> {n === 1 ? "chapter" : "chapters"}
        {job.applied ? " — they're in the note, each with what it covers and its pages." : "."}
      </p>
      {!job.applied && (
        <button onClick={() => onApply(job.noteId)} className={`${chip} font-medium bg-accent-600 text-white hover:bg-accent-500`}>
          <FileText size={12} /> Put the chapters in the note
        </button>
      )}
      {job.applied && !s && (
        <>
          <p className="text-[11.5px] text-gray-500">
            Rename, merge or delete chapters in the note first if the split is wrong. Then go
            through it one chapter at a time: read it, edit it, Validate, and the next one is
            written on top of what you approved.
          </p>
          <div className="flex flex-wrap items-center gap-1.5">
            <button onClick={onStep} disabled={busy || !onStep} data-testid="guide-step"
              className={`${chip} font-medium bg-accent-600 text-white hover:bg-accent-500 disabled:opacity-50`}>
              <Sparkles size={12} /> Write chapter 1
            </button>
            <button onClick={onSolve} disabled={busy || !onSolve} className={quiet}
              title="Every chapter at once, without stopping to read each one">
              Write all{price}
            </button>
            <button onClick={onUndo} className={`${chip} text-accent-600 hover:bg-accent-500/10`}>
              <Undo2 size={12} /> Undo
            </button>
            <button onClick={onRetry} disabled={busy} title="Plan the chapters again" className={quiet}>
              <RotateCcw size={12} /> Plan again
            </button>
          </div>
        </>
      )}
      {job.undoNote && <p className="text-[11.5px] text-gray-500">{job.undoNote}</p>}
      {s?.handedOff && s.step && (
        <p className="text-[12px] text-gray-600 dark:text-gray-300">
          Writing chapter 1 in the note. Read it, change anything you want, then click
          <b> Validate</b> at the top of the note: the next chapter is written on top of what you
          approved. <b>Write the rest</b> there writes everything left at once.
        </p>
      )}
      {s?.handedOff && !s.step && (
        <p className="text-[12px] text-gray-600 dark:text-gray-300">
          Writing in the note — its progress is at the top of the note, and each chapter gets a mark
          at the end of its heading: ! when a check found something (a table or formula of its pages
          left out, no Overview, a page link to nowhere).
        </p>
      )}
    </div>
  );
}

function UnitsBody({ job, busy, onSolve, onStep, onRetry, onApply, onUndo }: {
  job: PanelJob; busy: boolean; onSolve?: () => void; onStep?: () => void; onRetry: () => void;
  onApply: (noteId: string) => void; onUndo: () => void;
}) {
  const r = job.result!;
  const f = r.found ?? { exercises: 0, questions: 0 };
  const s = job.solving;
  const usd = r.solve?.usd;
  const price = usd != null ? ` · ~$${usd < 0.01 ? usd.toFixed(3) : usd.toFixed(2)}` : "";
  const finished = s && !s.running;
  if (r.guide) return <GuideMapBody job={job} busy={busy} price={price} onSolve={onSolve} onStep={onStep} onRetry={onRetry} onApply={onApply} onUndo={onUndo} />;
  return (
    <div className="px-3 py-2 space-y-2" data-testid="units-card">
      {r.extended ? (
        <p className="text-[12px] text-gray-600 dark:text-gray-300">
          {r.extended.added
            ? <>Added <b>{r.extended.added}</b> {r.extended.added === 1 ? "exercise" : "exercises"} to the note&apos;s plan, before the revision sheet; {r.extended.kept ? <>the {r.extended.kept} already there keep their answers.</> : null} Now <b>{f.exercises}</b> exercises, <b>{f.questions}</b> questions.</>
            : <>Every exercise was already in the note&apos;s plan — nothing added. <b>Solve the rest</b> at the top of the note writes what is left.</>}
        </p>
      ) : (
        <p className="text-[12px] text-gray-600 dark:text-gray-300">
          Found <b>{f.exercises}</b> {f.exercises === 1 ? "exercise" : "exercises"} and <b>{f.questions}</b>{" "}
          {f.questions === 1 ? "question" : "questions"}
          {job.applied ? " — they're in the note, and each question is tinted in the sheet." : "."}
        </p>
      )}
      {!job.applied && (
        <button onClick={() => onApply(job.noteId)} className={`${chip} font-medium bg-accent-600 text-white hover:bg-accent-500`}>
          <FileText size={12} /> Put the list in the note
        </button>
      )}
      {job.applied && !s && (
        <>
          <p className="text-[11.5px] text-gray-500">
            A question with no tint in the sheet was missed. Fix the list in the note first if needed, then:
          </p>
          <div className="flex flex-wrap items-center gap-1.5">
            <button onClick={onSolve} disabled={busy || !onSolve}
              className={`${chip} font-medium bg-accent-600 text-white hover:bg-accent-500 disabled:opacity-50`}>
              <Sparkles size={12} /> Solve all{price}
            </button>
            <button onClick={onUndo} className={`${chip} text-accent-600 hover:bg-accent-500/10`}>
              <Undo2 size={12} /> Undo
            </button>
            <button onClick={onRetry} disabled={busy} title="Read the sheet again" className={quiet}>
              <RotateCcw size={12} /> Read again
            </button>
          </div>
        </>
      )}
      {job.undoNote && <p className="text-[11.5px] text-gray-500">{job.undoNote}</p>}
      {s?.handedOff && (
        <p className="text-[12px] text-gray-600 dark:text-gray-300">
          Solving in the note — its progress is at the top of the note, and each answer gets a mark
          at the end of its heading.
        </p>
      )}
      {s && !s.handedOff && (
        <div className="space-y-1">
          <p className="text-[12px] text-gray-600 dark:text-gray-300">
            {s.running
              ? <><Loader2 size={12} className="inline -mt-0.5 mr-1 animate-spin" />
                  {s.finishing ? "Writing the revision sheet…" : `Solving… ${s.done} of ${s.total} exercises in the note`}</>
              : <><CheckCircle2 size={12} className="inline -mt-0.5 mr-1 text-emerald-500" />
                  Solved{s.usd != null ? ` · $${s.usd.toFixed(3)}` : ""}</>}
          </p>
          {finished && (
            <p className="text-[11.5px] text-gray-500">
              Each answer has a mark at the end of its heading: click it to open the question in the
              sheet, mark it checked, or redo it.
            </p>
          )}
          {s.edited.map((e) => (
            <p key={e} className="text-[11.5px] text-amber-700 dark:text-amber-300">
              {e}: you had edited it, so it was left alone. Use its mark → Redo to get the AI&apos;s version.
            </p>
          ))}
          {s.errors.map((e) => (
            <p key={e} className="text-[11.5px] text-amber-700 dark:text-amber-300">{e}</p>
          ))}
          {finished && s.errors.length > 0 && onSolve && (
            <button onClick={onSolve} disabled={busy} className={quiet}><RotateCcw size={12} /> Solve the rest</button>
          )}
        </div>
      )}
    </div>
  );
}

export function UploadCard({ files, title }: { files: UploadFile[]; title: string }) {
  const done = files.every((f) => f.status === "ready" || f.status === "failed");
  return (
    <div className="rounded-2xl ring-1 ring-gray-200/80 dark:ring-white/10 bg-white/70 dark:bg-white/[0.03] px-3 py-2"
      data-testid="panel-upload-card">
      <p className="text-[11.5px] text-gray-500 dark:text-gray-400 mb-1.5">
        {done ? "Sources in" : "Adding sources to"}{" "}
        <span className="font-medium text-gray-700 dark:text-gray-200">{title}</span>
      </p>
      <ul className="space-y-1">
        {files.map((f, i) => (
          <li key={i} className="flex items-center gap-2 text-[12px]">
            {f.status === "ready" ? <CheckCircle2 size={13} className="text-emerald-500 shrink-0" />
              : f.status === "failed" ? <AlertCircle size={13} className="text-amber-500 shrink-0" />
              : <Loader2 size={13} className="animate-spin text-accent-500 shrink-0" />}
            <span className="truncate text-gray-700 dark:text-gray-200">{f.name}</span>
            <span className="ml-auto shrink-0 text-[11px] text-gray-400">
              {f.status === "uploading" ? "uploading…" : f.status === "processing" ? "reading…"
                : f.status === "failed" ? (f.error ?? "failed").slice(0, 60) : "ready"}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
