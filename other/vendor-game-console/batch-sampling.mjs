import {readFileSync,statSync} from 'node:fs';
import {join} from 'node:path';

// 工作台仅在本机明确登记的原队列范围内，对已经结算的玩法缺口继续补充样本。
export function createBatchSampling(db,stateDir) {
  if (!stateDir) return ()=>false;
  const policy=join(stateDir,'持续采集原队列.json');
  const lineage=db.prepare(`WITH RECURSIVE ancestors(window_id,batch_id,source_id) AS (
    SELECT s.window_id,s.batch_id,s.source_id FROM queue_slots s JOIN queue_items q USING(batch_id)
      WHERE s.window_id=? AND q.game_id=? AND q.spin_mode='dynamic' AND q.phase<>'removed' AND s.returned_to IS NULL
    UNION SELECT s.window_id,s.batch_id,s.source_id FROM ancestors a JOIN queue_slots s ON s.window_id=a.source_id
      JOIN queue_items q ON q.batch_id=s.batch_id WHERE q.game_id=? AND q.spin_mode='dynamic' AND q.phase<>'removed' AND s.returned_to IS NULL
  ) SELECT batch_id FROM ancestors`);
  let settingsStamp, manifest, manifestStamp, originals, excluded;
  function stamp(file) {
    const s=statSync(file,{throwIfNoEntry:false});
    return s && s.mtimeMs+':'+s.size;
  }
  return (windowId,gameId)=>{
    try {
      const version=stamp(policy);
      if (!version) return false;
      if (version!==settingsStamp) {
        const {batch}=JSON.parse(readFileSync(policy,'utf8'));
        if (typeof batch!=='string' || !/^[\p{L}\d_-]+$/u.test(batch)) return false;
        manifest=join(stateDir,batch,'原开窗队列清单.json');
        settingsStamp=version;
        manifestStamp=null;
      }
      const published=stamp(manifest);
      if (!published) return false;
      if (published!==manifestStamp) {
        const record=JSON.parse(readFileSync(manifest,'utf8'));
        const tasks=new Map();
        for (const game of record.games) for (const t of game.tasks)
          if (t.spinMode==='dynamic' && /^[a-f0-9]{32}$/.test(t.id)) tasks.set(t.id,game.gameId);
        originals=tasks;
        excluded=new Set(Object.values(record.removedCatalogTickets || {}));
        manifestStamp=published;
      }
      const rows=lineage.all(windowId,gameId,gameId);
      return rows.some(row=>originals.get(row.batch_id)===gameId) && !rows.some(row=>excluded.has(row.batch_id));
    } catch {return false;} // 缺少或正在替换清单时按原诊断流程处理。
  };
}

// 仅列入补抓清单的动态任务族可提前归档。文件不存在或无法核实身份时沿用原上限。
export function supplementalStop(db,stateDir) {
  if (!stateDir) return ()=>false;
  const path=join(stateDir,'按证据结束补抓.json');
  const ticket=db.prepare(`SELECT coalesce(q.family,q.batch_id) AS family FROM queue_slots s JOIN queue_items q USING(batch_id)
    WHERE s.window_id=? AND q.game_id=? AND q.spin_mode='dynamic' AND q.phase<>'removed' AND s.returned_to IS NULL`);
  return (window,game)=>{
    try {
      const family=ticket.get(window,game)?.family;
      return !!family && JSON.parse(readFileSync(path,'utf8')).families?.[family]===game;
    } catch {return false;}
  };
}
