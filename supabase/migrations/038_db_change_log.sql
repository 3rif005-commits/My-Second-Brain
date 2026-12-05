-- 038: a change log with undo for database rows (PM agent plan, step 0).
--
-- Why: the agent changes database records by itself and tells the user after
-- (docs/pm-agent/PLAN.md). That is only safe if every such change can be seen
-- and taken back exactly.
--
-- How it works:
-- * The backend opens a "batch" for one agent turn by setting three settings
--   inside its transaction: app.change_batch (a uuid), app.change_actor and
--   app.change_why (services/db/changes.py).
-- * While a batch is set, these triggers copy every changed row's old and new
--   values into db_change_log. That includes rows moved by side effects in the
--   same transaction (dependency date shifts, automations), which is why this
--   is done with triggers rather than in Python.
-- * With no batch set (normal edits by the user), nothing is logged.
-- * Calculated values live in db_row_props.computed and are NOT logged: undo
--   puts back the typed values and then recalculates.
--
-- Safe to run twice.

CREATE TABLE IF NOT EXISTS db_change_log (
  id             bigserial PRIMARY KEY,
  user_id        uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  batch_id       uuid NOT NULL,
  actor          text NOT NULL DEFAULT 'agent',
  why            text,
  kind           text NOT NULL CHECK (kind IN ('props', 'link')),
  op             text NOT NULL CHECK (op IN ('INSERT', 'UPDATE', 'DELETE')),
  note_id        uuid,          -- the row ('props') or the link's from-row ('link')
  data_source_id uuid,
  old            jsonb,         -- 'props': properties before; 'link': the link row before
  new            jsonb,         -- 'props': properties after;  'link': the link row after
  created_at     timestamptz NOT NULL DEFAULT now(),
  undone_at      timestamptz
);

CREATE INDEX IF NOT EXISTS db_change_log_batch_idx  ON db_change_log (user_id, batch_id);
CREATE INDEX IF NOT EXISTS db_change_log_recent_idx ON db_change_log (user_id, created_at DESC);

ALTER TABLE db_change_log ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "db_change_log: read own" ON db_change_log;
CREATE POLICY "db_change_log: read own" ON db_change_log
  FOR SELECT USING (auth.uid() = user_id);

CREATE OR REPLACE FUNCTION db_log_change() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  b     text := current_setting('app.change_batch', true);
  actor text := coalesce(nullif(current_setting('app.change_actor', true), ''), 'agent');
  why   text := nullif(current_setting('app.change_why', true), '');
BEGIN
  IF b IS NULL OR b = '' THEN
    RETURN NULL;
  END IF;

  IF TG_TABLE_NAME = 'db_row_props' THEN
    -- A write that leaves the typed values alone (only calculated values or the
    -- row's position changed) is not a change worth undoing.
    IF TG_OP = 'UPDATE' AND OLD.properties IS NOT DISTINCT FROM NEW.properties THEN
      RETURN NULL;
    END IF;
    INSERT INTO db_change_log (user_id, batch_id, actor, why, kind, op, note_id, data_source_id, old, new)
    VALUES (
      CASE WHEN TG_OP = 'DELETE' THEN OLD.user_id ELSE NEW.user_id END,
      b::uuid, actor, why, 'props', TG_OP,
      CASE WHEN TG_OP = 'DELETE' THEN OLD.note_id ELSE NEW.note_id END,
      CASE WHEN TG_OP = 'DELETE' THEN OLD.data_source_id ELSE NEW.data_source_id END,
      CASE WHEN TG_OP = 'INSERT' THEN NULL ELSE OLD.properties END,
      CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE NEW.properties END
    );
  ELSE
    INSERT INTO db_change_log (user_id, batch_id, actor, why, kind, op, note_id, old, new)
    VALUES (
      CASE WHEN TG_OP = 'DELETE' THEN OLD.user_id ELSE NEW.user_id END,
      b::uuid, actor, why, 'link', TG_OP,
      CASE WHEN TG_OP = 'DELETE' THEN OLD.from_row_id ELSE NEW.from_row_id END,
      CASE WHEN TG_OP = 'INSERT' THEN NULL ELSE to_jsonb(OLD) END,
      CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE to_jsonb(NEW) END
    );
  END IF;
  RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS db_row_props_change_log ON db_row_props;
CREATE TRIGGER db_row_props_change_log
  AFTER INSERT OR UPDATE OR DELETE ON db_row_props
  FOR EACH ROW EXECUTE FUNCTION db_log_change();

DROP TRIGGER IF EXISTS db_relation_links_change_log ON db_relation_links;
CREATE TRIGGER db_relation_links_change_log
  AFTER INSERT OR UPDATE OR DELETE ON db_relation_links
  FOR EACH ROW EXECUTE FUNCTION db_log_change();

NOTIFY pgrst, 'reload schema';
