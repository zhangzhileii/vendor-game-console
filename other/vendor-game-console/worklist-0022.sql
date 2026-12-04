ALTER TABLE worklist_settings ADD COLUMN entry_seconds INTEGER NOT NULL DEFAULT 90 CHECK(entry_seconds>0);
