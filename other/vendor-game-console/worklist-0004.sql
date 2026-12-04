ALTER TABLE spin_runs ADD COLUMN recorder_group TEXT;
ALTER TABLE spin_runs ADD COLUMN interrupted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE queue_items ADD COLUMN resume_group TEXT;
DROP INDEX one_pending_game;
CREATE UNIQUE INDEX one_pending_game ON queue_items(game_id) WHERE phase='pending' AND resume_group IS NULL;
CREATE TABLE spin_resume_slots (
    source_id TEXT PRIMARY KEY REFERENCES spin_runs(window_id),
    batch_id TEXT NOT NULL REFERENCES queue_items(batch_id),
    position INTEGER NOT NULL,
    window_id TEXT NOT NULL UNIQUE,
    target INTEGER NOT NULL CHECK(target BETWEEN 1 AND 9999),
    UNIQUE (batch_id, position)
);

-- 旧录制器已在队列里保存同一总窗口的归属。只导入最近一组，读取时再核对归档和钱包。
UPDATE spin_runs AS s SET recorder_group=(
    SELECT substr(q.owner_tab,1,32) FROM queue_items q, json_each(q.window_ids) w
    WHERE w.value=s.window_id AND length(q.owner_tab)=64 LIMIT 1
);
UPDATE spin_runs SET interrupted=2
WHERE closed=1 AND phase IN ('cancelled','not_entered') AND confirmed<target AND batch_id IS NOT NULL
  AND recorder_group=(SELECT recorder_group FROM spin_runs WHERE recorder_group IS NOT NULL ORDER BY revision DESC LIMIT 1);
CREATE INDEX spin_runs_interrupted_group ON spin_runs(recorder_group,revision) WHERE interrupted<>0;
