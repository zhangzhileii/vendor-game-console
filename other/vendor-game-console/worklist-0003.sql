ALTER TABLE worklist_settings ADD COLUMN spin_target INTEGER NOT NULL DEFAULT 0 CHECK(spin_target BETWEEN 0 AND 9999);
CREATE TABLE spin_runs (
    window_id TEXT PRIMARY KEY,
    game_id TEXT NOT NULL,
    target INTEGER NOT NULL CHECK(target BETWEEN 1 AND 9999),
    confirmed INTEGER NOT NULL DEFAULT 0 CHECK(confirmed BETWEEN 0 AND target),
    entered INTEGER NOT NULL DEFAULT 0,
    phase TEXT NOT NULL DEFAULT 'loading',
    pending TEXT,
    baseline INTEGER,
    batch_id TEXT,
    closed INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX spin_runs_game ON spin_runs(game_id);
CREATE INDEX spin_runs_revision ON spin_runs(revision);
