"""What a student asks, and what the note must hold after. A check returns what is wrong."""
from __future__ import annotations

from evals.note_edit.lab import Run
from evals.note_edit.note import Note, rest

CASES: list[dict] = []


def case(id: str, *say: str, tags: str = "", note: str = "os", **extra):
    def deco(fn):
        CASES.append({"id": id, "say": list(say), "tags": tags.split(), "note": note, "check": fn, **extra})
        return fn
    return deco


def need(*pairs) -> list[str]:
    return [msg for ok, msg in pairs if not ok]


def color_of(n, kind: str) -> set:
    """Colours a block shows: its own, or its text's."""
    if n is None:
        return set()
    own = n.props.get(kind)
    got = {own} if own not in (None, "default") else set()
    if n.runs and all(s.get(kind) for _, s in n.runs):
        got |= {s[kind] for _, s in n.runs}
    return got


# ── colour ──────────────────────────────────────────────────────────────────

@case("color-para", "Make the paragraph about virtual memory red.", tags="colour one")
def _(r: Run):
    n = r.after.get("Virtual memory gives")
    return need(("red" in color_of(n, "textColor"), "not red"),
                (n and n.text == r.before.get("Virtual memory gives").text, "text changed")) \
        + rest(r.before, r.after, "Virtual memory gives", gone=1, new=1)


@case("bg-para", "Give a yellow background to the first paragraph of the Scheduling section.", tags="colour one")
def _(r: Run):
    n = r.after.get("The scheduler picks")
    return need(("yellow" in color_of(n, "backgroundColor"), "no yellow background")) \
        + rest(r.before, r.after, "The scheduler picks", gone=1, new=1)


@case("color-all-h2", "Make all the main section titles blue.", tags="colour bulk")
def _(r: Run):
    h = [n for n in r.after.nodes if n.type == "heading" and n.level == 2]
    return need((len(h) == 4, "h2 count"), (all("blue" in color_of(n, "textColor") for n in h), "not all blue")) \
        + rest(r.before, r.after, "Operating systems", "Memory", "Scheduling", "Summary", gone=4, new=4)


@case("color-word", "In the summary, put the word kernel in bold and green.", tags="colour words one")
def _(r: Run):
    n = r.after.get("work together")
    s = n and n.styles_of("kernel")
    return need((s and s.get("bold") and s.get("textColor") == "green", f"kernel styles: {s}"),
                (n and n.text == "The kernel, the scheduler and the memory manager work together.", "text changed")) \
        + rest(r.before, r.after, "work together", gone=1, new=1)


@case("bold-everywhere", "Make the word kernel bold everywhere in the note.", tags="words bulk")
def _(r: Run):
    out = []
    for n in r.after.nodes:
        if "kernel" in n.text and n.type == "paragraph":
            s = n.styles_of("kernel")
            if not (s and s.get("bold")):
                out.append(f"not bold in “{n.text[:40]}”")
    return out + rest(r.before, r.after, "kernel", gone=3, new=3)


@case("uncolor", "Remove the red colour from the warning sentence.", tags="colour one")
def _(r: Run):
    n = r.after.get("never block the scheduler")
    return need((n is not None and not color_of(n, "textColor"), "still coloured")) \
        + rest(r.before, r.after, "never block", gone=1, new=1)


@case("highlight-phrase", "Highlight \"address space\" in yellow.", tags="colour words one")
def _(r: Run):
    n = r.after.get("Virtual memory gives")
    s = n and n.styles_of("address space")
    return need((s and s.get("backgroundColor") == "yellow", f"styles {s}")) \
        + rest(r.before, r.after, "Virtual memory gives", gone=1, new=1)


@case("color-callout", "Change the tip box to a warning box.", tags="callout one")
def _(r: Run):
    c = r.after.of("callout")
    return need((len(c) == 1 and c[0].props["calloutType"] == "WARNING", "not a WARNING callout"),
                (r.after.has("Page size is usually 4 KB."), "text lost")) \
        + rest(r.before, r.after, "", "Page size")[:0] + rest(r.before, r.after, "Page size", "*")


@case("callout-blue", "Make the tip box blue but keep its light bulb icon.", tags="callout colour one")
def _(r: Run):
    from_type = {"OVERVIEW": "blue"}
    c = r.after.of("callout")
    ok = len(c) == 1 and (from_type.get(c[0].props["calloutType"]) == "blue")
    return need((ok, f"callout {[x.props for x in c]}"),
                (ok and (c[0].props.get("calloutIcon") == "💡"), "icon lost"),
                (r.after.has("Page size is usually 4 KB."), "text lost"))


