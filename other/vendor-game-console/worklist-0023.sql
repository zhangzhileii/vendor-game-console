-- 消息按游戏、阶段、原因和修订合并；各窗口、归档和转换作业的来源单独保存。
CREATE TABLE game_messages (
  id INTEGER PRIMARY KEY, game_id TEXT NOT NULL, stage TEXT NOT NULL, code TEXT NOT NULL,
  detail TEXT NOT NULL, version TEXT NOT NULL DEFAULT '',
  first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL, occurrences INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','claimed','resolved')),
  worker TEXT, lease_token TEXT, lease_until INTEGER, claimed_occurrences INTEGER,
  resolution TEXT, resolved_at INTEGER
);
CREATE UNIQUE INDEX game_message_active ON game_messages(game_id, stage, code, detail, version) WHERE status != 'resolved';
CREATE INDEX game_message_poll ON game_messages(game_id,status,id);
CREATE TABLE game_recorder_symptoms (game_id TEXT NOT NULL,detail TEXT NOT NULL,PRIMARY KEY(game_id,detail));
CREATE TABLE game_message_sources (
  message_id INTEGER NOT NULL REFERENCES game_messages(id), window_id TEXT NOT NULL,
  recording TEXT NOT NULL, job_id INTEGER NOT NULL, first_sha TEXT NOT NULL, last_sha TEXT NOT NULL,
  PRIMARY KEY(message_id,window_id,recording,job_id)
);
-- 写入视图的操作与引发故障的业务记录一起提交。仅更新同窗样本的哈希不会产生新的待修任务。
CREATE VIEW game_message_input(game_id,stage,code,detail,version,ts,window_id,recording,job_id,sha) AS
  SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER record_game_message INSTEAD OF INSERT ON game_message_input BEGIN
  INSERT INTO game_messages(game_id,stage,code,detail,version,first_seen,last_seen)
  VALUES(NEW.game_id,NEW.stage,NEW.code,substr(NEW.detail,1,2000),coalesce(NEW.version,''),NEW.ts,NEW.ts)
  ON CONFLICT(game_id,stage,code,detail,version) WHERE status!='resolved'
  DO UPDATE SET last_seen=max(last_seen,excluded.last_seen), occurrences=occurrences+1;
  INSERT INTO game_message_sources(message_id,window_id,recording,job_id,first_sha,last_sha)
  SELECT id,coalesce(NEW.window_id,''),coalesce(NEW.recording,''),coalesce(NEW.job_id,0),coalesce(NEW.sha,''),coalesce(NEW.sha,'') FROM game_messages
  WHERE game_id=NEW.game_id AND stage=NEW.stage AND code=NEW.code AND detail=substr(NEW.detail,1,2000) AND version=coalesce(NEW.version,'') AND status!='resolved'
  ON CONFLICT(message_id,window_id,recording,job_id) DO UPDATE SET last_sha=excluded.last_sha;
END;

CREATE VIEW game_message_spin_input AS
 SELECT game_id,'spin' AS stage,coalesce(failure_reason,'workspace_interrupted') AS code,
  coalesce(nullif(capture_issue,''),failure_reason,'录制工作台中断') AS detail,NULL AS version,
  cast(unixepoch('subsec')*1000 AS INTEGER) AS ts,window_id,batch_id AS recording,NULL AS job_id,NULL AS sha
 FROM spin_runs WHERE (failure_reason IS NOT NULL AND failure_reason!='receipt_arrived') OR interrupted!=0;
CREATE TRIGGER message_spin AFTER UPDATE OF failure_reason,capture_issue,interrupted ON spin_runs
 WHEN NEW.failure_reason IS NOT OLD.failure_reason OR NEW.capture_issue IS NOT OLD.capture_issue OR NEW.interrupted!=OLD.interrupted BEGIN
 INSERT INTO game_message_input SELECT * FROM game_message_spin_input WHERE window_id=NEW.window_id;
END;
CREATE VIEW game_message_entry_input AS
 SELECT q.game_id,'launch' AS stage,'launch_issue' AS code,s.launch_issue AS detail,NULL AS version,
  cast(unixepoch('subsec')*1000 AS INTEGER) AS ts,s.window_id,NULL AS recording,NULL AS job_id,NULL AS sha
 FROM queue_slots s JOIN queue_items q USING(batch_id) WHERE length(s.launch_issue)>0;
CREATE TRIGGER message_entry AFTER UPDATE OF launch_issue ON queue_slots WHEN NEW.launch_issue IS NOT OLD.launch_issue BEGIN
 INSERT INTO game_message_input SELECT * FROM game_message_entry_input WHERE window_id=NEW.window_id;
END;
CREATE VIEW game_message_adapter_input AS
 SELECT game_id,'adapter' AS stage,kind AS code,reason AS detail,version,updated AS ts,window_id,batch_id AS recording,NULL AS job_id,evidence_sha AS sha
 FROM adaptation_tasks WHERE kind!='verified';
CREATE TRIGGER message_adapter_insert AFTER INSERT ON adaptation_tasks BEGIN
 INSERT INTO game_message_input SELECT * FROM game_message_adapter_input WHERE game_id=NEW.game_id AND version=NEW.version;
END;
CREATE TRIGGER message_adapter_update AFTER UPDATE ON adaptation_tasks WHEN NEW.kind!='verified' AND (NEW.kind IS NOT OLD.kind OR NEW.reason IS NOT OLD.reason OR NEW.window_id IS NOT OLD.window_id OR NEW.batch_id IS NOT OLD.batch_id) BEGIN
 INSERT INTO game_message_input SELECT * FROM game_message_adapter_input WHERE game_id=NEW.game_id AND version=NEW.version;
END;
CREATE VIEW game_message_conversion_input AS
 SELECT game_id,'conversion' AS stage,coalesce(nullif(verification_stage,''),'conversion') AS code,
  coalesce(nullif(message,''),'转换作业失败') AS detail,revision AS version,coalesce(finished_at,created_at) AS ts,
  NULL AS window_id,NULL AS recording,id AS job_id,NULL AS sha FROM conversion_jobs WHERE status IN ('failed','rejected');
CREATE TRIGGER message_conversion_insert AFTER INSERT ON conversion_jobs BEGIN
 INSERT INTO game_message_input SELECT * FROM game_message_conversion_input WHERE job_id=NEW.id;
END;
CREATE TRIGGER message_conversion_update AFTER UPDATE OF status,message ON conversion_jobs
 WHEN NEW.status IS NOT OLD.status OR NEW.message IS NOT OLD.message BEGIN
 INSERT INTO game_message_input SELECT * FROM game_message_conversion_input WHERE job_id=NEW.id;
END;
-- 首次升级将现存证据登记一次。旧 Spin 和签发记录没有故障时间，ts 为登记时间。
INSERT INTO game_message_input SELECT * FROM game_message_spin_input;
INSERT INTO game_message_input SELECT * FROM game_message_entry_input;
INSERT INTO game_message_input SELECT * FROM game_message_adapter_input;
INSERT INTO game_message_input SELECT * FROM game_message_conversion_input;
