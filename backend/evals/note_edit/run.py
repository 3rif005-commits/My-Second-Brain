"""python -m evals.note_edit.run [tag or id …] [--model qwen|haiku|nano] [--show] [--times n]

PAID (a fraction of a cent a case on Qwen). Starts nothing: the editor must be up
(see lab.py; `npx vitest run --config evals/vitest.config.ts` in frontend/)."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from evals.note_edit.cases import CASES
from evals.note_edit import hard  # noqa: F401 (adds its cases)
from evals.note_edit.lab import provider_named, registry, run_case


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pick", nargs="*")
    ap.add_argument("--model", default="gemini-3.5-flash-lite")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--times", type=int, default=1)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    cases = [c for c in CASES if not a.pick or c["id"] in a.pick or set(a.pick) & set(c["tags"])]
    prov, reg = provider_named(a.model), registry()
    print(f"{len(cases)} cases, {prov.model}", flush=True)
    rows, t0 = [], time.monotonic()
    for c in cases:
        for _ in range(a.times):
            try:
                for wait in (25, 45, 0):
                    r = await run_case(c, prov, reg)
                    errors = [e for t in r.turns for e in t.errors]
                    if wait and any(k in e for e in errors for k in (" 429", " 503", " 500", "high demand")):
                        await asyncio.sleep(wait)       # a free tier's rate limit is not the agent's fault
                        continue
                    break
                wrong = c["check"](r)
                refused = [x for t in r.turns for x in t.refused]
                row = {"id": c["id"], "ok": not wrong and not errors, "wrong": wrong, "errors": errors,
                       "refused": refused, "rounds": max(t.rounds for t in r.turns),
                       "calls": [x[0] for x in r.calls], "seconds": round(sum(t.seconds for t in r.turns), 1),
                       "said": r.said[:400], "args": [[x[0], x[1]] for x in r.calls]}
            except Exception as e:                                  # noqa: BLE001
                import traceback
                row = {"id": c["id"], "ok": False, "wrong": [f"lab: {type(e).__name__}: {e}"], "errors": [],
                       "refused": [], "rounds": 0, "calls": [], "seconds": 0, "said": "", "args": [],
                       "trace": traceback.format_exc()[-800:]}
            rows.append(row)
            first = row["ok"] and not row["refused"]
            print(f"{'✓' if first else '~' if row['ok'] else '✗'} {row['id']:<18} {row['rounds']}r {row['seconds']:>5}s "
                  f"{','.join(x.replace('note.', '') for x in row['calls'])[:60]}"
                  + (f"\n    wrong: {'; '.join(row['wrong'])[:300]}" if row["wrong"] else "")
                  + (f"\n    error: {row['errors'][0][:200]}" if row["errors"] else "")
                  + (f"\n    refused: {'; '.join(f'{t}: {w[:140]}' for t, w in row['refused'])}" if row["refused"] else ""), flush=True)
            if a.show or (not row["ok"] and a.show):
                print("    said:", row["said"], "\n    args:", json.dumps(row["args"])[:1500], row.get("trace", ""), flush=True)
            if a.out:
                Path(a.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    ok = sum(r["ok"] for r in rows)
    first = sum(r["ok"] and not r["refused"] for r in rows)
    n = len(rows)
    print(f"\n{ok}/{n} right, {first}/{n} right with no refused call, "
          f"{sum(r['rounds'] for r in rows) / max(n, 1):.1f} rounds, {sum(len(r['calls']) for r in rows) / max(n, 1):.1f} calls, "
          f"{sum(r['seconds'] for r in rows) / max(n, 1):.1f}s a case, {time.monotonic() - t0:.0f}s in all", flush=True)
    sys.exit(0 if ok == n else 1)


if __name__ == "__main__":
    asyncio.run(main())
