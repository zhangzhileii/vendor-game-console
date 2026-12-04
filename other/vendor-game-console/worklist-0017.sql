-- 移出工作台队列只影响调度和展示，验算结果继续用于游戏的完成判定。
ALTER TABLE capture_verifications ADD COLUMN queue_dismissed INTEGER NOT NULL DEFAULT 0 CHECK(queue_dismissed IN (0,1));
CREATE TRIGGER show_new_verification_in_queue AFTER UPDATE OF job_id ON capture_verifications
WHEN OLD.queue_dismissed=1 AND NEW.job_id IS NOT OLD.job_id
BEGIN
    UPDATE capture_verifications SET queue_dismissed=0 WHERE game_id=NEW.game_id AND scope=NEW.scope;
END;
