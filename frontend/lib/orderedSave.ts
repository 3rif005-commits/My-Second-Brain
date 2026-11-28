// Whole-note saves that reach the server one at a time, newest last.
//
// Each save sends the whole note, and the server keeps whichever arrives last.
// Two in flight can land in either order: live 2026-11-28 the Overview's save and
// the revision sheet's, a few milliseconds apart, landed the wrong way round and
// the revision sheet was gone from the note. Here only one request is in flight;
// while it is, only the newest content waits behind it (older waiting ones are
// dropped — the newest holds everything they had).

/** `send` sends one save and resolves true when the server confirmed it. The
 *  returned `save` resolves with the result for the newest content sent. */
export function createOrderedSave<T>(send: (item: T) => Promise<boolean>) {
  let next: T | null = null;
  let has = false;
  let run: Promise<boolean> | null = null;
  return function save(item: T): Promise<boolean> {
    next = item;
    has = true;
    if (!run) {
      run = (async () => {
        let ok = false;
        while (has) {
          const it = next as T;
          next = null;
          has = false;
          ok = await send(it).catch(() => false);
        }
        run = null;
        return ok;
      })();
    }
    return run;
  };
}
