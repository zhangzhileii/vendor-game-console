CREATE TABLE game_status (
    game_id TEXT PRIMARY KEY,
    manual_status TEXT,
    capture_status TEXT NOT NULL DEFAULT 'unseen',
    launch_failed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE queue_items (
    sequence INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL UNIQUE,
    game_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 10),
    phase TEXT NOT NULL CHECK(phase IN ('pending','current','finished','removed')),
    window_ids TEXT NOT NULL DEFAULT '[]',
    owner_tab TEXT
);
CREATE UNIQUE INDEX one_pending_game ON queue_items(game_id) WHERE phase='pending';
CREATE UNIQUE INDEX one_current_batch ON queue_items(phase) WHERE phase='current';
CREATE TABLE worklist_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    auto_enqueue INTEGER NOT NULL DEFAULT 0
);
INSERT INTO worklist_settings (id) VALUES (1);
