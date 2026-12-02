// A worksheet solved unit by unit (docs/INTERACTIVE_NOTES_DESIGN.md).
//
// The backend (services/workspace/units.py) plans the page, and the note gets
// a skeleton: every exercise and question as the toggle heading it will have,
// tagged data-unit="KEY". BlockNote drops unknown attributes when it parses
// HTML, so the keys are read from the HTML first and paired with the heading
// blocks in document order — the way anchorHeadings.ts pins page links.
import type { Passage } from "@/components/workspace/viewers/passageMarks";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyBlock = any;

export type UnitState = "planned" | "written" | "checked" | "flagged";

export interface Unit {
  key: string;
  /** "solve-worksheet" or "study-guide" (Phase 3: a guide's chapters and sections). */
  skill?: string;
  parent_key: string | null;
  depth: number;
  label: string;
  title: string;
  question: string;
  quote: string;
  page: number | null;
  kind: string;
  rules: unknown[];
  /** What the answer must show ("K-map F1", "circuit"); the note's "Needs:" line.
   *  A guide chapter keeps here what its coverage check found missing (GuideMissing). */
  needs?: string[];
  importance: string;
  state: UnitState;
  problems: string[];
  block_id: string | null;
  pending: boolean;
  resource_id: string | null;
  position: number;
  /** Earlier AI versions (HTML), newest last — what Back to old restores. */
  versions?: unknown[];
}

/** A part of the page to put into the note: an exercise, "overview" or "revision".
 *  `sourceIds` index the page links (data-anchor) of a guide chapter. */
export interface UnitFill { noteId: string; key: string; html: string; sourceIds?: string[] }

export const GUIDE = "study-guide";
/** Is this note's plan a study guide's (chapters and sections) rather than a worksheet's? */
export const isGuidePlan = (units: Unit[]): boolean => units.some((u) => u.skill === GUIDE);

/** Where a guide stands, part by part: write one chapter, the student reads and
 *  edits it, Validate marks it checked and writes the next one. */
export interface GuideStep {
  chapters: Unit[];
  /** the first chapter written but not validated yet: the one to read now */
  current?: Unit;
  /** the first chapter not written yet */
  next?: Unit;
  /** the chapter being written right now */
  writing?: Unit;
  validated: number;
  written: number;
}

export function guideStep(units: Unit[], busy: Set<string> = new Set()): GuideStep {
  const chapters = units.filter((u) => u.parent_key === "" && u.kind === "chapter")
    .sort((a, b) => a.position - b.position);
  return {
    chapters,
    current: chapters.find((u) => u.state !== "planned" && u.state !== "checked"),
    next: chapters.find((u) => u.state === "planned"),
    writing: chapters.find((u) => busy.has(u.key)),
    validated: chapters.filter((u) => u.state === "checked").length,
    written: chapters.filter((u) => u.state !== "planned").length,
  };
}

/** Each guide chapter as the AI last wrote it, kept in this browser: what the
 *  student changed by hand before Validate is the difference, and the next
 *  chapter follows it first. */
export const aiSnapshot = {
  id: (noteId: string, key: string) => `guide-ai:${noteId}:${key}`,
  get(noteId: string, key: string): string | null {
    try { return localStorage.getItem(this.id(noteId, key)); } catch { return null; }
  },
  set(noteId: string, key: string, html: string) {
    try { localStorage.setItem(this.id(noteId, key), html); } catch { /* full or blocked */ }
  },
};

/** A chapter's number in the plan, 1-based ("" when it is not a chapter). */
export const chapterNo = (step: GuideStep, u?: Unit): string =>
  u ? String(step.chapters.findIndex((c) => c.key === u.key) + 1 || "") : "";
/** A table or formula of a chapter's pages its coverage check did not find in it. */
export interface GuideMissing { resource_id: string; page: number; text: string; what: "table" | "formula" }
export function guideMissing(u: Unit): GuideMissing[] {
  if (u.skill !== GUIDE) return [];
  return ((u.needs ?? []) as unknown[]).filter((x): x is GuideMissing =>
    !!x && typeof x === "object" && typeof (x as GuideMissing).resource_id === "string"
    && typeof (x as GuideMissing).page === "number");
}
export type FillOutcome = "filled" | "edited" | "missing";
export const UNIT_EVENT = "note-unit";

