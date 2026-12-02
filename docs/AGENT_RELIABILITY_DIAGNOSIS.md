# Why the chat agent feels unreliable: diagnosis and rebuild (2026-12-02)

Asked for after the VHDL study-guide chat (note `7eb9df4c…`, 47 messages, Qwen3.8-27B on AI
Grid). Traced in the code, in the saved note / plan / thread, and by repeating the same kind
of session live on two other lectures (throwaway notes `SB-TEST A/B`).

## 1. What goes wrong, and why

| # | What the student sees | Real cause | Proof |
|---|---|---|---|
| R1 | Nothing happens, no message ("nothing chages", "it does not work") | The AI service drops the connection. The error has **empty text**, so the panel shows nothing. No retry, no second model. An empty answer also counts as a finished turn. | Live: 2 of 4 turns ended `error ""` after ~45 s (15 s connect timeout × 3). In the VHDL thread, 5 student messages have no reply at all. |
| R2 | Chapters written in the wrong format | `study-guide` is marked `surfaces: [workspace]`, so `skill.load` **refuses it in the chat** ("load · denied"). The model then loads `note-author` (another format) or even `flashcards`. | `engine.py` skill.load; transcript |
| R3 | "Go ahead with chapter two" is hand-written | The chat has **no tool that writes a guide chapter**; the guide's writer is only behind the buttons. Worksheets have one (`worksheet.solve`). The plan is not even shown to the model. | `_routed_turn`: "a study guide's plan is not a worksheet" |
| R4 | The plan disappears | Asking again made the model run the study-guide job; `save_plan` **deletes the old plan** without asking. | VHDL note: 2 chapters planned, both not in the note; the 3 real ones are unbound |
| R5 | Buttons outside the chat; when one fails nobody knows | Write / Validate run in the note; `writeNext().catch(() => {})` swallows the error; the chat card says "Writing chapter 1…" for ever; the model never hears about it. | `NotePane.tsx` |
| R6 | "replace ok", but nothing changed | The server answers "ok" **before** the browser applied the change. If it fails there, the model never knows. New blocks' ids are never given back, so the next edit in the same turn aims blind. | `note_tools.execute`, `Chat.tsx note_op` |
| R7 | It can't match an existing style ("should be a quote / a toggle") | The model sees 110 characters per block: no callout type, no "is a toggle", no colours. There is no tool to **read** a section of the open note. | `render_outline` |
| R8 | 6 × "0 elements", "text extraction didn't work" | Slides have no text *elements* (each slide is one "table"). The text exists in the chunks, but no tool reads pages 9–14; search gives 5 passages. | element counts of the VHDL deck |
| R9 | Says it did it, did nothing | Past replies are replayed as one block of narration ("Let me… Now… Done") without the calls, so the model **copies the narration**. The correction is sent once, as words. | 5 of 5 unbacked turns have that shape |
| R10 | "Say continue" | 10 tool calls and 8 rounds per message; 2,048 tokens per round for models that don't think. | `engine.py` |
| R11 | Figures need a click on Insert, which adds the **whole answer** at the end | A source token only works in the reply, not inside a note change. | live: "put the figure of page 2 after…" |
| R12 | `[4]` printed in the note | Citation markers are kept in note text. | live |
| R13 | Tools first, then one lump of text | The panel puts every tool chip above the text. | `Chat.tsx insertBefore` |
| R14 | The model doesn't know a job ran | Job cards are not in the history it gets. | live: after `/study-guide`, 1 message of history |
| R15 | Server down (503) | Two PDFs read at the same time on 512 MB. | live, attaching two sources |
| R16 | Keep / Undo under every change | Each change asks for a click. | — |

## 2. The rebuild

**Rule 1 — everything in the chat.** A guide or a worksheet is driven by talking. The note
shows the result and passive marks, no step buttons. Suggested next steps appear under the
reply and are ordinary messages ("Write chapter 2"), so the agent is always in the loop.

**Rule 2 — the agent sees what it did.** Every change is applied in the open note *first*;
the browser answers (done / failed and why / new block ids) and only then does the model
continue. Same for a chapter being written: the tool returns when it is in the note, with its
checks.

**Rule 3 — never silent.** A live status line; retries in view; another model if one does not
answer; every turn ends with words.

