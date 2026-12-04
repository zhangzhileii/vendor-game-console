-- 归档工作单首次达标时才登记自动验算，历史已结束任务保留原有记录。
CREATE TABLE capture_verifications (
  game_id TEXT NOT NULL, scope TEXT NOT NULL, job_id INTEGER REFERENCES conversion_jobs(id), message TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(game_id,scope)
);
ALTER TABLE conversion_jobs ADD COLUMN automatic INTEGER NOT NULL DEFAULT 0;
ALTER TABLE conversion_jobs ADD COLUMN failure_kind TEXT NOT NULL DEFAULT '';
-- 存量窗位须在升级后再次观测到正在录制，或由操作者开启新补抓窗，才进入自动验算。
ALTER TABLE queue_slots ADD COLUMN verify_capture INTEGER NOT NULL DEFAULT 1;
UPDATE queue_slots SET verify_capture=0;
CREATE TRIGGER capture_finished_verification AFTER UPDATE OF phase ON queue_items
WHEN NEW.phase='finished' AND OLD.phase<>'finished' AND EXISTS (
  SELECT 1 FROM queue_slots t WHERE t.batch_id=NEW.batch_id AND t.verify_capture=1 AND t.returned_to IS NULL
    AND NOT EXISTS(SELECT 1 FROM queue_slots child WHERE child.source_id=t.window_id)
)
BEGIN
  INSERT INTO capture_verifications(game_id,scope) VALUES(NEW.game_id,coalesce(NEW.family,NEW.batch_id))
    ON CONFLICT(game_id,scope) DO UPDATE SET job_id=NULL,message='';
END;
