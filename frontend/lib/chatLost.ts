// What the chat says when an answer stops early. It names what was really done
// (live 2026-12-04: "Nothing more was done" under a box that had just been added).

/** The answer stopped before it finished; `made` changes were already put in the note. */
export function lostMessage(made: number, why: "cut" | "silent"): string {
  const start = why === "cut"
    ? "The connection to the server was lost before the answer finished (it may have been restarting)."
    : "The server stopped answering.";
  return made > 0
    ? `${start} The ${made === 1 ? "change" : `${made} changes`} listed above ${made === 1 ? "is" : "are"} in the note; nothing after ${made === 1 ? "it" : "them"} was done.`
    : `${start} Nothing was changed.`;
}

/** A refused request, in words. `body` is the start of what came back. */
export function refusedMessage(status: number, body = ""): string {
  if (status === 429 || /just a moment/i.test(body)) {
    return "The server is refusing requests for a moment (too many in a row). Wait a minute, then try again.";
  }
  if (status === 502 || status === 503 || status === 504) {
    return "The server is restarting or busy. Try again in a minute.";
  }
  return `The server answered with an error (${status}).`;
}
