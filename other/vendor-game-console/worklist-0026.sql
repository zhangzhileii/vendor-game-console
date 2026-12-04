-- 终态记录实际产物组件与本次生效的跳过项，先前做过的决定继续保留。
ALTER TABLE conversion_jobs ADD COLUMN artifact_json TEXT CHECK (artifact_json IS NULL OR json_valid(artifact_json));
