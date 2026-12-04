CREATE TABLE conversion_jobs (
    id INTEGER PRIMARY KEY,
    game_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','success','failed','rejected','removed')),
    progress INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    output TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    finished_at INTEGER,
    owner_pid INTEGER
);
CREATE UNIQUE INDEX conversion_one_active_game ON conversion_jobs(game_id) WHERE status IN ('queued','running');
CREATE UNIQUE INDEX conversion_one_running_job ON conversion_jobs(status) WHERE status='running';
CREATE INDEX conversion_game_history ON conversion_jobs(game_id,id);
