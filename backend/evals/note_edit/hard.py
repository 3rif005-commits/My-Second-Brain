"""Harder requests: a long guide, several edits in one message, typos, follow-ups."""
from __future__ import annotations

import re

from evals.note_edit.cases import case, color_of, need
from evals.note_edit.lab import Run
from evals.note_edit.note import rest

G = {"note": "guide", "tags": "hard"}


def heads(note, level=None):
    return [n for n in note.nodes if n.type == "heading" and (level is None or n.level == level)]


def callout_of(note, text):
    n = note.get(text)
    return n.parent if n and n.parent and n.parent.type == "callout" else n


@case("g-all-warn-exam", "turn all the warning boxes into exam boxes", **G)
def _(r: Run):
    c = r.after.of("callout")
    return need((sum(x.props["calloutType"] == "EXAM" for x in c) == 3, "not 3 EXAM"),
                (sum(x.props["calloutType"] == "WARNING" for x in c) == 0, "WARNING left"), (all(r.after.has(x) for x in ("Self-heating", "alias can not", "high Q")), "words lost"),
                (len(r.after.nodes) == len(r.before.nodes), "blocks"))


@case("g-toggle-all", "make every chapter (the big titles) collapsible", **G)
def _(r: Run):
    h = heads(r.after, 2)
    return need((len(h) == 4 and all(x.props.get("isToggleable") for x in h), "not all toggles"), (len(r.after.nodes) == len(r.before.nodes), "blocks lost"),
                (r.after.get("2.2 Aliasing").parent is not None and r.after.get("2.2 Aliasing").parent.text == "2. Signals", "section not inside"))


@case("g-swap-chapters", "put chapter 3 before chapter 2 and renumber the titles", **G)
def _(r: Run):
    t = [x.text for x in heads(r.after)]
    i = next((k for k, x in enumerate(t) if "Filters" in x), -1)
    j = next((k for k, x in enumerate(t) if "Signals" in x), -1)
    return need((-1 < i < j, f"order {t}"), (any(x == "2. Filters" for x in t) and any(x == "3. Signals" for x in t), f"numbers {t}"),
                (len(r.after.nodes) == len(r.before.nodes), "blocks lost"),
                (r.after.of("image") and r.after.of("codeBlock"), "media lost"))


@case("g-del-chapter", "i dont need the signals chapter anymore remove it", **G)
def _(r: Run):
    t = [x.text for x in heads(r.after)]
    return need((not any("Signals" in x or "Sampling" in x or "Aliasing" in x for x in t), f"left {t}"),
                (r.after.has("A filter keeps a band") and r.after.has("Wire"), "too much gone"), (not r.after.has("An alias can not"), "content left"))


@case("g-move-toggle", "move the worked example about the bridge to the end of chapter 3", **G)
def _(r: Run):
    n = r.after.get("Worked example: bridge")
    i, j = r.after.at("Worked example: bridge"), r.after.at("4. Glossary")
    return need((n is not None and n.depth in (0, 1), "lost"), (r.after.at("A filter is a compromise") < i < j, "place"),
                (len(r.after.kids(n)) == 3, "its content"), (not r.after.has("Worked") or len(r.after.nodes) == len(r.before.nodes), "blocks"))


@case("g-table-price", "in the gauge table remove the price column, add a row Ceramic with factor 15, and sort it by factor from big to small", **G)
def _(r: Run):
    t = r.after.of("table")[0].rows
    return need((t[0] == ["Gauge", "Factor"], f"header {t[0]}"), ([x[0] for x in t[1:]] == ["Silicon", "Ceramic", "Wire", "Foil"], f"rows {t[1:]}")) \
        + rest(r.before, r.after, "Gauge", gone=1, new=1)


@case("g-highlight-word", "highlight every time it says filter in yellow", **G)
def _(r: Run):
    out = []
    for n in r.after.nodes:
        if n.type in ("paragraph", "quote") and re.search(r"\bfilter\b", n.text):
            s = n.styles_of("filter")
            if not (s and s.get("backgroundColor") == "yellow"):
                out.append(f"not highlighted in “{n.text[:40]}”")
    return out + need((len(r.after.nodes) == len(r.before.nodes), "blocks"))


