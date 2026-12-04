-- 保存曾经有原件或已进场的事实。人工标签和开窗请求都不能提供该证据。
CREATE TABLE game_capture_history (game_id TEXT PRIMARY KEY);
INSERT OR IGNORE INTO game_capture_history(game_id)
SELECT game_id FROM spin_runs WHERE entered=1 OR confirmed>0;
INSERT OR IGNORE INTO game_capture_history(game_id)
SELECT game_id FROM game_status WHERE capture_status='success' OR json_array_length(ready_ids)>0;
CREATE TRIGGER remember_spin_entry AFTER UPDATE OF entered,confirmed ON spin_runs
WHEN (OLD.entered=0 AND NEW.entered=1) OR (OLD.confirmed=0 AND NEW.confirmed>0)
BEGIN
    INSERT OR IGNORE INTO game_capture_history(game_id) VALUES(NEW.game_id);
END;
