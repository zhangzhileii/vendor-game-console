-- 经原包和原钱包双重核实的结算证据，独立于重入导航的采集摘要。
CREATE TABLE archived_run_settlements (
  window_id TEXT PRIMARY KEY REFERENCES spin_runs(window_id),
  evidence TEXT NOT NULL CHECK (json_valid(evidence) AND json_extract(evidence,'$.window') IS window_id),
  verified_at INTEGER NOT NULL
);