/** What the panel asks a note to do with a written unit. The note answers
 *  with how it went; false when no page for that note is open. */
export function offerUnit(f: UnitFill, waitMs = 30_000): Promise<FillOutcome | false> {
  return new Promise((resolve) => {
    let answered = false;
    const timer = setTimeout(() => { if (!answered) resolve(false); }, waitMs);
    window.dispatchEvent(new CustomEvent(UNIT_EVENT, {
      detail: { fill: f, respond: (o: FillOutcome) => { answered = true; clearTimeout(timer); resolve(o); } },
    }));
  });
}

// ---- keys ↔ blocks ------------------------------------------------------------

/** The data-unit key of every heading of `html`, in document order; null for a
 *  heading with none. One entry per heading, so it zips with the heading
 *  blocks BlockNote makes of the same HTML. */
export function readDraftUnits(html: string): (string | null)[] {
  const doc = new window.DOMParser().parseFromString(html, "text/html");
  return Array.from(doc.querySelectorAll("h1, h2, h3, h4, h5, h6"))
    .map((h) => h.getAttribute("data-unit"));
}

/** Heading blocks, depth first, in document order. */
export function headingBlocks(blocks: AnyBlock[]): AnyBlock[] {
  const out: AnyBlock[] = [];
  const walk = (list: AnyBlock[]) => {
    for (const b of list ?? []) {
      if (b?.type === "heading") out.push(b);
      if (Array.isArray(b?.children) && b.children.length) walk(b.children);
    }
  };
  walk(blocks);
  return out;
}

/** [{key, block_id}] for the tagged headings that landed. When the counts
 *  differ the pairing is still by order (and says so): a key on the wrong
 *  heading is visible and fixable, a key on nothing is lost. */
export function bindUnits(blocks: AnyBlock[], keys: (string | null)[]): { key: string; block_id: string }[] {
  const heads = headingBlocks(blocks);
  if (heads.length !== keys.length) {
    console.warn(`[units] ${keys.length} headings in the HTML vs ${heads.length} heading blocks`);
  }
  const out: { key: string; block_id: string }[] = [];
  heads.forEach((h, i) => {
    const key = keys[i];
    if (key != null && h?.id) out.push({ key, block_id: h.id });
  });
  return out;
}

// ---- what a unit looks like now ------------------------------------------------

export const NOT_SOLVED = "Not solved yet.";
/** A guide chapter's skeleton line (guide_units.NOT_WRITTEN). */
export const NOT_WRITTEN = "Not written yet.";

const inlineText = (b: AnyBlock): string =>
  Array.isArray(b?.content)
    ? b.content.map((c: AnyBlock) => (c?.type === "text" ? c.text ?? "" : c?.type === "link" ? inlineText(c) : "")).join("")
    : typeof b?.content === "string" ? b.content : "";

/** Is this unit still the skeleton (headings, grey question lines and
 *  "Not solved yet.")? Only then may a written answer replace it: anything
 *  else is the user's work. */
/** A guide chapter's blocks (its heading and the blocks under it): still the skeleton? */
export function isUntouchedSection(blocks: AnyBlock[]): boolean {
  return blocks.length > 0 && blocks.every((b) => isUntouchedSkeleton(b));
}

export function isUntouchedSkeleton(block: AnyBlock): boolean {
  const ok = (b: AnyBlock): boolean => {
    if (b?.type === "heading") return (b.children ?? []).every(ok);
    if (b?.type !== "paragraph") return false;
    const text = inlineText(b).trim();
    const grey = Array.isArray(b.content) && b.content.length > 0 && b.content.every((c: AnyBlock) =>
      c?.type !== "text" || c.styles?.textColor === "gray" || !c.text?.trim());
    // The "Needs:" line is meant to be edited before solving.
    const needsLine = text.startsWith(NEEDS_LABEL);
    return (text === NOT_SOLVED || text === NOT_WRITTEN || text === "" || grey || needsLine)
      && (b.children ?? []).length === 0;
  };
  return ok(block);
}

// ---- marks, progress, passages --------------------------------------------------

const isPart = (u: Unit) => u.key !== "" && u.key !== "revision" && u.key !== "overview";

