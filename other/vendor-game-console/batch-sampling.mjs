import {readFileSync} from 'node:fs';
import {join} from 'node:path';

// 仅当前在队列中执行的动态窗可继续采样。结算、规则、原包和上限仍由 spin-runs 逐项核实。
export function createBatchSampling(db) {
  const live=db.prepare(`SELECT 1 FROM queue_slots s JOIN queue_items q USING(batch_id)
    WHERE s.window_id=? AND q.game_id=? AND q.phase='current' AND q.spin_mode='dynamic'
      AND s.returned_to IS NULL AND NOT EXISTS (SELECT 1 FROM queue_slots child WHERE child.source_id=s.window_id)`);
  return (windowId,gameId)=>!!live.get(windowId,gameId);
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
