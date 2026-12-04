CREATE TABLE collection_waves (
    id INTEGER PRIMARY KEY,
    roster TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK(capacity>0),
    started_at INTEGER NOT NULL
);
CREATE TABLE collection_wave_members (
    roster TEXT NOT NULL, game_id TEXT NOT NULL, original_id TEXT NOT NULL,
    wave_id INTEGER NOT NULL REFERENCES collection_waves(id),
    position INTEGER NOT NULL, task_id TEXT NOT NULL, window_id TEXT NOT NULL,
    PRIMARY KEY(roster,game_id,original_id), UNIQUE(wave_id,position)
);
CREATE INDEX IF NOT EXISTS collection_family ON queue_items(family,game_id);
CREATE INDEX IF NOT EXISTS collection_returned ON queue_slots(returned_to) WHERE returned_to IS NOT NULL;
CREATE TABLE collection_retries (
    roster TEXT NOT NULL, original_id TEXT NOT NULL, carried INTEGER NOT NULL,
    PRIMARY KEY(roster,original_id,carried)
);
