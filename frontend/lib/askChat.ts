// The note asks through the chat (docs/AGENT_RELIABILITY_DIAGNOSIS.md, rule 1): a step
// the note used to run behind a button of its own is a message in the chat, so the AI
// knows it happened and how it went. `do` is the step itself: it runs whatever the model
// makes of the words. `draft` only fills the input.
export interface ChatStep { tool: string; args: Record<string, unknown> }
export interface AskChatDetail { text: string; draft?: boolean; step?: ChatStep }

export const ASK_CHAT_EVENT = "ask-chat";

export function askChat(text: string, opts: { draft?: boolean; step?: ChatStep } = {}): void {
  window.dispatchEvent(new CustomEvent<AskChatDetail>(ASK_CHAT_EVENT, { detail: { text, ...opts } }));
}