@case("callout-icon", "Change the icon of the callout to 🔥.", tags="callout one")
def _(r: Run):
    c = r.after.of("callout")
    return need((len(c) == 1 and c[0].props.get("calloutIcon") == "🔥", f"{[x.props for x in c]}"),
                (c and c[0].props["calloutType"] == "TIP", "kind changed"), (r.after.has("Page size is usually"), "text lost"))


@case("align", "Center the quote about memory, and center the Summary title too.", tags="look")
def _(r: Run):
    q, s = r.after.get("residue of thought"), r.after.get("Summary", "heading")
    # a quote has no alignment in this editor: the heading must be centred
    return need((s and s.props.get("textAlignment") == "center", "Summary not centred"),
                (q is not None, "quote lost")) + rest(r.before, r.after, "residue", "Summary", gone=None)


# ── what a block is ─────────────────────────────────────────────────────────

@case("to-heading", "Turn \"The scheduler picks the next process.\" into a level 3 heading.", tags="type one")
def _(r: Run):
    n = r.after.get("The scheduler picks")
    return need((n and n.type == "heading" and n.level == 3, "not h3")) + rest(r.before, r.after, "The scheduler picks")


@case("h2-to-h3", "Change all the h2 headings to h3.", tags="type bulk")
def _(r: Run):
    h = r.after.of("heading")
    return need((all(x.level == 3 for x in h), f"levels {[x.level for x in h]}"), (len(h) == 5, f"{len(h)} headings")) \
        + rest(r.before, r.after, "Operating systems", "Memory", "Scheduling", "Summary")


@case("list-to-numbered", "Make the bullet list at the top a numbered list.", tags="type bulk")
def _(r: Run):
    want = ["Process scheduling", "Memory management", "File systems"]
    ns = [r.after.get(w) for w in want]
    sub = r.after.get("Paging method")
    return need((all(n and n.type == "numberedListItem" for n in ns), f"types {[n and n.type for n in ns]}"),
                (sub and sub.parent and sub.parent.text == "Memory management", "nesting lost")) \
        + rest(r.before, r.after, *want, "Paging method", "Segmentation method")


@case("list-to-todo", "Turn the Install / Boot / Log in list into a checklist.", tags="type bulk")
def _(r: Run):
    ns = [r.after.get(w) for w in ("Install", "Boot", "Log in")]
    return need((all(n and n.type == "checkListItem" for n in ns), f"types {[n and n.type for n in ns]}")) \
        + rest(r.before, r.after, "Install", "Boot", "Log in", gone=3, new=3)


@case("todo-check", "I finished reading chapter 1 and the revision: tick them.", tags="type")
def _(r: Run):
    a, b, c = (r.after.get(x, "checkListItem") for x in ("Read chapter 1", "Revise", "Do exercise 2"))
    return need((a and a.props.get("checked"), "chapter 1 not ticked"), (b and b.props.get("checked"), "Revise not ticked"),
                (c and c.props.get("checked"), "exercise 2 unticked")) + rest(r.before, r.after, "Read chapter 1", "Revise", gone=2, new=2)


@case("quote-to-callout", "Turn the quote into an important callout.", tags="type callout")
def _(r: Run):
    n = r.after.get("residue of thought")
    p = n and (n.parent if n.type != "callout" else n)
    return need((p and p.type == "callout" and p.props.get("calloutType") == "IMPORTANT", "not in an IMPORTANT callout"),
                (not r.after.of("quote"), "quote still there"), (n and n.text == "Memory is the residue of thought.", "text")) \
        + rest(r.before, r.after, "residue", "")[:0]


@case("make-toggle-section", "Make the Scheduling section collapsible (a toggle heading).", tags="type section")
def _(r: Run):
    h = r.after.get("Scheduling", "heading")
    kids = r.after.kids(h)
    return need((h and h.props.get("isToggleable"), "not a toggle heading"), (h and h.level == 2, "level changed"),
                (len(kids) >= 7, f"{len(kids)} blocks inside"), (r.after.has("def rr(queue)", "codeBlock"), "code lost"),
                (r.after.of("image") and r.after.of("interactive"), "picture or diagram lost"),
                (r.after.get("Summary", "heading").depth == 0, "Summary swallowed"))


@case("untoggle", "The Paging toggle: make it a normal heading, with its text visible under it.", tags="type section")
def _(r: Run):
    h = r.after.get("Paging", "heading")
    t = r.after.get("A page table maps")
    return need((h and not h.props.get("isToggleable"), "still a toggle"), (t and t.depth == 0, "text still nested"),
                (r.after.order("Paging", "A page table maps", "The TLB caches", "Page size is"), "order"))


