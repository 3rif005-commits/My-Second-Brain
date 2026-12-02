// What is wrong with a picture of the note, for the AI, which can't see the page.
// Live 2026-12-02: asked why pictures were black rectangles, it guessed; a picture
// that is one flat colour, or does not load, is said so in what it reads.

const known = new Map<string, Promise<string>>();
const verdicts = new Map<string, string>();

/** What an earlier look found wrong ("" when nothing, or not looked at yet). */
export const knownProblem = (url: string): string => verdicts.get(url) ?? "";

/** "" when it shows something (or can't be told). */
export function pictureProblem(url: string): Promise<string> {
  let p = known.get(url);
  if (!p) {
    p = check(url).catch(() => "").then((v) => { verdicts.set(url, v); return v; });
    known.set(url, p);
    if (known.size > 300) known.delete(known.keys().next().value as string);
  }
  return p;
}

async function check(url: string): Promise<string> {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 6000);
  let res: Response;
  try { res = await fetch(url, { signal: ctl.signal }); }
  finally { clearTimeout(t); }
  if (!res.ok) return "DOES NOT LOAD (its link is dead)";
  const bmp = await createImageBitmap(await res.blob());
  const n = 24;
  const canvas = document.createElement("canvas");
  canvas.width = n;
  canvas.height = n;
  const g = canvas.getContext("2d", { willReadFrequently: true });
  if (!g) return "";
  g.fillStyle = "#000";                     // a see-through picture: as on a dark page
  g.fillRect(0, 0, n, n);
  g.drawImage(bmp, 0, 0, n, n);
  bmp.close();
  return flat(g.getImageData(0, 0, n, n).data) ? "BLANK (one flat colour: nothing to see)" : "";
}

/** Every pixel within a few shades of the first one. */
export function flat(px: Uint8ClampedArray, shades = 10): boolean {
  for (let i = 4; i < px.length; i += 4) {
    for (let c = 0; c < 3; c++) if (Math.abs(px[i + c] - px[c]) > shades) return false;
  }
  return true;
}
