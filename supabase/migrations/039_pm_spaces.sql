-- 039: where each user's project-management databases are (PM agent plan, step 1).
--
-- The PM space is 5 ordinary databases (Projects, Work, Risks, Log, People),
-- made by services/pm/setup.py. This table remembers their ids and field keys,
-- so the agent finds them even if the user renames a database or a field.
--
-- Safe to run twice.

CREATE TABLE IF NOT EXISTS pm_spaces (
  user_id    uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  layout     jsonb NOT NULL,          -- {database: {data_source_id, keys: {field: key}, options: {field: {name: id}}}}
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- The day the 9:00 check-in reminder last rang (services/pm/nudge.py): once a day at most.
ALTER TABLE pm_spaces ADD COLUMN IF NOT EXISTS last_nudge date;

ALTER TABLE pm_spaces ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "pm_spaces: read own" ON pm_spaces;
CREATE POLICY "pm_spaces: read own" ON pm_spaces
  FOR SELECT USING (auth.uid() = user_id);

NOTIFY pgrst, 'reload schema';
