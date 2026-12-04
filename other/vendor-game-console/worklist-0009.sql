-- 开窗失败的优先重试归还给原窗位。保留失败尝试和原因，释放 source_id 供下次重试。
ALTER TABLE queue_slots ADD COLUMN returned_to TEXT;
ALTER TABLE queue_slots ADD COLUMN launch_issue TEXT;
CREATE INDEX queue_slots_returned ON queue_slots(returned_to) WHERE returned_to IS NOT NULL;
