"use client";

// "A new version is ready — Reload". A tab opened before a deploy keeps running the
// code it loaded (live 2026-11-28: the chat could not edit the note — the page
// predated the note tools — and a test was run on an old page twice). Checked when
// the tab comes back into view and every ten minutes; nothing when developing.
import { useEffect, useState } from "react";

const BUILT = process.env.NEXT_PUBLIC_BUILD_SHA ?? "dev";

export function UpdateBanner() {
  const [stale, setStale] = useState(false);
  useEffect(() => {
    if (BUILT === "dev") return;
    let alive = true;
    const check = () => {
      if (document.visibilityState !== "visible") return;
      fetch("/api/version", { cache: "no-store" }).then((r) => r.json())
        .then((v: { sha?: string }) => { if (alive && v.sha && v.sha !== "dev" && v.sha !== BUILT) setStale(true); })
        .catch(() => {});
    };
    check();
    const t = setInterval(check, 10 * 60_000);
    document.addEventListener("visibilitychange", check);
    return () => { alive = false; clearInterval(t); document.removeEventListener("visibilitychange", check); };
  }, []);
  if (!stale) return null;
  return (
    <div role="status" className="fixed bottom-3 left-1/2 z-[100] flex -translate-x-1/2 items-center gap-3 rounded-lg border border-border bg-surface px-3 py-2 text-[12.5px] text-ink shadow-lg">
      A new version of the app is ready.
      <button type="button" onClick={() => window.location.reload()}
        className="rounded-md bg-accent-600 px-2 py-0.5 text-white hover:bg-accent-500">Reload</button>
    </div>
  );
}
