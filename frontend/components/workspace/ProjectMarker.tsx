"use client";

// The project in a workspace's header: one pill saying where the project is
// ("Initiation · step 3 of 11: Goals"). Opening it lists the phase's steps,
// done or not, and what to say next. Nothing here changes the project: the
// project agents do that, in the AI panel, and the pill follows.
import { useState } from "react";
import { Check, ChevronDown, Circle, CircleDot, FileText, SkipForward } from "lucide-react";
import { Popover } from "@/components/ui/primitives/Popover";
import {
  PAGE_ORDER, PHASE_LABEL, markerText,
  type PageKind, type ProjectState, type StepState,
} from "@/lib/projectWorkspace";

const PAGE_TITLE: Record<PageKind, string> = {
  charter: "Charter", plan: "Plan", status: "Status report", closeout: "Closeout report", source: "Proposal",
};

const STATE_LABEL: Record<StepState, string> = {
  validated: "done", skipped: "skipped", ready: "draft waits for your OK", missing: "to do",
};

function StepIcon({ state, now }: { state: StepState; now: boolean }) {
  if (state === "validated") return <Check size={14} className="text-emerald-500" />;
  if (state === "skipped") return <SkipForward size={14} className="text-ink-tertiary" />;
  if (now) return <CircleDot size={14} className="text-accent" />;
  return <Circle size={14} className="text-ink-tertiary" />;
}

export function ProjectMarker({ state, onAsk, onOpenPage }: {
  state: ProjectState;
  /** Open the AI panel (the agents work there). */
  onAsk: () => void;
  /** Open one of the project's pages as a tab. */
  onOpenPage: (noteId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const p = state.project;
  if (!p) return null;
  const phases = state.phases ?? ["Initiate", "Plan", "Execute", "Close"];
  const at = phases.indexOf(p.phase);
  const done = p.status === "Done" || p.status === "Stopped";
  const pages = PAGE_ORDER.filter((k) => state.pages?.[k]);

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      align="start"
      width={340}
      label="Project"
      trigger={
        <button
          type="button"
          title="Where the project is, and what waits"
          className="flex h-6 min-w-0 shrink items-center gap-1.5 rounded-full bg-accent/10 px-2.5 text-xs font-medium text-accent hover:bg-accent/15 data-[state=open]:bg-accent/20"
        >
          <span className="truncate">{markerText(state)}</span>
          <ChevronDown size={12} className="shrink-0" />
        </button>
      }
    >
      <div className="flex flex-col gap-3 p-3 text-sm">
        {/* the four phases, this one marked */}
        <ol className="flex items-center gap-1 text-[11px]" aria-label="Phases">
          {phases.map((ph, i) => (
            <li key={ph} className={`flex-1 rounded-md px-1.5 py-1 text-center ${
              done || i < at ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                : i === at ? "bg-accent text-ink-on-accent font-semibold" : "bg-surface-chip text-ink-tertiary"}`}
              aria-current={i === at ? "step" : undefined}>
              {PHASE_LABEL[ph]}
            </li>
          ))}
        </ol>

        {state.steps && state.steps.length > 0 && (
          <ul className="flex max-h-64 flex-col gap-0.5 overflow-y-auto" aria-label="Steps of this phase">
            {state.steps.map((s, i) => {
              const now = state.next?.key === s.key;
              return (
                <li key={s.key} className={`flex items-center gap-2 rounded-md px-1.5 py-1 ${now ? "bg-accent/10" : ""}`}>
                  <StepIcon state={s.state} now={now} />
                  <span className={`min-w-0 flex-1 truncate ${s.state === "validated" ? "text-ink-secondary" : "text-ink"}`}>
                    {i + 1}. {s.title}{!s.required && <span className="text-ink-tertiary"> (optional)</span>}
                  </span>
                  <span className="shrink-0 text-[11px] text-ink-tertiary">{STATE_LABEL[s.state]}</span>
                </li>
              );
            })}
          </ul>
        )}

        {state.say && (
          <p className="rounded-md bg-surface-chip px-2.5 py-2 text-xs text-ink-secondary">
            <span className="font-medium text-ink">Next: </span>{state.say}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-1.5">
          {pages.map((k) => (
            <button key={k} type="button"
              onClick={() => { onOpenPage(state.pages![k]!); setOpen(false); }}
              className="flex h-7 items-center gap-1.5 rounded-md border border-line px-2 text-xs text-ink hover:bg-surface-hover">
              <FileText size={13} className="text-ink-icon" /> {PAGE_TITLE[k]}
            </button>
          ))}
          <button type="button" onClick={() => { onAsk(); setOpen(false); }}
            className="ml-auto flex h-7 items-center rounded-md bg-accent px-2.5 text-xs font-medium text-ink-on-accent hover:bg-accent-hover">
            Work on it in the AI panel
          </button>
        </div>
      </div>
    </Popover>
  );
}