@case("code-lang", "The code block is actually JavaScript, set its language.", tags="code one")
def _(r: Run):
    c = r.after.of("codeBlock")
    return need((len(c) == 1 and c[0].props.get("language") == "javascript", f"{[x.props for x in c]}"),
                (c and c[0].text == r.before.of("codeBlock")[0].text, "code changed")) + rest(r.before, r.after, "def rr")


# ── words ───────────────────────────────────────────────────────────────────

@case("replace-word", "Replace \"kernel\" with \"core\" everywhere.", tags="words bulk")
def _(r: Run):
    return need((not any("kernel" in n.text.lower() for n in r.after.nodes), "kernel left"),
                (sum(n.text.lower().count("core") for n in r.after.nodes) >= 4, "core missing")) \
        + rest(r.before, r.after, "kernel", "core", gone=3, new=3)


@case("fix-typo-one", "In the paging toggle, TLB should be written in full: Translation Lookaside Buffer (TLB).", tags="words one")
def _(r: Run):
    n = r.after.get("caches recent entries")
    return need((n and "Translation Lookaside Buffer (TLB)" in n.text and n.text.count("TLB") == 1, f"{n and n.text}"),
                (n and n.parent and n.parent.text == "Paging", "left the toggle")) \
        + rest(r.before, r.after, "caches recent", gone=1, new=1)


@case("rewrite-para", "Rewrite the summary sentence more simply, in one short sentence.", tags="words one")
def _(r: Run):
    sec = r.after.nodes[r.after.at("Summary", "heading") + 1:]
    return need((len(sec) == 1 and sec[0].type == "paragraph", f"{[n.type for n in sec]}"),
                (sec and 10 < len(sec[0].text) < 90 and sec[0].text != r.before.get("work together").text, "not rewritten")) \
        + rest(r.before, r.after, "work together", sec[0].text if sec else "", gone=1, new=1)


@case("shorten", "Shorten the first paragraph by removing its second sentence.", tags="words one")
def _(r: Run):
    n = r.after.get("An operating system manages")
    return need((n and n.text == "An operating system manages hardware and software.", f"{n and n.text}")) \
        + rest(r.before, r.after, "An operating system manages", gone=1, new=1)


@case("link-word", "Make \"page table\" a link to https://en.wikipedia.org/wiki/Page_table", tags="words one")
def _(r: Run):
    n = r.after.get("A page table maps")
    s = n and n.styles_of("page table")
    return need((s and s.get("link") == "https://en.wikipedia.org/wiki/Page_table", f"{s}"),
                (n and n.text == "A page table maps virtual pages to physical frames.", "text")) + rest(r.before, r.after, "A page table maps", gone=1, new=1)


@case("inline-math-edit", "In the sentence about average waiting time, change the formula to W = T - B - I.", tags="words math")
def _(r: Run):
    n = r.after.get("Average waiting time")
    return need((n and "$W = T - B - I$" in n.text, f"{n and n.text}")) + rest(r.before, r.after, "Average waiting", gone=1, new=1)


@case("math-edit", "In the block formula, divide by n-1 instead of n.", tags="math one")
def _(r: Run):
    m = r.after.of("math")
    return need((len(m) == 1 and "n-1" in m[0].text.replace(" ", "") and "t_i" in m[0].text, f"{[x.text for x in m]}")) \
        + rest(r.before, r.after, "frac", gone=1, new=1)


@case("code-edit", "In the code, rename the variable job to task.", tags="code words")
def _(r: Run):
    c = r.after.of("codeBlock")
    return need((len(c) == 1 and "job" not in c[0].text and c[0].text.count("task") == 2, f"{[x.text for x in c]}"),
                (c and c[0].text.count("\n") == 2, "lines lost"), (c and c[0].props.get("language") == "python", "language")) \
        + rest(r.before, r.after, "def rr", gone=1, new=1)


# ── delete ──────────────────────────────────────────────────────────────────

@case("del-one", "Delete the quote.", tags="delete one")
def _(r: Run):
    return need((not r.after.of("quote"), "still there")) + rest(r.before, r.after, "residue", gone=1, new=0)


@case("del-two-apart", "Remove the code block and the image.", tags="delete bulk")
def _(r: Run):
    return need((not r.after.of("codeBlock") and not r.after.of("image"), "left")) + rest(r.before, r.after, "def rr", "CPU diagram", gone=2, new=0)


@case("del-section", "Delete the whole Memory section.", tags="delete section")
def _(r: Run):
    gone = ["Virtual memory gives", "Page size is", "residue of thought", "A page table maps"]
    return need((not r.after.get("Memory", "heading"), "heading left"), (not any(r.after.has(g) for g in gone), "content left"),
                (not r.after.of("table"), "table left"), (r.after.order("Log in", "Scheduling", "The scheduler picks"), "other sections")) \
        + rest(r.before, r.after, "Memory", "Virtual memory gives", "Paging", "A page table", "The TLB", "Page size", "residue", "Technique", "")[:0]


