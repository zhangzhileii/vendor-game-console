-- 按游戏和入口版本合并开发任务；窗口和原队列票据仍各自保存。
CREATE TABLE adaptation_tasks (
    id INTEGER PRIMARY KEY,
    game_id TEXT NOT NULL,
    version TEXT NOT NULL,
    kind TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_sha TEXT,
    window_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    updated INTEGER NOT NULL,
    UNIQUE(game_id, version)
);
ALTER TABLE spin_runs ADD COLUMN adaptation_id INTEGER REFERENCES adaptation_tasks(id);
ALTER TABLE spin_runs ADD COLUMN deferred_action TEXT;
ALTER TABLE spin_runs ADD COLUMN deferred_entry INTEGER;
