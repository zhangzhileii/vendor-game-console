-- 只保存本次转换器实际报告的阶段，旧任务没有阶段证据时保留空对象。
ALTER TABLE conversion_jobs ADD COLUMN checks_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(checks_json));
ALTER TABLE conversion_jobs ADD COLUMN verification_stage TEXT
  CHECK(verification_stage IS NULL OR verification_stage IN ('preflight','conversion'));
