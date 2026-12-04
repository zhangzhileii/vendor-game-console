-- 同一抓取窗对缺失初始化最多补录一次，重新连接控制台后继续沿用此记录。
ALTER TABLE spin_runs ADD COLUMN entry_retry INTEGER NOT NULL DEFAULT 0 CHECK(entry_retry IN (0,1));
