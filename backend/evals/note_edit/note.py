"""The lab's note and how a case looks at it: blocks flattened, with what changed."""
from __future__ import annotations

import html as _html
import json
from collections import Counter
from dataclasses import dataclass


def embed(*blocks: dict) -> str:
    return f'<div data-sb-blocks="{_html.escape(json.dumps(list(blocks)), quote=True)}"></div>'


OS = (
    "<h2>Operating systems</h2>"
    "<p>An operating system manages hardware and software. The kernel is its core.</p>"
    "<ul><li>Process scheduling</li><li>Memory management<ul><li>Paging method</li><li>Segmentation method</li></ul></li>"
    "<li>File systems</li></ul>"
    "<ol><li>Install</li><li>Boot</li><li>Log in</li></ol>"
    '<ul><li><input type="checkbox">Read chapter 1</li><li><input type="checkbox" checked>Do exercise 2</li>'
    '<li><input type="checkbox">Revise</li></ul>'
    "<h2>Memory</h2>"
    "<p>Virtual memory gives each process its own address space. The kernel maps pages to frames.</p>"
    "<details><summary><h3>Paging</h3></summary><p>A page table maps virtual pages to physical frames.</p>"
    "<p>The TLB caches recent entries.</p></details>"
    '<div data-type="callout" data-callout-type="TIP"><p>Page size is usually 4 KB.</p></div>'
    "<blockquote>Memory is the residue of thought.</blockquote>"
    "<table><tr><th>Technique</th><th>Speed</th><th>Fragmentation</th></tr>"
    "<tr><td>Paging</td><td>Fast</td><td>Internal</td></tr>"
    "<tr><td>Segmentation</td><td>Slow</td><td>External</td></tr>"
    "<tr><td>Swapping</td><td>Very slow</td><td>None</td></tr></table>"
    "<h2>Scheduling</h2>"
    "<p>The scheduler picks the next process.</p>"
    '<pre><code class="language-python">def rr(queue):\n    job = queue.pop(0)\n    return job</code></pre>'
    '<div data-type="math">T = \\frac{1}{n}\\sum t_i</div>'
    '<p>Average waiting time is <span data-inline-content-type="inlineMath" data-latex="W = T - B"></span> for each job.</p>'
    + embed({"type": "interactive", "props": {"title": "Process states", "view": "preview",
             "html": "flowchart LR\n  New --> Ready\n  Ready --> Running\n  Running --> Done"}})
    + embed({"type": "image", "props": {"url": "https://example.com/cpu.png", "caption": "CPU diagram",
                                         "previewWidth": 600}})
    + "<details><summary>Common mistakes</summary><p>Forgetting context switches.</p><p>Ignoring priorities.</p></details>"
    + embed({"type": "paragraph", "content": []}, {"type": "paragraph", "content": []})
    + '<p data-text-color="red">A warning: never block the scheduler.</p>'
    "<hr>"
    "<h2>Summary</h2>"
    "<p>The kernel, the scheduler and the memory manager work together.</p>"
)

PLAIN = (
    "<h1>Biology</h1>"
    "<h2>Cells</h2><p>The cell is the unit of life.</p><p>Cells divide by mitosis.</p>"
    "<h2>Genes</h2><p>Genes are made of DNA.</p><p>Genes code for proteins.</p><p>Genes code for proteins.</p>"
    "<h2>Energy</h2><p>Mitochondria make ATP.</p>"
    "<ul><li>Zebra</li><li>apple</li><li>Mango</li></ul>"
)

