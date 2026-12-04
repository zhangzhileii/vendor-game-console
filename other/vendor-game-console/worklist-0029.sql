-- 同一结算原包只能解除一次超时停转，进程重启后同样保留这条边界。
ALTER TABLE spin_runs ADD COLUMN recovered_spin_sha256 TEXT
  CHECK(recovered_spin_sha256 IS NULL OR length(recovered_spin_sha256)=64);