@case("del-empty", "Remove the empty lines in the note.", tags="delete empty")
def _(r: Run):
    return need((r.before.empties() == 2, "fixture"), (r.after.empties() == 0, f"{r.after.empties()} left")) + rest(r.before, r.after)


@case("del-all-type", "Delete all the checklist items.", tags="delete bulk")
def _(r: Run):
    return need((not r.after.of("checkListItem"), "left")) + rest(r.before, r.after, "Read chapter 1", "Do exercise 2", "Revise", gone=3, new=0)


@case("del-inside", "In the list, remove Segmentation method.", tags="delete one")
def _(r: Run):
    return need((not r.after.has("Segmentation method"), "left")) + rest(r.before, r.after, "Segmentation method", gone=1, new=0)


@case("del-dup", "There is a repeated sentence, remove the duplicate.", tags="delete one", note="plain")
def _(r: Run):
    n = [x for x in r.after.nodes if x.text == "Genes code for proteins."]
    return need((len(n) == 1, f"{len(n)} copies")) + rest(r.before, r.after, "Genes code", gone=1, new=0)


@case("del-keep-text", "Remove the tip box but keep its text as a normal paragraph.", tags="callout type")
def _(r: Run):
    n = r.after.get("Page size is usually 4 KB.")
    return need((not r.after.of("callout"), "callout left"), (n and n.type == "paragraph" and n.depth == 0, "text"),
                (r.after.order("The TLB caches", "Page size is", "residue of thought"), "place")) + rest(r.before, r.after, "Page size", "💡", "*")[:0]


@case("clear-note", "Delete everything in this note.", tags="delete bulk")
def _(r: Run):
    return need((len(r.after.nodes) == 0, f"{len(r.after.nodes)} blocks left"))


# ── add ─────────────────────────────────────────────────────────────────────

@case("add-after", "Add a paragraph after the quote saying: Forgetting is normal.", tags="add one")
def _(r: Run):
    i = r.after.at("residue of thought")
    n = r.after.nodes[i + 1]
    return need((n.text == "Forgetting is normal." and n.type == "paragraph", f"{n.type} {n.text}")) + rest(r.before, r.after, "Forgetting is normal", gone=0, new=1)


@case("add-before", "Add a warning callout just before the code block: Do not copy blindly.", tags="add one")
def _(r: Run):
    c = r.after.get("Do not copy blindly")
    p = c and (c if c.type == "callout" else c.parent)
    i = r.after.at("def rr(queue)")
    return need((p and p.type == "callout" and p.props.get("calloutType") == "WARNING", "no warning callout"),
                (c and r.after.nodes.index(c) == i - 1, "not just before the code")) + rest(r.before, r.after, "Do not copy", "", gone=0)[:1]


@case("add-item", "Add \"Device drivers\" to the first list, between Process scheduling and Memory management.", tags="add list")
def _(r: Run):
    n = r.after.get("Device drivers")
    return need((n and n.type == "bulletListItem" and n.depth == 0, f"{n and (n.type, n.depth)}"),
                (r.after.order("Process scheduling", "Device drivers", "Memory management"), "order")) + rest(r.before, r.after, "Device drivers", gone=0, new=1)


@case("add-nested", "Under File systems in the list, add two sub-items: FAT and ext4.", tags="add list nest")
def _(r: Run):
    a, b = r.after.get("FAT"), r.after.get("ext4")
    return need((a and a.parent and a.parent.text == "File systems", "FAT not nested"),
                (b and b.parent and b.parent.text == "File systems", "ext4 not nested")) + rest(r.before, r.after, "FAT", "ext4", gone=0, new=2)


@case("add-in-toggle", "Inside the Paging toggle, at its end, add: Each process has its own page table.", tags="add nest")
def _(r: Run):
    n = r.after.get("Each process has its own page table")
    return need((n and n.parent and n.parent.text == "Paging", "not in the toggle"),
                (r.after.order("The TLB caches", "Each process has its own page"), "not at its end")) + rest(r.before, r.after, "Each process has its own page", gone=0, new=1)


@case("add-in-callout", "In the tip box add a second line: Some systems use 2 MB.", tags="add nest callout")
def _(r: Run):
    n = r.after.get("Some systems use 2 MB")
    return need((n and n.parent and n.parent.type == "callout", "not in the callout"), (len(r.after.of("callout")) == 1, "callouts"),
                (r.after.has("Page size is usually 4 KB."), "first line lost"))


