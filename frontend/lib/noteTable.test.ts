import { describe, it, expect } from "vitest";
import { editTable } from "./noteTable";

const t = (s: string) => [{ type: "text", text: s, styles: {} }];
const table = (headerRows = 0) => [{
  id: "t1", type: "table", props: {}, children: [],
  content: { type: "tableContent", ...(headerRows ? { headerRows } : {}),
    rows: [["Stage", "Product"], ["Light", "ATP"], ["Calvin", "Glucose"]].map((r) => ({ cells: r.map(t) })) },
}];
const colours = (doc: unknown[]) => // eslint-disable-next-line @typescript-eslint/no-explicit-any
  (doc as any[])[0].content.rows.map((r: any) => r.cells.map((c: any) => c?.props?.backgroundColor ?? "-").join(","));

describe("the header row of a table", () => {
  it("is the top row, marked as a header or not", () => {
    for (const head of [0, 1]) for (const word of ["header", "header row", "the top row"]) {
      const out = editTable(table(head) as never, "t1", { style: [{ rows: [word], background: "blue" }] });
      expect(colours(out.doc), `${head} ${word}`).toEqual(["blue,blue", "-,-", "-,-"]);
    }
  });
});
