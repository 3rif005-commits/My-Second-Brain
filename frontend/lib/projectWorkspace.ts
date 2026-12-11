// A workspace can be a project (2026-12-11): its home note is the project's
// Workspace, the project agents work in its AI panel, and the pages they build
// from the records (charter, plan, status, closeout) are shown read-only at the
// top of that note, above the user's own "My notes".
// Backend: GET /notes/{id}/project and GET /sessions/projects (services/pm/tools.py).

export type ProjectPhase = "Initiate" | "Plan" | "Execute" | "Close";
export type StepState = "validated" | "skipped" | "ready" | "missing";
export type PageKind = "charter" | "plan" | "status" | "closeout" | "source";

export interface ProjectStep {
  key: string;
  title: string;
  required: boolean;
  state: StepState;
}

export interface ProjectState {
  project: {
    id: string;
    title: string;
    phase: ProjectPhase;
    status: string | null;
    agent: string;
  } | null;
  phases?: ProjectPhase[];
  steps?: ProjectStep[];
  next?: { key: string; title: string; n: number; of: number; state: StepState } | null;
  gate_ready?: boolean;
  say?: string;
  /** page kind → note id */
  pages?: Partial<Record<PageKind, string>>;
  /** the Projects database (the records behind the pages) */
  records?: string;
}

export interface ProjectWorkspace {
  note_id: string;
  title: string;
  phase: ProjectPhase;
  status: string | null;
}

/** Sent by the chat when a pm.* tool changed something: the workspace reloads
 *  its project marker and its pages. */
export const PM_CHANGED_EVENT = "pm:changed";

export const PHASE_LABEL: Record<ProjectPhase, string> = {
  Initiate: "Initiation", Plan: "Planning", Execute: "Execution", Close: "Closing",
};

/** The pages a workspace shows, in reading order. The proposal is the user's
 *  source and the home note is theirs; these are the agent's. */
export const PAGE_ORDER: PageKind[] = ["charter", "plan", "status", "closeout"];

export async function fetchProjectState(noteId: string): Promise<ProjectState> {
  const r = await fetch(`/api/ws/notes/${noteId}/project`);
  if (!r.ok) return { project: null };
  return r.json();
}

export async function fetchProjectWorkspaces(): Promise<ProjectWorkspace[]> {
  const r = await fetch("/api/ws/sessions/projects");
  if (!r.ok) return [];
  const d = await r.json();
  return Array.isArray(d) ? d : [];
}

/** The marker's one line: where the project is and what waits. */
export function markerText(s: ProjectState): string {
  const p = s.project;
  if (!p) return "";
  if (p.status === "Done" || p.status === "Stopped") return `${p.status}`;
  const phase = PHASE_LABEL[p.phase] ?? p.phase;
  if (s.next) return `${phase} · step ${s.next.n} of ${s.next.of}: ${s.next.title}`;
  if (p.phase === "Execute") return `${phase} · check-in`;
  return s.gate_ready ? `${phase} · ready for approval` : phase;
}

/** Page notes this state names, in reading order. */
export function pageIds(s: ProjectState | null): string[] {
  if (!s?.pages) return [];
  return PAGE_ORDER.map((k) => s.pages?.[k]).filter((x): x is string => !!x);
}