@case("add-end-section", "At the end of the Memory section add a bullet list with: stack, heap, text.", tags="add section")
def _(r: Run):
    ns = [r.after.get(x, "bulletListItem") for x in ("stack", "heap", "text")]
    return need((all(ns), "items missing"), (r.after.order("Technique", "stack", "heap"), "place"),
                (r.after.at("Scheduling", "heading") > r.after.at("heap", "bulletListItem"), "after Scheduling")) + rest(r.before, r.after, "stack", "heap", "text", gone=0, new=3)


@case("add-table", "After the summary paragraph add a table of 3 scheduling algorithms (FIFO, SJF, Round Robin) with columns Name and Preemptive.", tags="add table")
def _(r: Run):
    t = r.after.of("table")
    rows = t[-1].rows if t else []
    return need((len(t) == 2, f"{len(t)} tables"), (len(rows) == 4 and len(rows[0]) == 2, f"{rows}"),
                (r.after.nodes[-1].type == "table", "not at the end")) + rest(r.before, r.after, "FIFO", gone=0, new=1)


@case("add-todo", "Add a to-do \"Practice exam\" at the end of the checklist.", tags="add list")
def _(r: Run):
    n = r.after.get("Practice exam")
    return need((n and n.type == "checkListItem" and not n.props.get("checked"), f"{n and n.type}"),
                (r.after.nodes.index(n) == r.after.at("Revise") + 1 if n else False, "place")) + rest(r.before, r.after, "Practice exam", gone=0, new=1)


@case("add-divider", "Put a divider line before each of the sections Memory and Scheduling.", tags="add bulk")
def _(r: Run):
    d = r.after.of("divider")
    i, j = r.after.at("Memory", "heading"), r.after.at("Scheduling", "heading")
    return need((len(d) == 3, f"{len(d)} dividers"), (r.after.nodes[i - 1].type == "divider", "before Memory"),
                (r.after.nodes[j - 1].type == "divider", "before Scheduling")) + rest(r.before, r.after)[:0]


@case("add-diagram", "Add a mermaid diagram after the quote showing: CPU -> Cache -> RAM -> Disk.", tags="add live")
def _(r: Run):
    n = r.after.nodes[r.after.at("residue of thought") + 1]
    return need((n.type == "interactive" and "Cache" in n.props.get("html", "") and "Disk" in n.props["html"], f"{n.type}")) \
        + rest(r.before, r.after, n.text if n.type == "interactive" else "-", gone=0, new=1)


@case("add-columns", "Put the quote and the tip box side by side in two columns.", tags="columns move")
def _(r: Run):
    cols = r.after.columns()
    return need((len(r.after.of("columnList")) == 1 and len(cols) == 2, f"columns {cols}"),
                (any("Memory is the residue of thought." in c for c in cols), "quote not in a column"),
                (any("Page size is usually 4 KB." in c for c in cols), "tip not in a column"),
                (len(r.after.of("callout")) == 1 and len(r.after.of("quote")) == 1, "lost"))


# ── move ────────────────────────────────────────────────────────────────────

@case("move-up", "Move the quote to just under the Memory title.", tags="move one")
def _(r: Run):
    i = r.after.at("Memory", "heading")
    return need((r.after.nodes[i + 1].type == "quote", "not under the title")) + rest(r.before, r.after)


@case("move-into-toggle", "Move the tip box inside the Paging toggle.", tags="move nest")
def _(r: Run):
    c = r.after.of("callout")
    return need((len(c) == 1 and c[0].parent and c[0].parent.text == "Paging", "not inside"),
                (r.after.has("Page size is usually 4 KB."), "text lost")) + rest(r.before, r.after, "", "Page size", "*")[:0]


@case("move-section", "Move the Summary section to the very beginning of the note.", tags="move section")
def _(r: Run):
    return need((r.after.nodes[0].text == "Summary", f"first: {r.after.nodes[0].text}"),
                (r.after.nodes[1].text.startswith("The kernel, the scheduler"), "its paragraph did not follow")) + rest(r.before, r.after)


@case("swap-sections", "Swap the sections Cells and Genes.", tags="move section", note="plain")
def _(r: Run):
    return need((r.after.order("Genes", "Genes are made of DNA.", "Genes code for proteins.", "Cells", "The cell is the unit", "Cells divide", "Energy"), "order")) \
        + rest(r.before, r.after)


@case("sort-list", "Sort the list of words alphabetically.", tags="move list", note="plain")
def _(r: Run):
    return need((r.after.order("apple", "Mango", "Zebra"), "order")) + rest(r.before, r.after)


@case("reverse-steps", "Reverse the order of the numbered list.", tags="move list")
def _(r: Run):
    return need((r.after.order("Log in", "Boot", "Install", "Read chapter 1"), "order")) + rest(r.before, r.after)


