// The note-editing lab's editor (backend/evals/note_edit): a real BlockNote editor in
// jsdom, answering over HTTP. Run by the lab, never by `npm test`.
import path from "path";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  root: path.resolve(__dirname, ".."),
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "..") } },
  test: {
    environment: "jsdom",
    include: ["evals/**/*.eval.ts"],
    setupFiles: ["./vitest.setup.ts"],
    testTimeout: 0,
    hookTimeout: 0,
    fileParallelism: false,
    pool: "forks",
  },
});