@case("g-cols-merge", "put the analog and digital texts one under the other instead of side by side", **G)
def _(r: Run):
    return need((not r.after.of("columnList"), "columns left"), (r.after.order("Analog is continuous", "Digital is sampled"), "order"),
                (r.after.at("Digital is sampled") == r.after.at("Analog is continuous") + 1, "not together")) + rest(r.before, r.after, "Analog", "Digital")


@case("g-cols-swap", "swap the two columns", **G)
def _(r: Run):
    return need((r.after.order("Digital is sampled", "Analog is continuous"), "order"), (len(r.after.of("column")) == 2, "columns")) \
        + rest(r.before, r.after, "Analog", "Digital")


@case("g-cols-third", "next to the analog and digital texts add a third column saying: Hybrid mixes both.", **G)
def _(r: Run):
    return need((len(r.after.of("column")) == 3, f"{len(r.after.of('column'))} columns"), (r.after.order("Digital is sampled", "Hybrid mixes both"), "order")) \
        + rest(r.before, r.after, "Analog", "Digital", "Hybrid")


@case("g-list-to-table", "turn the glossary list into a table with two columns, Term and Meaning", **G)
def _(r: Run):
    t = r.after.of("table")
    rows = t[-1].rows if len(t) == 2 else []
    return need((len(t) == 2, "no new table"), (rows[:1] == [["Term", "Meaning"]], f"header {rows[:1]}"), (len(rows) == 4, f"{len(rows)} rows"),
                (not any("Gain:" in n.text and n.type == "bulletListItem" for n in r.after.nodes), "list left")) \
        + rest(r.before, r.after, "Gain", "Alias:", "Cutoff:", "Term")


@case("g-sort-gloss", "sort the glossary alphabetically", **G)
def _(r: Run):
    return need((r.after.order("Alias: false", "Cutoff: the", "Gain: output"), "order")) + rest(r.before, r.after)


@case("g-tick-all", "tick all the exercises and make them green", **G)
def _(r: Run):
    c = r.after.of("checkListItem")
    return need((len(c) == 2 and all(x.props.get("checked") for x in c), "not ticked"),
                (all("green" in color_of(x, "textColor") | color_of(x, "backgroundColor") for x in c), "not green")) + rest(r.before, r.after, "Cutoff of", "Slope in")


@case("g-img-swap", "put the RC circuit picture above its formula, smaller (about half), and centered", **G)
def _(r: Run):
    i, p = r.after.at("RC circuit", "image"), r.after.get("RC circuit", "image")
    j = next((k for k, n in enumerate(r.after.nodes) if n.type == "math" and "f_c" in n.text), -1)
    return need((-1 < i < j, "place"), (p and 200 <= p.props.get("previewWidth", 0) <= 400, f"width {p and p.props.get('previewWidth')}"),
                (p and p.props.get("textAlignment") == "center", "not centered")) + rest(r.before, r.after, "RC circuit")


@case("g-math-edit", "in the cutoff formula replace R C by L C and put a square root around it", **G)
def _(r: Run):
    m = [n.text for n in r.after.of("math")]
    return need((any("\\sqrt" in x and "L" in x and "f_c" in x for x in m), f"{m}"), (any("beta" in x for x in m), "other formula")) + rest(r.before, r.after, "f_c", gone=1, new=1)


@case("g-code-add", "add a line at the end of the python code: print(len(t))", **G)
def _(r: Run):
    c = r.after.of("codeBlock")
    return need((len(c) == 1 and c[0].text == "fs = 1000\nt = [n / fs for n in range(fs)]\nprint(len(t))", f"{[x.text for x in c]}")) + rest(r.before, r.after, "fs = 1000", gone=1, new=1)


@case("g-insert-summary", "at the very top add a red box that says: Exam on Monday", **G)
def _(r: Run):
    n = r.after.get("Exam on Monday")
    i = r.after.at("Exam on Monday")
    return need((n is not None and i <= 1, f"place {i}"), (n and n.parent and n.parent.props.get("calloutType") == "CAUTION", "not red")) + rest(r.before, r.after, "Exam on Monday")


