# The agent can make any edit in a note, first try (started 2026-12-03)

Asked for: "boost the edition capabilities of the agent … change block, change colour, delete, add, move,
every combination … loop until it makes any edit efficiently from the first attempt".

## Why edits fail today (read in the code)

| # | Limit | What the student sees |
|---|---|---|
| E1 | Every change rewrites a block's html. A colour or a heading level needs the whole block written again | slow; text, page links, table widths, captions lost; the block gets a new id |
| E2 | One block per call (only `through` for a neighbouring run) | "make all headings blue" = one call per heading |
| E3 | A picture, a live block, a database is a placeholder | caption, size, the code of a diagram can't be changed |
| E4 | Move is "after" only: not before, not into a toggle or a section; no copy; no new order | "put it inside the toggle", "swap these", "sort the list" |
| E5 | Tables are rewritten whole | one cell = the whole table; widths and cell colours lost |
| E6 | No find/replace, no "make this word bold" | every block holding the word rewritten by hand |
| E7 | Not writable or readable at all: columns, to-dos, dividers, block colours, alignment, callout icons, the title | silently lost when read and written back |
| E8 | The note's empty lines, the student's selection and cursor are invisible | "remove the empty lines", "make this red" |
| E9 | Flat headings: deleting or moving a "section" takes only its heading line | the rest stays behind |
| E10 | Undo is written once per kind of change | each new kind of change would need its own |

## Design

1. **The note is a tree; an edit is a function** tree → tree (`frontend/lib/noteTree.ts`), ids kept. Every
   kind of edit × every kind of block is tested without a browser.
2. **The editor is brought to the new tree by the smallest change** (`frontend/lib/noteReconcile.ts`), in one
   step. Undo and redo are the same thing backwards, whatever the edit was.
3. **Tools by intent**, each taking many blocks at once: `note.format` (what it is / looks like), `note.text`
   (find, replace, style words), `note.table`, `note.move` (after / before / inside, copy, new order),
   `note.wrap`, `note.delete`, `note.insert`, `note.replace`, `note.insert_live`, `note.page` (title),
   `note.undo` / redo. Blocks by id, by kind ("all h2"), by section.
4. **What it reads it can write**: to-dos, dividers, columns, block colours, alignment, icons, live code.

## The lab (how it is measured)

`backend/evals/note_edit/`: the real engine, the real tools, the real editor (BlockNote in jsdom,
`frontend/evals/`), a real model. Each case = a note, a student's message, and a check of the note after.
Counted per case: right result, nothing else touched, refused calls, model rounds.

    cd backend && .venv/bin/python -m evals.note_edit.run            # all cases
    cd backend && .venv/bin/python -m evals.note_edit.run colour table   # some

## Progress

| Step | State |
|---|---|
| Lab + baseline on the old tools | |
| Tree edits + reconcile + undo, test matrix | |
| Tools, prompt, outline | |
| Read/write parity | |
| Loop on the lab until all pass | |
| Deploy, live check | |
