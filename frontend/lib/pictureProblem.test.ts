import { expect, it } from "vitest";
import { flat } from "./pictureProblem";

const px = (...p: number[][]) => new Uint8ClampedArray(p.flatMap((c) => [...c, 255]));

it("one flat colour is blank; a picture is not", () => {
  expect(flat(px([0, 0, 0], [3, 2, 1], [0, 0, 0]))).toBe(true);
  expect(flat(px([250, 250, 250], [248, 249, 250]))).toBe(true);
  expect(flat(px([0, 0, 0], [200, 10, 10], [0, 0, 0]))).toBe(false);
});
