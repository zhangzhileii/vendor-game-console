import { createHash, randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';

export const maxWindows = 10;
import {activeProtocol, liveManualConditions, manualConditions, panelConditions, panelFacts, panelsArchived,readyNavigation} from './panel-conditions.mjs';
import {createGameMessages,spinIssueLabels as errorLabels} from './game-messages.mjs';
import {createSpinRuns} from './spin-runs.mjs';
import {createCollectionWaves} from './collection-waves.mjs';
import {createBatchSampling,supplementalStop} from './batch-sampling.mjs';
import {createSpinRecovery} from './worklist-recovery.mjs';
import {storedChecks} from './conversion-checks.mjs';
import {createConversionQueue} from './conversion-queue.mjs';
import {createPublications} from './publication-jobs.mjs';
const statuses = new Set(['unseen', 'recording', 'not_entered', 'unmet', 'failed', 'success', 'completed','rework']);
const newId = () => randomBytes(16).toString('hex');
const problem = (statusCode, message) => Object.assign(new Error(message), {statusCode});
const migrations = ['./worklist-0001.sql','./worklist-0002.sql','./worklist-0003.sql','./worklist-0004.sql','./worklist-0005.sql','./worklist-0006.sql','./worklist-0007.sql','./worklist-0008.sql','./worklist-0009.sql','./worklist-0010.sql','./worklist-0011.sql','./worklist-0012.sql','./worklist-0013.sql','./worklist-0014.sql','./worklist-0015.sql','./worklist-0016.sql','./worklist-0017.sql','./worklist-0018.sql','./worklist-0019.sql','./worklist-0020.sql','./worklist-0021.sql','./worklist-0022.sql','./worklist-0023.sql','./worklist-0024.sql','./worklist-0025.sql','./worklist-0026.sql','./worklist-0027.sql','./worklist-0028.sql','./worklist-0029.sql'].map(name => {
  const sql = readFileSync(new URL(name,import.meta.url),'utf8');
  return {sql,checksum:createHash('sha256').update(sql).digest('hex')};
});
const validId = id => typeof id === 'string' && /^[a-f0-9]{32}$/.test(id);
const launchGrace = 30000;

function transaction(db, action) {
  db.exec('BEGIN IMMEDIATE');
  try {
    const result = action();
    db.exec('COMMIT');
    return result;
  } catch (error) {
    db.exec('ROLLBACK');
    throw error;
  }
}

function migrate(db, initialSpinTarget) {
  transaction(db, () => {
    const tables = db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").all();
    if (!tables.length) {
      db.exec('CREATE TABLE worklist_migrations(version INTEGER PRIMARY KEY, checksum TEXT NOT NULL)');
    }
    const applied = db.prepare('SELECT version,checksum FROM worklist_migrations ORDER BY version').all();
    if (applied.some((row,i) => row.version !== i+1 || row.checksum !== migrations[i]?.checksum))
      throw new Error('工作单数据库迁移版本或校验和不匹配。');
    for (let i=applied.length; i<migrations.length; i++) {
      db.exec(migrations[i].sql);
      db.prepare('INSERT INTO worklist_migrations VALUES(?,?)').run(i+1,migrations[i].checksum);
    }
    if (!tables.length && initialSpinTarget>0)
      db.prepare("UPDATE worklist_settings SET spin_target=?, spin_mode='dynamic' WHERE id=1").run(initialSpinTarget);
  });
}

function captureStatus(row, hasLivePanel) {
  if (hasLivePanel || row.open_windows?.some(window => window.ready === true)) return 'recording';
  if (row.errors.length) return 'failed';
  if (row.available && row.session_count > 0) return row.file_count > 0 ? 'success' : 'failed';
  return 'unseen';
}

function batch(row, tab, totals, issues) {
  if (!row) return null;
  const ownedByTab = row.phase === 'current' && row.owner_tab === tab;
  const progress = totals.get(row.batch_id);
  const blocked = row.phase==='unmet' || row.phase==='failed';
  return {id:row.batch_id, gameId:row.game_id, quantity:blocked && progress ? progress.slot_count : row.quantity, ownedByTab,
    phase:row.phase,spinMode:row.spin_mode, priority:!!row.priority, confirmed:progress?.confirmed || 0,
    target:progress?.target ?? row.quantity*row.spin_target,
    ...(progress?.archived_slots ? {archivedWindows:progress.archived_slots} : {}),
    ...(blocked && issues.get(row.batch_id)),
    ...(row.resume_group ? {resumeGroup:row.resume_group} : {}),
    windowIds:ownedByTab ? JSON.parse(row.window_ids) : [],closedWindowIds:ownedByTab ? JSON.parse(row.closed_ids) : []};
}

export function createWorklist(gameIds, {stateDir, initialSpinTarget=0, captureReader, deviceQueue, signingWindows=()=>[], readRounds=()=>null, walletClosed=()=>false, withUnsettledRejection, merchantMode=()=>'default', setupRestored=()=>false, matchesArchivedSettlement=()=>false, now=Date.now} = {}) {
  const ids = new Set(gameIds);
  if (stateDir) mkdirSync(stateDir, {recursive:true});
  const db = new DatabaseSync(stateDir ? join(stateDir, 'worklist.sqlite') : ':memory:');
  try {
    db.exec('PRAGMA busy_timeout=5000');
    migrate(db,initialSpinTarget);
  } catch (error) {
    db.close();
    throw error;
  }
  const messages=createGameMessages(db,ids,now);
  const allStatuses = db.prepare('SELECT * FROM game_status');
  const saveCapture = db.prepare('INSERT INTO game_status(game_id,capture_status,mounted_ids,ready_ids,recording_count) VALUES(?,?,?,?,?) ' +
    'ON CONFLICT(game_id) DO UPDATE SET capture_status=excluded.capture_status,mounted_ids=excluded.mounted_ids,'+
    "ready_ids=excluded.ready_ids,recording_count=excluded.recording_count,manual_status=CASE WHEN ? AND coalesce(game_status.manual_status,'')<>'rework' THEN NULL ELSE game_status.manual_status END");
  const saveManual = db.prepare('INSERT INTO game_status(game_id,manual_status) VALUES(?,?) ' +
    'ON CONFLICT(game_id) DO UPDATE SET manual_status=excluded.manual_status');
  const saveLaunch = db.prepare('INSERT INTO game_status(game_id,launch_failed) VALUES(?,?) ' +
    'ON CONFLICT(game_id) DO UPDATE SET launch_failed=excluded.launch_failed');
  const spin = createSpinRuns(db,withUnsettledRejection,createBatchSampling(db,stateDir),supplementalStop(db,stateDir));
  const waves=createCollectionWaves(db);
  let archives = new Set();
  const settings = db.prepare('SELECT spin_target,spin_mode,max_windows,load_concurrency FROM worklist_settings WHERE id=1');
  const counters = db.prepare('SELECT * FROM spin_counter_epoch WHERE id=1');
  const rememberCapture=db.prepare('INSERT OR IGNORE INTO game_capture_history(game_id) VALUES(?)');
  const captureHistory=db.prepare('SELECT game_id FROM game_capture_history');
  const watchdog = db.prepare('SELECT no_spin_seconds AS timeoutSeconds,entry_seconds AS entrySeconds,max_spin_retries AS maxRetries FROM worklist_settings WHERE id=1');
  const queue = db.prepare("SELECT * FROM queue_items WHERE phase IN ('current','pending','failed','unmet') ORDER BY priority DESC,coalesce(fifo,sequence),sequence");
  const byId = db.prepare('SELECT * FROM queue_items WHERE batch_id=?');
  const pendingGame = db.prepare("SELECT 1 FROM queue_items WHERE game_id=? AND phase='pending'");
  const insert = db.prepare("INSERT INTO queue_items(batch_id,game_id,quantity,phase,spin_target,spin_mode) VALUES(?,?,?,'pending',?,?)");
  const insertSlot = db.prepare('INSERT INTO queue_slots(window_id,batch_id,position,goal,carried,source_id) VALUES(?,?,?,?,?,?)');
  const reservation = db.prepare('SELECT q.*,t.source_id FROM queue_slots t JOIN queue_items q USING(batch_id) WHERE t.window_id=?');
  const archivedSettlement=db.prepare(`SELECT p.evidence,r.window_id,r.batch_id,r.game_id,r.confirmed,r.claim_response_sha256,q.claimed_at
    FROM archived_run_settlements p JOIN spin_runs r USING(window_id) JOIN queue_slots s USING(window_id)
    JOIN queue_items q ON q.batch_id=s.batch_id WHERE p.window_id=?`);
  const proofParents=db.prepare(`SELECT s.source_id FROM queue_slots s JOIN archived_run_settlements p ON p.window_id=s.source_id
    WHERE s.batch_id=?`);
  const slots = db.prepare(`SELECT t.*,q.spin_mode AS task_mode,coalesce(s.confirmed,0) AS confirmed,s.phase AS run_phase,s.batch_id AS recording,s.archived,s.closed,s.interrupted,s.entered,s.pending,s.failure_reason,s.spin_mode,s.ready_entry,
      child.window_id AS successor
    FROM queue_slots t JOIN queue_items q ON q.batch_id=t.batch_id LEFT JOIN spin_runs s ON s.window_id=t.window_id
    LEFT JOIN queue_slots child ON child.source_id=t.window_id WHERE t.batch_id=? ORDER BY t.position`);
  const progress = db.prepare(`SELECT t.batch_id,count(*) AS slot_count,sum(t.carried+coalesce(s.confirmed,0)) AS confirmed,
      sum(CASE WHEN s.archived=1 THEN 1 ELSE 0 END) AS archived_slots,sum(t.goal) AS target
    FROM queue_slots t JOIN queue_items q USING(batch_id) LEFT JOIN spin_runs s ON s.window_id=t.window_id
    WHERE q.phase IN ('current','unmet','failed','pending') AND t.returned_to IS NULL
      AND (q.phase IN ('current','pending') OR NOT EXISTS(SELECT 1 FROM queue_slots c WHERE c.source_id=t.window_id))
    GROUP BY t.batch_id`);
  const launchIssues = db.prepare(`SELECT q.batch_id,q.game_id,a.window_id,a.returned_to,a.launch_issue,s.batch_id AS recording,s.interrupted,s.failure_reason,s.capture_issue,s.pending,s.spin_mode FROM queue_slots a
    JOIN queue_slots original ON original.window_id=coalesce(a.returned_to,a.window_id)
    JOIN queue_items q ON q.batch_id=original.batch_id
    LEFT JOIN spin_runs s ON s.window_id=a.window_id
    WHERE q.phase IN ('unmet','failed') AND (a.launch_issue IS NOT NULL OR s.failure_reason IS NOT NULL OR s.interrupted<>0 OR (s.spin_mode='dynamic' AND s.pending IS NOT NULL))
      AND NOT EXISTS(SELECT 1 FROM queue_slots c WHERE c.source_id=original.window_id)
    ORDER BY a.rowid`);
  const rememberIssue = db.prepare('UPDATE queue_slots SET launch_issue=? WHERE window_id=? AND returned_to IS NULL');
  const setupIssue = db.prepare('UPDATE queue_slots SET launch_issue=coalesce(launch_issue,?) WHERE window_id=? AND returned_to IS NULL');

  const recentClosed = db.prepare(`SELECT s.window_id,s.game_id,s.batch_id AS recording,s.phase,s.spin_mode,s.confirmed,s.target,s.archived,
      s.interrupted,s.pending,s.failure_reason,s.capture_issue,s.ready_entry,t.carried,t.launch_issue,q.sequence
    FROM spin_runs s LEFT JOIN queue_slots t USING(window_id) LEFT JOIN queue_items q ON q.batch_id=t.batch_id
    WHERE s.closed=1 ORDER BY s.revision DESC,s.rowid DESC LIMIT 20`);
  const returnSlot = db.prepare('UPDATE queue_slots SET returned_to=source_id,source_id=NULL WHERE window_id=? AND source_id=?');
  const openingRetries = db.prepare(`SELECT p.batch_id AS original,p.game_id,p.priority,p.fifo,p.sequence,
      q.batch_id AS retry,q.sequence AS retry_sequence,q.family,q.spin_mode,t.goal,t.carried,previous.phase AS prior_phase,attempt.entered
    FROM queue_items q JOIN queue_slots t USING(batch_id)
    JOIN queue_slots origin ON origin.window_id=t.source_id JOIN queue_items p ON p.batch_id=origin.batch_id
    LEFT JOIN spin_runs previous ON previous.window_id=origin.window_id LEFT JOIN spin_runs attempt ON attempt.window_id=t.window_id
    WHERE q.priority=1 AND q.phase IN ('pending','current') AND p.phase='finished'`);
  const resumeVerification=db.prepare(`UPDATE queue_slots SET verify_capture=1 WHERE window_id=? AND verify_capture=0 AND EXISTS
    (SELECT 1 FROM queue_items q WHERE q.batch_id=queue_slots.batch_id AND q.game_id=? AND q.phase='current')`);
  const history = db.prepare(`SELECT game_id,sum(CASE WHEN rowid>? THEN confirmed ELSE 0 END) AS spin_count,max(entered OR confirmed>0) AS seen,
    max(archived AND closed AND (CASE WHEN spin_mode='dynamic' THEN phase='completed' ELSE confirmed=target AND phase!='failed' END)) AS completed FROM spin_runs GROUP BY game_id`);
  const rejections = db.prepare(`SELECT j.game_id,j.message FROM conversion_jobs j JOIN game_status s ON s.game_id=j.game_id
    WHERE j.status='rejected' AND s.manual_status='rework'
      AND j.id=(SELECT max(id) FROM conversion_jobs WHERE game_id=j.game_id AND status='rejected')
      AND j.id>coalesce((SELECT max(id) FROM conversion_jobs WHERE game_id=j.game_id AND status='success'),0)`);
  const outstanding = db.prepare(`SELECT s.window_id,s.confirmed,t.batch_id,t.carried,c.window_id AS child,c.batch_id AS child_batch,
      coalesce(q.family,q.batch_id) AS child_family,coalesce(parent.family,parent.batch_id) AS family
    FROM spin_runs s JOIN queue_slots t USING(window_id) LEFT JOIN queue_slots c ON c.source_id=s.window_id
    JOIN queue_items parent ON parent.batch_id=t.batch_id LEFT JOIN queue_items q ON q.batch_id=c.batch_id
    WHERE s.rowid>(SELECT run_rowid FROM spin_counter_epoch WHERE id=1) AND s.closed=1 AND s.pending IS NOT NULL`);
  const setPhase = db.prepare('UPDATE queue_items SET phase=? WHERE batch_id=?');
  const removeGameBatches = db.prepare("UPDATE queue_items SET phase='removed' WHERE game_id=? AND coalesce(fifo,sequence)<=? AND phase IN ('pending','current','failed','unmet')");
  const dismissVerification = db.prepare('UPDATE capture_verifications SET queue_dismissed=1 WHERE game_id=? AND scope=? AND job_id IS ?');
  const dismissPreviousVerification = db.prepare(`UPDATE capture_verifications SET queue_dismissed=1 WHERE game_id=? AND scope=?
    AND NOT EXISTS (SELECT 1 FROM queue_items q WHERE q.game_id=capture_verifications.game_id AND q.phase IN ('pending','current','failed','unmet'))`);
  const claim = db.prepare("UPDATE queue_items SET phase='current',window_ids=?,owner_tab=?,claimed_at=? WHERE batch_id=? AND phase='pending'");
  const saveWindows = db.prepare('UPDATE queue_items SET observed_ids=?,closed_ids=?,phase=? WHERE batch_id=?');
  let captureAvailable = false, claimObservationReliable=false;
  let restoringSince = null;
  let recorderWindows = new Map();
  let reading;

  const familyWindows = db.prepare(`SELECT t.window_id,s.batch_id FROM queue_slots t JOIN queue_items q USING(batch_id)
    LEFT JOIN spin_runs s ON s.window_id=t.window_id WHERE q.game_id=? AND coalesce(q.family,q.batch_id)=?`);
  const latestGroups = db.prepare(`SELECT q.game_id,coalesce(q.family,q.batch_id) AS family FROM queue_items q
    WHERE q.phase<>'removed' AND q.sequence=(SELECT max(last.sequence) FROM queue_items last WHERE last.game_id=q.game_id AND last.phase<>'removed')`);
  const groupsForConversion = db.prepare("SELECT coalesce(family,batch_id) AS family FROM queue_items WHERE game_id=? AND phase<>'removed' ORDER BY sequence DESC LIMIT 1");
  let factsByGame = new Map(), sampledConditionsAt = -Infinity;
  function familyConditions(gameId,family,facts=factsByGame.get(gameId)) {
    if (!family) return manualConditions(facts);
    const windows = new Map(familyWindows.all(gameId,family).map(s=>[s.window_id,s.batch_id]));
    return panelConditions(facts,windows);
  }
  const recovery = createSpinRecovery(db,walletClosed,(gameId,family)=>!panelsArchived(familyConditions(gameId,family)));
  function conditionsOf(row) { return familyConditions(row.game_id,row.family || row.batch_id); }
  function displayedConditions(row) {
    if (row.spin_mode!=='dynamic' || !['current','pending'].includes(row.phase)) return conditionsOf(row);
    const candidates=slots.all(row.batch_id);
    const slot=candidates.find(s=>!s.closed && s.recording) || candidates.find(s=>!s.closed) || candidates[0];
    return panelConditions(factsByGame.get(row.game_id),new Map(slot ? [[slot.window_id,slot.recording]] : []));
  }
  function windowEvidence(gameId,id,batch,archived=false) {
    const facts=factsByGame.get(gameId),protocol=activeProtocol(facts,id,batch,archived);
    const c=panelConditions(facts,new Map([[id,batch]]));
    return {protocol,watching:!!batch && facts?.active.get(batch)===id,ready:readyNavigation(protocol),missing:archived ? c.required.filter(k=>!c.archived.includes(k)) : c.missing};
  }
  function met(s,gameId) {
    if (s.goal===0 && s.source_id && s.task_mode==='dynamic' && !s.run_phase) {
      const facts=factsByGame.get(gameId);
      for (const [batch,windowId] of facts?.archived || []) {
        if (windowId===s.window_id && readyNavigation(activeProtocol(facts,windowId,batch,true))) return true;
      }
      return false;
    }
    if(s.spin_mode==='dynamic')return s.run_phase==='completed' && s.ready_entry!==null && s.closed && s.archived && factsByGame.get(gameId)?.archived.get(s.recording)===s.window_id;
    if (s.run_phase==='failed') return false;
    if (s.carried+s.confirmed<s.goal) return false;
    if (s.closed && s.archived && factsByGame.get(gameId)?.archived.get(s.recording)===s.window_id) return true;
    if (s.goal!==s.carried) return false;
    return [...(factsByGame.get(gameId)?.archived.values() || [])].includes(s.window_id);
  }

  function closedPhase(row) {
    const leaves = slots.all(row.batch_id).filter(s=>!s.successor && !s.returned_to);
    const incomplete = leaves.filter(s=>!met(s,row.game_id));
    if (!incomplete.length) return !leaves.length || panelsArchived(conditionsOf(row)) ? 'finished' : 'unmet';
    return incomplete.some(s=>s.run_phase==='failed') ? 'failed' : 'unmet';
  }

  function supplementWindow(input, tab) {
    const {gameId,sourceWindowId,scope,jobId}=input;
    if (!validId(sourceWindowId) || !validId(scope) || !Number.isSafeInteger(jobId) || jobId<1)
      throw problem(400,'按原窗补录需要有效的原窗、原任务组与转换任务编号。');
    const source=reservation.get(sourceWindowId);
    if (!source || source.game_id!==gameId || (source.family || source.batch_id)!==scope)
      throw problem(409,'原窗、游戏与任务组不匹配。');
    const report=db.prepare(`SELECT 1 FROM capture_verifications v JOIN conversion_jobs j ON j.id=v.job_id
      WHERE v.game_id=? AND v.scope=? AND v.queue_dismissed=0 AND j.game_id=v.game_id AND j.id=?
        AND j.status='failed' AND j.failure_kind='needs_capture' AND length(j.failure_report)>0`).get(gameId,scope,jobId);
    if (!report || groupsForConversion.get(gameId)?.family!==scope)
      throw problem(409,'当前任务组没有这份需要补抓的正式转换报告。');
    // 同份报告对同一原窗最多签发一次。进程重启或重复 HTTP 提交仍可识别同一票。
    const ticket=createHash('sha256').update(['capture-supplement',gameId,scope,sourceWindowId,jobId].join(':')).digest('hex').slice(0,32);
    const slot=slots.all(source.batch_id).find(s=>s.window_id===sourceWindowId);
    if (byId.get(ticket)) {
      if (slot?.successor && reservation.get(slot.successor)?.batch_id===ticket) return;
      throw problem(409,'该报告已签发过补录票，请查看该次开窗结果。');
    }
    const game=snapshot(tab).games[gameId];
    if (source.phase!=='finished' || source.sequence<=counters.get().queue_sequence ||
        !slot || slot.successor || slot.returned_to || slot.pending || !captureAvailable ||
        !slot.closed || !slot.archived || !archives.has(slot.recording) || factsByGame.get(gameId)?.archived.get(slot.recording)!==sourceWindowId ||
        !met(slot,gameId) || !game.captureComplete || game.conversion?.jobId!==jobId)
      throw problem(409,'请使用本组已达标、已结清且已归档的最后一个窗位，游戏不得另有在途任务。');
    const carried=slot.carried+slot.confirmed, remaining=slot.goal-carried;
    if (remaining<=0) throw problem(409,'该原窗已用尽 Spin 额度，无法按原剩余额度续抓。');
    if ((input.target!==undefined && input.target!==remaining) || (input.mode!==undefined && input.mode!==source.spin_mode))
      throw problem(400,'按原窗补录必须沿用原模式和剩余 Spin 额度。');
    db.prepare(`INSERT INTO queue_items(batch_id,game_id,quantity,phase,spin_target,priority,family,spin_mode)
      VALUES(?,?,1,'pending',?,1,?,?)`).run(ticket,gameId,source.spin_target,scope,source.spin_mode);
    insertSlot.run(newId(),ticket,0,slot.goal,carried,sourceWindowId);
  }

  function restoreRetry(row, slot) {
    if (!row.priority || !slot.source_id || slot.successor || slot.entered || slot.confirmed || slot.pending ||
        !(slot.launch_issue || slot.failure_reason==='setup_failed')) return false;
    const source = reservation.get(slot.source_id);
    if (!source || source.game_id!==row.game_id || !['finished','unmet','failed'].includes(source.phase) || readRounds(slot.window_id)>0) return false;
    if (!slot.launch_issue) rememberIssue.run('开窗失败，未能确认游戏已进入。',slot.window_id);
    spin.close(slot.window_id);
    returnSlot.run(slot.window_id,slot.source_id);
    setPhase.run(closedPhase(source),source.batch_id);
    return true;
  }

  function storeWindows(row, observed, closed) {
    const observedText = JSON.stringify([...observed]), closedText = JSON.stringify([...closed]);
    if (closed.size>0) {
      for (const slot of slots.all(row.batch_id)) {
        if (!closed.has(slot.window_id) || slot.returned_to || met(slot,row.game_id)) continue;
        if (restoreRetry(row,slot) || closed.size===row.quantity) continue;
        // 同款其他窗口继续执行。已关窗单列，保留原领取票据以便重放。
        const id=newId(), windows=JSON.stringify([slot.window_id]);
        db.prepare(`INSERT INTO queue_items(batch_id,game_id,quantity,phase,window_ids,closed_ids,spin_target,family,spin_mode)
          VALUES(?,?,1,?,?,?,?,?,?)`).run(id,row.game_id,slot.run_phase==='failed'?'failed':'unmet',windows,windows,slot.goal,row.family || row.batch_id,row.spin_mode);
        db.prepare('UPDATE queue_slots SET batch_id=? WHERE window_id=?').run(id,slot.window_id);
      }
    }
    const phase = closed.size === row.quantity ? closedPhase(row) : 'current';
    if (row.observed_ids !== observedText || row.closed_ids !== closedText || row.phase !== phase)
      saveWindows.run(observedText,closedText,phase,row.batch_id);
  }

  function settleLateReceipts() {
    for (const row of outstanding.all()) {
      const run=spin.command(row.window_id,{action:'read'},readRounds);
      if (!row.child || row.child_family!==row.family || byId.get(row.child_batch)?.phase!=='pending' || run.confirmed===row.confirmed) continue;
      if (run.confirmed<run.target) {
        db.prepare('UPDATE queue_slots SET carried=? WHERE window_id=?').run(row.carried+run.confirmed,row.child);
      } else {
        // 新窗尚未签发，原窗末局已经到达。本批只需等待原录制归档。
        const next=byId.get(row.child_batch);
        db.prepare('DELETE FROM queue_slots WHERE window_id=?').run(row.child);
        if (next.quantity===1) setPhase.run('finished',next.batch_id);
        else db.prepare('UPDATE queue_items SET quantity=quantity-1 WHERE batch_id=?').run(next.batch_id);
        const original=byId.get(row.batch_id);
        if (original.phase!=='removed') setPhase.run(closedPhase(original),original.batch_id);
      }
    }
  }

  function observeBatches(live, reliable, sampledAt, published) {
    for (const row of queue.all()) {
      if (row.phase==='unmet' || row.phase==='failed') {
        const phase = closedPhase(row);
        if (phase!==row.phase) setPhase.run(phase,row.batch_id);
        continue;
      }
      if (row.phase !== 'current') continue;
      const observed = new Set(JSON.parse(row.observed_ids)), closed = new Set(JSON.parse(row.closed_ids));
      for (const id of JSON.parse(row.window_ids)) {
        if (closed.has(id)) continue;
        if (spin.savedAndClosed(id,published)) closed.add(id);
        else if (live.has(id)) observed.add(id);
        else if (reliable && (observed.has(id) || sampledAt - row.claimed_at >= launchGrace)) {
          if (!observed.has(id)) db.prepare(`UPDATE queue_slots SET launch_issue=coalesce(launch_issue,'领取窗位后，录制器一直未确认窗口打开。')
            WHERE window_id=? AND goal>0 AND NOT EXISTS(SELECT 1 FROM spin_runs WHERE window_id=? AND (entered OR confirmed>0 OR pending IS NOT NULL))`).run(id,id);
          closed.add(id);
        }
      }
      storeWindows(row,observed,closed);
    }
  }

  async function updateCapture() {
    if (reading) return reading;
    reading = (async () => {
      try {
        const sampledAt = now();
        const rows = await captureReader();
        if (!Array.isArray(rows)) throw new Error('抓取目录格式无效。');
        const facts = new Map(rows.filter(row=>ids.has(row.game_id)).map(row=>[row.game_id,row]));
        const reliable = rows.every(row=>Array.isArray(row.open_windows));
        const published = new Set(rows.flatMap(row=>row.available && Array.isArray(row.archived_batch_ids) ? row.archived_batch_ids : []));
        const nextFacts = new Map([...facts].map(([id,row])=>[id,panelFacts(row)]));
        const nextRecorderWindows = new Map();
        transaction(db, () => {
          factsByGame = nextFacts;
          sampledConditionsAt = sampledAt;
          const saved = new Map(allStatuses.all().map(row=>[row.game_id,row]));
          const knownHistory=new Set(captureHistory.all().map(row=>row.game_id));
          const live = new Set(signingWindows().map(w=>w.id));
          for (const gameId of new Set([...saved.keys(),...facts.keys()])) {
            const row = facts.get(gameId), old = saved.get(gameId);
            messages.recorderErrors(gameId,row?.errors);
            spin.observe(gameId,row,(id,b)=>windowEvidence(gameId,id,b,true),id=>{
              const parent=reservation.get(id);
              if (parent?.phase==='removed' || deviceQueue && !deviceQueue.mine(gameId)) return;
              const slot=parent && slots.all(parent.batch_id).find(s=>s.window_id===id);
              if (!slot || slot.successor || slot.returned_to || slot.pending || slot.carried+slot.confirmed>=slot.goal) return;
              const child=newId();
              db.prepare("INSERT INTO queue_items(batch_id,game_id,quantity,phase,spin_target,priority,family,spin_mode) VALUES(?,?,1,'pending',?,1,?,'dynamic')")
                .run(child,gameId,slot.goal,parent.family || parent.batch_id);
              insertSlot.run(newId(),child,0,slot.goal,slot.carried+slot.confirmed,id);
            });
            const dom = (row?.open_windows || []).filter(w=>validId(w.id));
            const mounted = [...new Set(dom.map(w=>w.id))].sort();
            const ready = [...new Set(dom.filter(w=>w.ready === true).map(w=>w.id))].sort();
            const recording = (row?.windows || []).filter(w=>['starting','recording','stopping'].includes(w.state));
            const hasLivePanel=nextFacts.get(gameId)?.evidence.some(e=>!e.archived);
            if (!knownHistory.has(gameId) && (row?.available && row.session_count>0 && row.file_count>0 || ready.length || hasLivePanel ||
                nextFacts.get(gameId)?.protocols.some(p=>p.checks?.startup===true && p.checks?.gameInfo===true)))
              rememberCapture.run(gameId);
            mounted.forEach(id=>live.add(id));
            for(const window of recording.filter(w=>validId(w.fp_window_id))) {
              nextRecorderWindows.set(window.fp_window_id,gameId);
              live.add(window.fp_window_id);
              if(window.state==='recording') resumeVerification.run(window.fp_window_id,gameId);
            }
            const next = row ? captureStatus(row,hasLivePanel) : 'unseen';
            const mountedText = JSON.stringify(mounted), readyText = JSON.stringify(ready);
            if ((old?.capture_status || 'unseen') === next && (old?.mounted_ids || '[]') === mountedText &&
                (old?.ready_ids || '[]') === readyText && (old?.recording_count || 0) === recording.length) continue;
            const oldReady = new Set(JSON.parse(old?.ready_ids || '[]'));
            saveCapture.run(gameId,next,mountedText,readyText,recording.length,Number(ready.some(id=>!oldReady.has(id))));
          }
          if (waves) {
            // 更新旧工作台时先登记已有窗口，保留真正的领取次序。
            const original=waves.inspect(), limit=settings.get().max_windows;
            const current=queue.all().filter(r=>r.phase==='current').sort((a,b)=>a.claimed_at-b.claimed_at || a.sequence-b.sequence);
            for (const r of current) {
              const closed=new Set(JSON.parse(r.closed_ids));
              const win=JSON.parse(r.window_ids).find(w=>!closed.has(w) &&
                (live.has(w) || sampledAt-r.claimed_at<launchGrace) && !spin.savedAndClosed(w,published));
              if (win) waves.record(original,r,win,limit,r.claimed_at);
            }
          }
          settleLateReceipts();
          observeBatches(live,reliable,sampledAt,published);
        });
        archives = published;
        recorderWindows = nextRecorderWindows;
        captureAvailable = true;
        claimObservationReliable=reliable;
        restoringSince = null;
        if (waves && reliable) transaction(db,refillInterrupted);
      } catch (error) {
        // 刷新期间没有可信窗数，暂停领票。持续不能恢复时仍要逐窗登记。
        if (error.code === 'restoring') {
          restoringSince ??= now();
          if (now() - restoringSince < 30000) {
            captureAvailable = false;
            return;
          }
        } else restoringSince = null;
        // 保留上次可信观测，按当前占位窗登记本次读取失败。磁盘本身不可写时仍由工作台显示离线。
        try {
          transaction(db,()=>{
            for (const r of queue.all()) if (r.phase==='current') {
              const closed=new Set(JSON.parse(r.closed_ids));
              for (const id of JSON.parse(r.window_ids)) if (!closed.has(id))
                messages.recordWindowIssue(id,'recorder_observation_failed',String(error.message||'读取录制器失败').slice(0,1000),null,'capture',r.game_id);
            }
          });
        } catch { /* 保留原任务及上次可信状态。 */ }
        captureAvailable = false;
      }
    })().finally(() => { reading = null; });
    return reading;
  }

  // 同一商户出现两窗回执故障时，先让一窗验证恢复。失联的探测窗只占用有限时间。
  const pilots=new Map();
  function recoveryPilot(mode) {
    const p=pilots.get(mode);
    if (p && p.until>now()) return p;
    pilots.delete(mode);
    return null;
  }
  function settlementStillVerified(row) {
    const p=JSON.parse(row.evidence), facts=factsByGame.get(row.game_id);
    const protocol=activeProtocol(facts,row.window_id,row.batch_id,true);
    return p.window===row.window_id && p.game===row.game_id && p.batch===row.batch_id && p.claim===row.claim_response_sha256 &&
      p.expected===row.confirmed && facts?.archived.get(row.batch_id)===row.window_id &&
      protocol?.roundOpen!==true && !(protocol?.lastSpinRow>p.recoveredRow) &&
      merchantMode(row.window_id)===merchantMode() && setupRestored(row.window_id,row.claimed_at) && matchesArchivedSettlement(p);
  }
  function queueState() {
    const scope=waves?.inspect();
    const stored = new Map(allStatuses.all().map(row => [row.game_id, row]));
    const open = new Map();
    function reserve(gameId,id) {
      if (!open.has(gameId)) open.set(gameId,new Set());
      open.get(gameId).add(id);
    }
    for (const [gameId,row] of stored) JSON.parse(row.mounted_ids).forEach(id=>reserve(gameId,id));
    // 已移出队列的录制窗仍占用窗位，包括窗格暂时未挂载的保存阶段。
    for (const [id,gameId] of recorderWindows) if (reservation.get(id)?.phase==='removed') reserve(gameId,id);
    // 录制页关闭后，签发宽限可能还剩几秒。确定已关闭并归档的旧会话已经释放了对应窗位。
    for (const slot of signingWindows()) if (!spin.savedAndClosed(slot.id,archives)) reserve(slot.gameId,slot.id);
    const listed = queue.all(), active = listed.filter(row=>row.phase === 'current');
    for (const row of active) {
      const closed = new Set(JSON.parse(row.closed_ids));
      JSON.parse(row.window_ids).filter(id=>!closed.has(id)).forEach(id=>reserve(row.game_id,id));
    }
    const pending = listed.filter(row=>row.phase === 'pending');
    const blocked = listed.filter(row=>row.phase==='unmet' || row.phase==='failed');
    const held = new Set(db.prepare("SELECT DISTINCT game_id FROM spin_runs WHERE (pending IS NOT NULL AND failure_reason='awaiting_reconciliation') OR failure_reason IN ('reward_unsettled','settlement_mismatch')").all().map(r=>r.game_id));
    const paused=recoveryPilot(merchantMode())?.shared;
    const availableGame = row=>!deviceQueue?.foreign(row.game_id) && !(paused && row.game_id.startsWith('tes-')) && !held.has(row.game_id) && (!open.has(row.game_id) || row.family && active.some(a=>(a.family || a.batch_id)===row.family)) &&
      (row.phase!=='pending' || proofParents.all(row.batch_id).every(s=>settlementStillVerified(archivedSettlement.get(s.source_id))));
    // 同失败次数沿用原队列的优先级和 FIFO。待结局、商户断线及已开窗口都继续参与准入检查。
    // 用户明确指定同款多窗时，手工优先重试只恢复正在执行的同批窗位。
    const resuming=r=>r.priority && (open.has(r.game_id) || r.resume_group && r.fifo===0) ? 1 : 0;
    const order=(a,b)=>resuming(b)-resuming(a) || scope.failures(a.game_id)-scope.failures(b.game_id);
    const ordered=[...pending].sort(order);
    const next = ordered.find(availableGame);
    const occupied = [...open.values()].reduce((count,windows)=>count+windows.size,0);
    return {stored,open,active,pending,blocked,next,occupied,availableGame,scope,order};
  }

  // 调度使用新的领取票据。游戏进场前，“全部”和“待重试”视图仍在原位置展示同一条任务。
  function retryPositions(blocked) {
    const groups=new Map();
    for (const r of openingRetries.all()) {
      if (!groups.has(r.original)) groups.set(r.original,{...r,ids:new Set(),quantity:0,target:0,confirmed:0,phase:'unmet'});
      const g=groups.get(r.original);
      g.ids.add(r.retry);
      g.quantity++; g.target+=r.goal; g.confirmed+=r.carried;
      if (r.prior_phase==='failed') g.phase='failed';
      if (r.entered) g.entered=true;
    }
    const anchors=[...groups.values()].filter(g=>!g.entered);
    if (!anchors.length) return [];
    return [...blocked,...anchors].sort((a,b)=> b.priority-a.priority || (a.fifo??a.sequence)-(b.fifo??b.sequence) || a.sequence-b.sequence)
      .flatMap((g,position)=>g.original ? [{position,retries:[...g.ids],batch:{id:g.original,gameId:g.game_id,quantity:g.quantity,
        phase:g.phase,spinMode:g.spin_mode,confirmed:g.confirmed,target:g.target,conditions:familyConditions(g.game_id,g.family || g.retry),opening:true}}] : []);
  }

  const verificationRows=db.prepare(`WITH totals AS (
      SELECT q.game_id,coalesce(q.family,q.batch_id) AS scope,max(q.spin_mode) AS spin_mode,sum(t.goal) AS target,
        sum(CASE WHEN q.sequence>(SELECT queue_sequence FROM spin_counter_epoch WHERE id=1) THEN t.carried ELSE 0 END +
            CASE WHEN s.rowid>(SELECT run_rowid FROM spin_counter_epoch WHERE id=1) THEN s.confirmed ELSE 0 END) AS confirmed
      FROM queue_slots t JOIN queue_items q USING(batch_id) LEFT JOIN spin_runs s ON s.window_id=t.window_id
      WHERE q.phase<>'removed' AND t.returned_to IS NULL AND NOT EXISTS(SELECT 1 FROM queue_slots child WHERE child.source_id=t.window_id)
      GROUP BY q.game_id,coalesce(q.family,q.batch_id)
    )
    SELECT v.game_id,v.scope,v.queue_dismissed,v.message AS waiting_message,j.id,j.revision,j.status,j.message,j.progress,
      j.failure_kind,j.failure_report,j.checks_json,j.verification_stage,j.delivery_mode,j.artifact_json,j.decision_json,totals.target,totals.confirmed,totals.spin_mode
    FROM capture_verifications v LEFT JOIN conversion_jobs j ON j.id=v.job_id
    LEFT JOIN totals ON totals.game_id=v.game_id AND totals.scope=v.scope`);
  function verificationView(row) {
    const details={stage:row.verification_stage,spinMode:row.spin_mode,spinTarget:row.target,spinConfirmed:row.confirmed,checks:storedChecks(row)};
    if (!row.id) return {...details,status:'waiting',message:row.waiting_message || '抓取已归档，等待自动验算。'};
    const status=row.decision_json ? 'awaiting_decision' : row.status==='success' && row.delivery_mode==='manual' ? (JSON.parse(row.artifact_json)?.scope==='base_lines'?'base_lines':'manual_success') :
      ({success:'passed',removed:'failed',rejected:row.failure_kind || 'failed',failed:row.failure_kind || 'failed'})[row.status] || row.status;
    return {...details,status,jobId:row.id,revision:row.revision,message:row.message,progress:row.progress,
      ...(row.failure_report || status==='manual_success' || status==='base_lines' || status==='passed' && details.checks.local_playable ? {reportUrl:'/api/conversion/jobs/'+row.id+'/report'} : {}),
      ...(status==='passed' ? {manifestUrl:'/api/conversion/jobs/'+row.id+'/manifest'} : {})};
  }
  function closingDetail(a) {
    const facts = factsByGame.get(a.game_id);
    const ending = a.interrupted && facts?.archived.get(a.recording)===a.window_id && facts.endings.get(a.recording);
    const interruption = {workspace_closed:'录制工作台页面已关闭',renderer_crashed:'录制工作台渲染进程崩溃',
      browser_disconnected:'录制浏览器连接已断开',recorder_shutdown:'录制服务已停止',recorder_interrupted:'录制进程未正常收尾，已从暂存索引恢复'}[ending];
    const pending = a.spin_mode==='dynamic' && !!a.pending;
    const pendingDetail = a.failure_reason==='rejected_unreconciled' ? errorLabels.rejected_unreconciled :
      '上一窗的 Spin 操作尚未确认新的付费局。可等待钱包回执或用新预算重新采集。';
    return [interruption && interruption+'，已保存本窗原件。',a.capture_issue || (pending && pendingDetail) || a.launch_issue || errorLabels[a.failure_reason]].filter(Boolean).join('');
  }

  function windowResult(row) {
    const status = ['awaiting_reconciliation','reward_unsettled','settlement_mismatch'].includes(row.failure_reason) ? 'reconciliation' : row.failure_reason==='needs_adapter' ? 'needs_adapter' : row.failure_reason==='review' ? 'review' :
      row.phase==='completed' ? 'success' : row.phase==='failed' ? 'failed' : row.interrupted ? 'interrupted' :
      row.phase==='not_entered' ? 'not_entered' : 'closed';
    let reason = closingDetail(row);
    if (!reason) {
      if (status==='success') reason = row.ready_entry!=null ? '本窗已满足游戏采集条件。' : '本窗已达到设定的 Spin 次数。';
      else if (status==='not_entered') reason = '关闭前未确认进入游戏主界面。';
      else if (status==='interrupted') reason = '录制中断，具体原因未记录。';
      else reason = '窗口已关闭，具体原因未记录。';
    }
    return {windowId:row.window_id,gameId:row.game_id,sequence:row.sequence,status,reason,archived:!!row.archived,
      confirmed:row.confirmed,carried:row.carried || 0,target:row.target+(row.carried || 0),spinMode:row.spin_mode};
  }

  function snapshot(tab, claimedId) {
    const {stored,open,active,pending,blocked,next,scope} = queueState();
    const epoch=counters.get();
    const games = Object.create(null);
    const spinStates = spin.statuses();
    const totals = new Map(progress.all().map(row=>[row.batch_id,row]));
    const issues = new Map();
    for (const a of launchIssues.all()) {
      const pending=a.spin_mode==='dynamic' && !!a.pending;
      const detail = closingDetail(a);
      if (detail) issues.set(a.batch_id,{...issues.get(a.batch_id),failureDetail:detail,issueKind:a.failure_reason,
        ...(['capture_limit','menu_timeout'].includes(a.failure_reason) || pending ? {needsNewBudget:true} : {}),...(a.returned_to ? {lastAttempt:a.window_id} : {})});
    }
    const groups = new Map(latestGroups.all().map(g=>[g.game_id,g.family]));
    for (const row of [...blocked,...pending,...active]) groups.set(row.game_id,row.family || row.batch_id);
    const checks=verificationRows.all().filter(v=>(groups.get(v.game_id)||'manual')===v.scope);
    const verifications=new Map(checks.map(v=>[v.game_id,verificationView(v)]));
    const taskRows = db.prepare(`SELECT slots.batch_id,t.id,t.kind,t.reason FROM queue_slots slots
      JOIN spin_runs s USING(window_id) JOIN adaptation_tasks t ON t.id=s.adaptation_id
      WHERE t.kind!='verified' ORDER BY s.revision`).all();
    const tasksByBatch = new Map(taskRows.map(t=>[t.batch_id,{id:t.id,kind:t.kind,reason:t.reason}]));
    const view = row=>row ? {...batch(row,tab,totals,issues),conditions:displayedConditions(row),
      ...(tasksByBatch.has(row.batch_id) ? {adaptation:tasksByBatch.get(row.batch_id)} : {}),
      ...(row.sequence<=epoch.queue_sequence && ['unmet','failed'].includes(row.phase) ? {confirmed:0,needsNewBudget:true} : {})} : null;
    const past = new Map(history.all(epoch.run_rowid).map(row=>[row.game_id,row]));
    const capturedGames=new Set(captureHistory.all().map(row=>row.game_id));
    const reworkReasons = new Map(rejections.all().map(row=>[row.game_id,row.message]));
    const workload = new Map();
    for (const row of [...active,...pending,...blocked]) {
      const b = view(row);
      if (!workload.has(row.game_id)) workload.set(row.game_id,{confirmed:0,target:0,held:null,mode:row.spin_mode,through:0});
      const task = workload.get(row.game_id);
      task.through=Math.max(task.through,row.sequence);
      task.confirmed+=b.confirmed;
      task.target+=b.target;
      if (row.phase==='unmet' || row.phase==='failed') {
        task.held = b.issueKind==='needs_adapter' ? 'needs_adapter' : row.phase;
        if (b.lastAttempt) task.returned = true;
      }
    }
    const activeGames=new Map(active.map(row=>[row.game_id,row]));
    for (const gameId of ids) {
      const row = stored.get(gameId);
      const task = workload.get(gameId), saved = past.get(gameId);
      const state = spinStates.get(gameId);
      let autoStatus = row?.capture_status === 'recording' ? 'recording' :
        (task?.held && !open.has(gameId) && (task.returned || state!=='not_entered') ? task.held : state) ||
        (row?.launch_failed ? 'not_entered' : row?.capture_status || 'unseen');
      const group = groups.get(gameId);
      const liveManual=!activeGames.has(gameId) && liveManualConditions(factsByGame.get(gameId));
      const liveBatch=activeGames.get(gameId);
      const conditions = liveManual || (liveBatch ? displayedConditions(liveBatch) : familyConditions(gameId,group));
      const conversion=liveManual ? null : verifications.get(gameId);
      const captureComplete = panelsArchived(conditions) && !task && !open.has(gameId) && (!!saved?.completed || !!group || row?.capture_status==='success');
      const canComplete=captureComplete && conversion?.status==='passed';
      if (captureComplete) {
        autoStatus=canComplete ? 'completed' : conversion?.status==='needs_adapter' ? 'needs_adapter' : conversion?.status==='needs_capture' ? 'rework' : conversion?.status==='failed' ? 'failed' : 'success';
      } else if (autoStatus==='completed') autoStatus=open.has(gameId) ? 'recording' : 'unmet';
      const manualStatus = row?.manual_status==='completed' && !canComplete ? null : row?.manual_status || null;
      games[gameId] = {conditions,captureComplete,...(liveManual ? {manualRecording:true} : {}),hasCaptureHistory:capturedGames.has(gameId) || !!saved?.seen,...(task?.mode || conversion?.spinMode ? {spinMode:task?.mode || conversion.spinMode} : {}),...(conversion ? {conversion} : {}),status:manualStatus || autoStatus, autoStatus, manualStatus,openCount:open.get(gameId)?.size || 0,
        ...(manualStatus==='rework' && reworkReasons.has(gameId) ? {reworkReason:reworkReasons.get(gameId)} : {}),
        ...(task ? {queueThrough:task.through} : {}),
        spinCount:saved?.spin_count || 0, spinConfirmed:task?.confirmed || 0,spinTarget:task?.target || 0,canComplete,
        mountedCount:JSON.parse(row?.mounted_ids || '[]').length,readyCount:JSON.parse(row?.ready_ids || '[]').length,
        recordingCount:row?.recording_count || 0};
    }
    const config = settings.get();
    const resumeGroups=recovery.preview(archives);
    const result = {games, recentWindowResults:recentClosed.all().map(windowResult), maxWindows:config.max_windows,loadConcurrency:config.load_concurrency,spinWalletStart:epoch.wallet_rowid, spinTarget:config.spin_target,spinMode:config.spin_mode, watchdog:watchdog.get(), captureAvailable, resume:resumeGroups[0] || null,resumeGroups, queue:{autoEnqueue:false,
      verification:checks.filter(v=>!v.queue_dismissed && !workload.has(v.game_id) && verifications.get(v.game_id).status!=='passed')
        .map(v=>({gameId:v.game_id,scope:v.scope,...verifications.get(v.game_id)})),
      active:active.map(view), current:view(active.at(-1)),next:view(next),blocked:blocked.map(view),pending:pending.map(view)}};
    if (waves) result.queue.collectionWaves=waves.list(scope);
    if (pending.length || active.length) result.queue.retryPositions=retryPositions(blocked);
    if (claimedId) {
      result.claimed = view(byId.get(claimedId));
      result.queue.current = result.claimed;
    }
    return result;
  }

  function apply(input, tab, enqueueBatch) {
    switch (input.action) {
      case 'resumeInterrupted':
        if (!validId(input.group)) throw problem(400,'续抓组编号无效。');
        if (!captureAvailable) throw problem(503,'录制器尚未确认活动窗口。');
        {
          const result = recovery.prepare(input.group,archives,input.prioritize===true);
          settleTransferred();
          return result;
        }
      case 'maxWindows': {
        if (!Number.isSafeInteger(input.value) || input.value<1) throw problem(400,'最大窗口数必须为正整数。');
        if (input.value<settings.get().max_windows && !captureAvailable) throw problem(503,'暂时无法核对已经打开的窗口。');
        const {occupied}=queueState();
        if (input.value<occupied) throw problem(409,'最大窗口数不能小于正在使用的窗位数。');
        db.prepare('UPDATE worklist_settings SET max_windows=?,load_concurrency=min(load_concurrency,?) WHERE id=1').run(input.value,input.value);
        return;
      }
      case 'loadConcurrency': {
        const max = settings.get().max_windows;
        if (!Number.isSafeInteger(input.value) || input.value < 1 || input.value > max)
          throw problem(400,'同时加载窗口数须为 1 至 '+max+' 的整数。');
        db.prepare('UPDATE worklist_settings SET load_concurrency=? WHERE id=1').run(input.value);
        return;
      }
      case 'spinTarget':
        if (!Number.isSafeInteger(input.target) || input.target < 0 || input.target > 9999)
          throw problem(400,'每窗 Spin 次数必须为 0 至 9999 的整数。');
        if(input.mode!==undefined && !['fixed','dynamic'].includes(input.mode))throw problem(400,'未知的采集模式。');
        db.prepare('UPDATE worklist_settings SET spin_target=?,spin_mode=? WHERE id=1').run(input.target,input.mode || 'fixed');
        return;
      case 'watchdog': {
        const {timeoutSeconds,entrySeconds,maxRetries}=input;
        if (timeoutSeconds===undefined && entrySeconds===undefined && maxRetries===undefined) throw problem(400,'未提供 Spin 恢复设置。');
        if (timeoutSeconds!==undefined && timeoutSeconds!==null && (!Number.isSafeInteger(timeoutSeconds) || timeoutSeconds<1))
          throw problem(400,'无 Spin 刷新秒数须为正整数，或留空使用默认时间。');
        if (maxRetries!==undefined && (!Number.isSafeInteger(maxRetries) || maxRetries<0))
          throw problem(400,'最大刷新重试次数须为非负整数。');
        if (entrySeconds!==undefined && (!Number.isSafeInteger(entrySeconds) || entrySeconds<1))
          throw problem(400,'首次入场等待须为正整数。');
        if (entrySeconds!==undefined) db.prepare('UPDATE worklist_settings SET entry_seconds=? WHERE id=1').run(entrySeconds);
        if (timeoutSeconds!==undefined) db.prepare('UPDATE worklist_settings SET no_spin_seconds=? WHERE id=1').run(timeoutSeconds);
        if (maxRetries!==undefined) db.prepare('UPDATE worklist_settings SET max_spin_retries=? WHERE id=1').run(maxRetries);
        return;
      }
      case 'status':
        if (!ids.has(input.gameId)) throw problem(404, '游戏未列入 FP 目录。');
        if (input.status !== null && !statuses.has(input.status)) throw problem(400, '游戏状态无效。');
        if (input.status==='completed' && !snapshot(tab).games[input.gameId].canComplete) throw problem(409,'每个窗口均须满足所选模式的采集条件，归档已核实的规则和赔付表，并通过本次转换验算，才能标记已完成。');
        saveManual.run(input.gameId, input.status);
        return;
      case 'auto':
        if (typeof input.enabled !== 'boolean') throw problem(400, '自动入队设置无效。');
        if (input.enabled) throw problem(409,'选中游戏后请点击“加入队列”。');
        return;
      case 'supplement': {
        if (!ids.has(input.gameId)) throw problem(404,'游戏未列入 FP 目录。');
        if ('sourceWindowId' in input || 'scope' in input || 'jobId' in input) return supplementWindow(input,tab);
        if (!Number.isSafeInteger(input.target) || input.target<1 || input.target>9999) throw problem(400,'补抓次数必须为 1 至 9999 的整数。');
        const g=snapshot(tab).games[input.gameId];
        if (!g.captureComplete || !g.conversion || g.conversion.status!=='needs_capture')
          throw problem(409,'仅能对当前验算报告要求补抓的游戏创建补样本任务。');
        if(input.mode!==undefined && !['fixed','dynamic'].includes(input.mode))throw problem(400,'未知的采集模式。');
        insert.run(newId(),input.gameId,1,input.target,input.mode || 'dynamic');
        return;
      }
      case 'enqueue':
        if (!ids.has(input.gameId)) throw problem(404, '游戏未列入 FP 目录。');
        if (!Number.isSafeInteger(input.quantity) || input.quantity < 1) throw problem(400, '每批窗口数必须为正整数。');
        if (input.automatic !== undefined && typeof input.automatic !== 'boolean') throw problem(400, '入队方式无效。');
        if (input.automatic || pendingGame.get(input.gameId)) return;
        if (enqueueBatch && byId.get(enqueueBatch)) return;
        insert.run(enqueueBatch || newId(), input.gameId, input.quantity,settings.get().spin_target,settings.get().spin_mode);
        return;
      case 'removeVerification':
        if (!ids.has(input.gameId) || !(input.scope==='manual' || validId(input.scope)) ||
            !(input.jobId===null || Number.isSafeInteger(input.jobId) && input.jobId>0))
          throw problem(400,'验算记录无效。');
        dismissVerification.run(input.gameId,input.scope,input.jobId);
        return;
      case 'removeGame': {
        if (!ids.has(input.gameId) || !Number.isSafeInteger(input.through) || input.through<1)
          throw problem(400,'游戏或队列批次无效。');
        // 拆窗余量沿用原批次的 FIFO 位置。后来单独入队的任务有自己的位置。
        if (removeGameBatches.run(input.gameId,input.through).changes) {
          const prior=groupsForConversion.get(input.gameId);
          dismissPreviousVerification.run(input.gameId,prior?.family || 'manual');
        }
        return;
      }
      case 'remove':
      case 'next':
      case 'finish':
      case 'retry':
        break;
      default: throw problem(400, '未知的工作单操作。');
    }
    if (typeof input.id !== 'string' || !/^[a-f0-9]{32}$/.test(input.id)) throw problem(400, '批次编号无效。');
    const row = byId.get(input.id);
    if (!row) throw problem(404, '批次不存在。');
    if (input.action==='retry') {
      const old=slots.all(row.batch_id);
      if (row.phase==='finished' && old.some(s=>s.successor || s.returned_to)) return;
      if (!['unmet','failed'].includes(row.phase)) throw problem(409,'仅能重新执行未达标或失败的批次。');
      if ('afterAttempt' in input && (snapshot(tab).queue.blocked.find(b=>b.id===row.batch_id)?.lastAttempt || null)!==input.afterAttempt) return;
      const leaves=old.filter(s=>!s.successor && !s.returned_to);
      if (leaves.some(s=>['reward_unsettled','settlement_mismatch'].includes(s.failure_reason) || s.pending && s.failure_reason==='awaiting_reconciliation')) throw problem(409,'上一窗待对账，已保留投注和进度。');
      const priorEpoch=row.sequence<=counters.get().queue_sequence;
      const renew=priorEpoch ? leaves : leaves.filter(s=>row.spin_mode==='dynamic' && (s.pending || ['capture_limit','menu_timeout'].includes(s.failure_reason)));
      // 旧窗已用尽预算并留下待适配原件。明确重试时沿用同一任务的模式和每窗上限。
      const replay=priorEpoch || row.spin_mode!=='dynamic' ? [] : leaves.filter(s=>!s.pending && s.failure_reason==='needs_adapter'
        && row.spin_target>0 && s.goal===s.carried+s.confirmed);
      if (replay.some(s=>!captureAvailable || !s.closed || !s.archived || !archives.has(s.recording) ||
          factsByGame.get(row.game_id)?.archived.get(s.recording)!==s.window_id))
        throw problem(409,'待适配窗口须先关闭，且录制器确认该窗口的原件归档后才能续抓。');
      const manual=input.manual===true && input.target===0 && !priorEpoch && row.quantity===1 &&
        renew.length===1 && renew[0].failure_reason==='capture_limit' && !renew[0].pending &&
        renew[0].closed && renew[0].archived && captureAvailable &&
        factsByGame.get(row.game_id)?.archived.get(renew[0].recording)===renew[0].window_id;
      if (input.manual===true && !manual) throw problem(409,'仅已保存、达到上限且没有待结回合的原窗可转为手动补录。');
      if(renew.length && !manual && (!Number.isSafeInteger(input.target) || input.target<1 || input.target>9999))
        throw problem(409,'这次动态采集已结束，请为重试明确设置新的每窗 Spin 上限（1 至 9999）。');
      if(!priorEpoch && renew.some(s=>!s.archived))throw problem(409,'正在等待失败窗口的原件归档。');
      let remaining = leaves.filter(s=>renew.includes(s) || replay.includes(s) || !met(s,row.game_id) && s.goal>s.carried+s.confirmed);
      if (!remaining.length) {
        const leaves = old.filter(s=>!s.successor && !s.returned_to);
        // 等待真正执行 Spin 的原窗归档，再用零剩余的新窗补录菜单。不会丢掉原窗的归档门槛。
        if (leaves.every(s=>s.goal===s.carried || met(s,row.game_id))) {
          remaining=leaves.filter(s=>!met(s,row.game_id));
          if (!remaining.length && leaves.length && !panelsArchived(conditionsOf(row)) && !old.some(s=>s.successor))
            remaining=leaves.slice(0,1);
        }
        if (!remaining.length) throw problem(409,'正在等待原录制归档。');
      }
      // 同一票可能含不同失败原因。需要隔离旧钱包回执的重开票与已结清的适配续票不能共用 family。
      const groups=renew.length && replay.length ? [remaining.filter(s=>!replay.includes(s)),replay] : [remaining];
      const insertRetry=db.prepare("INSERT INTO queue_items(batch_id,game_id,quantity,phase,spin_target,priority,family,spin_mode) VALUES(?,?,?,'pending',?,1,?,?)");
      for (const group of groups) {
        const id=newId(), freshBudget=group.some(s=>renew.includes(s));
        const windowLimit=freshBudget ? input.target : row.spin_target;
        insertRetry.run(id,row.game_id,group.length,windowLimit,freshBudget?id:row.family || row.batch_id,
          priorEpoch?settings.get().spin_mode:row.spin_mode);
        group.forEach((s,i)=>{
          const restart=renew.includes(s) || replay.includes(s);
          insertSlot.run(newId(),id,i,restart?windowLimit:s.goal,restart?0:s.carried+s.confirmed,s.window_id);
        });
      }
      setPhase.run(closedPhase(row),row.batch_id);
      return;
    }
    if (input.action === 'remove') {
      if (row.phase!=='removed' && row.phase!=='finished') setPhase.run('removed',row.batch_id);
      // 优先重试开窗时，页面仍显示原批次，实际领取的是新的票据。
      if (row.phase==='finished' && Number.isSafeInteger(input.through)) {
        for (const retry of openingRetries.all()) {
          if (retry.original===row.batch_id && retry.retry_sequence<=input.through)
            setPhase.run('removed',retry.retry);
        }
      }
      return;
    }
    if (input.action === 'finish') {
      if (row.phase === 'finished') return;
      if (row.phase !== 'current') throw problem(409, '该批次不是当前批次。');
      if (JSON.parse(row.closed_ids).length !== row.quantity) throw problem(409,'还有游戏窗口尚未关闭并归档。');
      if (closedPhase(row)!=='finished') throw problem(409,'还有窗口未达标，或尚未取得并归档规则和赔付表内容。');
      setPhase.run('finished', input.id);
      return;
    }
    if (row.phase === 'current') {
      if (row.owner_tab !== tab) throw problem(409, '该批已由另一个标签页开始。');
      return;
    }
    if (row.phase === 'pending' && !captureAvailable)
      throw Object.assign(problem(503,'暂时无法确认录制工作台的已开窗口。批次仍在队列，请在录制器恢复后重试。'),
        {code:'unavailable',retryable:true});
    const {next,occupied,availableGame,scope} = queueState();
    if (row.phase !== 'pending' || !availableGame(row) || (!row.resume_group && next?.batch_id !== input.id))
      throw problem(409,'下一款可打开的队列游戏已变化，请刷新。');
    // 限制单条启动消息的体积；后续轮询继续领取同一 FIFO 位置的余量。
    const count = Math.min(row.quantity,settings.get().max_windows-occupied,64);
    if (count<1) throw Object.assign(problem(409,'当前窗位已满，释放窗位后继续。'),{code:'capacity'});
    const prepared = slots.all(row.batch_id);
    if (prepared.length && prepared.length!==row.quantity) throw problem(409,'已登记的窗位与本批数量不一致。');
    if (count<row.quantity) {
      const rest = newId();
      db.prepare(`INSERT INTO queue_items(batch_id,game_id,quantity,phase,resume_group,spin_target,priority,fifo,family,spin_mode)
        VALUES(?,?,?,'pending',?,?,?,?,?,?)`).run(rest,row.game_id,row.quantity-count,row.resume_group,row.spin_target,
          row.priority,row.fifo ?? row.sequence,row.family || row.batch_id,row.spin_mode);
      db.prepare('UPDATE queue_items SET quantity=? WHERE batch_id=?').run(count,input.id);
      if (prepared.length) db.prepare('UPDATE queue_slots SET batch_id=? WHERE batch_id=? AND position>=?')
        .run(rest,row.batch_id,prepared[count].position);
    }
    const windowIds = prepared.length ? prepared.slice(0,count).map(s=>s.window_id) : Array.from({length:count},newId);
    if (!prepared.length) windowIds.forEach((id,i)=>insertSlot.run(id,row.batch_id,i,row.spin_target,0,null));
    claim.run(JSON.stringify(windowIds), tab, now(), input.id);
    waves?.record(scope,row,windowIds[0],settings.get().max_windows,now());
  }

  function refillInterrupted() {
    const {occupied,blocked,next,pending,availableGame,scope,order}=queueState();
    if (occupied>=settings.get().max_windows) return;
    const queuedGames=new Set(pending.map(r=>r.game_id));
    const eligible=blocked.filter(r=>availableGame(r) && !queuedGames.has(r.game_id) &&
      r.quantity===1 && r.sequence>counters.get().queue_sequence);
    eligible.sort((a,b)=>order(a,b) || a.sequence-b.sequence);
    for (const r of eligible) {
      if (deviceQueue && !deviceQueue.mine(r.game_id)) continue;
      if (next && order(next,r)<=0) return;
      const liveSlots=slots.all(r.batch_id).filter(s=>!s.successor && !s.returned_to);
      if (liveSlots.length!==1) continue;
      const s=liveSlots[0], carried=s.carried+s.confirmed, root=scope.original.get(r.batch_id);
      // 只有已安全归档的中断，或有明确迟到结算证据的原票才允许自动续抓。
      const restored=s.failure_reason==='setup_failed' && !s.entered && readRounds(s.window_id)===0 &&
        merchantMode(s.window_id)===merchantMode() && setupRestored(s.window_id,r.claimed_at);
      if (!s.closed || !s.archived || !archives.has(s.recording) || !walletClosed(s.window_id) || s.pending || s.goal<=carried ||
          !(restored || s.failure_reason==='receipt_arrived' || s.interrupted && !s.failure_reason && ['cancelled','not_entered'].includes(s.run_phase)) ||
          !waves.canRetry(root,carried)) continue;
      const protocol=activeProtocol(factsByGame.get(r.game_id),s.window_id,s.recording,true);
      const proof=s.entered && archivedSettlement.get(s.window_id);
      if (proof ? !settlementStillVerified(proof) : s.entered && protocol?.roundOpen!==false) continue;
      apply({action:'retry',id:r.batch_id},'');
      waves.rememberRetry(root,carried);
      return;
    }
  }

  function settleTransferred() {
    for (const row of queue.all()) {
      if (row.phase==='unmet' || row.phase==='failed') setPhase.run(closedPhase(row),row.batch_id);
    }
  }

  deviceQueue?.onRestore((input,id)=>transaction(db,()=>apply(input,'',id)));
  return {
    refreshClaimObservation:()=>now()-sampledConditionsAt>3500 || !captureAvailable ? updateCapture() : undefined,
    batchGame:id=>byId.get(id)?.game_id,
    claimDemand(getSettlingWindows) {
      if (!captureAvailable || !claimObservationReliable || now()-sampledConditionsAt>20000) return null;
      const demand=new Map(queue.all().map(r=>[r.game_id,0]));
      // 已明确移出的旧批次可保留待核对记录；回调期限结束后，这类历史记录不再占用设备。
      const holds=db.prepare(`WITH removed AS (
        SELECT game_id,max(coalesce(fifo,sequence)) AS through FROM queue_items WHERE phase='removed' GROUP BY game_id
      )
      SELECT s.game_id,s.window_id,(s.closed=1 AND s.archived=1 AND s.pending IS NOT NULL
        AND (s.failure_reason='receipt_timeout' OR (s.phase='cancelled' AND s.failure_reason IS NULL))
        AND coalesce(q.fifo,q.sequence)<=r.through) AS historic
      FROM spin_runs s LEFT JOIN queue_slots t ON t.window_id=s.window_id
      LEFT JOIN queue_items q ON q.batch_id=t.batch_id LEFT JOIN removed r ON r.game_id=s.game_id
      WHERE s.closed=0 OR s.pending IS NOT NULL OR (s.batch_id IS NOT NULL AND s.archived=0)
        OR s.failure_reason IN ('reward_unsettled','settlement_mismatch')`).all();
      let settling;
      for (const row of holds) {
        if (demand.has(row.game_id)) continue;
        if (row.historic && getSettlingWindows) {
          settling ??= getSettlingWindows();
          if (!settling.has(row.window_id)) continue;
        }
        demand.set(row.game_id,0);
      }
      for (const r of allStatuses.all()) {
        const n=JSON.parse(r.mounted_ids || '[]').length;
        if (n || r.recording_count) demand.set(r.game_id,n);
      }
      return demand;
    },
    gameMessages:args=>messages.read(args),
    changeGameMessage:args=>transaction(db,()=>messages.change(args)),
    recordWindowIssue:messages.recordWindowIssue,
    getLimit:()=>settings.get().max_windows,
    getLoadConcurrency:()=>settings.get().load_concurrency,
    overview(){
      const phases=db.prepare('SELECT phase,count(*) AS count FROM queue_items GROUP BY phase').all();
      const settlement=db.prepare("SELECT count(*) AS count FROM spin_runs WHERE closed=0 AND pending IS NOT NULL AND pending<>''").get();
      return {phases:Object.fromEntries(phases.map(row=>[row.phase,row.count])), pendingSettlement:settlement.count};
    },
    async syncConditions(id,force=false,afterPending=false) {
      const r=reservation.get(id);
      // 结束奖励等待必须读到命令到达之后的快照，不能复用更早发起的轮询。
      if(afterPending && reading) await reading;
      if (r && (force || now()-sampledConditionsAt>=900) && spin.tracksConditions(id)) return updateCapture();
    },
    conversions: options=>createConversionQueue({...options,db, refreshCaptures:updateCapture, conversionReady(source) {
      const facts=panelFacts({game_id:source.id,available:true,archived_windows:source.panelWindows,panel_evidence:source.panelEvidence,protocol_evidence:source.protocolEvidence});
      const current=groupsForConversion.get(source.id);
      return panelsArchived(familyConditions(source.id,current?.family,facts));
    },transaction:fn=>transaction(db,fn),readStates:()=>snapshot('').games,
      syncArchives:()=>db.prepare("SELECT 1 FROM spin_runs WHERE phase='saving' OR (confirmed=target AND (archived=0 OR closed=0)) LIMIT 1").get() ? updateCapture() : undefined,
      lockFile:stateDir ? join(stateDir,'conversion-worker.sqlite') : ':memory:'}),
    canLaunch(windowId) {
      const {open,occupied}=queueState();
      return occupied<settings.get().max_windows || [...open.values()].some(windows=>windows.has(windowId));
    },
    async read(tab) { await updateCapture(); return snapshot(tab); },
    async change(input, tab) {
      await updateCapture();
      const perform=()=>transaction(db, () => {
        const batches = apply(input,tab);
        const result = snapshot(tab,input.action === 'next' ? input.id : null);
        if (input.action==='resumeInterrupted') result.resumeBatches = batches;
        return result;
      });
      if (!deviceQueue?.enabled()) return perform();
      if (input.action==='enqueue') {
        if (!ids.has(input.gameId) || !Number.isSafeInteger(input.quantity) || input.quantity<1 ||
            (input.automatic!==undefined && typeof input.automatic!=='boolean') ||
            input.automatic===true) return perform();
        await deviceQueue.enqueue(input);
        return snapshot(tab);
      }
      let target=[];
      if (input.action==='supplement' && ids.has(input.gameId)) target=[input.gameId];
      if (['retry','next'].includes(input.action) && validId(input.id)) {
        const row=byId.get(input.id);
        if (row) target=[row.game_id];
      }
      if (input.action==='resumeInterrupted') target=(recovery.preview(archives).find(g=>g.group===input.group)?.windows || []).map(w=>w.gameId);
      return deviceQueue.run(target,perform);
    },
    closeWindow(id) {
      transaction(db, () => {
        spin.close(id);
        for (const row of queue.all()) {
          if (row.phase !== 'current' || !JSON.parse(row.window_ids).includes(id)) continue;
          const closed = new Set(JSON.parse(row.closed_ids));
          closed.add(id);
          storeWindows(row,new Set(JSON.parse(row.observed_ids)),closed);
          break;
        }
      });
    },
    markLaunch(gameId, failed, id) {
      if (ids.has(gameId)) saveLaunch.run(gameId, Number(failed));
      if (!failed && id) rememberIssue.run(null,id);
    },
    spinTarget(id,gameId,group) {
      return transaction(db,()=>{
        const reserved=reservation.get(id);
        if (reserved && reserved.game_id!==gameId) throw problem(409,'此窗位预留给了其他游戏。');
        if (reserved && (reserved.phase!=='current' || JSON.parse(reserved.closed_ids).includes(id))) throw problem(410,'该窗位已经关闭或尚未领取。');
        const target=spin.start(id,gameId,group);
        if (target>0 && !reserved) {
          const batchId=newId();
          db.prepare(`INSERT INTO queue_items(batch_id,game_id,quantity,phase,window_ids,claimed_at,spin_target,spin_mode)
            VALUES(?,?,1,'current',?,?,?,?)`).run(batchId,gameId,JSON.stringify([id]),now(),target,settings.get().spin_mode);
          insertSlot.run(id,batchId,0,target,0,null);
        }
        return target;
      });
    },
    missedEntry(id,detail) {
      transaction(db,()=>{
        if (detail) rememberIssue.run(detail,id);
        spin.missed(id,!!reservation.get(id)?.source_id);
      });
    },
    prepareRefreshChecks(windows) {
      const checks=windows.map(({id,batch})=>{
        const slot=reservation.get(id);
        if(!slot || spin.batchId(id)!==batch) return null;
        return spin.prepareRefresh(id,batch,windowEvidence(slot.game_id,id,batch)?.protocol?.entryRow);
      });
      return ()=>checks.forEach(accept=>accept?.());
    },
    spinCommand: (id,input,readRounds) => transaction(db,() => {
      const reserved = reservation.get(id);
      const conditions = reserved && conditionsOf(reserved);
      const dynamic=reserved?.spin_mode==='dynamic' && reserved.spin_target>0;
      const data=reserved && windowEvidence(reserved.game_id,id,spin.batchId(id));
      if(dynamic && conditions){
        conditions.missing=data.missing;
        conditions.observed=conditions.required.filter(k=>!data.missing.includes(k));
      }
      // 即使直接调用保存接口，达标窗也必须等到原版菜单已实际打开并取得内容。
      const command = !dynamic && input.action==='save' && conditions?.missing.length ? {action:'read',batch:input.batch} : input;
      const result = spin.command(id,command,readRounds,data ? {...data,unavailable:!captureAvailable,ready:captureAvailable && data.ready} : undefined);
      if (input.action==='recover_connection') {
        const mode=merchantMode(id),pilot=recoveryPilot(mode);
        if (input.batch!==spin.batchId(id) || input.expected!==result.confirmed || input.phase!==result.phase ||
            (!result.pendingAttempt && !input.disputed)) return {...result,allowRecovery:false};
        if (pilot && pilot.id!==id) {
          pilot.shared=true;
          return {...result,allowRecovery:false};
        }
        pilots.set(mode,{id,confirmed:result.confirmed,shared:!!pilot?.shared,
          until:now()+1000*((watchdog.get().timeoutSeconds ?? 20)+5)});
        return {...result,allowRecovery:true};
      }
      if (pilots.size) for (const [mode,p] of pilots) {
        if (p.id===id && (result.confirmed>p.confirmed || result.phase==='failed' || result.walletMatched)) pilots.delete(mode);
      }
      if (['fail','recovery_exhausted'].includes(input.action) && !result.entered && !result.confirmed && result.reason==='game_stalled')
        setupIssue.run('开窗后游戏长时间未能进入，录制器已结束本次尝试。',id);
      if (input.action==='fail_setup' && !result.entered && result.reason==='setup_failed') {
        const cause = {expired:'取得的游戏会话已失效，未能进入游戏。',exhausted:'开窗连接已达到重试上限，未能进入游戏。'};
        setupIssue.run(Object.hasOwn(cause,input.cause) ? cause[input.cause] : errorLabels.setup_failed,id);
      }
      if(conditions) conditions.activeProtocol=activeProtocol(factsByGame.get(reserved.game_id),id,spin.batchId(id));
      return {...result, ...(conditions ? {conditions} : {}), ...(input.action==='read' && result.target>0 ? {watchdog:watchdog.get()} : {})};
    }),
    // 运维修复走与关窗相同的归还逻辑。只接受已关闭、零进度、没有后继的指定失败尝试，整组原子提交。
    restoreClosedRetries(records) {
      return transaction(db,()=>records.map(({batchId,windowId,sourceId,gameId,detail})=>{
        const row=byId.get(batchId);
        const slot=row && slots.all(batchId).find(s=>s.window_id===windowId);
        if (!row || row.game_id!==gameId || !slot?.closed || slot.failure_reason!=='setup_failed' || !detail)
          throw problem(409,'历史开窗的身份或失败记录已变化。');
        if (slot.returned_to===sourceId) return reservation.get(sourceId).batch_id;
        if (row.phase!=='failed' || slot.source_id!==sourceId) throw problem(409,'此任务已被再次处理。');
        rememberIssue.run(detail,windowId);
        if (!restoreRetry(row,{...slot,launch_issue:detail})) throw problem(409,'该开窗已有进度或后续任务，保留当前工作单。');
        setPhase.run(closedPhase(row),batchId);
        return reservation.get(sourceId).batch_id;
      }));
    },
    publications: options=>createPublications({...options,db,transaction:fn=>transaction(db,fn),
      lockFile:stateDir ? join(stateDir,'publication-worker.sqlite') : ':memory:'}),
    dispose() { db.close(); },
  };
}
