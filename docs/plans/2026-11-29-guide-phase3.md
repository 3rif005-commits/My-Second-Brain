# Phase 3: the study guide on the worksheet's engine (map → write → check → fix)

2026-11-29 · status: **plan, for decision** (`docs/INTERACTIVE_NOTES_DESIGN.md` §6 Phase 3:
"Each phase gets its own plan file before any code is written"). Phases 1–2: the worksheet
(`2026-11-24-units-phase1.md`, `2026-11-28-units-phase2.md`).

## 1. Where the guide is today

- **One source:** one call writes the whole guide (`synthesis.py`).
- **Several sources:** `chaptered.py` plans chapters (pages per chapter), writes each chapter
  in parallel with the study-guide prompt **unchanged** plus a short engine note, and joins
  them (E9: 1.69–2.72 guide chars per source char, against 1.19–1.96 for one call).
- **After it:** `guide_check.py` counts depth per source and form problems (title, Overview
  boxes, page links), with no model. It shows on the result card and offers "write it again
  chapter by chapter". Nothing in the note is marked, nothing is checked per chapter, and the
  only fix is a whole new guide.

The worksheet has had, since Phase 1–2: a plan the student sees first; each part landing in
its own heading; marks with free checks; Redo / Redo with a note with Keep / Back to old; and
the AI check. Phase 3 gives the guide the same loop.

## 2. The loop for a guide

1. **Map.** The chapter plan (`chaptered.plan`, existing) is saved as units: `note_units`
   rows with `skill = "study-guide"`, one per chapter. Each row keeps its title, what it
   covers, and its pages per source. Its skeleton goes into the note: an `<h2 data-unit>` per
   chapter, a grey "covers …" line, page pills, and "Not written yet." Nothing is written yet.
2. **Write all.** One call per chapter, in parallel (`chaptered._write_chapter`, existing).
   Each chapter lands in its heading as it arrives, as worksheet exercises do. After a
   chapter lands, its `<h3>` sections become sub-units, bound by heading order, so each one
   can be redone.
3. **Check, free, per chapter.** The same form checks as `guide_check`, per chapter: an
   Overview box, page links that point somewhere, and depth for its own pages (thin below
   1.0 on slide-like pages). Plus a **coverage check**: each table and formula the PDF reader
   found on the chapter's pages (`resource_elements`) must appear in the chapter, matched by
   cell text or LaTeX. Anything missing marks the chapter `!`. The source viewer then marks
   that page: "this page's table / formula isn't in the note".
4. **Fix.** Redo / Redo with a note, per chapter, section or concept, with Keep / Back to
   old. These use the same marks and menu as the worksheet (`UnitMarks`), and the same
   version store. A Redo is the chapter call again, with only that unit's pages and an
   engine note: "rewrite only this section; the rest of the chapter is …".

The study-guide instructions (`skills/study-guide/SKILL.md`) are **not touched**. Every call
is today's prompt plus an engine note, as `chaptered.py` already does.

## 3. Milestones

| # | What | Done when |
|---|---|---|
| M1 | Map → skeleton: chapter units saved and bound; marks show "not written"; **Write all** on the progress line | a 3-lecture note shows its chapters before anything is written |
| M2 | Write all → chapters land one by one; sections bound as sub-units | the joined result equals today's chaptered guide (same calls, same prompt) |
| M3 | Free per-chapter checks + coverage marks in the note and the viewer | a chapter that drops a page's table is marked, and its page is marked in the viewer |
| M4 | Redo per chapter / section / concept, with a note; Keep / Back | redoing one section leaves every other block untouched |
| M5 | Quality gate (below) and a live run on a real lecture note | median of 3 at or above the floors; live run notes written up here |

## 4. Quality gate

Each milestone that changes what a model is asked to do (M2 for a single source, M4) runs
`evals/quality_guard.py`. That is the median of 3 runs against the approved ML Lecture 10
note, about $0.16. It must reach each floor (70 %) before it ships. A fail is fixed in the
engine, never by editing the study-guide instructions.

## 5. Cost

- Multi-source guides: unchanged. It is the same calls as today, plus no-cost saves.
- Single source, if it goes through the loop (decision 1): one plan call (~4k output) plus
  one call per chapter. Without a prompt cache that is about 1.5–2× today, with E9's
  measured depth gain. The price is shown before **Write all**, as for a worksheet.
- A Redo: one chapter or section call, a few percent of a guide.

## 6. What is reused

`note_units` (no migration: `skill` already exists), `useNoteUnits` (fill, redo, keep,
back), `UnitMarks`, `units.bind_blocks`, `chaptered.plan` / `_write_chapter`, `guide_check`,
`resource_elements` (tables, formulas, now also vector figures), `passageMarks` for viewer
marks.

## 7. Decisions needed before M1

1. **Single-source guides**: through the loop too (recommended, only if M5's guard passes; E9
   measured more depth chapter by chapter), or the loop only for several sources.
2. **Pause after the map** with one **Write all** click (recommended, as for worksheets: a
   wrong chapter split is cheap to fix before writing), or write straight on.
3. **Sub-units**: chapters planned, sections bound after writing (recommended: no change to
   the planner's instructions), or sections planned in the map. That would mean changing
   `skills/study-guide/reference/chapter-plan.md` — is that file yours, like SKILL.md, or the
   engine's?
4. **AI check for guides**: coverage and form checks by code only (recommended for Phase 3),
   or also a model's "second reading" of each chapter against its pages (≈ one call per
   chapter).
5. **Viewer page marks** for missing tables and formulas: on by default (recommended), or
   behind a toggle.
