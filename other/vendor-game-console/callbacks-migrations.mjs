import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath } from 'node:url';

const files = ['callbacks-0001-wallet.sql', 'callbacks-0002-launch-rejections.sql','callbacks-0003-spin-round-index.sql'];
const migrations = files.map((name, index) => {
  const sql = readFileSync(new URL(name, import.meta.url), 'utf8').replace(/\r\n?/g, '\n');
  return { version: index + 1, name, sql, sha256: createHash('sha256').update(sql).digest('hex') };
});
const ledger = 'callback_schema_migrations';

function structure(db) {
  const rows = db.prepare(`SELECT type,name,sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'
    AND name <> ? ORDER BY type,name`).all(ledger);
  return JSON.stringify(rows.map(row => [row.type, row.name, row.sql.replace(/\s+/g, ' ').trim()]));
}

// SQLite 会规范化部分 DDL。用同一 SQLite 版本执行已登记 SQL，获得可对照的期望结构。
const expected = (() => {
  const reference = new DatabaseSync(':memory:');
  try {
    const result = [structure(reference)];
    for (const migration of migrations) {
      reference.exec(migration.sql);
      result.push(structure(reference));
    }
    return result;
  } finally { reference.close(); }
})();

function exists(db) { return !!db.prepare("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?").get(ledger); }

function recorded(db) {
  const rows = db.prepare('SELECT version,name,sha256,source FROM callback_schema_migrations ORDER BY version').all();
  for (const [index, row] of rows.entries()) {
    const m = migrations[index];
    if (!m || row.version !== m.version || row.name !== m.name || row.sha256 !== m.sha256) {
      throw new Error('TES 本地钱包 migration 版本或 SHA-256 与记录不符。');
    }
  }
  if (structure(db) !== expected[rows.length]) throw new Error('TES 本地钱包实际结构与已记录版本不符。');
  return rows;
}

export function checkCallbackMigrations(db) {
  if (!exists(db)) throw new Error('TES 本地钱包尚未登记 migration。');
  const rows = recorded(db);
  if (rows.length !== migrations.length) throw new Error('TES 本地钱包仍有待执行 migration。');
  return rows;
}

export function migrateCallbackDatabase(db) {
  db.exec('BEGIN IMMEDIATE');
  try {
    let start = 0;
    if (exists(db)) start = recorded(db).length;
    else {
      const schema = structure(db);
      if (schema !== expected[0] && schema !== expected[1]) {
        throw new Error('现有 SQLite 文件与历史 TES 测试账本结构不匹配。');
      }
      db.exec(`CREATE TABLE callback_schema_migrations (
        version INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL, applied_at INTEGER NOT NULL, source TEXT NOT NULL
      )`);
      if (schema === expected[1]) start = 1;
      if (start) {
        const baseline = migrations[0];
        db.prepare('INSERT INTO callback_schema_migrations VALUES(?,?,?,?,?)')
          .run(baseline.version, baseline.name, baseline.sha256, Date.now(), 'adopted');
      }
    }
    for (const migration of migrations.slice(start)) {
      db.exec(migration.sql);
      db.prepare('INSERT INTO callback_schema_migrations VALUES(?,?,?,?,?)')
        .run(migration.version, migration.name, migration.sha256, Date.now(), 'applied');
    }
    const result = checkCallbackMigrations(db);
    db.exec('COMMIT');
    return result;
  } catch (error) {
    db.exec('ROLLBACK');
    throw error;
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [mode, file] = process.argv.slice(2);
  try {
    if (!['--check', '--apply'].includes(mode) || !file || process.argv.length !== 4) {
      throw new Error('用法：node callbacks-migrations.mjs --check|--apply <本地 SQLite 账本路径>');
    }
    const db = new DatabaseSync(resolve(file), { readOnly: mode === '--check' });
    try {
      db.exec('PRAGMA busy_timeout=4000');
      const rows = mode === '--check' ? checkCallbackMigrations(db) : migrateCallbackDatabase(db);
      console.log(JSON.stringify(rows, null, 2));
    } finally { db.close(); }
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
