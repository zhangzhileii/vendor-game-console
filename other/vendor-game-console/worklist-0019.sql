-- 已验证暖启动奖励结清后，每个录制窗至多再取一次新的入场数据。
ALTER TABLE spin_runs ADD COLUMN reward_entry_sha256 TEXT
  CHECK(reward_entry_sha256 IS NULL OR length(reward_entry_sha256)=64);