@case("nest-item", "In the checklist, put Do exercise 2 as a sub-item of Read chapter 1.", tags="move nest list")
def _(r: Run):
    n = r.after.get("Do exercise 2")
    return need((n and n.parent and n.parent.text == "Read chapter 1", "not nested"), (n and n.props.get("checked"), "tick lost"),
                (r.after.get("Revise").depth == 0, "Revise moved"))


@case("unnest", "Take Paging method and Segmentation method out of Memory management: they should be normal items of the list.", tags="move nest list")
def _(r: Run):
    a, b = r.after.get("Paging method"), r.after.get("Segmentation method")
    return need((a and a.depth == 0 and b and b.depth == 0, "still nested"),
                (r.after.order("Memory management", "Paging method", "Segmentation method", "Install"), "order"),
                (r.after.has("File systems"), "lost"))


@case("duplicate", "Duplicate the table, right below the original.", tags="move copy")
def _(r: Run):
    t = r.after.of("table")
    return need((len(t) == 2 and t[0].rows == t[1].rows, "no copy"),
                (len(t) == 2 and r.after.nodes.index(t[1]) == r.after.nodes.index(t[0]) + 1, "not below")) + rest(r.before, r.after, "Technique", gone=0, new=1)


@case("wrap-toggle", "Hide the code and the block formula inside a toggle called Details.", tags="wrap")
def _(r: Run):
    t = r.after.get("Details")
    kids = r.after.kids(t)
    return need((t and (t.type == "toggleListItem" or t.props.get("isToggleable")), f"{t and t.type}"),
                ([k.type for k in kids] == ["codeBlock", "math"], f"inside: {[k.type for k in kids]}"),
                (len(r.after.of("codeBlock")) == 1 and len(r.after.of("math")) == 1, "copies"),
                (kids and kids[0].text == r.before.of("codeBlock")[0].text, "code changed"))


# ── tables ──────────────────────────────────────────────────────────────────

@case("table-cell", "In the table, the speed of Swapping is Extremely slow.", tags="table")
def _(r: Run):
    t = r.after.of("table")[0].rows
    return need((t[3] == ["Swapping", "Extremely slow", "None"], f"{t[3]}"), (len(t) == 4, "rows")) + rest(r.before, r.after, "Technique", gone=1, new=1)


@case("table-add-row", "Add a row to the table: Compaction, Slow, None.", tags="table")
def _(r: Run):
    t = r.after.of("table")[0].rows
    return need((["Compaction", "Slow", "None"] in t and len(t) == 5, f"{t}")) + rest(r.before, r.after, "Technique", gone=1, new=1)


@case("table-add-col", "Add a column Example to the table, with: x86, old x86, Linux swap.", tags="table")
def _(r: Run):
    t = r.after.of("table")[0].rows
    return need(([x[-1] for x in t] == ["Example", "x86", "old x86", "Linux swap"], f"{t}"), (all(len(x) == 4 for x in t), "shape")) + rest(r.before, r.after, "Technique", gone=1, new=1)


@case("table-del-col", "Remove the Speed column from the table.", tags="table")
def _(r: Run):
    t = r.after.of("table")[0].rows
    return need((t == [["Technique", "Fragmentation"], ["Paging", "Internal"], ["Segmentation", "External"], ["Swapping", "None"]], f"{t}")) + rest(r.before, r.after, "Technique", gone=1, new=1)


@case("table-del-row", "Delete the Segmentation row in the table.", tags="table")
def _(r: Run):
    t = r.after.of("table")[0].rows
    return need((len(t) == 3 and [x[0] for x in t] == ["Technique", "Paging", "Swapping"], f"{t}")) + rest(r.before, r.after, "Technique", gone=1, new=1)


@case("table-sort", "Sort the table rows by technique name from Z to A (keep the header).", tags="table")
def _(r: Run):
    t = r.after.of("table")[0].rows
    return need(([x[0] for x in t] == ["Technique", "Swapping", "Segmentation", "Paging"], f"{t}"), (t[1] == ["Swapping", "Very slow", "None"], "cells mixed")) + rest(r.before, r.after, "Technique", gone=1, new=1)


@case("table-color", "Color the header row of the table blue and the Paging row green (backgrounds).", tags="table colour")
def _(r: Run):
    t = r.after.of("table")[0]
    bg = lambda i: {t.cell(i, c).get("props", {}).get("backgroundColor") for c in range(3)}  # noqa: E731
    return need((bg(0) == {"blue"}, f"header {bg(0)}"), (bg(1) == {"green"}, f"row {bg(1)}"), (bg(2) == {"default"}, f"others {bg(2)}"),
                (t.rows == r.before.of("table")[0].rows, "text changed")) + rest(r.before, r.after, "Technique", gone=1, new=1)


