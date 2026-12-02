// What a past chat reply really did, for the model reading the thread
// (docs/WORKSHEET_CHAT_DIAGNOSIS.md, fix 3). Live 2026-11-29: the history held
// only what replies SAID ("Exercise 03 has been added"), so the model believed
// it — and copied it: saying it acted became what an assistant turn looks like.

export interface ReceiptSource {
  /** From the engine's turn_actions (or the thread); absent on older replies. */
  actions?: { id: string; what: string }[];
  noteOps?: { id: string; state: "applied" | "kept" | "undone" | "failed" }[];
  unitRuns?: { id: string; state: "writing" | "done" | "failed" }[];
}

/** What the app tells the model about one past reply: "" when it has no receipt.
 *  It rides on the NEXT user message (lib/turnReceipt.withReceipts), never on the
 *  reply itself — a small model shown replies ending in a receipt starts writing
 *  receipts of its own. */
export function turnReceipt(i: ReceiptSource): string {
  if (!i.actions) return "";
  if (!i.actions.length) return "[App note, not the student: your previous reply changed nothing.]";
  const state = (id: string) => {
    const s = i.noteOps?.find((o) => o.id === id)?.state ?? i.unitRuns?.find((r) => r.id === id)?.state;
    return s === "undone" ? " — undone since" : s === "failed" ? " — failed"
      : s === "writing" ? " — still being written" : s === "done" ? " — in the note now" : "";
  };
  return "[App note, not the student: your previous reply did: "
    + i.actions.map((a) => a.what + state(a.id)).join("; ") + ".]";
}

export interface HistoryMessage { role: string; content: string; private?: boolean }

/** Each past reply's receipt, put at the start of the user message after it. */
export function withReceipts(messages: (HistoryMessage & { receipt?: string })[]): HistoryMessage[] {
  const out: HistoryMessage[] = [];
  let pending = "";
  for (const { receipt, ...m } of messages) {
    if (m.role === "user" && pending) {
      out.push({ ...m, content: `${pending}\n\n${m.content}` });
      pending = "";
    } else out.push(m);
    if (m.role === "assistant") pending = receipt ?? "";
  }
  return out;
}
