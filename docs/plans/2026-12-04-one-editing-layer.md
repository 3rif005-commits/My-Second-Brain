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
