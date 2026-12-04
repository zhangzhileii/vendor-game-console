import { createHash, createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { migrateCallbackDatabase } from './callbacks-migrations.mjs';

const operations = new Map([
  ['/api/VerifySession', 'verify'], ['/api/verifySession', 'verify'],
  ['/api/CashGet', 'balance'], ['/api/cashGet', 'balance'],
  ['/api/CashTransferInOut', 'transfer'], ['/api/cashTransferInOut', 'transfer'],
  ['/api/PreBetDecision', 'prebet'], ['/api/preBetDecision', 'prebet'],
  ['/api/v1/callbacks/fp/verifySession', 'verify'], ['/api/v1/callbacks/fp/cashGet', 'balance'],
  ['/api/v1/callbacks/fp/cashTransferInOut', 'transfer'], ['/api/v1/callbacks/fp/preBetDecision', 'prebet'],
]);
const maxUnits = 1_000_000_000_000_000;
const unit = 10_000;
const ok = data => ({ code: 0, data, msg: null });
const fail = (code, msg) => ({ code, data: null, msg });
const invalid = () => fail(3001, 'Invalid parameters');
const invalidSession = () => fail(1300, 'Invalid player session');
const missingPlayer = () => fail(3004, 'Player not found');
const digest = value => createHash('sha256').update(value).digest();
const isText = (value, limit) => typeof value === 'string' && value.length > 0 && value.length <= limit &&
  value.trim() === value && !/[\x00-\x1f\x7f]/.test(value);

function amount(value) {
  if (typeof value !== 'number' && typeof value !== 'string') return null;
  const match = /^(-?)(\d{1,12})(?:\.(\d{1,4}))?$/.exec(String(value));
  if (!match) return null;
  const magnitude = Number(match[2]) * unit + Number((match[3] || '').padEnd(4, '0'));
  if (!Number.isSafeInteger(magnitude) || magnitude > maxUnits) return null;
  return match[1] ? -magnitude : magnitude;
}

function duration(seconds, fallback) {
  const n = seconds ?? fallback;
  if (!Number.isSafeInteger(n) || n <= 0 || n > 31_536_000) throw new Error('TES 模拟钱包的有效期配置无效。');
  return n * 1000;
}

function timestamp(value) {
  if (value === undefined) return true;
  if (typeof value !== 'number' && typeof value !== 'string') return false;
  return /^\d{1,16}$/.test(String(value)) && Number.isSafeInteger(Number(value)) && Number(value) > 0;
}

export function createCallbacks(config, { now = Date.now, onAuthenticatedCallback } = {}) {
  if (typeof config?.stateDir !== 'string' || !config.stateDir) throw new Error('缺少 TES 本地模拟钱包目录。');
  const initial = amount(config.initialBalance ?? 999_999);
  const currency = config.currency;
  if (initial === null || initial < 0 || (currency !== undefined && !/^[A-Z]{3,8}$/.test(currency))) {
    throw new Error('TES 模拟钱包的初始金额或币种配置无效。');
  }
  const enabled = isText(config.operatorToken, 4096) && isText(config.secretKey, 4096);
  const operatorDigest = digest(enabled ? config.operatorToken : '');
  const secretDigest = digest(enabled ? config.secretKey : '');
  const ttl = duration(config.sessionTtlSeconds, 14_400);
  const grace = duration(config.settlementGraceSeconds, 86_400);
  let db;
  const allGameRounds = {counts:new Map(), last:0};
  let currentGameRounds;

  function database() {
    if (db) return db;
    mkdirSync(config.stateDir, { recursive: true, mode: 0o700 });
    const connection = new DatabaseSync(join(config.stateDir, 'tes-test-wallet.sqlite'));
    try {
      connection.exec(`
        PRAGMA busy_timeout=4000;
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        PRAGMA foreign_keys=ON;
      `);
      if (!currency) throw new Error();
      migrateCallbackDatabase(connection);
      const tenant = operatorDigest.toString('hex');
      connection.prepare('INSERT OR IGNORE INTO merchant(id,operator_hash,currency) VALUES(1,?,?)').run(tenant, currency);
      const saved = connection.prepare('SELECT operator_hash,currency FROM merchant WHERE id=1').get();
      if (saved.operator_hash !== tenant || saved.currency !== currency) throw new Error();
      db = connection;
      return db;
    } catch {
      connection.close();
      throw new Error('TES 本地钱包无法打开，请核对测试商户、币种及独立数据目录。');
    }
  }

  function transaction(fn) {
    const conn = database();
    conn.exec('BEGIN IMMEDIATE');
    try {
      const result = fn(conn);
      conn.exec('COMMIT');
      return result;
    } catch (error) {
      conn.exec('ROLLBACK');
      throw error;
    }
  }

  function makeToken(salt) {
    return createHmac('sha256', config.secretKey).update('tes-test-session-v1:' + salt).digest('hex').slice(0, 32);
  }

  function authenticate(body) {
    if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
    const operator = typeof body.operator_token === 'string' ? body.operator_token : '';
    const secret = typeof body.secret_key === 'string' ? body.secret_key : '';
    const matchOperator = timingSafeEqual(digest(operator), operatorDigest);
    const matchSecret = timingSafeEqual(digest(secret), secretDigest);
    return enabled && matchOperator && matchSecret;
  }

  function active(wallet, ts) {
    return wallet && wallet.closed_at === null && wallet.expires_at > ts;
  }

  function canSettle(wallet, ts) {
    return wallet && ts <= Math.min(wallet.closed_at ?? Infinity, wallet.expires_at) + grace;
  }

  function touch(conn, wallet, ts) {
    if (active(wallet, ts)) conn.prepare('UPDATE wallets SET expires_at=? WHERE window_id=?').run(ts + ttl, wallet.window_id);
  }

  function transfer(conn, body, wallet, ts) {
    const bet = amount(body.bet_amount), win = amount(body.win_amount), net = amount(body.transfer_amount);
    if (bet === null || win === null || net === null || bet < 0 || win < 0 || win - bet !== net ||
        !isText(body.bet_id, 100) || !isText(body.parent_bet_id, 100) || !isText(body.game_id, 100) ||
        body.updated_time === undefined || !timestamp(body.updated_time)) return invalid();
    const saved = conn.prepare('SELECT * FROM receipts WHERE bet_id=?').get(body.bet_id);
    if (saved) {
      if (saved.player_name !== body.player_name || saved.game_id !== body.game_id ||
          saved.parent_bet_id !== body.parent_bet_id || saved.bet_units !== bet || saved.win_units !== win) {
        return fail(3001, 'Conflicting bet id');
      }
      return ok({ balance_amount: saved.balance_after / unit, updated_time: saved.updated_at });
    }
    if (!canSettle(wallet, ts)) return invalidSession();
    if (wallet.game_id !== body.game_id) return fail(1402, 'Game not found');
    const parent = conn.prepare('SELECT player_name,game_id FROM receipts WHERE parent_bet_id=? LIMIT 1').get(body.parent_bet_id);
    if (parent && (parent.player_name !== body.player_name || parent.game_id !== body.game_id)) {
      return fail(3001, 'Conflicting parent bet id');
    }
    const balance = wallet.balance_units + net;
    if (balance < 0) return fail(3202, 'Insufficient balance');
    if (balance > maxUnits) return invalid();
    conn.prepare('UPDATE wallets SET balance_units=? WHERE window_id=?').run(balance, wallet.window_id);
    touch(conn, wallet, ts);
    conn.prepare('INSERT INTO receipts(bet_id,parent_bet_id,game_id,player_name,bet_units,win_units,balance_after,updated_at) VALUES(?,?,?,?,?,?,?,?)')
      .run(body.bet_id, body.parent_bet_id, body.game_id, body.player_name, bet, win, balance, ts);
    return ok({ balance_amount: balance / unit, updated_time: ts });
  }

  return {
    ready: enabled && Boolean(currency),
    lastLaunchRejection() {
      if (!enabled || !currency) return null;
      return database().prepare(`SELECT r.vendor_code AS code,r.category,w.closed_at AS at
        FROM launch_rejections r JOIN wallets w USING(window_id)
        WHERE w.closed_at IS NOT NULL ORDER BY w.closed_at DESC LIMIT 1`).get() || null;
    },
    unclosedGames() {
      return enabled ? database().prepare('SELECT DISTINCT game_id FROM wallets WHERE closed_at IS NULL AND expires_at>=?').all(now()-grace).map(r=>'tes-'+r.game_id) : [];
    },
    settlingWindows() {
      if (!enabled) return [];
      const cutoff=now()-grace;
      return database().prepare('SELECT window_id FROM wallets WHERE expires_at>=? AND (closed_at IS NULL OR closed_at>=?)')
        .all(cutoff,cutoff).map(r=>r.window_id);
    },
    hasWindow(windowId) {
      return enabled && Boolean(database().prepare('SELECT 1 FROM wallets WHERE window_id=?').get(windowId));
    },
    walletClosed(windowId) {
      return database().prepare('SELECT closed_at FROM wallets WHERE window_id=?').get(windowId)?.closed_at != null;
    },
    matchesArchivedSettlement(p) {
      const units=amount(p.recoveredBalance);
      if (!enabled || !currency || units===null || !Number.isSafeInteger(p.expected) ||
          !['vendor_rejected','reward_settled'].includes(p.proofType) ||
          (p.proofType==='vendor_rejected' && !p.rejectedSid)) return false;
      // 关窗宽限期仍可收到迟到余额变动，每次补位与领票都重读同一钱包快照。
      return !!database().prepare(`SELECT 1 FROM wallets w WHERE w.window_id=? AND w.game_id=? AND w.closed_at IS NOT NULL AND w.balance_units=?
        AND (SELECT count(DISTINCT parent_bet_id) FROM receipts WHERE game_id=w.game_id AND player_name=w.player_name AND bet_units>0)=?
        AND (SELECT bet_id FROM receipts WHERE game_id=w.game_id AND player_name=w.player_name ORDER BY rowid DESC LIMIT 1)=?
        AND (SELECT balance_after FROM receipts WHERE game_id=w.game_id AND player_name=w.player_name ORDER BY rowid DESC LIMIT 1)=?
        AND NOT EXISTS (SELECT 1 FROM receipts WHERE game_id=w.game_id AND player_name=w.player_name AND (bet_id=? OR parent_bet_id=?))`)
        .get(p.window,p.game.slice(4),units,p.expected,p.lastSettledSid,units,p.rejectedSid,p.rejectedSid);
    },
    walletActive(windowId,gameId) {
      const wallet=database().prepare('SELECT expires_at,closed_at FROM wallets WHERE window_id=? AND game_id=?').get(windowId,gameId);
      return Boolean(active(wallet,now()));
    },
    confirmedSpinRounds(windowId) {
      if (!enabled || !currency) return null;
      const row = database().prepare(`SELECT (SELECT count(DISTINCT r.parent_bet_id) FROM receipts r
        WHERE r.player_name=w.player_name AND r.game_id=w.game_id AND r.bet_units>0) AS rounds
        FROM wallets w WHERE w.window_id=?`).get(windowId);
      return row?.rounds ?? null;
    },
    withUnsettledRejection(windowId, gameId, baseline, sid, recoveredBalance, release, matchLastSettled=false, settlements=null) {
      const units=amount(recoveredBalance);
      if (!enabled || !currency || units===null || units<0 || !Number.isSafeInteger(baseline) || baseline<0 ||
            typeof sid!=='string' || !/^[0-9]{1,24}$/.test(sid)) return false;
      // 钱包加写锁后同时核对余额、已扣注的父局和拒绝局号，期间不能插入迟到的回执。
      return transaction(conn=>{
        const wallet=conn.prepare('SELECT * FROM wallets WHERE window_id=? AND game_id=?').get(windowId,gameId);
        if (!active(wallet,now()) || wallet.balance_units!==units) return false;
          if (matchLastSettled) {
            const last=conn.prepare(`SELECT bet_id,balance_after FROM receipts WHERE player_name=? AND game_id=?
              ORDER BY rowid DESC LIMIT 1`).get(wallet.player_name,gameId);
            if (!last || last.bet_id!==sid || last.balance_after!==units) return false;
          } else if (conn.prepare(`SELECT 1 FROM receipts WHERE player_name=? AND game_id=?
              AND (bet_id=? OR parent_bet_id=?) LIMIT 1`).get(wallet.player_name,gameId,sid,sid)) return false;
        if (settlements) {
          const latest=conn.prepare(`SELECT parent_bet_id FROM receipts WHERE player_name=? AND game_id=? AND bet_units>0
            GROUP BY parent_bet_id ORDER BY min(rowid) DESC LIMIT ?`).all(wallet.player_name,gameId,settlements.length).reverse();
          if (latest.length!==settlements.length) return false;
          const receipts=conn.prepare(`SELECT bet_id,bet_units,win_units,balance_after FROM receipts
            WHERE player_name=? AND game_id=? AND parent_bet_id=? ORDER BY rowid`);
          for (const [i,{parent,ledger}] of settlements.entries()) {
            if (latest[i].parent_bet_id!==parent) return false;
            const rows=receipts.all(wallet.player_name,gameId,parent);
            if (rows.length!==ledger.length || rows.some((row,index)=>{
              const [id,bet,win,balance]=ledger[index];
              return row.bet_id!==id || row.bet_units!==bet || row.win_units!==win || row.balance_after!==balance;
            })) return false;
          }
        }
        const {rounds}=conn.prepare(`SELECT count(DISTINCT parent_bet_id) AS rounds FROM receipts
          WHERE player_name=? AND game_id=? AND bet_units>0`).get(wallet.player_name,gameId);
        return rounds===baseline && release();
      });
    },
    confirmedRoundsByGame(walletStart=0) {
      if (walletStart && currentGameRounds?.start !== walletStart)
        currentGameRounds = {start:walletStart,counts:new Map(),last:0};
      const counter = walletStart ? currentGameRounds : allGameRounds;
      if (!enabled || !currency) return counter.counts;
      const conn = database();
      const last = conn.prepare('SELECT coalesce(max(rowid),0) AS id FROM receipts').get().id;
      if (last > counter.last) {
        // 回执只追加。同一玩家、游戏及父局只在首笔正投注时计数，手动旋转也在内。
        const added = conn.prepare(`SELECT r.game_id,count(*) AS rounds FROM receipts r
          JOIN wallets w ON w.player_name=r.player_name AND w.game_id=r.game_id
          WHERE w.rowid>? AND r.rowid>? AND r.rowid<=? AND r.bet_units>0 AND NOT EXISTS (
            SELECT 1 FROM receipts prior WHERE prior.player_name=r.player_name AND prior.game_id=r.game_id
            AND prior.parent_bet_id=r.parent_bet_id AND prior.bet_units>0 AND prior.rowid<r.rowid)
          GROUP BY r.game_id`).all(walletStart,counter.last,last);
        for (const row of added) counter.counts.set(row.game_id,(counter.counts.get(row.game_id) || 0)+row.rounds);
        counter.last = last;
      }
      return counter.counts;
    },
    issue(windowId, gameId) {
      if (!enabled || !currency) throw new Error('需先配置 TES 测试商户凭据和币种。');
      if (!isText(windowId, 128) || !isText(gameId, 100)) throw new Error('测试窗口或厂商游戏编号无效。');
      return transaction(conn => {
        const ts = now();
        const existing = conn.prepare('SELECT * FROM wallets WHERE window_id=?').get(windowId);
        if (existing) {
          if (existing.game_id !== gameId) throw new Error('窗口与原游戏不匹配。');
          const rejection = conn.prepare('SELECT vendor_code AS vendorCode,category FROM launch_rejections WHERE window_id=?').get(windowId);
          if (rejection) return { existing: true, rejection };
          const token = makeToken(existing.salt);
          if (!active(existing, ts) || digest(token).toString('hex') !== existing.session_hash) {
            throw new Error('原测试窗口会话不可重新分配。');
          }
          return { token, playerName: existing.player_name, existing: true };
        }
        const salt = randomBytes(24).toString('hex');
        const token = makeToken(salt);
        const playerName = 'tes' + randomBytes(7).toString('hex');
        conn.prepare('INSERT INTO wallets(window_id,game_id,player_name,salt,session_hash,balance_units,expires_at) VALUES(?,?,?,?,?,?,?)')
          .run(windowId, gameId, playerName, salt, digest(token).toString('hex'), initial, ts + ttl);
        return { token, playerName, existing: false };
      });
    },
    recordLaunchRejection(windowId, gameId, vendorCode, category) {
      if (!enabled || !Number.isSafeInteger(vendorCode) || vendorCode === 0) throw new Error('拒绝记录无效。');
      const saved = database().prepare(`INSERT INTO launch_rejections (window_id, vendor_code, category)
        SELECT window_id, ?, ? FROM wallets WHERE window_id=? AND game_id=?
        ON CONFLICT(window_id) DO NOTHING`).run(vendorCode, category, windowId, gameId);
      if (!saved.changes) {
        const prior = database().prepare(`SELECT vendor_code, category FROM launch_rejections
          JOIN wallets USING(window_id) WHERE window_id=? AND game_id=?`).get(windowId, gameId);
        if (!prior || prior.vendor_code !== vendorCode || prior.category !== category) throw new Error('拒绝记录与原窗口不一致。');
      }
    },
    close(windowId) {
      if (enabled && currency && isText(windowId, 128)) {
        database().prepare('UPDATE wallets SET closed_at=? WHERE window_id=? AND closed_at IS NULL').run(now(), windowId);
      }
    },
    handle(path, body) {
      if (!authenticate(body)) return fail(1204, 'Invalid FP credentials');
      const operation = operations.get(path);
      if (!operation) return invalid();
      try {
        let activeWindow;
        const result=transaction(conn => {
          const ts = now();
          if (operation === 'verify') {
            const token = body.operator_player_session;
            if (typeof token !== 'string' || !/^[a-f0-9]{32}$/.test(token)) return invalidSession();
            const wallet = conn.prepare('SELECT * FROM wallets WHERE session_hash=?').get(digest(token).toString('hex'));
            if (!active(wallet, ts)) return invalidSession();
            touch(conn, wallet, ts);
            activeWindow=wallet.window_id;
            return ok({ currency, player_name: wallet.player_name, balance_amount: wallet.balance_units / unit });
          }
          if (!isText(body.player_name, 254)) return invalid();
          const wallet = conn.prepare('SELECT * FROM wallets WHERE player_name=?').get(body.player_name);
          if (!wallet) return missingPlayer();
          if (active(wallet,ts)) activeWindow=wallet.window_id;
          if (operation === 'transfer') return transfer(conn, body, wallet, ts);
          if (operation === 'prebet') {
            const stake = amount(body.bet_amount);
            if (!['NORMAL', 'SURE_WIN', 'FREE_SPIN', 'BUY_FREE_SPIN'].includes(body.type) ||
                body.timestamp === undefined || !timestamp(body.timestamp) || stake === null || stake < 0) return invalid();
            if (!active(wallet, ts)) return invalidSession();
            if (stake > wallet.balance_units) return fail(3202, 'Insufficient available balance');
            // 本地测试钱包没有充值与流水数据，使用 sdsslot 的 INSUFFICIENT_INPUT 回退值。
            touch(conn, wallet, ts);
            return ok({ maxWinMulti: [-1, 0] });
          }
          if (!timestamp(body.timestamp) || !timestamp(body.ts)) return invalid();
          if (!canSettle(wallet, ts)) return invalidSession();
          touch(conn, wallet, ts);
          return ok({ balance_amount: wallet.balance_units / unit, currency_code: currency, updated_time: ts });
        });
        if (activeWindow && result.code === 0) {
          try { onAuthenticatedCallback?.(activeWindow); } catch { /* 连接指示异常不影响已提交的钱包结果。 */ }
        }
        return result;
      } catch { return fail(1200, 'Internal error'); }
    },
    dispose() { db?.close(); db = undefined; },
  };
}