export function childrenOf(units: Unit[], key: string): Unit[] {
  return units.filter((u) => u.parent_key === key);
}

/** The units an answer belongs to: no sub-units. */
export function leafUnits(units: Unit[]): Unit[] {
  return units.filter((u) => isPart(u) && childrenOf(units, u.key).length === 0);
}

export interface Progress { total: number; checked: number; toLook: number; written: number; next: Unit | null }

/** "6 of 11 checked · 1 to look at" — over the answers, in page order. The
 *  next one to look at is a flagged or Redo-pending answer first, then the
 *  first written one not yet checked. */
export function progress(units: Unit[]): Progress {
  const leaves = leafUnits(units).sort((a, b) => a.position - b.position);
  const look = (u: Unit) => u.state === "flagged" || u.pending;
  // A guide chapter has checks of its own (Overview, coverage) and a Redo of its
  // own, above its sections: it counts as one more to look at when it has either.
  const chapters = units.filter((u) => u.skill === GUIDE && isPart(u) && childrenOf(units, u.key).length > 0
    && look(u)).sort((a, b) => a.position - b.position);
  const toLook = [...chapters, ...leaves.filter(look)].sort((a, b) => a.position - b.position);
  return {
    total: leaves.length,
    checked: leaves.filter((u) => u.state === "checked").length,
    toLook: toLook.length,
    written: leaves.filter((u) => u.state !== "planned").length,
    next: toLook[0] ?? leaves.find((u) => u.state === "written") ?? null,
  };
}

export type MarkKind = "planned" | "written" | "checked" | "flagged" | "pending";

/** One mark for a heading: its own state for an answer; for an exercise the
 *  worst of its answers, so a closed toggle still shows what is inside. */
export function markOf(unit: Unit, units: Unit[]): { kind: MarkKind; problems: string[] } {
  const own = (u: Unit): MarkKind => u.pending ? "pending" : u.state;
  const kids = units.filter((u) => u.key.startsWith(unit.key + ".") && childrenOf(units, u.key).length === 0);
  const all = [unit, ...kids];
  const problems = all.flatMap((u) => u.problems ?? []);
  const kinds = all.map(own);
  const rank: MarkKind[] = ["flagged", "pending", "planned", "written", "checked"];
  const kind = kids.length
    ? rank.find((k) => kinds.includes(k)) ?? own(unit)
    : own(unit);
  return { kind, problems };
}

/** Each question's own words, tinted in the sheet (PdfViewer via passageMarks). */
export function unitPassages(units: Unit[]): Passage[] {
  return units
    .filter((u) => isPart(u) && u.quote && u.resource_id && u.page)
    .map((u) => ({ resourceId: u.resource_id!, page: u.page!, text: u.quote.replace(/\s+/g, " ").trim() }))
    // A guide's: each table or formula its chapter left out, marked on its page (Phase 3).
    .concat(units.flatMap(guideMissing).filter((m) => m.text.trim())
      .map((m) => ({ resourceId: m.resource_id, page: m.page, text: m.text.replace(/\s+/g, " ").trim() })));
}

// ---- talking to the backend ----------------------------------------------------

const base = (noteId: string) => `/api/ws/notes/${noteId}/units`;

async function json<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = body?.detail?.error ?? body?.error ?? `Server ${res.status}`;
    throw new Error(String(err));
  }
  return body as T;
}

/** One answer's AI check: a blind second solve compared with the note. */
export interface CheckResult {
  key: string;
  verdict: "agree" | "differ" | "unsure";
  /** The second solve's answer ("computed on every input" for a Boolean function). */
  blind: string;
  /** The note's answer, as the check read it. */
  note: string;
  why: string;
}

/** "" checks every answer of the worksheet; the URL names it "_root". */
const keyPath = (key: string) => encodeURIComponent(key === "" ? "_root" : key);

/** The answers under a part (every answer for ""): leaves only, page order. */
export function answersUnder(units: Unit[], key: string): Unit[] {
  return units
    .filter((u) => u.key && u.key !== "revision" && (key === "" || u.key === key || u.key.startsWith(key + ".")))
    .filter((u) => !units.some((c) => c.parent_key === u.key))
    .sort((a, b) => a.position - b.position);
}

