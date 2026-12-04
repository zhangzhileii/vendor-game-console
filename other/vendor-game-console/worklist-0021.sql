-- 首屏加载并发与可同时在场的总窗数分别设置。
ALTER TABLE worklist_settings ADD COLUMN load_concurrency INTEGER NOT NULL DEFAULT 4
  CHECK(load_concurrency >= 1);
UPDATE worklist_settings SET load_concurrency = min(load_concurrency, max_windows);
