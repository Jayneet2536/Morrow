BEGIN;
ALTER TABLE feed.comments ADD COLUMN IF NOT EXISTS parent_id uuid;
ALTER TABLE feed.comments ADD COLUMN IF NOT EXISTS deleted_at timestamptz;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
        WHERE conrelid = 'feed.comments'::regclass AND conname = 'comments_parent_same_post') THEN
        ALTER TABLE feed.comments ADD CONSTRAINT comments_post_and_id UNIQUE (post_id, id);
        ALTER TABLE feed.comments ADD CONSTRAINT comments_parent_same_post
            FOREIGN KEY (post_id, parent_id) REFERENCES feed.comments (post_id, id);
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS comments_thread_order
    ON feed.comments (post_id, parent_id, created_at DESC, id DESC);
COMMIT;