/** "6 agree · 1 differs · 1 not sure" */
export function checkSummary(results: CheckResult[]): string {
  const n = (v: CheckResult["verdict"]) => results.filter((r) => r.verdict === v).length;
  return [n("agree") ? `${n("agree")} agree${n("agree") === 1 ? "s" : ""}` : null,
    n("differ") ? `${n("differ")} differ${n("differ") === 1 ? "s" : ""}` : null,
    n("unsure") ? `${n("unsure")} not sure` : null].filter(Boolean).join(" · ");
}

export const unitsApi = {
  list: async (noteId: string): Promise<Unit[]> =>
    (await json<{ units: Unit[] }>(await fetch(base(noteId)))).units,
  bind: async (noteId: string, pairs: { key: string; block_id: string }[]) =>
    json(await fetch(`${base(noteId)}/bind`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(pairs),
    })),
  patch: async (noteId: string, key: string, body: { state?: "checked" | "written"; pending?: boolean }) =>
    json(await fetch(`${base(noteId)}/${encodeURIComponent(key === "" ? "_root" : key)}`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    })),
  check: async (noteId: string, key: string, answers: Record<string, string>) =>
    json<{ key: string; results: CheckResult[]; usd: number | null }>(
      await fetch(`${base(noteId)}/${keyPath(key)}/check`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answers }),
      })),
  /** The Overview and the revision sheet, from the exercises as the note holds them. */
  finish: async (noteId: string, exercises: Record<string, string>) =>
    json<{ overview: string; revision: string; usd: number | null }>(
      await fetch(`${base(noteId)}/finish`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ exercises }),
      })),
  /** A part's skeleton and its place: to put back a part whose heading left the note. */
  skeleton: async (noteId: string, key: string) =>
    json<UnitAdded | ChapterSkeleton>(await fetch(`${base(noteId)}/${encodeURIComponent(key)}/skeleton`)),
  /** Add as a question: a passage of the sheet the plan missed → a new planned part. */
  addQuestion: async (noteId: string, passage: string, page?: number) =>
    json<UnitAdded>(await fetch(`${base(noteId)}/question`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ passage, page: page ?? null }),
    })),
  /** One rule box of the revision sheet, written again from the solutions using it. */
  refreshRule: async (noteId: string, body: { name: string; exercises: Record<string, string>;
                                             level: string; old_box: string }) =>
    json<{ html: string; usd: number | null }>(
      await fetch(`${base(noteId)}/rule`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      })),
  /** A guide chapter put back by Back to old: its sections again → every heading's key. */
  rebind: async (noteId: string, key: string, html: string) =>
    json<{ keys: (string | null)[] }>(await fetch(`${base(noteId)}/${encodeURIComponent(key)}/rebind`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ html }),
    })),
  redo: async (noteId: string, key: string, currentHtml: string, note: string, beforeHtml = "",
                aiHtml = "") =>
    json<{ key: string; html: string; problems: Record<string, string[]>; usd: number | null;
           source_ids?: string[] }>(
      await fetch(`${base(noteId)}/${encodeURIComponent(key)}/redo`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_html: currentHtml, note, before_html: beforeHtml, ai_html: aiHtml }),
      })),
};

export type SolveEvent =
  | { type: "start"; keys: string[]; source_ids?: string[] }
  | { type: "unit"; key: string; html: string; problems: Record<string, string[]>; source_ids?: string[] }
  | { type: "unit_error"; key: string; content: string }
  | { type: "finishing" }
  | { type: "finish"; overview: string; revision: string }
  | { type: "done"; usd: number | null }
  | { type: "error"; content: string };

/** A new planned part and where its skeleton goes: after a unit's block, or before
 *  the revision sheet (a new exercise). */
export interface UnitAdded { key: string; title: string; parent_key: string; html: string;
                             after?: string; before?: string }
/** A guide chapter's heading, to put back where it belongs: the chapters before it
 *  (nearest first), the ones after it. */
export interface ChapterSkeleton { key: string; title: string; html: string; guide: true;
                                   after: string[]; before: string[] }
/** Put a part added by "Add as a question" or the chat into the note: detail
 *  {noteId, ...UnitAdded}. ADD_QUESTION_EVENT asks the note to add one from a passage. */