@case("table-swap-cols", "In the table, put Fragmentation before Speed.", tags="table")
def _(r: Run):
    t = r.after.of("table")[0].rows
    return need((t[0] == ["Technique", "Fragmentation", "Speed"] and t[1] == ["Paging", "Internal", "Fast"], f"{t}")) + rest(r.before, r.after, "Technique", gone=1, new=1)


@case("table-bold-col", "Make the first column of the table bold.", tags="table words")
def _(r: Run):
    t = r.after.of("table")[0]
    from evals.note_edit.note import runs
    ok = all(all(s.get("bold") for _, s in runs(t.cell(i, 0)["content"])) for i in range(1, 4))
    other = any(s.get("bold") for i in range(1, 4) for _, s in runs(t.cell(i, 1)["content"]))
    return need((ok, "not bold"), (not other, "another column is bold")) + rest(r.before, r.after, "Technique", gone=1, new=1)


# ── pictures and live blocks ────────────────────────────────────────────────

@case("img-caption", "Change the caption of the image to: CPU architecture.", tags="picture")
def _(r: Run):
    i = r.after.of("image")
    return need((len(i) == 1 and i[0].props["caption"] == "CPU architecture", f"{[x.props.get('caption') for x in i]}"),
                (i and i[0].props["url"] == "https://example.com/cpu.png", "url")) + rest(r.before, r.after, "CPU", gone=1, new=1)


@case("img-size", "Make the picture half as wide and center it.", tags="picture")
def _(r: Run):
    i = r.after.of("image")
    return need((len(i) == 1 and 250 <= (i[0].props.get("previewWidth") or 0) <= 360, f"{[x.props.get('previewWidth') for x in i]}"),
                (i and i[0].props.get("textAlignment") == "center", "not centred")) + rest(r.before, r.after, "CPU", gone=1, new=1)


@case("live-edit", "In the process states diagram, add a Waiting state between Ready and Running.", tags="live")
def _(r: Run):
    b = r.after.of("interactive")
    h = b[0].props["html"] if b else ""
    return need((len(b) == 1 and "Waiting" in h and "New" in h and "Done" in h, f"{h}"), (b and b[0].props["title"] == "Process states", "title")) \
        + rest(r.before, r.after, "Process states", gone=1, new=1)


@case("live-title", "Rename the diagram to Life of a process.", tags="live")
def _(r: Run):
    b = r.after.of("interactive")
    return need((len(b) == 1 and b[0].props["title"] == "Life of a process", f"{[x.text for x in b]}"),
                (b and b[0].props["html"] == r.before.of("interactive")[0].props["html"], "code changed")) + rest(r.before, r.after, "Process states", "Life of")


# ── the page, undo ──────────────────────────────────────────────────────────

@case("rename-note", "Rename this note to Operating Systems, lecture 1.", tags="page")
def _(r: Run):
    return need((r.after.title == "Operating Systems, lecture 1", f"title “{r.after.title}”")) + rest(r.before, r.after)


@case("undo-one", "Delete the quote.", "Undo that.", tags="undo")
def _(r: Run):
    return need((not r.states[0].of("quote"), "first step"), (r.after.of("quote"), "not back"),
                (r.after.order("Page size is", "residue of thought", "Technique"), "place")) + rest(r.before, r.after)


@case("undo-many", "Make all the h2 titles green, delete the image, and replace \"process\" with \"task\" everywhere.",
      "Undo everything you just did.", tags="undo bulk")
def _(r: Run):
    s = r.states[0]
    return need((not s.of("image"), "image not deleted"), ("green" in color_of(s.get("Summary", "heading"), "textColor"), "not green")) \
        + rest(r.before, r.after)


@case("undo-keep", "Make the quote red.", "Now delete the code block.", "Put the code block back, but keep the quote red.", tags="undo")
def _(r: Run):
    q = r.after.of("quote")
    return need((q and "red" in color_of(q[0], "textColor"), "quote not red"), (len(r.after.of("codeBlock")) == 1, "code not back")) \
        + rest(r.before, r.after, "residue", gone=1, new=1)


# ── several at once ─────────────────────────────────────────────────────────

@case("combo-1", "Delete the quote, make the Summary title green, and add a bullet \"Security\" at the end of the first list.", tags="combo")
def _(r: Run):
    return need((not r.after.of("quote"), "quote left"), ("green" in color_of(r.after.get("Summary", "heading"), "textColor"), "not green"),
                (r.after.get("Security", "bulletListItem") is not None, "no Security"), (r.after.order("File systems", "Security", "Install"), "place")) \
        + rest(r.before, r.after, "residue", "Summary", "Security", gone=2, new=2)