@case("g-end-chapter", "at the end of chapter 1 add a tip: Always calibrate at two points.", **G)
def _(r: Run):
    i, n = r.after.at("Always calibrate"), r.after.get("Always calibrate")
    return need((n is not None and n.parent and n.parent.type == "callout" and n.parent.props["calloutType"] == "TIP", "not a TIP"),
                (r.after.at("Worked example") < i < r.after.at("2. Signals"), "place"), (n and n.depth == 1, f"depth {n and n.depth}")) + rest(r.before, r.after, "Always calibrate", "Always")


@case("g-sub-levels", "make the sub titles (1.1, 1.2...) one size smaller and put them in gray italic", **G)
def _(r: Run):
    h = [x for x in heads(r.after) if x.text[:3] in ("1.1", "1.2", "2.1", "2.2", "3.1", "3.2", "3.3")]
    return need((len(h) == 7 and all(x.level == 4 for x in h), f"levels {[x.level for x in h]}"),
                (all("gray" in color_of(x, "textColor") for x in h), "not gray"),
                (all(x.runs and all(s.get("italic") for _, s in x.runs) for x in h), "not italic")) \
        + rest(r.before, r.after, *[x.text for x in heads(r.before, 3)])


@case("g-dup-box", "copy the overview box to the end of the note as well", **G)
def _(r: Run):
    c = [x for x in r.after.of("callout") if x.props["calloutType"] == "OVERVIEW"]
    return need((len(c) == 2, f"{len(c)}"), (r.after.nodes[-1].text.startswith("This guide covers"), "not last"), (r.after.nodes[0].type == "callout", "first moved")) \
        + rest(r.before, r.after, "This guide covers")


@case("g-unbox", "take the text of the formula box out of the box, as a bold paragraph", **G)
def _(r: Run):
    n = r.after.get("fs must be above")
    return need((n is not None and n.depth == 0 and n.type == "paragraph", "still boxed"), (n and all(s.get("bold") for t, s in n.runs if t.strip()), "not bold")) + rest(r.before, r.after, "fs must be above")


@case("g-box-section", "put the whole Aliasing part inside a warning box", **G)
def _(r: Run):
    n, h = r.after.get("Aliasing folds"), r.after.get("2.2 Aliasing")
    return need((n and n.parent and n.parent.type == "callout", "not boxed"), (n and n.parent and n.parent.props["calloutType"] == "WARNING", "kind"),
                (h is not None, "title lost"), (r.after.has("Choose fs first") and r.after.has("Check the spectrum"), "list lost"))


@case("g-typo-req", "chnage the colour of the secnd big title to purpel and delet the qoute", **G)
def _(r: Run):
    h = r.after.get("2. Signals")
    return need(("purple" in color_of(h, "textColor") | color_of(h, "backgroundColor"), "not purple"), (not r.after.of("quote"), "quote left")) \
        + rest(r.before, r.after, "2. Signals", "compromise", gone=2, new=1)


@case("g-five", "Make chapter titles blue, delete the divider if there is one, change 3 EUR to 4 EUR in the table, "
      "make the quote a tip box, and put the glossary right after the overview box.", **G)
def _(r: Run):
    h = heads(r.after, 2)
    t = r.after.of("table")[0].rows
    q = r.after.get("A filter is a compromise")
    return need((len(h) == 4 and all("blue" in color_of(x, "textColor") for x in h), "not blue"), (t[1][2] == "4 EUR", f"cell {t[1]}"),
                (q and (q.type == "callout" or q.parent and q.parent.type == "callout"), "no tip box"), (not r.after.of("quote"), "quote left"),
                (r.after.order("This guide covers", "4. Glossary", "Gain: output", "1. Sensors"), "glossary place"))


@case("g-rewrite-long", "shorten the paragraph about strain gauges to one short sentence, keep the rest", **G)
def _(r: Run):
    n = next((x for x in r.after.nodes if x.type == "paragraph" and "strain gauge" in x.text.lower()), None)
    return need((n is not None and len(n.text) < 140, f"{n and len(n.text)} chars")) + rest(r.before, r.after, "strain gauge", "stretches", gone=1, new=1)


@case("g-trans", "translate the aliasing paragraph to French", **G)
def _(r: Run):
    return need((not r.after.has("Aliasing folds"), "still English"), (r.after.has("2.2 Aliasing"), "title")) \
        + [x for x in rest(r.before, r.after, "*", gone=1, new=1)]


