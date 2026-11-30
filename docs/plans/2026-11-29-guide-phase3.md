# Phase 3: the study guide on the worksheet's engine (map → write → check → fix)

2026-11-29 · status: **decided 2026-11-30 (all five as recommended); building** (`docs/INTERACTIVE_NOTES_DESIGN.md` §6 Phase 3:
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

**Decided 2026-11-30:** all five as recommended — (1) one source through the loop too, only
once M5's guard passes (until then a single source keeps today's one call); (2) pause after
the map, **Write all** writes; (3) chapters planned, sections bound after writing, the
planner's file untouched; (4) checks by code only; (5) viewer page marks on.

## 8. How it is built (notes for the next reader)

- `services/workspace/guide_units.py`: map (saves `note_units` rows, `skill = "study-guide"`;
  a chapter's pages per source in `rules`, what the coverage check misses in `needs`), the
  Write-all stream, the free checks, Redo of a chapter or a section, and re-binding sections
  after Back to old. `units.py` hands a guide plan to it at each entry point.
- A chapter in the note is a **section** of blocks (plain `<h2>` and the blocks under it), not
  a toggle with children, so the note fills, redoes and restores it with the editor's
  section calls. Page links (`data-anchor` on each `<h3>`) are pinned on every landing.
- A note holds one plan (`UNIQUE (note_id, key)`): a note with a worksheet plan keeps the
  one-call guide.
- Concept-level Redo (`<h5>`) is not built: chapter and section only.

## 9. M5: the quality gate (2026-11-30)

`python -m evals.quality_guard --generate --chapters` (new flag: the loop's own writing path —
the chapter plan, then one call per chapter with the prompt unchanged, joined under one title),
Lecture 10 alone, Haiku 4.5, 3 runs, $0.255:

| | approved | median | floor |
|---|---|---|---|
| chapters / sections | 3 / 9 | 5 / 17 | 3 / 7 |
| toggles with body | 27 | 39 | 19 |
| callouts / kinds | 24 / 8 | 34 / 8 | 17 / 6 |
| tables / rows | 6 / 27 | 6 / 28 | 5 / 19 |
| math | 15 | 18 | 11 |
| text | 17,166 | 28,463 | 12,017 |
| concepts | 17 | 17 | 17 |

**PASS** on every dimension → `STUDY_GUIDE_LOOP_ALL` on by default (decision 1): a single
lecture goes through map → Write all too. Reports in `backend/evals/reports/quality-guard-20261130-22*.html`.
Cost per single-lecture guide ≈ $0.07–0.10 (one call was ≈ $0.055).