export const UNIT_ADDED_EVENT = "note-unit-added";
export const ADD_QUESTION_EVENT = "note-add-question";
export interface AddQuestionDetail { noteId: string; text: string; page?: number }

/** The chat hands a part to the note's own writer (guide.write, worksheet.solve…):
 *  detail {id, noteId, key, note, action, ack}; the note answers with UNIT_RUN_STATE,
 *  and with the ticket so the AI hears how it went. */
export const UNIT_RUN_EVENT = "note-unit-run";
export const UNIT_RUN_STATE = "note-unit-run-state";
export interface UnitRunDetail {
  id: string; noteId: string; key: string; note: string; ack?: string;
  /** "write" one part (the default), "all" that is left, "check" answers, the revision
   *  "sheet", or "restore" the version before the last rewrite. */
  action?: "write" | "all" | "check" | "sheet" | "restore";
  /** Not a new run: the one of this id, still going when its message's time was up. */
  resume?: string;
}
export interface UnitRunState {
  id: string; state: "writing" | "done" | "failed"; error?: string;
  /** "2 of 4", while all parts are being written */
  progress?: string;
  /** What to say when it is done ("3 agree, 1 to look at"). */
  said?: string;
}

export interface SolveProgress {
  running: boolean;
  total: number;
  done: number;
  finishing?: boolean;
  /** Parts that could not be written, and parts left alone because you edited them. */
  errors: string[];
  edited: string[];
  usd?: number | null;
}

/** Solve all: each exercise goes into its heading as it lands (offerUnit →
 *  the note), then the Overview and the revision sheet. `step` updates the
 *  caller's progress; the AI panel's card and the note's own line both use it. */
export async function solveAll(noteId: string,
                               step: (fn: (s: SolveProgress) => SolveProgress) => void,
                               needs?: Record<string, string[]>): Promise<void> {
  const titles = new Map<string, string>();
  try {
    for (const u of await unitsApi.list(noteId)) titles.set(u.key, u.title);
  } catch { /* titles are only for messages */ }
  const name = (k: string) => titles.get(k) ?? (k === "revision" ? "Revision sheet" : `Part ${k}`);
  try {
    await streamSolve(noteId, needs, async (ev) => {
      if (ev.type === "start") {
        step((s) => ({ ...s, total: ev.keys.length }));
      } else if (ev.type === "unit") {
        const out = await offerUnit({ noteId, key: ev.key, html: ev.html, sourceIds: ev.source_ids });
        step((s) => ({
          ...s, done: s.done + 1,
          edited: out === "edited" ? [...s.edited, name(ev.key)] : s.edited,
          errors: out === "missing" || out === false
            ? [...s.errors, `${name(ev.key)}: its heading is no longer in the note.`]
            : s.errors,
        }));
      } else if (ev.type === "unit_error") {
        step((s) => ({ ...s, errors: [...s.errors, `${name(ev.key)} could not be written: ${ev.content}`] }));
      } else if (ev.type === "finishing") {
        step((s) => ({ ...s, finishing: true }));
      } else if (ev.type === "finish") {
        if (ev.overview) await offerUnit({ noteId, key: "overview", html: ev.overview });
        if (ev.revision && await offerUnit({ noteId, key: "revision", html: ev.revision }) === "filled") {
          // Marked, so the note can tell a sheet that never arrived (Write the revision sheet).
          await unitsApi.patch(noteId, "revision", { state: "written" }).catch(() => {});
        }
      } else if (ev.type === "done") {
        step((s) => ({ ...s, usd: ev.usd }));
      } else if (ev.type === "error") {
        step((s) => ({ ...s, errors: [...s.errors, ev.content] }));
      }
    });
  } catch (e) {
    step((s) => ({ ...s, errors: [...s.errors, e instanceof Error ? e.message : "Solving stopped."] }));
  } finally {
    step((s) => ({ ...s, running: false, finishing: false }));
  }
}

