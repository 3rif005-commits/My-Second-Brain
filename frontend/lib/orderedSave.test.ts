import { describe, it, expect } from "vitest";
import { createOrderedSave } from "./orderedSave";

describe("whole-note saves", () => {
  it("never overlap, and the newest content is what the server keeps", async () => {
    let server = "";
    let inFlight = 0;
    let most = 0;
    // The first request is slow, the next fast: sent in parallel, the old one would land last.
    const delays = [50, 1, 1];
    const save = createOrderedSave(async (doc: string) => {
      inFlight++; most = Math.max(most, inFlight);
      await new Promise((r) => setTimeout(r, delays.shift() ?? 1));
      server = doc;
      inFlight--;
      return true;
    });
    const a = save("overview only");
    const b = save("overview + revision sheet (older, waiting)");
    const c = save("overview + revision sheet");
    expect(await Promise.all([a, b, c])).toEqual([true, true, true]);
    expect(server).toBe("overview + revision sheet");
    expect(most).toBe(1);
  });

  it("says when the newest content failed", async () => {
    const save = createOrderedSave(async (doc: string) => doc !== "bad");
    expect(await save("good")).toBe(true);
    expect(await save("bad")).toBe(false);
  });
});
