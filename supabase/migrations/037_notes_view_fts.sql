-- 037: make note search work again.
--
-- The bug (live, 2026-12-04): every note search of 3+ letters failed with
--   column notes_excluding_database_rows.fts does not exist
-- A view built with `SELECT n.*` keeps the columns `notes` had WHEN THE VIEW WAS
-- CREATED. The view (019) was made without the `fts` search column, so search
-- through the view fails even if `notes` has it now.
--
-- Fix: (1) make sure `notes.fts` exists (same definition as 006, safe to re-run),
-- (2) re-create the view so it picks up every current `notes` column.
-- `CREATE OR REPLACE` is allowed because new columns are only ever appended to
-- `notes`, so the old view's columns are still the first ones, in the same order.
--
-- Safe to run twice.

ALTER TABLE notes ADD COLUMN IF NOT EXISTS fts tsvector
  GENERATED ALWAYS AS (
    setweight(to_tsvector('english', coalesce(title, '')), 'A') ||
    setweight(to_tsvector('english', coalesce(content_text, '')), 'B')
  ) STORED;

CREATE INDEX IF NOT EXISTS notes_fts_idx ON notes USING GIN(fts);

-- KEEP the WITH clause. Without it the view returns every user's notes
-- (see 019's header). The guard below aborts the transaction if it is missing.
CREATE OR REPLACE VIEW notes_excluding_database_rows
WITH (security_invoker = true) AS
SELECT n.*
FROM notes n
WHERE NOT EXISTS (
  SELECT 1 FROM db_row_props p WHERE p.note_id = n.id
);

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_options_to_table((
      SELECT c.reloptions
      FROM pg_class c
      JOIN pg_namespace ns ON ns.oid = c.relnamespace
      WHERE ns.nspname = 'public'
        AND c.relname  = 'notes_excluding_database_rows'
        AND c.relkind  = 'v'
    ))
    WHERE option_name = 'security_invoker'
      AND option_value::boolean
  ) THEN
    RAISE EXCEPTION
      'migration 037 aborted: notes_excluding_database_rows lost '
      'security_invoker=true. Nothing has been committed.';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name   = 'notes_excluding_database_rows'
      AND column_name  = 'fts'
  ) THEN
    RAISE EXCEPTION 'migration 037 aborted: the view still has no fts column.';
  END IF;
END $$;

GRANT SELECT ON notes_excluding_database_rows TO authenticated;

NOTIFY pgrst, 'reload schema';
