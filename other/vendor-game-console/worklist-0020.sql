-- 关窗前若本局又有经核实的奖励活动，用此序号撤回过期的超时判定。
ALTER TABLE spin_runs ADD COLUMN reward_timeout_revision INTEGER
  CHECK(reward_timeout_revision IS NULL OR reward_timeout_revision>0);
