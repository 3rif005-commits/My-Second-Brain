// Which build is live — compared by open tabs with the build they were loaded from.
export const dynamic = "force-dynamic";

export function GET() {
  return Response.json({ sha: process.env.VERCEL_GIT_COMMIT_SHA ?? "dev" },
    { headers: { "Cache-Control": "no-store" } });
}