def _guide() -> str:
    """A long study guide like the app's own: the outline cuts its texts, so the chat
    must aim well without reading it all."""
    def para(a: str) -> str:
        return (f"<p>{a} The details matter for the exam, since the same idea comes back in every exercise of this "
                f"chapter and in the projects, with other numbers and another wording each time it is asked.</p>")
    return (
        '<div data-type="callout" data-callout-type="OVERVIEW"><p>This guide covers sensors, signals and filters.</p></div>'
        "<h2>1. Sensors</h2>"
        + para("A sensor turns a physical quantity into a voltage.")
        + "<h3>1.1 Thermistors</h3>" + para("A thermistor changes its resistance with temperature.")
        + '<div data-type="math">R = R_0 e^{\\beta (1/T - 1/T_0)}</div>'
        '<div data-type="callout" data-callout-type="WARNING"><p>Self-heating adds an error of 0.5 degC.</p></div>'
        "<h3>1.2 Strain gauges</h3>" + para("A strain gauge stretches with the part it is glued on.")
        + "<table><tr><th>Gauge</th><th>Factor</th><th>Price</th></tr><tr><td>Foil</td><td>2.0</td><td>3 EUR</td></tr>"
        "<tr><td>Silicon</td><td>120</td><td>25 EUR</td></tr><tr><td>Wire</td><td>2.1</td><td>5 EUR</td></tr></table>"
        '<details><summary>Worked example: bridge</summary><p>The bridge output is 2 mV per volt.</p>'
        "<ol><li>Find the gain.</li><li>Find the offset.</li></ol></details>"
        "<h2>2. Signals</h2>" + para("A signal carries the information in time.")
        + "<h3>2.1 Sampling</h3>" + para("Sampling reads the signal at fixed times.")
        + '<div data-type="callout" data-callout-type="FORMULA"><p>fs must be above 2 fmax.</p></div>'
        '<pre><code class="language-python">fs = 1000\nt = [n / fs for n in range(fs)]</code></pre>'
        '<div data-type="columns"><div data-type="column"><p>Analog is continuous.</p></div>'
        '<div data-type="column"><p>Digital is sampled.</p></div></div>'
        "<h3>2.2 Aliasing</h3>" + para("Aliasing folds high frequencies onto low ones.")
        + '<div data-type="callout" data-callout-type="WARNING"><p>An alias can not be removed afterwards.</p></div>'
        "<ul><li>Choose fs first<ul><li>then the filter</li></ul></li><li>Check the spectrum</li></ul>"
        "<h2>3. Filters</h2>" + para("A filter keeps a band and removes the rest.")
        + "<h3>3.1 RC low-pass</h3>" + para("The RC low-pass is the simplest filter.")
        + '<div data-type="math">f_c = \\frac{1}{2\\pi R C}</div>'
        + embed({"type": "image", "props": {"url": "https://example.com/rc.png", "caption": "RC circuit", "previewWidth": 500}})
        + "<h3>3.2 Second order</h3>" + para("A second order filter has a steeper slope.")
        + "<blockquote>A filter is a compromise.</blockquote>"
        '<div data-type="callout" data-callout-type="WARNING"><p>A high Q rings.</p></div>'
        '<details><summary><h3>3.3 Exercises</h3></summary><ul><li><input type="checkbox">Cutoff of 1 k and 100 nF</li>'
        '<li><input type="checkbox">Slope in dB per decade</li></ul></details>'
        "<h2>4. Glossary</h2><ul><li>Gain: output over input</li><li>Alias: false frequency</li><li>Cutoff: the -3 dB point</li></ul>"
    )


FIXTURES = {"os": OS, "plain": PLAIN, "guide": _guide()}


def inline_text(content) -> str:
    if isinstance(content, str):
        return content
    out = []
    for c in content or []:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "inlineMath":
            out.append(f"${c['props'].get('latex', '')}$")
        elif c.get("type") == "mention":
            out.append(f"@{c['props'].get('noteName', '')}")
        elif c.get("type") == "link":
            out.append(inline_text(c.get("content")))
        else:
            out.append(c.get("text", ""))
    return "".join(out)


def runs(content) -> list[tuple[str, dict]]:
    """(text, styles) of each run; a link's runs carry {"link": href}."""
    out = []
    if not isinstance(content, list):
        return out
    for c in content:
        if c.get("type") == "link":
            out += [(t, {**s, "link": c.get("href")}) for t, s in runs(c.get("content"))]
        elif c.get("type") == "text":
            out.append((c.get("text", ""), dict(c.get("styles") or {})))
    return out


def cell_text(cell) -> str:
    return inline_text(cell.get("content") if isinstance(cell, dict) else cell)


@dataclass
class Node:
    id: str
    type: str
    text: str
    props: dict
    runs: list
    depth: int
    parent: "Node | None"
    raw: dict

    @property
    def level(self):
        return self.props.get("level")

    @property
    def rows(self) -> list[list[str]]:
        return [[cell_text(c) for c in r["cells"]] for r in self.raw["content"]["rows"]]

    def cell(self, r: int, c: int) -> dict:
        cell = self.raw["content"]["rows"][r]["cells"][c]
        return cell if isinstance(cell, dict) else {"content": cell, "props": {}}

    def styles_of(self, word: str) -> dict | None:
        """The styles of the run(s) holding exactly this word, None when split or absent."""
        pos, at = 0, self.text_plain.find(word)
        if at < 0:
            return None
        got = None
        for t, s in self.runs:
            a, b = max(pos, at), min(pos + len(t), at + len(word))
            if a < b:
                if got is not None and got != s:
                    return None
                got = s
            pos += len(t)
        return got

    @property
    def text_plain(self) -> str:
        return "".join(t for t, _ in self.runs)

    def sig(self) -> str:
        skip = {"url"}
        props = {k: v for k, v in self.props.items() if k not in skip and v not in ("default", "left", None, "", False)}
        content = self.raw.get("content")
        # A callout's words are in its blocks.
        words = self.text or (" ".join(inline_text(c.get("content")) for c in self.raw.get("children") or [])
                              if self.type == "callout" else "")
        return json.dumps([self.type, words, props, self.runs,
                           content if isinstance(content, dict) else None,
                           self.parent.text[:40] if self.parent else ""], sort_keys=True, default=str)


