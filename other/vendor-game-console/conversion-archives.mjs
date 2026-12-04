import {createHash} from 'node:crypto';
import {lstatSync, readFileSync, readdirSync, realpathSync} from 'node:fs';
import {join, resolve} from 'node:path';
import {Worker, isMainThread, parentPort, workerData} from 'node:worker_threads';

const spinRoute = /\/game-api\/[^/]+\/v\d+\/spin\/?$|\/skb\/play(?:;[^/]*)?$/i;

function hasRound(brand, payload) {
  if (!payload || payload.success === false || payload.err || payload.error) return false;
  if (brand === 'PG') {
    const step = payload.dt?.si;
    const identifier = id => typeof id === 'string' && id.length !== 0 || Number.isInteger(id);
    return payload.err === null && step && identifier(step.sid) && identifier(step.psid) &&
      Number.isInteger(step.st) && Number.isInteger(step.nst) && Array.isArray(step.rl) && step.rl.length > 0 &&
      [step.tb, step.tw, step.blb, step.blab, step.bl].every(Number.isFinite);
  }
  if (brand === 'IGT') {
    const logic = payload.RGSResponse?.GameLogicResponse;
    const outcome = logic?.OutcomeDetail;
    return !payload.RGSResponse?.Error && !logic?.Error && typeof logic?.TransactionId === 'string' && logic.TransactionId.length > 0 &&
      typeof outcome?.Stage === 'string' && typeof outcome?.Balance === 'string' && outcome.Balance.trim() !== '' &&
      Number.isFinite(Number(outcome.Balance)) && Array.isArray(logic.WagerOutcome) && logic.WagerOutcome.length > 0;
  }
  return false;
}

function fileVersion(info) {
  return [info.ino, info.size, info.mtimeNs].join('-');
}

function verifyArchivedRound(directory, archive, game, row) {
  const digest = row.sha256;
  if (!/^[a-f0-9]{64}$/.test(digest) || row.size > 2 * 1024 * 1024 || archive.objects?.[digest] !== row.size) return null;
  const extension = archive.version === 1 ? '.bin' : archive.object_extensions?.[digest] || '.bin';
  if (!/^\.[a-z0-9]{1,10}$/i.test(extension) || row.body !== 'bodies/' + digest + extension) return null;
  const file = join(directory, 'bodies', digest + extension);
  try {
    if (realpathSync(file) !== file) return null;
    const info = lstatSync(file, {bigint: true});
    if (!info.isFile() || Number(info.size) !== row.size) return null;
    const bytes = readFileSync(file);
    if (createHash('sha256').update(bytes).digest('hex') !== digest || !hasRound(game.brand, JSON.parse(bytes))) return null;
    return {file, stamp: fileVersion(info)};
  } catch {
    return null;
  }
}

function witnessChanged(witness) {
  if (!witness) return false;
  try {
    return realpathSync(witness.file) !== witness.file || fileVersion(lstatSync(witness.file, {bigint: true})) !== witness.stamp;
  } catch { return true; }
}

function describe(bytes, directory) {
  const manifest = JSON.parse(bytes);
  const archive = manifest.fp_archive;
  const game = manifest.target_game;
  if (!game || !/^tes-[a-zA-Z0-9_-]{1,80}$/.test(game.site) || game.externalId !== game.site.slice(4) ||
      ![1, 2].includes(archive?.version) || !Array.isArray(archive.session_ids) || !archive.session_ids.length ||
      !Array.isArray(manifest.rows) || !(archive.file_count > 0)) return null;

  const sessionIds = new Set(archive.session_ids);
  const spinResponses = new Map(), checked = new Set(), windows = [];
  const protocolEvidence=[], panelEvidence=[], panelWindows=[], legacySpinSessions=[];
  let entered = false, witness;
  for (const sessionId of sessionIds) {
    const session = archive.sessions?.[sessionId];
    if (session?.state === 'completed' && (session.entered_game === true || session.decoded?.spins > 0)) entered = true;
    if (session?.state==='completed' && !Object.hasOwn(session,'fp_window_id') && /^[a-f0-9]{32}$/.test(sessionId) &&
        (session.id===undefined || session.id===sessionId) &&
        (session.target_game===undefined || ['site','externalId','brand'].every(k=>session.target_game?.[k]===game[k]))) {
      legacySpinSessions.push(sessionId);
    }
    if (session?.state==='completed' && session.id===sessionId &&
        ['site','externalId','brand'].every(k=>session.target_game?.[k]===game[k])) {
      panelWindows.push({window_id:session.fp_window_id,batch_id:sessionId});
      const protocol=session.protocol_evidence;
      if(protocol?.batch_id===sessionId && protocol.window_id===session.fp_window_id)protocolEvidence.push(protocol);
      for (const event of Array.isArray(session.panel_evidence) ? session.panel_evidence : []) {
        if (event?.batch_id===sessionId && event.window_id===session.fp_window_id) panelEvidence.push(event);
      }
    }
    if (/^[a-f0-9]{32}$/.test(session?.fp_window_id)) windows.push(session.fp_window_id);
  }
  for (const row of manifest.rows) {
    if (!sessionIds.has(row.fp_batch_id) || row.method !== 'POST' || row.state !== 'complete' ||
        !(row.status >= 200 && row.status < 300) || !(row.size > 0) || !row.sha256) continue;
    const route = String(row.url || '').split('?')[0];
    if (spinRoute.test(route)) {
      spinResponses.set(row.fp_batch_id, (spinResponses.get(row.fp_batch_id) || 0) + 1);
      // 缺少录制器入场确认时，只有已落盘且含结算结构的正文才能证明进过游戏。
      if (!entered && !checked.has(row.sha256)) {
        checked.add(row.sha256);
        witness = verifyArchivedRound(directory, archive, game, row);
        if (witness) entered = true;
      }
    }
  }

  let spinResponseCount = 0;
  for (const sessionId of sessionIds) {
    const decoded = Number(archive.sessions?.[sessionId]?.decoded?.spins) || 0;
    // 同批的解码记录和 HTTP 响应可能重叠，各批只取两种计数中较大的值。
    spinResponseCount += Math.max(spinResponses.get(sessionId) || 0, decoded);
  }
  return {
    id: game.site, brand: game.brand, directory, entered, windows, witness, protocolEvidence, panelEvidence, panelWindows, legacySpinSessions,
    completedSessions:[...sessionIds].filter(id=>archive.sessions?.[id]?.state==='completed'),
    sessionCount: sessionIds.size, fileCount: archive.file_count, spinResponseCount,
    revision: createHash('sha256').update(bytes).digest('hex'),
  };
}

