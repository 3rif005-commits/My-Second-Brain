import { describe, it, expect } from "vitest";
import { lostMessage, refusedMessage } from "./chatLost";

describe("an answer that stopped early", () => {
  it("says what is already in the note", () => {
    expect(lostMessage(1, "cut")).toMatch(/change listed above is in the note/);
    expect(lostMessage(3, "silent")).toMatch(/3 changes listed above are in the note/);
    expect(lostMessage(0, "cut")).toMatch(/Nothing was changed/);
  });
  it("turns a refusal into words", () => {
    expect(refusedMessage(429)).toMatch(/Wait a minute/);
    expect(refusedMessage(403, "<title>Just a moment...</title>")).toMatch(/Wait a minute/);
    expect(refusedMessage(503)).toMatch(/restarting/);
  });
});
