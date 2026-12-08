BEGIN;
ALTER TABLE auth.users ADD COLUMN IF NOT EXISTS display_name text;
ALTER TABLE auth.users ADD COLUMN IF NOT EXISTS avatar_url text;
COMMIT;
