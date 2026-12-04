ALTER TABLE worklist_settings ADD COLUMN max_windows INTEGER NOT NULL DEFAULT 10 CHECK(max_windows>=1);
ALTER TABLE spin_runs ADD COLUMN failure_reason TEXT;
ALTER TABLE spin_runs ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
UPDATE spin_runs SET archived=1 WHERE phase='completed';

-- 旧表的 CHECK 把每批窗数固定在 10。重建父子表并保留已有领取和续抓票据。
CREATE TEMP TABLE saved_resume AS SELECT * FROM spin_resume_slots;
DROP TABLE spin_resume_slots;
ALTER TABLE queue_items RENAME TO old_queue_items;
CREATE TABLE queue_items (
    sequence INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL UNIQUE,
    game_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity>=1),
    phase TEXT NOT NULL CHECK(phase IN ('pending','current','unmet','failed','finished','removed')),
    window_ids TEXT NOT NULL DEFAULT '[]',
    owner_tab TEXT,
    claimed_at INTEGER NOT NULL DEFAULT 0,
    observed_ids TEXT NOT NULL DEFAULT '[]',
    closed_ids TEXT NOT NULL DEFAULT '[]',
    resume_group TEXT,
    spin_target INTEGER NOT NULL DEFAULT 0 CHECK(spin_target BETWEEN 0 AND 9999),
    fifo INTEGER,
    priority INTEGER NOT NULL DEFAULT 0,
    family TEXT
);
INSERT INTO queue_items(sequence,batch_id,game_id,quantity,phase,window_ids,owner_tab,claimed_at,
    observed_ids,closed_ids,resume_group,spin_target)
SELECT q.sequence,q.batch_id,q.game_id,q.quantity,q.phase,q.window_ids,q.owner_tab,q.claimed_at,
    q.observed_ids,q.closed_ids,q.resume_group,
    CASE WHEN phase='pending' THEN (SELECT spin_target FROM worklist_settings WHERE id=1)
         ELSE coalesce((SELECT max(s.target) FROM json_each(q.window_ids) w JOIN spin_runs s ON s.window_id=w.value),
              CASE WHEN phase='current' THEN (SELECT spin_target FROM worklist_settings WHERE id=1) ELSE 0 END) END
FROM old_queue_items q;
DROP TABLE old_queue_items;
CREATE INDEX queue_by_phase ON queue_items(phase,priority,sequence);
CREATE INDEX queue_by_game ON queue_items(game_id,phase);

CREATE TABLE queue_slots (
    window_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES queue_items(batch_id),
    position INTEGER NOT NULL,
    goal INTEGER NOT NULL CHECK(goal BETWEEN 0 AND 9999),
    carried INTEGER NOT NULL DEFAULT 0 CHECK(carried BETWEEN 0 AND goal),
    source_id TEXT UNIQUE,
    UNIQUE(batch_id,position)
);
INSERT INTO queue_slots(window_id,batch_id,position,goal)
SELECT w.value,q.batch_id,w.key,coalesce(s.target,q.spin_target)
FROM queue_items q,json_each(q.window_ids) w LEFT JOIN spin_runs s ON s.window_id=w.value;
-- 从最早的源窗口沿旧续抓链累加，保留各窗原始目标和已完成轮数。
WITH RECURSIVE lineage(source_id,batch_id,position,window_id,remaining,goal) AS (
    SELECT r.source_id,r.batch_id,r.position,r.window_id,r.target,s.target FROM saved_resume r
    JOIN spin_runs s ON s.window_id=r.source_id
    WHERE NOT EXISTS(SELECT 1 FROM saved_resume p WHERE p.window_id=r.source_id)
    UNION ALL
    SELECT r.source_id,r.batch_id,r.position,r.window_id,r.target,p.goal
    FROM saved_resume r JOIN lineage p ON p.window_id=r.source_id
)
INSERT INTO queue_slots(window_id,batch_id,position,goal,carried,source_id)
SELECT window_id,batch_id,position,max(goal,remaining),max(0,goal-remaining),source_id FROM lineage WHERE true
ON CONFLICT(window_id) DO UPDATE SET goal=excluded.goal,carried=excluded.carried,source_id=excluded.source_id;
DROP TABLE saved_resume;
-- 过去部分窗口由前端直接打开，没有队列行。保留其来源以供后续查询和续抓。
INSERT INTO queue_items(batch_id,game_id,quantity,phase,window_ids,observed_ids,closed_ids,spin_target)
SELECT s.window_id,s.game_id,1,CASE WHEN s.closed=0 THEN 'current' ELSE 'finished' END,
    json_array(s.window_id),json_array(s.window_id),CASE WHEN s.closed=1 THEN json_array(s.window_id) ELSE '[]' END,s.target
FROM spin_runs s WHERE NOT EXISTS(SELECT 1 FROM queue_slots t WHERE t.window_id=s.window_id);
INSERT INTO queue_slots(window_id,batch_id,position,goal)
SELECT s.window_id,s.window_id,0,s.target FROM spin_runs s
WHERE NOT EXISTS(SELECT 1 FROM queue_slots t WHERE t.window_id=s.window_id);
UPDATE queue_items AS q SET phase='unmet'
WHERE phase='finished' AND EXISTS (
    SELECT 1 FROM queue_slots t LEFT JOIN spin_runs s USING(window_id)
    WHERE t.batch_id=q.batch_id AND t.goal>0 AND coalesce(s.phase,'')<>'completed'
      AND NOT EXISTS(SELECT 1 FROM queue_slots child WHERE child.source_id=t.window_id)
);