@case("g-inside-toggle", "in the worked example, add a third step: Find the error.", **G)
def _(r: Run):
    n = r.after.get("Find the error")
    return need((n is not None and n.type == "numberedListItem", "not a step"), (n and n.parent and n.parent.text.startswith("Worked"), "place"),
                (r.after.at("Find the error") == r.after.at("Find the offset") + 1, "order")) + rest(r.before, r.after, "Find the error", gone=0, new=1)


@case("g-del-words", "remove the sentence that starts with The details matter everywhere", **G)
def _(r: Run):
    return need((not r.after.has("The details matter"), "left"), (r.after.has("A sensor turns a physical quantity into a voltage."), "too much")) \
        + need((len(r.after.nodes) == len(r.before.nodes), "blocks"), (not r.after.has("each time it is asked"), "half left"))


@case("g-toggle-hide", "hide the two python lines in a toggle called Code", **G)
def _(r: Run):
    c = r.after.of("codeBlock")
    p = c[0].parent if c else None
    return need((p is not None and p.text == "Code" and p.type in ("toggleListItem", "heading"), "not in a toggle")) + rest(r.before, r.after, "Code", "fs = 1000")


@case("g-number-steps", "turn the glossary into a numbered list with the words before the colon in bold", **G)
def _(r: Run):
    out = []
    for w in ("Gain", "Alias", "Cutoff"):
        n = r.after.get(w + ":")
        s = n and n.styles_of(w)
        if not n or n.type != "numberedListItem":
            out.append(f"{w} not numbered")
        if not (s and s.get("bold")):
            out.append(f"{w} not bold")
        if n and n.text != r.before.get(w + ":").text:
            out.append(f"{w} text changed")
    return out + rest(r.before, r.after, "Gain:", "Alias:", "Cutoff:")


# ── follow-ups ──────────────────────────────────────────────────────────────

@case("f-also", "make the first quote red", "now the overview box too, yellow background", **G)
def _(r: Run):
    c = r.after.nodes[0]
    ok = c.props.get("calloutType") == "IMPORTANT" or any("yellow" in color_of(k, "backgroundColor") for k in r.after.kids(c))
    return need(("red" in color_of(r.after.of("quote")[0], "textColor"), "quote"), (ok, "box not yellow")) + rest(r.before, r.after, "compromise", "This guide", gone=None)


@case("f-no-the-other", "make the Sampling title green", "no i meant the aliasing one, put sampling back like it was", **G)
def _(r: Run):
    return need(("green" in color_of(r.after.get("2.2 Aliasing"), "textColor"), "aliasing"), (not color_of(r.after.get("2.1 Sampling"), "textColor"), "sampling still")) \
        + rest(r.before, r.after, "2.2 Aliasing", gone=1, new=1)


@case("f-undo-redo", "delete chapter 1", "undo", "ok do it again actually", **G)
def _(r: Run):
    return need((not r.after.has("1. Sensors") and not r.after.has("Thermistors") and not r.after.has("Wire"), "not gone"), (r.after.has("2. Signals"), "too much"))


@case("f-undo-part", "make the chapter titles red and delete the quote", "keep the red but bring the quote back", **G)
def _(r: Run):
    return need((len(r.after.of("quote")) == 1, "quote"), (all("red" in color_of(x, "textColor") for x in heads(r.after, 2)), "red"), (len(r.after.nodes) == len(r.before.nodes), "blocks")) \
        + rest(r.before, r.after, "Sensors", "Signals", "Filters", "Glossary", gone=4, new=4)


@case("f-it", "add a paragraph after the quote saying: Choose Q below 1.", "make it bold", "move it above the quote", "turn it into a formula callout box", **G)
def _(r: Run):
    n = r.after.get("Choose Q below 1")
    box = n and (n if n.type == "callout" else n.parent)
    return need((n is not None, "lost"), (box and box.type == "callout" and box.props["calloutType"] == "FORMULA", "no formula box"),
                (r.after.order("Choose Q below 1", "A filter is a compromise"), "place"),
                (n and all(s.get("bold") for t, s in n.runs if t.strip(". ")), "bold lost")) + rest(r.before, r.after, "Choose Q")


@case("f-everything-back", "make all the paragraphs gray", "sort the glossary", "put the note back exactly as it was before", **G)
def _(r: Run):
    return rest(r.before, r.after, gone=0, new=0)
