// @vitest-environment jsdom
// POST {cmd, …} → JSON. See vitest.config.ts here. Commands: load, outline, apply, doc, stop.
import http from "node:http";
import { it, vi } from "vitest";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push() {} }), usePathname: () => "/", useSearchParams: () => new URLSearchParams(),
}));
import { noteOutline } from "@/lib/noteOps";
import { type Any, makeLab, type Lab } from "./labEditor";

let lab: Lab;
let selection: Any = null;
const context = () => ({
  title: lab.title, selection,
  changes: lab.runner.changes.slice(-12).map((c) => ({ id: c.op.id, what: c.op.summary, undone: c.undone })),
});

async function handle(m: Any): Promise<Any> {
  if (m.cmd === "load") {
    selection = null;
    lab = await makeLab(m.blocks ?? m.html, m.title);
    return { doc: lab.editor.document, outline: noteOutline(lab.editor.document), context: context() };
  }
  if (m.cmd === "doc") return { doc: lab.editor.document, outline: noteOutline(lab.editor.document), title: lab.title, context: context() };
  if (m.cmd === "select") {                        // what the student has selected
    let hit: Any;
    lab.editor.forEachBlock((b: Any) => {
      const t = Array.isArray(b.content) ? b.content.map((c: Any) => c.text ?? "").join("") : "";
      if (!hit && t.includes(m.text ?? "\u0000")) hit = b;
      return !hit;
    });
    selection = hit ? (m.words ? { ids: [hit.id], text: m.words } : m.cursor ? { ids: [], cursor: hit.id } : { ids: [hit.id] }) : null;
    return { context: context() };
  }
  if (m.cmd === "apply") {
    let r: Any;
    try { r = await lab.runner.apply(m.op); }
    catch (e) { r = { ok: false, error: e instanceof Error ? e.message : String(e) }; }
    return { ...r, ...(m.op.action === "read" ? {} : { outline: noteOutline(lab.editor.document), title: lab.title }) };
  }
  throw new Error(`unknown cmd ${m.cmd}`);
}

it("serves the editor until told to stop", async () => {
  await new Promise<void>((done) => {
    const server = http.createServer((req, res) => {
      let body = "";
      req.on("data", (c) => { body += c; });
      req.on("end", () => {
        const m = body ? JSON.parse(body) : {};
        if (m.cmd === "stop") { res.end("{}"); server.close(() => done()); return; }
        handle(m).then((r) => res.end(JSON.stringify(r)))
          .catch((e) => { res.statusCode = 500; res.end(JSON.stringify({ error: String(e?.stack ?? e) })); });
      });
    });
    server.listen(Number(process.env.NOTE_LAB_PORT || 8799), "127.0.0.1", () => console.log("NOTE LAB READY"));
  });
}, 0);