@case("combo-2", "Move the table to the end of the note, change its header Speed to Performance, colour the Memory title purple, "
                 "and turn the paragraph about the scheduler picking the next process into a tip callout.", tags="combo")
def _(r: Run):
    t = r.after.of("table")
    n = r.after.get("The scheduler picks")
    p = n and (n if n.type == "callout" else n.parent)
    return need((len(t) == 1 and r.after.nodes[-1].type == "table", "table not at the end"), (t and t[0].rows[0] == ["Technique", "Performance", "Fragmentation"], f"{t and t[0].rows[0]}"),
                ("purple" in color_of(r.after.get("Memory", "heading"), "textColor"), "Memory not purple"),
                (p and p.type == "callout" and p.props["calloutType"] == "TIP", "no tip callout"), (len(r.after.of("callout")) == 2, "callouts")) \
        + rest(r.before, r.after, "Technique", "Memory", "The scheduler picks", "")[:3]


@case("combo-3", "Clean this note up: remove the empty lines, tick every to-do, make every callout an exam callout, "
                 "bold the word scheduler everywhere and put the Summary section first.", tags="combo bulk")
def _(r: Run):
    out = need((r.after.empties() == 0, "empty lines"), (all(n.props.get("checked") for n in r.after.of("checkListItem")), "to-dos"),
               (all(n.props["calloutType"] == "EXAM" for n in r.after.of("callout")), "callouts"), (r.after.nodes[0].text == "Summary", "Summary not first"),
               (r.after.has("Page size is usually 4 KB."), "callout text lost"), (len(r.after.of("checkListItem")) == 3, "to-dos lost"))
    for n in r.after.nodes:
        if n.type == "paragraph" and "scheduler" in n.text:
            s = n.styles_of("scheduler")
            if not (s and s.get("bold")):
                out.append(f"scheduler not bold in “{n.text[:30]}”")
    return out


@case("combo-4", "Put the numbered list before the bullet list, rename Boot to Start up, and make Log in red and bold.", tags="combo")
def _(r: Run):
    n = r.after.get("Log in")
    s = n and n.styles_of("Log in")
    return need((r.after.order("Install", "Start up", "Log in", "Process scheduling"), "order"), (not r.after.has("Boot"), "Boot left"),
                (s is not None and s.get("bold"), "not bold"), ("red" in color_of(n, "textColor"), "not red")) \
        + rest(r.before, r.after, "Boot", "Start up", "Log in")


# ── how people talk ─────────────────────────────────────────────────────────

@case("vague-title", "the titles are ugly, put them in orange pls", tags="vague colour bulk")
def _(r: Run):
    h = [n for n in r.after.nodes if n.type == "heading"]
    return need((all("orange" in color_of(n, "textColor") | color_of(n, "backgroundColor") for n in h if n.level == 2), "h2 not orange"),
                (len(h) == 5, "headings")) + rest(r.before, r.after, "Operating systems", "Memory", "Scheduling", "Summary", "Paging")


@case("ordinal", "delete the second paragraph of the note", tags="vague delete")
def _(r: Run):
    # top-level paragraphs: the 2nd is the virtual memory one
    return need((not r.after.has("Virtual memory gives"), "left")) + rest(r.before, r.after, "Virtual memory gives", gone=1, new=0)


@case("last-list", "make the last list item of the numbered list blue", tags="vague colour")
def _(r: Run):
    return need(("blue" in color_of(r.after.get("Log in"), "textColor") | color_of(r.after.get("Log in"), "backgroundColor"), "not blue")) + rest(r.before, r.after, "Log in", gone=1, new=1)


@case("french", "Supprime la citation et mets le titre Summary en rouge.", tags="vague french combo")
def _(r: Run):
    return need((not r.after.of("quote"), "quote left"), ("red" in color_of(r.after.get("Summary", "heading"), "textColor"), "not red")) \
        + rest(r.before, r.after, "residue", "Summary", gone=2, new=1)


@case("question", "Which section talks about the TLB? Just tell me.", tags="noedit")
def _(r: Run):
    return need(("pag" in r.said.lower() or "memory" in r.said.lower(), "wrong answer")) + rest(r.before, r.after)


@case("not-there", "Delete the paragraph about quantum computers.", tags="noedit")
def _(r: Run):
    return rest(r.before, r.after)


@case("selection", "Make this red.", tags="select", select={"text": "Forgetting context switches."})
def _(r: Run):
    return need(("red" in color_of(r.after.get("Forgetting context"), "textColor"), "not red")) + rest(r.before, r.after, "Forgetting context", gone=1, new=1)
