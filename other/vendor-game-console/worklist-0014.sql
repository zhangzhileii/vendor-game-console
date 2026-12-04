-- 归零只改变工作台统计的起点，转换器和逐局钱包核对继续使用原始记录。
CREATE TABLE spin_counter_epoch (
    id INTEGER PRIMARY KEY CHECK(id=1),
    run_rowid INTEGER NOT NULL DEFAULT 0 CHECK(run_rowid>=0),
    queue_sequence INTEGER NOT NULL DEFAULT 0 CHECK(queue_sequence>=0),
    wallet_rowid INTEGER NOT NULL DEFAULT 0 CHECK(wallet_rowid>=0)
);
INSERT INTO spin_counter_epoch(id) VALUES(1);