class Note:
    """A note's blocks, flattened in page order (without BlockNote's empty last line)."""

    def __init__(self, doc: list[dict], title: str = "") -> None:
        self.nodes: list[Node] = []
        self.title = title

        def walk(blocks, depth, parent):
            for b in blocks or []:
                c = b.get("content")
                if isinstance(c, dict):
                    text = " / ".join(" | ".join(cell_text(x) for x in r["cells"]) for r in c.get("rows", []))
                elif b["type"] == "math":
                    text = b["props"].get("latex", "")
                elif b["type"] == "interactive":
                    text = b["props"].get("title", "")
                elif b["type"] == "image":
                    text = b["props"].get("caption", "")
                else:
                    text = inline_text(c)
                n = Node(b["id"], b["type"], text, b.get("props") or {}, runs(c), depth, parent, b)
                self.nodes.append(n)
                walk(b.get("children"), depth + 1, n)

        walk(doc, 0, None)
        while self.nodes and self.nodes[-1].type == "paragraph" and not self.nodes[-1].text \
                and self.nodes[-1].depth == 0:
            self.nodes.pop()

    def has(self, text: str, type: str | None = None) -> bool:
        return any(text in n.text and (type is None or n.type == type) for n in self.nodes)

    def get(self, text: str, type: str | None = None) -> Node | None:
        hits = [n for n in self.nodes if text in n.text and (type is None or n.type == type)]
        exact = [n for n in hits if n.text == text]
        return (exact or hits or [None])[0]

    def of(self, type: str) -> list[Node]:
        return [n for n in self.nodes if n.type == type]

    def at(self, text: str, type: str | None = None) -> int:
        n = self.get(text, type)
        return self.nodes.index(n) if n else -1

    def order(self, *texts: str) -> bool:
        idx = [self.at(t) for t in texts]
        return -1 not in idx and idx == sorted(idx)

    def kids(self, node: Node | None) -> list[Node]:
        return [n for n in self.nodes if node is not None and n.parent is node]

    def top(self) -> list[Node]:
        return [n for n in self.nodes if n.depth == 0]

    def section_of(self, text: str) -> str:
        """The text of the heading the block stands under (flat or nested)."""
        i = self.at(text)
        n = self.nodes[i]
        p = n.parent
        while p is not None:
            if p.type == "heading":
                return p.text
            p = p.parent
        for k in range(i - 1, -1, -1):
            if self.nodes[k].type == "heading" and self.nodes[k].depth <= n.depth:
                return self.nodes[k].text
        return ""

    def empties(self) -> int:
        return sum(1 for n in self.nodes if n.type == "paragraph" and not n.text)

    def columns(self) -> list[list[str]]:
        """Texts per column, for each column list in turn (flattened)."""
        return [[k.text for k in self.nodes if self._under(k, col)] for col in self.of("column")]

    def _under(self, n: Node, of: Node) -> bool:
        p = n.parent
        while p is not None:
            if p is of:
                return True
            p = p.parent
        return False


def delta(b: Note, a: Note) -> tuple[list[str], list[str]]:
    """(signatures gone, signatures new)."""
    cb, ca = Counter(n.sig() for n in b.nodes), Counter(n.sig() for n in a.nodes)
    return list((cb - ca).elements()), list((ca - cb).elements())


def rest(b: Note, a: Note, *touched: str, gone: int | None = None, new: int | None = None) -> list[str]:
    """Problems when a block other than those holding one of `touched` changed."""
    g, n = delta(b, a)
    out = []
    for s, word in ((g, "lost or changed"), (n, "unexpected")):
        for x in s:
            t = json.loads(x)
            if not any(k == "*" or k.lower() in (t[1] or "").lower() or k.lower() in (t[5] or "").lower()
                       for k in touched) and not (t[0] == "paragraph" and not t[1]) \
                    and t[0] not in ("columnList", "column"):
                out.append(f"{word}: {t[0]} “{t[1][:60]}” {json.dumps(t[2])[:90]}")
    if gone is not None and len(g) != gone:
        out.append(f"{len(g)} blocks gone, expected {gone}")
    if new is not None and len(n) != new:
        out.append(f"{len(n)} blocks new, expected {new}")
    return out
