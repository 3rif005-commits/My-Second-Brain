# How the AI edits and adds blocks in a note: diagnosis

2026-11-28 · status: **diagnosis, for decision** · asked for after a day of separate
failures that all turned out to be one problem.

## 1. The symptom

Every failure today looked like a different bug; each was "the AI tried to change the note":

| What the user asked | What happened | Immediate cause |
|---|---|---|
| "draw that graph in the first exercise" (chat) | HTML printed as chat text; Insert put it in as text, `*` eaten | chat has no way to make a live block; Markdown pipeline |
| "make an html block and write this code there" (chat) | same, again | same |
| "the diagram is wrong, check it" (block Ask AI) | a right diagram made wrong | the block AI saw no note; told to "change it" |
| same, earlier | "The model returned nothing", then a 2-minute hang | block AI ran as a full chat turn (tools, thread); thinking budget |
| "Insert this block next to Exercise 1" (chat's own offer) | Insert can only replace the note or append at its end | no placement |
| worksheet questions | raw `<span …>` on every grey line | a plan field carried the skill's HTML dialect into plain text |

Fixes landed for each (see git log 2026-11-28), but they are patches on one structural gap:
**there is no single, block-level way for an AI to change a note.**

## 2. The map: seven writers, four dialects

| # | Writer | Entry | Writes as | Placement | Sees the note? | Can make a live block / diagram? | Where it writes | Review / undo |
|---|---|---|---|---|---|---|---|---|
| A | Workspace chat → **Insert** button | `Chat.insertAnswer` → `answerToHtml` → `deliver` | **Markdown** → HTML | **replace whole note, or append at end** (`WorkspaceShell.tsx:489`) | **No** — only the sources' excerpts (`engine.py:360`) | since today: an `html`/`mermaid` fence | the open editor | Undo (if untouched since) |
| B | Chat tools `brain.create_note` / `update_note` | `brain_tools.py:97,115` | tool HTML (`_HTML_HELP`) → `note_html.py` | **whole note replaced** | via `get_note` (JSON) | **No** — `note_html` drops `<script>`/`<style>`, no Mermaid, no inline `$…$` | **the database directly** | none (no versions) |
| C | Source tools (`workspace.insert_*`) | `source_tools.py:373–434` | `[[src:…]]` token in the answer | wherever A puts the answer | — | — | via A | via A |
| D | Editor AI (xl-ai, Ctrl+J) | `editorAI.ts` | BlockNote HTML + **house rules** (inline maths as `<span data-latex>`, "NEVER $…$") | **block-level, by id** | the note window around the cursor | **No** (`skill_html.finish` is backend-only; xl-ai's ops can't create them) | the open editor | accept / reject per change |
| E | A block's Ask AI | `InteractiveBlockCard` → `/agent` interactive | the block's own code | that one block | since today: its part of the note | it *is* one | the open editor | none (Ctrl+Z) |
| F | Skills / jobs (study guide, solve-worksheet) | `skill_run` / `units` | **skill dialect** (`$…$`, Mermaid fences) → `skill_html` | whole draft; units: by heading (`data-unit`) | the sources | yes (`skill_html`) | the open editor (draft apply / fill unit) | Undo, Keep / Back to old |
| G | External MCP / WebMCP clients | brain tools over MCP | as B | as B | as B | as B | the database | none |

**Four HTML dialects** (chat Markdown, tool HTML, editor house rules, skill dialect) and
**four converters** (`answerToHtml`+`parseDraftHtml`+`mermaidToDiagrams` in the browser,
`note_html.py` and `skill_html.py` on the server, xl-ai's own). The same formula, table or
diagram comes out differently depending on which door the AI used.

## 3. Root causes

1. **No block-level operation for the chat.** The chat can answer, or replace a whole note
   (B), or have the student Insert its whole answer (A). It cannot say "add this after the
   Exercise 1 table" or "replace that diagram". The operations that would allow it —
   `editor.insert_block(after_block_id, block)`, `editor.replace_block`, `editor.delete_block`,
   `editor.generate_interactive`, `brain.patch_note` — were designed in May
   (`docs/superpowers/specs/2026-05-18-phase2-three-doors.md` §6.4,
   `2026-05-17-ai-experience-redesign.md`) and never built; their names survive only in
   `permissions.py:42–52`.
2. **The chat is blind to the note it is beside.** In the workspace it gets the *sources'*
   excerpts, not the open note's headings, blocks or ids. It cannot place anything because it
   doesn't know what is there.
3. **Two places hold the note, and the last save wins.** The open editor saves the whole
   document (`NotePane.handleSave`: `PATCH content`, no version check); B and G write the
   database directly. Nothing reloads the editor, so the editor's next autosave overwrites a
   tool's write, or a tool overwrites unsaved typing. The workspace hides this by forbidding
   the chat to write the open note (`engine.py:159,189`) — which is exactly why it can only
   "write it in the reply".
4. **Whole-document granularity everywhere except D and F-units.** `update_note` replaces
   everything ("include the parts you keep"); Insert replaces or appends. A model rewriting a
   whole note to change one line drops or garbles the rest; nothing checks.
5. **One idea, four dialects, four converters.** Each door has its own rules for maths,
   colours, diagrams and live blocks, and its own converter with its own gaps. A skill's
   instruction written for one door breaks another (today: "no code fences" — right for E,
   wrong in the chat, where Markdown then ate the code).
6. **Uneven capabilities, invisible to the model.** Which block types a door can create
   differs (live HTML and diagrams: only F, and E for its own block; inline maths: not B),
   and the model is not told which door it is in or what that door can make — so it
   promises things ("insert this next to Exercise 1") the door can't do.
7. **No read-back.** After a write, nobody checks what landed: an "Unsupported block", code
   turned to text, a formula as `$…$` text, a broken script. The model never sees the result,
   so it can't correct it. (The worksheet's free checks and the circuit check are the only
   exceptions, and they are specific.)
8. **No common review.** D has accept/reject per change, A an Undo that expires once you type,
   F Keep / Back to old, B and G nothing at all (and no version history to recover from).

## 4. What the fix has to be

Not more per-door patches. **One note-operations layer that every AI door uses**:

- **Operations on blocks, by id**: insert after / before, replace, delete, update props, move;
  plus "insert live block" and "insert from source". The whole-note replace stays only for
  creating a note.
- **One dialect in, one converter**: the skill dialect (`$…$`, Mermaid fences, callout divs,
  `html` live blocks) is already the richest; `skill_html` + the editor's parser become the
  only path, on the server and in the browser alike.
- **The model sees an outline of the note with block ids** (headings, the first words of each
  block, tables and diagrams named) — compact, like the editor AI's window — so "after the
  Exercise 1 table" resolves to an id.
- **Executed where the note lives**: in the open editor when it is open (operations streamed
  to the client, as the May design said), on the server with a version check when it is not;
  never two writers on one copy.
- **Proposed, not imposed**: every operation shows as a suggestion in the note (insert /
  replace highlighted) with Accept / Reject — the same review for the chat, skills and tools.
- **Read back and checked**: after applying, the result is re-read; unparsed HTML, a script
  that throws, a formula that doesn't compile, a circuit that's wrong, go back to the model
  once with what's wrong (as the worksheet repair pass does).
- **Each door tells the model what it can do** (a short capability list), so it stops
  promising placements the door can't make.

## 5. Decisions needed before a plan

1. **Execution**: operations applied in the open editor (client-side, streamed; the May
   design) — recommended — or written on the server with version checks and an editor reload.
2. **Review**: every AI change to an existing note proposed with Accept / Reject
   (recommended), or applied at once with Undo.
3. **Dialect**: the skill dialect as the one dialect for all doors (recommended), or the
   editor AI's house HTML.
4. **Editor AI (Ctrl+J)**: keep xl-ai for selected-text edits and route everything else
   through the new layer (recommended), or move it onto the layer too.
5. **Order**: chat in the workspace first (today's failures), then the brain tools / MCP,
   then the editor AI.

## 6. Follow-up: the Exercise Series 01 run (2026-11-28/29)

Traced in the note, the plan rows and the server log:

| Seen | Cause | Status |
|---|---|---|
| Revision sheet missing after Solve all | the Overview's and the sheet's whole-note saves, ms apart, landed out of order (the pane sent parallel PATCHes; the note page's saver didn't) | fixed: one save at a time (`lib/orderedSave.ts`); **Write the revision sheet** restores a missing one — done on this note |
| "Not solved yet" on Ex. 3–4 in the copied note | the copy was taken while Solve all was running; the note has them | not a bug |
| `$\zeta < 1$`, `$L < t_{28}$` left as text | the converter read `< 1$ …</p` as a tag | fixed |
| "Wait, … Why did I think 99.8?" in a solution; band kept 99.8 s | the model's self-talk; no check saw it | flagged and repaired now |
| graph request ended with no graph | 5 rounds spent (`look_at` ×3 on one figure) | repeats skipped; 8 rounds |
| chat printed code / used Insert, no note tools | that tab predated the note tools | "A new version is ready — Reload" |
| two worksheets in one note | the second `/solve-worksheet` replaced the plan and appended a whole new page; the first copy stays as text with no marks | fixed: a second map keeps the plan and adds only missing exercises, before the revision sheet (`start over` replaces it); checked live — nothing added, no third copy |
| Exercise 2 solved in the chat, with a guessed Broïda coefficient (−1.9; the sheet's is −1.8) | the chat answers from excerpts (truncated, and words-only while the embedding quota is out) and doesn't hand solving to the worksheet engine | fixed: the chat sees the plan and hands parts to the note (`worksheet.solve`); checked live — "redo exercise 1 (c)" rewrote it in the note, ζ ≈ 0.450, Keep / Back |
| ζ ≈ 0.456 in one solve, 0.450 in the other | arithmetic slips; only the AI check compares | use Check all with AI |
| `/solve-worksheet` failed 3× with "Invalid \escape" | LaTeX (`\zeta`) in the map's JSON; `\frac`, `\theta` silently corrupted | fixed: LaTeX-safe JSON reading |
