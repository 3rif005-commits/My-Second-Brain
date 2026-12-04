# One editing layer for every AI change to a note (started 2026-12-04)

Asked for: "make sure the agent and its architecture are generic: it can edit at a high level for all
tasks I ask and future skills, not tied to the current skills only".

## Today: four ways the AI writes into a note

| # | Path | Where | Problem |
|---|---|---|---|
| P1 | Chat note tools (`note.*`, services/agent/note_edit.py → lib/noteRunner.ts) | workspace note pane only | the plain note page (/brain/[id]) can't be edited by the chat |
| P2 | Jobs (`workspace.run_job` → services/workspace/skill_run.py → a draft card) | workspace | a whole draft, applied by hand; outside the change list, undo and checks |
| P3 | Selection skills (components/editor/selectionSkills.tsx, BlockNote xl-ai) | editor menu | another AI path with its own rules and review |
| P4 | Skill-specific writers (guide.write, worksheet.solve) | workspace | code per skill |

## Goal

One layer: every change to a note, from any task or skill, goes through the same operations
(insert, replace, format, text, table, move, wrap, delete, undo) and the same runner, checks and
change list. A new skill is only a SKILL.md: its instructions, and where its result goes.

## Steps

1. **The note tools live in the editor, not in the workspace pane.** A shared hook registers any open
   editor with the chat (lib/noteOps registerNoteOps). The plain note page gets the same editing.
2. **A skill says where its result goes** (`output`: whole note, below the selection, in place of the
   selection, a place the chat picks). The app turns that into note operations; no code per skill.
3. **Move P2 and P3 onto the layer**, one at a time, each checked live with Qwen.
4. **Prove it**: a new skill written only as a SKILL.md, used from the chat on both pages, no code change.

## Progress

| Step | State |
|---|---|
| 1 | done (8ebee3f3): `components/editor/useChatEdits.tsx` is used by the workspace pane and the plain note page; the backend offers the note tools whenever a note is open (current_note_id + note_outline), on any surface. Live 2026-12-04 on /brain/[id] with Qwen: "make the Memory title red and delete the quote" → both done |
| 2 | done (0c1297d8, aa4255a9): `NOTE_PLACES` in engine.py turns a skill's `output` (insert_below, insert_at_cursor, rewrite_selection) into an editing instruction; such skills are listed and loadable whenever a note is open; skill names forgive slips. With a note open, skills come from the list, never guessed from words (59c86533). **Live check pending**: AI Grid was down (connect refused) during the test |
| 3 | done. Whole-page skills (45809d43): run from the chat with a note open, or inserted from their card while the note is open, their page is ONE insert of the editing layer (change list, tint, Undo); `source_ids` ride on the op so the workspace still links sections to their sources. Plans (worksheet map, study-guide chapters) keep their own writers. Editor AI menu (ae74f764's parent): a skill clicked there is asked for in the chat (`skillRequest`), which loads it and edits with the note tools. BlockNote's own items (Improve writing, Fix spelling, Translate, Simplify) still use xl-ai |
| 4 | done (ae74f764): `backend/skills/key-takeaways/SKILL.md`, no code. Live 2026-12-04 on /brain/[id] with Qwen: selected a paragraph → AI menu showed "Key takeaways" → click → chat loaded the skill, added a TIP box "Key takeaways" (4 bullets, key words bold) right below, paragraph untouched |

Live 2026-12-04 (Qwen): "make flashcards from my source" in a workspace → 8 toggles at the end of the note, card
"In …" with Undo; "undo that" → note.undo, note back to its title. AI menu → "Improve Writing" on a misspelled
paragraph (f5ddc7d0) → rewritten in place by the chat, with Undo. The whole AI menu now goes through the chat;
only BlockNote's review buttons (accept/revert) remain for xl-ai runs, which nothing starts any more.

## Seen live, not ours

- Gemini's free embedding quota ran out for the day: every chat outside a workspace shows a red "retrieval
  failed: 429" box (the answer still comes). Worth turning into a quiet line.

## Harder edits, live 2026-12-04 evening (Qwen, plain note page)

| Test | Asked in one message | Result |
|---|---|---|
| 1 | add a table row + move a section + bullets → numbered | all done first try |
| 2 | all headings blue + 2 words bold everywhere + rename + yellow paragraph | all done first try |
| 3 | section into a toggle + warning callout after the table + delete a section + checklist at the end | all done; toggle repeated its title → fixed (5521023a) |
| 4 | change a cell + delete a column + header row blue + rewrite list step 2 | 1st: "All done" with nothing done → claim check fixed (fa508cf9); 2nd: done, but "header" not a row → whole table blue → fixed (0655158d) |
| 5 | "undo the table change only" | only that change undone |
| 6 | sent right after a reload: "header row blue, nothing else" | header row only; also re-coloured the (already blue) headings |

Fixed on the way: Render deploys timed out (FastAPI telemetry crashed /health, e9f2d26e); yellow highlight unreadable
in dark mode; "bold in 15 blocks" when 2 words changed; a message sent while the editor loaded read the note as
empty (fdcb49d9); every numbered list showed "." on open (BlockNote 0.48 bug, fdcb49d9).

Still rough: Qwen sometimes writes a thinking line with a block id in the reply ("The table is [a0a48e0a]…");
"header row" can also be read as "headings".

## Round 2, live 2026-12-04 night (Qwen, a 40-block note)

| Test | Asked in one message | Result |
|---|---|---|
| A | sort a list + merge 2 paragraphs + split one + nest 3 bullets under a new one | 3/4; the sort was done by hand, wrong order → fixed (7874141f), re-run right |
| B | line → Python code block + line → formula + a link + 2 paragraphs in columns | 4/4; the formula's words became italic letters → fixed (555fc557) |
| C | duplicate a section and rename the copy + every bullet green + divider | all done first try |
| D | "undo everything you just did" | 1st: claimed, nothing done → fixed (682b16aa); 2nd: undone by hand, a heading lost → fixed (53f0ecb2); 3rd: one note.undo, all back |
| E | bold + move to the top of a list + make a sub-item + paragraph → red callout | the heading was boxed too → fixed (358d68f2); re-run: all right |

Also fixed: notes to itself with block ids in the reply are taken back; "header row" is not the headings (945e37f8).