function gameDirectories(parent, entries) {
  return entries.filter(e => e.isDirectory() && !e.name.startsWith('.') && e.name.toLowerCase() !== 'converted')
    .map(e => join(parent, e.name));
}

// 在后台线程读取录制器已发布的清单，只缓存摘要和文件版本。
function scan(root, cache) {
  let folders;
  try {
    folders = readdirSync(root, {withFileTypes: true});
  } catch (error) {
    if (error.code === 'ENOENT') return [];
    throw error;
  }
  if (realpathSync(root) !== resolve(root)) throw Error('FP 归档根目录不可用。');
  const directories = gameDirectories(root, folders);
  const converted = folders.find(e => e.isDirectory() && e.name === 'Converted');
  if (converted) {
    const parent = join(root, converted.name);
    if (realpathSync(parent) === parent)
      directories.push(...gameDirectories(parent, readdirSync(parent, {withFileTypes:true})));
  }
  const seen = new Set(), byId = new Map();
  for (const directory of directories) {
    const file = join(directory, 'manifest.json');
    try {
      if (realpathSync(directory) !== directory || realpathSync(file) !== file) continue;
      const info = lstatSync(file, {bigint: true});
      if (!info.isFile()) continue;
      seen.add(directory);
      const stamp = fileVersion(info);
      let saved = cache.get(directory);
      if (!saved || saved.stamp !== stamp || witnessChanged(saved.value?.witness)) {
        saved = {stamp, value: describe(readFileSync(file), directory)};
        cache.set(directory, saved);
      }
      const game = saved.value;
      // 跟随录制器的归档归属规则，同一游戏出现多个目录时需先消除歧义。
      if (game) byId.set(game.id, byId.has(game.id) ? null : game);
    } catch (error) {
      // 尚在发布、损坏或无法确认身份的文件不作为成功记录。
      if (error.code && !['ENOENT', 'ENOTDIR', 'EACCES', 'EPERM'].includes(error.code)) throw error;
    }
  }
  for (const directory of cache.keys()) if (!seen.has(directory)) cache.delete(directory);
  return [...byId.values()].filter(Boolean);
}

if (!isMainThread && workerData?.fpConversionArchives) {
  const cache = new Map();
  parentPort.on('message', () => {
    try { parentPort.postMessage({rows: scan(workerData.fpConversionArchives, cache)}); }
    catch { parentPort.postMessage({error: '无法读取本机 FP 归档目录。'}); }
  });
}

export function createArchiveReader(root) {
  let worker, pending, cached, scannedAt = 0;
  return {
    async read(force = false) {
      if (pending) return pending;
      if (!force && cached && Date.now() - scannedAt < 3000) return cached;
      worker ??= new Worker(new URL(import.meta.url), {workerData: {fpConversionArchives: resolve(root)}, execArgv: []});
      const current = worker;
      pending = new Promise((ok, fail) => {
        function cleanup() {
          current.off('message', message);
          current.off('error', error);
          current.off('exit', exit);
        }
        function message(reply) {
          cleanup();
          if (reply.error) return fail(Error(reply.error));
          cached = reply.rows;
          scannedAt = Date.now();
          ok(cached);
        }
        function error(reason) {
          cleanup();
          worker = null;
          fail(reason);
        }
        const exit = () => error(Error('归档读取已停止。'));
        current.once('message', message);
        current.once('error', error);
        current.once('exit', exit);
        current.postMessage('scan');
      }).finally(() => { pending = null; });
      return pending;
    },
    close() { worker?.terminate(); worker = null; },
  };
}
