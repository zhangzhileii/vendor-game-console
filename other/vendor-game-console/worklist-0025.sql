-- 旧任务保留原验收结果。暂停任务占用本游戏的队列位置，释放转换进程。
ALTER TABLE conversion_jobs ADD COLUMN interactive INTEGER NOT NULL DEFAULT 0;
ALTER TABLE conversion_jobs ADD COLUMN decision_json TEXT CHECK (json_valid(decision_json));
ALTER TABLE conversion_jobs ADD COLUMN skipped_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(skipped_json));
ALTER TABLE conversion_jobs ADD COLUMN delivery_mode TEXT NOT NULL DEFAULT 'verified' CHECK (delivery_mode IN ('verified','manual'));
ALTER TABLE conversion_jobs ADD COLUMN resume_requested INTEGER NOT NULL DEFAULT 0;
UPDATE conversion_jobs SET interactive=1 WHERE automatic=0 AND status='queued';
CREATE TABLE conversion_events (
  id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES conversion_jobs(id),
  stage TEXT NOT NULL, state TEXT NOT NULL, message TEXT NOT NULL, progress INTEGER NOT NULL, at INTEGER NOT NULL,
  UNIQUE(job_id,stage,state,message)
);
