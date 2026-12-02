// The page tells the chat what it did with a change to the open note
// (backend services/agent/client_calls.py): applied or not and why, the new blocks'
// ids, the note as it is now. Until 2026-12-02 the AI was told "ok" before the editor
// had the change, so a change that failed here looked done.
import type { OutlineItem } from "./noteOps";

export interface ChatAck {
  ok: boolean;
  error?: string;
  landed?: string[];
  outline?: OutlineItem[];
  html?: string;
  data?: Record<string, unknown>;
}

/** Answer a ticket. Tried again once or twice: an answer lost on the way reads as
 *  "the page did not confirm it". */
export async function sendAck(noteId: string, ticket: string | undefined, ack: ChatAck): Promise<void> {
  if (!ticket) return;
  for (let i = 0; i < 3; i++) {
    try {
      const res = await fetch(`/api/ws/notes/${noteId}/chat/ack`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ticket, ...ack }),
      });
      if (res.ok || res.status === 422) return;
    } catch { /* offline for a moment */ }
    await new Promise((r) => setTimeout(r, 600 * (i + 1)));
  }
}