/** Solve all, as a stream of events (POST /notes/{id}/units/solve). */
export async function streamSolve(noteId: string, needs: Record<string, string[]> | undefined,
                                  onEvent: (e: SolveEvent) => void | Promise<void>,
                                  signal?: AbortSignal): Promise<void> {
  const res = await fetch(`${base(noteId)}/solve`, {
    method: "POST", signal, headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ needs: needs ?? {} }),
  });
  if (!res.ok || !res.body) {
    await json(res);
    throw new Error(`Server ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const lines = buf.split("\n");
    buf = lines.pop() ?? "";
    for (const line of lines) {
      if (!line.startsWith("data: ") || line === "data: [DONE]") continue;
      let ev: SolveEvent;
      try { ev = JSON.parse(line.slice(6)); } catch { continue; }
      await onEvent(ev);
    }
  }
}

export const NEEDS_LABEL = "Needs:";

/** The "Needs:" line right under a part's heading, as the student left it:
 *  null when the part has none. */
export function needsOf(block: AnyBlock): string[] | null {
  for (const b of block?.children ?? []) {
    if (b?.type !== "paragraph") continue;
    const text = inlineText(b).trim();
    if (!text.startsWith(NEEDS_LABEL)) continue;
    return text.slice(NEEDS_LABEL.length).split(/[·,;]/).map((x) => x.trim()).filter(Boolean);
  }
  return null;
}


// ---- the revision sheet's rule boxes (Refresh a rule box, phase 2 §2) ---------

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type RBlock = any;

const plainText = (content: RBlock): string => Array.isArray(content)
  ? content.map((c: RBlock) => (typeof c?.text === "string" ? c.text : c?.type === "link" ? plainText(c.content) : "")).join("")
  : "";

/** A rule box's name: the bold run at the start of its first line. */
function boxName(b: RBlock): string {
  const first = Array.isArray(b.content) && b.content.length ? b.content
    : (b.children ?? []).find((c: RBlock) => Array.isArray(c.content) && c.content.length)?.content;
  if (!Array.isArray(first)) return "";
  const bold = first.find((c: RBlock) => typeof c?.text === "string" && c.text.trim() && c.styles?.bold);
  return (bold?.text ?? "").trim() || plainText(first).replace(/\s*\(.*$/, "").trim();
}

/** The rule boxes under the revision sheet's "Rules & formulas", in page order:
 *  callouts between that heading and the next one. The sheet may hold them as its
 *  heading's children or as the blocks after it. */
export function ruleBoxes(doc: RBlock[], sheetHeadingId: string | null | undefined):
    { id: string; name: string; level: string }[] {
  const find = (list: RBlock[]): { list: RBlock[]; at: number } | null => {
    const i = list.findIndex((b) => b.id === sheetHeadingId);
    if (i >= 0) return { list, at: i };
    for (const b of list) { const r = find(b.children ?? []); if (r) return r; }
    return null;
  };
  const here = sheetHeadingId ? find(doc ?? []) : null;
  if (!here) return [];
  const heading = here.list[here.at];
  const after = heading.children?.length ? heading.children : here.list.slice(here.at + 1);
  const out: { id: string; name: string; level: string }[] = [];
  let inRules = false;
  for (const b of after) {
    if (b.type === "heading") {
      const t = plainText(b.content);
      if (Number(b.props?.level) <= 2 && b.id !== sheetHeadingId) break;      // the next section
      inRules = /rules\s*(&|and)\s*formulas/i.test(t);
      const inner = inRules && b.children?.length ? b.children : [];
      for (const c of inner) if (c.type === "callout" && boxName(c)) out.push({ id: c.id, name: boxName(c), level: String(c.props?.calloutType ?? "") });
      continue;
    }
    if (inRules && b.type === "callout" && boxName(b)) out.push({ id: b.id, name: boxName(b), level: String(b.props?.calloutType ?? "") });
  }
  return out;
}


// ---- which open notes have a worksheet plan (for "Add as a question") ---------

const planned = new Set<string>();
const listeners = new Set<() => void>();
/** The note pane says whether its note has a plan; the source viewer reads it. */
export function setHasPlan(noteId: string, has: boolean): void {
  if (planned.has(noteId) === has) return;
  if (has) planned.add(noteId); else planned.delete(noteId);
  listeners.forEach((f) => f());
}
export function hasPlan(noteId: string | null | undefined): boolean {
  return !!noteId && planned.has(noteId);
}
export function onPlansChange(f: () => void): () => void {
  listeners.add(f);
  return () => { listeners.delete(f); };
}
