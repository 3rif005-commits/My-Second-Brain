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
| 1 | in progress |
| 2 | |
| 3 | |
| 4 | |
