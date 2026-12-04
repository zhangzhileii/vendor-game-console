ALTER TABLE conversion_jobs ADD COLUMN delivery_sha256 TEXT NOT NULL DEFAULT '';
CREATE TABLE gtt_publications (
  id INTEGER PRIMARY KEY,
  conversion_id INTEGER NOT NULL REFERENCES conversion_jobs(id),
  environment_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('running','success','failed')),
  stage TEXT NOT NULL,
  message TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}',
  created_at INTEGER NOT NULL,
  finished_at INTEGER
);
CREATE UNIQUE INDEX publication_active ON gtt_publications(status) WHERE status='running';