| Step | Fixes | What |
|---|---|---|
| A | R1 | Error text never empty; connect retry with status; fall back to the next allowed model; a stream cut mid-answer is asked again; empty answers asked for, then said |
| B | R6 | Back channel: `POST /agent/ack`; `note.*` waits for the browser; outline refreshed in the turn |
| C | R3 R4 R5 | `guide.write` (next / n / all, with a note), plan shown to the model, re-plan refused unless asked, skeleton put back when missing, hand-writing a planned chapter refused; worksheet.solve waits the same way and takes "all" |
| D | R2 | `skill.load` reads job skills too |
| E | R7 R8 R11 R12 | `note.read`, `note.move`, `note.undo`, `workspace.read_pages`; tokens inside note html; outline with callout type / toggles / colours; citation markers removed |
| F | R9 | History = final replies only + receipts; a claim without a call is retried with a forced call (with a "nothing to change" way out); an announced step left undone is sent back |
| G | R10 | 40 calls / 24 rounds, spend limit still applies; 8k tokens a round |
| H | R13 R14 R16 | Text and steps in order; readable step labels; jobs in the history; changes are kept by going on, Undo stays |
| I | R15 | Sources are read one at a time |

Progress and live results: section 3 (below), filled as each step is checked.

## 3. Progress

Steps A to I are built, deployed and checked live on 2026-12-02 (commits `7b2cd74e` to
`630155b6`), in the user's Chrome on the deployed site, with three throwaway notes: the step
response lecture (PDF), the ESD lecture 5 slides (FPGA / VHDL), and a worksheet of 3 exercises.

### What passed live

| Situation | Result |
|---|---|
| "Put the figure of page 2 after the first paragraph, and make the 63.2 % sentence a red quote" (failed before) | done in 28 s, no click |
| A tap on "Write chapter 1" | written by the guide's writer, checks reported |
| "Write all the chapters that are left", then a second message typed while it works | 3 chapters written, the message waited its turn |
| "Make me a study guide of this lecture" | plan, then 4 chapters, in one message (past the time limit it carried on by itself) |
| Undo, then move a figure | done, right order |
| "What is on page 5, and on page 40?" | page 5 explained; page 40 does not exist, and it says so |
| "Add only the formulas that are really missing" | checked 4 places, found none missing, changed nothing |
| "Why are some pictures black? Fix them" | found the real cause with its tools |
| Worksheet: solve 1; "solve exercise 7"; solve 2 and 3, check all, table | all right; no Exercise 7, said so; corrected the 2 answers its check differed on |
| "You deleted exercise 3!" (false) | looked, said it is still there, changed nothing |
| Restore a part; Stop; French, six formats in one message | all right |
| The server restarting in the middle of an answer | said so, with Try again, which worked |

### What the live tests found, and the fix

| # | Found | Fix |
|---|---|---|
| L1 | The AI read a callout as an empty box with its content after it, and wrote that form back | `lib/writableHtml.ts`: what it reads is what it writes; a picture is `data-keep` |
| L2 | A formula meant to be added replaced a figure; one line changed cost the section; a quote became a plain line | `_keep_special`, `_keep_the_rest` (`shorten`), `_same_type` |
| L3 | After an undo it described the wrong state; after writing a chapter it used old ids | `back_in_the_note`, `now_in_the_note` |
| L4 | A write longer than one message: "all four are written" (false), and chapter 4 started twice | the reply waits for that very run (`continue_turn.do`, `resume`); the page joins a part being written |
| L5 | "Make me a study guide" in words: read the instructions, wrote it by hand in a NEW note | `_job_not_by_hand`, `_NEW_NOTE` |
| L6 | It could not know which pictures were black | the page looks at its pictures; BLANK / DOES NOT LOAD in the outline; `replace` on the source tools; the guide skips a blank crop |
| L7 | Most messages waited 5 to 16 s: AI Grid drops about 3 new connections in 4 | the stream is read to its end so the connection is reused, kept 4 min; `services/ai/connect.py` starts one more try every second |
| L8 | "solve 2" rewrote Exercise 1 (b): "2" was found in the title "2. Time constant" | a number is an exercise or a chapter, or nothing |
| L9 | "yes" was answered by copying the app's own line about a job | that line is an app note, never the assistant's words |
| L10 | Mine, found by the full test run: the L5 guard used a name that was not set yet, so a workspace reply that loaded a skill crashed (live for about 2 hours on 2026-12-02; checked fixed live after). It also blocked the second try it offered | the plan is read from the open note; the second try is allowed; a test goes through the whole loop |

### Known limits

- A source read before 2026-12-02 keeps its black pictures until it is read again; reading it
  again heals the notes that use them (checked: 19 of 19 pictures fine after).
- Which half of the connection AI Grid drops is not known; the chat says "it answered, then the
  secure connection timed out" when it is the second half.
- A push restarts the free server: an answer being written at that moment is lost (and said so).
