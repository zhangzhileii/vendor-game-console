DROP INDEX one_current_batch;
CREATE UNIQUE INDEX one_active_batch_per_game ON queue_items(game_id) WHERE phase='current';
ALTER TABLE queue_items ADD COLUMN claimed_at INTEGER NOT NULL DEFAULT 0;
ALTER TABLE queue_items ADD COLUMN observed_ids TEXT NOT NULL DEFAULT '[]';
ALTER TABLE queue_items ADD COLUMN closed_ids TEXT NOT NULL DEFAULT '[]';
ALTER TABLE game_status ADD COLUMN mounted_ids TEXT NOT NULL DEFAULT '[]';
ALTER TABLE game_status ADD COLUMN ready_ids TEXT NOT NULL DEFAULT '[]';
ALTER TABLE game_status ADD COLUMN recording_count INTEGER NOT NULL DEFAULT 0;
