-- 留空沿用录制器原有的无进展和钱包回执等待时间。
ALTER TABLE worklist_settings ADD COLUMN no_spin_seconds INTEGER CHECK(no_spin_seconds IS NULL OR no_spin_seconds>0);
ALTER TABLE worklist_settings ADD COLUMN max_spin_retries INTEGER NOT NULL DEFAULT 2 CHECK(max_spin_retries>=0);
