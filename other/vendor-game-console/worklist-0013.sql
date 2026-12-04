-- 工作台新建任务默认按该款条件收集。迁移前已经创建的任务和窗口沿用固定局数。
ALTER TABLE worklist_settings ADD COLUMN spin_mode TEXT NOT NULL DEFAULT 'dynamic' CHECK(spin_mode IN ('fixed','dynamic'));
ALTER TABLE queue_items ADD COLUMN spin_mode TEXT NOT NULL DEFAULT 'fixed' CHECK(spin_mode IN ('fixed','dynamic'));
ALTER TABLE spin_runs ADD COLUMN spin_mode TEXT NOT NULL DEFAULT 'fixed' CHECK(spin_mode IN ('fixed','dynamic'));
ALTER TABLE spin_runs ADD COLUMN ready_entry INTEGER;
ALTER TABLE spin_runs ADD COLUMN capture_issue TEXT;
ALTER TABLE spin_runs ADD COLUMN claim_response_sha256 TEXT;
ALTER TABLE spin_runs ADD COLUMN ready_response_sha256 TEXT;
